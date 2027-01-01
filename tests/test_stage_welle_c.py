"""Welle C1 (2027-01-01): tote Ops (lesson/next/handoff) entfernt + C5 Fehlertext-Plan-ID.

Grundlage: Analyse references/stage-analyse-2027-01.md (B5) — 0 Calls fuer lesson/next/handoff
in 12 Tagen (2067 stage-Calls), Fehlerhinweise ohne Plan-ID ("task_id=t1" allein).
"""

from __future__ import annotations

import json

import pytest
from plan_follow.plan_stage import tool as stage_tool_mod
from plan_follow.plan_stage.tool import OPS, STAGE_SCHEMA, stage_tool


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(tmp_path / "plans"))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)


def test_tote_ops_nicht_mehr_in_ops_und_schema():
    for op in ("next", "lesson", "handoff"):
        assert op not in OPS
    enum = STAGE_SCHEMA["parameters"]["properties"]["op"]["enum"]
    for op in ("next", "lesson", "handoff"):
        assert op not in enum
    assert "gate" in enum and "cleanup" in enum and len(OPS) == 12


@pytest.mark.parametrize("op", ["next", "lesson", "handoff"])
def test_tote_op_ist_unbekannt(op):
    out = json.loads(stage_tool({"op": op, "task_id": "t1"}))
    assert out["ok"] is False and "Unbekannter op" in out["error"]


def test_error_call_context_loest_plan_id_via_bindung(monkeypatch):
    monkeypatch.setattr(stage_tool_mod, "_resolve_task", lambda work: ("p-x", "t1"))
    assert stage_tool_mod._error_call_context({"task_id": "t1"}) == "task_id=t1, plan_id=p-x"


def test_error_call_context_behaelt_explizite_plan_id(monkeypatch):
    def _fail(work):
        raise AssertionError("_resolve_task darf bei expliziter plan_id nicht gefragt werden")

    monkeypatch.setattr(stage_tool_mod, "_resolve_task", _fail)
    assert stage_tool_mod._error_call_context(
        {"task_id": "t1", "plan_id": "p-z"}
    ) == "task_id=t1, plan_id=p-z"


def test_enrich_haengt_plan_id_an_hinweis(monkeypatch):
    monkeypatch.setattr(stage_tool_mod, "_resolve_task", lambda work: ("p-y", "t1"))
    msg = stage_tool_mod._enrich_stage_error(
        "Kein Stage-State fuer 't1' — erst stage(op=start)", {"task_id": "t1"}
    )
    assert "plan_id=p-y" in msg and "Hinweis:" in msg
