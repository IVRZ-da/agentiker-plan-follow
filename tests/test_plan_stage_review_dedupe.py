"""Review-Dedupe (p2d): das Stage-Review-Gate akzeptiert
plan_follow review_result=pass; der REVIEW.md-/Nonce-Pfad gilt nur ohne review_result."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage.gates import check_gate
from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import create_state
from plan_follow.plan_stage.tool import stage_tool
from plan_follow.plan_tools import plan_create_tool
from plan_follow.tools.review import _scope_fingerprint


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
    test_plans = tmp_path / "plans_review_dedupe"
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


TASK = {
    "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
    "verify": "test -f a.py", "review_profile": "unit-test",
}


def _setup(plan_id: str, **state_fields) -> None:
    out = _parse(plan_create_tool({
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": [TASK],
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    state = bridge.read_stage_state(plan_id, "T1")
    assert state is not None
    state.update({"stage": "review", "status": "active"})
    state.update(state_fields)
    bridge.save_stage_state(state)


def _save_review_result(plan_id: str, result: dict) -> None:
    plan = plan_core._load_plan(plan_id)
    task = plan["tasks"]["T1"]
    payload = {"issues": [], "summary": "ok", "timestamp": "2026-12-20T00:00:00"}
    if result.get("status") == "passed":
        payload["scope"] = _scope_fingerprint(task)
    payload.update(result)
    task["review_result"] = payload
    plan_core._save_plan(plan)


def _gate(plan_id: str) -> dict:
    return _parse(stage_tool({"op": "gate", "task_id": "T1", "plan_id": plan_id}))


def test_review_gate_akzeptiert_plan_follow_review_result_pass(temp_plans, stage_dir):
    _setup("p-rev")
    _save_review_result("p-rev", {"status": "passed", "passed": True})
    state = bridge.read_stage_state("p-rev", "T1")
    assert not (task_dir(state) / "REVIEW.md").exists()

    out = _gate("p-rev")
    assert out["ok"] and out["status"] == "pass", out
    assert out["reason"] == "plan_follow review_result=pass"
    assert out["evidence"]["source"] == "plan_follow"
    fresh = bridge.read_stage_state("p-rev", "T1")
    assert fresh["gates"]["review"]["status"] == "pass"


def test_ohne_review_result_bleibt_der_nonce_pfad_aktiv(temp_plans, stage_dir):
    _setup("p-nonce")
    out = _gate("p-nonce")
    assert out["ok"] and out["status"] == "fail"
    assert "REVIEW.md fehlt" in out["reason"]

    state = bridge.read_stage_state("p-nonce", "T1")
    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: pass\n\nSelbstcheck: keine Findings\n", encoding="utf-8"
    )
    out = _gate("p-nonce")
    assert out["status"] == "pass", out
    assert out["reason"].startswith("REVIEW verdict pass")


def test_veralteter_scope_macht_das_review_gate_rot(temp_plans, stage_dir):
    _setup("p-scope")
    _save_review_result("p-scope", {"status": "passed", "passed": True})
    plan = plan_core._load_plan("p-scope")
    plan["tasks"]["T1"]["verify"] = "test -f b.py"  # Scope geaendert
    plan_core._save_plan(plan)

    out = _gate("p-scope")
    assert out["ok"] and out["status"] == "fail"
    assert "veraltet" in out["reason"]


def test_failed_review_result_ist_rot(temp_plans, stage_dir):
    _setup("p-failrev")
    _save_review_result("p-failrev", {"status": "failed", "passed": False})
    out = _gate("p-failrev")
    assert out["ok"] and out["status"] == "fail"
    assert out["reason"] == "plan_follow review_result=failed"


def test_plan_review_result_pass_mit_high_finding_ist_rot(temp_plans, stage_dir):
    _setup("p-high")
    _save_review_result("p-high", {
        "status": "passed",
        "passed": True,
        "issues": [{"severity": "high", "message": "kaputte Sicherheitspruefung"}],
    })
    out = _gate("p-high")
    assert out["ok"] and out["status"] == "fail", out
    assert "Finding(s) >= high" in out["reason"]
    assert out["evidence"]["high_count"] == 1
    assert "kaputte Sicherheitspruefung" in out["evidence"]["high_findings"][0]


def test_manueller_state_ohne_plan_id_nutzt_REVIEW_md(stage_dir):
    state = create_state("m1", grade="M", repo="", files=[], verify="true")
    state["stage"] = "review"
    task_dir(state).mkdir(parents=True, exist_ok=True)
    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: pass\n\nSelbstcheck: keine Findings\n", encoding="utf-8"
    )
    status, reason, _ = check_gate(state, "review")
    assert status == "pass" and reason.startswith("REVIEW verdict pass")
