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
