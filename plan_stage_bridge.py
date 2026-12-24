"""plan_stage_bridge.py — duenner Kompatibilitaets-Adapter plan_follow <-> plan_stage.

Oeffentliche Namen bleiben fuer Aufrufer und Tests erhalten; die Logik lebt in
plan_stage/ (state, gates, tool). Diese Datei uebersetzt nur noch Fehler in
StageBridgeError, bewacht Test-Writes und reicht den Plan-Loader (monkeypatchbar)
sowie den Git-HEAD-Helfer an den Stage-Lebenszyklus durch.

  * State-Pfad: $STAGE_GATE_DATA_DIR/<plan_id|manual>/<task_id>/state.json
  * Grade (S/M/L) und Code-/Opt-out-Regel wie plan_stage.tool
  * init/repair/sync/activate des Stage-States fuer Plan-Tasks
  * Summary, Banner-Zeile und Blockade-Text fuer plan_hooks / plan_complete
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from .plan_stage.gates import (
    _VERIFY_CD_RE,  # noqa: F401 — Kompatibilitaets-Attribut
    _expand,  # noqa: F401 — Kompatibilitaets-Attribut
    _git_toplevel,  # noqa: F401 — Kompatibilitaets-Attribut
    resolve_repo,
)
from .plan_stage.gates import git_head as _git_head
from .plan_stage.gates import (
    normalize_files as _normalize_files,
)
from .plan_stage.gates import (
    repair_existing_state as _tool_repair,
)
from .plan_stage.paths import MANUAL_SCOPE
from .plan_stage.paths import data_dir as _paths_data_dir
from .plan_stage.paths import state_path as _paths_state_path
from .plan_stage.state import (
    GRADE_STAGES,
    GRADES,
    STATE_VERSION,
    STATUSES,
    _locked,  # noqa: F401 — Kompatibilitaets-Attribut
    _tmp_suffix,  # noqa: F401 — Kompatibilitaets-Attribut
    _write_unlocked,  # noqa: F401 — Kompatibilitaets-Attribut
)
from .plan_stage.state import (
    StageError as _StageError,
)
from .plan_stage.state import create_state as _create_state
from .plan_stage.state import migrate_state as _migrate_state  # noqa: F401 — Kompatibilitaets-Attribut
from .plan_stage.state import mutate_state_file as _state_mutate
from .plan_stage.state import now_iso as _now_iso  # noqa: F401 — Kompatibilitaets-Attribut
from .plan_stage.state import read_state_file as _state_read_file
from .plan_stage.state import save_state as _state_save_state
from .plan_stage.state import str_list as _str_list
from .plan_stage.state import validate_ids as _state_validate_ids
from .plan_stage.state import validate_state as _state_validate_state
from .plan_stage.tool import (
    CODE_KINDS,
    OFF_KINDS,
    _has_activate_marker,  # noqa: F401 — Kompatibilitaets-Attribut
    _no_repo_gate_passed,  # noqa: F401 — Kompatibilitaets-Attribut
    _plan_running_ids,  # noqa: F401 — Kompatibilitaets-Attribut
    _sync_active_pointer,  # noqa: F401 — Kompatibilitaets-Attribut
    _untouched_state,  # noqa: F401 — Kompatibilitaets-Attribut
    grade_for_task,
    is_code_task,
    is_stage_blocking,
    next_step,
    stage_banner_line,
    stage_block_reason,
    stage_summary,
)
from .plan_stage.tool import activate_plan as _tool_activate_plan
from .plan_stage.tool import ensure_stage_state as _tool_ensure_stage_state
from .plan_stage.tool import sync_stage_state as _tool_sync_stage_state
from .plan_stage.tool import write_briefing as _write_briefing  # noqa: F401 — Kompatibilitaets-Attribut

logger = logging.getLogger("plan_follow.stage_bridge")

GUARD_ENV = "PLAN_FOLLOW_TEST_GUARD"
# Beim Import eingefroren, damit ein Test, der Path.home() monkeypatcht, den
# Guard nicht entwaffnet (Muster: tools/paths.py).
_PROTECTED_PLUGIN_DATA: Path = (Path.home() / ".hermes" / "plugin-data").resolve()


class StageBridgeError(Exception):
    """Ungueltige IDs, kaputter/ungueltiger State oder fehlende Task-ID."""


def _bridge_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except _StageError as exc:
        raise StageBridgeError(str(exc)) from exc


# ─── Pfade ────────────────────────────────────────────────────────────────────

def stage_data_dir() -> Path:
    """Datenwurzel des Stage-States (eine Aufloesung mit plan_stage/paths, env-testbar)."""
    return _paths_data_dir()


def validate_ids(plan_id: str | None = None, task_id: str | None = None) -> None:
    """Verhindert Pfad-Ausbruch ueber plan_id/task_id (nur einfache Pfadkomponenten)."""
    _bridge_call(_state_validate_ids, plan_id, task_id)


def stage_state_path(plan_id: str | None, task_id: str) -> Path:
    validate_ids(plan_id, task_id)
    if not str(task_id or "").strip():
        raise StageBridgeError("task_id fehlt")
    return _paths_state_path(plan_id, str(task_id))


def stage_task_dir(plan_id: str | None, task_id: str) -> Path:
    return stage_state_path(plan_id, task_id).parent


def normalize_files(repo: str, files: list[str] | None) -> list[str]:
    """plan_stage.gates.normalize_files — eine Implementierung fuer Gate und Bruecke."""
    return _normalize_files(files, repo)


# ─── State-Schema ────────────────────────────────────────────────────────────

def validate_state(state: Any) -> None:
    """Prueft die Pflichtfelder des Stage-Schemas (wie plan_stage.state.validate_state)."""
    if isinstance(state, dict) and not str(state.get("task_id") or "").strip():
        raise StageBridgeError("State ungueltig: task_id fehlt")
    _bridge_call(_state_validate_state, state)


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
    """Initialer Stage-State im Format von plan_stage.state.create_state (version 1)."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise StageBridgeError("task_id fehlt")
    grade = str(grade or "").upper()
    if grade not in GRADE_STAGES:
        raise StageBridgeError(f"Unbekannte Grade {grade!r} (erlaubt: {', '.join(GRADES)})")
    if status not in STATUSES:
        raise StageBridgeError(f"Unbekannter Status {status!r} (erlaubt: {', '.join(STATUSES)})")

    def _create() -> dict[str, Any]:
        validate_ids(plan_id, task_id)
        return _create_state(
            task_id,
            plan_id=plan_id,
            grade=grade,
            goal=goal or "",
            files=_str_list(files),
            globs=_str_list(globs),
            verify=verify or "",
            repo=repo or "",
            status=status,
            base_head=base_head,
        )

    state = _bridge_call(_create)
    validate_state(state)
    return state


# ─── Lesen / Schreiben ───────────────────────────────────────────────────────

def _read_state_file(path: Path) -> dict[str, Any] | None:
    return _bridge_call(_state_read_file, path)


def read_stage_state(plan_id: str | None, task_id: str) -> dict[str, Any] | None:
    """Liest den Stage-State eines Tasks; None wenn keiner existiert.

    Kaputte Dateien und Fremdformate werfen StageBridgeError (nie still None).
    Seit R17-A5 wird auch validiert: ein manipuliertes dict mit ``status: "done"``
    darf die Stage-Blockade in plan_complete nicht umgehen.
    """
    state = _read_state_file(stage_state_path(plan_id, task_id))
    if state is None:
        return None
    validate_state(state)
    return state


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
    _state_save_state(state)
    return path


# ─── Plan-Loader + Lebenszyklus-Wrapper ──────────────────────────────────────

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


def ensure_stage_state(
    plan_id: str | None, task: dict[str, Any], *, repo: str = ""
) -> dict[str, Any] | None:
    """Legt fuer einen Code-Task den initialen Stage-State an (idempotent)."""
    return _bridge_call(
        _tool_ensure_stage_state, plan_id, task, repo=repo,
        load_plan=_load_plan_safe, git_head_fn=_git_head, guard=_assert_writable,
    )


def sync_stage_state(
    plan_id: str | None,
    task: dict[str, Any],
    *,
    repo: str = "",
    sync_active: bool = True,
) -> dict[str, Any] | None:
    """Uebernimmt Aenderungen des Plan-Tasks monoton in einen vorhandenen Stage-State."""
    return _bridge_call(
        _tool_sync_stage_state, plan_id, task, repo=repo, sync_active=sync_active,
        load_plan=_load_plan_safe, git_head_fn=_git_head, guard=_assert_writable,
    )


def activate_plan(
    plan_id: str | None, repo: str = "", sync_active: bool = True
) -> list[str]:
    """Aktiviert Stage-States passend zum Plan-Task-Lebenszyklus (idempotent)."""
    return _tool_activate_plan(
        plan_id, repo=repo, sync_active=sync_active,
        load_plan=_load_plan_safe, git_head_fn=_git_head,
        ensure_fn=ensure_stage_state, guard=_assert_writable,
    )


def _mutate_state_file(
    plan_id: str | None, task_id: str, mutate, sync_active: bool = True
) -> dict[str, Any] | None:
    """Locked Read-Mutate-Write eines vorhandenen States; None wenn keine Datei existiert."""
    return _state_mutate(
        stage_state_path(plan_id, task_id), mutate,
        guard=_assert_writable, sync_active=sync_active,
    )


def _repair_existing_state(
    state: dict[str, Any], repo: str = "", task: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Legacy-State (repo leer, files absolut) reparieren; Rueckgabe: neuer State oder None."""
    return _tool_repair(state, repo, task, git_head_fn=_git_head)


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
