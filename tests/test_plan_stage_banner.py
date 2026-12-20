"""Tests fuer die Stage-Zeile im plan_follow-Banner (p1d, docs/STAGE_BRIDGE.md)."""

from __future__ import annotations

import pytest
from plan_follow import plan_hooks
from plan_follow import plan_stage_bridge as bridge

CURRENT = {
    "plan_id": "p1",
    "task_id": "T1",
    "name": "Fix",
    "files": ["a.py"],
    "progress": "0/1",
}


@pytest.fixture(autouse=True)
def _stage_env(tmp_path, monkeypatch):
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


def _write_state(**fields):
    state = bridge.build_initial_state(
        "p1", "T1", grade="M", goal="Fix", files=["a.py"], verify="pytest -q",
    )
    state.update(fields)
    bridge.save_stage_state(state)
    return state


def _joined(lines) -> str:
    return "\n".join(lines)


def test_header_ohne_state_hat_keine_stage_zeile():
    lines = plan_hooks._build_task_header(CURRENT)
    assert "Stage:" not in _joined(lines)
    assert lines[-1] == "║                                       ║"


def test_header_enthaelt_stage_zeile():
    _write_state()
    lines = plan_hooks._build_task_header(CURRENT)
    joined = _joined(lines)
    assert "Stage: [STAGE 1/4 understand] gate: offen" in joined
    stage_idx = next(i for i, text in enumerate(lines) if text.startswith("║  Stage: "))
    progress_idx = next(i for i, text in enumerate(lines) if text.startswith("║  Progress: "))
    assert stage_idx == progress_idx + 1
    assert lines[-1] == "║                                       ║"


def test_stage_line_zeigt_gate_pass_und_advance():
    _write_state(stage="implement", gates={"implement": {"status": "pass"}})
    joined = _joined(plan_hooks._build_task_header(CURRENT))
    assert "[STAGE 2/4 implement] gate: pass" in joined
    assert "naechster: stage op=advance task_id=T1" in joined


def test_stage_line_zeigt_stale_und_gate_op():
    _write_state(stage="implement", gates={"implement": {"status": "pass"}}, stale=True)
    joined = _joined(plan_hooks._build_task_header(CURRENT))
    assert "gate: pass STALE" in joined
    assert "naechster: stage op=gate task_id=T1" in joined


def test_stage_line_for_current_ohne_state_none():
    assert plan_hooks._stage_line_for_current(CURRENT) is None


def test_stage_line_for_current_nutzt_plan_id_aus_current():
    _write_state()
    line = plan_hooks._stage_line_for_current(CURRENT)
    assert line is not None
    assert line.startswith("[STAGE 1/4 understand]")
    assert "task: T1" in line


def test_stage_line_for_current_fallback_auf_aktiven_plan(monkeypatch):
    _write_state()
    current = {k: v for k, v in CURRENT.items() if k != "plan_id"}
    monkeypatch.setattr(
        plan_hooks.plan_core, "_get_active_plan",
        lambda *a, **kw: {"plan_id": "p1"},
    )
    line = plan_hooks._stage_line_for_current(current)
    assert line is not None
    assert "task: T1" in line


def test_kaputter_state_wird_sichtbar_und_kippt_banner_nicht():
    path = bridge.stage_state_path("p1", "T1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ kaputt", encoding="utf-8")

    lines = plan_hooks._build_task_header(CURRENT)
    joined = _joined(lines)
    assert "Stage: ⚠️ Stage-Banner fehlgeschlagen: StageBridgeError" in joined
    assert "CURRENT TASK: T1" in joined


def test_freier_task_ohne_state_keine_zeile():
    path = bridge.stage_state_path("p1", "T2")
    assert not path.exists()
    current = {**CURRENT, "task_id": "T2"}
    assert plan_hooks._stage_line_for_current(current) is None
