"""Edit-Guard-Tests (Task edit_guard, 0.8.24): kein Edit ohne aktiven Plan."""

from __future__ import annotations

from pathlib import Path

import pytest
from plan_follow import plan_core, policy


@pytest.fixture(autouse=True)
def _reset_policy(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "_CTX", None)
    monkeypatch.delenv("PLAN_FOLLOW_POLICY", raising=False)
    monkeypatch.delenv("PLAN_FOLLOW_EDIT_GUARD", raising=False)
    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path / "plans")
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)


def _sentinel(args):
    return ("NEXT", args)


class _Ctx:
    def __init__(self, val):
        self.val = val

    def get_config(self, key, default=None):
        return self.val


def _blocked(out):
    return isinstance(out, str) and "[plan_follow Policy]" in out


def test_write_file_ohne_plan_blockiert():
    out = policy.on_tool_execution(
        "write_file", {"path": "/srv/projekt/app.py", "content": "x"}, _sentinel
    )
    assert _blocked(out)
    assert "Kein aktiver plan_follow-Plan" in out
    assert "plan_create(" in out
    assert "NICHT geaendert" in out
    assert "PLAN_FOLLOW_EDIT_GUARD=0" in out


def test_patch_ohne_plan_blockiert():
    out = policy.on_tool_execution(
        "patch", {"path": "/srv/projekt/app.py", "old_string": "a", "new_string": "b"}, _sentinel
    )
    assert _blocked(out)


def test_mit_aktivem_plan_passthrough(monkeypatch):
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    args = {"path": "/srv/projekt/app.py", "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


@pytest.mark.parametrize(
    "op", ["rename", "move", "safe_delete", "format", "replace_body", "refactor", "migration"]
)
def test_code_edit_mutierende_ops_blockiert(op):
    out = policy.on_tool_execution(
        "code_edit", {"op": op, "path": "/srv/projekt/app.py", "dry_run": False}, _sentinel
    )
    assert _blocked(out)


def test_code_edit_vorschau_und_help_frei():
    args = {"op": "rename", "path": "/srv/projekt/app.py"}
    assert policy.on_tool_execution("code_edit", args, _sentinel) == ("NEXT", args)
    args = {"op": "rename", "path": "/srv/projekt/app.py", "dry_run": True}
    assert policy.on_tool_execution("code_edit", args, _sentinel) == ("NEXT", args)
    args = {"op": "help", "path": "/srv/projekt/app.py", "dry_run": False}
    assert policy.on_tool_execution("code_edit", args, _sentinel) == ("NEXT", args)


def test_env_schalter_aus(monkeypatch):
    monkeypatch.setenv("PLAN_FOLLOW_EDIT_GUARD", "0")
    args = {"path": "/srv/projekt/app.py", "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


def test_config_schalter_aus(monkeypatch):
    monkeypatch.setattr(policy, "_CTX", _Ctx(False))
    args = {"path": "/srv/projekt/app.py", "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


def test_config_schalter_an(monkeypatch):
    monkeypatch.setattr(policy, "_CTX", _Ctx(True))
    out = policy.on_tool_execution("write_file", {"path": "/srv/projekt/app.py"}, _sentinel)
    assert _blocked(out)


def test_tmp_und_scratch_exempt(monkeypatch, tmp_path):
    scratch = Path.home() / ".hermes" / "cache" / "scratch"
    for p in ("/tmp/x.py", "/var/tmp/x.py", str(scratch / "probe.py"), str(tmp_path / "x.py")):
        args = {"path": p, "content": "x"}
        assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)
    custom = tmp_path / "custom-tmp"
    monkeypatch.setenv("TMPDIR", str(custom))
    args = {"path": str(custom / "x.py"), "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


def test_escape_aus_scratch_blockiert():
    scratch = Path.home() / ".hermes" / "cache" / "scratch"
    out = policy.on_tool_execution(
        "write_file",
        {"path": str(scratch / ".." / ".." / ".." / ".." / "srv" / "x.py")},
        _sentinel,
    )
    assert _blocked(out)


def test_leerer_pfad_blockiert():
    out = policy.on_tool_execution("write_file", {"content": "x"}, _sentinel)
    assert _blocked(out)


def test_kein_dict_passthrough():
    assert policy.on_tool_execution("write_file", "kaputt", _sentinel) == ("NEXT", "kaputt")


def test_andere_tools_unberuehrt():
    for tool, args in (("read_file", {"path": "/srv/x.py"}), ("terminal", {"command": "ls"})):
        assert policy.on_tool_execution(tool, args, _sentinel) == ("NEXT", args)


def test_markdown_guard_bleibt_vorrangig():
    out = policy.on_tool_execution(
        "write_file",
        {"path": "/srv/plan.md", "content": "# Plan\n- [ ] eins\n- [ ] zwei\n- [ ] drei\n"},
        _sentinel,
    )
    assert _blocked(out)
    assert "Markdown-Plan" in out


def test_edit_guard_direkt_randfaelle():
    assert policy._edit_guard_replacement("read_file", {"path": "/srv/x.py"}) is None
    assert policy._edit_guard_replacement("write_file", "x") is None
    assert policy.edit_guard_enabled() is True
