"""Plan-Store-Guard-Middleware (Task plan_guard, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


@pytest.fixture(autouse=True)
def _reset_policy(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_CTX", None)
    monkeypatch.delenv("PLAN_FOLLOW_POLICY", raising=False)


def test_classify_plan_und_index(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    (tmp_path / "abc.json").write_text("{}", encoding="utf-8")
    (tmp_path / "archived").mkdir()
    (tmp_path / "archived" / "alt.json").write_text("{}", encoding="utf-8")
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "t.json").write_text("{}", encoding="utf-8")
    assert policy.classify_path(str(tmp_path / "abc.json")) == ("plan", "abc")
    assert policy.classify_path(str(tmp_path / "archived" / "alt.json")) == ("plan", "alt")
    assert policy.classify_path(str(tmp_path / "plans_index.json")) == ("index", None)
    assert policy.classify_path(str(tmp_path / "sessions.json")) == ("index", None)
    assert policy.classify_path(str(tmp_path / "templates" / "t.json")) is None
    assert policy.classify_path("/tmp/nicht_im_store.json") is None
    assert policy.classify_path("") is None


def test_read_file_plan_json_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_stats_for_plan", lambda pid: f"STATS<{pid}>")
    (tmp_path / "abc.json").write_text("{}", encoding="utf-8")
    out = policy._read_file_replacement({"path": str(tmp_path / "abc.json")})
    assert out is not None
    assert "STATS<abc>" in out
    assert "plan_admin" in out
    assert "Policy" in out


def test_read_file_index_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_list_plans", lambda: "LISTE")
    (tmp_path / "plans_index.json").write_text("{}", encoding="utf-8")
    out = policy._read_file_replacement({"path": str(tmp_path / "plans_index.json")})
    assert out is not None
    assert "LISTE" in out
    assert "plan_list" in out


def test_read_file_anderer_pfad_passthrough(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    assert policy._read_file_replacement({"path": "/tmp/irgendwas.txt"}) is None
    assert policy._read_file_replacement({"path": str(tmp_path / "notiz.md")}) is None


def test_search_files_content_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_search_plans", lambda q: f"HITS<{q}>")
    out = policy._search_files_replacement({"pattern": "foo", "path": str(tmp_path)})
    assert out is not None
    assert "HITS<foo>" in out


def test_search_files_target_files_passthrough(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_search_plans", lambda q: f"HITS<{q}>")
    out = policy._search_files_replacement(
        {"pattern": "*.json", "path": str(tmp_path), "target": "files"}
    )
    assert out is None


def test_terminal_erkennt_plan_lesezugriff(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_list_plans", lambda: "LISTE")
    assert policy._terminal_is_plan_read(f"cat {tmp_path}/abc.json") is True
    assert policy._terminal_is_plan_read(f"grep foo {tmp_path}/abc.json") is True
    assert policy._terminal_is_plan_read("ls ~/.hermes/plans") is False
    assert policy._terminal_is_plan_read("ls -la /tmp") is False
    out = policy._terminal_replacement(f"cat {tmp_path}/abc.json")
    assert out is not None
    assert "Policy" in out
    assert "LISTE" in out
    assert policy._terminal_replacement("ls -la /tmp") is None


def test_middleware_passthrough_und_ersatz(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    calls = []

    def next_call(args):
        calls.append(args)
        return "ORIGINAL"

    assert policy.on_tool_execution("read_file", {"path": "/tmp/x.txt"}, next_call) == "ORIGINAL"
    assert len(calls) == 1
    (tmp_path / "abc.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(policy, "_stats_for_plan", lambda pid: f"STATS<{pid}>")
    out = policy.on_tool_execution("read_file", {"path": str(tmp_path / "abc.json")}, next_call)
    assert "STATS<abc>" in out
    assert len(calls) == 1  # next_call nicht erneut gerufen


def test_env_aus_passthrough(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setenv("PLAN_FOLLOW_POLICY", "0")
    (tmp_path / "abc.json").write_text("{}", encoding="utf-8")
    out = policy.on_tool_execution(
        "read_file", {"path": str(tmp_path / "abc.json")}, lambda a: "ORIGINAL"
    )
    assert out == "ORIGINAL"


def test_register_policy_wiring(monkeypatch):
    import plan_follow as pf
    from plan_follow import policy

    class Ctx:
        def __init__(self):
            self.mw = {}

        def register_middleware(self, kind, callback):
            self.mw[kind] = callback

        def get_config(self, key, default=None):
            return default

    ctx = Ctx()
    pf._register_policy(ctx)
    assert ctx.mw.get("tool_execution") is policy.on_tool_execution
    assert policy._CTX is ctx

    class AltCtx:
        pass

    pf._register_policy(AltCtx())  # keine API -> kein Fehler


def test_manifest_declares_middleware():
    import yaml

    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    assert manifest["provides_middleware"] == ["tool_execution"]
    assert manifest["config_schema"]["policy_enforce"]["default"] is True


# ── Zusatzabdeckung der Policy-Zweige (Coverage-Gate) ────────────────────────


def test_policy_enabled_ueber_ctx(monkeypatch):
    from plan_follow import policy

    class Ctx:
        def __init__(self, value):
            self.value = value

        def get_config(self, key, default=None):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    for value, expected in ((False, False), ("off", False), ("1", True), (True, True)):
        monkeypatch.setattr(policy, "_CTX", Ctx(value))
        assert policy.policy_enabled() is expected
    monkeypatch.setattr(policy, "_CTX", Ctx(RuntimeError("x")))
    assert policy.policy_enabled() is True


def test_plans_dir_fallback(monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.delattr(plan_core, "PLANS_DIR", raising=False)
    out = policy._plans_dir()
    assert out.name == "plans"


def test_classify_nested_json_returns_none(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    nested = tmp_path / "foo" / "bar.json"
    nested.parent.mkdir(parents=True)
    nested.write_text("{}", encoding="utf-8")
    assert policy.classify_path(str(nested)) is None


def test_payload_helpers_monkeypatch(monkeypatch):
    from plan_follow import plan_tools, policy

    monkeypatch.setattr(plan_tools, "plan_admin_tool", lambda args: "ADMIN")
    monkeypatch.setattr(plan_tools, "plan_list_tool", lambda args: "LISTE")
    monkeypatch.setattr(plan_tools, "plan_search_tool", lambda args: "TREFFER")
    assert policy._stats_for_plan("p") == "ADMIN"
    assert policy._list_plans() == "LISTE"
    assert policy._search_plans("q") == "TREFFER"

    monkeypatch.setattr(plan_tools, "plan_list_tool", lambda args: "")
    assert policy._list_plans() is None

    def boom(args):
        raise RuntimeError("x")

    monkeypatch.setattr(plan_tools, "plan_admin_tool", boom)
    monkeypatch.setattr(plan_tools, "plan_search_tool", boom)
    assert policy._stats_for_plan("p") is None
    assert policy._search_plans("q") is None


def test_read_file_payload_none_und_args(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    (tmp_path / "abc.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(policy, "_stats_for_plan", lambda pid: None)
    assert policy._read_file_replacement({"path": str(tmp_path / "abc.json")}) is None
    assert policy._read_file_replacement("kein-dict") is None


def test_search_files_none_zweige(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    assert policy._search_files_replacement("kein-dict") is None
    assert policy._search_files_replacement({"pattern": "", "path": str(tmp_path)}) is None
    assert policy._search_files_replacement({"pattern": "x", "path": "/tmp/elsewhere"}) is None
    monkeypatch.setattr(policy, "_search_plans", lambda q: None)
    assert policy._search_files_replacement({"pattern": "x", "path": str(tmp_path)}) is None


def test_terminal_randfaelle(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    assert policy._terminal_is_plan_read(None) is False
    assert policy._terminal_is_plan_read("cat /tmp/x.json") is False
    assert policy._terminal_is_plan_read(f"cat {tmp_path}/x.txt") is False
    monkeypatch.setattr(policy, "_list_plans", lambda: None)
    out = policy._terminal_replacement(f"cat {tmp_path}/abc.json")
    assert out is not None


def test_looks_like_md_randfaelle():
    from plan_follow import policy

    assert policy._looks_like_markdown_plan("kurz") is False
    assert policy._looks_like_markdown_plan("Das ist ein langer Text ohne Checkboxen.") is False


def test_active_plan_exists_echte_funktion(monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "_get_active_plan", lambda recover=False: None)
    assert policy._active_plan_exists() is False
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda recover=False: {"plan_id": "p"})
    assert policy._active_plan_exists() is True

    def boom(recover=False):
        raise RuntimeError("x")

    monkeypatch.setattr(plan_core, "_get_active_plan", boom)
    assert policy._active_plan_exists() is False


def test_markdown_plan_randfaelle(tmp_path, monkeypatch):
    from plan_follow import policy

    assert policy._markdown_plan_replacement("write_file", "kein-dict") is None
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    assert policy._markdown_plan_replacement("write_file", {"path": "/tmp/x.md", "content": "kurz"}) is None


def test_stage_dir_fallback(monkeypatch):
    from plan_follow import policy
    from plan_follow.plan_stage import paths as stage_paths

    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(stage_paths, "data_dir", boom)
    assert policy._stage_dir().name == "agentiker-stage"


def test_stage_payload_helpers(monkeypatch):
    from plan_follow import policy
    from plan_follow.plan_stage import tool as stage_tool_mod

    monkeypatch.setattr(stage_tool_mod, "stage_tool", lambda args: '{"ok": true, "op": "current"}')
    assert policy._stage_current(None, "t1") == '{"ok": true, "op": "current"}'
    assert policy._stage_current("p1", "t1") == '{"ok": true, "op": "current"}'
    assert policy._stage_list() == '{"ok": true, "op": "current"}'

    monkeypatch.setattr(stage_tool_mod, "stage_tool", lambda args: '{"ok": false, "error": "x"}')
    assert policy._stage_current("p1", "t1") is None

    def boom(args):
        raise RuntimeError("x")

    monkeypatch.setattr(stage_tool_mod, "stage_tool", boom)
    assert policy._stage_current("p1", "t1") is None
    assert policy._stage_list() is None


def test_classify_stage_randfaelle(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    assert policy.classify_stage_path(None) is None
    (tmp_path / "foo").mkdir()
    (tmp_path / "foo" / "bar.json").write_text("{}", encoding="utf-8")
    assert policy.classify_stage_path(str(tmp_path / "foo" / "bar.json")) is None


def test_stage_replacements_randfaelle(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = tmp_path / "manual" / "t1" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")
    assert policy._stage_read_replacement("kein-dict") is None
    monkeypatch.setattr(policy, "_stage_current", lambda p, t: None)
    assert policy._stage_read_replacement({"path": str(state)}) is None
    monkeypatch.setattr(policy, "_stage_current", lambda p, t: "CUR")
    out = policy._stage_read_replacement({"path": str(state)})
    assert out is not None and "CUR" in out
    assert policy._stage_write_replacement("write_file", "kein-dict") is None
    notes = tmp_path / "manual" / "t1" / "NOTES.md"
    assert policy._stage_write_replacement("write_file", {"path": str(notes)}) is None
    assert policy._stage_terminal_replacement(None) is None
    assert policy._stage_terminal_replacement("cat /tmp/x.json") is None
    assert policy._stage_terminal_replacement(f"cat {tmp_path}/x.txt") is None


def test_middleware_zweige_und_fehler(tmp_path, monkeypatch):
    from plan_follow import plan_core, policy

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(policy, "_search_plans", lambda q: "HITS")
    out = policy.on_tool_execution(
        "search_files", {"pattern": "x", "path": str(tmp_path)}, lambda a: "ORIGINAL"
    )
    assert "HITS" in out
    monkeypatch.setattr(policy, "_list_plans", lambda: "LISTE")
    out = policy.on_tool_execution(
        "terminal", {"command": f"cat {tmp_path}/abc.json"}, lambda a: "ORIGINAL"
    )
    assert "Policy" in out
    monkeypatch.setattr(policy, "_markdown_plan_replacement", lambda t, a: (_ for _ in ()).throw(RuntimeError("x")))
    out = policy.on_tool_execution(
        "write_file", {"path": "/tmp/x.md", "content": "x"}, lambda a: "ORIGINAL"
    )
    assert out == "ORIGINAL"
    monkeypatch.setattr(policy, "policy_enabled", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    out = policy.on_tool_execution("read_file", {"path": "/tmp/x.txt"}, lambda a: "ORIGINAL")
    assert out == "ORIGINAL"
