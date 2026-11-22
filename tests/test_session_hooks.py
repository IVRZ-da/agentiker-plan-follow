"""Regression: on_session_end (per Turn) vs. on_session_finalize (echte Grenze).

Hermes feuert ``on_session_end`` am Ende JEDES Turns (agent/turn_finalizer.py,
``hermes_cli/lifecycle.py``: „per-turn and stays observer-only"). Bis 0.5.40 hing
der komplette Session-Cleanup dort: jeder Turn schrieb die Plan-Datei, gab alle
Locks frei und deregistrierte die Session — ``plan_lock`` war damit wirkungslos.
Bughunt 2026-11-22, P1.
"""

from plan_follow import coord_state, plan_hooks


def _spy(monkeypatch):
    """Sammelt die Aufrufe der drei Cleanup-Primitiven."""
    calls: list[str] = []
    monkeypatch.setattr(plan_hooks.plan_core, "_save_plan", lambda plan: calls.append("save"))
    monkeypatch.setattr(plan_hooks.plan_core, "_get_active_plan",
                        lambda: {"plan_id": "p1", "tasks": {}, "current_task": None})
    monkeypatch.setattr(coord_state, "release_all_locks", lambda sid: calls.append("release") or 0)
    monkeypatch.setattr(coord_state, "unregister_session", lambda sid: calls.append("unregister"))
    return calls


def test_on_session_end_does_not_clean_up(monkeypatch):
    """Der Per-Turn-Hook darf Plaene und Locks nicht anfassen."""
    calls = _spy(monkeypatch)

    plan_hooks.on_session_end(session_id="s1", turn_id="t1", completed=True)

    assert calls == [], f"on_session_end hat pro Turn aufgeraeumt: {calls}"


def test_on_session_finalize_does_clean_up(monkeypatch):
    """Der echte Sitzungsrand räumt auf."""
    calls = _spy(monkeypatch)

    plan_hooks.on_session_finalize(session_id="s1")

    assert "release" in calls, f"on_session_finalize hat keine Locks freigegeben: {calls}"
    assert "unregister" in calls, f"on_session_finalize hat die Session nicht abgemeldet: {calls}"


def test_on_session_finalize_uses_payload_session_id(monkeypatch):
    """Die Identitaet kommt aus dem Hook-Payload, nicht aus der Prozess-Env."""
    seen: list[str] = []
    monkeypatch.setattr(plan_hooks.plan_core, "_save_plan", lambda plan: None)
    monkeypatch.setattr(plan_hooks.plan_core, "_get_active_plan",
                        lambda: {"plan_id": "p1", "tasks": {}, "current_task": None})
    monkeypatch.setattr(plan_hooks.plan_core, "get_session_id", lambda: "FALSCH")
    monkeypatch.setattr(coord_state, "release_all_locks", lambda sid: seen.append(sid) or 0)

    plan_hooks.on_session_finalize(session_id="richtig")

    assert seen == ["richtig"], f"falsche Session-ID verwendet: {seen}"
