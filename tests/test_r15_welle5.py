"""Regressionstests Fixwelle 5 (Bug-Hunt Runde 15): C14–C17 + B17."""

from __future__ import annotations

import asyncio
import json
import sys

import pytest


def _api():
    """Importiert dashboard/plugin_api.py ohne Paketkontext des Hosts."""
    root = __file__.rsplit("/tests/", 1)[0]
    if root not in sys.path:
        sys.path.insert(0, root)
    from dashboard import plugin_api  # noqa: PLC0415

    return plugin_api


def _call(coro):
    return asyncio.run(coro)


# ─── R15-C15: Dashboard-Pfad + Traversal ────────────────────────────────────


class TestDashboardTraversal:
    def test_traversal_plan_id_rejected(self, tmp_path, monkeypatch):
        api = _api()
        monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(tmp_path))
        (tmp_path / "real.json").write_text("{}", encoding="utf-8")

        for bad in ("../../etc/passwd", "..", "a/b", "a\\b", "/etc/passwd", ""):
            with pytest.raises(api.HTTPException) as exc:
                _call(api.get_plan(bad))
            assert exc.value.status_code in (400, 404), (bad, exc.value.status_code)

    def test_symlink_escape_is_not_found(self, tmp_path, monkeypatch):
        api = _api()
        plans = tmp_path / "plans"
        plans.mkdir()
        outside = tmp_path / "secret.json"
        outside.write_text(json.dumps({"plan_id": "secret"}), encoding="utf-8")
        (plans / "escape.json").symlink_to(outside)
        monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(plans))

        with pytest.raises(api.HTTPException) as exc:
            _call(api.get_plan("escape"))
        assert exc.value.status_code == 404

    def test_real_plan_still_served(self, tmp_path, monkeypatch):
        api = _api()
        plans = tmp_path / "plans"
        plans.mkdir()
        payload = {"plan_id": "P1", "goal": "g", "tasks": {"t1": {"name": "n"}}}
        (plans / "P1.json").write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(plans))

        out = _call(api.get_plan("P1"))
        assert out["plan_id"] == "P1"
        assert out["task_count"] == 1

    def test_plans_dir_follows_env_and_plan_core(self, tmp_path, monkeypatch):
        api = _api()
        monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(tmp_path / "envdir"))
        assert api._get_plans_dir() == tmp_path / "envdir"

        monkeypatch.delenv("PLAN_FOLLOW_PLANS_DIR")
        from plan_follow import plan_core

        monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path / "coredir")
        assert api._get_plans_dir() == tmp_path / "coredir"


# ─── R15-C16: MCP-Server wirklich startbar ──────────────────────────────────


class TestMcpServerRuns:
    def test_stdio_handshake_returns_version(self, tmp_path):
        """Der einzige Beweis, dass der dokumentierte Einstieg läuft: ein
        echter initialize-Request über stdio (R15-C16)."""
        import subprocess
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        script = root / "mcp_server.py"
        request = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "t", "version": "1"}},
        }) + "\n"
        env = {k: v for k, v in __import__("os").environ.items()
               if not k.startswith("GIT_")}
        env["PLAN_FOLLOW_PLANS_DIR"] = str(tmp_path)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, str(script), "--transport", "stdio"],
            input=request, capture_output=True, text=True, timeout=60, env=env,
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
        assert lines, f"keine JSON-RPC-Antwort: {proc.stdout[-400:]} {proc.stderr[-400:]}"
        payload = json.loads(lines[0])["result"]
        expected = (root / "VERSION").read_text(encoding="utf-8").strip()
        assert payload["serverInfo"]["version"] == expected, payload["serverInfo"]
        assert payload["serverInfo"]["name"] == "plan-follow-mcp"


# ─── R15-C14: GitHub-Sync idempotent ────────────────────────────────────────


class TestGithubSyncIdempotent:
    _PLAN = {
        "plan_id": "P9",
        "goal": "Ziel",
        "tasks": {
            "t1": {"name": "eins", "status": "pending", "files": ["a.py"]},
            "t2": {"name": "zwei", "status": "completed", "files": []},
        },
    }

    def _run(self, monkeypatch, existing_issues):
        from plan_follow import plan_sync as ps

        calls: list[list[str]] = []

        def fake_run_gh(args, timeout=30):
            calls.append(list(args))
            if args[:2] == ["issue", "list"]:
                return {"success": True, "data": existing_issues}
            if args[:2] == ["issue", "create"]:
                return {"success": True, "data": {"url": "https://x/new"}}
            if args[:2] == ["issue", "edit"]:
                return {"success": True, "data": None}
            return {"success": False, "error": "unerwartet"}

        monkeypatch.setattr(ps, "_check_gh", lambda: True)
        monkeypatch.setattr(ps, "_run_gh", fake_run_gh)
        return ps.sync_to_github(self._PLAN, repo="o/r"), calls

    def test_first_run_creates(self, monkeypatch):
        out, calls = self._run(monkeypatch, [])
        assert out["created"] == 2 and out["updated"] == 0, out
        assert all(c[:2] == ["issue", "create"] or c[:2] == ["issue", "list"] for c in calls)
        assert any("plan-follow-key:P9:t1" in str(c) for c in calls), \
            "Marker fehlt im Body — sonst ist der zweite Lauf nicht zuordenbar"

    def test_second_run_updates_instead_of_duplicating(self, monkeypatch):
        existing = [{
            "number": 42, "url": "https://x/42",
            "body": "## Plan\n<!-- plan-follow-key:P9:t1 -->",
        }, {
            "number": 43, "url": "https://x/43",
            "body": "<!-- plan-follow-key:P9:t2 -->",
        }]
        out, calls = self._run(monkeypatch, existing)
        assert out["created"] == 0, out
        assert out["updated"] == 2, out
        assert not any(c[:2] == ["issue", "create"] for c in calls), calls
        assert sum(1 for c in calls if c[:2] == ["issue", "edit"]) == 2, calls

    def test_listing_failure_falls_back_to_create(self, monkeypatch):
        from plan_follow import plan_sync as ps

        def fake_run_gh(args, timeout=30):
            if args[:2] == ["issue", "list"]:
                return {"success": False, "error": "boom"}
            return {"success": True, "data": {"url": "https://x/new"}}

        monkeypatch.setattr(ps, "_check_gh", lambda: True)
        monkeypatch.setattr(ps, "_run_gh", fake_run_gh)
        out = ps.sync_to_github(self._PLAN, repo="o/r")
        assert out["created"] == 2 and out["failed"] == 0, out


# ─── R15-B17: Review-Scope-Fingerprint ──────────────────────────────────────


class TestReviewScopeFingerprint:
    def _plan_with_task(self, **extra):
        from plan_follow import plan_core

        task = {"id": "T1", "name": "eins", "files": ["a.py"], "verify": "true",
                "review_profile": "unit-test"}
        task.update(extra)
        plan_core.create_plan("R15 scope", [task])
        return plan_core

    def test_saved_review_carries_scope(self):
        from plan_follow.tools.review import save_review_result

        core = self._plan_with_task()
        assert save_review_result("T1", {"status": "passed", "issues": []})
        result = core._get_active_plan()["tasks"]["T1"]["review_result"]
        assert result["scope"], "Scope-Fingerprint fehlt — B17 bleibt offen"

    def test_scope_growth_invalidates_passed(self):
        from plan_follow.tools.review import get_task_review_state, is_review_passed, save_review_result
        from plan_follow.tools.task import update_task

        core = self._plan_with_task()
        save_review_result("T1", {"status": "passed", "issues": []})
        task = core._get_active_plan()["tasks"]["T1"]
        assert is_review_passed(task) is True

        # Datei kommt dazu -> das alte Review deckt sie nicht ab
        update_task("T1", {"files": ["a.py", "b.py"]})
        task = core._get_active_plan()["tasks"]["T1"]
        assert is_review_passed(task) is False
        assert not task.get("review_result"), "Review-Ergebnis muss verworfen sein"
        assert get_task_review_state(task) == "in_review"

    def test_verify_change_invalidates_passed(self):
        from plan_follow.tools.review import is_review_passed, save_review_result
        from plan_follow.tools.task import update_task

        core = self._plan_with_task()
        save_review_result("T1", {"status": "passed", "issues": []})
        update_task("T1", {"verify": "pytest -q tests/other.py"})
        assert is_review_passed(core._get_active_plan()["tasks"]["T1"]) is False

    def test_manual_scope_mismatch_is_stale(self):
        from plan_follow.tools.review import get_task_review_state, is_review_passed

        core = self._plan_with_task()
        task = core._get_active_plan()["tasks"]["T1"]
        task["review_result"] = {"status": "passed", "passed": True,
                                 "scope": "deadbeefdeadbeef"}
        assert is_review_passed(task) is False
        assert get_task_review_state(task) == "stale"

    def test_legacy_result_without_scope_stays_valid(self):
        from plan_follow.tools.review import is_review_passed

        core = self._plan_with_task()
        task = core._get_active_plan()["tasks"]["T1"]
        task["review_result"] = {"status": "passed", "passed": True}
        assert is_review_passed(task) is True
