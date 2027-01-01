"""0.6.5 Betrieb: Telemetrie, Fingerprint-Performance, back-Override, Bridge-Konsolidierung."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage import gates, hooks
from plan_follow.plan_stage import state as stage_state
from plan_follow.plan_stage.state import (
    StageError,
    classify_fail_reason,
    create_state,
    load_state,
    record_gate_telemetry,
    save_state,
    status_metrics,
)
from plan_follow.plan_stage.tool import stage_tool


def call(**args):
    return json.loads(stage_tool(args))


# --- Telemetrie -------------------------------------------------------------


def test_classify_fail_reason_groups():
    assert classify_fail_reason("verify exit 1") == "verify_failed"
    assert classify_fail_reason("verify timeout (300s)") == "timeout"
    assert classify_fail_reason("verify nicht startbar: boom") == "start_failed"
    assert classify_fail_reason("kein verify-Command gesetzt (stage op=start verify=...)") == "verify_missing"
    assert classify_fail_reason("REVIEW verdict pass, aber 2 Finding(s) >= high") == "review_findings"
    assert classify_fail_reason("REVIEW verdict changes") == "review_verdict"
    assert classify_fail_reason("Pfade ausserhalb der Deklaration geaendert: b.py") == "scope"
    assert classify_fail_reason("VERSION nicht geaendert (Versionsbump fehlt)") == "version"
    assert classify_fail_reason("build exit 2") == "build"
    assert classify_fail_reason("repo nicht gefunden: /x") == "repo"
    assert classify_fail_reason("Dateien seit dem Gate geaendert — Gate erneut") == "stale"
    assert classify_fail_reason("REVIEW.md fehlt (Clean-Context-Review, Verdict pass)") == "missing_file"
    assert classify_fail_reason("") == "unknown"
    assert classify_fail_reason("irgendwas anderes") == "other"


def test_record_gate_telemetry_durations_and_groups():
    state = create_state("t1", grade="S")
    record_gate_telemetry(state, "verify", "pass", "verify exit 0", 1.2345)
    record_gate_telemetry(state, "verify", "fail", "verify exit 2", 0.5)
    record_gate_telemetry(state, "verify", "fail", "verify timeout (300s)", 2.0)
    # bool/negativ/Unfug als Dauer: keine Dauer, aber Lauf zaehlt
    record_gate_telemetry(state, "verify", "fail", "verify exit 3", True)
    record_gate_telemetry(state, "verify", "fail", "verify exit 4", -5)
    bucket = state["telemetry"]["gates"]["verify"]
    assert bucket["runs"] == 5 and bucket["pass"] == 1 and bucket["fail"] == 4
    assert bucket["duration_s"] == pytest.approx(3.734, abs=0.002)
    assert bucket["duration_max_s"] == pytest.approx(2.0)
    assert bucket["last_duration_s"] == 0.0
    assert bucket["fail_reasons"] == {"verify_failed": 3, "timeout": 1}
    # State-Validierung akzeptiert Telemetrie
    save_state(state)
    assert load_state(None, "t1")["telemetry"]["gates"]["verify"]["runs"] == 5


def test_status_metrics_aggregates_telemetry():
    first = create_state("a", grade="S")
    record_gate_telemetry(first, "verify", "pass", "verify exit 0", 1.0)
    record_gate_telemetry(first, "verify", "fail", "verify exit 1", 0.5)
    second = create_state("b", grade="S")
    record_gate_telemetry(second, "implement", "pass", "ok", 0.25)
    record_gate_telemetry(second, "implement", "fail", "Pfade ausserhalb der Deklaration geaendert", 0.25)
    metrics = status_metrics([first, second])
    assert metrics["gate_runs"] == 4
    assert metrics["gate_duration_s"] == pytest.approx(2.0)
    assert metrics["gate_duration_max_s"] == pytest.approx(1.0)
    assert metrics["gate_duration_avg_s"] == pytest.approx(0.5)
    assert metrics["fail_reasons"] == {"verify_failed": 1, "scope": 1}


def test_validate_state_rejects_bad_telemetry():
    state = create_state("bad", grade="S")
    state["telemetry"] = {"gates": {"verify": "kaputt"}}
    with pytest.raises(StageError, match="telemetry.gates.verify"):
        save_state(state)


def test_op_gate_records_telemetry_and_duration(repo):
    state = create_state(
        "t1", grade="M", repo=str(repo), files=["a.py"], verify="false"
    )
    state["stage"] = "implement"
    save_state(state)
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")

    gate = call(op="gate", task_id="t1", advance=False)
    assert gate["status"] == "pass"
    assert isinstance(gate["duration_s"], (int, float)) and gate["duration_s"] >= 0
    loaded = load_state(None, "t1")
    impl = loaded["telemetry"]["gates"]["implement"]
    assert impl["runs"] == 1 and impl["pass"] == 1
    assert impl["last_duration_s"] == pytest.approx(gate["duration_s"])
    assert loaded["gates"]["implement"]["duration_s"] == pytest.approx(gate["duration_s"])

    assert call(op="advance", task_id="t1")["stage"] == "verify"
    failed = call(op="gate", task_id="t1")
    assert failed["status"] == "fail" and "verify exit" in failed["reason"]
    loaded = load_state(None, "t1")
    verify = loaded["telemetry"]["gates"]["verify"]
    assert verify["runs"] == 1 and verify["fail"] == 1
    assert verify["fail_reasons"] == {"verify_failed": 1}
    assert verify["duration_s"] >= 0
    metrics = call(op="status")["metrics"]
    assert metrics["gate_runs"] == 2
    assert metrics["fail_reasons"] == {"verify_failed": 1}
    assert metrics["gate_duration_s"] >= 0


def test_subagent_stop_records_review_telemetry():
    state = create_state("t1", grade="M")
    state["stage"] = "review"
    state["pending_review"] = {"nonce": "n1"}
    save_state(state)
    hooks.on_subagent_stop(child_summary=json.dumps({
        "verdict": "changes", "nonce": "n1",
        "findings": [{"file": "a.py", "line": 1, "severity": "high", "text": "Bug"}],
    }))
    loaded = load_state(None, "t1")
    bucket = loaded["telemetry"]["gates"]["review"]
    assert bucket["runs"] == 1 and bucket["fail"] == 1
    assert bucket["fail_reasons"] == {"review_findings": 1}
    assert bucket["duration_s"] >= 0
    assert loaded["gates"]["review"]["by"] == "subagent_stop"
    assert isinstance(loaded["gates"]["review"]["duration_s"], (int, float))


# --- tree_fingerprint Performance -------------------------------------------


def test_tree_fingerprint_prunes_skip_directories(repo, monkeypatch):
    for rel in ("tests/test_a.py", "node_modules/pkg/x.py", "venv/lib/y.py", ".git/objects/z.py"):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1\n", encoding="utf-8")
    visited: list[str] = []
    real_walk = gates.os.walk

    def tracking_walk(top, *args, **kwargs):
        for root, dirs, files in real_walk(top, *args, **kwargs):
            visited.append(str(root))
            yield root, dirs, files

    monkeypatch.setattr(gates.os, "walk", tracking_walk)
    fp = gates.tree_fingerprint(str(repo), [], ["*.py"], None)
    joined = "\n".join(visited)
    assert ".git" not in joined and "node_modules" not in joined and "venv" not in joined
    assert (repo / "tests" / "test_a.py").exists()

    (repo / "tests" / "test_a.py").write_text("x = 2\n", encoding="utf-8")
    assert gates.tree_fingerprint(str(repo), [], ["*.py"], None) != fp


def test_tree_fingerprint_detects_fast_same_size_rewrite(repo):
    folder = repo / "tests"
    folder.mkdir()
    target = folder / "test_cache.py"
    # Same-Size-Rewrites direkt hintereinander: Linux-Timestamps haben coarse
    # Aufloesung (ms), deshalb darf der Digest nicht stat-only gecacht werden.
    target.write_text("x = 0\n", encoding="utf-8")
    previous = gates.tree_fingerprint(str(repo), [], ["tests/*"], None)
    for index in range(1, 21):
        target.write_text(f"x = {index % 10}\n", encoding="utf-8")
        current = gates.tree_fingerprint(str(repo), [], ["tests/*"], None)
        assert current != previous, f"Rewrite nicht erkannt (index={index})"
        previous = current


def test_op_gate_uses_expected_fingerprint_and_detects_post_change(repo):
    state = create_state("t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "implement"
    save_state(state)
    (repo / "a.py").write_text("print('neu')\n", encoding="utf-8")
    # Datei zwischen Gate-Lauf und Persist aendern: muss fail sein
    real_tree = gates.tree_fingerprint
    calls: list[int] = []

    def flaky_tree(*args, **kwargs):
        calls.append(1)
        value = real_tree(*args, **kwargs)
        if len(calls) == 1:
            (repo / "a.py").write_text("print('noch neuer')\n", encoding="utf-8")
        return value

    # tool importiert tree_fingerprint als Modulglobals; dort patchen
    from plan_follow.plan_stage import tool
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(tool, "tree_fingerprint", flaky_tree)
        gate = call(op="gate", task_id="t1")
    finally:
        monkeypatch.undo()
    assert gate["status"] == "fail"
    assert "seit dem Gate geaendert" in gate["reason"]
    assert len(calls) == 2  # pre_fp + Pruefung unter Lock (statt 4)


# --- back-Limit Override ----------------------------------------------------


def test_back_force_reason_overrides_limit_and_logs(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    for index in range(2):
        assert call(op="gate", task_id="t1")["status"] == "pass"
        call(op="advance", task_id="t1")
        assert call(op="back", task_id="t1", reason=f"r{index}")["ok"] is True
    call(op="gate", task_id="t1")
    call(op="advance", task_id="t1")
    denied = call(op="back", task_id="t1", reason="r2")
    assert denied["ok"] is False and "force_reason" in denied["error"]

    forced = call(op="back", task_id="t1", reason="r2", force_reason="Lead gibt frei")
    assert forced["ok"] and forced["forced"] is True and forced["backs"] == 3
    loaded = load_state(None, "t1")
    assert loaded["backs"] == 3
    force_entries = [h for h in loaded["history"] if h.get("by") == "force"]
    assert len(force_entries) == 1
    assert "back-Limit 2" in force_entries[0]["reason"] and "Lead gibt frei" in force_entries[0]["reason"]


# --- Bridge-Konsolidierung --------------------------------------------------


def test_bridge_uses_shared_state_schema_and_constants():
    assert bridge.GRADE_STAGES is stage_state.GRADE_STAGES
    assert bridge.STATUSES is stage_state.STATUSES
    assert bridge.STATE_VERSION == stage_state.STATE_VERSION
    state = bridge.build_initial_state(
        "p1", "t1", grade="M", files="a.py", globs="tests/*", status="pending",
        base_head="abc123", verify="true", repo="/tmp/r",
    )
    expected = create_state(
        "t1", plan_id="p1", grade="M", files=["a.py"], globs=["tests/*"],
        verify="true", repo="/tmp/r",
    )
    assert state["version"] == expected["version"] == 1
    assert state["stages"] == expected["stages"]
    assert state["files"] == ["a.py"] and state["globs"] == ["tests/*"]
    assert state["status"] == "pending" and state["base_head"] == "abc123"
    stage_state.validate_state(state)
