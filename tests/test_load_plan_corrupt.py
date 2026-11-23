"""Tests für den Umgang mit kaputten Plan-Dateien.

Bughunt 2026-11-22 (P2/B-17): Eine beschaedigte Plan-JSON ließ
``_get_active_plan`` auf einen beliebigen anderen Plan der Platte
zurückfallen — der Nutzer arbeitete unwissentlich im falschen Plan, und die
``.bak``, die ``_save_plan`` bei jedem Schreiben anlegt, wurde nie gelesen.
"""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow.tools import base


@pytest.fixture(autouse=True)
def _isolated_plans(tmp_path, monkeypatch):
    """Eigenes Plan-Verzeichnis je Test (resolver liest plan_core.PLANS_DIR)."""
    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    base._CORRUPT_PLANS.clear()
    base._reset_cache()
    yield
    base._CORRUPT_PLANS.clear()
    base._reset_cache()


def _write(plan_id: str, payload) -> None:
    path = base._plan_path(plan_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")


class TestCorruptPlanFile:
    def test_corrupt_json_leaves_marker(self):
        _write("kaputt", "{ das ist kein json")
        assert base._load_plan("kaputt") is None
        info = base.plan_corrupt_info()
        assert info is not None
        assert info["plan_id"] == "kaputt"
        assert "JSON" in info["reason"]

    def test_corrupt_json_falls_back_to_bak(self):
        _write("kaputt", "{ kein json")
        backup = {"plan_id": "kaputt", "goal": "aus dem Backup", "tasks": {}}
        base._plan_path("kaputt").with_suffix(".json.bak").write_text(
            json.dumps(backup), encoding="utf-8"
        )

        data = base._load_plan("kaputt")

        assert data == backup, "die .bak muss gelesen werden"
        # Der Schaden bleibt gemeldet — das Backup ist unbestaetigt.
        assert base.plan_corrupt_info()["plan_id"] == "kaputt"

    def test_corrupt_without_bak_returns_none(self):
        _write("kaputt", "nicht json")
        assert base._load_plan("kaputt") is None

    def test_healthy_plan_clears_marker(self):
        _write("ok", {"plan_id": "ok", "tasks": {}})
        assert base._load_plan("ok") == {"plan_id": "ok", "tasks": {}}
        assert base.plan_corrupt_info() is None

    def test_corrupt_active_plan_does_not_switch(self, monkeypatch):
        """Der Kern des Befunds: kein stiller Wechsel auf einen anderen Plan."""
        good = {"plan_id": "gut", "goal": "richtig", "tasks": {"a": {"status": "pending"}}}
        _write("gut", good)
        _write("kaputt", "{ kaputt")

        base.STATE.active_plan = dict(good)
        base.STATE.active_plan_id = "gut"
        base.STATE.active_plan_sig = base._plan_disk_signature("gut")

        # Jetzt wird genau diese Datei kaputt geschrieben.
        _write("gut", "{ nachtraeglich kaputt")

        plan = base._get_active_plan()

        assert plan is not None, "Cache-Stand darf nicht verworfen werden"
        assert plan["plan_id"] == "gut", "kein Wechsel in einen fremden Plan"
        assert base.plan_corrupt_info()["plan_id"] == "gut"

    def test_corrupt_plan_is_not_adopted_from_disk(self):
        """Ohne Cache darf eine kaputte Datei nicht als aktiver Plan gelten."""
        _write("kaputt", "{ kaputt")
        base.STATE.active_plan = None
        base.STATE.active_plan_id = None
        base.STATE.active_plan_sig = None

        plan = base._get_active_plan()

        assert plan is None or plan.get("plan_id") != "kaputt", (
            "eine unbeschreibbare Datei darf nicht adoptiert werden"
        )
