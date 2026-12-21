"""plan_stage_bridge.py — Bruecke plan_follow <-> agentiker-stage (Phase 1).

Die Bruecke macht den Stage-State (agentiker-stage, State-Version 1) im
plan_follow-Prozess nutzbar, ohne Code zwischen den Plugins zu verschieben.
Phase 2 zieht den Stage-Code als plan_stage/ hierher und loest diese Datei ab.

  * liest den Stage-State unter
      $STAGE_GATE_DATA_DIR/<plan_id|manual>/<task_id>/state.json
      (Default: $HERMES_HOME/plugin-data/agentiker-stage)
  * leitet Grade (S/M/L) und die Code-/Opt-out-Regel deterministisch aus dem
    plan_follow-Task ab (gleiche Regel wie stage._grade_from_plan_task)
  * legt den initialen State im selben JSON-Format wie stage.state.create_state
    an (ensure_stage_state), atomar unter demselben .lock-Schema wie stage
  * liefert Summary, Banner-Zeile und Blockade-Text fuer plan_hooks /
    plan_complete

Vertrag und Entscheidungen: docs/STAGE_BRIDGE.md.

Der plan_follow-Task bleibt die Quelle der Task-Deklaration (files, verify,
kind, review_profile), der Stage-State ist die Quelle des Stufen-Fortschritts.
Beide werden nicht in einer Datei gefuehrt, teilen aber das Schema (version=1).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("plan_follow.stage_bridge")

MANUAL_SCOPE = "manual"
STATE_VERSION = 1

GRADE_STAGES: dict[str, tuple[str, ...]] = {
    "S": ("implement", "verify"),
    "M": ("understand", "implement", "verify", "review"),
    "L": ("understand", "design", "implement", "verify", "review", "release"),
}
GRADES = tuple(GRADE_STAGES)
STATUSES = ("pending", "active", "done", "aborted")

# kind-Werte, die Code-Arbeit sind -> Stage automatisch an (auch ohne verify).
CODE_KINDS: frozenset[str] = frozenset({
    "feature", "fix", "bugfix", "refactor", "refactoring", "code", "implementation",
    "test", "testing", "release", "deploy", "infrastructure",
})
# kind-Werte, die ohne Stage laufen (Opt-out per Konvention).
OFF_KINDS: frozenset[str] = frozenset({
    "docs", "documentation", "research", "analysis", "spec", "ops",
    "review", "plan", "report",
})

# Grade-Mapping wie stage/tool.py:_grade_from_plan_task (bewusst 1:1).
_GRADE_L_KINDS = frozenset({"release", "deploy", "infrastructure"})
_GRADE_M_KINDS = frozenset({
    "feature", "fix", "bugfix", "refactor", "refactoring", "code", "implementation",
    "test", "testing",
})
_GRADE_M_PROFILES = frozenset({"unit-test", "api-route", "ui-component", "security"})

GUARD_ENV = "PLAN_FOLLOW_TEST_GUARD"
# Beim Import eingefroren, damit ein Test, der Path.home() monkeypatcht, den
# Guard nicht entwaffnet (Muster: tools/paths.py).
_PROTECTED_PLUGIN_DATA: Path = (Path.home() / ".hermes" / "plugin-data").resolve()


class StageBridgeError(Exception):
    """Ungueltige IDs, kaputter/ungueltiger State oder fehlende Task-ID."""


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─── Pfade ────────────────────────────────────────────────────────────────────

def stage_data_dir() -> Path:
    """Datenwurzel des Stage-States (zur Laufzeit aufgeloest, testbar per Env)."""
    raw = os.environ.get("STAGE_GATE_DATA_DIR")
    if raw:
        return Path(raw).expanduser()
    hermes_home = os.environ.get("HERMES_HOME")
    base = Path(hermes_home).expanduser() if hermes_home else Path.home() / ".hermes"
    return base / "plugin-data" / "agentiker-stage"


def validate_ids(plan_id: str | None = None, task_id: str | None = None) -> None:
    """Verhindert Pfad-Ausbruch ueber plan_id/task_id (nur einfache Pfadkomponenten)."""
    for label, value in (("plan_id", plan_id), ("task_id", task_id)):
        if value is None or value == "":
            continue
        text = str(value)
        if not text.strip() or text in (".", "..") or any(ch in text for ch in ("/", "\\", "\x00")):
            raise StageBridgeError(f"ungueltige {label}: {text!r}")


def stage_state_path(plan_id: str | None, task_id: str) -> Path:
    validate_ids(plan_id, task_id)
    if not str(task_id or "").strip():
        raise StageBridgeError("task_id fehlt")
    scope = plan_id or MANUAL_SCOPE
    return stage_data_dir() / scope / str(task_id) / "state.json"


def stage_task_dir(plan_id: str | None, task_id: str) -> Path:
    return stage_state_path(plan_id, task_id).parent


# ─── Regeln: Grade und Code-/Opt-out ──────────────────────────────────────────

def grade_for_task(task: dict[str, Any]) -> str:
    """Plan-Task -> Grade (S/M/L). Port von stage/tool.py:_grade_from_plan_task."""
    kind = str(task.get("kind") or "").strip().lower()
    profile = str(task.get("review_profile") or "none").strip().lower()
    if profile == "full" or kind in _GRADE_L_KINDS:
        return "L"
    if profile in _GRADE_M_PROFILES or kind in _GRADE_M_KINDS:
        return "M"
    return "S"


def is_code_task(task: dict[str, Any]) -> bool:
    """Entscheidet, ob fuer einen Task automatisch ein Stage-State entsteht.

    Opt-out-Regel (Entscheidung 2026-12-20):
      * task["stage"] is False        -> nie
      * kind in OFF_KINDS             -> nie (docs/research/analysis/spec/ops)
      * kind in CODE_KINDS            -> ja
      * kind fehlt/unbekannt          -> nur mit nicht-leerem verify
        (ein Task ohne verify ist nicht Gate-faehig und wuerde sonst am
        verify-Gate haengenbleiben)
    """
    if not isinstance(task, dict):
        return False
    if task.get("stage") is False:
        return False
    kind = str(task.get("kind") or "").strip().lower()
    if kind in OFF_KINDS:
        return False
    if kind in CODE_KINDS:
        return True
    return bool(str(task.get("verify") or "").strip())


# ─── State-Schema (wie agentiker-stage, version 1) ────────────────────────────

def validate_state(state: Any) -> None:
    """Prueft die Pflichtfelder des Stage-Schemas (wie stage.state.validate_state)."""
    if not isinstance(state, dict):
        raise StageBridgeError("State ist kein JSON-Objekt")
    required = ("task_id", "grade", "stages", "stage", "status", "files", "globs", "gates", "history")
    missing = [key for key in required if key not in state]
    if missing:
        raise StageBridgeError(f"State ungueltig: Feld(er) fehlen: {', '.join(missing)}")
    if not str(state.get("task_id") or "").strip():
        raise StageBridgeError("State ungueltig: task_id fehlt")
    validate_ids(state.get("plan_id") or None, str(state.get("task_id") or ""))
    if state.get("grade") not in GRADE_STAGES:
        raise StageBridgeError(f"State ungueltig: grade {state.get('grade')!r}")
    if state.get("status") not in STATUSES:
        raise StageBridgeError(f"State ungueltig: status {state.get('status')!r}")
    if not isinstance(state.get("stages"), list):
        raise StageBridgeError("State ungueltig: stages ist keine Liste")
    if list(state["stages"]) != list(GRADE_STAGES[state["grade"]]):
        raise StageBridgeError("State ungueltig: stages passt nicht zur grade")
    if state.get("stage") not in state["stages"] and state.get("status") == "active":
        raise StageBridgeError(f"State ungueltig: stage {state.get('stage')!r} nicht in stages")
    if not isinstance(state.get("files"), list) or not isinstance(state.get("globs"), list):
        raise StageBridgeError("State ungueltig: files/globs muessen Listen sein")
    if state.get("base_head") is not None and not isinstance(state.get("base_head"), str):
        raise StageBridgeError("State ungueltig: base_head muss String oder null sein")
    if not isinstance(state.get("gates"), dict):
        raise StageBridgeError("State ungueltig: gates ist kein Objekt")
    if not isinstance(state.get("history"), list):
        raise StageBridgeError("State ungueltig: history ist keine Liste")


def _str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []


def build_initial_state(
    plan_id: str | None,
    task_id: str,
    *,
    grade: str = "M",
    goal: str = "",
    files: list[str] | None = None,
    globs: list[str] | None = None,
    verify: str = "",
    repo: str = "",
    base_head: str | None = None,
    status: str = "active",
) -> dict[str, Any]:
    """Initialer Stage-State im Format von stage.state.create_state (version 1)."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise StageBridgeError("task_id fehlt")
    task_id = task_id.strip()
    grade = str(grade or "").upper()
    if grade not in GRADE_STAGES:
        raise StageBridgeError(f"Unbekannte Grade {grade!r} (erlaubt: {', '.join(GRADES)})")
    if status not in STATUSES:
        raise StageBridgeError(f"Unbekannter Status {status!r} (erlaubt: {', '.join(STATUSES)})")
    validate_ids(plan_id, task_id)
    stages = list(GRADE_STAGES[grade])
    ts = _now_iso()
    state: dict[str, Any] = {
        "version": STATE_VERSION,
        "task_id": task_id,
        "plan_id": plan_id or None,
        "grade": grade,
        "stages": stages,
        "stage": stages[0],
        "status": status,
        "goal": goal or "",
        "files": _str_list(files),
        "globs": _str_list(globs),
        "verify": verify or "",
        "repo": repo or "",
        "base_head": base_head,
        "gates": {},
        "gate_fingerprint": None,
        "stale": False,
        "stale_reason": None,
        "reviews": [],
        "history": [{"at": ts, "by": "start", "from": None, "to": stages[0], "reason": None}],
        "created_at": ts,
        "updated_at": ts,
    }
    validate_state(state)
    return state


# ─── Lesen / Schreiben (atomar, gleiches .lock-Schema wie stage) ──────────────

def _read_state_file(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StageBridgeError(f"Stage-State nicht lesbar ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise StageBridgeError(f"Stage-State ungueltig ({path}): kein JSON-Objekt")
    return data


def read_stage_state(plan_id: str | None, task_id: str) -> dict[str, Any] | None:
    """Liest den Stage-State eines Tasks; None wenn keiner existiert.

    Kaputte Dateien und Fremdformate werfen StageBridgeError (nie still None).
    """
    return _read_state_file(stage_state_path(plan_id, task_id))


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".lock").open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _tmp_suffix() -> str:
    return f"{os.getpid()}.{threading.get_ident()}.{time.monotonic_ns()}"


def _write_unlocked(state: dict[str, Any], path: Path) -> Path:
    """Atomarer Write im bereits gehaltenen Task-Lock."""
    tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def guard_enabled() -> bool:
    """True, wenn der Test-Write-Guard der Suite aktiv ist."""
    return os.environ.get(GUARD_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _assert_writable(path: Path) -> None:
    """Verhindert Stage-State-Writes in echte Produktionsdaten aus Testlaeufen."""
    if not guard_enabled():
        return
    try:
        resolved = Path(path).resolve()
    except OSError:
        return
    if resolved == _PROTECTED_PLUGIN_DATA or _PROTECTED_PLUGIN_DATA in resolved.parents:
        raise RuntimeError(
            f"Write-Guard aktiv ({GUARD_ENV}=1): Stage-State unter Produktionsdaten blockiert: {path}. "
            "Tests muessen STAGE_GATE_DATA_DIR auf ein temporaeres Verzeichnis setzen."
        )


def save_stage_state(state: dict[str, Any]) -> Path:
    """Validiert und schreibt den State atomar unter dem Task-Lock."""
    validate_state(state)
    path = stage_state_path(state.get("plan_id") or None, str(state.get("task_id") or ""))
    _assert_writable(path)
    with _locked(path):
        _write_unlocked(state, path)
    return path


def _git_head(repo: str) -> str | None:
    """HEAD-SHA als base_head (None, wenn kein Repo/Commit) — wie stage.gates.git_head."""
    if not repo or not Path(repo).is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", repo, "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    head = (proc.stdout or "").strip()
    return head if proc.returncode == 0 and head else None


_VERIFY_CD_RE = re.compile(
    r"""(?:^|[;&|(\n]|\$\()\s*cd\s+(?:"([^"]+)"|'([^']+)'|([^\s&;|)]+))"""
)


def _expand(path: str | Path) -> Path | None:
    """Path.expanduser ohne RuntimeError bei unbekanntem ~user."""
    try:
        return Path(path).expanduser()
    except (RuntimeError, OSError, ValueError):
        return None


def _git_toplevel(path: Path) -> str:
    """Repo-Wurzel (Verzeichnis mit .git) oberhalb von path; '' wenn keine."""
    candidate = _expand(path)
    if candidate is None:
        return ""
    try:
        dirs = [candidate] if candidate.is_dir() else []
        dirs.extend(candidate.parents)
    except OSError:
        return ""
    for directory in dirs:
        try:
            if directory.is_dir() and (directory / ".git").exists():
                return str(directory.resolve())
        except OSError:
            continue
    return ""


def resolve_repo(repo: str | None, task: dict[str, Any] | None = None) -> str:
    """Repo fuer einen Task: Argument > task.repo > git-Toplevel der files > `cd` in verify.

    Ein expliziter Pfad wird expandiert, relative Pfade werden gegen cwd absolut
    gemacht; existiert das Verzeichnis nicht, wird aus den Task-Daten weitergesucht.
    """
    task = task or {}
    for raw in (repo, task.get("repo")):
        explicit_raw = str(raw or "").strip()
        if not explicit_raw:
            continue
        explicit = _expand(explicit_raw)
        if explicit is None:
            continue
        if not explicit.is_absolute():
            explicit = Path.cwd() / explicit
        if explicit.is_dir():
            return str(explicit.resolve())
    for raw in _str_list(task.get("files")):
        path = _expand(str(raw))
        if path is not None and path.is_absolute():
            top = _git_toplevel(path)
            if top:
                return top
    for match in _VERIFY_CD_RE.finditer(str(task.get("verify") or "")):
        raw = next((g for g in match.groups() if g), "")
        path = _expand(raw)
        if path is None:
            continue
        if not path.is_absolute():
            continue
        top = _git_toplevel(path)
        if top:
            return top
    return ""


def normalize_files(repo: str, files: list[str] | None) -> list[str]:
    """plan_stage.gates.normalize_files — eine Implementierung fuer Gate und Bruecke."""
    from .plan_stage.gates import normalize_files as _normalize

    return _normalize(files, repo)


def _write_briefing(state: dict[str, Any], folder: Path) -> None:
    """BRIEFING.md beim Anlegen schreiben (Deliverables sichtbar ohne extra op)."""
    try:
        from .plan_stage.brief import render_brief

        path = folder / "BRIEFING.md"
        tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
        tmp.write_text(render_brief(state), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:  # noqa: BLE001 — Briefing ist Komfort, nie blockierend
        logger.warning("stage_bridge: BRIEFING.md nicht geschrieben: %s", exc)


def _load_plan_safe(plan_id: str | None) -> dict[str, Any] | None:
    """Plan-Dict von plan_follow lesen (None ohne Plan/bei Fehler — Bruecke bleibt nutzbar)."""
    if not plan_id:
        return None
    try:
        from . import plan_core as _pc

        plan = _pc._load_plan(plan_id)
    except Exception:  # noqa: BLE001 — kein harter Fehler in der Bruecke
        return None
    return plan if isinstance(plan, dict) else None


def _plan_running_ids(plan: dict[str, Any] | None) -> set[str]:
    """Task-IDs, die laut plan_follow laufen: current_task + alle status=in_progress."""
    if not isinstance(plan, dict):
        return set()
    ids: set[str] = set()
    current = str(plan.get("current_task") or "").strip()
    if current:
        ids.add(current)
    tasks = plan.get("tasks")
    if isinstance(tasks, dict):
        for tid, task in tasks.items():
            if isinstance(task, dict) and task.get("status") == "in_progress":
                ids.add(str(tid))
    return ids


def _no_repo_gate_passed(state: dict[str, Any]) -> bool:
    """True, solange kein repo-abhaengiges Gate (implement/verify/review/release) gruen ist."""
    if int(state.get("backs") or 0) > 0:
        return False
    gates = state.get("gates") or {}
    passed = {
        str(name) for name, entry in gates.items()
        if isinstance(entry, dict) and entry.get("status") == "pass"
    }
    return passed <= {"understand", "design"}


def _untouched_state(state: dict[str, Any]) -> bool:
    """Aktiver State ohne jeden gruenen Gate-Lauf und ohne Steuer-Ereignisse (demotierbar)."""
    if not _no_repo_gate_passed(state):
        return False
    if any(isinstance(e, dict) and e.get("status") == "pass" for e in (state.get("gates") or {}).values()):
        return False
    allowed = {"start", "repair", "lead", "activate", "lifecycle"}
    return all(
        str(entry.get("by") or "") in allowed
        for entry in (state.get("history") or [])
        if isinstance(entry, dict)
    )


def _sync_active_pointer(state: dict[str, Any]) -> None:
    """active.json (Fallback-Pointer) auf einen aktiven State synchronisieren."""
    try:
        from .plan_stage.state import _sync_active

        _sync_active(state)
    except Exception:  # noqa: BLE001 — Pointer ist Komfort, nie blockierend
        logger.debug("stage_bridge: active.json nicht synchronisiert", exc_info=True)


def _has_activate_marker(state: dict[str, Any]) -> bool:
    return any(
        isinstance(entry, dict) and str(entry.get("by") or "") == "activate"
        for entry in (state.get("history") or [])
    )


def _mutate_state_file(
    plan_id: str | None, task_id: str, mutate, sync_active: bool = True
) -> dict[str, Any] | None:
    """Locked Read-Mutate-Write eines vorhandenen States; None wenn keine Datei existiert."""
    path = stage_state_path(plan_id, task_id)
    _assert_writable(path)
    if not path.exists():
        return None
    with _locked(path):
        state = _read_state_file(path)
        if not isinstance(state, dict):
            return state
        candidate = {**state}
        candidate["history"] = list(state.get("history") or [])
        try:
            changed = bool(mutate(candidate))
        except Exception as exc:  # noqa: BLE001 — Lifecycle-Mutation darf den Aufrufer nicht kippen
            logger.warning("stage_bridge: Lifecycle-Mutation %r: %s", task_id, exc)
            return state
        if not changed:
            return state
        candidate["updated_at"] = _now_iso()
        try:
            validate_state(candidate)
            _write_unlocked(candidate, path)
        except StageBridgeError as exc:
            logger.warning("stage_bridge: Lifecycle-Update verworfen (%s): %s", task_id, exc)
            return state
        if sync_active:
            _sync_active_pointer(candidate)
        return candidate


def activate_plan(plan_id: str | None, repo: str = "", sync_active: bool = True) -> list[str]:
    """Aktiviert Stage-States passend zum Plan-Task-Lebenszyklus (idempotent).

    - pending -> active fuer current_task/in_progress-Tasks (code tasks); base_head = HEAD
    - unberuehrte aktive Geschwister ohne gruenes Gate werden pending (session_id geleert)
    - aktive Tasks ohne `activate`-Marker und ohne repo-abhaengiges Gate: einmaliger
      Legacy-Nachzug des base_head (0.6.0/0.6.1 hatte ihn beim Plan-Create fixiert);
      danach nie wieder (WIP-Commits verschieben den Task-Start-Baseline nicht)
    - active.json zeigt danach auf einen aktiven Task dieser Gruppe (nur sync_active=True;
      fremde Plaene duerfen den globalen Pointer nicht umbiegen)
    Fehler einzelner States blockieren nicht (logger.warning). Rueckgabe: aktive task_ids.
    """
    if not plan_id:
        return []
    plan = _load_plan_safe(plan_id)
    if plan is None:
        return []
    tasks = plan.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        return []
    active_ids = _plan_running_ids(plan)
    tids = list(tasks)
    base = stage_data_dir() / plan_id
    if base.is_dir():
        for child in base.iterdir():
            if child.is_dir() and child.name not in tids and (child / "state.json").is_file():
                tids.append(child.name)
    activated: list[str] = []
    for tid in tids:
        task = tasks.get(tid)
        try:
            if tid in active_ids and isinstance(task, dict) and is_code_task({**task, "id": task.get("id") or tid}):
                task_full = {**task, "id": task.get("id") or tid}
                if ensure_stage_state(plan_id, task_full, repo=repo) is None:
                    continue

                def activate(cand: dict[str, Any]) -> bool:
                    changed = False
                    recompute_fp = False
                    reason = ""
                    if cand.get("status") == "pending":
                        cand["status"] = "active"
                        cand["base_head"] = _git_head(cand.get("repo") or repo)
                        recompute_fp = bool(cand.get("gate_fingerprint"))
                        reason = "Task-Start"
                        changed = True
                    elif cand.get("status") == "active" and not _has_activate_marker(cand):
                        # Einmalig: 0.6.0/0.6.1 setzte base_head beim Plan-Create fuer alle Tasks.
                        if _no_repo_gate_passed(cand):
                            head = _git_head(cand.get("repo") or repo)
                            if head and cand.get("base_head") != head:
                                cand["base_head"] = head
                                recompute_fp = bool(cand.get("gates") and cand.get("gate_fingerprint"))
                                reason = f"Legacy-base_head -> {head[:8]}"
                            else:
                                reason = "Task-Start bestaetigt"
                        else:
                            reason = "Task-Start (Gate bereits gruen, base_head unveraendert)"
                        changed = True
                    if not changed:
                        return False
                    cand.setdefault("history", []).append({
                        "at": _now_iso(), "by": "activate", "from": None,
                        "to": cand.get("stage"), "reason": reason,
                    })
                    if recompute_fp:
                        from .plan_stage.gates import tree_fingerprint

                        fp = tree_fingerprint(
                            cand.get("repo") or "", cand.get("files") or [],
                            cand.get("globs") or [], cand.get("base_head"),
                        )
                        cand["gate_fingerprint"] = fp
                        for entry in (cand.get("gates") or {}).values():
                            if isinstance(entry, dict) and "fingerprint" in entry:
                                entry["fingerprint"] = fp
                    return True

                updated = _mutate_state_file(plan_id, tid, activate, sync_active=sync_active)
                if updated and updated.get("status") == "active":
                    activated.append(tid)
            else:
                def demote(cand: dict[str, Any]) -> bool:
                    if cand.get("status") == "active" and _untouched_state(cand):
                        cand["status"] = "pending"
                        cand["base_head"] = None
                        cand.pop("session_id", None)
                        cand.setdefault("history", []).append({
                            "at": _now_iso(), "by": "lifecycle", "from": "active",
                            "to": "pending", "reason": "Task nicht aktuell",
                        })
                        return True
                    return False

                _mutate_state_file(plan_id, tid, demote, sync_active=sync_active)
        except Exception as exc:  # noqa: BLE001 — ein kaputter Task blockiert den Plan nicht
            logger.warning("stage_bridge: activate_plan %r: %s", tid, exc)
    if activated and sync_active:
        current = str(plan.get("current_task") or "")
        primary = current if current in activated else activated[0]
        try:
            pointer = read_stage_state(plan_id, primary)
            if pointer is not None and pointer.get("status") == "active":
                _sync_active_pointer(pointer)
        except Exception:  # noqa: BLE001 — Pointer-Sync ist best-effort
            logger.debug("stage_bridge: active.json Sync (%s) fehlgeschlagen", primary, exc_info=True)
    return activated


def _repair_existing_state(
    state: dict[str, Any], repo: str = "", task: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Legacy-State (repo leer, files absolut) reparieren; Rueckgabe: neuer State oder None.

    Erlaubt, solange kein repo-abhaengiges Gate (implement/verify/review/release)
    gruen ist. Datei-Gates (understand/design) bleiben gueltig; ein vorhandener
    gate_fingerprint wird neu berechnet.
    """
    if state.get("status") != "active":
        return None
    gates = state.get("gates") or {}
    passed = {
        str(name) for name, entry in gates.items()
        if isinstance(entry, dict) and entry.get("status") == "pass"
    }
    if not passed <= {"understand", "design"}:
        return None
    task = task if isinstance(task, dict) else {}
    candidate = {**state}
    candidate["history"] = list(state.get("history") or [])
    candidate["gates"] = {
        str(name): (dict(entry) if isinstance(entry, dict) else entry)
        for name, entry in gates.items()
    }
    repo_now = str(candidate.get("repo") or "").strip()
    files_now = _str_list(candidate.get("files"))
    merged = {
        "repo": str(task.get("repo") or "") or repo_now,
        "files": [*files_now, *_str_list(task.get("files"))],
        "verify": str(candidate.get("verify") or task.get("verify") or ""),
    }
    new_repo = resolve_repo(str(repo or ""), merged)
    if not new_repo:
        return None
    new_files = normalize_files(new_repo, files_now)
    new_base = candidate.get("base_head")
    base_backfilled = False
    if new_base is None:
        new_base = _git_head(new_repo)
        base_backfilled = new_base is not None
    if new_repo == repo_now and new_files == files_now and not base_backfilled:
        return None
    candidate["repo"] = new_repo
    candidate["files"] = new_files
    if base_backfilled:
        candidate["base_head"] = new_base
    fingerprint = None
    if passed and candidate.get("gate_fingerprint"):
        from .plan_stage.gates import tree_fingerprint

        fingerprint = tree_fingerprint(
            new_repo, new_files, list(candidate.get("globs") or []), candidate.get("base_head")
        )
        candidate["gate_fingerprint"] = fingerprint
        for name in passed:
            entry = candidate["gates"].get(name)
            if isinstance(entry, dict) and "fingerprint" in entry:
                entry["fingerprint"] = fingerprint
    candidate["history"].append({
        "at": _now_iso(), "by": "repair", "from": None, "to": candidate.get("stage"),
        "reason": "repo/files normalisiert",
    })
    candidate["updated_at"] = _now_iso()
    return candidate


def ensure_stage_state(
    plan_id: str | None,
    task: dict[str, Any],
    *,
    repo: str = "",
) -> dict[str, Any] | None:
    """Legt fuer einen Code-Task den initialen Stage-State an (idempotent).

    Rueckgabe:
      * None, wenn is_code_task(task) False ist (Opt-out/Nicht-Code-Kind) oder
        kein Repo aufloesbar ist (repo-Argument, task.repo, git-Toplevel der
        deklarierten files, fuehrendes `cd` im verify-Command)
      * existierender State (Legacy-States ohne gruenes Gate werden vorher
        repariert: repo aufgeloest, absolute files relativiert)
      * der neu geschriebene State sonst; BRIEFING.md liegt dann bereits im Task-Ordner

    Wirft StageBridgeError bei fehlender Task-ID oder ungueltigen IDs.
    """
    if not is_code_task(task):
        return None
    task_id = str(task.get("id") or task.get("task_id") or "").strip()
    if not task_id:
        raise StageBridgeError("Task ohne id — kann keinen Stage-State anlegen")
    path = stage_state_path(plan_id, task_id)
    _assert_writable(path)
    pre_repo = ""
    if not path.exists():
        pre_repo = resolve_repo(repo, task)
        if not pre_repo:
            logger.warning(
                "stage_bridge: Task %r uebersprungen — kein Repo aufloesbar (repo/files/verify)",
                task_id,
            )
            return None
    with _locked(path):
        existing = _read_state_file(path)
        if existing is not None:
            if isinstance(existing, dict):
                repaired = _repair_existing_state(existing, repo, task)
                briefing_stale = False
                if repaired is not None:
                    try:
                        validate_state(repaired)
                    except StageBridgeError as exc:
                        logger.warning("stage_bridge: Reparatur verworfen (%s): %s", task_id, exc)
                    else:
                        _write_unlocked(repaired, path)
                        existing = repaired
                        briefing_stale = True
                briefing = path.parent / "BRIEFING.md"
                if briefing_stale or not briefing.exists():
                    _write_briefing(existing, path.parent)
            return existing
        task_repo = pre_repo or resolve_repo(repo, task)
        if not task_repo:
            logger.warning(
                "stage_bridge: Task %r uebersprungen — kein Repo aufloesbar (repo/files/verify)",
                task_id,
            )
            return None
        plan = _load_plan_safe(plan_id)
        desired_status = (
            "active" if plan is None or task_id in _plan_running_ids(plan) else "pending"
        )
        state = build_initial_state(
            plan_id,
            task_id,
            grade=grade_for_task(task),
            goal=str(task.get("name") or ""),
            files=normalize_files(task_repo, _str_list(task.get("files"))),
            globs=_str_list(task.get("globs")),
            verify=str(task.get("verify") or ""),
            repo=task_repo,
            base_head=_git_head(task_repo) if desired_status == "active" else None,
            status=desired_status,
        )
        _write_unlocked(state, path)
        _write_briefing(state, path.parent)
    return state


def sync_stage_state(
    plan_id: str | None,
    task: dict[str, Any],
    *,
    repo: str = "",
    sync_active: bool = True,
) -> dict[str, Any] | None:
    """Uebernimmt Aenderungen des Plan-Tasks monoton in einen vorhandenen Stage-State (0.6.3).

    - files/globs Union, verify/goal nur wenn leer, grade nur hoch (grade_for_task)
    - Opt-out (is_code_task False: stage=false oder OFF_KIND) beendet pending/aktive
      States als `aborted` (Blockade weg); done/aborted bleiben unveraendert
    - `sync_active=False` (fremder Plan) laesst active.json unberuehrt
    Rueckgabe: apply_update-Ergebnis oder None (kein State / Task ohne id).
    """
    if not isinstance(task, dict):
        return None
    task_id = str(task.get("id") or task.get("task_id") or "").strip()
    if not task_id:
        return None
    path = stage_state_path(plan_id, task_id)
    if not path.exists():
        return None
    existing = _read_state_file(path)
    if not isinstance(existing, dict):
        return None
    task_repo = str(task.get("repo") or "") or str(repo or "")
    repo_for_norm = task_repo or str(existing.get("repo") or "")
    files = normalize_files(repo_for_norm, _str_list(task.get("files")))
    globs = _str_list(task.get("globs"))
    verify = str(task.get("verify") or "")
    goal = str(task.get("name") or task.get("goal") or "")
    grade = grade_for_task(task)
    opt_out = not is_code_task(task)
    result: dict[str, Any] = {}

    def mutate(cand: dict[str, Any]) -> bool:
        from .plan_stage.state import apply_update

        revived = False
        history = cand.get("history") or []
        last = history[-1] if isinstance(history, list) and history else None
        if (
            not opt_out
            and cand.get("status") == "aborted"
            and isinstance(last, dict)
            and last.get("by") == "opt_out"
            and str(last.get("reason") or "").startswith("opt-out (sync)")
        ):
            # Plan-Opt-out aufgehoben (stage=true / kind wieder Code): State reaktivieren.
            # Nur fuer by=opt_out aus dem Sync, nicht fuer manuelles `stage op=update opt_out=true`.
            plan_obj = _load_plan_safe(plan_id)
            running = True if plan_obj is None else task_id in _plan_running_ids(plan_obj)
            cand["status"] = "active" if running else "pending"
            if running and not cand.get("base_head"):
                cand["base_head"] = _git_head(cand.get("repo") or repo)
            cand.setdefault("history", []).append({
                "at": _now_iso(), "by": "reactivate", "from": None,
                "to": cand.get("stage"), "reason": "opt-out aufgehoben",
            })
            revived = True
        res = apply_update(
            cand, files=files, globs=globs, verify=verify, goal=goal,
            grade=grade, opt_out=opt_out, by="sync",
        )
        result.clear()
        result.update({
            "changed": revived or bool(res.get("changed")),
            "applied": (["reactivate"] if revived else []) + list(res.get("applied") or []),
            "ignored": list(res.get("ignored") or []),
        })
        return bool(result.get("changed"))

    updated = _mutate_state_file(plan_id, task_id, mutate, sync_active=sync_active)
    if updated is None:
        return None
    if result.get("changed"):
        try:
            from .plan_stage.brief import render_brief

            (path.parent / "BRIEFING.md").write_text(render_brief(updated), encoding="utf-8")
        except Exception:  # noqa: BLE001 — Briefing-Refresh ist best-effort
            logger.debug("stage_bridge: BRIEFING nach sync nicht geschrieben", exc_info=True)
    return result


# ─── Auswertung: Summary, Banner, Blockade ────────────────────────────────────

def stage_summary(state: dict[str, Any]) -> dict[str, Any]:
    """Kompakte Auswertung eines Stage-States fuer Banner und Blockade-Texte."""
    stages = list(state.get("stages") or [])
    stage = str(state.get("stage") or "")
    index = stages.index(stage) + 1 if stage in stages else 0
    gate_entry = (state.get("gates") or {}).get(stage) or {}
    gate = str(gate_entry.get("status") or "offen") if isinstance(gate_entry, dict) else "offen"
    status = str(state.get("status") or "")
    return {
        "task_id": str(state.get("task_id") or ""),
        "plan_id": state.get("plan_id"),
        "grade": state.get("grade"),
        "stage": stage,
        "index": index,
        "total": len(stages),
        "status": status,
        "stale": bool(state.get("stale")),
        "gate": gate,
        "done": status == "done",
    }


def next_step(state: dict[str, Any]) -> str:
    """Naechster stage-Op fuer den aktuellen Zustand (wie stage._next_hint)."""
    if str(state.get("status") or "") != "active":
        return str(state.get("status") or "done")
    summary = stage_summary(state)
    if summary["gate"] == "pass" and not summary["stale"]:
        return "advance"
    return "gate"


def stage_banner_line(state: dict[str, Any]) -> str:
    """Ein-Zeilen-Banner (identisches Format wie stage.brief.banner_text)."""
    summary = stage_summary(state)
    stale = " STALE" if summary["stale"] else ""
    return (
        f"[STAGE {summary['index']}/{summary['total']} {summary['stage']}] gate: {summary['gate']}{stale} | "
        f"task: {summary['task_id']} | naechster: stage op={next_step(state)} task_id={summary['task_id']}"
    )


def stage_block_reason(state: dict[str, Any] | None) -> str | None:
    """Blockade-Text fuer plan_complete oder None, wenn der Abschluss erlaubt ist.

    Blockiert nur bei aktivem Stage-State (status=active). done/aborted und
    "kein State" blockieren nicht.
    """
    if state is None:
        return None
    status = str(state.get("status") or "")
    if status in ("done", "aborted"):
        return None
    if status == "pending":
        return (
            f"Stage-Gate pending: Task {state.get('task_id')!r} ist nicht der aktuelle Plan-Task "
            "(Status pending). Abschluss erst, wenn der Task aktiv ist "
            "(current_task/in_progress in plan_follow)."
        )
    summary = stage_summary(state)
    stale = " (stale: Datei seit dem Gate geaendert)" if summary["stale"] else ""
    scope = f", plan_id={summary['plan_id']}" if summary.get("plan_id") else ""
    return (
        f"Stage-Gate offen: Task {summary['task_id']!r} steht auf Stufe "
        f"{summary['index']}/{summary['total']} {summary['stage']!r} "
        f"(Gate: {summary['gate']}{stale}). Abschluss erst nach gruenem Gate und letzter Stufe. "
        f"Naechster Schritt: stage(op={next_step(state)}, task_id={summary['task_id']}{scope}). "
        "Nicht-Code-Tasks: kind in docs/research/analysis/spec/ops/review/plan/report oder stage=false beim Anlegen."
    )


def is_stage_blocking(state: dict[str, Any] | None) -> bool:
    """True, wenn der Stage-State den Abschluss blockiert."""
    return stage_block_reason(state) is not None


__all__ = [
    "CODE_KINDS",
    "GRADES",
    "GRADE_STAGES",
    "MANUAL_SCOPE",
    "OFF_KINDS",
    "STATE_VERSION",
    "StageBridgeError",
    "activate_plan",
    "build_initial_state",
    "ensure_stage_state",
    "grade_for_task",
    "guard_enabled",
    "is_code_task",
    "is_stage_blocking",
    "next_step",
    "normalize_files",
    "read_stage_state",
    "resolve_repo",
    "save_stage_state",
    "stage_banner_line",
    "stage_block_reason",
    "stage_data_dir",
    "stage_state_path",
    "stage_summary",
    "stage_task_dir",
    "sync_stage_state",
    "validate_ids",
    "validate_state",
]
