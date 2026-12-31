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


_real_active_plan_exists = policy._active_plan_exists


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


_FLAT_TOOLS = [
    "code_replace_body", "code_rename", "code_refactor", "code_batch_refactor", "code_move",
    "code_safe_delete", "code_insert_before", "code_insert_after", "code_migration", "code_format",
]


@pytest.mark.parametrize("tool", _FLAT_TOOLS)
def test_r19_a3_flat_code_write_tool_ohne_plan_blockiert(tool):
    out = policy.on_tool_execution(
        tool, {"path": "/srv/projekt/app.py", "dry_run": False}, _sentinel
    )
    assert _blocked(out), tool


@pytest.mark.parametrize("tool", _FLAT_TOOLS)
def test_r19_a3_flat_code_preview_und_mit_plan_frei(tool, monkeypatch):
    args = {"path": "/srv/projekt/app.py", "dry_run": True}
    assert policy.on_tool_execution(tool, args, _sentinel) == ("NEXT", args)
    args_nodry = {"path": "/srv/projekt/app.py"}
    assert policy.on_tool_execution(tool, args_nodry, _sentinel) == ("NEXT", args_nodry)
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    write_args = {"path": "/srv/projekt/app.py", "dry_run": False}
    assert policy.on_tool_execution(tool, write_args, _sentinel) == ("NEXT", write_args)


def test_r19_a3_flat_code_dry_run_null_zaehlt_als_schreiben():
    out = policy.on_tool_execution(
        "code_replace_body", {"path": "/srv/projekt/app.py", "dry_run": 0}, _sentinel
    )
    assert _blocked(out)


def test_r19_a5_v4a_patch_nach_tmp_ohne_plan_frei():
    args = {"mode": "patch", "patch": "*** Update File: /tmp/r19a5/x.py\n@@\n-a\n+b\n"}
    assert policy.on_tool_execution("patch", args, _sentinel) == ("NEXT", args)


def test_r19_a5_v4a_patch_repo_ohne_plan_blockiert():
    args = {"mode": "patch", "patch": "*** Update File: /srv/projekt/app.py\n@@\n-a\n+b\n"}
    assert _blocked(policy.on_tool_execution("patch", args, _sentinel))


def test_r19_a5_v4a_gemischt_tmp_und_repo_blockiert():
    args = {"mode": "patch", "patch": (
        "*** Update File: /tmp/r19a5/a.py\n@@\n-a\n+b\n"
        "*** Delete File: /srv/projekt/b.py\n"
    )}
    assert _blocked(policy.on_tool_execution("patch", args, _sentinel))


def test_r19_a5_v4a_move_to_repo_blockiert():
    args = {"mode": "patch", "patch": (
        "*** Update File: /tmp/r19a5/a.py\n*** Move to: /srv/projekt/b.py\n@@\n-a\n+b\n"
    )}
    assert _blocked(policy.on_tool_execution("patch", args, _sentinel))


def test_r19_a5_v4a_stage_state_mit_aktivem_plan_blockiert(monkeypatch, tmp_path):
    monkeypatch.setattr(policy, "_stage_dir", lambda: tmp_path / "stage")
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    state_file = tmp_path / "stage" / "p1" / "t1" / "state.json"
    args = {"mode": "patch", "patch": f"*** Update File: {state_file}\n@@\n-a\n+b\n"}
    out = policy.on_tool_execution("patch", args, _sentinel)
    assert _blocked(out)
    assert "stage" in out


def test_r19_a5_v4a_markdown_plan_blockiert():
    args = {"mode": "patch", "patch": (
        "*** Add File: /srv/projekt/plan.md\n+# Plan\n+- [ ] eins\n- [ ] zwei\n- [ ] drei\n"
    )}
    out = policy.on_tool_execution("patch", args, _sentinel)
    assert _blocked(out)
    assert "Markdown" in out


def test_r19_a4_completed_plan_zaehlt_nicht_als_aktiv(monkeypatch):
    monkeypatch.setattr(policy, "_active_plan_exists", _real_active_plan_exists)
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda recover=False: {
        "plan_id": "p1", "status": "completed", "current_task": None,
        "tasks": {"t1": {"status": "completed"}},
    })
    assert policy._active_plan_exists() is False
    out = policy.on_tool_execution(
        "write_file", {"path": "/srv/projekt/app.py", "content": "x"}, _sentinel
    )
    assert _blocked(out)


def test_r19_a4_aktiver_plan_mit_offenem_task_zaehlt(monkeypatch):
    monkeypatch.setattr(policy, "_active_plan_exists", _real_active_plan_exists)
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda recover=False: {
        "plan_id": "p1", "status": "active", "current_task": "t2",
        "tasks": {"t1": {"status": "completed"}, "t2": {"status": "in_progress"}},
    })
    assert policy._active_plan_exists() is True
    args = {"path": "/srv/projekt/app.py", "content": "x"}
    assert policy.on_tool_execution("write_file", args, _sentinel) == ("NEXT", args)


def test_r19_a4_plan_mit_nur_erledigten_tasks_zaehlt_nicht(monkeypatch):
    monkeypatch.setattr(policy, "_active_plan_exists", _real_active_plan_exists)
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda recover=False: {
        "plan_id": "p1", "status": "active",
        "tasks": {"t1": {"status": "completed"}, "t2": {"status": "aborted"}},
    })
    assert policy._active_plan_exists() is False


@pytest.mark.parametrize(
    "cmd",
    [
        "env FOO=1 rm src/x.py",
        "sudo -u jo rm src/x.py",
        "nohup touch src/x.py",
        "git apply fix.patch",
        "git checkout -- src/x.py",
        "git restore src/x.py",
        "git reset --hard HEAD~1",
        "git clean -fd",
        "git rm src/x.py",
        "git switch main",
        "find src -name '*.pyc' -delete",
        "find src -name '*.pyc' -exec rm {} ;",
        "ls src | xargs rm",
        "sed -i -e 's/a/b/' /srv/projekt/x.py",
        "echo hi | tee src/x.py",
        "dd if=/dev/zero of=src/x bs=1",
        "python3 -c \"import os; os.remove('src/x.py')\"",
        "python3 -c \"open('src/x.py','w').write('x')\"",
        "find . -name x -exec rm {} \\;",
    ],
)
def test_r19_a1_wrapper_und_schreibprogramme_blocken(cmd):
    assert _blocked(_term(cmd)), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git status",
        "git log --oneline -3",
        "find src -name '*.pyc'",
        "ls | xargs cat",
        "sed -e 's/a/b/' src/x.py",
        "echo hi | tee",
        "dd if=/dev/zero of=/tmp/r19-dd bs=1 count=1",
        "python3 -c \"import shutil; shutil.copy('/tmp/a','/tmp/b')\"",
        "python3 -c \"print(1)\"",
        "python3 script.py",
        "bash -c 'ls'",
    ],
)
def test_r19_a1_nicht_schreibende_varianten_frei(cmd):
    out = _term(cmd)
    assert out == ("NEXT", {"command": cmd}), out
