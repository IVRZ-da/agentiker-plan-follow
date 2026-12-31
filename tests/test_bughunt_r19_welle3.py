"""Bug-Hunt R19 Welle 3 — Policy-P3-Regressionstests (Terminal-Grenzen, Stage-Read, Schreibschutz).

R19-A2: fd-/Clobber-Redirects (1>, 2>, &>, >|, 1>>) landen als Schreibziel.
R19-A6: /tmp-Exemption blockt /etc-Lesen nicht mehr; 'cp /tmp/x rel.py' blockt.
R19-A13: git apply/restore/checkout, find -delete, xargs/env-Wrapper, bash -c, python -c, ln.
"""

from __future__ import annotations

import pytest
from plan_follow import plan_core, policy


@pytest.fixture(autouse=True)
def _reset_policy(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "_CTX", None)
    monkeypatch.delenv("PLAN_FOLLOW_POLICY", raising=False)
    monkeypatch.delenv("PLAN_FOLLOW_EDIT_GUARD", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path / ".hermes" / "plans")
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)


def _sentinel(args):
    return ("NEXT", args)


def _blocked(out):
    return isinstance(out, str) and "[plan_follow Policy]" in out


def _term(cmd):
    return policy.on_tool_execution("terminal", {"command": cmd}, _sentinel)


@pytest.mark.parametrize(
    "cmd",
    [
        "echo hi 1> src/x.py",
        "echo hi 2> src/x.py",
        "echo hi >| src/x.py",
        "echo hi &> src/x.py",
        "echo hi 1>> src/x.py",
    ],
)
def test_r19_a2_fd_und_clobber_redirects_blocken(cmd):
    assert _blocked(_term(cmd)), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "echo x > /tmp/a.py && ls /etc",
        "echo x > /tmp/a.py; cat /etc/hostname",
        "echo x > /tmp/a.py; /usr/bin/python3 -c pass",
        "dd if=/dev/zero of=/dev/null bs=1 count=1",
    ],
)
def test_r19_a6_tmp_exemption_ohne_false_positive(cmd):
    out = _term(cmd)
    assert out == ("NEXT", {"command": cmd}), out


@pytest.mark.parametrize("cmd", ["cp /tmp/x rel.py", "mv /tmp/a b.txt"])
def test_r19_a6_relative_schreibziele_blocken(cmd):
    assert _blocked(_term(cmd)), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git apply fix.patch",
        "git restore src/x.py",
        "git checkout -- src/x.py",
        "find src -name '*.pyc' -delete",
        "ls src/x.py | xargs rm",
        "xargs rm -f",
        "bash -c 'echo hi > src/x.py'",
        'sh -lc "sed -i s/a/b/ src/x.py"',
        "env rm src/x.py",
        "python3 -c \"open('src/x.py','w').write('x')\"",
        "ln -s /tmp/x /srv/projekt/x.py",
    ],
)
def test_r19_a13_write_bypasses_blocken(cmd):
    assert _blocked(_term(cmd)), cmd


@pytest.mark.parametrize("cmd", ["git format-patch -1", "git diff --stat", "ls -la"])
def test_r19_a13_harmlose_befehle_frei(cmd):
    out = _term(cmd)
    assert out == ("NEXT", {"command": cmd}), out


def test_r19_a8_stage_terminal_strukturell(monkeypatch, tmp_path):
    stage_dir = tmp_path / ".hermes" / "plugin-data" / "agentiker-stage"
    monkeypatch.setattr(policy, "_stage_dir", lambda: stage_dir)
    out = _term("cat ${HOME}/.hermes/plugin-data/agentiker-stage/active.json")
    assert isinstance(out, str) and "stage-Tool" in out
    for cmd in (
        "echo 'backup ~/.hermes/plugin-data/agentiker-stage/active.json'",
        "grep -n foo /tmp/a.json",
    ):
        assert _term(cmd) == ("NEXT", {"command": cmd}), cmd


def test_r19_a10_search_files_templates_exempt(monkeypatch):
    plans = plan_core.PLANS_DIR
    tpl = plans / "templates"
    tpl.mkdir(parents=True, exist_ok=True)
    args = {"pattern": "x", "path": str(tpl), "target": "content"}
    assert policy.on_tool_execution("search_files", args, _sentinel) == ("NEXT", args)

    monkeypatch.setattr(policy, "_search_plans", lambda q: "TREFFER")
    args2 = {"pattern": "x", "path": str(plans), "target": "content"}
    out = policy.on_tool_execution("search_files", args2, _sentinel)
    assert isinstance(out, str) and "plan_search" in out


class _Cfg:
    def __init__(self, v):
        self.v = v

    def get_config(self, key, default=None):
        return self.v


@pytest.mark.parametrize(
    "val,expect",
    [(0, False), (1, True), (False, False), (True, True), ("false", False), ("true", True),
     ("0", False), ("", False)],
)
def test_r19_a12_bool_setting_numerisch(val, expect, monkeypatch):
    monkeypatch.setattr(policy, "_CTX", _Cfg(val))
    monkeypatch.delenv("PLAN_FOLLOW_EDIT_GUARD", raising=False)
    assert policy.edit_guard_enabled() is expect


def test_r19_a9_plan_store_write_immer_blockiert(monkeypatch):
    plans = plan_core.PLANS_DIR
    plan_file = str(plans / "p1.json")
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    for tool in ("write_file", "patch", "code_replace_body"):
        args = {"path": plan_file, "content": "x", "new_string": "y", "dry_run": False}
        out = policy.on_tool_execution(tool, args, _sentinel)
        assert _blocked(out), tool
        assert "Plan-Store" in out
    out = policy.on_tool_execution(
        "patch", {"mode": "patch", "patch": f"*** Delete File: {plan_file}\n"}, _sentinel
    )
    assert _blocked(out) and "Plan-Store" in out
    out = _term(f"echo x > {plan_file}")
    assert _blocked(out) and "Plan-Store" in out
    args = {"path": "/srv/projekt/app.py", "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


def test_r19_a11_execute_code_schreibaufruf_ohne_plan_blockiert(monkeypatch):
    code = "from hermes_tools import write_file\nwrite_file('/srv/projekt/app.py', 'x')"
    out = policy.on_tool_execution("execute_code", {"code": code}, _sentinel)
    assert _blocked(out)
    ro = {"code": "import json\nprint(json.load(open('/etc/hosts')))"}
    assert policy.on_tool_execution("execute_code", ro, _sentinel) == ("NEXT", ro)
    tmpc = {"code": "from hermes_tools import write_file\nwrite_file('/tmp/x.py', 'x')"}
    assert policy.on_tool_execution("execute_code", tmpc, _sentinel) == ("NEXT", tmpc)
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    args = {"code": code}
    assert policy.on_tool_execution("execute_code", args, _sentinel) == ("NEXT", args)


def test_r19_a11_skill_manage_schreibop_ohne_plan_blockiert(monkeypatch):
    args = {"skill": "x", "operations": [
        {"action": "patch", "name": "x", "old_string": "a", "new_string": "b"}
    ]}
    out = policy.on_tool_execution("skill_manage", args, _sentinel)
    assert _blocked(out)
    readonly = {"skill": "x", "operations": [{"action": "view"}]}
    assert policy.on_tool_execution("skill_manage", readonly, _sentinel) == ("NEXT", readonly)
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    assert policy.on_tool_execution("skill_manage", args, _sentinel) == ("NEXT", args)
