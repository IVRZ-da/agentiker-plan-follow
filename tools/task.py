# ruff: noqa: F401, I001
"""task.py — Re-Export-Fassade fuer Task-CRUD (split 0.8.13, c4).

Logik liegt in tools/task_create.py, tools/task_complete.py und
tools/task_update.py. Alle bisherigen Modulnamen (inkl. privater Helfer und
Import-Bindings fuer Monkeypatch-Kompatibilitaet) bleiben hier importierbar.
"""

from __future__ import annotations


import json
import os
import re
from datetime import datetime, timezone
from typing import Optional

from .. import plan_core, plan_peer_review
from .._fmt import fmt_err, fmt_ok
from .base import (
    PlanConflictError,
    _get_active_plan,
    _get_cached_plan,
    _load_plan,
    _plan_disk_signature,
    _safe_plan_id,
    _save_plan,
    _update_plans_index,
    get_session_id,
    invalid_plan_id_message,
    logger,
    plan_for_write,
    reset_tool_metrics,
)
from .coordination import (
    _auto_lock_task_files,
    _auto_unlock_task_files,
    _save_plan_state_to_memory,
)
from .naming import plan_id_from_goal
from .review import _scope_fingerprint
from .state import STATE
from .status import _format_progress

from .task_create import (
    SINGLE_TASK_KEYS,
    _as_str_list,
    _default_review_profile,
    _natural_group_key,
    _stage_activate_and_bind,
    _stage_bind_for_plan,
    _stage_bridge_init,
    _utc_now_iso,
    create_plan,
    normalize_tasks,
    plan_create_tool,
)
from .task_complete import (
    _activate_group,
    _advance_linear,
    _advance_parallel_group,
    _find_next_in_group,
    _format_task,
    _group_open_tids,
    _mark_plan_completed,
    _open_task_ids,
    _stage_block_for,
    _stage_verify_for_complete,
    _task_from_plan,
    _tasks_from_plan,
    complete_task,
    get_current_task,
    get_current_task_cached,
    get_current_task_fresh,
    get_current_tasks,
    get_current_tasks_cached,
    plan_complete_tool,
)
from .task_update import (
    _PLAN_LEVEL_UPDATE_KEYS,
    _SETTABLE_STATUSES,
    _VALID_GROUP_STATUS,
    _after_task_mutation,
    _apply_parallel_groups,
    _apply_task_changes,
    _validate_changes,
    mutate_task,
    plan_select_tool,
    plan_update_tool,
    record_verify_evidence,
    set_active_plan,
    update_task,
)
