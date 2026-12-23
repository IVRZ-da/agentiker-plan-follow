"""Coverage-Tests fuer __init__.py (0.8.13, c1b)."""

from __future__ import annotations

import logging
import sys
import types

import plan_follow as plugin


def test_mark_tools_eager_host_prozess(monkeypatch, caplog):
    monkeypatch.setenv("HERMES_PLUGIN_HOST_PROCESS", "1")
    with caplog.at_level(logging.WARNING):
        plugin._mark_tools_eager()
    assert any("eager-Markierung" in r.getMessage() for r in caplog.records)


def test_mark_tools_eager_tuple_konvertierung(monkeypatch):
    monkeypatch.delenv("HERMES_PLUGIN_HOST_PROCESS", raising=False)
    fake = types.SimpleNamespace(_HERMES_CORE_TOOLS=("base_tool",))
    monkeypatch.setitem(sys.modules, "toolsets", fake)
    plugin._mark_tools_eager()
    assert isinstance(fake._HERMES_CORE_TOOLS, list)
    assert all(name in fake._HERMES_CORE_TOOLS for name in plugin.EAGER_TOOLS)


def test_register_tools_schema_ohne_properties(monkeypatch):
    monkeypatch.setitem(plugin.PER_TOOL_SCHEMAS, "plan_current", {"type": "object"})
    calls = {}

    class Ctx:
        def register_tool(self, **kwargs):
            calls[kwargs["name"]] = kwargs["schema"]

    plugin._register_tools(Ctx())
    assert calls["plan_current"] == {"type": "object"}
    assert "stage" in calls and len(calls) == len(plugin.PLAN_TOOLS) + 1


def test_valid_hook_names_leer_und_exception(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin, "__file__",
                        str(tmp_path / "a" / "b" / "c" / "__init__.py"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert plugin._valid_hook_names() == set()

    monkeypatch.setattr(plugin.Path, "is_file",
                        lambda self: (_ for _ in ()).throw(RuntimeError("fs")))
    assert plugin._valid_hook_names() == set()


def test_register_skills_ohne_datei(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin, "__file__", str(tmp_path / "x" / "__init__.py"))
    called = []

    class Ctx:
        def register_skill(self, **kwargs):
            called.append(kwargs)

    plugin._register_skill(Ctx())
    assert called == []


def test_steering_hint_kommt_aus_description_quelle():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS
    desc = TOOL_DESCRIPTIONS["plan_create"]
    assert "After creating a plan, call plan_current()" in desc
    assert not hasattr(plugin, "_inject_steering_hints")


def test_register_peer_review_profile_fehlerstatus(monkeypatch, caplog):
    from plan_follow import peer_review_profile as prp

    called = []

    def fake_ensure(*args, **kwargs):
        called.append((args, kwargs))
        return {"status": "error", "error": "kaputt"}

    monkeypatch.setattr(prp, "setup_disabled", lambda: False)
    monkeypatch.setattr(prp, "ensure_peer_review_profile", fake_ensure)

    class Ctx:
        def get_config(self, key, default=""):
            return ""

    with caplog.at_level(logging.WARNING):
        plugin._register_peer_review_profile(Ctx())
    assert called and called[0][1]["model"] == "" and called[0][1]["provider"] == ""
    assert any("nicht angelegt" in r.getMessage() for r in caplog.records)
