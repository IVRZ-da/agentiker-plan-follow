"""Session-Register: eine Session findet ihren Plan nach Reload/Neustart wieder.

Hintergrund (gemessen 2026-12-12): Die Deploys einer parallelen Session luden das
Plugin-Modul neu, ``STATE.active_plan`` war damit weg. Die Recovery griff zum neuesten
fts5-Spiegel — der gehoerte der anderen Session, der Besitz-Check verwarf ihn, und diese
Session meldete „No active plan", obwohl ihr Plan offen war. Der globale Index hat
dasselbe Problem: er zeigt auf die zuletzt schreibende Session.
"""
from __future__ import annotations

import json
import sys
import time
import types

import pytest


def _fake_gateway(monkeypatch, value: str | None):
    """Minimal-``gateway.session_context`` (oder entfernt), wie in test_session_scope."""
    if value is None:
        monkeypatch.delitem(sys.modules, "gateway.session_context", raising=False)
        monkeypatch.delitem(sys.modules, "gateway", raising=False)
        return

    class _Ctx:
        def get_session_env(self, name, default=""):
            return value if name == "HERMES_SESSION_ID" else default

    pkg = types.ModuleType("gateway")
    pkg.session_context = _Ctx()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gateway", pkg)
    monkeypatch.setitem(sys.modules, "gateway.session_context", pkg.session_context)


@pytest.fixture
def reg(monkeypatch):
    from plan_follow.tools import session_register

    monkeypatch.setattr(session_register, "_letzte_pruenung", 0.0, raising=False)
    return session_register


def _schreibe_plan(plan_id: str, *, current_task: str | None = "t1", status: str = "active") -> dict:
    from plan_follow import plan_core

    plan = {
        "plan_id": plan_id,
        "goal": f"Ziel von {plan_id}",
        "status": status,
        "current_task": current_task,
        "tasks": {"t1": {"id": "t1", "name": "Task", "status": "in_progress"}},
    }
    (plan_core.PLANS_DIR / f"{plan_id}.json").write_text(json.dumps(plan), encoding="utf-8")
    return plan


class TestRegister:
    def test_roundtrip(self, reg):
        assert reg.remember_plan("plan-a", session="s-a") is True
        assert reg.recall_plan(session="s-a") == "plan-a"

    def test_fremde_session_bekommt_nichts(self, reg):
        reg.remember_plan("plan-a", session="s-a")
        assert reg.recall_plan(session="s-b") is None

    def test_inhalt_muss_zur_session_passen(self, reg):
        """Recycelte Session-ID: der Hash im Dateinamen allein darf keinen Plan liefern."""
        reg.remember_plan("plan-a", session="s-a")
        ziel = reg._datei("s-a")
        ziel.write_text(json.dumps({"session": "s-fremd", "plan_id": "plan-a"}), encoding="utf-8")
        assert reg.recall_plan(session="s-a") is None

    def test_kaputte_datei_liefert_none(self, reg):
        reg.remember_plan("plan-a", session="s-a")
        reg._datei("s-a").write_text("{kaputt", encoding="utf-8")
        assert reg.recall_plan(session="s-a") is None

    def test_alte_eintraege_werden_ignoriert(self, reg, monkeypatch):
        reg.remember_plan("plan-a", session="s-a")
        ziel = reg._datei("s-a")
        alt = time.time() - reg.MAX_ALTER_SEKUNDEN - 60
        import os

        os.utime(ziel, (alt, alt))
        assert reg.recall_plan(session="s-a") is None

    def test_prune_entfernt_alte_dateien(self, reg):
        import os

        reg.remember_plan("plan-a", session="s-a")
        reg.remember_plan("plan-b", session="s-b")
        alt = time.time() - reg.MAX_ALTER_SEKUNDEN - 60
        os.utime(reg._datei("s-b"), (alt, alt))
        assert reg.recall_plan(session="s-a") == "plan-a"
        reg._letzte_pruenung = 0.0
        reg.remember_plan("plan-c", session="s-c")
        assert not reg._datei("s-b").exists(), "alter Eintrag wurde nicht aufgeraeumt"

    def test_ohne_session_kein_register(self, reg, monkeypatch):
        from plan_follow.tools import session_scope

        monkeypatch.setitem(sys.modules, "gateway", None)
        monkeypatch.setitem(sys.modules, "gateway.session_context", None)
        monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
        monkeypatch.delenv("SESSION_ID", raising=False)
        monkeypatch.setattr(session_scope, "_CONTEXTVAR_SEEN", True, raising=False)
        assert session_scope.scope_key() == ""
        assert reg.remember_plan("plan-a") is False
        assert reg.recall_plan() is None


class TestRecovery:
    def test_register_gewinnt_gegen_den_neuesten_plan(self, reg, monkeypatch):
        """Plan A (aelter, per Register meine) darf nicht von Plan B (neuester) verdraengt werden."""
        from plan_follow.tools import base

        _schreibe_plan("plan-a")
        _schreibe_plan("plan-b")
        monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
        _fake_gateway(monkeypatch, "s-a")
        base._reset_cache()
        reg.remember_plan("plan-a")

        plan = base._get_active_plan()
        assert plan is not None, "eigener Plan wurde nicht adoptiert"
        assert plan["plan_id"] == "plan-a", f"fremder Plan {plan['plan_id']} adoptiert"

    def test_recover_false_liest_ohne_state(self, reg, monkeypatch):
        """Der Banner darf den Plan sehen, ohne ihn zu adoptieren (kein Besitzakt)."""
        from plan_follow.tools import base
        from plan_follow.tools.state import STATE

        _schreibe_plan("plan-a")
        monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
        _fake_gateway(monkeypatch, "s-a")
        base._reset_cache()
        reg._letzte_pruenung = 0.0
        reg.remember_plan("plan-a")

        plan = base._get_active_plan(recover=False)
        assert plan is not None and plan["plan_id"] == "plan-a"
        assert STATE.active_plan is None, "recover=False hat adoptiert"

    def test_abgebrochener_plan_wird_nicht_adoptiert(self, reg, monkeypatch):
        from plan_follow.tools import base

        _schreibe_plan("plan-tot", current_task=None, status="aborted")
        monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
        _fake_gateway(monkeypatch, "s-a")
        base._reset_cache()
        reg.remember_plan("plan-tot")
        assert base._get_active_plan() is None

    def test_set_active_plan_schreibt_das_register(self, reg, monkeypatch):
        from plan_follow.tools import task

        _schreibe_plan("plan-a")
        monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
        _fake_gateway(monkeypatch, "s-a")
        assert task.set_active_plan("plan-a") is True
        assert reg.recall_plan() == "plan-a"

    def test_andere_session_holt_sich_ihren_plan(self, reg, monkeypatch):
        """Zwei Sessions im selben Prozess: jede bekommt ihren eigenen Plan."""
        from plan_follow.tools import base, task

        _schreibe_plan("plan-a")
        _schreibe_plan("plan-b")
        monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
        _fake_gateway(monkeypatch, "s-a")
        assert task.set_active_plan("plan-a") is True

        _fake_gateway(monkeypatch, "s-b")
        assert task.set_active_plan("plan-b") is True

        base._reset_cache()
        _fake_gateway(monkeypatch, "s-a")
        base._reset_cache()
        assert base._get_active_plan()["plan_id"] == "plan-a"

        _fake_gateway(monkeypatch, "s-b")
        base._reset_cache()
        assert base._get_active_plan()["plan_id"] == "plan-b"
