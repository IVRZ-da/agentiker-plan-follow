"""Integrationstest gegen den ECHTEN fts5-Store (laeuft automatisch, wenn installiert).

Die übrige Suite ersetzt ``fts5_memory`` durch Fakes. Damit bliebe ein API-Drift
unsichtbar (z. B. ``list_recent`` ohne ``scope=``-Keyword). ``tests/conftest.py``
haengt ``~/.hermes/plugins`` an ``sys.path``; ist ``fts5_memory`` dort vorhanden,
laufen diese Tests mit (4 Tests statt Skip), sonst werden sie uebersprungen.
Die DB wird per ``PLAN_FOLLOW_MEMORY_DB`` in ``tmp_path`` umgebogen — die
Produktions-DB wird nie angefasst.
"""
from __future__ import annotations

import pytest

pytest.importorskip(
    "fts5_memory.store",
    reason="installiertes fts5_memory fehlt (~/.hermes/plugins)",
)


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
