"""Integrationstest gegen den ECHTEN fts5-Store (opt-in).

Die übrige Suite ersetzt ``fts5_memory`` durch Fakes, weil das Schwester-Plugin
im Test-venv nicht installiert ist. Damit bliebe ein API-Drift unsichtbar
(z. B. ``list_recent`` ohne ``scope=``-Keyword). Dieser Test läuft nur mit
installiertem Paket:

    cd ~/.hermes/plugins/plan_follow && PLAN_FOLLOW_INTEGRATION=1 \
      PYTHONPATH=/home/jo/.hermes/plugins \
      ~/.hermes/hermes-agent/venv/bin/python3 -m pytest tests/test_memory_integration.py -q --no-cov
"""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("PLAN_FOLLOW_INTEGRATION") != "1",
    reason="setzt installiertes fts5_memory + PYTHONPATH=~/.hermes/plugins voraus",
)

pytest.importorskip("fts5_memory.store")


@pytest.fixture
def temp_memory_db(tmp_path, monkeypatch):
    from plan_follow.tools import coordination

    db = tmp_path / "memory.db"
    monkeypatch.setenv("PLAN_FOLLOW_MEMORY_DB", str(db))
    monkeypatch.setenv("PLAN_FOLLOW_MEMORY_SYNC", "1")
    coordination._reset_memory_cache()
    yield db
    coordination._reset_memory_cache()


def test_roundtrip_against_real_store(temp_memory_db):
    from plan_follow.tools import coordination

    coordination._save_plan_state_to_memory("p1", "T1", "active")
    state = coordination._load_plan_state_from_memory("p1")

    assert state is not None
    assert state["plan_id"] == "p1"
    assert state["task"] == "T1"
    assert state["status"] == "active"
    assert state["session"]


def test_state_update_keeps_one_valid_row(temp_memory_db):
    from fts5_memory.store import Store
    from plan_follow.tools import coordination

    coordination._save_plan_state_to_memory("p1", "T1", "active")
    coordination._save_plan_state_to_memory("p1", "T2", "in_progress")

    state = coordination._load_plan_state_from_memory("p1")
    assert state["task"] == "T2"

    store = Store(db_path=str(temp_memory_db), read_only=True)
    try:
        rows = [
            r for r in store.list_recent(limit=50, scope="plan_follow")
            if str(r.get("origin") or "") == "plan_follow/p1"
        ]
    finally:
        store.close()

    assert len(rows) == 1, "genau eine gueltige Zeile pro Plan"
    assert "task=T2" in rows[0]["content"]


def test_write_refreshes_read_cache(temp_memory_db):
    from plan_follow.tools import coordination

    coordination._save_plan_state_to_memory("p2", "T1", "in_progress")
    assert coordination._memory_recent_state()["status"] == "in_progress"

    coordination._save_plan_state_to_memory("p2", "active", "done")
    assert coordination._memory_recent_state()["status"] == "done"


def test_foreign_scope_entries_are_ignored(temp_memory_db):
    from fts5_memory.store import Store

    store = Store(db_path=str(temp_memory_db))
    try:
        store.add(
            "plan_follow state: plan_id=p3 task=T1 status=active session=x",
            source="manual", origin="fremd/p3", scope="plan_follow",
        )
    finally:
        store.close()

    from plan_follow.tools import coordination

    coordination._reset_memory_cache()
    assert coordination._load_plan_state_from_memory("p3") is None
