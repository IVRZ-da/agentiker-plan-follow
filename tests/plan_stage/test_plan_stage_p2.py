"""P2: Base-Commit-Tracking, back-Zielstufe, Verdict-Parser, Hook-Pfad-Scoping."""

from __future__ import annotations

import json

from conftest import git
from plan_follow.plan_stage import gates, hooks
from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import stage_tool


def call(**args):
    return json.loads(stage_tool(args))


def _mk(stage: str, *, task_id: str = "t1", grade: str | None = None, **kw) -> dict:
    if grade is None:
        if stage in ("implement", "verify"):
            grade = "S"
        elif stage in ("design", "release"):
            grade = "L"
        else:
            grade = "M"
    repo = str(kw.pop("repo", ""))
    state = create_state(task_id, grade=grade, repo=repo, **kw)
    stages = state["stages"]
    idx = stages.index(stage)
    for prev in stages[:idx]:
        state["gates"][prev] = {"status": "pass", "reason": "ok", "evidence": {}}
    state["stage"] = stage
    save_state(state)
    return state


# --- t1: Base-Commit-Tracking ------------------------------------------------


def test_start_records_base_head(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    state = load_state(None, "t1")
    assert state["base_head"] == gates.git_head(str(repo))


def test_change_committed_before_start_not_counted(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "fail" and "keine Aenderung" in gate["reason"]


def test_commit_before_implement_gate_passes(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('neu')\n")
    git(repo, "add", "a.py")
    git(repo, "commit", "-q", "-m", "change")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass" and "a.py" in gate["evidence"]["changed"]


def test_commit_of_undeclared_path_still_offender(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "b.py").write_text("print('fremd')\n")
    git(repo, "add", "b.py")
    git(repo, "commit", "-q", "-m", "fremd")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "fail" and "b.py" in gate["evidence"]["offenders"]


def test_commit_before_release_gate_passes(repo):
    state = _mk("release", repo=repo, files=["CHANGELOG.md"], verify="true")
    state["base_head"] = gates.git_head(str(repo))
    (repo / "CHANGELOG.md").write_text("# Changelog\n")
    git(repo, "add", "CHANGELOG.md")
    git(repo, "commit", "-q", "-m", "changelog")
    state["gates"]["verify"] = {
        "status": "pass",
        "fingerprint": gates.tree_fingerprint(str(repo), ["CHANGELOG.md"], [], state["base_head"]),
    }
    save_state(state)
    status, _, evidence = gates.check_gate(state, "release")
    assert status == "pass"
    assert "CHANGELOG.md" in evidence["changed"]


def test_commit_after_base_stays_not_stale(repo):
    state = _mk("verify", repo=repo, files=["a.py"], verify="true")
    state["base_head"] = gates.git_head(str(repo))
    (repo / "a.py").write_text("print('v1')\n")
    gates.run_gate(state)
    assert gates.refresh_stale(state) is False
    git(repo, "add", "a.py")
    git(repo, "commit", "-q", "-m", "change")
    assert gates.refresh_stale(state) is False


def test_state_without_base_head_still_valid(repo):
    state = create_state("t2", grade="S", repo=str(repo))
    assert state["base_head"] is None
    save_state(state)
    assert load_state(None, "t2")["base_head"] is None


# --- t2: back mit Zielstufe + Verdict-Parser ---------------------------------


def test_back_from_review_defaults_to_implement(repo):
    call(op="start", task_id="t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    (task_dir(load_state(None, "t1")) / "NOTES.md").write_text("n\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    assert call(op="current", task_id="t1")["stage"] == "review"
    back = call(op="back", task_id="t1", reason="review finding")
    assert back["ok"] and back["stage"] == "implement" and back["backs"] == 1


def test_back_resets_gates(repo):
    call(op="start", task_id="t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    tdir = task_dir(load_state(None, "t1"))
    (tdir / "NOTES.md").write_text("n\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    call(op="advance", task_id="t1")
    (tdir / "REVIEW.md").write_text("## Verdict: changes\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "fail"
    back = call(op="back", task_id="t1", reason="review finding")
    assert back["ok"] and back["stage"] == "implement"
    state = load_state(None, "t1")
    assert "implement" not in state["gates"]
    assert "verify" not in state["gates"]
    assert "review" not in state["gates"]
    blocked = call(op="advance", task_id="t1")
    assert blocked["ok"] is False and "Gate" in blocked["error"]
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    assert call(op="advance", task_id="t1")["stage"] == "verify"


def test_back_with_explicit_target_and_invalid_targets(repo):
    call(op="start", task_id="t1", grade="L", repo=str(repo), files=[], verify="true")
    (task_dir(load_state(None, "t1")) / "NOTES.md").write_text("n\n")
    assert call(op="gate", task_id="t1")["status"] == "pass"
    call(op="advance", task_id="t1")
    (task_dir(load_state(None, "t1")) / "DESIGN.md").write_text("d\n")
    assert call(op="gate", task_id="t1")["status"] == "pass"
    call(op="advance", task_id="t1")
    later = call(op="back", task_id="t1", reason="x", target="release")
    assert later["ok"] is False and "nicht vor" in later["error"]
    unknown = call(op="back", task_id="t1", reason="x", target="quatsch")
    assert unknown["ok"] is False and "keine Stufe" in unknown["error"]
    ok = call(op="back", task_id="t1", reason="x", target="understand")
    assert ok["ok"] and ok["stage"] == "understand"


def test_review_verdict_tolerant_runde_header():
    state = _mk("review")
    (task_dir(state) / "REVIEW.md").write_text(
        "# REVIEW\n\n## Verdict (Runde 2): PASS — 0 Findings\n", encoding="utf-8"
    )
    assert gates.check_gate(state, "review")[0] == "pass"


def test_review_verdict_first_line_wins():
    state = _mk("review")
    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: pass\n\nSelbstcheck: Runde 1 verdict changes (behoben)\n", encoding="utf-8"
    )
    assert gates.check_gate(state, "review")[0] == "pass"
    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: changes\n\nEroeffnung: verdict: pass war falsch\n", encoding="utf-8"
    )
    assert gates.check_gate(state, "review")[0] == "fail"


# --- t3: post_tool_call-Hook pfad-gescopet -----------------------------------


def _stale_ready(repo, files):
    state = create_state("t1", grade="S", repo=str(repo), files=files)
    state["gates"]["verify"] = {"status": "pass"}
    save_state(state)
    return state


def test_hook_ignores_edit_outside_repo(repo, tmp_path):
    _stale_ready(repo, ["a.py"])
    hooks.on_post_tool_call(tool_name="write_file", args={"path": str(tmp_path / "x.md")})
    assert load_state(None, "t1")["stale"] is False


def test_hook_ignores_edit_of_undeclared_file(repo):
    _stale_ready(repo, ["a.py"])
    hooks.on_post_tool_call(tool_name="patch", args={"path": str(repo / "README.md")})
    assert load_state(None, "t1")["stale"] is False
    hooks.on_post_tool_call(tool_name="patch", args={"path": str(repo / "a.py")})
    assert load_state(None, "t1")["stale"] is True


def test_hook_marks_stale_without_args_conservative(repo):
    _stale_ready(repo, ["a.py"])
    hooks.on_post_tool_call(tool_name="patch")
    assert load_state(None, "t1")["stale"] is True
