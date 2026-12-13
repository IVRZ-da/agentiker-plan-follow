"""R16 Welle 3 — Regressionstests für das parallele Task-Modell (B3, B4, B5, B7).

B3  Gruppen ohne laufende Gruppe liessen offene Arbeit ohne current_task zurueck;
    eine leere erste Gruppe ebenso, und kein Tool setzte current_task wieder.
B4  Die Gruppen-Aktivierung setzte JEDEN Task auf in_progress — abgebrochene
    wurden wiederbelebt, erledigte doppelt abgeschlossen.
B5  Die offene Menge zaehlte expandierte Compound-Container (dauerhafter Stall
    mit Selbstbezug) und uebersah ``blocked`` (falsches "done").
B7  plan_update(status=aborted) und plan_todo(cancelled) erzeugten den
    R13-22-Deadlock auf dem current Task.
"""
import json

from plan_follow import plan_todo
from plan_follow.tools import base as base_mod
from plan_follow.tools import task as task_mod
from plan_follow.tools.state import STATE


def _create(goal: str, tasks: list, **kwargs) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kwargs}))


def _task(tid: str, deps: list | None = None) -> dict:
    return {"id": tid, "name": tid.upper(), "files": [], "verify": "",
            "review_profile": "none", "depends_on": deps or []}


def _reset_active_state() -> None:
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


def _complete(tid: str) -> dict:
    return json.loads(task_mod.plan_complete_tool({"task_id": tid, "skip_review": True}))


# ── B4: Gruppen-Aktivierung ──────────────────────────────────────────────────

def test_gruppe_belebt_abgebrochenen_task_nicht_wieder():
    created = _create("group abort", [_task("a"), _task("b"), _task("c")],
                      parallel_groups={"g1": {"tasks": ["a"]},
                                       "g2": {"tasks": ["b", "c"]}})
    task_mod.update_task("b", {"status": "aborted"})
    _complete("a")

    plan = base_mod._load_plan(created["plan_id"])
    assert plan["tasks"]["b"]["status"] == "aborted", plan["tasks"]["b"]
    assert plan["current_task"] == "c", plan.get("current_task")


def test_gruppe_aktiviert_erledigten_task_nicht_erneut():
    created = _create("group done", [_task("a"), _task("b"), _task("c")],
                      parallel_groups={"g1": {"tasks": ["a"]},
                                       "g2": {"tasks": ["b", "c"]}})
    pid = created["plan_id"]
    plan = base_mod._load_plan(pid)
    plan["tasks"]["b"]["status"] = "completed"
    base_mod._save_plan(plan)
    _reset_active_state()

    _complete("a")

    plan = base_mod._load_plan(pid)
    assert plan["tasks"]["b"]["status"] == "completed"
    assert plan["current_task"] == "c", plan.get("current_task")


# ── B3: keine offene Arbeit ohne current_task ────────────────────────────────

def test_gruppenersatz_laesst_offene_arbeit_nicht_ohne_current():
    created = _create("group replace", [_task("a"), _task("b")])
    pid = created["plan_id"]
    task_mod.update_task("a", {"parallel_groups": {
        "g1": {"tasks": ["a"]}, "g2": {"tasks": ["b"]},
    }})
    _complete("a")

    plan = base_mod._load_plan(pid)
    assert plan["current_task"] == "b", plan.get("current_task")


def test_leere_erste_gruppe_wird_uebersprungen():
    created = _create("group empty", [_task("a")],
                      parallel_groups={"g1": {"tasks": []},
                                       "g2": {"tasks": ["a"]}})
    plan = base_mod._load_plan(created["plan_id"])
    assert plan["current_task"] == "a", plan.get("current_task")
    assert plan["parallel_groups"]["g2"]["status"] == "in_progress"


def test_gruppe_ohne_offene_tasks_wird_geschlossen():
    """Gruppe mit nur abgebrochenen Tasks: schliessen, nicht aktivieren."""
    created = _create("group aborted only", [_task("a"), _task("b")],
                      parallel_groups={"g1": {"tasks": ["a"]},
                                       "g2": {"tasks": ["b"]}})
    pid = created["plan_id"]
    task_mod.update_task("b", {"status": "aborted"})
    _complete("a")

    plan = base_mod._load_plan(pid)
    assert plan["parallel_groups"]["g2"]["status"] == "aborted", plan["parallel_groups"]
    assert plan["current_task"] is None, plan.get("current_task")


# ── B5: offene Menge ─────────────────────────────────────────────────────────

def test_offene_menge_ignoriert_compound_container_und_zaehlt_blocked():
    plan = {"tasks": {
        "c1": {"status": "in_progress", "subtasks": [{"id": "s1"}], "subtasks_expanded": True},
        "s1": {"status": "completed"},
        "d": {"status": "blocked"},
        "e": {"status": "completed"},
    }}
    assert task_mod._open_task_ids(plan) == ["d"]


def test_blockierter_task_meldet_stall_statt_done():
    created = _create("blocked probe", [_task("a"), _task("b")])
    pid = created["plan_id"]
    task_mod.update_task("b", {"status": "blocked"})

    out = _complete("a")

    plan = base_mod._load_plan(pid)
    assert out.get("status") == "stalled", out
    assert "b" in plan.get("stall_reason", ""), plan.get("stall_reason")


# ── B7: Abbruch des current Task zieht weiter ────────────────────────────────

def test_abbrechen_des_current_task_zieht_weiter():
    created = _create("abort advance", [_task("a"), _task("b")])
    pid = created["plan_id"]
    task_mod.update_task("a", {"status": "aborted"})

    plan = base_mod._load_plan(pid)
    assert plan["current_task"] == "b", plan.get("current_task")
    assert plan["tasks"]["b"]["status"] == "in_progress"


def test_plan_todo_cancelled_zieht_weiter():
    created = _create("todo cancel", [_task("a"), _task("b")])
    pid = created["plan_id"]
    plan_todo.plan_todo_tool({"todos": [{"id": "a", "status": "cancelled"}], "merge": True})

    plan = base_mod._load_plan(pid)
    assert plan["current_task"] == "b", plan.get("current_task")
