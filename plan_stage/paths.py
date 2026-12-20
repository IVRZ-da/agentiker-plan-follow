"""Pfad-Aufloesung fuer agentiker-stage (nur lokal, keine Seiteneffekte)."""

from __future__ import annotations

import os
from pathlib import Path

MANUAL_SCOPE = "manual"


def hermes_home() -> Path:
    raw = os.environ.get("HERMES_HOME")
    return Path(raw).expanduser() if raw else Path.home() / ".hermes"


def data_dir() -> Path:
    raw = os.environ.get("STAGE_GATE_DATA_DIR")
    if raw:
        return Path(raw).expanduser()
    return hermes_home() / "plugin-data" / "agentiker-stage"


def plans_dir() -> Path:
    raw = os.environ.get("STAGE_GATE_PLANS_DIR")
    if raw:
        return Path(raw).expanduser()
    return hermes_home() / "plans"


def state_path(plan_id: str | None, task_id: str) -> Path:
    scope = plan_id or MANUAL_SCOPE
    return data_dir() / scope / task_id / "state.json"


def task_dir(state: dict) -> Path:
    return state_path(state.get("plan_id"), state["task_id"]).parent


def active_pointer() -> Path:
    return data_dir() / "active.json"
