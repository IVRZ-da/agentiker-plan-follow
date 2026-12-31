"""Session/Lock-Angleichung (p2e): Stage-State ist an die plan_follow-Session
gebunden, Stage-Hooks laufen ueber plan_hooks-Wrapper."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core, plan_hooks
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage import state as stage_state
from plan_follow.plan_stage.paths import data_dir
from plan_follow.plan_tools import plan_complete_tool, plan_create_tool, plan_update_tool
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
CODE_TASK2 = {"id": "T2", "name": "Fix 2", "kind": "fix", "files": ["b.py"], "verify": "test -f b.py"}


def test_plan_create_bindet_nur_aktuellen_task(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-multi")
    out = _parse(plan_create_tool({
        "goal": "Ziel multi",
        "plan_id": "p-multi",
        "tasks": [CODE_TASK, CODE_TASK2],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    bindings = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert bindings["sess-multi"]["plan_id"] == "p-multi"
    assert bindings["sess-multi"]["task_id"] == "T1"
    s1 = bridge.read_stage_state("p-multi", "T1")
    s2 = bridge.read_stage_state("p-multi", "T2")
    assert s1["status"] == "active" and s1.get("session_id") == "sess-multi"
    assert s2["status"] == "pending" and s2.get("session_id") is None


def test_plan_complete_aktiviert_folgetask_und_bindet_session(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-step")
    out = _parse(plan_create_tool({
        "goal": "Ziel step",
        "plan_id": "p-step",
        "tasks": [CODE_TASK, CODE_TASK2],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    state = bridge.read_stage_state("p-step", "T1")
    state["status"] = "done"
    state["stage"] = state["stages"][-1]
    bridge.save_stage_state(state)

    done = _parse(plan_complete_tool({"task_id": "T1", "skip_review": True}))
    assert done.get("status") == "completed", done
    s2 = bridge.read_stage_state("p-step", "T2")
    assert s2["status"] == "active"
    assert s2.get("session_id") == "sess-step"
    bindings = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert bindings["sess-step"]["plan_id"] == "p-step"
    assert bindings["sess-step"]["task_id"] == "T2"


def test_plan_complete_aktiviert_erst_nach_auto_commit(temp_plans, stage_dir, monkeypatch):
    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-order")
    out = _parse(plan_create_tool({
        "goal": "Ziel order",
        "plan_id": "p-order",
        "tasks": [CODE_TASK, CODE_TASK2],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    state = bridge.read_stage_state("p-order", "T1")
    state["status"] = "done"
    state["stage"] = state["stages"][-1]
    bridge.save_stage_state(state)

    events: list[str] = []
    real_activate = bridge.activate_plan

    def fake_commit(*_args, **_kwargs):
        events.append("commit")
        return {"status": "committed"}

    def spy_activate(plan_id, repo="", **_kwargs):
        events.append("activate")
        return real_activate(plan_id, repo=repo)

    monkeypatch.setattr(plan_core, "auto_commit", fake_commit)
    monkeypatch.setattr(bridge, "activate_plan", spy_activate)
    done = _parse(plan_complete_tool({"task_id": "T1", "skip_review": True, "auto_commit": True}))
    assert done.get("status") == "completed", done
    assert events[:2] == ["commit", "activate"], events


def test_plan_update_fremder_plan_biegt_session_nicht_um(temp_plans, stage_dir, monkeypatch):
    from plan_follow.plan_stage.state import active_pointer
    from plan_follow.tools import task as task_mod
    from plan_follow.tools.task import _stage_bind_for_plan, _stage_bridge_init

    monkeypatch.setattr(plan_base, "get_session_id", lambda: "sess-foreign")
    late_task = {"id": "U1", "name": "Spaeter Code", "kind": ""}
    out_a = _parse(plan_create_tool({
        "goal": "Ziel A", "plan_id": "p-A", "tasks": [late_task],
        "repo": str(plan_core.PLANS_DIR),
    }))
    out_b = _parse(plan_create_tool({
        "goal": "Ziel B", "plan_id": "p-B", "tasks": [CODE_TASK],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out_a["status"] in ("created", "warning") and out_b["status"] in ("created", "warning")
    plan_core.set_active_plan("p-B")
    assert _stage_bind_for_plan("") is True
    assert _stage_bind_for_plan("p-B") is True
    assert _stage_bind_for_plan("p-A") is False
    before = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert before["sess-foreign"]["plan_id"] == "p-B"
    ptr_before = active_pointer().read_text(encoding="utf-8")

    _stage_bridge_init("p-A", [CODE_TASK], repo=str(plan_core.PLANS_DIR), bind=False)
    after = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert after["sess-foreign"]["plan_id"] == "p-B"
    assert after["sess-foreign"]["task_id"] == "T1"
    assert active_pointer().read_text(encoding="utf-8") == ptr_before

    # End-to-End: der Handler reicht nur durch (Stage-Bruecke + bind laufen seit
    # 0.6.9 im Writer mutate_task, VOR _save_plan) — er darf keine Session-Bindung
    # umbiegen, auch wenn der Writer den STATE auf den geschriebenen Plan setzt.
    def fake_update(task_id, changes, plan_id, **kwargs):
        plan_core.set_active_plan(plan_id)
        return {
            "id": task_id, "name": "Spaeter Code", "kind": "fix",
            "files": ["a.py"], "verify": "test -f a.py",
        }

    monkeypatch.setattr(plan_core, "update_task", fake_update)
    updated = _parse(plan_update_tool({
        "task_id": "U1", "plan_id": "p-A",
        "changes": {"verify": "test -f a.py", "kind": "fix"},
    }))
    assert updated["status"] == "updated", updated
    after2 = json.loads((data_dir() / "sessions.json").read_text(encoding="utf-8"))
    assert after2["sess-foreign"]["plan_id"] == "p-B"
    assert active_pointer().read_text(encoding="utf-8") == ptr_before
    assert task_mod._stage_bind_for_plan  # Import-Anker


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


def test_plan_hooks_wrapper_kombiniert_stage_banner(monkeypatch):
    from plan_follow.plan_stage import hooks as stage_hooks

    monkeypatch.setattr(stage_hooks, "on_pre_llm_call", lambda **kw: "STAGE 1/2 implement")
    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: None)
    assert plan_hooks.on_pre_llm_call(session_id="s") == "STAGE 1/2 implement"

    # R19-C4: plan_follow-Banner + Stage-Banner werden kombiniert (plan_follow zuerst).
    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: "PLAN-Banner")
    assert plan_hooks.on_pre_llm_call(session_id="s") == "PLAN-Banner\nSTAGE 1/2 implement"
