"""Pfadmatrix fuer den einzigen Mutationspfad (0.6.9).

Jeder Writer (update_task, complete_task, plan_todo, plan_decompose) muss dieselben
Nebenwirkungen haben: Review-Invalidierung, Stage-Sync, Save/Register/Index.
"""
from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge


def _create(goal: str = "Matrix") -> str:
    pid = plan_core.create_plan(goal, [
        {"id": "t1", "name": "erster", "files": [], "verify": "", "kind": "fix"},
        {"id": "t2", "name": "zweiter", "files": [], "verify": "", "kind": "fix"},
    ], repo=str(plan_core.PLANS_DIR))
    assert pid
    return pid


def _state(pid: str, tid: str) -> dict:
    return json.loads(bridge.stage_state_path(pid, tid).read_text(encoding="utf-8"))


def test_update_task_legt_stage_state_an_und_synct():
    pid = _create()
    assert not bridge.stage_state_path(pid, "t1").exists()

    out = plan_core.update_task("t1", {"verify": "pytest -q", "files": ["a.py"]})

    assert out is not None
    assert bridge.stage_state_path(pid, "t1").exists()
    assert "a.py" in _state(pid, "t1")["files"]


def test_complete_task_synct_nur_vorhandenen_stage_state():
    pid = _create()
    res = plan_core.complete_task("t1")
    assert res["status"] == "completed"
    # ensure=False: ein abgeschlossener Task bekommt keinen neuen pending-State.
    assert not bridge.stage_state_path(pid, "t1").exists()


def test_complete_task_synct_einen_vorhandenen_stage_state():
    pid = _create()
    plan_core.update_task("t1", {"files": ["a.py"]})  # legt den State an
    assert bridge.stage_state_path(pid, "t1").exists()
    res = plan_core.complete_task("t1")
    assert res["status"] == "completed"
    assert bridge.stage_state_path(pid, "t1").exists()


def test_plan_todo_cancelled_synct_den_stage_state():
    pid = _create()
    from plan_follow import plan_todo

    plan_todo._apply_write([{"id": "t1", "status": "cancelled"}])

    assert plan_core._load_plan(pid)["tasks"]["t1"]["status"] == "aborted"
    assert bridge.stage_state_path(pid, "t1").exists()


def test_expand_task_legt_stage_state_fuer_promotete_subtasks_an():
    pid = plan_core.create_plan("Decompose", [
        {"id": "c1", "name": "Compound", "kind": "fix",
         "subtasks": [
             {"id": "s1", "name": "sub eins", "verify": "true", "files": ["x.py"]},
             {"id": "s2", "name": "sub zwei", "verify": "true", "files": ["y.py"]},
         ]},
    ], repo=str(plan_core.PLANS_DIR))
    assert pid
    from plan_follow import plan_decompose

    res = plan_decompose.expand_task("c1")

    assert res["status"] == "expanded"
    # BEIDE promoteten Sub-Tasks bekommen ihren State (nicht nur der current_task)
    assert bridge.stage_state_path(pid, "s1").exists()
    assert bridge.stage_state_path(pid, "s2").exists()


def test_collapse_task_uebernimmt_depends_on_cleanup():
    pid = plan_core.create_plan("Collapse", [
        {"id": "c1", "name": "Compound", "kind": "fix",
         "subtasks": [{"id": "s1", "name": "sub", "verify": "true", "files": ["x.py"]}]},
        {"id": "t9", "name": "danach", "kind": "fix", "depends_on": ["c1"]},
    ], repo=str(plan_core.PLANS_DIR))
    assert pid
    from plan_follow import plan_decompose

    plan_decompose.expand_task("c1")
    res = plan_decompose.collapse_task("c1")

    assert res["status"] == "collapsed"
    plan = plan_core._load_plan(pid)
    assert "s1" not in plan["tasks"]
    assert plan["tasks"]["c1"]["subtasks_expanded"] is False


def test_plan_todo_in_progress_synct_den_stage_state():
    pid = _create()
    from plan_follow import plan_todo

    plan_todo._apply_write([{"id": "t2", "status": "in_progress"}])

    assert plan_core._load_plan(pid)["tasks"]["t2"]["status"] == "in_progress"
    assert bridge.stage_state_path(pid, "t2").exists()


def test_planweite_aenderung_ohne_task_id_legt_keinen_task_state_an():
    pid = _create()
    out = plan_core.update_task("", {"parallel_groups": {"g1": {"tasks": ["t1", "t2"]}}})
    assert isinstance(out, dict) and out.get("plan_id") == pid
    # planweit: die Gruppen sind gesetzt, kein Bridge-Aufruf fuer einen Task
    assert plan_core._load_plan(pid)["parallel_groups"]["g1"]["status"] == "in_progress"


def test_update_task_wertgleich_gibt_none_und_speichert_nicht(monkeypatch):
    _create()
    assert plan_core.update_task("t1", {"files": ["a.py"]}) is not None
    from plan_follow.tools import task as task_mod

    saves: list = []
    orig = task_mod._save_plan
    monkeypatch.setattr(task_mod, "_save_plan",
                        lambda p: (saves.append(1), orig(p))[1])

    assert plan_core.update_task("t1", {"files": ["a.py"]}) is None
    assert saves == []
    assert plan_core.update_task("t1", {"files": ["b.py"]}) is not None
    assert len(saves) == 1


def test_update_task_speichert_genau_einmal(monkeypatch):
    _create()
    from plan_follow.tools import task as task_mod

    saves: list = []
    orig = task_mod._save_plan
    monkeypatch.setattr(task_mod, "_save_plan",
                        lambda p: (saves.append(p.get("plan_id")), orig(p))[1])

    plan_core.update_task("t1", {"files": ["a.py"]})

    assert len(saves) == 1


def test_update_auf_fremden_plan_ohne_konflikt_und_ohne_bindung():
    pa = _create("A-fremd")
    pb = _create("B-aktiv")
    assert plan_core._get_active_plan()["plan_id"] == pb
    from plan_follow.tools.state import STATE
    from plan_follow.tools.task import plan_update_tool

    out = plan_update_tool({"task_id": "t1", "changes": {"files": ["z.py"]}, "plan_id": pa})

    assert '"updated"' in out or "updated" in out
    assert "error" not in out.lower()
    assert plan_core._load_plan(pa)["tasks"]["t1"]["files"] == ["z.py"]
    # Ein Fremd-Update biegt STATE nicht um: der aktive Plan bleibt pb.
    assert STATE.active_plan_id == pb
    assert plan_core._get_active_plan()["plan_id"] == pb


def test_plan_update_tool_wertgleich_meldet_unchanged():
    pid = _create()
    from plan_follow.tools.task import plan_update_tool

    first = plan_update_tool({"task_id": "t1", "changes": {"files": ["a.py"]}, "plan_id": pid})
    second = plan_update_tool({"task_id": "t1", "changes": {"files": ["a.py"]}, "plan_id": pid})

    assert '"updated"' in first
    assert '"unchanged"' in second
    assert "error" not in second.lower()


def test_expliziter_plan_id_erkennt_parallele_aenderung(monkeypatch):
    pa = _create("A-race")
    from plan_follow.tools import task as task_mod
    from plan_follow.tools.base import PlanConflictError, _plan_path

    real_load = task_mod._load_plan

    def load_and_race(pid):
        loaded = real_load(pid)
        # Ein anderer Prozess schreibt, NACHDEM wir geladen haben.
        path = _plan_path(pid)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["goal"] = data["goal"] + " (extern)"
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return loaded

    monkeypatch.setattr(task_mod, "_load_plan", load_and_race)
    with pytest.raises(PlanConflictError):
        plan_core.update_task("t1", {"files": ["q.py"]}, pa)


def test_plan_update_tool_meldet_konflikt_als_fehlerbox(monkeypatch):
    pid = _create("tool-race")
    from plan_follow.tools import task as task_mod
    from plan_follow.tools.base import _plan_path
    from plan_follow.tools.task import plan_update_tool

    real_load = task_mod._load_plan

    def load_and_race(pid_):
        loaded = real_load(pid_)
        path = _plan_path(pid_)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["goal"] = data["goal"] + " (extern)"
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return loaded

    monkeypatch.setattr(task_mod, "_load_plan", load_and_race)
    out = plan_update_tool({"task_id": "t1", "changes": {"files": ["q.py"]}, "plan_id": pid})
    assert "anderen Prozess" in out
    assert "Traceback" not in out


def test_plan_update_tool_unbekannter_key_bleibt_fehler():
    pid = _create()
    from plan_follow.tools.task import plan_update_tool

    out = plan_update_tool({"task_id": "t1", "changes": {"verfy": "echo hi"}, "plan_id": pid})

    assert "unchanged" not in out


def test_plan_update_tool_unbekannter_key_neben_gueltigem_bleibt_fehler():
    pid = _create()
    from plan_follow.tools.task import plan_update_tool

    out = plan_update_tool(
        {"task_id": "t1", "changes": {"files": ["a.py"], "verfy": "pytest"}, "plan_id": pid}
    )

    assert "unchanged" not in out
    assert "Unbekannte Keys" in out


def test_plan_decompose_tool_meldet_konflikt_als_fehlerbox(monkeypatch):
    plan_core.create_plan("Decompose", [
        {"id": "c1", "name": "Compound", "kind": "fix",
         "subtasks": [{"id": "s1", "name": "sub", "verify": "true", "files": ["x.py"]}]},
    ], repo=str(plan_core.PLANS_DIR))
    from plan_follow import plan_decompose
    from plan_follow.tools.base import PlanConflictError

    def boom(task_id, **kwargs):
        raise PlanConflictError("Plan 'x' wurde von einem anderen Prozess geaendert.")

    monkeypatch.setattr(plan_decompose, "expand_task", boom)
    out = plan_decompose.plan_decompose_tool({"action": "expand", "task_id": "c1"})

    assert "anderen Prozess" in out
    assert "Traceback" not in out


def test_plan_update_tool_wertgleiche_parallel_groups_meldet_unchanged():
    pid = _create()
    from plan_follow.tools.task import plan_update_tool

    changes = {"parallel_groups": {"g1": {"tasks": ["t1", "t2"]}}}
    first = plan_update_tool({"changes": changes, "plan_id": pid})
    assert '"updated"' in first
    # Der erste Aufruf aktiviert die Gruppe (status in_progress) — denselben Stand
    # noch einmal zu schicken ist eine wertgleiche, planweite Aenderung.
    gespeichert = plan_core._load_plan(pid)["parallel_groups"]
    second = plan_update_tool({"changes": {"parallel_groups": gespeichert}, "plan_id": pid})

    assert '"unchanged"' in second
    assert "error" not in second.lower()


def test_bridge_fehler_eines_tasks_stoppt_die_anderen_nicht(monkeypatch):
    pid = plan_core.create_plan("Decompose", [
        {"id": "c1", "name": "Compound", "kind": "fix",
         "subtasks": [{"id": "s1", "name": "sub", "verify": "true", "files": ["x.py"]}]},
    ], repo=str(plan_core.PLANS_DIR))
    assert pid
    real = bridge.ensure_stage_state

    def ensure(pid_, task, repo=""):
        if task.get("id") == "c1":
            raise RuntimeError("kaputt")
        return real(pid_, task, repo=repo)

    monkeypatch.setattr(bridge, "ensure_stage_state", ensure)
    from plan_follow import plan_decompose

    res = plan_decompose.expand_task("c1")

    assert res["status"] == "expanded"
    # Fehler beim Compound darf den promoteten Sub-Task-State nicht verhindern
    assert bridge.stage_state_path(pid, "s1").exists()


def test_scope_aenderung_invalidiert_review():
    pid = _create()
    plan = plan_core._load_plan(pid)
    plan["tasks"]["t1"]["review_result"] = {"status": "passed", "scope": "alter-fingerprint"}
    plan_core._save_plan(plan)

    plan_core.update_task("t1", {"files": ["b.py"]})

    assert "review_result" not in plan_core._load_plan(pid)["tasks"]["t1"]


def test_wiederholtes_update_laesst_plan_und_stage_state_gleich():
    pid = _create()
    plan_core.update_task("t1", {"files": ["a.py"]})
    first = bridge.stage_state_path(pid, "t1").read_text(encoding="utf-8")

    plan_core.update_task("t1", {"files": ["a.py"]})

    assert bridge.stage_state_path(pid, "t1").read_text(encoding="utf-8") == first
    assert plan_core._load_plan(pid)["tasks"]["t1"]["files"] == ["a.py"]


def test_mutate_task_ohne_aenderung_gibt_none():
    _create()
    assert plan_core.mutate_task("t1") is None
    assert plan_core.mutate_task("t1", {}) is None


def test_unbekannter_task_gibt_none_und_speichert_nicht():
    pid = _create()
    path = plan_core.PLANS_DIR / f"{pid}.json"
    before = path.read_bytes()

    assert plan_core.update_task("gibtsnicht", {"files": ["a.py"]}) is None
    assert path.read_bytes() == before


def test_bridge_fehler_blockiert_mutation_nicht(monkeypatch):
    pid = _create()

    def boom(*args, **kwargs):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(bridge, "ensure_stage_state", boom)
    warnings: list[str] = []

    out = plan_core.update_task("t1", {"files": ["a.py"]}, warnings_out=warnings)

    assert out is not None
    assert any("stage" in w for w in warnings)
    assert plan_core._load_plan(pid)["tasks"]["t1"]["files"] == ["a.py"]


def test_plan_update_tool_gibt_bridge_warnungen_aus(monkeypatch):
    pid = _create()

    def boom(*args, **kwargs):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(bridge, "ensure_stage_state", boom)
    from plan_follow.tools.task import plan_update_tool

    out = plan_update_tool({"task_id": "t1", "changes": {"verify": "true"}, "plan_id": pid})

    assert "stage_bridge_warnings" in out
