"""Tests fuer die Stage-Blockade in plan_complete (p1c, docs/STAGE_BRIDGE.md)."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_tools import plan_complete_tool, plan_create_tool


def _parse(output: str) -> dict:
    text = output.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


@pytest.fixture
def temp_plans(monkeypatch, tmp_path):
    test_plans = tmp_path / "plans_block"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    plan_core._reset_cache()
    yield test_plans


@pytest.fixture
def stage_dir(tmp_path, monkeypatch):
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


CODE_TASK = {"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"}
DOCS_TASK = {"id": "D1", "name": "Doku", "kind": "docs", "verify": "test -f docs/a.md"}


def _create(plan_id: str, tasks: list) -> dict:
    out = _parse(plan_create_tool({
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": tasks,
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    return out


def _complete(task_id: str) -> dict:
    return _parse(plan_complete_tool({"task_id": task_id, "skip_review": True}))


def _set_state(plan_id: str, task_id: str, **fields) -> None:
    state = bridge.read_stage_state(plan_id, task_id)
    assert state is not None
    state.update(fields)
    bridge.save_stage_state(state)


# ─── Blockade ────────────────────────────────────────────────────────────────

def test_plan_complete_blockiert_bei_aktivem_state(temp_plans, stage_dir):
    _create("p-block", [CODE_TASK])
    assert bridge.read_stage_state("p-block", "T1") is not None

    out = _complete("T1")
    assert out["status"] == "error", out
    err = out["error"]
    assert "Stage-Gate offen" in err
    assert "Stufe 1/4 'understand'" in err
    assert "stage(op=gate, task_id=T1, plan_id=p-block)" in err

    plan = plan_core._load_plan("p-block")
    assert plan["tasks"]["T1"]["status"] != "completed"
    assert plan["current_task"] == "T1"


def test_plan_complete_blockiert_bei_gruenem_gate_auf_letzter_stufe(temp_plans, stage_dir):
    _create("p-green", [CODE_TASK])
    _set_state("p-green", "T1", stage="review", gates={"review": {"status": "pass"}})

    out = _complete("T1")
    assert out["status"] == "error", out
    assert "Stage-Gate offen" in out["error"]
    assert "stage(op=advance, task_id=T1, plan_id=p-green)" in out["error"]


def test_plan_complete_blockiert_bei_stale(temp_plans, stage_dir):
    _create("p-stale", [CODE_TASK])
    _set_state(
        "p-stale", "T1", stage="implement",
        gates={"implement": {"status": "pass"}}, stale=True,
    )

    out = _complete("T1")
    assert out["status"] == "error", out
    assert "stale" in out["error"]
    assert "stage(op=gate, task_id=T1, plan_id=p-stale)" in out["error"]


def test_plan_complete_blockiert_bei_kaputtem_state(temp_plans, stage_dir):
    _create("p-corrupt", [CODE_TASK])
    path = bridge.stage_state_path("p-corrupt", "T1")
    path.write_text("{ kaputt", encoding="utf-8")

    out = _complete("T1")
    assert out["status"] == "error", out
    assert "Stage-State nicht lesbar" in out["error"]
    assert plan_core._load_plan("p-corrupt")["tasks"]["T1"]["status"] != "completed"


# ─── Freigabe ────────────────────────────────────────────────────────────────

def test_plan_complete_erlaubt_nach_done(temp_plans, stage_dir):
    _create("p-done", [CODE_TASK])
    state = bridge.read_stage_state("p-done", "T1")
    _set_state(
        "p-done", "T1", status="done", stage=state["stages"][-1],
        gates={state["stages"][-1]: {"status": "pass"}},
    )

    out = _complete("T1")
    assert out.get("status") == "completed", out
    assert plan_core._load_plan("p-done")["tasks"]["T1"]["status"] == "completed"


def test_plan_complete_erlaubt_nach_aborted(temp_plans, stage_dir):
    _create("p-abort", [CODE_TASK])
    _set_state("p-abort", "T1", status="aborted")

    out = _complete("T1")
    assert out.get("status") == "completed", out


def test_plan_complete_ohne_state_laeuft_durch(temp_plans, stage_dir):
    _create("p-docs", [DOCS_TASK])
    assert bridge.read_stage_state("p-docs", "D1") is None

    out = _complete("D1")
    assert out.get("status") == "completed", out
