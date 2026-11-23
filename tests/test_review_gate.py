"""Regression: das Review-Gate blockiert wirklich.

Bughunt 2026-11-22 (P0): ``plan_complete`` schrieb bei fehlendem Review-Ergebnis
selbst ``{"status": "passed"}`` in die Plan-Datei und schloss den Task ab. Das
Gate blockierte damit nur noch den Fall „Review lief und fiel durch", und der
Audit-Trail behauptete ein Review, das nie stattfand.
"""

from __future__ import annotations

import json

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


class TestVerdictNotFreeForm:
    """Der Review-Verdict darf sich nicht selbst widersprechen.

    Bughunt 2026-11-22 (P1-9): ``save_review_result`` uebernahm den ``status``
    des Aufrufers. Ein Agent konnte ``{"status": "passed", "issues": [error]}``
    speichern — die Plan-Datei behauptete „passed", obwohl ein Error-Issue
    vorlag.
    """

    def _plan_with_task(self):
        task.create_plan(
            "verdict",
            [{"id": "v1", "name": "x", "review_profile": "unit-test"}],
            plan_id_override="verdict-probe",
        )
        plan_core.set_active_plan("verdict-probe")
        return plan_core._load_plan("verdict-probe")

    def test_errors_force_failed_even_if_status_says_passed(self):
        self._plan_with_task()
        plan_core.save_review_result("v1", {
            "status": "passed",
            "issues": [{"severity": "error", "message": "kaputt"}],
        })
        task_dict = plan_core._load_plan("verdict-probe")["tasks"]["v1"]
        assert task_dict["review_result"]["status"] == "failed", task_dict["review_result"]
        assert task_dict["review_result"]["passed"] is False
        assert not plan_core.is_review_passed(task_dict)

    def test_passed_flag_and_status_stay_consistent(self):
        self._plan_with_task()
        plan_core.save_review_result("v1", {"passed": False, "status": "blocked"})
        rr = plan_core._load_plan("verdict-probe")["tasks"]["v1"]["review_result"]
        assert rr["status"] == "failed" and rr["passed"] is False, rr

    def test_clean_review_still_passes(self):
        self._plan_with_task()
        plan_core.save_review_result("v1", {"status": "passed", "issues": []})
        task_dict = plan_core._load_plan("verdict-probe")["tasks"]["v1"]
        assert task_dict["review_result"]["status"] == "passed"
        assert plan_core.is_review_passed(task_dict)


class TestReviewInvalidatedByFailedVerify:
    """Ein Review darf nach geaendertem Code nicht weiter freischalten.

    Bughunt 2026-11-22 (P2/B-15): das Review-Ergebnis bleibt beim gescheiterten
    Verify in der Plan-Datei — der naechste Versuch kommt ohne Review durch.
    """

    def test_failed_verify_drops_stored_review(self):
        task.create_plan(
            "verify-invalidiert",
            [{"id": "s1", "name": "x", "review_profile": "unit-test", "verify": "exit 1"}],
            plan_id_override="verify-probe",
        )
        plan_core.set_active_plan("verify-probe")
        plan_core.save_review_result("s1", {"status": "passed", "issues": []})
        assert plan_core._load_plan("verify-probe")["tasks"]["s1"]["review_result"]

        out = task.plan_complete_tool({"task_id": "s1", "auto_verify": True})

        assert "Auto-verify failed" in str(out), out[:200]
        after = plan_core._load_plan("verify-probe")["tasks"]["s1"]
        assert after.get("review_result") is None, "Review-Ergebnis hat den Fehlversuch ueberlebt"
        assert after["status"] != "completed"


class TestVerifyMissingIsVisible:
    """auto_verify ohne verify darf nicht wie "geprueft" aussehen (P2/B-10)."""

    def test_skipped_verify_names_the_gap(self):
        task.create_plan(
            "kein-verify",
            [{"id": "n1", "name": "x", "verify": ""}],
            plan_id_override="noverify-probe",
        )
        plan_core.set_active_plan("noverify-probe")

        out = task.plan_complete_tool({"task_id": "n1", "auto_verify": True})
        plan = plan_core._load_plan("noverify-probe")

        assert plan["tasks"]["n1"]["status"] == "completed", str(out)[:300]
        result = plan_core._load_plan("noverify-probe")["tasks"]["n1"]
        assert result["status"] == "completed"
        # Der Hinweis steht im Tool-Output, nicht in der Plan-Datei.
        assert "keinen verify-Command" in str(out), str(out)[:300]


class TestReviewDefaultOwnership:
    """Der Default gehoert in create_plan, nicht in is_review_passed (P3-17)."""

    def test_is_review_passed_has_no_side_effect(self):
        from plan_follow.tools.review import is_review_passed

        task = {"id": "t1", "review_profile": "unit-test"}
        before = json.dumps(task, sort_keys=True)

        assert is_review_passed(task) is False
        assert json.dumps(task, sort_keys=True) == before, (
            "is_review_passed darf den Task nicht veraendern"
        )

    def test_is_review_passed_none_profile_is_true(self):
        from plan_follow.tools.review import is_review_passed

        assert is_review_passed({"review_profile": "none"}) is True
        assert is_review_passed({"review_profile": "unit-test",
                                 "review_result": {"status": "passed"}}) is True
        assert is_review_passed({"review_profile": "unit-test",
                                 "review_result": {"status": "failed"}}) is False

    def test_create_plan_writes_default_review_profile(self, monkeypatch, tmp_path):
        from plan_follow import plan_core

        monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
        pid = plan_core.create_plan(
            "Default-Profil", [{"id": "t1", "name": "T1", "verify": "true"}],
        )
        plan = json.loads((tmp_path / f"{pid}.json").read_text(encoding="utf-8"))

        assert plan["tasks"]["t1"]["review_profile"], (
            "create_plan muss das Profil explizit setzen — sonst haengt das "
            "Gate an einer Pruefungsheuristik"
        )
