"""Regressionstests fuer Bug-Hunt Runde 15 — Fixwelle 1 (0.5.55).

Jeder Test bildet einen belegten Befund nach; ohne den Fix muss er fehlschlagen.
Repros: ~/.hermes/cache/scratch/r15/ (Lane-Berichte lane-state/lane-tools/lane-rand).
"""
from __future__ import annotations

import json

# ─── R15-B1: Review-Gate fail-closed ─────────────────────────────────────────


class TestReviewGate:
    """Severity-Normalisierung darf das Gate nie fail-open oeffnen."""

    def test_review_gate_critical_blocks(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result(
            {"issues": [{"severity": "critical", "message": "SQL-Injection"}]}
        )
        assert out["passed"] is False
        assert out["status"] == "failed"
        assert out["issues"][0]["severity"] == "error"

    def test_review_gate_important_blocks(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "important"}]})
        assert out["passed"] is False

    def test_review_gate_cosmetic_does_not_block(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "cosmetic"}]})
        assert out["passed"] is True
        assert out["issues"][0]["severity"] == "suggestion"

    def test_review_gate_uppercase_critical_blocks(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "CRITICAL"}]})
        assert out["passed"] is False

    def test_review_gate_unknown_severity_is_error(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "fatal"}]})
        assert out["passed"] is False
        assert out["issues"][0]["severity"] == "error"

    def test_review_gate_missing_severity_is_error(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"check": "x", "message": "kaputt"}]})
        assert out["passed"] is False

    def test_review_gate_issues_dict_is_wrapped(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": {"severity": "error", "message": "x"}})
        assert out["passed"] is False
        assert len(out["issues"]) == 1

    def test_review_gate_issues_invalid_type_fails(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": "alles kaputt"})
        assert out["passed"] is False
        assert out["issues"][0]["check"] == "parse"

    def test_review_gate_explicit_passed_with_critical_still_blocked(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result(
            {"passed": True, "issues": [{"severity": "critical"}]}
        )
        assert out["passed"] is False

    def test_review_gate_clean_review_still_passes(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"passed": True, "issues": [], "summary": "ok"})
        assert out["passed"] is True
        assert out["status"] == "passed"

    def test_review_gate_warning_allows_pass(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "warning"}]})
        assert out["passed"] is True
        assert out["status"] == "passed"

    def test_review_gate_suggestion_allows_pass(self):
        from plan_follow.plan_review import validate_review_result

        out = validate_review_result({"issues": [{"severity": "suggestion"}]})
        assert out["passed"] is True


# ─── R15-C8: fmt_ok darf keinen Fehlerstatus als Success rendern ────────────


class TestFmtFailureStatus:
    """Die Statusliste in _fmt muss alle Fehlerwerte der Produktion kennen."""

    FAILURE_VALUES = (
        "error", "failed", "failure", "aborted", "cancelled", "blocked", "partial",
        "not_found", "not_holder", "not_locked", "invalid_status",
        "review_files_missing", "coverage_failed", "coverage_unmeasured",
        "degraded", "timeout", "denied", "missing", "expired",
    )

    def test_fmt_failure_all_known_failure_values(self):
        from plan_follow import _fmt

        for value in self.FAILURE_VALUES:
            assert _fmt._payload_failed({"status": value}) is True, value

    def test_fmt_failure_not_found_panel(self):
        # plan_time(status) auf einen unbekannten Plan
        from plan_follow import _fmt

        assert _fmt._payload_failed({"status": "not_found", "plan": "x"}) is True

    def test_fmt_failure_not_holder_panel(self):
        # plan_lock(unlock) ohne Besitz
        from plan_follow import _fmt

        assert _fmt._payload_failed({"status": "not_holder", "path": "y"}) is True

    def test_fmt_failure_success_values_stay_green(self):
        from plan_follow import _fmt

        for value in ("ok", "pushed", "created", "saved", "acquired", "clean",
                      "completed", "skipped"):
            assert _fmt._payload_failed({"status": value}) is False, value

    def test_fmt_failure_unknown_status_is_not_failure(self):
        """Ein unbekannter Status bleibt gruen — die Liste ist explizit, nicht Negation."""
        from plan_follow import _fmt

        assert _fmt._payload_failed({"status": "brandneu"}) is False


# ─── R15: Git-Panels melden keinen Erfolg, wenn alle Repos uebersprungen wurden ─


class TestGitSkippedIsNotSuccess:
    def test_git_skipped_aggregate_matrix(self):
        from plan_follow.tools.git import _git_aggregate_status

        assert _git_aggregate_status([{"status": "skipped"}]) == "error"
        assert _git_aggregate_status([{"status": "no_git"}]) == "error"
        assert _git_aggregate_status([{"status": "skipped"}, {"status": "no_git"}]) == "error"
        assert _git_aggregate_status([{"status": "pushed"}]) == "ok"
        assert _git_aggregate_status(
            [{"status": "pushed"}, {"status": "skipped"}]
        ) == "ok"
        assert _git_aggregate_status([{"status": "failed"}, {"status": "pushed"}]) == "partial"
        assert _git_aggregate_status([{"status": "failed"}]) == "error"
        assert _git_aggregate_status([]) == "error"

    def test_git_skipped_push_reports_error(self, monkeypatch):
        from plan_follow.tools import git as git_mod

        monkeypatch.setattr(git_mod.plan_core, "_get_active_plan", lambda: {"plan_id": "p"})
        monkeypatch.setattr(git_mod.plan_core, "_get_repos", lambda plan, fallback_repo=None: ["/tmp/nope"])
        monkeypatch.setattr(
            git_mod.plan_core, "auto_push",
            lambda repos, remote, branch: {"results": [{"status": "skipped", "repo": "/tmp/nope",
                                                        "message": "No .git in repo."}]},
        )

        out = json.loads(git_mod.plan_git_push_tool({}))
        assert out["status"] == "error"
        assert "Kein Repo mit .git" in out["message"]

    def test_git_skipped_sync_reports_error(self, monkeypatch):
        from plan_follow.tools import git as git_mod

        monkeypatch.setattr(git_mod.plan_core, "_get_active_plan",
                            lambda: {"plan_id": "p", "current_task": "t", "tasks": {"t": {"files": []}}})
        monkeypatch.setattr(git_mod.plan_core, "_get_repos", lambda plan, fallback_repo=None: ["/tmp/nope"])
        monkeypatch.setattr(
            git_mod.plan_core, "git_sync",
            lambda repo, task_id, files, remote, branch, push: {
                "status": "skipped", "repo": "/tmp/nope", "steps": [], "message": "No .git in repo."},
        )

        out = json.loads(git_mod.plan_git_sync_tool({}))
        assert out["status"] == "error"


class TestGitAggregatePanels:
    """stash/branch/tag muessen bei Totalausfall rot melden (R15-B7)."""

    def _setup(self, monkeypatch, fn_name, result):
        from plan_follow.tools import git as git_mod

        monkeypatch.setattr(git_mod.plan_core, "_get_active_plan", lambda: {"plan_id": "p"})
        monkeypatch.setattr(git_mod.plan_core, "_get_repos",
                            lambda plan, fallback_repo=None: ["/tmp/nope"])
        monkeypatch.setattr(git_mod.plan_core, fn_name, lambda *a, **kw: result)
        return git_mod

    def test_git_aggregate_stash_total_failure(self, monkeypatch):
        git_mod = self._setup(monkeypatch, "git_stash",
                              {"status": "skipped", "repo": "/tmp/nope", "message": "No .git"})
        out = json.loads(git_mod.plan_git_stash_tool({"action": "push"}))
        assert out["status"] == "error"

    def test_git_aggregate_branch_total_failure(self, monkeypatch):
        git_mod = self._setup(monkeypatch, "git_branch",
                              {"status": "no_git", "repo": "/tmp/nope"})
        out = json.loads(git_mod.plan_git_branch_tool({"action": "current"}))
        assert out["status"] == "error"

    def test_git_aggregate_tag_total_failure(self, monkeypatch):
        git_mod = self._setup(monkeypatch, "git_tag",
                              {"status": "error", "repo": "/tmp/nope", "message": "boom"})
        out = json.loads(git_mod.plan_git_tag_tool({"action": "list"}))
        assert out["status"] == "error"

    def test_git_aggregate_stash_one_repo_ok(self, monkeypatch):
        from plan_follow.tools import git as git_mod

        monkeypatch.setattr(git_mod.plan_core, "_get_active_plan", lambda: {"plan_id": "p"})
        monkeypatch.setattr(git_mod.plan_core, "_get_repos",
                            lambda plan, fallback_repo=None: ["/a", "/b"])
        monkeypatch.setattr(git_mod.plan_core, "git_stash",
                            lambda repo, action, message: {"status": "ok", "repo": repo})
        out = json.loads(git_mod.plan_git_stash_tool({"action": "list"}))
        assert out["status"] == "ok"


# ─── R15-C4: plan_todo darf das Review-Gate nicht umgehen ───────────────────


class TestPlanTodoGate:
    def _wire(self, monkeypatch, *, review_passed: bool, verify_status: str | None,
              task_verify: str = "true"):
        from plan_follow import plan_todo

        calls = {"complete": [], "verify": 0}
        monkeypatch.setattr(plan_todo.plan_core, "get_plan_status",
                            lambda: {"tasks": [{"id": "t1", "status": "pending"}]})
        monkeypatch.setattr(plan_todo.plan_core, "get_current_task",
                            lambda: {"task_id": "t1", "verify": task_verify,
                                     "review_profile": "unit-test", "review_result": None})
        monkeypatch.setattr(plan_todo.plan_core, "is_review_passed", lambda t: review_passed)
        monkeypatch.setattr(plan_todo.plan_core, "get_task_review_state",
                            lambda t: {"status": "pending" if not review_passed else "passed"})

        def _verify(_cmd, **kwargs):
            calls["verify"] += 1
            return {"status": verify_status}

        monkeypatch.setattr(plan_todo.plan_core, "auto_verify_task", _verify)
        monkeypatch.setattr(plan_todo.plan_core, "complete_task",
                            lambda tid: calls["complete"].append(tid) or {"status": "completed"})
        monkeypatch.setattr(plan_todo, "_get_todo_list", lambda: [])
        return plan_todo, calls

    def test_plan_todo_gate_blocks_without_review(self, monkeypatch):
        plan_todo, calls = self._wire(monkeypatch, review_passed=False, verify_status="passed")
        plan_todo._apply_write([{"id": "t1", "status": "completed"}])
        assert calls["complete"] == []
        assert calls["verify"] == 0

    def test_plan_todo_gate_blocks_on_failed_verify(self, monkeypatch):
        plan_todo, calls = self._wire(monkeypatch, review_passed=True, verify_status="failed")
        plan_todo._apply_write([{"id": "t1", "status": "completed"}])
        assert calls["complete"] == []
        assert calls["verify"] == 1

    def test_plan_todo_gate_completes_when_review_and_verify_pass(self, monkeypatch):
        plan_todo, calls = self._wire(monkeypatch, review_passed=True, verify_status="passed")
        plan_todo._apply_write([{"id": "t1", "status": "completed"}])
        assert calls["complete"] == ["t1"]

    def test_plan_todo_gate_allows_ops_task_without_verify(self, monkeypatch):
        plan_todo, calls = self._wire(monkeypatch, review_passed=True,
                                      verify_status="passed", task_verify="")
        plan_todo._apply_write([{"id": "t1", "status": "completed"}])
        assert calls["complete"] == ["t1"]
        assert calls["verify"] == 0


# ─── R15-B6: plan_verify darf ohne Pruefung nicht "clean" sagen ─────────────


class TestVerifyUnchecked:
    def _wire(self, monkeypatch, report):
        from plan_follow.tools import auto as auto_mod

        monkeypatch.setattr(auto_mod.plan_core, "get_current_task",
                            lambda: {"plan_id": "p1", "task_id": "t1"})
        monkeypatch.setattr(auto_mod.plan_core, "check_drift_report", lambda: report)
        return auto_mod

    def test_verify_unchecked_reports_unchecked(self, monkeypatch):
        auto_mod = self._wire(monkeypatch, {
            "checked": False, "files": [], "repos": [], "errors": [],
            "reason": "Keines der konfigurierten Repos ist ein Git-Repository.",
        })
        out = json.loads(auto_mod.plan_verify_tool({}))
        assert out["status"] == "unchecked"
        assert "message" in out and "reason" in out

    def test_verify_checked_clean_stays_clean(self, monkeypatch):
        auto_mod = self._wire(monkeypatch, {
            "checked": True, "files": [], "repos": ["/r"], "errors": [], "reason": "",
        })
        out = json.loads(auto_mod.plan_verify_tool({}))
        assert out["status"] == "clean"

    def test_verify_checked_drift_still_detected(self, monkeypatch):
        auto_mod = self._wire(monkeypatch, {
            "checked": True, "files": ["a.py"], "repos": ["/r"], "errors": [], "reason": "",
        })
        out = json.loads(auto_mod.plan_verify_tool({}))
        assert out["status"] == "drift_detected"
        assert out["unplanned_files"] == ["a.py"]

    def test_verify_unchecked_renders_as_failure(self):
        from plan_follow import _fmt

        assert _fmt._payload_failed({"status": "unchecked"}) is True


# ─── R15-C10: MCP meldet Erfolg nur bei echtem Erfolg ───────────────────────


class TestMcpSuccess:
    def test_mcp_success_create_plan_reports_failure(self, monkeypatch):
        import plan_follow.plan_tools as plan_tools
        from plan_follow import mcp_server

        monkeypatch.setattr(plan_tools, "plan_create_tool",
                            lambda args: "❌ Template-Fehler")
        monkeypatch.setattr(mcp_server, "_get_core", lambda: type("C", (), {
            "list_plans": staticmethod(lambda include_archived=False: []),
        })())

        out = json.loads(mcp_server.create_plan_from_mcp("ziel"))
        assert out["success"] is False
        assert "nicht erstellt" in out["error"]

    def test_mcp_success_create_plan_reports_success(self, monkeypatch):
        import plan_follow.plan_tools as plan_tools
        from plan_follow import mcp_server

        created = {"done": False}

        def _create(args):
            created["done"] = True
            return "✅ Plan erstellt"

        def _list(include_archived=False):
            return [{"plan_id": "p-1"}] if created["done"] else []

        monkeypatch.setattr(plan_tools, "plan_create_tool", _create)
        monkeypatch.setattr(mcp_server, "_get_core", lambda: type("C", (), {
            "list_plans": staticmethod(_list),
        })())

        out = json.loads(mcp_server.create_plan_from_mcp("ziel"))
        assert out["success"] is True
        assert out["plan_id"] == "p-1"

    def test_mcp_success_set_status_completed_failure(self, monkeypatch):
        from plan_follow import mcp_server

        plan = {"plan_id": "p1", "tasks": {"t1": {"status": "pending"}}}
        core = type("C", (), {
            "_load_plan": staticmethod(lambda pid: plan),
            "_get_active_plan": staticmethod(lambda: plan),
            "complete_task": staticmethod(
                lambda tid: {"status": "error", "message": "Task 't1' is not the current task"}),
        })()
        monkeypatch.setattr(mcp_server, "_get_core", lambda: core)

        out = json.loads(mcp_server.set_plan_status("t1", "completed"))
        assert out["success"] is False
        assert "not the current task" in out["error"]

    def test_mcp_success_set_status_rejects_unknown(self, monkeypatch):
        from plan_follow import mcp_server

        plan = {"plan_id": "p1", "tasks": {"t1": {"status": "pending"}}}
        saved = {}
        core = type("C", (), {
            "_load_plan": staticmethod(lambda pid: plan),
            "_get_active_plan": staticmethod(lambda: plan),
            "_save_plan": staticmethod(lambda p: saved.update(p)),
        })()
        monkeypatch.setattr(mcp_server, "_get_core", lambda: core)

        out = json.loads(mcp_server.set_plan_status("t1", "done-irgendwas"))
        assert out["success"] is False
        assert "Unbekannter Status" in out["error"]
        assert plan["tasks"]["t1"]["status"] == "pending"
