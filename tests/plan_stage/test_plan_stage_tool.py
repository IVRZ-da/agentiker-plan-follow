"""Dispatcher `stage`: Flow S, Plan-JSON, Fehler, brief/status/abort/handoff."""

from __future__ import annotations

import json
from pathlib import Path

from plan_follow.plan_stage.paths import plans_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import stage_tool


def call(**args):
    return json.loads(stage_tool(args))


def test_unknown_op_returns_error():
    result = call(op="nope")
    assert result["ok"] is False
    assert "Unbekannter op" in result["error"]


def _m_at_implement(repo) -> None:
    """Grade M auf Stufe implement (manueller Flow; S wuerde per p1f auto-advancen)."""
    state = create_state("t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "implement"
    save_state(state)


def test_flow_s_start_current_gate_auto_advance_done(repo):
    started = call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    assert started["ok"] and started["stage"] == "implement"
    (repo / "a.py").write_text("print('x')\n")

    current = call(op="current", task_id="t1")
    assert current["stage"] == "implement"
    assert current["gate"] == "offen" and current["stale"] is False

    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass"
    assert gate["auto_advanced"] is True and gate["stage"] == "verify"
    assert gate["task_status"] == "active"
    assert gate["next"] == "auto-advanced auf 'verify' — stage op=gate"

    done = call(op="gate", task_id="t1")
    assert done["status"] == "pass"
    assert done["auto_advanced"] is True and done["task_status"] == "done"
    assert done["next"] == "auto-advanced — Task done"


def test_gate_fail_blocks_advance(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="false")
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1")["status"] == "pass"       # implement ok
    call(op="advance", task_id="t1")
    gate = call(op="gate", task_id="t1")                          # verify rot
    assert gate["status"] == "fail" and gate["evidence"]["exit"] != 0
    result = call(op="advance", task_id="t1")
    assert result["ok"] is False and "nicht gruen" in result["error"]


def test_start_reads_plan_json(repo):
    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan123.json").write_text(json.dumps({
        "plan_id": "plan123",
        "repo": str(repo),
        "tasks": {"t7": {"id": "t7", "name": "Fix", "files": ["a.py"], "verify": "true"}},
    }), encoding="utf-8")

    started = call(op="start", task_id="t7", plan_id="plan123", grade="S")
    assert started["ok"] and started["plan_id"] == "plan123"
    state = load_state("plan123", "t7")
    assert state["files"] == ["a.py"]
    assert state["verify"] == "true"
    assert state["repo"] == str(repo)
    assert call(op="current", task_id="t7", plan_id="plan123")["stage"] == "implement"


def test_start_unknown_plan_returns_error():
    result = call(op="start", task_id="t1", plan_id="gibtesnicht", grade="S")
    assert result["ok"] is False and "Plan nicht gefunden" in result["error"]


def test_start_unknown_plan_task_error(repo):
    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "p1.json").write_text(json.dumps({
        "plan_id": "p1", "repo": str(repo),
        "tasks": {"t1": {"id": "t1", "name": "Fix", "files": ["a.py"], "verify": "true"}},
    }), encoding="utf-8")
    result = call(op="start", task_id="t9", plan_id="p1", grade="S")
    assert result["ok"] is False and "nicht im Plan" in result["error"]


def test_start_from_plan_maps_grade(repo):
    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tasks = {
        "a": {"id": "a", "name": "Docs", "files": ["a.py"], "verify": "true",
              "kind": "docs", "review_profile": "none"},
        "b": {"id": "b", "name": "Bugfix", "files": ["a.py"], "verify": "true",
              "kind": "bugfix", "review_profile": "unit-test"},
        "c": {"id": "c", "name": "Full", "files": ["a.py"], "verify": "true",
              "review_profile": "full"},
        "d": {"id": "d", "name": "Docs2", "files": ["a.py"], "verify": "true",
              "kind": "docs", "review_profile": "none"},
    }
    (folder / "pf.json").write_text(json.dumps({
        "plan_id": "pf", "repo": str(repo), "tasks": tasks,
    }), encoding="utf-8")
    small = call(op="start", task_id="a", plan_id="pf")
    assert small["grade"] == "S" and small["grade_source"] == "plan"
    medium = call(op="start", task_id="b", plan_id="pf")
    assert medium["grade"] == "M"
    large = call(op="start", task_id="c", plan_id="pf")
    assert large["grade"] == "L"
    explicit = call(op="start", task_id="d", plan_id="pf", grade="M")
    assert explicit["grade"] == "M" and explicit["grade_source"] == "arg"


def test_start_twice_errors():
    call(op="start", task_id="t1", grade="S")
    result = call(op="start", task_id="t1", grade="S")
    assert result["ok"] is False and "existiert" in result["error"]


def test_brief_writes_file_and_returns_text():
    call(op="start", task_id="t1", grade="S", goal="Was fixen")
    result = call(op="brief", task_id="t1")
    assert result["ok"]
    assert "STAGE 1/2" in result["brief"] and "implement" in result["brief"]
    assert "Was fixen" in result["brief"]
    assert Path(result["path"]).exists()


def test_current_reports_stale_after_edit_with_verify_pass(repo):
    # Grade M bleibt an der Stufe (S waere per p1f nach dem Gate schon done).
    state = create_state("t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "verify"
    save_state(state)
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    (repo / "a.py").write_text("print('y')\n")
    current = call(op="current", task_id="t1")
    assert current["stale"] is True and current["stage"] == "verify"


def test_status_lists_tasks():
    call(op="start", task_id="t1", grade="S")
    result = call(op="status")
    assert result["ok"] and result["count"] == 1
    assert result["tasks"][0]["task_id"] == "t1"


def test_status_filter():
    call(op="start", task_id="t1", grade="S")
    call(op="start", task_id="t2", grade="S")
    call(op="abort", task_id="t2", reason="weg")
    active = call(op="status", status="active")
    assert active["count"] == 1 and active["tasks"][0]["task_id"] == "t1"
    aborted = call(op="status", status="aborted")
    assert aborted["count"] == 1 and aborted["tasks"][0]["task_id"] == "t2"
    assert call(op="status")["count"] == 2


def test_status_counts_metrics(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    call(op="start", task_id="t2", grade="S", repo=str(repo), files=["a.py"], verify="false")
    (repo / "a.py").write_text("print('y')\n")
    call(op="gate", task_id="t2")
    call(op="advance", task_id="t2")
    assert call(op="gate", task_id="t2")["status"] == "fail"
    call(op="abort", task_id="t2", reason="rot")
    result = call(op="status")
    metrics = result["metrics"]
    assert metrics["tasks"] == 2 and metrics["done"] == 1 and metrics["aborted"] == 1
    assert metrics["gates_pass"] == 3 and metrics["gates_fail"] == 1
    filtered = call(op="status", status="done")
    assert filtered["metrics"]["tasks"] == 1 and filtered["metrics"]["done"] == 1


def test_gate_verify_detects_change_during_run(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"],
         verify="echo more >> a.py")
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    assert call(op="gate", task_id="t1")["status"] == "pass"
    call(op="advance", task_id="t1")
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "fail"
    assert "waehrend des Gates" in gate["reason"] or "seit dem Gate" in gate["reason"]


def test_force_advance_not_counted_as_gate_pass(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    forced = call(op="advance", task_id="t1", force_reason="Hotfix")
    assert forced["ok"] and forced["forced"] is True
    metrics = call(op="status")["metrics"]
    assert metrics["gates_pass"] == 0 and metrics["gates_fail"] == 0
    assert metrics["forced"] == 1


def test_metrics_count_repeated_implement_fail(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "b.py").write_text("print('offnder')\n", encoding="utf-8")
    assert call(op="gate", task_id="t1")["status"] == "fail"
    assert call(op="gate", task_id="t1")["status"] == "fail"
    metrics = call(op="status")["metrics"]
    assert metrics["gates_fail"] == 2


def test_status_not_truncated_by_limit():
    from plan_follow.plan_stage.state import create_state, save_state

    for index in range(55):
        save_state(create_state(f"t{index:02d}", grade="S"))
    result = call(op="status")
    assert result["count"] == 55
    assert result["metrics"]["tasks"] == 55


def test_back_invalidates_review_artifacts(repo):
    from plan_follow.plan_stage.paths import task_dir

    call(op="start", task_id="t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    tdir = task_dir(load_state(None, "t1"))
    (tdir / "NOTES.md").write_text("f\n", encoding="utf-8")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    (repo / "a.py").write_text("print('x')\n")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    assert load_state(None, "t1")["stage"] == "review"
    call(op="review", task_id="t1")
    assert load_state(None, "t1")["pending_review"]
    (tdir / "REVIEW.md").write_text("## Verdict: pass\n", encoding="utf-8")
    back = call(op="back", task_id="t1", reason="neu")
    assert back["ok"]
    assert not (tdir / "REVIEW.md").exists()
    state = load_state(None, "t1")
    assert state.get("pending_review") is None and state.get("review") is None


def test_history_entries_normalized(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    call(op="back", task_id="t1", reason="zurueck")
    keys = {"at", "by", "from", "to", "reason"}
    history = load_state(None, "t1")["history"]
    assert len(history) >= 3
    assert all(set(entry) == keys for entry in history)
    call(op="start", task_id="t2", grade="S", repo=str(repo), files=["a.py"], verify="true")
    call(op="advance", task_id="t2", force_reason="hotfix")
    forced = load_state(None, "t2")["history"]
    assert all(set(entry) == keys for entry in forced)
    forced_entries = [entry for entry in forced if entry["by"] == "force"]
    assert forced_entries and forced_entries[-1]["reason"] == "hotfix"


def test_next_op_gate_pass_suggests_advance(repo):
    _m_at_implement(repo)
    (repo / "a.py").write_text("print('x')\n")
    first = call(op="next", task_id="t1")
    assert first["ok"] and first["next_op"] == "gate"
    assert first["next"] == "stage op=gate task_id=t1"
    call(op="gate", task_id="t1", advance=False)
    second = call(op="next", task_id="t1")
    assert second["next_op"] == "advance"
    assert second["next"] == "stage op=advance task_id=t1"
    assert "Diff" in second["deliverable"]


def test_advance_returns_deliverable_next(repo):
    _m_at_implement(repo)
    (repo / "a.py").write_text("print('x')\n")
    call(op="gate", task_id="t1", advance=False)
    advanced = call(op="advance", task_id="t1")
    assert advanced["deliverable"].startswith("EVIDENCE")
    assert advanced["next"].startswith("stage op=gate task_id=t1")
    assert advanced["next_op"] == "gate"
    back = call(op="back", task_id="t1", reason="verify")
    assert back["ok"] and back["stage"] == "implement"
    assert back["deliverable"].startswith("Diff") and back["next_op"] == "gate"


def test_abort_requires_reason_and_sets_status():
    call(op="start", task_id="t1", grade="S")
    failed = call(op="abort", task_id="t1")
    assert failed["ok"] is False and "reason" in failed["error"]
    result = call(op="abort", task_id="t1", reason="obsolet")
    assert result["ok"] and result["status"] == "aborted"


def test_restart_op_after_abort(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1")["status"] == "pass"
    call(op="abort", task_id="t1", reason="reset")
    restarted = call(op="restart", task_id="t1")
    assert restarted["ok"] and restarted["stage"] == "implement"
    assert restarted["restarted"] is True
    state = load_state(None, "t1")
    assert state["status"] == "active" and state["stage"] == "implement"
    archived = Path(restarted["archived"])
    assert archived.is_dir() and (archived / "state.json").exists()
    again = call(op="restart", task_id="t1")
    assert again["ok"] is False and "aktiv" in again["error"]


def test_restart_failure_rolls_back(repo):
    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "rp.json").write_text(json.dumps({
        "plan_id": "rp", "repo": str(repo),
        "tasks": {"t1": {"id": "t1", "name": "Fix", "files": ["a.py"], "verify": "true"}},
    }), encoding="utf-8")
    call(op="start", task_id="t1", plan_id="rp", grade="S")
    call(op="abort", task_id="t1", reason="x", plan_id="rp")
    (folder / "rp.json").unlink()
    failed = call(op="restart", task_id="t1", plan_id="rp")
    assert failed["ok"] is False and "Plan nicht gefunden" in failed["error"]
    state = load_state("rp", "t1")
    assert state["status"] == "aborted"
    from plan_follow.plan_stage.paths import task_dir
    assert not list(task_dir(state).glob("archive-*"))
    assert (task_dir(state) / "state.json").exists()


def test_handoff_writes_file():
    call(op="start", task_id="t1", grade="S")
    result = call(op="handoff", task_id="t1")
    assert result["ok"]
    assert "HANDOFF" in Path(result["path"]).read_text(encoding="utf-8")


def test_ops_default_to_active_task(repo):
    _m_at_implement(repo)
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="current")["task_id"] == "t1"
    assert call(op="gate", advance=False)["status"] == "pass"
    assert call(op="advance")["stage"] == "verify"
    assert call(op="brief")["ok"] is True
    assert call(op="handoff")["ok"] is True
    assert call(op="abort", reason="test")["status"] == "aborted"
    assert call(op="current")["ok"] is False


def test_missing_task_returns_error():
    result = call(op="current", task_id="ghost")
    assert result["ok"] is False and "Kein Stage-State" in result["error"]


def test_back_moves_stage_and_requires_reason(repo):
    _m_at_implement(repo)
    (repo / "a.py").write_text("print('x')\n")
    assert call(op="gate", task_id="t1", advance=False)["status"] == "pass"
    assert call(op="advance", task_id="t1")["stage"] == "verify"
    missing = call(op="back", task_id="t1")
    assert missing["ok"] is False and "reason" in missing["error"]
    result = call(op="back", task_id="t1", reason="verify rot")
    assert result["ok"] and result["stage"] == "implement" and result["backs"] == 1
    # M hat vor implement noch understand
    first = call(op="back", task_id="t1", reason="nochmal")
    assert first["ok"] and first["stage"] == "understand"
    second = call(op="back", task_id="t1", reason="nochmal2")
    assert second["ok"] is False and "erste" in second["error"]


def test_back_limit_two(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    for index in range(2):
        assert call(op="gate", task_id="t1")["status"] == "pass"
        call(op="advance", task_id="t1")
        assert call(op="back", task_id="t1", reason=f"r{index}")["ok"] is True
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    third = call(op="back", task_id="t1", reason="r2")
    assert third["ok"] is False and "Limit" in third["error"]


def test_gate_on_done_task_returns_error(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    result = call(op="gate", task_id="t1")
    assert result["ok"] is False and "done" in result["error"]
