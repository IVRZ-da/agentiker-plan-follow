"""Session-faehiger plans_index (0.6.8): sessions-Map + Legacy-Feld, Recovery, Migration, Cleanup."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from plan_follow import plan_core
from plan_follow.tools import base


@pytest.fixture(autouse=True)
def _frischer_index(tmp_path):
    from plan_follow import coord_state

    idx = base.resolve_plans_index()
    idx.unlink(missing_ok=True)
    # Eigener Shared-Dir je Test: die festen Session-IDs (s-a/s-b) duerfen nicht in
    # sessions.json eines frueheren Tests nachleben (Registry-Besitz steuert den Index).
    orig_shared = coord_state.SHARED_DIR
    shared = tmp_path / "shared"
    shared.mkdir()
    coord_state.set_shared_dir(shared)
    base.STATE.active_plan = None
    base.STATE.active_plan_id = None
    base.STATE.active_plan_sig = None
    yield idx
    idx.unlink(missing_ok=True)
    coord_state.set_shared_dir(orig_shared)


def _read(idx) -> dict:
    return json.loads(idx.read_text(encoding="utf-8"))


def _plan(pid: str, current: str | None = "t1") -> dict:
    return {"plan_id": pid, "goal": f"Ziel {pid}", "current_task": current,
            "created": "2026-12-21T10:00:00"}


def _create(goal: str) -> str:
    pid = plan_core.create_plan(goal, [
        {"id": "t1", "name": "erster", "files": [], "verify": "true"},
    ])
    assert pid
    return pid


def test_index_schreibt_sessions_eintrag_fuer_eigene_session(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")

    base._update_plans_index(_plan("P-A"))

    index = _read(_frischer_index)
    assert index["index_version"] == 2
    assert index["sessions"]["s-a"]["plan_id"] == "P-A"
    assert index["active_plan_id"] == "P-A"


def test_zweite_session_schreibt_trotz_fremdem_legacy_anker(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-A"))
    monkeypatch.setenv("HERMES_SESSION_ID", "s-b")

    base._update_plans_index(_plan("P-B"))

    index = _read(_frischer_index)
    assert index["sessions"]["s-a"]["plan_id"] == "P-A"
    assert index["sessions"]["s-b"]["plan_id"] == "P-B"
    # A lebt noch (coord_state-Register) -> der geteilte Legacy-Anker bleibt bei A
    assert index["active_plan_id"] == "P-A"


def test_eigener_sessions_eintrag_unterdrueckt_den_geteilt_hinweis(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-A"))
    monkeypatch.setenv("HERMES_SESSION_ID", "s-b")
    base._update_plans_index(_plan("P-B"))

    # s-b hat einen eigenen Eintrag -> kein "Index ist geteilt"-Hinweis
    base.STATE.active_plan_id = "P-B"
    assert base.index_status_hint() == ""
    # s-c hat keinen Eintrag -> Hinweis wie bisher
    monkeypatch.setenv("HERMES_SESSION_ID", "s-c")
    base.STATE.active_plan_id = "P-C"
    hint = base.index_status_hint()
    assert "zeigt auf 'P-A'" in hint


def test_recovery_nutzt_eigenen_sessions_eintrag_vor_legacy(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    pa = _create("A")
    monkeypatch.setenv("HERMES_SESSION_ID", "s-b")
    pb = _create("B")

    index = _read(_frischer_index)
    assert index["sessions"]["s-a"]["plan_id"] == pa
    assert index["sessions"]["s-b"]["plan_id"] == pb
    assert index["active_plan_id"] == pa  # Legacy bleibt beim lebenden Owner A

    base.STATE.active_plan = None
    base.STATE.active_plan_id = None
    base.STATE.active_plan_sig = None
    assert base._recover_plan_from_disk() == pb
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    assert base._recover_plan_from_disk() == pa


def test_v1_index_wird_bei_write_auf_v2_gehoben(monkeypatch, _frischer_index):
    _frischer_index.write_text(json.dumps({
        "active_plan_id": "P-ALT", "active_goal": "alt",
        "last_updated": "2026-12-01T00:00:00+00:00",
    }), encoding="utf-8")
    assert base._load_plans_index()["active_plan_id"] == "P-ALT"  # v1 lesbar

    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-NEU"))

    index = _read(_frischer_index)
    assert index["index_version"] == 2
    assert index["sessions"]["s-a"]["plan_id"] == "P-NEU"
    assert index["active_plan_id"] == "P-NEU"  # toter v1-Anker ist ueberschreibbar


def test_stale_sessions_werden_beim_schreiben_entfernt(monkeypatch, _frischer_index):
    alt = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    frisch = datetime.now(timezone.utc).isoformat()
    _frischer_index.write_text(json.dumps({
        "index_version": 2,
        "sessions": {
            "s-alt": {"plan_id": "P-ALT", "updated": alt},
            "s-frisch": {"plan_id": "P-F", "updated": frisch},
            "s-kaputt": "kein-dict",
        },
        "active_plan_id": "P-ALT",
    }), encoding="utf-8")

    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-NEU"))

    sessions = _read(_frischer_index)["sessions"]
    assert "s-alt" not in sessions
    assert "s-kaputt" not in sessions
    assert "s-frisch" in sessions
    assert "s-a" in sessions


def test_plan_ohne_current_task_entfernt_eigenen_sessions_eintrag(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-A"))
    assert "s-a" in _read(_frischer_index)["sessions"]

    base._update_plans_index(_plan("P-A", current=None))

    assert "s-a" not in _read(_frischer_index)["sessions"]


def test_clear_entfernt_nur_eigenen_sessions_eintrag(monkeypatch, _frischer_index):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-A"))
    monkeypatch.setenv("HERMES_SESSION_ID", "s-b")
    base._update_plans_index(_plan("P-B"))

    base._clear_plans_index()

    index = _read(_frischer_index)
    assert "s-b" not in index["sessions"]
    assert index["sessions"]["s-a"]["plan_id"] == "P-A"
    assert index["active_plan_id"] == "P-A"


def test_ohne_session_kontext_nur_legacy_feld(monkeypatch, _frischer_index):
    monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
    monkeypatch.delenv("SESSION_ID", raising=False)

    base._update_plans_index(_plan("P-X"))

    index = _read(_frischer_index)
    assert index["sessions"] == {}
    assert index["active_plan_id"] == "P-X"


def test_naive_timestamps_werden_als_utc_behandelt(monkeypatch, _frischer_index):
    frisch_naiv = datetime.now().isoformat(timespec="seconds")
    alt_naiv = (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")
    _frischer_index.write_text(json.dumps({
        "index_version": 2,
        "sessions": {
            "s-naiv-frisch": {"plan_id": "P-F", "updated": frisch_naiv},
            "s-naiv-alt": {"plan_id": "P-A", "updated": alt_naiv},
        },
    }), encoding="utf-8")

    monkeypatch.setenv("HERMES_SESSION_ID", "s-x")
    base._update_plans_index(_plan("P-X"))

    sessions = _read(_frischer_index)["sessions"]
    assert "s-naiv-frisch" in sessions
    assert "s-naiv-alt" not in sessions


def test_eintrag_ohne_plan_id_wird_entfernt(monkeypatch, _frischer_index):
    jetzt = datetime.now(timezone.utc).isoformat()
    _frischer_index.write_text(json.dumps({
        "index_version": 2,
        "sessions": {"s-ohne": {"updated": jetzt}},
    }), encoding="utf-8")

    monkeypatch.setenv("HERMES_SESSION_ID", "s-x")
    base._update_plans_index(_plan("P-X"))

    sessions = _read(_frischer_index)["sessions"]
    assert "s-ohne" not in sessions
    assert sessions["s-x"]["plan_id"] == "P-X"


def test_sessions_nicht_dict_wird_als_leer_behandelt(monkeypatch, _frischer_index):
    _frischer_index.write_text(json.dumps({
        "index_version": 2, "sessions": ["kaputt"], "active_plan_id": "P-ALT",
    }), encoding="utf-8")

    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._update_plans_index(_plan("P-NEU"))

    index = _read(_frischer_index)
    assert isinstance(index["sessions"], dict)
    assert index["sessions"]["s-a"]["plan_id"] == "P-NEU"


def test_clear_normalisiert_einen_v1_index(monkeypatch, _frischer_index):
    _frischer_index.write_text(json.dumps({
        "active_plan_id": "P-ALT", "active_goal": "alt",
    }), encoding="utf-8")

    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._clear_plans_index()

    index = _read(_frischer_index)
    assert index["index_version"] == 2
    assert isinstance(index["sessions"], dict)
    assert "active_plan_id" not in index  # toter v1-Anker ohne Owner
