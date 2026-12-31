"""Bug-Hunt R19 Welle 2 — Edit-Guard/Policy-Regressionstests.

R19-A1: gequotete Schreibziele wurden vor der Pruefung gestrippt -> Bypass.
    Jetzt: shlex-Tokenizer, Quotes liefern echte Ziele, Redirects/Wrapper/nested -c.
R19-A7: Plan-Read-Guard war Substring-basiert (git commit -m mit Plan-Pfad im Text
    wurde durch plan_list ersetzt). Jetzt: echtes Lese-Kommando + Pfadargument.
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
        'echo hi > "src/x.py"',
        "echo hi > 'src/x.py'",
        'cp /tmp/x "/home/jo/pfad/x.py"',
        'cat > "x.py" <<EOF\nbody\nEOF',
        "bash -c 'echo hi > src/x.py'",
        "python3 -c \"open('src/x.py','w').write('x')\"",
        "echo hi > src/x.py",
        "cp /tmp/x rel.py",
    ],
)
def test_r19_a1_gequotete_schreibziele_blocken(cmd):
    assert _blocked(_term(cmd)), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "echo hi > /tmp/r19-ok.txt",
        "ls -la",
        "cat README.md",
        "git status",
        'grep -rn "sed -i" docs 2>/dev/null || true',
        "python3 -c \"print(open('src/x.py').read())\"",
    ],
)
def test_r19_a1_lese_und_temp_befehle_frei(cmd):
    out = _term(cmd)
    assert out == ("NEXT", {"command": cmd}), out


def test_r19_a7_git_commit_mit_plan_pfad_im_text_ist_kein_plan_read():
    cmd = 'git commit -m "fix: grep ~/.hermes/plans/plans_index.json handling"'
    assert policy._terminal_is_plan_read(cmd) is False
    assert _term(cmd) == ("NEXT", {"command": cmd})


def test_r19_a7_echtes_plan_lesen_wird_erkannt():
    plans = plan_core.PLANS_DIR
    assert policy._terminal_is_plan_read("cat ~/.hermes/plans/x.json") is True
    assert policy._terminal_is_plan_read(f"head -5 {plans}/x.json") is True
    assert policy._terminal_is_plan_read("grep foo ~/.hermes/plans/plans_index.json") is True
    assert policy._terminal_is_plan_read('python3 -c "print(open(\''
                                         + str(plans) + '/x.json\').read())"') is True
    assert policy._terminal_is_plan_read("cat /etc/hosts") is False
