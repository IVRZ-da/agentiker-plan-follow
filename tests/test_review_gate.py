"""Regression: das Review-Gate blockiert wirklich.

Bughunt 2026-11-22 (P0): ``plan_complete`` schrieb bei fehlendem Review-Ergebnis
selbst ``{"status": "passed"}`` in die Plan-Datei und schloss den Task ab. Das
Gate blockierte damit nur noch den Fall „Review lief und fiel durch", und der
Audit-Trail behauptete ein Review, das nie stattfand.
"""

from plan_follow import plan_core
from plan_follow.tools import task


def _active_plan_with_profile(plan_id: str, profile: str):
    task.create_plan(
        f"gate-regression-{profile}",
        [{"id": "g1", "name": "x", "review_profile": profile}],
        plan_id_override=plan_id,
    )
    plan_core.set_active_plan(plan_id)
    return plan_core._load_plan(plan_id)


def test_plan_complete_blocks_without_review_result():
    plan = _active_plan_with_profile("gate-probe-block", "unit-test")
    assert plan["tasks"]["g1"]["review_result"] is None

    out = task.plan_complete_tool({"task_id": "g1"})

    assert "Review not passed" in str(out), f"Gate hat nicht blockiert: {out[:200]}"
    after = plan_core._load_plan("gate-probe-block")
    assert after["tasks"]["g1"]["status"] != "completed"
    assert after["tasks"]["g1"]["review_result"] is None, (
        "plan_complete hat sich selbst ein Review-Ergebnis geschrieben"
    )


def test_plan_complete_runs_after_passed_review():
    _active_plan_with_profile("gate-probe-pass", "unit-test")
    plan_core.save_review_result("g1", {"status": "passed", "issues": [], "summary": "ok"})

    out = task.plan_complete_tool({"task_id": "g1"})

    assert "Review not passed" not in str(out), f"Gate blockiert trotz passed: {out[:200]}"
    assert plan_core._load_plan("gate-probe-pass")["tasks"]["g1"]["status"] == "completed"


def test_profile_none_needs_no_review():
    _active_plan_with_profile("gate-probe-none", "none")

    out = task.plan_complete_tool({"task_id": "g1"})

    assert "Review not passed" not in str(out)
    assert plan_core._load_plan("gate-probe-none")["tasks"]["g1"]["status"] == "completed"
