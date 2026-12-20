"""p2b: stage-Tool + 4 Stage-Hooks werden von plan_follow registriert (40 Tools, Manifest)."""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


class RegistryCtx:
    """PluginContext ohne Hermes: sammelt Tool- und Hook-Registrierungen (Hooks als Listen)."""

    def __init__(self):
        self.tools: dict = {}
        self.hooks: dict = defaultdict(list)
        self.skills: dict = {}

    def register_tool(self, name, toolset, schema, handler, description="", **kwargs):
        self.tools[name] = {
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
            "description": description,
        }

    def register_hook(self, name, callback):
        self.hooks[name].append(callback)

    def register_skill(self, name, path, description, **kwargs):
        self.skills[name] = {"path": path, "description": description}


def test_register_tools_registriert_stage_als_40stes_tool():
    from plan_follow.__init__ import _register_tools
    from plan_follow.plan_stage.tool import STAGE_SCHEMA, stage_tool

    ctx = RegistryCtx()
    _register_tools(ctx)
    assert len(ctx.tools) == 40
    assert "stage" in ctx.tools
    entry = ctx.tools["stage"]
    assert entry["handler"] is stage_tool
    assert entry["schema"] is STAGE_SCHEMA
    assert entry["toolset"] == "plan_follow"


def test_register_hooks_registriert_stage_hooks_zusaetzlich():
    from plan_follow.__init__ import _register_hooks

    ctx = RegistryCtx()
    _register_hooks(ctx)
    for name in ("pre_llm_call", "post_tool_call", "on_session_end", "on_session_finalize",
                 "pre_verify", "subagent_stop"):
        assert ctx.hooks[name], name
    # p2e: ein Handler je Event — die Stage-Hooks laufen ueber plan_hooks-Wrapper
    assert len(ctx.hooks["pre_llm_call"]) == 1
    assert len(ctx.hooks["post_tool_call"]) == 1
    assert len(ctx.hooks["pre_verify"]) == 1
    assert len(ctx.hooks["subagent_stop"]) == 1
    assert sum(len(v) for v in ctx.hooks.values()) == 6


def test_hooks_delegieren_an_plan_stage(monkeypatch):
    from plan_follow import plan_hooks
    from plan_follow.plan_stage import hooks as stage_hooks

    seen: list = []
    monkeypatch.setattr(stage_hooks, "on_pre_llm_call", lambda **kw: "STAGE-Banner")
    monkeypatch.setattr(stage_hooks, "on_pre_verify", lambda **kw: {"decision": "block", "kw": kw})
    monkeypatch.setattr(stage_hooks, "on_subagent_stop", lambda **kw: {"ok": True, "kw": kw})
    monkeypatch.setattr(stage_hooks, "on_post_tool_call", lambda **kw: seen.append(kw.get("tool_name")))
    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: None)
    monkeypatch.setattr(plan_hooks, "_on_post_tool_call_impl", lambda **kw: None)

    assert plan_hooks.on_pre_llm_call(session_id="s") == "STAGE-Banner"
    assert plan_hooks.on_pre_verify(session_id="s") == {"decision": "block", "kw": {"session_id": "s"}}
    assert plan_hooks.on_subagent_stop(session_id="s") == {"ok": True, "kw": {"session_id": "s"}}
    plan_hooks.on_post_tool_call(tool_name="patch", session_id="s")
    assert seen == ["patch"]

    # Ein plan_follow-Banner hat Vorrang; der Stage-Banner wird dann nicht gefragt.
    monkeypatch.setattr(plan_hooks, "_on_pre_llm_call_impl", lambda **kw: "PLAN-Banner")
    assert plan_hooks.on_pre_llm_call(session_id="s") == "PLAN-Banner"


def test_register_hooks_registriert_plan_hooks_wrapper():
    from plan_follow import plan_hooks
    from plan_follow.__init__ import _register_hooks

    ctx = RegistryCtx()
    _register_hooks(ctx)
    assert ctx.hooks["pre_verify"] == [plan_hooks.on_pre_verify]
    assert ctx.hooks["subagent_stop"] == [plan_hooks.on_subagent_stop]
    assert ctx.hooks["pre_llm_call"] == [plan_hooks.on_pre_llm_call]


def test_manifest_stimmt_mit_registrierung_ueberein():
    from plan_follow.__init__ import _register_hooks, _register_tools

    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    ctx = RegistryCtx()
    _register_tools(ctx)
    _register_hooks(ctx)
    assert len(manifest["provides_tools"]) == 40
    assert set(manifest["provides_tools"]) == set(ctx.tools)
    assert set(manifest["provides_hooks"]) == set(ctx.hooks)
    assert "stage" in manifest["provides_tools"]
    assert {"pre_verify", "subagent_stop"} <= set(manifest["provides_hooks"])


def test_register_entrypoint_registriert_stage():
    import plan_follow

    ctx = RegistryCtx()
    with patch.object(plan_follow, "_mark_tools_eager"), \
            patch.object(plan_follow, "_register_skill"), \
            patch.object(plan_follow, "_inject_steering_hints"):
        plan_follow.register(ctx)
    assert "stage" in ctx.tools
    assert "pre_verify" in ctx.hooks
    assert "subagent_stop" in ctx.hooks
