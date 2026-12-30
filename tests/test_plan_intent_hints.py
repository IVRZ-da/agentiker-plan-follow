"""Intent-Hinweise im pre_llm_call fuer plan_follow-Ops (Task intent_hints, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


def test_frist_trigger_bridge_block(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint({"user_message": "Setz die Frist auf morgen"}, {"task_id": "t1"})
    assert hint is not None
    assert "plan_duedate" in hint
    assert "tool_call(" in hint
    assert '"task_id":"t1"' in hint


def test_eager_plan_create_direkt(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint({"user_message": "Erstell einen Plan fuer die Migration"}, None)
    assert hint is not None
    assert "plan_create(" in hint
    assert "tool_call(" not in hint


def test_ohne_bridge_direkte_zeile(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: False)
    hint = hooks._plan_intent_hint({"user_message": "Wie ist der Status?"}, {"task_id": "t1"})
    assert hint is not None
    assert "plan_status(" in hint
    assert "tool_call(" not in hint


def test_status_trigger(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint(
        {"user_message": "Gib mir einen Ueberblick ueber den Fortschritt"}, None
    )
    assert hint is not None
    assert "plan_status" in hint


def test_admin_stats_trigger(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint({"user_message": "Zeig mir die Stats und Kennzahlen"}, None)
    assert hint is not None
    assert "plan_admin" in hint
    assert "stats" in hint


def test_roadmap_trigger(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint({"user_message": "Zeig die Roadmap"}, None)
    assert hint is not None
    assert "plan_roadmap" in hint


def test_kein_treffer_none(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    assert hooks._plan_intent_hint({"user_message": "Erzaehl mir einen Witz"}, None) is None


def test_leere_nachricht_none(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    assert hooks._plan_intent_hint({}, None) is None


def test_env_schalter_aus(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setenv("PLAN_FOLLOW_INTENT_HINTS", "0")
    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    assert hooks._plan_intent_hint({"user_message": "Zeig den Status"}, None) is None


def test_history_als_quelle(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    kw = {
        "messages": [
            {"role": "user", "content": "Bitte die Frist pruefen"},
            {"role": "assistant", "content": "ok"},
        ]
    }
    hint = hooks._plan_intent_hint(kw, None)
    assert hint is not None
    assert "plan_duedate" in hint


def test_max_drei_treffer(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    hint = hooks._plan_intent_hint(
        {"user_message": "Status, Roadmap, Frist, Stats, Export bitte"}, None
    )
    assert hint is not None
    assert len([ln for ln in hint.splitlines() if ln.startswith("- ")]) == 3


def test_pre_llm_call_ohne_plan_liefert_hint(monkeypatch):
    from plan_follow import plan_core
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    monkeypatch.setattr(hooks, "_try_session_recovery", lambda kw: None)
    monkeypatch.setattr(plan_core, "get_current_task_fresh", lambda sid: None)
    monkeypatch.setattr(hooks, "_epilogue_lines", lambda sid: [])
    monkeypatch.setattr(hooks, "_nudge_lines", lambda *a, **k: [])
    monkeypatch.setattr(hooks, "_heartbeat_due", lambda sid: False)
    monkeypatch.setattr(hooks, "_coordination_cleanup_due", lambda sid: False)
    out = hooks._on_pre_llm_call_impl(
        session_id="test-session-intent", user_message="Setz die Frist auf morgen"
    )
    assert out is not None
    assert "plan_duedate" in out
