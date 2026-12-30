"""System-Prompt-Sektion plan-follow (Task prompt_section, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


class PromptCtx:
    """Minimaler ctx mit Sektions-API und get_config."""

    def __init__(self, config=True):
        self.sections = {}
        self.config = config

    def register_system_prompt_section(self, section_id, content, **kwargs):
        self.sections[section_id] = {"content": content, **kwargs}

    def get_config(self, key, default=None):
        if isinstance(self.config, dict):
            return self.config.get(key, default)
        return self.config


class CtxOhneApi:
    """ctx einer aelteren Hermes-Version: keine register_system_prompt_section."""


def test_sektionstext_nennt_alle_tools_und_stage_ops():
    import plan_follow as pf
    from plan_follow.plan_stage.tool import OPS

    text = pf._prompt_section_text()
    for name, _ in pf.PLAN_TOOLS:
        assert name in text, name
    assert "stage" in text
    for op in OPS:
        assert op in text, op
    assert "tool_call(" in text
    assert len(text) <= pf._PROMPT_SECTION_MAX_CHARS


def test_register_prompt_section_id_und_max_chars():
    import plan_follow as pf

    ctx = PromptCtx()
    pf._register_prompt_section(ctx)
    assert pf._PROMPT_SECTION_ID in ctx.sections
    entry = ctx.sections[pf._PROMPT_SECTION_ID]
    assert entry["max_chars"] == pf._PROMPT_SECTION_MAX_CHARS
    assert "plan_create" in entry["content"]


def test_register_prompt_section_ohne_api_crasht_nicht():
    import plan_follow as pf

    pf._register_prompt_section(CtxOhneApi())


def test_register_prompt_section_env_aus(monkeypatch):
    import plan_follow as pf

    monkeypatch.setenv("PLAN_FOLLOW_PROMPT_SECTION", "0")
    ctx = PromptCtx()
    pf._register_prompt_section(ctx)
    assert ctx.sections == {}


def test_register_prompt_section_config_aus():
    import plan_follow as pf

    ctx = PromptCtx(config=False)
    pf._register_prompt_section(ctx)
    assert ctx.sections == {}


def test_register_prompt_section_default_an():
    import plan_follow as pf

    ctx = PromptCtx(config=True)
    pf._register_prompt_section(ctx)
    assert pf._PROMPT_SECTION_ID in ctx.sections


def test_register_entrypoint_registriert_sektion():
    import plan_follow

    ctx = PromptCtx()
    with patch.object(plan_follow, "_mark_tools_eager"), \
            patch.object(plan_follow, "_register_tools"), \
            patch.object(plan_follow, "_register_hooks"), \
            patch.object(plan_follow, "_register_skill"), \
            patch.object(plan_follow, "_register_peer_review_profile"):
        plan_follow.register(ctx)
    assert plan_follow._PROMPT_SECTION_ID in ctx.sections


def test_prompt_section_enabled_ctx_varianten(monkeypatch):
    import plan_follow as pf

    class Ctx:
        def __init__(self, value):
            self.value = value

        def get_config(self, key, default=None):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    monkeypatch.delenv("PLAN_FOLLOW_PROMPT_SECTION", raising=False)
    assert pf._prompt_section_enabled(Ctx("off")) is False
    assert pf._prompt_section_enabled(Ctx("1")) is True
    assert pf._prompt_section_enabled(Ctx(RuntimeError("x"))) is True


def test_register_prompt_section_fehler_wird_geschluckt():
    import plan_follow as pf

    class BrokenCtx:
        def register_system_prompt_section(self, *a, **k):
            raise RuntimeError("kaputt")

        def get_config(self, key, default=None):
            return default

    pf._register_prompt_section(BrokenCtx())


def test_register_policy_fehler_wird_geschluckt():
    import plan_follow as pf

    class BrokenCtx:
        def register_middleware(self, *a, **k):
            raise RuntimeError("kaputt")

    pf._register_policy(BrokenCtx())
