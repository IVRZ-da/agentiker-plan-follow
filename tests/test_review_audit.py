"""Tests 0.8.8: Review-Waiver + Invalidierung auditierbar.

Befund 22.12.2026: 372 von 518 review-pflichtigen abgeschlossenen Tasks hatten
``review_result=None`` — ``skip_review=true`` hinterliess keine Spur und war
von "nie geprueft" / "verworfen" nicht unterscheidbar. Seit 0.8.8:

* ``skip_review=true`` auf einem review-pflichtigen, nicht bestandenen Task
  schreibt ``review_waived={at, session, reason}`` an den Task.
* ``invalidate_review_result(reason=...)`` schreibt ``review_invalidated``
  (``scope_changed`` / ``verify_failed``) statt still zu loeschen.
* ``get_task_review_state`` kennt ``waived`` und ``invalidated``; der Banner
  zeigt "REVIEW VERWORFEN" mit Grund.
* ``plan_status`` markiert Tasks mit ``review: waived|invalidated``.
"""

from __future__ import annotations

import json

from plan_follow import plan_core
from plan_follow.plan_hooks import _build_review_banner
from plan_follow.plan_tools import (
    plan_complete_tool,
    plan_create_tool,
    plan_status_tool,
    plan_update_tool,
)


def _parse(output: str) -> dict:
    try:
        return json.loads(output)
    except (TypeError, json.JSONDecodeError) as exc:  # pragma: no cover - Diagnose
        raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}") from exc


def _task(**extra) -> dict:
    task = {
        "id": "T1",
        "name": "Fix",
        "kind": "docs",
        "files": ["a.md"],
        "verify": "test -f /etc/hostname",
        "review_profile": "unit-test",
    }
    task.update(extra)
    return task


def _create(plan_id: str = "p-review", **extra) -> dict:
    out = _parse(plan_create_tool({
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "repo": "/tmp",
        "tasks": [_task(**extra)],
    }))
    assert out.get("status") in ("created", "warning"), out
    return out


def test_skip_review_records_waiver_with_reason():
    _create()
    out = _parse(plan_complete_tool({
        "task_id": "T1",
        "skip_review": True,
        "skip_review_reason": "Analyse ohne Pruefgegenstand",
        "final_review": "Gesamt-Diff geprueft (Test)",
    }))
    assert out.get("status") == "completed", out
    waiver = out.get("review_waived") or {}
    assert waiver.get("reason") == "Analyse ohne Pruefgegenstand"
    assert waiver.get("at") and waiver.get("session")

    plan = plan_core._load_plan("p-review")
    task = plan["tasks"]["T1"]
    assert task["status"] == "completed"
    assert task["review_waived"]["reason"] == "Analyse ohne Pruefgegenstand"
    assert not task.get("review_result")
    assert plan_core.get_task_review_state(task) == "waived"


def test_default_gate_still_refuses_and_records_nothing():
    _create()
    out = _parse(plan_complete_tool({"task_id": "T1"}))
    assert out.get("status") == "error"
    assert "Review not passed" in out.get("error", "")
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["status"] != "completed"
    assert "review_waived" not in task


def test_skip_review_without_profile_records_no_waiver():
    _create(review_profile="none")
    out = _parse(plan_complete_tool({"task_id": "T1", "skip_review": True}))
    assert out.get("status") == "completed", out
    assert "review_waived" not in out
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["status"] == "completed"
    assert "review_waived" not in task


def test_skip_review_after_passed_review_records_no_waiver():
    _create()
    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "ok"})
    out = _parse(plan_complete_tool({"task_id": "T1", "skip_review": True}))
    assert out.get("status") == "completed", out
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert "review_waived" not in task
    assert task["review_result"]["status"] == "passed"


def test_scope_change_records_invalidated_reason():
    _create()
    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "ok"})
    upd = _parse(plan_update_tool({"task_id": "T1", "changes": {"verify": "test -s /etc/hostname"}}))
    assert upd.get("status") == "updated", upd
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert not task.get("review_result")
    inval = task["review_invalidated"]
    assert inval["reason"] == "scope_changed" and inval["at"]
    assert plan_core.get_task_review_state(task) == "invalidated"

    banner = "\n".join(_build_review_banner(task))
    assert "REVIEW VERWORFEN" in banner
    assert "scope_changed" in banner


def test_verify_failure_records_invalidated_verify_failed():
    _create(verify="grep -q definitely_missing_pattern_xyz /etc/hostname")
    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "ok"})
    out = _parse(plan_complete_tool({"task_id": "T1", "auto_verify": True}))
    assert out.get("status") == "error"
    assert "Auto-verify failed" in out.get("error", "")
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["status"] != "completed"
    assert not task.get("review_result")
    assert task["review_invalidated"]["reason"] == "verify_failed"
    assert plan_core.get_task_review_state(task) == "invalidated"


def test_save_review_result_clears_invalidated_and_waived():
    _create()
    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "ok"})
    _parse(plan_update_tool({"task_id": "T1", "changes": {"files": ["b.md"]}}))
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert "review_invalidated" in task

    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "neu"})
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["review_result"]["status"] == "passed"
    assert "review_invalidated" not in task
    assert "review_waived" not in task


def test_invalidate_without_result_is_noop():
    """Frueh-Ausstiege: kein Plan / unbekannter Task / kein Ergebnis → kein Marker."""
    from plan_follow.tools.review import invalidate_review_result

    assert invalidate_review_result("T1") is False  # kein aktiver Plan
    _create()
    assert invalidate_review_result("gibt-es-nicht") is False
    # Task hat (noch) kein review_result → nichts zu invalidieren, kein Marker
    assert invalidate_review_result("T1") is False
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert "review_invalidated" not in task


def test_skip_review_on_failed_review_records_waiver_and_caps_reason():
    _create()
    assert plan_core.save_review_result("T1", {"status": "failed", "issues": [], "summary": "rot"})
    out = _parse(plan_complete_tool({
        "task_id": "T1",
        "skip_review": True,
        "skip_review_reason": "x" * 250,
        "final_review": "Gesamt-Diff geprueft (Test)",
    }))
    assert out.get("status") == "completed", out
    assert len(out["review_waived"]["reason"]) == 200
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["review_waived"]["reason"] == "x" * 200


def test_skip_review_without_reason_is_rejected():
    # B1 (2027-01-01): leerer skip_review_reason war 1.741x Dauerzustand — jetzt Pflicht.
    _create()
    out = _parse(plan_complete_tool({"task_id": "T1", "skip_review": True}))
    assert out.get("status") == "error", out
    assert "skip_review_reason" in out.get("error", "")
    task = plan_core._load_plan("p-review")["tasks"]["T1"]
    assert task["status"] != "completed"


def test_invalidated_banner_pads_and_ellipsizes_long_reason():
    task = {
        "id": "T1", "review_profile": "full",
        "review_invalidated": {"reason": "ein_sehr_langer_grund_der_gekuerzt_werden_muss"},
    }
    lines = _build_review_banner(task)
    grund = [ln for ln in lines if "Grund:" in ln]
    assert grund, lines
    assert "…" in grund[0] and grund[0].endswith("║")

    task["review_invalidated"] = {"reason": ""}
    leer = [ln for ln in _build_review_banner(task) if "Grund:" in ln][0]
    assert len(leer) == len(grund[0])


def test_plan_status_marks_waived_and_invalidated():
    _create()
    _parse(plan_complete_tool({
        "task_id": "T1", "skip_review": True, "skip_review_reason": "Test-Waiver",
        "final_review": "Gesamt-Diff geprueft (Test)",
    }))
    plan_core.set_active_plan("p-review")
    status = _parse(plan_status_tool({}))
    entry = next(t for t in status["tasks"] if t["id"] == "T1")
    assert entry["review"] == "waived"

    _create("p-review2")
    assert plan_core.save_review_result("T1", {"status": "passed", "issues": [], "summary": "ok"})
    _parse(plan_update_tool({"task_id": "T1", "changes": {"verify": "test -s /etc/hostname"}}))
    plan_core.set_active_plan("p-review2")
    status = _parse(plan_status_tool({}))
    entry = next(t for t in status["tasks"] if t["id"] == "T1")
    assert entry["review"] == "invalidated"
