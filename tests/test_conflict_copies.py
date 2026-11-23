"""Konfliktkopien sind Sicherungen, keine Plaene.

Bughunt 2026-11-22 (P2/B-18): ``_save_plan`` legt bei einem erkannten Konflikt
``<plan_id>.conflict-<ts>.json`` ab. Dieses Verzeichnis listete dieselbe
``plan_id`` doppelt und ``plan_delete`` löschte nur die Hauptdatei — der
"gelöschte" Plan blieb über die Kopie sichtbar.
"""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow.tools import base, plan_mgmt, status


@pytest.fixture(autouse=True)
def _isolated_plans(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    base._CORRUPT_PLANS.clear()
    base._reset_cache()
    yield
    base._reset_cache()


def _write_plan(plan_id: str, goal: str = "Ziel") -> None:
    payload = {
        "plan_id": plan_id,
        "goal": goal,
        "created": "2026-11-23T08:00:00+00:00",
        "current_task": "t1",
        "tasks": {"t1": {"id": "t1", "name": "T1", "status": "pending",
                         "depends_on": [], "verify": "true"}},
    }
    (base.resolve_plans_dir() / f"{plan_id}.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


class TestConflictCopies:
    def test_conflict_copy_not_listed_twice(self):
        _write_plan("p1")
        (base.resolve_plans_dir() / "p1.conflict-20261123-081500.json").write_text(
            json.dumps({"plan_id": "p1", "goal": "Ziel", "tasks": {"t1": {"status": "pending"}}}),
            encoding="utf-8",
        )

        plans = status.list_plans()

        ids = [p["plan_id"] for p in plans]
        assert ids.count("p1") == 1, f"Plan doppelt gelistet: {ids}"

    def test_delete_removes_conflict_copy_and_backup(self):
        _write_plan("p1")
        plans_dir = base.resolve_plans_dir()
        conflict = plans_dir / "p1.conflict-20261123-081500.json"
        conflict.write_text('{"plan_id": "p1"}', encoding="utf-8")
        bak = plans_dir / "p1.json.bak"
        bak.write_text('{"plan_id": "p1"}', encoding="utf-8")

        result = plan_mgmt.delete_plan("p1")

        assert result["status"] == "deleted"
        assert not (plans_dir / "p1.json").exists()
        assert not conflict.exists(), "Konfliktkopie muss mitgeloescht werden"
        assert not bak.exists(), "Backup muss mitgeloescht werden"
        assert "p1.conflict-20261123-081500.json" in result["removed_backups"]

    def test_delete_other_plan_leaves_its_copies_alone(self):
        _write_plan("p1")
        _write_plan("p2")
        plans_dir = base.resolve_plans_dir()
        other = plans_dir / "p2.conflict-20261123-081500.json"
        other.write_text('{"plan_id": "p2"}', encoding="utf-8")

        plan_mgmt.delete_plan("p1")

        assert other.exists(), "Kopien fremder Plaene duerfen nicht angetastet werden"
