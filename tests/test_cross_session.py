"""Regression: Cross-Session-Registrierung im Plan-Lebenszyklus.

Bughunt 2026-11-22 (P1): ``tools/task.py`` und ``tools/plan_mgmt.py`` importierten
``.coord_state`` — das Modul liegt eine Ebene hoeher (``..coord_state``). Der
``ModuleNotFoundError`` wurde von ``except Exception`` verschluckt, also
registrierte ``plan_create`` keine Session und ``plan_abort``/``plan_delete``
deregistrierte keine. Folge: die Besitzpruefung der Banner-Recovery war
strukturell leer, ``sessions.json`` lief mit Leichen voll.
"""

from plan_follow import coord_state, plan_core
from plan_follow.tools import plan_mgmt, task


def test_create_plan_registers_session():
    plan_id = task.create_plan("cross-session-regression", [{"id": "t1", "name": "x"}])
    assert plan_id

    entry = coord_state.get_session(task.get_session_id())
    assert entry is not None, "plan_create hat die Session nicht registriert"
    assert entry.get("plan_id") == plan_id


def test_complete_task_keeps_session_on_plan():
    plan_id = task.create_plan("cross-session-update", [{"id": "t1", "name": "x"}])
    plan_core.set_active_plan(plan_id)

    task.complete_task("t1")

    entry = coord_state.get_session(task.get_session_id())
    assert entry is not None, "complete_task hat die Session verloren"
    assert entry.get("plan_id") == plan_id


def test_abort_plan_unregisters_session():
    plan_id = task.create_plan("cross-session-abort", [{"id": "t1", "name": "x"}])
    plan_core.set_active_plan(plan_id)
    assert coord_state.get_session(task.get_session_id()) is not None

    plan_mgmt.abort_plan("")

    assert coord_state.get_session(task.get_session_id()) is None, (
        "abort_plan hat die Session nicht deregistriert (Phantomsession)"
    )
