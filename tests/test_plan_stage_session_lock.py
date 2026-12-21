"""Session/Lock-Angleichung (p2e): Stage-State ist an die plan_follow-Session
gebunden, Stage-Hooks laufen ueber plan_hooks-Wrapper."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core, plan_hooks
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage import state as stage_state
from plan_follow.plan_stage.paths import data_dir
from plan_follow.plan_tools import plan_create_tool
from plan_follow.tools import base as plan_base


def _parse(output: str) -> dict:
    text = output.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


@pytest.fixture
def temp_plans(monkeypatch, tmp_path):
    test_plans = tmp_path / "plans_session_lock"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    plan_core._reset_cache()
    yield test_plans


@pytest.fixture
def stage_dir(tmp_path, monkeypatch):
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


CODE_TASK = {"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"}


def _create(plan_id: str) -> dict:
    out = _parse(plan_create_tool({
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": [CODE_TASK],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    return out


def test_auto_init_bindet_plan_follow_session_an_stage_state(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-lock-1")
    _create("p-sess")

    state = bridge.read_stage_state("p-sess", "T1")
    assert state is not None
    assert state["session_id"] == "sess-lock-1"

    bindings = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert bindings["sess-lock-1"]["plan_id"] == "p-sess"
    assert bindings["sess-lock-1"]["task_id"] == "T1"


def test_gebundene_session_hat_vorrang_vor_active_json(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-lock-1")
    _create("p-sess")

    # Manueller State setzt active.json auf m1 (globaler Pointer).
    manual = stage_state.create_state("m1", grade="M", repo="", files=[], verify="true")
    stage_state.save_state(manual)
    assert stage_state.load_active("fremd")["task_id"] == "m1"

    # Gebundene Session sieht T1 (nicht den Pointer m1).
    bound = stage_state.load_active("sess-lock-1")
    assert bound is not None
    assert bound["task_id"] == "T1" and bound["plan_id"] == "p-sess"


def test_stage_hook_markiert_stale_ueber_gebundene_session(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-lock-1")
    _create("p-sess")
    state = bridge.read_stage_state("p-sess", "T1")
    state["stale"] = False
    state.setdefault("gates", {})["verify"] = {"status": "pass"}
    bridge.save_stage_state(state)

    # Pointer zeigt auf einen fremden manuellen Task.
    manual = stage_state.create_state("m1", grade="M", repo="", files=[], verify="true")
    stage_state.save_state(manual)

    plan_hooks.on_post_tool_call(tool_name="patch", args={}, session_id="sess-lock-1")

    fresh = bridge.read_stage_state("p-sess", "T1")
    assert fresh["stale"] is True
    assert stage_state.load_state(None, "m1")["stale"] is False


def test_plan_hooks_wrapper_kettet_stage_banner_nur_ohne_plan(monkeypatch):
    from plan_follow.plan_stage import hooks as stage_hooks

    monkeypatch.setattr(stage_hooks, "on_pre_llm_call", lambda **kw: "STAGE 1/2 implement")
    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: None)
    assert plan_hooks.on_pre_llm_call(session_id="s") == "STAGE 1/2 implement"

    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: "PLAN-Banner")
    assert plan_hooks.on_pre_llm_call(session_id="s") == "PLAN-Banner"
