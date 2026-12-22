"""Plan-Status ``completed`` + ``finished``-Flag in plan_list (0.8.2).

Befund 2026-12-22: 417 von 442 aktiven Plaenen hatten alle Tasks erledigt, aber
``plan["status"]`` blieb leer (nur ``stalled`` wurde je gesetzt) — fertige und
laufende Plaene waren in plan_list nicht unterscheidbar.
"""

from __future__ import annotations

import json

from plan_follow import plan_core
from plan_follow.tools import status as status_mod
from plan_follow.tools import task as task_mod
from plan_follow.tools.state import STATE

TASK = {"id": "a", "name": "A", "files": [], "verify": "", "review_profile": "none"}


def _create(goal: str, tasks: list, **kw) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kw}))


def _reset() -> None:
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


def test_linear_letzter_task_setzt_plan_completed():
    created = _create("fertig linear", [TASK])
    pid = created["plan_id"]

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out

    plan = plan_core._load_plan(pid)
    _reset()
    assert plan["status"] == "completed"
    assert plan["completed_at"]
    assert plan.get("current_task") is None
    assert "stall_reason" not in plan


def test_plan_bleibt_offen_bis_alle_tasks_fertig():
    created = _create(
        "zwei tasks",
        [
            {"id": "a", "name": "A", "verify": "", "review_profile": "none"},
            {"id": "b", "name": "B", "verify": "", "review_profile": "none"},
        ],
    )
    pid = created["plan_id"]
    json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    plan_mid = plan_core._load_plan(pid)
    assert plan_mid.get("status") != "completed"
    assert plan_mid["current_task"] == "b"

    json.loads(task_mod.plan_complete_tool({"task_id": "b", "skip_review": True}))
    plan_end = plan_core._load_plan(pid)
    _reset()
    assert plan_end["status"] == "completed"


def test_stalled_wird_zu_completed():
    created = _create("stall reset", [TASK])
    pid = created["plan_id"]
    plan = plan_core._load_plan(pid)
    plan["status"] = "stalled"
    plan["stall_reason"] = "alter Stall"
    plan_core._save_plan(plan)
    _reset()

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out

    plan_end = plan_core._load_plan(pid)
    _reset()
    assert plan_end["status"] == "completed"
    assert "stall_reason" not in plan_end


def test_parallel_gruppe_completed():
    created = _create("gruppe", [TASK], parallel_groups={"g1": {"tasks": ["a"]}})
    pid = created["plan_id"]

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out

    plan = plan_core._load_plan(pid)
    _reset()
    assert plan["status"] == "completed"
    assert plan.get("current_task") is None


def _write_plan(pid: str, statuses: list[str], created: str = "2026-12-01T10:00:00+00:00") -> None:
    plan = {
        "plan_id": pid,
        "goal": pid,
        "created": created,
        "plan_version": "1",
        "repo": "",
        "current_task": None,
        "tasks": {
            f"t{i}": {
                "id": f"t{i}",
                "name": f"T{i}",
                "status": st,
                "files": [],
                "verify": "",
                "review_profile": "none",
                "review_result": None,
                "depends_on": [],
                "kind": "",
            }
            for i, st in enumerate(statuses)
        },
    }
    (plan_core.PLANS_DIR / f"{pid}.json").write_text(json.dumps(plan), encoding="utf-8")


def test_plan_list_finished_flag_unterscheidet_altbestaende():
    """Altplaene ohne status-Feld werden ueber den Flag erkannt."""
    _write_plan("alt-fertig", ["completed", "completed"], "2026-12-01T10:00:00+00:00")
    _write_plan("alt-abgebrochen", ["completed", "aborted"], "2026-12-02T10:00:00+00:00")
    _write_plan("laeuft", ["completed", "in_progress"], "2026-12-03T10:00:00+00:00")
    _write_plan("blockiert", ["completed", "blocked"], "2026-12-04T10:00:00+00:00")
    _write_plan("offen", ["pending"], "2026-12-05T10:00:00+00:00")

    plans = {p["plan_id"]: p for p in status_mod.list_plans()}
    assert plans["alt-fertig"]["finished"] is True
    assert plans["alt-abgebrochen"]["finished"] is True
    assert plans["laeuft"]["finished"] is False
    assert plans["blockiert"]["finished"] is False
    assert plans["offen"]["finished"] is False


def test_plan_list_output_bleibt_unter_budget():
    for i in range(100):
        _write_plan(f"bulk-{i:03d}", ["completed"], f"2026-07-{(i % 28) + 1:02d}T00:00:00+00:00")
    raw = status_mod.plan_list_tool({})
    assert len(raw) < 4000, f"Tool-Result zu gross: {len(raw)} Zeichen"
