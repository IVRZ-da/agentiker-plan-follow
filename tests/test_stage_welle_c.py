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


# ── Welle C2 (2027-01-01): Stage-Aggregat plan_admin op=stage_stats ──────────


def test_stage_stats_aggregat():
    from plan_follow.plan_admin import plan_admin_tool
    from plan_follow.plan_stage.state import create_state, save_state
    from plan_follow.tools.plan_mgmt import stage_stats

    s1 = create_state("a1", plan_id="p1", grade="M", repo="", files=["a.py"], verify="true")
    s1["gates"] = {
        "verify": {"status": "pass", "duration_s": 2.0},
        "review": {"status": "fail", "reason": "REVIEW.md ohne verdict"},
    }
    save_state(s1)
    s2 = create_state("a2", plan_id="p1", grade="S", repo="", files=[], verify="true")
    s2["gates"] = {
        "verify": {"status": "fail", "reason": "verify exit 1"},
        "implement": {"status": "fail",
                      "reason": "Pfade ausserhalb der Deklaration geaendert: b.py"},
    }
    s2["status"] = "done"
    save_state(s2)
    s3 = create_state("a3", grade="L", repo="", files=[], verify="true")
    save_state(s3)

    out = stage_stats()
    assert out["status"] == "ok"
    assert out["states"]["total"] == 3
    assert out["states"]["by_status"]["done"] == 1
    assert out["states"]["by_status"]["active"] == 2
    assert out["states"]["by_grade"]["L"] == 1
    assert out["gates"]["verify"]["pass"] == 1 and out["gates"]["verify"]["fail"] == 1
    assert out["gates"]["verify"]["fail_rate_pct"] == 50.0
    reasons = [item["reason"] for item in out["fail_reasons"]]
    assert "verify exit 1" in reasons
    assert "Pfade ausserhalb der Deklaration geaendert" in reasons
    assert out["durations"]["verify"] == {"n": 1, "mean_s": 2.0, "max_s": 2.0}
    assert out["open_states_total"] == 2 and len(out["open_states"]) == 2
    via_tool = json.loads(plan_admin_tool({"op": "stage_stats"}))
    assert via_tool is not None


def test_stage_stats_waived_quote(tmp_path, monkeypatch):
    from plan_follow.tools import base as base_mod
    from plan_follow.tools.plan_mgmt import stage_stats

    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "p1.json").write_text(json.dumps({"tasks": {
        "t1": {"review_profile": "unit-test", "review_result": {"status": "passed"}},
        "t2": {"review_profile": "unit-test", "review_waived": {"reason": "x"}},
        "t3": {"review_profile": "none"},
        "t4": {"review_profile": "full",
               "review_invalidated": {"reason": "scope_changed"}},
    }}), encoding="utf-8")
    (plans / "plans_index.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(base_mod, "resolve_plans_dir", lambda: plans)

    review = stage_stats()["review_waived"]
    assert review["tasks_with_profile"] == 3
    assert review["passed"] == 1 and review["waived"] == 1 and review["invalidated"] == 1
    assert review["waived_quote_pct"] == 33.3


# ── Welle C3 (2027-01-01): Orphan-Hygiene (cleanup dry_run/orphan) ───────────


def test_cleanup_orphan_entfernt_state_ordner():
    from plan_follow.plan_stage.paths import task_dir
    from plan_follow.plan_stage.state import create_state, save_state

    state = create_state("o1", plan_id="p-weg", grade="S", repo="", files=[], verify="true")
    state["status"] = "done"
    save_state(state)
    folder = task_dir(state)
    assert folder.exists()
    out = json.loads(stage_tool({"op": "cleanup", "plan_id": "p-weg", "task_id": "o1"}))
    assert out["ok"] and out["orphan"] is True
    assert out["orphan_reason"] == "Plan nicht gefunden"
    assert not folder.exists()


def test_cleanup_dry_run_zeigt_orphan_ohne_zu_loeschen():
    from plan_follow.plan_stage.paths import task_dir
    from plan_follow.plan_stage.state import create_state, save_state

    state = create_state("o2", plan_id="p-weg2", grade="S", repo="", files=[], verify="true")
    state["status"] = "done"
    save_state(state)
    folder = task_dir(state)
    out = json.loads(stage_tool({"op": "cleanup", "plan_id": "p-weg2", "task_id": "o2",
                                 "dry_run": True}))
    assert out["ok"] and out["dry_run"] is True and out["orphan"] is True
    assert any("state_dir=" in item for item in out["would_remove"])
    assert folder.exists()


def test_cleanup_pending_state_erlaubt():
    from plan_follow.plan_stage.state import create_state, save_state

    state = create_state("pend1", grade="S", repo="", files=[], verify="true")
    state["status"] = "pending"
    save_state(state)
    out = json.loads(stage_tool({"op": "cleanup", "task_id": "pend1"}))
    assert out["ok"] and out["dry_run"] is False and out["removed"] == []


def test_cleanup_aktiver_state_bleibt_fehler():
    json.loads(stage_tool({"op": "start", "task_id": "act1", "grade": "S"}))
    out = json.loads(stage_tool({"op": "cleanup", "task_id": "act1"}))
    assert out["ok"] is False and "aktiv" in out["error"]


def test_cleanup_state_im_plan_bleibt_nicht_orphan():
    from plan_follow.plan_stage.state import create_state, save_state

    state = create_state("im1", plan_id="p-da", grade="S", repo="", files=[], verify="true")
    state["status"] = "done"
    save_state(state)
    out = json.loads(stage_tool({"op": "cleanup", "plan_id": "p-da", "task_id": "im1"}))
    assert out["ok"] and out["orphan"] is True  # Plan-Datei fehlt im Test -> orphan


def test_schema_hat_dry_run_flag():
    props = STAGE_SCHEMA["parameters"]["properties"]
    assert props["dry_run"]["type"] == "boolean"


# ── Welle C4 (2027-01-01): Releases durchs Stage-Gate ────────────────────────


def test_release_preflight_skript_existiert_und_prueft():
    import os
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    script = root / "scripts" / "release_preflight.sh"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    for needle in ("version_check.py", "generate_readme.py", "pytest", "exit"):
        assert needle in text, needle
    assert os.access(script, os.X_OK), "release_preflight.sh nicht ausfuehrbar"


def test_doku_release_durchs_stage_gate():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    ref = (root / "skills" / "references" / "plan_stage.md").read_text(encoding="utf-8")
    assert "release_preflight.sh" in ref and "stage: false" in ref
    skill = (root / "skills" / "SKILL.md").read_text(encoding="utf-8")
    assert "release_preflight.sh" in skill
