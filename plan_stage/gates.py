"""Ausfuehrbare Gates: verify, Pfad-Ownership, stale-Fingerprint, Deliverables."""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

from .paths import task_dir
from .state import StageError, now_iso

GATE_TIMEOUT_S = float(os.environ.get("STAGE_GATE_VERIFY_TIMEOUT", "300"))

REVIEW_PASS_RE = re.compile(r"verdict\s*[:=]?\s*\**\s*(pass|ok|approved)\b", re.IGNORECASE)
REVIEW_CHANGES_RE = re.compile(r"verdict\s*[:=]?\s*\**\s*(changes|fail|failed|reject)\b", re.IGNORECASE)
# Tolerant: erste Zeile mit einem verdict-Token gewinnt, auch "Verdict (Runde 2): PASS".
_VERDICT_LINE_RE = re.compile(
    r"verdict[^\n]{0,40}?\b(pass|ok|approved|changes|fail|failed|reject)\b", re.IGNORECASE
)
_PASS_TOKENS = frozenset({"pass", "ok", "approved"})


def parse_verdict(text: str) -> tuple[str | None, str | None]:
    """(kind, token) aus REVIEW.md — kind ist 'pass', 'changes' oder None."""
    for line in text.splitlines():
        match = _VERDICT_LINE_RE.search(line)
        if match:
            token = match.group(1).lower()
            return ("pass" if token in _PASS_TOKENS else "changes"), token
    match = REVIEW_PASS_RE.search(text)
    if match:
        return "pass", match.group(1).lower()
    match = REVIEW_CHANGES_RE.search(text)
    if match:
        return "changes", match.group(1).lower()
    return None, None


_CONFIG_DEFAULTS = {"strictness": "warn", "grade": "", "verify": "", "skip_paths": []}
DEFAULT_SKIP_PATHS = (
    "__pycache__/**",
    "**/__pycache__/**",
    "*.pyc",
    ".pytest_cache/**",
    "**/.pytest_cache/**",
    ".ruff_cache/**",
    "**/.ruff_cache/**",
    ".mypy_cache/**",
    "**/.mypy_cache/**",
)


def load_config(repo: str | None) -> dict:
    """Repo-Config `<repo>/.stage.json` (optional): strictness, grade, verify, skip_paths.

    `skip_paths` erweitert die eingebauten DEFAULT_SKIP_PATHS (Python-Caches), ersetzt sie nicht.
    """
    defaults = dict(_CONFIG_DEFAULTS)
    defaults["skip_paths"] = list(DEFAULT_SKIP_PATHS)
    if not repo or not Path(repo).is_dir():
        return defaults
    path = Path(repo) / ".stage.json"
    try:
        if not path.is_file():
            return defaults
        loaded = json.loads(path.read_text(encoding="utf-8"))
        data = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return defaults
    cfg = dict(defaults)
    cfg.update({k: v for k, v in data.items() if k in _CONFIG_DEFAULTS})
    if cfg["strictness"] not in ("off", "warn", "enforce"):
        cfg["strictness"] = "warn"
    extra = cfg["skip_paths"] if isinstance(cfg["skip_paths"], list) else []
    merged: list[str] = []
    for pattern in [*DEFAULT_SKIP_PATHS, *extra]:
        text = str(pattern)
        if text and text not in merged:
            merged.append(text)
    cfg["skip_paths"] = merged
    return cfg


def filter_skipped(paths: list[str], repo: str | None) -> list[str]:
    """Filtert Pfade gegen `skip_paths` der Repo-Config (inkl. DEFAULT_SKIP_PATHS)."""
    skip = [str(p) for p in load_config(repo).get("skip_paths") or []]
    if not skip:
        return list(paths)
    return [p for p in paths if not any(fnmatch.fnmatch(p, pat) for pat in skip)]


def _git(repo: str, args: list[str], timeout: float = 20.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", repo, *args],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return proc.returncode, proc.stdout or ""


def git_head(repo: str | None) -> str | None:
    """Aktueller HEAD-SHA (fuer base_head beim Task-Start), None wenn kein Repo/Commit."""
    if not repo or not Path(repo).is_dir():
        return None
    rc, out = _git(repo, ["rev-parse", "HEAD"])
    head = out.strip()
    return head if rc == 0 and head else None


def committed_paths(repo: str | None, base_head: str | None) -> list[str]:
    """Pfade, die seit base_head committet wurden (base_head..HEAD, repo-relativ)."""
    if not repo or not base_head or not Path(repo).is_dir():
        return []
    rc, out = _git(repo, ["diff", "--name-only", f"{base_head}..HEAD"])
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def changed_paths(repo: str | None, base_head: str | None = None) -> list[str]:
    """Geaenderte Pfade: Working Tree (status --porcelain) + Commits seit base_head."""
    if not repo or not Path(repo).is_dir():
        return []
    rc, out = _git(repo, ["status", "--porcelain"])
    if rc != 0:
        return []
    paths: list[str] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        rest = line[3:].strip()
        if " -> " in rest:
            rest = rest.split(" -> ", 1)[1]
        rest = rest.strip('"')
        if rest:
            paths.append(rest)
    paths.extend(committed_paths(repo, base_head))
    return sorted(set(paths))


def untracked_paths(repo: str | None) -> list[str]:
    """Untracked Dateien (nicht ignoriert), repo-relativ."""
    if not repo or not Path(repo).is_dir():
        return []
    rc, out = _git(repo, ["ls-files", "--others", "--exclude-standard"])
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def collect_diff(repo: str, base_head: str | None, max_chars: int = 4000) -> dict:
    """Unified Diff base_head..Working Tree (sonst HEAD..WT) inkl. untracked Dateien fuer Review-Payloads."""
    if not repo or not Path(repo).is_dir():
        return {"files": [], "diff": "", "truncated": False, "bytes": 0}
    ref = base_head or "HEAD"
    rc, out = _git(repo, ["diff", ref], timeout=30.0)
    if rc != 0:
        out = ""
    untracked = filter_skipped(untracked_paths(repo), repo)
    if untracked:
        parts = [out] if out else []
        for rel in untracked[:50]:
            _, extra = _git(repo, ["diff", "--no-index", "--", os.devnull, rel], timeout=15.0)
            if extra:
                parts.append(extra)
        if len(untracked) > 50:
            parts.append(f"\n... ({len(untracked) - 50} weitere untracked Dateien nicht im Diff)\n")
        out = "".join(parts)
    truncated = len(out) > max_chars
    diff = out[:max_chars] + ("\n... (gekuerzt)\n" if truncated else "")
    return {"files": filter_skipped(changed_paths(repo, base_head), repo), "diff": diff,
            "truncated": truncated, "bytes": len(out)}


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return "missing"


def tree_fingerprint(
    repo: str | None,
    files: list[str],
    globs: list[str],
    base_head: str | None = None,
) -> str:
    """Inhalts-Fingerprint der deklarierten + geaenderten Dateien.

    Bewusst ohne HEAD-SHA: ein Commit darf die Evidence nicht stale machen.
    """
    files = normalize_files(files, repo)
    tree_skip = {
        ".git", "node_modules", ".venv", "venv", "__pycache__",
        ".pytest_cache", ".ruff_cache", ".mypy_cache",
    }
    repo_dir = Path(repo) if repo else None
    candidates: set[str] = set()
    if repo_dir is not None and repo_dir.is_dir():
        candidates.update(filter_skipped(changed_paths(str(repo_dir), base_head), str(repo_dir)))
        for glob in globs:
            for path in repo_dir.rglob("*"):
                if not path.is_file():
                    continue
                rel = path.relative_to(repo_dir).as_posix()
                if any(part in tree_skip for part in Path(rel).parts[:-1]):
                    continue
                if fnmatch.fnmatch(rel, glob):
                    candidates.add(rel)
        for rel in files:
            if (repo_dir / rel).exists():
                candidates.add(rel)
        candidates = set(filter_skipped(sorted(candidates), str(repo_dir)))
    digest = hashlib.sha1()
    for rel in sorted(candidates):
        target = (repo_dir / rel) if repo_dir is not None else Path(rel)
        digest.update(rel.encode("utf-8"))
        digest.update(b":")
        digest.update(_file_digest(target).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()[:12]


def normalize_files(files: list[str] | None, repo: str | None) -> list[str]:
    """Deklarierte Pfade: absolute Pfade innerhalb von repo -> repo-relativ (POSIX).

    Relative Pfade bleiben unveraendert (nur fuehrendes "./" faellt weg), absolute
    Pfade ausserhalb des Repos bleiben absolut (der Aufrufer sieht sie im Feedback).
    """
    out: list[str] = []
    seen: set[str] = set()
    try:
        repo_root: Path | None = None
        if repo and Path(repo).is_dir():
            repo_root = Path(repo).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        repo_root = None
    for raw in files or []:
        text = str(raw).strip()
        if not text:
            continue
        value = text
        try:
            path = Path(text).expanduser()
        except (RuntimeError, OSError, ValueError):
            path = None
        if path is not None and path.is_absolute():
            if repo_root is not None:
                try:
                    rel = path.resolve(strict=False).relative_to(repo_root)
                except (OSError, ValueError):
                    rel = None
                if rel is not None and str(rel) not in ("", "."):
                    value = rel.as_posix()
        else:
            while value.startswith("./"):
                value = value[2:]
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def allowed(rel: str, files: list[str], globs: list[str]) -> bool:
    if rel in files:
        return True
    return any(fnmatch.fnmatch(rel, pattern) for pattern in globs)


def refresh_stale(state: dict) -> bool:
    """Setzt stale, wenn sich die deklarierten/geaenderten Dateien seit dem Gate geaendert haben.

    Mutiert state (stale/stale_reason) — der Aufrufer speichert.
    """
    if state.get("stale"):
        return True
    fingerprint = state.get("gate_fingerprint")
    if not fingerprint:
        return False
    current = tree_fingerprint(
        state.get("repo") or "",
        state.get("files") or [],
        state.get("globs") or [],
        state.get("base_head"),
    )
    if current != fingerprint:
        state["stale"] = True
        state["stale_reason"] = f"Dateien seit Gate geaendert (fingerprint {fingerprint} -> {current})"
        return True
    return False


def _file_gate(state: dict, name: str) -> tuple[str, str, dict]:
    path = task_dir(state) / name
    if not path.exists():
        return "fail", f"{name} fehlt ({path})", {}
    size = path.stat().st_size
    if size == 0:
        return "fail", f"{name} ist leer", {}
    return "pass", f"{name} vorhanden", {"bytes": size}


def _implement_gate(state: dict) -> tuple[str, str, dict]:
    repo = state.get("repo") or ""
    if not repo or not Path(repo).is_dir():
        return "fail", "repo fehlt oder ungueltig (stage op=start repo=...)", {}
    files = normalize_files(state.get("files") or [], repo)
    globs = state.get("globs") or []
    changed = filter_skipped(changed_paths(repo, state.get("base_head")), repo)
    if not files and not globs:
        if changed:
            return "pass", "keine Pfad-Beschraenkung deklariert", {"changed": changed[:20]}
        return "fail", "keine Aenderung im Repo", {}
    offenders = [p for p in changed if not allowed(p, files, globs)]
    if offenders:
        return (
            "fail",
            "Pfade ausserhalb der Deklaration geaendert: " + ", ".join(offenders[:10]),
            {"offenders": offenders[:20]},
        )
    if not changed:
        return "fail", "keine Aenderung im Repo", {}
    return "pass", f"{len(changed)} geaenderte Datei(en), alle deklariert", {"changed": changed[:20]}


def _verify_timeout() -> float:
    """Timeout pro Aufruf aus STAGE_GATE_VERIFY_TIMEOUT, sonst Modul-Default."""
    raw = os.environ.get("STAGE_GATE_VERIFY_TIMEOUT")
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return GATE_TIMEOUT_S


def _verify_gate(state: dict) -> tuple[str, str, dict]:
    cmd = (state.get("verify") or "").strip()
    if not cmd:
        return "fail", "kein verify-Command gesetzt (stage op=start verify=...)", {}
    repo = state.get("repo") or ""
    if repo and not Path(repo).is_dir():
        return "fail", f"repo nicht gefunden: {repo}", {}
    timeout = _verify_timeout()
    log_path = task_dir(state) / "VERIFY.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    rc: int | None = None
    with log_path.open("w", encoding="utf-8", errors="replace") as fh:
        fh.write(f"$ {cmd}\n")
        fh.flush()
        try:
            proc = subprocess.Popen(
                ["bash", "-o", "pipefail", "-c", cmd],
                cwd=repo or None, stdout=fh, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                start_new_session=True,
            )
        except OSError as exc:
            duration = round(time.monotonic() - started, 3)
            return "fail", f"verify nicht startbar: {exc}", {
                "cmd": cmd, "exit": None, "duration_s": duration,
                "log": str(log_path), "at": now_iso(),
            }
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
    duration = round(time.monotonic() - started, 3)
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    evidence = {
        "cmd": cmd, "exit": None if timed_out else rc,
        "stdout_tail": text[-400:], "stderr_tail": "",
        "duration_s": duration, "log": str(log_path), "at": now_iso(),
    }
    if timed_out:
        return "fail", f"verify timeout ({timeout:g}s)", evidence
    if rc == 0:
        return "pass", "verify exit 0", evidence
    return "fail", f"verify exit {rc}", evidence


def _plan_review_gate(state: dict) -> tuple[str, str, dict] | None:
    """Review-Gate ueber das plan_follow-review_result (p2d, Review-Dedupe).

    Liefert (status, reason, evidence), wenn der Task zu einem Plan gehoert und
    dort ein ``review_result`` gespeichert ist (plan_review_save_result).
    None = kein plan_follow-Review vorhanden — dann bleibt der bisherige
    REVIEW.md-/Nonce-Pfad zustaendig (z. B. manuelle Stage-States).
    """
    plan_id = str(state.get("plan_id") or "").strip()
    if not plan_id:
        return None
    try:
        from .. import plan_core

        plan = plan_core._load_plan(plan_id)
        task = (plan or {}).get("tasks", {}).get(str(state.get("task_id") or ""))
    except Exception:  # noqa: BLE001 — Lesefehler = kein plan_follow-Review
        return None
    if not isinstance(task, dict):
        return None
    result = task.get("review_result")
    if not isinstance(result, dict) or not result:
        return None
    from ..tools.review import _scope_fingerprint

    status = str(result.get("status") or "").lower()
    stored_scope = result.get("scope")
    scope_ok = (not stored_scope) or stored_scope == _scope_fingerprint(task)
    evidence = {
        "source": "plan_follow",
        "status": status,
        "scope": stored_scope,
        "timestamp": result.get("timestamp"),
    }
    if status == "passed" and scope_ok:
        return "pass", "plan_follow review_result=pass", evidence
    if status == "passed":
        return "fail", "plan_follow review_result veraltet (Scope geaendert)", evidence
    return "fail", f"plan_follow review_result={status or 'unknown'}", evidence


def _review_gate(state: dict) -> tuple[str, str, dict]:
    # p2d: plan_follow-review_result hat Vorrang; der Nonce-/REVIEW.md-Pfad
    # gilt nur fuer Tasks ohne gespeichertes plan_follow-Review.
    plan_gate = _plan_review_gate(state)
    if plan_gate is not None:
        return plan_gate
    path = task_dir(state) / "REVIEW.md"
    if not path.exists():
        return "fail", "REVIEW.md fehlt (Clean-Context-Review, Verdict pass)", {}
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return "fail", "REVIEW.md ist leer", {}
    kind, token = parse_verdict(text)
    if kind == "pass":
        return "pass", f"REVIEW verdict {token}", {"bytes": len(text)}
    if kind == "changes":
        return "fail", f"REVIEW verdict {token}", {"bytes": len(text)}
    return "fail", "REVIEW.md ohne verdict", {"bytes": len(text)}


def _release_gate(state: dict) -> tuple[str, str, dict]:
    repo = state.get("repo") or ""
    entry = (state.get("gates") or {}).get("verify") or {}
    if entry.get("status") != "pass":
        return "fail", "verify-Gate nicht gruen", {}
    expected = entry.get("fingerprint")
    if not expected:
        return "fail", "verify-Evidence ohne Fingerprint — verify-Gate neu laufen lassen", {}
    current = tree_fingerprint(
        repo, state.get("files") or [], state.get("globs") or [], state.get("base_head")
    )
    if current != expected:
        return "fail", "verify-Evidence veraltet (Dateien seit verify geaendert) — verify-Gate neu", {
            "verify_fingerprint": expected, "current": current,
        }
    changed = changed_paths(repo, state.get("base_head"))
    if not any(p.endswith("CHANGELOG.md") for p in changed):
        return "fail", "CHANGELOG.md nicht geaendert", {"changed": changed[:20]}
    return "pass", "Release-Belege vorhanden (verify frisch, CHANGELOG geaendert)", {"changed": changed[:20]}


def check_gate(state: dict, stage: str) -> tuple[str, str, dict]:
    if stage == "understand":
        return _file_gate(state, "NOTES.md")
    if stage == "design":
        return _file_gate(state, "DESIGN.md")
    if stage == "implement":
        return _implement_gate(state)
    if stage == "verify":
        return _verify_gate(state)
    if stage == "review":
        return _review_gate(state)
    if stage == "release":
        return _release_gate(state)
    raise StageError(f"Unbekannte Stufe {stage!r}")


def run_gate(state: dict) -> dict:
    """Fuehrt das Gate der aktuellen Stufe aus, schreibt gates[stage] + gate_fingerprint."""
    stage = state["stage"]
    status, reason, evidence = check_gate(state, stage)
    entry = {"status": status, "reason": reason, "evidence": evidence, "at": now_iso()}
    state.setdefault("gates", {})[stage] = entry
    if status == "pass":
        fingerprint = tree_fingerprint(
            state.get("repo") or "",
            state.get("files") or [],
            state.get("globs") or [],
            state.get("base_head"),
        )
        state["gate_fingerprint"] = fingerprint
        entry["fingerprint"] = fingerprint
        state["stale"] = False
        state["stale_reason"] = None
    return entry


# ─── Verify-Dedupe (p2c) ──────────────────────────────────────────────────────


def cached_verify_pass(state: dict) -> dict | None:
    """Gruener verify-Gate-Eintrag, solange der Datei-Fingerprint aktuell ist.

    Quelle fuer die Verify-Dedupe in plan_complete (p2c): plan_follow nimmt den
    Gate-Eintrag statt den verify-Befehl ein zweites Mal zu starten. None heisst
    'nicht verfuegbar' — dann laeuft plan_core.auto_verify_task wie bisher.
    """
    entry = (state.get("gates") or {}).get("verify") or {}
    if entry.get("status") != "pass":
        return None
    expected = entry.get("fingerprint")
    if not expected:
        return None
    current = tree_fingerprint(
        state.get("repo") or "",
        state.get("files") or [],
        state.get("globs") or [],
        state.get("base_head"),
    )
    if current != expected:
        return None
    return entry


def verify_result_from_gate(entry: dict) -> dict:
    """Stage-Gate-Eintrag (verify) -> verify_result-Format von auto_verify_task."""
    evidence = entry.get("evidence") or {}
    exit_code = evidence.get("exit")
    status = "passed" if entry.get("status") == "pass" else "failed"
    return {
        "status": status,
        "exit_code": exit_code,
        "stdout": str(evidence.get("stdout_tail") or ""),
        "stderr": "",
        "source": "stage_gate",
        "deduped": True,
        "reason": str(entry.get("reason") or ""),
    }
