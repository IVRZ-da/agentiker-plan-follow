"""p2a: Stage-Code ist als Paket plan_follow.plan_stage/ uebernommen."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from plan_follow.plan_stage import brief, gates, hooks, paths, state, tool


def test_module_liegen_unter_plan_follow_plan_stage():
    pkg_dir = Path(tool.__file__).resolve().parent
    assert pkg_dir.name == "plan_stage"
    assert pkg_dir.parent.name == "plan_follow"
    for name in ("__init__.py", "state.py", "gates.py", "hooks.py", "brief.py", "paths.py", "tool.py"):
        assert (pkg_dir / name).is_file(), name


def test_api_oberflaeche_existiert():
    assert callable(state.create_state) and callable(state.advance)
    assert callable(state.load_state) and callable(state.save_state)
    assert callable(gates.check_gate) and callable(gates.run_gate)
    assert callable(tool.stage_tool) and "start" in tool.OPS and "gate" in tool.OPS
    assert callable(hooks.on_pre_llm_call) and callable(hooks.on_pre_verify)
    assert callable(hooks.on_post_tool_call) and callable(hooks.on_subagent_stop)
    assert callable(brief.banner_text)
    assert callable(paths.state_path) and callable(paths.data_dir)


@pytest.fixture
def stage_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(tmp_path / "plans"))
    return tmp_path


def test_stage_tool_roundtrip_in_plan_follow(stage_env):
    out = json.loads(tool.stage_tool({"op": "start", "task_id": "t1", "grade": "S", "goal": "g"}))
    assert out["ok"] and out["stage"] == "implement"
    assert (stage_env / "stage-data" / "manual" / "t1" / "state.json").exists()

    aborted = json.loads(tool.stage_tool({"op": "abort", "task_id": "t1", "reason": "smoke"}))
    assert aborted["ok"] and aborted["status"] == "aborted"


def test_register_registriert_tool_und_hooks():
    pkg = importlib.import_module("plan_follow.plan_stage")

    class Ctx:
        def __init__(self) -> None:
            self.tools: dict = {}
            self.hooks: dict = {}

        def register_tool(self, name, toolset, schema, handler, description=""):
            self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler}

        def register_hook(self, name, fn):
            self.hooks[name] = fn

    ctx = Ctx()
    pkg.register(ctx)
    assert set(ctx.tools) == {"stage"}
    assert ctx.tools["stage"]["toolset"] == "stage"
    assert ctx.tools["stage"]["schema"]["name"] == "stage"
    assert set(ctx.hooks) == {"pre_llm_call", "pre_verify", "post_tool_call", "subagent_stop"}
