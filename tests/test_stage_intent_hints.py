"""Intent-Hints fuer stage-Ops (Task stage_intent_log, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


def _hint(monkeypatch, msg, task="t1"):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: True)
    return hooks._plan_intent_hint({"user_message": msg}, {"task_id": task})


def test_entfernte_ops_haben_keinen_hint(monkeypatch):
    # 0.8.34 (Welle C1): lesson/handoff/next sind entfernte tote Ops — kein Intent-Hint mehr.
    for msg in (
        "Bitte die Stage-Lektion festhalten",
        "Bitte die Lektion festhalten",
        "Mach die Stage-Übergabe",
        "Mach die Übergabe",
        "Was ist der nächste Schritt auf dieser Stufe?",
    ):
        assert _hint(monkeypatch, msg) is None, msg


def test_brief(monkeypatch):
    hint = _hint(monkeypatch, "Gib mir das Briefing fuer die Stufe")
    assert hint is not None
    assert '"op":"brief"' in hint


def test_status(monkeypatch):
    hint = _hint(monkeypatch, "Auf welcher Stufe steht der Task?")
    assert hint is not None
    assert '"op":"status"' in hint


def test_cleanup(monkeypatch):
    hint = _hint(monkeypatch, "stage cleanup bitte")
    assert hint is not None
    assert '"op":"cleanup"' in hint


def test_review(monkeypatch):
    hint = _hint(monkeypatch, "stage review starten")
    assert hint is not None
    assert '"op":"review"' in hint


def test_restart(monkeypatch):
    hint = _hint(monkeypatch, "stage restart bitte")
    assert hint is not None
    assert '"op":"restart"' in hint


def test_back(monkeypatch):
    hint = _hint(monkeypatch, "Geh eine Stufe zurück")
    assert hint is not None
    assert '"op":"back"' in hint
    assert "reason" in hint


def test_direkte_zeile_ohne_bridge(monkeypatch):
    from plan_follow import plan_hooks as hooks

    monkeypatch.setattr(hooks, "_tool_search_active", lambda: False)
    hint = hooks._plan_intent_hint({"user_message": "stage cleanup bitte"}, None)
    assert hint is not None
    assert "stage(" in hint
    assert "tool_call(" not in hint
