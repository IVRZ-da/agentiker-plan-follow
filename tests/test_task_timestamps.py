"""A1 (0.8.11): optionale Task-Zeitstempel in ISO-UTC.

Plan-Tasks tragen created_at/started_at/completed_at/updated_at; Altdaten ohne
Felder bleiben gueltig (keine Pflichtfelder, kein KeyError).
"""

from __future__ import annotations

import json
from datetime import datetime

from plan_follow import plan_core
from plan_follow.tools import task as task_mod
from plan_follow.tools.state import STATE


def _create(goal: str, tasks: list, **kw) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kw}))


def _reset() -> None:
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


def _iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    assert dt.tzinfo is not None, f"nicht zeitzonenbehaftet: {value!r}"
    off = dt.utcoffset()
    assert off is not None and off.total_seconds() == 0, f"nicht UTC: {value!r}"
    return dt


def _task(tid: str, **kw) -> dict:
    return {"id": tid, "name": tid.upper(), "files": [], "verify": "",
            "review_profile": "none", **kw}


def test_create_setzt_created_at_und_started_at_fuer_ersten_task():
    created = _create("ts create", [_task("a"), _task("b", depends_on=["a"]), _task("c")])
    pid = created["plan_id"]
    plan = plan_core._load_plan(pid)
    for tid in ("a", "b", "c"):
        assert _iso(plan["tasks"][tid]["created_at"])
    assert plan["tasks"]["a"]["started_at"] == plan["tasks"]["a"]["created_at"]
    assert plan["tasks"]["a"]["updated_at"] == plan["tasks"]["a"]["created_at"]
    assert "started_at" not in plan["tasks"]["b"]
    assert "started_at" not in plan["tasks"]["c"]
    _reset()


def test_complete_setzt_completed_at_und_started_at_des_nachfolgers():
    created = _create("ts complete", [_task("a"), _task("b")])
    pid = created["plan_id"]

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out
    plan = plan_core._load_plan(pid)
    a = plan["tasks"]["a"]
    assert _iso(a["completed_at"])
    assert a["updated_at"] == a["completed_at"]
    b = plan["tasks"]["b"]
    assert _iso(b["started_at"])
    assert b["updated_at"] == b["started_at"]

    out_b = json.loads(task_mod.plan_complete_tool({"task_id": "b", "skip_review": True}))
    assert out_b.get("status") == "completed", out_b
    plan = plan_core._load_plan(pid)
    assert _iso(plan["tasks"]["b"]["completed_at"])
    _reset()


def test_plan_update_stempelt_nur_bei_echter_aenderung():
    created = _create("ts update", [_task("a")])
    pid = created["plan_id"]
    plan = plan_core._load_plan(pid)
    plan["tasks"]["a"]["updated_at"] = "2020-01-01T00:00:00+00:00"
    plan_core._save_plan(plan)
    _reset()
    plan_core.set_active_plan(pid)

    out = json.loads(task_mod.plan_update_tool(
        {"task_id": "a", "changes": {"name": "Neu"}}
    ))
    assert "error" not in out, out
    plan = plan_core._load_plan(pid)
    assert plan["tasks"]["a"]["name"] == "Neu"
    assert plan["tasks"]["a"]["updated_at"] != "2020-01-01T00:00:00+00:00"
    _iso(plan["tasks"]["a"]["updated_at"])

    # identischer Wert -> kein Write, updated_at bleibt stehen
    _reset()
    plan_core.set_active_plan(pid)
    before = plan_core._load_plan(pid)["tasks"]["a"]["updated_at"]
    task_mod.plan_update_tool({"task_id": "a", "changes": {"name": "Neu"}})
    after = plan_core._load_plan(pid)["tasks"]["a"]["updated_at"]
    assert after == before
    _reset()


def test_plan_update_in_progress_setzt_started_at():
    created = _create("ts wip", [_task("a"), _task("b", depends_on=["a"])])
    pid = created["plan_id"]
    _reset()
    plan_core.set_active_plan(pid)
    out = json.loads(task_mod.plan_update_tool(
        {"task_id": "b", "changes": {"status": "in_progress"}}
    ))
    assert "error" not in out, out
    plan = plan_core._load_plan(pid)
    assert _iso(plan["tasks"]["b"]["started_at"])
    assert _iso(plan["tasks"]["b"]["updated_at"])
    _reset()


def test_parallel_group_setzt_started_at_fuer_alle_gruppen_tasks():
    created = _create(
        "ts parallel",
        [_task("a"), _task("b")],
        parallel_groups={"g1": {"tasks": ["a", "b"]}},
    )
    pid = created["plan_id"]
    plan = plan_core._load_plan(pid)
    for tid in ("a", "b"):
        assert plan["tasks"][tid]["status"] == "in_progress"
        assert _iso(plan["tasks"][tid]["started_at"])
    _reset()


def test_altplan_ohne_zeitstempel_bleibt_gueltig():
    """Altdaten: kein created_at/started_at/updated_at, Abschluss darf nicht crashen."""
    pid = "legacy-ts-plan"
    plan = {
        "plan_id": pid,
        "goal": "alt",
        "created": "2026-01-01T00:00:00+00:00",
        "plan_version": "1",
        "repo": "",
        "current_task": "a",
        "tasks": {
            "a": {"id": "a", "status": "in_progress", "name": "A", "files": [], "globs": [],
                  "verify": "", "review_profile": "none", "review_result": None,
                  "depends_on": [], "kind": ""},
            "b": {"id": "b", "status": "pending", "name": "B", "files": [], "globs": [],
                  "verify": "", "review_profile": "none", "review_result": None,
                  "depends_on": [], "kind": ""},
        },
    }
    plan_core._save_plan(plan)
    plan_core.set_active_plan(pid)

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out
    geladen = plan_core._load_plan(pid)
    assert _iso(geladen["tasks"]["a"]["completed_at"])
    # untouched legacy task bleibt ohne created_at (kein Backfill-Zwang)
    assert "created_at" not in geladen["tasks"]["b"]
    assert _iso(geladen["tasks"]["b"]["started_at"])
    _reset()
