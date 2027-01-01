"""P4: Repo-Config/strictness/force_reason, subagent_stop-Hook, op lesson, E2E."""

from __future__ import annotations

import json
from pathlib import Path

from plan_follow.plan_stage import gates, hooks
from plan_follow.plan_stage.paths import plans_dir, task_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import stage_tool


def call(**args):
    return json.loads(stage_tool(args))


def _write_cfg(repo, data):
    (repo / ".stage.json").write_text(json.dumps(data), encoding="utf-8")


# --- t1: Config / strictness / force_reason ---------------------------------


def test_config_grade_verify_fallback(repo):
    _write_cfg(repo, {"grade": "S", "verify": "true"})
    call(op="start", task_id="t1", repo=str(repo), files=["a.py"])
    state = load_state(None, "t1")
    assert state["grade"] == "S" and state["verify"] == "true"


def test_config_skip_paths_ignored(repo):
    _write_cfg(repo, {"skip_paths": ["*.lock", ".stage.json"]})
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    (repo / "deps.lock").write_text("x\n")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass"
    assert "deps.lock" not in gate["evidence"]["changed"]


def test_strictness_warn_enforce_off(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    warn = hooks.on_pre_verify(changed_paths=["a.py"])
    assert warn["action"] == "continue"
    _write_cfg(repo, {"strictness": "enforce"})
    block = hooks.on_pre_verify(changed_paths=["a.py"])
    assert block["decision"] == "block" and "offen" in block["reason"]
    _write_cfg(repo, {"strictness": "off"})
    assert hooks.on_pre_verify(changed_paths=["a.py"]) is None
    assert hooks.on_pre_llm_call() is None


def test_force_reason_advances_and_logs(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    forced = call(op="advance", task_id="t1", force_reason="Hotfix, Chef hat zugestimmt")
    assert forced["ok"] and forced["forced"] is True and forced["stage"] == "verify"
    state = load_state(None, "t1")
    assert state["gates"]["implement"]["status"] == "pass"
    assert state["gates"]["implement"]["evidence"]["forced"] is True
    assert any(h.get("by") == "force" for h in state["history"])


# --- t2: subagent_stop hook --------------------------------------------------


def _review_ready(nonce: str | None = "n1"):
    state = create_state("t1", grade="M")
    state["stage"] = "review"
    if nonce:
        state["pending_review"] = {"nonce": nonce}
    save_state(state)
    return state


def test_subagent_stop_writes_review_changes_and_gate_fails():
    state = _review_ready()
    summary = json.dumps({"verdict": "changes", "nonce": "n1", "findings": [
        {"file": "a.py", "line": 3, "severity": "high", "text": "Guard fehlt"}]})
    hooks.on_subagent_stop(child_summary=summary)
    text = (task_dir(state) / "REVIEW.md").read_text(encoding="utf-8")
    assert "## Verdict: changes" in text and "Guard fehlt" in text
    assert gates.check_gate(state, "review")[0] == "fail"
    loaded = load_state(None, "t1")
    assert loaded["review"]["findings"] == 1
    assert loaded["gates"]["review"]["status"] == "fail"


def test_subagent_stop_pass_and_ignores_non_json():
    state = _review_ready()
    hooks.on_subagent_stop(child_summary="Fertig, alles gut.")
    assert not (task_dir(state) / "REVIEW.md").exists()
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n1", "findings": []}))
    assert gates.check_gate(state, "review")[0] == "pass"


def test_subagent_stop_requires_nonce():
    state = _review_ready("n1")
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "findings": []}))
    assert not (task_dir(state) / "REVIEW.md").exists()
    hooks.on_subagent_stop(child_summary=json.dumps(
        {"verdict": "pass", "findings": [], "nonce": "falsch"}))
    assert not (task_dir(state) / "REVIEW.md").exists()
    hooks.on_subagent_stop(child_summary=json.dumps(
        {"verdict": "pass", "findings": [], "nonce": "n1"}))
    assert (task_dir(state) / "REVIEW.md").exists()


def test_subagent_stop_runs_review_gate():
    _review_ready("n1")
    hooks.on_subagent_stop(child_summary=json.dumps(
        {"verdict": "pass", "findings": [], "nonce": "n1"}))
    loaded = load_state(None, "t1")
    assert loaded["gates"]["review"]["status"] == "pass"
    assert loaded["gates"]["review"].get("fingerprint")
    assert loaded["gate_fingerprint"] == loaded["gates"]["review"]["fingerprint"]
    assert loaded.get("pending_review") is None
    loaded["pending_review"] = {"nonce": "n2"}
    save_state(loaded)
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "changes", "nonce": "n2", "findings": [
        {"file": "a.py", "line": 1, "severity": "high", "text": "Bug"}]}))
    assert load_state(None, "t1")["gates"]["review"]["status"] == "fail"


def test_subagent_stop_ignores_other_stages():
    state = create_state("t1", grade="S")
    save_state(state)
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "findings": []}))
    assert not (task_dir(state) / "REVIEW.md").exists()


def test_status_metrics_counts_history():
    _review_ready("n1")
    hooks.on_subagent_stop(child_summary=json.dumps({
        "verdict": "changes", "nonce": "n1",
        "findings": [{"file": "a.py", "line": 1, "severity": "high", "text": "Bug"}],
    }))
    loaded = load_state(None, "t1")
    loaded["pending_review"] = {"nonce": "n2"}
    save_state(loaded)
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n2", "findings": []}))
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 1
    assert metrics["gates_fail"] == 1
    assert metrics["gates_pass"] == 1
    # Legacy-State ohne counters: Endzustand zaehlt weiterhin.
    legacy = create_state("legacy", grade="S")
    legacy["gates"]["implement"] = {"status": "pass"}
    legacy["gates"]["verify"] = {"status": "fail"}
    legacy["review"] = {"verdict": "changes"}
    save_state(legacy)
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 2
    assert metrics["gates_fail"] == 2
    assert metrics["gates_pass"] == 2


def _review_ready_task(task_id: str, nonce: str):
    state = create_state(task_id, grade="M")
    state["stage"] = "review"
    state["pending_review"] = {"nonce": nonce}
    save_state(state)
    return state


def test_subagent_stop_parallel_nonce():
    _review_ready_task("t1", "n-eins")
    _review_ready_task("t2", "n-zwei")
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n-zwei", "findings": []}))
    loaded1 = load_state(None, "t1")
    loaded2 = load_state(None, "t2")
    assert "review" not in (loaded1.get("gates") or {})
    assert loaded1["pending_review"]["nonce"] == "n-eins"
    assert loaded2["pending_review"] is None
    assert loaded2["gates"]["review"]["status"] == "pass"
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n-falsch", "findings": []}))
    assert load_state(None, "t1")["pending_review"]["nonce"] == "n-eins"
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n-eins", "findings": []}))
    filled = load_state(None, "t1")
    assert filled["pending_review"] is None
    assert filled["gates"]["review"]["status"] == "pass"


def test_review_pass_keeps_stale():
    state = _review_ready("n1")
    state["stale"] = True
    state["stale_reason"] = "Datei-Edit nach Gate"
    save_state(state)
    hooks.on_subagent_stop(child_summary=json.dumps({"verdict": "pass", "nonce": "n1", "findings": []}))
    loaded = load_state(None, "t1")
    assert loaded["gates"]["review"]["status"] == "pass"
    assert loaded["stale"] is True
    assert loaded["stale_reason"] == "Datei-Edit nach Gate"


def test_status_metrics_counts_history_migration():
    from plan_follow.plan_stage.state import bump_counter

    legacy = create_state("legacy2", grade="S")
    legacy["gates"]["implement"] = {"status": "pass"}
    legacy["gates"]["verify"] = {"status": "pass"}
    legacy["review"] = {"verdict": "changes"}
    save_state(legacy)
    loaded = load_state(None, "legacy2")
    bump_counter(loaded, "gates_fail")
    save_state(loaded)
    metrics = call(op="status")["metrics"]
    assert metrics["gates_pass"] == 2
    assert metrics["gates_fail"] == 1
    assert metrics["review_changes"] == 1


def test_op_gate_review_changes_counts():
    state = _review_ready("n1")
    (task_dir(state) / "REVIEW.md").write_text(
        "## Verdict: changes\n- a.py:1 [high] Bug\n", encoding="utf-8")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "fail"
    loaded = load_state(None, "t1")
    assert loaded["review"]["verdict"] == "changes"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 1 and metrics["gates_fail"] == 1
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 1 and metrics["gates_fail"] == 1
    (task_dir(state) / "REVIEW.md").write_text(
        "## Verdict: changes\n- a.py:1 [high] Anderer Befund\n", encoding="utf-8")
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 2 and metrics["gates_fail"] == 2


def test_review_hook_and_gate_not_double_counted():
    _review_ready("n1")
    hooks.on_subagent_stop(child_summary=json.dumps({
        "verdict": "changes", "nonce": "n1",
        "findings": [{"file": "a.py", "line": 1, "severity": "high", "text": "Bug"}],
    }))
    assert call(op="gate", task_id="t1")["status"] == "fail"
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 1 and metrics["gates_fail"] == 1
    loaded = load_state(None, "t1")
    assert loaded["review"]["findings"] == 1


def test_review_hook_changed_content_counts_once():
    state = _review_ready("n1")
    hooks.on_subagent_stop(child_summary=json.dumps({
        "verdict": "changes", "nonce": "n1",
        "findings": [{"file": "a.py", "line": 1, "severity": "high", "text": "Bug"}],
    }))
    assert call(op="status")["metrics"]["review_changes"] == 1
    (task_dir(state) / "REVIEW.md").write_text(
        "## Verdict: changes\n- a.py:1 [high] Neuer Befund\n", encoding="utf-8")
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 2 and metrics["gates_fail"] == 2
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["review_changes"] == 2 and metrics["gates_fail"] == 2


def test_status_metrics_tolerates_unknown_counter():
    state = create_state("unknown", grade="S")
    state["counters"] = {"gates_pass": 2, "future_counter": 7}
    save_state(state)
    metrics = call(op="status")["metrics"]
    assert metrics["gates_pass"] == 2


def test_status_metrics_rejects_bad_counters():
    from plan_follow.plan_stage.state import StageError as StateError

    bad = create_state("bad", grade="S")
    bad["counters"] = {"gates_pass": "x"}
    try:
        save_state(bad)
    except StateError as exc:
        assert "Counter" in str(exc)
    else:
        raise AssertionError("validierung hat kaputte counters akzeptiert")


# --- t3: op lesson ----------------------------------------------------------


def test_lesson_filters_medium_plus():
    state = _review_ready()
    (task_dir(state) / "REVIEW.md").write_text(
        "# REVIEW\nVerdict: changes\n"
        "- a.py:1 [high] Guard fehlt\n"
        "- a.py:2 [low] Stil\n"
        "- a.py:3 [medium] Test fehlt\n",
        encoding="utf-8",
    )
    result = call(op="lesson", task_id="t1")
    assert result["ok"] and result["count"] == 2
    assert "Guard fehlt" in result["lesson"] and "Stil" not in result["lesson"]
    assert Path(result["path"]).exists()


def test_lesson_without_review_errors():
    call(op="start", task_id="t1", grade="S")
    result = call(op="lesson", task_id="t1")
    assert result["ok"] is False and "REVIEW.md" in result["error"]


# --- t4: E2E plan_id + worktree + review -----------------------------------


def test_e2e_plan_id_worktree_review(repo):
    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan9.json").write_text(json.dumps({
        "plan_id": "plan9", "repo": str(repo),
        "tasks": {"t5": {"id": "t5", "name": "Fix", "files": ["a.py"], "verify": "true"}},
    }), encoding="utf-8")
    started = call(op="start", task_id="t5", plan_id="plan9", grade="S", worktree=True)
    assert started["ok"] and started["worktree"] and started["repo"] == started["worktree"]
    worktree = Path(started["worktree"])
    (worktree / "a.py").write_text("print('e2e')\n")
    assert call(op="gate", task_id="t5", plan_id="plan9")["status"] == "pass"
    review = call(op="review", task_id="t5", plan_id="plan9", verbose=True)
    assert review["ok"] and "a.py" in review["files"] and "print('e2e')" in review["delegate_block"]
