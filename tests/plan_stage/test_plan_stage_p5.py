"""P5: Registrierung, Repo-Config .stage.json, Companion-Skill."""

from __future__ import annotations


def test_register_registers_all_hooks():
    import plan_follow.plan_stage as stage_pkg

    class Ctx:
        def __init__(self) -> None:
            self.tools: dict = {}
            self.hooks: dict = {}

        def register_tool(self, name, toolset, schema, handler, description=""):
            self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler}

        def register_hook(self, name, fn):
            self.hooks[name] = fn

    ctx = Ctx()
    stage_pkg.register(ctx)
    assert set(ctx.tools) == {"stage"}
    tool = ctx.tools["stage"]
    assert tool["toolset"] == "stage"
    assert tool["schema"]["name"] == "stage"
    assert callable(tool["handler"])
    assert set(ctx.hooks) == {
        "pre_llm_call", "pre_verify", "post_tool_call", "subagent_stop",
    }
    assert all(callable(fn) for fn in ctx.hooks.values())
