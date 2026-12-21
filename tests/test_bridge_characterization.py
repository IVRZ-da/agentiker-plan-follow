"""Charakterisierungstests fuer plan_stage_bridge (p7-bridge-slim, Release 0.6.12).

Fixieren das oeffentliche Verhalten der Bruecke, bevor Duplikate durch
Importe aus plan_stage/ ersetzt werden. Diese Tests muessen am unveraenderten
Bestand gruen sein.
"""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage import state as stage_state


@pytest.fixture(autouse=True)
def _isolate_stage_data(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    return tmp_path / "stage-data"


def _state(**kw):
    state = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="g", files=["a.py"], verify="pytest -q",
    )
    state.update(kw)
    return state


# ─── Oeffentliche API ────────────────────────────────────────────────────────

def test_public_api_namen_vorhanden():
    for name in (
        "CODE_KINDS", "GRADES", "GRADE_STAGES", "MANUAL_SCOPE", "OFF_KINDS",
        "STATE_VERSION", "StageBridgeError", "activate_plan", "build_initial_state",
        "ensure_stage_state", "grade_for_task", "guard_enabled", "is_code_task",
        "is_stage_blocking", "next_step", "normalize_files", "read_stage_state",
        "resolve_repo", "save_stage_state", "stage_banner_line", "stage_block_reason",
        "stage_data_dir", "stage_state_path", "stage_summary", "stage_task_dir",
        "sync_stage_state", "validate_ids", "validate_state",
        "STATUSES", "read_stage_state", "_PROTECTED_PLUGIN_DATA", "_assert_writable",
        "_git_head",
    ):
        assert hasattr(bridge, name), f"bridge.{name} fehlt"


def test_konstanten_sind_dieselben_objekte_wie_plan_stage_state():
    assert bridge.GRADE_STAGES is stage_state.GRADE_STAGES
    assert bridge.STATUSES is stage_state.STATUSES
    assert bridge.STATE_VERSION == stage_state.STATE_VERSION == 1


def test_stage_bridge_error_ist_exception():
    assert issubclass(bridge.StageBridgeError, Exception)


# ─── Fehlertypen an der Oberflaeche ──────────────────────────────────────────

def test_stage_state_path_rejects_bad_ids_with_stage_bridge_error():
    for plan_id, task_id in (
        ("../evil", "t1"),
        ("plan/1", "t1"),
        ("plan1", "a/b"),
        ("plan1", ".."),
        ("plan1", "."),
        ("plan1", "a\\b"),
        ("plan1", " "),
    ):
        with pytest.raises(bridge.StageBridgeError):
            bridge.stage_state_path(plan_id, task_id)


def test_stage_state_path_rejects_empty_task_id():
    with pytest.raises(bridge.StageBridgeError, match="task_id fehlt"):
        bridge.stage_state_path("plan1", "")


def test_build_initial_state_fehlertypen():
    with pytest.raises(bridge.StageBridgeError):
        bridge.build_initial_state("plan1", "  ")
    with pytest.raises(bridge.StageBridgeError):
        bridge.build_initial_state("plan1", "t1", grade="XL")
    with pytest.raises(bridge.StageBridgeError):
        bridge.build_initial_state("plan1", "t1", status="weird")


def test_read_stage_state_fehlertypen(_isolate_stage_data):
    path = bridge.stage_state_path("plan1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ kaputt", encoding="utf-8")
    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state("plan1", "t1")
    path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state("plan1", "t1")


def test_ensure_stage_state_task_ohne_id_ist_stage_bridge_error():
    with pytest.raises(bridge.StageBridgeError):
        bridge.ensure_stage_state("plan1", {"kind": "fix"})


# ─── validate_ids: Pfad-Ausbruch ─────────────────────────────────────────────

def test_validate_ids_erlaubt_none_leer_und_einfache_ids():
    bridge.validate_ids(None, None)
    bridge.validate_ids("", "")
    bridge.validate_ids("plan-1", "t.1")


@pytest.mark.parametrize(
    ("plan_id", "task_id"),
    [
        ("../evil", "t1"),
        ("plan/1", "t1"),
        ("plan1", "a/b"),
        ("plan1", ".."),
        ("plan1", "."),
        ("plan1", "a\\b"),
        ("plan1", " "),
        ("plan1", "a\x00b"),
    ],
)
def test_validate_ids_pfadausbruch_wirft_stage_bridge_error(plan_id, task_id):
    with pytest.raises(bridge.StageBridgeError):
        bridge.validate_ids(plan_id, task_id)


# ─── validate_state-Fehler ───────────────────────────────────────────────────

def test_validate_state_akzeptiert_gueltigen_state():
    bridge.validate_state(_state())


def test_validate_state_rejects_broken_states():
    base = _state()
    for broken in (
        "kein dict",
        {k: v for k, v in base.items() if k == "task_id"},
        {**base, "version": 99},
        {**base, "grade": "XL"},
        {**base, "status": "weird"},
        {**base, "stages": ["nur", "zwei"]},
        {**base, "stage": "nicht-da"},
        {**base, "files": "a.py"},
        {**base, "globs": "*.py"},
        {**base, "base_head": 123},
        {**base, "gates": []},
        {**base, "history": {}},
        {**base, "task_id": ""},
        {**base, "plan_id": "../evil"},
    ):
        with pytest.raises(bridge.StageBridgeError):
            bridge.validate_state(broken)


# ─── build/read/save-Roundtrip ───────────────────────────────────────────────

def test_build_initial_state_schema_und_defaults():
    state = bridge.build_initial_state(
        "plan1", " t1 ", grade="m", goal="Fix X", files=["a.py", " b.py", ""],
        globs=["*.py"], verify="pytest -q", repo="/repo", base_head="abc123",
    )
    assert state["version"] == bridge.STATE_VERSION == 1
    assert state["task_id"] == "t1"
    assert state["plan_id"] == "plan1"
    assert state["grade"] == "M"
    assert state["status"] == "active"
    assert state["goal"] == "Fix X"
    assert state["files"] == ["a.py", " b.py"]
    assert state["globs"] == ["*.py"]
    assert state["verify"] == "pytest -q"
    assert state["repo"] == "/repo"
    assert state["base_head"] == "abc123"
    assert state["stages"] == list(stage_state.GRADE_STAGES["M"])
    assert state["stage"] == state["stages"][0]
    assert state["gates"] == {}
    assert state["history"][0]["by"] == "start"
    assert state["created_at"] == state["updated_at"]
    assert str(state["created_at"]).endswith("Z")

    pending = bridge.build_initial_state("p", "t2", grade="S", status="pending")
    assert pending["plan_id"] == "p"
    assert pending["grade"] == "S"
    assert pending["stages"] == ["implement", "verify"]
    assert pending["status"] == "pending"
    assert pending["base_head"] is None


def test_read_missing_state_is_none(_isolate_stage_data):
    assert bridge.read_stage_state("plan1", "t1") is None


def test_save_read_roundtrip(_isolate_stage_data):
    state = _state()
    path = bridge.save_stage_state(state)
    assert path == _isolate_stage_data / "plan1" / "t1" / "state.json"
    assert path.exists()
    assert sorted(p.name for p in path.parent.iterdir()) == [".lock", "state.json"]
    assert bridge.read_stage_state("plan1", "t1") == state
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["task_id"] == "t1"
    assert saved["version"] == 1


def test_save_stage_state_invalid_ist_stage_bridge_error(_isolate_stage_data):
    state = _state()
    del state["task_id"]
    with pytest.raises(bridge.StageBridgeError):
        bridge.save_stage_state(state)


# ─── Grade / Code-Task-Regel ─────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("task", "expected"),
    [
        ({"kind": "feature"}, "M"),
        ({"kind": "fix"}, "M"),
        ({"review_profile": "security"}, "M"),
        ({"kind": "release"}, "L"),
        ({"review_profile": "full"}, "L"),
        ({"kind": "docs"}, "S"),
        ({}, "S"),
    ],
)
def test_grade_for_task(task, expected):
    assert bridge.grade_for_task(task) == expected


def test_is_code_task_regeln():
    assert bridge.is_code_task({"kind": "fix"}) is True
    assert bridge.is_code_task({"kind": "docs", "verify": "pytest -q"}) is False
    assert bridge.is_code_task({"kind": "fix", "stage": False}) is False
    assert bridge.is_code_task({"kind": "chore", "verify": "make"}) is True
    assert bridge.is_code_task({"kind": "chore"}) is False
    assert bridge.is_code_task(None) is False


# ─── Summary / Banner / next_step / Blockade ─────────────────────────────────

def test_stage_summary_felder():
    state = _state()
    assert bridge.stage_summary(state) == {
        "task_id": "t1", "plan_id": "plan1", "grade": "M", "stage": "understand",
        "index": 1, "total": 4, "status": "active", "stale": False,
        "gate": "offen", "done": False,
    }


def test_stage_summary_gate_pass_stale_und_done():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}})
    assert bridge.stage_summary(state)["index"] == 2
    assert bridge.stage_summary(state)["gate"] == "pass"
    assert bridge.next_step(state) == "advance"

    state["stale"] = True
    assert bridge.stage_summary(state)["stale"] is True
    assert bridge.next_step(state) == "gate"

    done = _state(status="done", stage="review")
    assert bridge.stage_summary(done)["done"] is True
    assert bridge.next_step(done) == "done"
    aborted = _state(status="aborted")
    assert bridge.stage_summary(aborted)["done"] is False
    assert bridge.next_step(aborted) == "aborted"

    pending = bridge.build_initial_state("p", "t1", grade="M", status="pending")
    assert bridge.next_step(pending) == "pending"


def test_next_step_initial_ist_gate():
    assert bridge.next_step(_state()) == "gate"


def test_stage_banner_line_format():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}})
    assert bridge.stage_banner_line(state) == (
        "[STAGE 2/4 implement] gate: pass | task: t1 | naechster: stage op=advance task_id=t1"
    )
    state["stale"] = True
    line = bridge.stage_banner_line(state)
    assert "gate: pass STALE" in line
    assert "op=gate" in line


def test_stage_block_reason_und_is_stage_blocking():
    assert bridge.stage_block_reason(None) is None
    assert bridge.is_stage_blocking(None) is False
    assert bridge.stage_block_reason(_state(status="done", stage="review")) is None
    assert bridge.stage_block_reason(_state(status="aborted")) is None
    assert bridge.is_stage_blocking(_state(status="done", stage="review")) is False

    state = _state()
    reason = bridge.stage_block_reason(state)
    assert reason is not None
    assert "Stage-Gate offen" in reason
    assert "Stufe 1/4 'understand'" in reason
    assert "Gate: offen" in reason
    assert "stage(op=gate, task_id=t1, plan_id=plan1)" in reason
    assert bridge.is_stage_blocking(state) is True

    pending = bridge.build_initial_state("p", "t1", grade="M", status="pending")
    pending_reason = bridge.stage_block_reason(pending)
    assert pending_reason is not None and "pending" in pending_reason

    manual = bridge.build_initial_state(None, "t1", grade="S")
    manual_reason = bridge.stage_block_reason(manual)
    assert manual_reason is not None
    assert "plan_id=" not in manual_reason
    assert "stage(op=gate, task_id=t1)" in manual_reason


# ─── Guard ───────────────────────────────────────────────────────────────────

def test_assert_writable_guard_verhalten(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAN_FOLLOW_TEST_GUARD", "1")
    assert bridge.guard_enabled() is True
    protected = bridge._PROTECTED_PLUGIN_DATA / "agentiker-stage" / "plan1" / "t1" / "state.json"
    with pytest.raises(RuntimeError, match="Write-Guard aktiv"):
        bridge._assert_writable(protected)
    bridge._assert_writable(tmp_path / "state.json")
    monkeypatch.setenv("PLAN_FOLLOW_TEST_GUARD", "0")
    assert bridge.guard_enabled() is False
    bridge._assert_writable(protected)
