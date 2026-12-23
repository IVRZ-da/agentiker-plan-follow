"""auto.py — Auto-Verify, Auto-Commit, Auto-Advance, Review-Dispatch for plan_follow tools/ subpackage."""

from __future__ import annotations

import os
import time
from typing import Any, Optional

from .. import plan_core
from .._fmt import fmt_info, fmt_ok
from .base import (
    _get_active_plan,
    logger,
)

# ─── Re-exports from plan_review ──────────────────────────────────────────────

def dispatch_review(
    profile_name: str, task: dict, depth: str = "normal"
) -> dict[str, Any]:
    """Prepare review data for a task.

    Delegates to plan_follow.plan_review.dispatch_review.

    Args:
        profile_name: Review profile name (unit-test, api-route, etc.)
        task: Task dict from the plan (must include 'files', 'id', 'name')
        depth: Review depth ('quick', 'normal', 'deep')

    Returns:
        Dict with 'status' key:
          - 'ready' — review can proceed
          - 'skipped' — no profile or no files
          - 'error' — invalid state
    """
    from ..plan_review import dispatch_review as _dispatch

    return _dispatch(profile_name, task, depth)


# ─── Auto-Advance ─────────────────────────────────────────────────────────────

def _find_next_linear(tasks: dict, completed_task_id: str) -> Optional[str]:
    """Find the next pending task with satisfied dependencies (linear mode).

    Returns task ID or None if all tasks are complete.
    Does NOT modify the task dicts — pure read-only logic.
    """
    ordered = list(tasks.keys())
    completed_idx = ordered.index(completed_task_id)

    for i in range(completed_idx + 1, len(ordered)):
        tid = ordered[i]
        tdef = tasks[tid]
        if tdef.get("status") != "pending":
            continue
        deps = tdef.get("depends_on", [])
        if all(tasks.get(d, {}).get("status") == "completed" for d in deps):
            return tid
    return None


def _find_next_parallel(tasks: dict, groups: dict,
                         completed_task_id: str) -> Optional[str]:
    """Find the next task in parallel group mode.

    Returns task ID or None if all groups are done.
    Does NOT modify the plan dict — pure read-only logic.
    """
    # Find which group the completed task belongs to (could be in_progress or completed)
    current_group_id = None
    for gid, group in groups.items():
        if completed_task_id in group.get("tasks", []):
            current_group_id = gid
            break

    if not current_group_id:
        return None

    current_group = groups[current_group_id]

    # Are all tasks in this group complete?
    all_done = all(
        tasks.get(tid, {}).get("status") == "completed"
        for tid in current_group.get("tasks", [])
    )

    if not all_done:
        # Find next incomplete task in this group
        for tid in current_group.get("tasks", []):
            t = tasks.get(tid)
            if t and t.get("status") != "completed":
                return tid
        return None

    # Current group fully done — find next pending group
    found_current = False
    for gid, group in groups.items():
        if gid == current_group_id:
            found_current = True
            continue
        if found_current and group.get("status") == "pending":
            # Return first task of next group
            for tid in group.get("tasks", []):
                t = tasks.get(tid)
                if t and t.get("status") == "pending":
                    return tid
            break

    return None


def auto_advance(plan: dict, completed_task_id: str) -> dict[str, Any]:
    """Determine the next task after completing the current one.

    Pure read-only function — does NOT modify the plan dict.
    Examines the plan's task structure to find the next task
    that should become 'in_progress'.

    Args:
        plan: The plan dictionary (must have 'tasks').
        completed_task_id: ID of the task that was just completed.

    Returns:
        Dict with:
          - 'status': 'advanced' | 'completed' | 'error'
          - 'next_task': task ID or None
          - 'message': human-readable message
    """
    if not plan:
        return {"status": "error", "next_task": None,
                "message": "No plan provided."}
    if not completed_task_id:
        return {"status": "error", "next_task": None,
                "message": "No completed task ID provided."}

    tasks = plan.get("tasks", {})
    if not tasks:
        return {"status": "error", "next_task": None,
                "message": "Plan has no tasks."}

    if completed_task_id not in tasks:
        return {"status": "error", "next_task": None,
                "message": f"Task '{completed_task_id}' not found in plan."}

    groups = plan.get("parallel_groups")
    if groups:
        next_task = _find_next_parallel(tasks, groups, completed_task_id)
    else:
        next_task = _find_next_linear(tasks, completed_task_id)

    if next_task:
        return {
            "status": "advanced",
            "next_task": next_task,
            "message": f"Advanced to task '{next_task}'.",
        }
    return {
        "status": "completed",
        "next_task": None,
        "message": "All tasks completed.",
    }

# ─── Auto-Verify & Auto-Commit ─────────────────────────────────────────────────


def _kill_process_group(proc) -> None:
    """Toetet die ganze Prozessgruppe eines verify-Laufs.

    ``subprocess.run(timeout=...)`` killt nur den direkten ``bash``; Kinder
    (pytest, npm, sleep) laufen weiter, halten Ports und Pipes offen und
    blockieren den naechsten Lauf (Bughunt 2026-11-22, P3-2).
    """
    import os
    import signal

    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except Exception:  # noqa: BLE001 — best effort
            pass


def plan_verify_cwd(plan: dict | None) -> str | None:
    """Arbeitsverzeichnis fuer verify-Kommandos aus dem Plan ableiten.

    ``plan["repo"]`` (Einzel-Repo) oder das erste ``plan["repos"]``; nur wenn
    das Verzeichnis existiert. Ohne Plan/Repo bleibt es beim Prozess-cwd
    (Bughunt R15-B19: verify mit relativen Pfaden scheiterte mit pytest exit 4,
    weil der Handler im Session-cwd statt im Plan-Repo lief).
    """
    if not isinstance(plan, dict):
        return None
    candidates = [plan.get("repo")]
    repos = plan.get("repos")
    if isinstance(repos, list):
        candidates.extend(repos)
    for cand in candidates:
        if not cand or not isinstance(cand, str):
            continue
        if os.path.isdir(cand):
            return cand
        logger.warning("plan_verify_cwd: Repo-Pfad '%s' existiert nicht", cand)
    return None


def _verify_timeout_default() -> int:
    """Default-Timeout fuer Verify-Kommandos: 300 s, per Env konfigurierbar.

    Die volle plan_follow-Suite braucht 60–85 s; mit 120 s lief ein Verify
    unter paralleler Last sporadisch in den Timeout und meldete „exit_code:
    None" statt eines echten Ergebnisses (Bughunt R16-D1). Ein neues
    Tool-Schema-Feld waere teurer als die Env-Variable — das eager-Schema
    liegt bei 6.698 von 7.000 Zeichen.
    """
    roh = (os.environ.get("PLAN_FOLLOW_VERIFY_TIMEOUT") or "").strip()
    if not roh:
        return 300
    try:
        wert = int(roh)
    except ValueError:
        logger.warning(
            "PLAN_FOLLOW_VERIFY_TIMEOUT=%r ist keine Ganzzahl — nutze 300 s", roh
        )
        return 300
    return wert if wert > 0 else 300


_USER_BIN_DIRS = ("~/.cargo/bin", "~/go/bin", "~/.local/bin", "~/bin")

#: Variablen, die der Hermes-Prozess traegt und die ein Kindprozess (verify, git) nicht
#: erben darf. Im Gateway zeigt PYTHONPATH auf die Runtime-venv (Python 3.14); ein
#: verify mit einem 3.13-Interpreter laedt dann fremde site-packages ("No module named
#: pytest", Extensions der falschen Version). Ein verify-String darf die Variable inline
#: setzen (`PYTHONPATH=... pytest`) — das wirkt erst im Kind-Kommando.
_VERIFY_ENV_DROP = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")


def _verify_env() -> dict[str, str]:
    """Umgebung fuer verify-Kommandos: PATH ergaenzen, geerbte Python-Variablen entfernen.

    Der Gateway-Prozess (systemd) hat eine kleinere PATH als die Login-Shell — 'cargo' liegt
    in ~/.cargo/bin, 'go' in ~/go/bin. Ein verify wie 'cargo test' endete dort mit exit 127,
    obwohl derselbe Befehl interaktiv funktioniert (Befund Stage-Gate-Pilot P0, m1-verify-path).
    Bestehende Eintraege bleiben unveraendert vorn; ergaenzt wird nur, was fehlt und existiert.

    PYTHONPATH/PYTHONHOME/VIRTUAL_ENV des Gateway-Prozesses werden entfernt: sie zeigen auf
    die Hermes-Runtime (Python 3.14) und vergiften jeden verify mit einem anderen
    Interpreter (0.6.6).
    """
    env = os.environ.copy()
    for key in _VERIFY_ENV_DROP:
        env.pop(key, None)
    path = env.get("PATH", "")
    parts = [p for p in path.split(os.pathsep) if p]
    additions: list[str] = []
    for raw in _USER_BIN_DIRS:
        expanded = os.path.expanduser(raw)
        if os.path.isdir(expanded) and expanded not in parts and expanded not in additions:
            additions.append(expanded)
    if additions:
        env["PATH"] = os.pathsep.join(parts + additions)
    return env


def auto_verify_task(verify_cmd: str, timeout: int | None = None, cwd: str | None = None) -> dict:
    """Run a verify command as a subprocess and return results.

    Der Befehl laeuft in einer EIGENEN Prozessgruppe (``start_new_session``),
    damit ein Timeout wirklich alle Kinder erwischt. ``cwd`` ist das
    Plan-Repo (siehe ``plan_verify_cwd``); ohne Angabe der Prozess-cwd.
    """
    if not verify_cmd or not verify_cmd.strip():
        return {"status": "skipped", "message": "No verify command configured.",
                "duration_ms": 0}

    _t0 = time.monotonic()

    def _duration_ms() -> int:
        return max(0, int(round((time.monotonic() - _t0) * 1000)))

    if timeout is None:
        timeout = _verify_timeout_default()

    if cwd and not os.path.isdir(cwd):
        logger.warning("auto_verify_task: cwd '%s' fehlt, nutze Prozess-cwd", cwd)
        cwd = None

    import subprocess
    try:
        proc = subprocess.Popen(
            # pipefail: ohne ihn liefert 'pytest -q | tail -20' immer den
            # Exit-Code von tail (0) — jede Pipeline-Verify war strukturell
            # gruen (Bughunt R16-B8).
            ["bash", "-o", "pipefail", "-c", verify_cmd],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            # errors="replace": Nicht-UTF-8-Ausgabe (latin-1-Logs, Binaeranteile)
            # liess communicate() mit UnicodeDecodeError aus dem Tool fliegen —
            # der Retry-Zweig wurde nie erreicht (Bughunt 2026-12-02, R13-24).
            text=True, encoding="utf-8", errors="replace",
            start_new_session=True,
            cwd=cwd,
            env=_verify_env(),
        )
    except Exception as e:  # noqa: BLE001 — Startfehler = Verify fehlgeschlagen
        return {"status": "failed", "message": str(e), "exit_code": None,
                "duration_ms": _duration_ms()}

    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, ValueError):
            out, err = "", ""
        return {
            "status": "failed",
            "message": f"verify-Command timeout ({timeout}s)",
            "exit_code": None,
            "stdout": (out or "")[-1000:],
            "stderr": (err or "")[-1000:],
            "killed_process_group": True,
            "duration_ms": _duration_ms(),
        }
    except Exception as exc:  # noqa: BLE001 — Verify gilt rot, Tool darf nicht werfen
        _kill_process_group(proc)
        return {
            "status": "failed",
            "message": f"verify-Output nicht lesbar: {type(exc).__name__}: {exc}",
            "exit_code": None,
            "duration_ms": _duration_ms(),
        }

    std_out = out[-1000:] if out else ""
    std_err = err[-1000:] if err else ""
    result = {
        "status": "passed" if proc.returncode == 0 else "failed",
        "exit_code": proc.returncode,
        "stdout": std_out,
        "stderr": std_err,
        "duration_ms": _duration_ms(),
    }
    hint = _environment_hint(std_err)
    if hint:
        result["hint"] = hint
    return result


def _environment_hint(stderr: str) -> str:
    """Hinweis, wenn der Fehlschlag an der Umgebung liegt, nicht am Code.

    Belegt am 2026-11-30: Der Hermes-Gateway laeuft mit einem Python unter
    ``~/.hermes/tools/…``, in dem pytest fehlt. Ein Verify-Befehl mit blossem
    ``python3`` scheitert dort mit ``No module named pytest`` (Exit 1), waehrend
    derselbe Befehl im Entwickler-Terminal gruen ist — das kostete zwei
    komplett gruene Tasks das Gate.
    """
    err = stderr or ""
    if "No module named pytest" in err or "No module named 'pytest'" in err:
        return (
            "Verify lief mit einem Python ohne pytest (meist der Hermes-Interpreter "
            "unter ~/.hermes/tools/…). Interpreter absolut setzen, z.B. "
            "`/usr/bin/python3 -m pytest …` — nicht bloss `python3`."
        )
    # Nur ein Shell-eigener "Befehl nicht gefunden" zaehlt. Ein blosses
    # "No such file or directory" kommt auch bei fehlenden Eingabedateien
    # (`cat: daten.csv: No such file or directory`) — dort waere der PATH-Hinweis
    # schlicht falsch (Review 2026-12-02).
    first_line = err.strip().splitlines()[0] if err.strip() else ""
    if first_line.startswith(("bash: ", "sh: ", "/bin/sh: ", "/bin/bash: ")) and any(
        marker in first_line
        for marker in ("command not found", "Kommando nicht gefunden", ": not found")
    ):
        return (
            "Befehl ist im PATH des Gateway-Prozesses nicht vorhanden. "
            "Absoluten Pfad verwenden oder ein Script unter ~/.hermes/scripts/ aufrufen."
        )
    return ""


def _is_git_repo(repo: str) -> bool:
    """True fuer normale Repos UND Worktrees/Submodule.

    Bei ``git worktree`` ist ``.git`` eine Datei ("gitdir: …"), keine Directory —
    die fruehere ``os.path.isdir``-Pruefung uebersprang solche Repos still und der
    Task galt als abgehakt, obwohl die Aenderung uncommittet blieb
    (Bughunt 2026-12-02, R13-25).
    """
    import subprocess

    dotgit = os.path.join(repo, ".git")
    # isdir ODER exists: bei Worktrees/Submodulen ist .git eine Datei; Tests
    # patchen os.path.isdir, deshalb bleibt die Directory-Pruefung erhalten.
    if os.path.isdir(dotgit) or os.path.exists(dotgit):
        return True
    try:
        probe = subprocess.run(
            ["git", "-C", repo, "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0 and probe.stdout.strip() == "true"


def _commit_in_repo(repo: str, task_id: str, files: list[str]) -> dict:
    """Git-add + commit in a single repo."""
    if not _is_git_repo(repo):
        return {"status": "skipped", "repo": repo, "message": "No .git in repo."}

    import subprocess
    try:
        # Returncode des Adds pruefen: bis 0.5.48 wurde er verworfen und danach
        # ALLES committet, was zufaellig schon gestaged war (fremde Sessions,
        # fremde Tasks) — mit status="committed" (Bughunt 2026-12-02, R13-21).
        add_failures: list[str] = []
        staged: list[str] = []
        # Defensive Normalisierung: ein String-files wuerde hier zeichenweise
        # iteriert (R16-B2). Pathspec-Magic und ":" weisen wir ab, weil
        # `git add -- '*'` den ganzen Baum staged (R16-B9).
        import glob as _glob

        if isinstance(files, str):
            files = [files]
        for f in files:
            f = str(f).strip()
            if (not f or _glob.has_magic(f) or f.startswith(":") or f in (".", "./")):
                add_failures.append(f"{f!r}: ungueltiger Pfad (nur konkrete Dateien)")
                continue
            add = subprocess.run(
                ["git", "add", "--", f],
                cwd=repo, capture_output=True, text=True, timeout=10,
                env=_verify_env(),
            )
            if add.returncode == 0:
                staged.append(f)
            else:
                add_failures.append(f"{f}: {(add.stderr or '').strip()[:120]}")
        if files and not staged:
            return {
                "status": "failed",
                "repo": repo,
                "message": "git add failed for: " + "; ".join(add_failures),
            }

        diff = subprocess.run(
            ["git", "diff", "--cached", "--stat"],
            cwd=repo, capture_output=True, text=True, timeout=10,
            env=_verify_env(),
        )
        if not diff.stdout.strip():
            return {"status": "skipped", "repo": repo, "message": "No changes to commit."}

        # Commit auf die erfolgreich gestagten Task-Pfade begrenzen; ohne
        # files-Liste bleibt das bisherige Verhalten (alles Gestagte). Nur
        # `staged` uebergeben, weil dieselbe files-Liste an mehrere Repos geht
        # und ein Pfad aus Repo B in Repo A ein pathspec-Fehler waere.
        commit_args = ["git", "-c", "user.name=plan-follow",
                       "-c", "user.email=plan-follow@localhost",
                       "commit", "-m", f"plan: {task_id} — auto-commit"]
        if staged:
            commit_args += ["--", *staged]
        result = subprocess.run(
            commit_args,
            cwd=repo, capture_output=True, text=True, timeout=30,
            env=_verify_env(),
        )
        payload: dict = {
            "status": "committed" if result.returncode == 0 else "failed",
            "repo": repo,
            "output": (result.stdout[:300] + result.stderr[:300]),
        }
        if add_failures:
            payload["add_failures"] = add_failures
        return payload
    except Exception as e:
        return {"status": "error", "repo": repo, "message": str(e)}


def _warn_other_sessions(repos: list[str]) -> list[str]:
    """Warn if other sessions work in overlapping repos. Returns warnings."""
    try:
        from .. import coord_state

        my_sid = plan_core.get_session_id()
        if not my_sid:
            return []
        sessions = coord_state.get_sessions()
        others = {sid: s for sid, s in sessions.items() if sid != my_sid}
        if not others:
            return []

        warnings = []

        plans_dir = plan_core.PLANS_DIR
        for sid, s in others.items():
            plan_id = s.get("plan_id", "")
            if not plan_id:
                continue
            plan_file = plans_dir / f"{plan_id}.json"
            if not plan_file.exists():
                continue
            try:
                import json

                other_plan = json.loads(plan_file.read_text())
                other_repos = other_plan.get("repos", other_plan.get("repo", []))
                if isinstance(other_repos, str):
                    other_repos = [other_repos]
                overlap = [r for r in repos if r in other_repos]
                if overlap:
                    label = plan_id[:25]
                    warnings.append(
                        f"⚠️ Session '{label}' arbeitet in {', '.join(overlap)}. "
                        f"Git-Operation kann Konflikte verursachen!"
                    )
            except Exception:
                continue
        return warnings
    except Exception:
        return []


def auto_commit(task_id: str, files: list[str], repo: str = "",
                repos: list[str] | None = None) -> dict:
    """Git-commit task files across one or more repositories."""
    if not files:
        return {"status": "skipped", "message": "No files to commit."}

    target_repos: list[str] = []
    if repos:
        target_repos = list(repos)
    elif repo:
        target_repos = [repo]

    if not target_repos:
        return {"status": "skipped", "message": "No git repo configured."}

    # Cross-Session Check
    conflicts = _warn_other_sessions(target_repos)
    if conflicts:
        return {"status": "cancelled", "message": "\n".join(conflicts) +
                " — Auto-Commit abgebrochen, andere Session aktiv in diesem Repo."}

    results = []
    for r in target_repos:
        results.append(_commit_in_repo(r, task_id, files))

    failed = [r for r in results if r.get("status") in ("failed", "error")]
    committed = [r for r in results if r.get("status") == "committed"]
    skipped = [r for r in results if r.get("status") == "skipped"]

    if not results:
        return {"status": "skipped", "message": "No repos configured."}
    if committed:
        return {
            "status": "committed",
            "committed": len(committed),
            "skipped": len(skipped),
            "failed": len(failed),
            "results": results,
        }
    if failed:
        return {
            "status": "failed",
            "message": f"{len(failed)} repo(s) failed",
            "results": results,
        }
    return {"status": "skipped", "results": results}


def auto_push(repos: list[str], remote: str = "origin",
              branch: str | None = None) -> dict:
    """Git-push to remote for one or more repos."""
    # Cross-Session Check
    conflicts = _warn_other_sessions(repos)
    if conflicts:
        return {"results": [{"status": "cancelled", "message": "\n".join(conflicts) +
                            " — Push abgebrochen, andere Session aktiv in diesem Repo."}]}

    import subprocess
    results = []
    for repo in repos:
        if not _is_git_repo(repo):
            results.append({"status": "skipped", "repo": repo,
                            "message": "No .git in repo."})
            continue
        try:
            # Branch PRO REPO ermitteln: die Zuweisung an die Funktionsvariable
            # `branch` sorgte dafuer, dass Repo 2..n den Branch von Repo 1
            # gepusht bekam (Bughunt 2026-12-02, R13-23).
            repo_branch = branch
            if not repo_branch:
                br = subprocess.run(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                    cwd=repo, capture_output=True, text=True, timeout=10,
                    env=_verify_env(),
                )
                repo_branch = br.stdout.strip() or "main"

            result = subprocess.run(
                ["git", "push", remote, repo_branch],
                cwd=repo, capture_output=True, text=True, timeout=60,
                env=_verify_env(),
            )
            results.append({
                "status": "pushed" if result.returncode == 0 else "failed",
                "repo": repo,
                "remote": remote,
                "branch": repo_branch,
                "output": (result.stdout[:300] + result.stderr[:300]),
            })
        except Exception as e:
            results.append({"status": "error", "repo": repo, "message": str(e)})
    return {"results": results}


def get_git_status(repo: str) -> dict:
    """Get comprehensive git status for a single repo."""
    import subprocess

    result: dict = {"repo": repo}
    if not _is_git_repo(repo):
        result["status"] = "no_git"
        return result

    try:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo, capture_output=True, text=True, timeout=10,
        )
        result["branch"] = br.stdout.strip()

        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo, capture_output=True, text=True, timeout=10,
        )
        result["dirty"] = bool(dirty.stdout.strip())
        result["dirty_files"] = len([ln for ln in dirty.stdout.splitlines() if ln.strip()])

        ab = subprocess.run(
            ["git", "rev-list", "--left-right", "--count",
             "HEAD...@{upstream}"],
            cwd=repo, capture_output=True, text=True, timeout=10,
        )
        if ab.returncode == 0 and ab.stdout.strip():
            parts = ab.stdout.strip().split()
            result["ahead"] = int(parts[0]) if parts else 0
            result["behind"] = int(parts[1]) if len(parts) > 1 else 0
        else:
            result["ahead"] = 0
            result["behind"] = 0

        lc = subprocess.run(
            ["git", "log", "-1", "--oneline"],
            cwd=repo, capture_output=True, text=True, timeout=10,
        )
        result["last_commit"] = lc.stdout.strip() if lc.returncode == 0 else ""

        result["status"] = "ok"
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)

    return result


def git_sync(repo: str, task_id: str, files: list[str],
             remote: str = "origin", branch: str | None = None,
             push_flag: bool = True) -> dict:
    """Pull to add to commit to push in one step."""
    import subprocess

    out: dict = {"repo": repo, "steps": []}

    if not _is_git_repo(repo):
        out["status"] = "skipped"
        out["message"] = "No .git in repo."
        return out

    try:
        pull = subprocess.run(
            ["git", "pull", "--ff-only", remote],
            cwd=repo, capture_output=True, text=True, timeout=30,
            env=_verify_env(),
        )
        out["steps"].append({
            "step": "pull",
            "status": "ok" if pull.returncode == 0 else "failed",
            "output": pull.stdout[:200] + pull.stderr[:200],
        })

        add_failed: list[str] = []
        for f in files:
            add = subprocess.run(
                ["git", "add", "--", f],
                cwd=repo, capture_output=True, text=True, timeout=10,
                env=_verify_env(),
            )
            if add.returncode != 0:
                add_failed.append(f"{f}: {(add.stderr or add.stdout).strip()[:120]}")
        if add_failed:
            # Ein verworfener Returncode meldete "add: ok", obwohl die Aenderung
            # (z.B. bei .git/index.lock) nie im Index landete (Bughunt R14, P2).
            out["steps"].append({
                "step": "add", "status": "failed",
                "output": "; ".join(add_failed)[:400],
            })
        else:
            out["steps"].append({"step": "add", "status": "ok"})

        diff = subprocess.run(
            ["git", "diff", "--cached", "--stat", "--", *files],
            cwd=repo, capture_output=True, text=True, timeout=10,
            env=_verify_env(),
        ) if files else None
        committed = False
        if add_failed:
            # Ohne gestagte Dateien gibt es nichts zu committen; ein Commit
            # wuerde fremde Staging-Reste mitnehmen (Bughunt R15-B3).
            out["steps"].append({"step": "commit", "status": "skipped",
                                 "message": "git add fehlgeschlagen — kein Commit."})
        elif not files:
            out["steps"].append({"step": "commit", "status": "skipped",
                                 "message": "Task nennt keine Dateien — nichts committet."})
        elif diff is not None and diff.stdout.strip():
            # Pathspec-Commit: nur die Dateien DIESES Tasks, nie fremdgestagtes
            # (R13-21 war nur in _commit_in_repo gefixt — Bughunt R15-B3).
            commit = subprocess.run(
                ["git", "commit", "-m", f"plan: {task_id} — auto-sync", "--", *files],
                cwd=repo, capture_output=True, text=True, timeout=30,
                env=_verify_env(),
            )
            committed = commit.returncode == 0
            out["steps"].append({
                "step": "commit",
                "status": "ok" if committed else "failed",
                "output": commit.stdout[:200] + commit.stderr[:200],
            })
        else:
            out["steps"].append({"step": "commit", "status": "skipped",
                                 "message": "No changes to commit."})

        if push_flag and committed:
            br = branch or subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=repo, capture_output=True, text=True, timeout=10,
                env=_verify_env(),
            ).stdout.strip() or "main"
            push_result = subprocess.run(
                ["git", "push", remote, br],
                cwd=repo, capture_output=True, text=True, timeout=60,
                env=_verify_env(),
            )
            out["steps"].append({
                "step": "push",
                "status": "ok" if push_result.returncode == 0 else "failed",
                "output": push_result.stdout[:200] + push_result.stderr[:200],
            })

        if not files and not add_failed:
            # Nichts committet, weil der Task keine Dateien nennt: das ist kein
            # Erfolg und keine stilles "ok" (R15-B3).
            out["status"] = "skipped"
            out["message"] = "Task nennt keine Dateien — nichts synchronisiert."
        else:
            out["status"] = "ok" if all(
                s["status"] == "ok" or s["status"] == "skipped"
                for s in out["steps"]
            ) else "failed"

    except Exception as e:
        out["status"] = "error"
        out["error"] = str(e)

    return out


# ─── Git Stash / Branch / Tag ──────────────────────────────────────────────────


def git_stash(repo: str, action: str = "push", message: str = "") -> dict:
    """Stash or unstash changes in a repo.

    Args:
        repo: Git repo path.
        action: 'push' (stash), 'pop' (restore), 'list' (show).
        message: Optional stash message for push.
    """
    import subprocess
    result: dict = {"repo": repo, "action": action}
    if not _is_git_repo(repo):
        result["status"] = "skipped"
        result["message"] = "No .git in repo."
        return result

    try:
        if action == "push":
            cmd = ["git", "stash", "push", "-u"]
            if message:
                cmd.extend(["-m", message])

            def _stash_count() -> int:
                listing = subprocess.run(
                    ["git", "stash", "list"], cwd=repo,
                    capture_output=True, text=True, timeout=10,
                )
                return len([ln for ln in listing.stdout.splitlines() if ln.strip()])

            before = _stash_count()
            out = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=30)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
            # "No local changes to save" ist lokalisiert (deutsch: "Keine
            # lokalen Aenderungen") — der Stash-Zaehler ist sprachunabhaengig
            # (Bughunt R15-B16).
            result["stashed"] = _stash_count() > before
        elif action == "pop":
            out = subprocess.run(["git", "stash", "pop"], cwd=repo, capture_output=True, text=True, timeout=30)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        elif action == "list":
            out = subprocess.run(["git", "stash", "list"], cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok"
            result["stashes"] = out.stdout.strip()
        else:
            result["status"] = "error"
            result["message"] = f"Unknown action: {action}"
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)
    return result


def git_branch(repo: str, action: str = "current", name: str = "",
               start_point: str = "") -> dict:
    """Manage branches in a repo.

    Args:
        repo: Git repo path.
        action: 'current', 'list', 'create', 'switch', 'delete'.
        name: Branch name (for create/switch/delete).
        start_point: Start point for branch creation.
    """
    import subprocess
    result: dict = {"repo": repo, "action": action}
    if not _is_git_repo(repo):
        result["status"] = "skipped"
        result["message"] = "No .git in repo."
        return result

    try:
        if action == "current":
            out = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                                 cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok"
            result["branch"] = out.stdout.strip()
        elif action == "list":
            out = subprocess.run(["git", "branch", "-a"],
                                 cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok"
            result["branches"] = out.stdout.strip()
        elif action == "create":
            cmd = ["git", "branch", name]
            if start_point:
                cmd.append(start_point)
            out = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        elif action == "switch":
            git_stash(repo, "push", "auto-stash before branch switch")
            out = subprocess.run(["git", "checkout", name],
                                 cwd=repo, capture_output=True, text=True, timeout=30)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        elif action == "delete":
            out = subprocess.run(["git", "branch", "-d", name],
                                 cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        else:
            result["status"] = "error"
            result["message"] = f"Unknown action: {action}"
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)
    return result


def git_tag(repo: str, tag_name: str, message: str = "", action: str = "create") -> dict:
    """Create or manage git tags.

    Args:
        repo: Git repo path.
        tag_name: Tag name.
        message: Tag annotation message.
        action: 'create', 'list', 'delete'.
    """
    import subprocess
    result: dict = {"repo": repo, "tag": tag_name, "action": action}
    if not _is_git_repo(repo):
        result["status"] = "skipped"
        result["message"] = "No .git in repo."
        return result

    try:
        if action == "create":
            if message:
                out = subprocess.run(["git", "tag", "-a", tag_name, "-m", message],
                                     cwd=repo, capture_output=True, text=True, timeout=10)
            else:
                out = subprocess.run(["git", "tag", tag_name],
                                     cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        elif action == "list":
            out = subprocess.run(["git", "tag", "-l", "--sort=-creatordate"],
                                 cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok"
            result["tags"] = out.stdout.strip()
        elif action == "delete":
            out = subprocess.run(["git", "tag", "-d", tag_name],
                                 cwd=repo, capture_output=True, text=True, timeout=10)
            result["status"] = "ok" if out.returncode == 0 else "failed"
            result["output"] = (out.stdout[:300] + out.stderr[:300])
        else:
            result["status"] = "error"
            result["message"] = f"Unknown action: {action}"
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)
    return result


# ─── Drift Detection ─────────────────────────────────────────────────────────


def _get_repos(plan: dict, fallback_repo: str | None = None) -> list[str]:
    """Normalize repo/repos to a list.

    Fallback chain:
      1. plan['repos'] (list)
      2. plan['repo'] (single string)
      3. fallback_repo parameter (from tool args or env)
      4. Current working directory if it has a .git
      5. Empty list
    """
    repos = plan.get("repos", [])
    if isinstance(repos, list) and repos:
        return repos
    single = plan.get("repo", "")
    if single:
        return [single]
    if fallback_repo is not None:
        if fallback_repo:
            return [fallback_repo]
        return []
    cwd = os.getcwd()
    if _is_git_repo(cwd):
        return [cwd]
    return []


def check_drift_report() -> dict:
    """Drift-Bericht: welche Dateien sind geaendert, die der Task nicht nennt?

    ``git status --porcelain`` statt ``git diff --name-only HEAD``: Letzteres
    sieht neue (untracked) Dateien nicht — genau die entstehen aber, wenn ein
    Task eine neue Datei anlegt (Bughunt 2026-11-22, P2/B-2).

    Returns:
        {"checked": bool, "files": [...], "reason": str, "repos": [...]}
        ``checked=False`` heisst: es wurde NICHTS geprueft (kein Plan, kein
        aktueller Task, kein Git-Repo). Frueher war das von "kein Drift"
        ununterscheidbar, weil beide ``[]`` lieferten.
    """
    plan = _get_active_plan()
    if not plan:
        return {"checked": False, "files": [], "reason": "Kein aktiver Plan."}

    tid = plan.get("current_task")
    if not tid:
        return {"checked": False, "files": [], "reason": "Kein aktueller Task im Plan."}

    task = plan["tasks"].get(tid)
    if not task:
        return {"checked": False, "files": [], "reason": f"Task '{tid}' nicht im Plan."}

    repos = _get_repos(plan)
    if not repos:
        return {
            "checked": False, "files": [], "repos": [],
            "reason": "Kein Git-Repo (plan.repo/plan.repos leer, kein .git im cwd).",
        }

    import subprocess

    allowed = set(task.get("files", []))
    unplanned: list[str] = []
    checked_repos: list[str] = []
    drift_errors: list[str] = []
    for repo in repos:
        if not _is_git_repo(repo):
            continue
        checked_repos.append(repo)
        try:
            result = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=repo, capture_output=True, text=True, timeout=10,
            )
        except Exception as e:
            logger.warning("Drift check failed for repo %s: %s", repo, e)
            drift_errors.append(f"{repo}: {e}")
            continue
        if result.returncode != 0:
            # Ein kaputtes .git lieferte rc!=0 und damit "checked=True, files=[]"
            # — der Drift-Gate in plan_complete blieb offen (Bughunt R14, P3).
            drift_errors.append(f"{repo}: {(result.stderr or '').strip()[:150]}")
            continue
        for line in result.stdout.splitlines():
            if len(line) < 4:
                continue
            path = line[3:].strip()
            if " -> " in path:  # Rename: der neue Pfad zaehlt
                path = path.split(" -> ")[-1]
            path = path.strip('"')
            if path and path not in allowed:
                # Untracked Verzeichnisse erscheinen als "dir/", erlaubte
                # Dateien als "dir/file.py" — der Sammel-Eintrag ist kein
                # Drift, wenn er eine erlaubte Datei enthaelt (Bughunt R15-B18).
                if path.endswith("/") and any(a.startswith(path) for a in allowed):
                    continue
                unplanned.append(path)

    if not checked_repos:
        return {
            "checked": False, "files": [], "repos": [], "errors": drift_errors,
            "reason": "Keines der konfigurierten Repos ist ein Git-Repository.",
        }

    if drift_errors and not unplanned:
        return {
            "checked": False, "files": [], "repos": checked_repos,
            "errors": drift_errors,
            "reason": "git status fehlgeschlagen: " + "; ".join(drift_errors)[:300],
        }

    return {
        "checked": True,
        "files": sorted(set(unplanned)),
        "errors": drift_errors,
        "reason": "",
        "repos": checked_repos,
    }


def check_drift() -> list:
    """Compare git diff against current task's files (nur die Dateiliste)."""
    return check_drift_report()["files"]


# ─── Alias ─────────────────────────────────────────────────────────────────────

auto_commit_task = auto_commit


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════


def plan_verify_tool(args: dict, **kwargs) -> str:
    """Check for drift: unplanned changes compared to the current plan."""
    current = plan_core.get_current_task()
    if not current:
        return fmt_info("No active plan.")

    # Der Report traegt, ob ueberhaupt geprueft wurde. check_drift() liefert nur
    # die Dateiliste; ein Lauf ohne Git-Repo kam damit als "clean" heraus
    # (Bughunt R15-B6).
    report = plan_core.check_drift_report()
    if not report.get("checked", True):
        return fmt_ok({
            "status": "unchecked",
            "plan_id": current["plan_id"],
            "task_id": current["task_id"],
            "message": "Drift nicht geprüft — keine Aussage über ungeplante Änderungen.",
            "reason": report.get("reason", ""),
            "repos": report.get("repos", []),
            "errors": report.get("errors", []),
        })

    drift = report.get("files", [])
    if not drift:
        return fmt_ok({
            "status": "clean",
            "plan_id": current["plan_id"],
            "task_id": current["task_id"],
            "message": "Keine ungeplanten Änderungen.",
        })

    return fmt_ok({
        "status": "drift_detected",
        "plan_id": current["plan_id"],
        "task_id": current["task_id"],
        "unplanned_files": drift,
        "suggestion": "plan_update(task_id, {files: [...]}) oder Änderungen reverten.",
    })
