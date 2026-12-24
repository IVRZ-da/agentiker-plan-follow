"""Tests fuer Verify-Evidenz an Tasks (0.8.13, D2)."""

from __future__ import annotations

from datetime import datetime

from plan_follow import plan_core
from plan_follow.tools.auto import auto_verify_task
from plan_follow.tools.plan_mgmt import plan_stats
from plan_follow.tools.status import plan_status_tool
from plan_follow.tools.task_complete import plan_complete_tool


def _create(verify: str = "true") -> str:
    pid = plan_core.create_plan(
        "verify-evidence",
        [{"id": "t1", "name": "Task 1", "files": [], "verify": verify,
          "review_profile": "none"}],
    )
    assert pid and plan_core.set_active_plan(pid)
    return pid


def test_erfolgreicher_verify_schreibt_verify_last_und_history(monkeypatch):
    pid = _create()
    monkeypatch.setattr(
        plan_core, "auto_verify_task",
        lambda cmd, cwd=None, **kw: {"status": "passed", "exit_code": 0,
                                     "stdout": "ok", "stderr": "", "duration_ms": 12},
    )
    out = plan_complete_tool({"task_id": "t1", "auto_verify": True})
    assert "completed" in out.lower() or "✅" in out

    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert task["status"] == "completed"
    ev = task["verify_last"]
    assert set(ev) == {"ts", "exit", "duration_ms"}
    assert ev["exit"] == 0 and ev["duration_ms"] == 12
    datetime.fromisoformat(ev["ts"].replace("Z", "+00:00"))
    assert task["verify_history"] == [ev]

    status_out = plan_status_tool({})
    assert "verify_last" in status_out and "duration_ms" in status_out

    stats = plan_stats(pid)
    assert stats["verify"] == {
        "runs": 1, "failed": 0, "failure_rate_pct": 0.0, "tasks_with_evidence": 1,
    }


def test_roter_verify_zaehlt_evidenz_und_kappt_history_auf_drei(monkeypatch):
    pid = _create()
    durations = iter([5, 9, 11, 13])
    monkeypatch.setattr(
        plan_core, "auto_verify_task",
        lambda cmd, cwd=None, **kw: {"status": "failed", "exit_code": 2,
                                     "stdout": "boom", "stderr": "",
                                     "duration_ms": next(durations)},
    )
    outs = [plan_complete_tool({"task_id": "t1", "auto_verify": True}) for _ in range(4)]

    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert task["status"] != "completed"
    assert all("auto-verify failed" in o.lower() or "verify rot" in o.lower() for o in outs)
    assert task["verify_last"]["exit"] == 2
    assert task["verify_last"]["duration_ms"] == 13
    assert [h["duration_ms"] for h in task["verify_history"]] == [9, 11, 13]
    assert all(set(h) == {"ts", "exit", "duration_ms"} for h in task["verify_history"])

    status_out = plan_status_tool({})
    assert "verify_history" in status_out

    stats = plan_stats(pid)
    assert stats["verify"]["runs"] == 3
    assert stats["verify"]["failed"] == 3
    assert stats["verify"]["failure_rate_pct"] == 100.0


def test_verify_ohne_auto_verify_schreibt_keine_evidenz(monkeypatch):
    pid = _create()
    monkeypatch.setattr(
        plan_core, "auto_verify_task",
        lambda *a, **k: {"status": "passed", "exit_code": 0, "duration_ms": 1},
    )
    plan_complete_tool({"task_id": "t1", "auto_verify": False})
    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert "verify_last" not in task and "verify_history" not in task


def test_skipped_verify_schreibt_keine_evidenz(monkeypatch):
    pid = _create(verify="")
    out = plan_complete_tool({"task_id": "t1", "auto_verify": True})
    assert "✅" in out or "completed" in out.lower()
    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert "verify_last" not in task and "verify_history" not in task


def test_stage_gate_failed_verifiziert_evidenz_mit_fallback_dauer(monkeypatch):
    pid = _create()
    from plan_follow.tools import task_complete as tc

    monkeypatch.setattr(
        tc, "_stage_verify_for_complete",
        lambda pid_, tid, **kwargs: {"status": "failed", "exit_code": 1, "stdout": "x",
                                     "stderr": "", "source": "stage_gate", "deduped": True},
    )
    out = plan_complete_tool({"task_id": "t1", "auto_verify": True})
    assert "auto-verify failed" in out.lower() or "verify rot" in out.lower()
    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert task["verify_last"]["exit"] == 1
    assert task["verify_last"]["duration_ms"] == 0
    assert len(task["verify_history"]) == 1


def test_auto_verify_task_misst_dauer():
    ok = auto_verify_task("true")
    assert ok["status"] == "passed" and ok["exit_code"] == 0
    assert isinstance(ok["duration_ms"], int) and ok["duration_ms"] >= 0

    bad = auto_verify_task("false")
    assert bad["status"] == "failed" and bad["exit_code"] == 1
    assert isinstance(bad["duration_ms"], int) and bad["duration_ms"] >= 0

    skipped = auto_verify_task("")
    assert skipped["status"] == "skipped" and skipped["duration_ms"] == 0
