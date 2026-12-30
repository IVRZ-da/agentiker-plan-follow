"""Terminal-Edit-Guard-Tests (Task terminal_edit_guard, 0.8.24)."""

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


@pytest.mark.parametrize(
    "command",
    [
        "sed -i 's/a/b/' src/x.py",
        "echo hi > src/x.py",
        "echo hi >> src/x.py",
        "printf x | tee src/x.py",
        "rm src/x.py",
        "mv a.py b.py",
        "cp a.py b.py",
        "truncate -s 0 src/x.py",
        "touch src/new.py",
        "dd if=/dev/zero of=src/x bs=1",
        "patch -p1 < fix.diff",
        "ls && rm src/x.py",
        "sudo chmod 600 src/x.py",
        "grep foo src/x.py && echo hi > src/x.py",
    ],
)
def test_schreibbefehle_blockiert(command):
    out = policy.on_tool_execution("terminal", {"command": command}, _sentinel)
    assert _blocked(out)
    assert "Kein aktiver plan_follow-Plan" in out
    assert "plan_create(" in out


@pytest.mark.parametrize(
    "command",
    [
        "cat src/x.py",
        "grep -n foo src/x.py",
        "ls -la",
        "git status",
        "git log --oneline -5",
        "pytest tests -q",
        "systemctl --user status hermes-gateway",
        "echo hi > /dev/null",
        "cmd 2>/dev/null",
        "cmd 2>&1",
        "echo 'a > b' && cat src/x.py",
        "cat src/x.py | grep rm",
    ],
)
def test_lesebefehle_frei(command):
    args = {"command": command}
    assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)


def test_tmp_ziele_exempt(tmp_path, monkeypatch):
    scratch = Path.home() / ".hermes" / "cache" / "scratch"
    for command in (
        "echo x > /tmp/probe.py",
        f"echo x > {scratch}/p.py",
        "rm -rf /tmp/foo",
        "sed -i 's/a/b/' /tmp/f",
    ):
        args = {"command": command}
        assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "my-tmp"))
    args = {"command": f"echo x > {tmp_path}/my-tmp/p.py"}
    assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)


def test_gemischt_mit_repo_pfad_blockiert():
    out = policy.on_tool_execution(
        "terminal", {"command": "echo x > /tmp/a && sed -i 's/a/b/' src/x.py"}, _sentinel
    )
    assert _blocked(out)
    out = policy.on_tool_execution(
        "terminal", {"command": "rm /tmp/a src/x.py"}, _sentinel
    )
    assert _blocked(out)


def test_aktiver_plan_passthrough(monkeypatch):
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    args = {"command": "echo hi > src/x.py"}
    assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)


def test_env_und_config_schalter(monkeypatch):
    args = {"command": "rm src/x.py"}
    monkeypatch.setenv("PLAN_FOLLOW_EDIT_GUARD", "0")
    assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)
    monkeypatch.delenv("PLAN_FOLLOW_EDIT_GUARD")
    monkeypatch.setattr(policy, "_CTX", _Ctx(False))
    assert policy.on_tool_execution("terminal", args, _sentinel) == ("NEXT", args)


def test_randfaelle():
    assert policy._terminal_edit_guard_replacement(None) is None
    assert policy._terminal_edit_guard_replacement("   ") is None
    assert policy._terminal_edit_guard_replacement("cat x.py") is None
    out = policy._terminal_edit_guard_replacement("echo " + "x" * 200 + " > src/x.py")
    assert out is not None
    assert "x" * 200 not in out
    assert "..." in out
