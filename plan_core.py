"""
plan_core.py — Re-Export Facade (Module-Split v2)

All functions have been extracted into tools/ subpackage.
This file re-exports everything for backward compatibility.

Submodules:
  tools/base.py         — Module state, persistence, session
  tools/coordination.py — fts5-Memory-Spiegel, Git, lock integration
  tools/task.py         — Task CRUD operations
  tools/status.py       — Status queries, list, progress
  tools/plan_mgmt.py    — Plan lifecycle (abort, delete, due, archive)
  tools/auto.py         — Auto-verify, auto-commit, drift
  tools/review.py       — Review helpers
  tools/health.py       — Health check
  tools/validation.py   — Plan validation
  tools/roadmap_data.py — Roadmap data functions
"""

# ─── Module State & Persistence ──────────────────────────────────────────────
# ─── Real Module-Level Attributes (for monkeypatch support) ─────────────────
# These are REAL attributes on the module, so tests can do
# monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path) and
# resolvers in tools/ will read the monkeypatched value at call time.
import os
import types
from pathlib import Path

# ─── Auto Operations ─────────────────────────────────────────────────────────

# ─── Plan-State-Spiegel (fts5-Memory) ────────────────────────────────────────

# ─── Health Check ────────────────────────────────────────────────────────────

# ─── Plan Lifecycle ──────────────────────────────────────────────────────────

# ─── Review Helpers ──────────────────────────────────────────────────────────

# ─── Roadmap Data ────────────────────────────────────────────────────────────

# ─── Status & Progress ───────────────────────────────────────────────────────

# ─── Task CRUD Operations ────────────────────────────────────────────────────

# ─── Plan Validation ─────────────────────────────────────────────────────────

# Env-Overrides: erlauben Isolation auch fuer Subprozesse/Skript-Laeufe
# (tests/conftest.py setzt sie, bevor plan_follow importiert wird).
_ENV_PLANS_DIR = os.environ.get("PLAN_FOLLOW_PLANS_DIR")
_ENV_ROADMAPS_DIR = os.environ.get("PLAN_FOLLOW_ROADMAPS_DIR")

PLANS_DIR: Path = Path(_ENV_PLANS_DIR) if _ENV_PLANS_DIR else Path.home() / ".hermes" / "plans"
PLANS_INDEX: Path = PLANS_DIR / "plans_index.json"
ARCHIVE_DIR: Path = PLANS_DIR / "archived"
ROADMAPS_DIR: Path = (
    Path(_ENV_ROADMAPS_DIR) if _ENV_ROADMAPS_DIR else Path.home() / ".hermes" / "roadmaps"
)


# ─── Backward-Compatible Dynamic Access ──────────────────────────────────────
# Tests and external code access plan_core._active_plan_id etc. via __getattr__.
# Uses PEP 562 module __getattr__ / __setattr__ (Python 3.7+).

import sys  # noqa: E402

from .tools import state as _state_mod  # noqa: E402

# ─── Sub-Module Attribute Resolution ───────────────────────────────────────
# After module split, lazy imports for backward-compatible attribute resolution.
# This mapping covers all public/private symbols from tools/* submodules that
# are still imported from plan_core by tests and internal modules.
_SUBMODULE_ATTRS = {
    # tools/base
    "_ensure_dirs": ".tools.base",
    "_get_active_plan": ".tools.base",
    "_get_cached_plan": ".tools.base",
    "_load_plan": ".tools.base",
    "_plan_path": ".tools.base",
    "_recover_plan_from_disk": ".tools.base",
    "_reset_cache": ".tools.base",
    "_save_plan": ".tools.base",
    "_update_plans_index": ".tools.base",
    "get_drift_warnings": ".tools.base",
    "get_session_id": ".tools.base",
    "get_tool_metrics": ".tools.base",
    "record_drift_warning": ".tools.base",
    "record_tool_call": ".tools.base",
    "reset_session_id": ".tools.base",
    "reset_tool_metrics": ".tools.base",
    # tools/task
    "_advance_linear": ".tools.task",
    "_advance_parallel_group": ".tools.task",
    "_find_next_in_group": ".tools.task",
    "_format_task": ".tools.task",
    "_task_from_plan": ".tools.task",
    "_tasks_from_plan": ".tools.task",
    "complete_task": ".tools.task",
    "create_plan": ".tools.task",
    "get_current_task": ".tools.task",
    "get_current_task_cached": ".tools.task",
    "get_current_task_fresh": ".tools.task",
    "plan_for_write": ".tools.base",
    "get_current_tasks": ".tools.task",
    "get_current_tasks_cached": ".tools.task",
    "set_active_plan": ".tools.task",
    "update_task": ".tools.task",
    "mutate_task": ".tools.task",
    # tools/status
    "_format_progress": ".tools.status",
    "_list_plans_from_dir": ".tools.status",
    "get_plan_status": ".tools.status",
    "list_plans": ".tools.status",
    # tools/plan_mgmt
    "abort_plan": ".tools.plan_mgmt",
    "archive_plan": ".tools.plan_mgmt",
    "delete_plan": ".tools.plan_mgmt",
    "get_task_due_info": ".tools.plan_mgmt",
    "restore_plan": ".tools.plan_mgmt",
    "select_plan": ".tools.plan_mgmt",
    "set_task_due": ".tools.plan_mgmt",
    # tools/coordination
    "_auto_lock_task_files": ".tools.coordination",
    "_auto_unlock_task_files": ".tools.coordination",
    "_git_commit_if_active": ".tools.coordination",
    "_load_plan_state_from_memory": ".tools.coordination",
    "_memory_recent_state": ".tools.coordination",
    "_memory_store": ".tools.coordination",
    "_reset_memory_cache": ".tools.coordination",
    "_save_plan_state_to_memory": ".tools.coordination",
    # tools/auto
    "_get_repos": ".tools.auto",
    "auto_commit": ".tools.auto",
    "auto_push": ".tools.auto",
    "get_git_status": ".tools.auto",
    "git_sync": ".tools.auto",
    "git_stash": ".tools.auto",
    "git_branch": ".tools.auto",
    "git_tag": ".tools.auto",
    "auto_verify_task": ".tools.auto",
    "plan_verify_cwd": ".tools.auto",
    "_validate_changes": ".tools.task",
    "_as_str_list": ".tools.task",
    "check_drift": ".tools.auto",
    "check_drift_report": ".tools.auto",
    # tools/review
    "get_task_review_state": ".tools.review",
    "is_review_passed": ".tools.review",
    "save_review_result": ".tools.review",
    # tools/health
    "_http_ok": ".tools.health",
    "_mod_available": ".tools.health",
    "health_check": ".tools.health",
    # tools/validation
    "validate_plan": ".tools.validation",
    # tools/roadmap_data
    "_list_roadmaps": ".tools.roadmap_data",
    "_load_roadmap": ".tools.roadmap_data",
    "_parse_roadmap_yaml_simple": ".tools.roadmap_data",
    "_roadmap_path": ".tools.roadmap_data",
    "_save_roadmap": ".tools.roadmap_data",
    "ROADMAPS_DIR": ".tools.roadmap_data",
}


def __getattr__(name: str):
    """Dynamic attribute access for backward compatibility.

    Handles:
      - plan_core._active_plan      → STATE.active_plan
      - plan_core._active_plan_id   → STATE.active_plan_id
      - plan_core._list_roadmaps    → tools.roadmap_data._list_roadmaps
      - plan_core._load_roadmap     → tools.roadmap_data._load_roadmap
      - plan_core._save_roadmap     → tools.roadmap_data._save_roadmap
    """
    if name == "_active_plan":
        return _state_mod.STATE.active_plan
    if name == "_active_plan_id":
        return _state_mod.STATE.active_plan_id
    if name in _SUBMODULE_ATTRS:
        mod_path = _SUBMODULE_ATTRS[name]
        # lazy import based on mod_path
        if mod_path == ".tools.roadmap_data":
            from .tools import roadmap_data as _m
        elif mod_path == ".tools.task":
            from .tools import task as _m
        elif mod_path.startswith(".tools.base"):
            from .tools import base as _m
        elif mod_path == ".tools.status":
            from .tools import status as _m
        elif mod_path == ".tools.plan_mgmt":
            from .tools import plan_mgmt as _m
        elif mod_path == ".tools.coordination":
            from .tools import coordination as _m
        elif mod_path == ".tools.auto":
            from .tools import auto as _m
        elif mod_path == ".tools.review":
            from .tools import review as _m
        elif mod_path == ".tools.health":
            from .tools import health as _m
        elif mod_path == ".tools.validation":
            from .tools import validation as _m
        else:
            raise AttributeError(f"module 'plan_follow.plan_core' has no attribute '{name}'")
        return getattr(_m, name)
    raise AttributeError(f"module 'plan_follow.plan_core' has no attribute '{name}'")


class _PlanCoreModule(types.ModuleType):
    """Modulklasse, die Attributzuweisungen an _active_plan* auf STATE umbiegt.

    PEP 562 kennt nur ein Modul-``__getattr__``; eine Funktion ``__setattr__`` im
    Modulrumpf wird bei ``plan_core._active_plan = x`` nie aufgerufen — die
    Zuweisung landete im Modul-Dict, waehrend ``tools/*`` weiter STATE las
    (Split-Brain; der bestehende Test rief die Funktion direkt auf und deckte
    das nicht ab — Bughunt 2026-12-02, R13-14).

    Erst eine eigene ``__class__`` fuer das Modul macht die Zuweisung wirksam;
    alle anderen Namen bleiben normale Modul-Attribute (monkeypatch).
    """

    def __setattr__(self, name: str, value) -> None:  # noqa: D105
        if name == "_active_plan":
            _state_mod.STATE.active_plan = value
            return
        if name == "_active_plan_id":
            _state_mod.STATE.active_plan_id = value
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _PlanCoreModule
