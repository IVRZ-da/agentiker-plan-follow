"""Bug-Hunt R19 Welle 4 — Dashboard/Report/C5-Regressionstests.

B2 parallel_groups-Array-Guard, B3 stage_info-Einmal-Lesen, B4 completion_rate blocked,
B5 Suche ueber Task-Namen, B6 Fortschritts-Label aborted, B7 review_open aborted,
B8 adoption_report Bridge-Wrapper/Dedupe, B9 tote Sessions.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from plan_follow.dashboard import plugin_api as api


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    plans = tmp_path / "plans"
    archive = plans / "archived"
    shared = tmp_path / "shared"
    roadmaps = tmp_path / "roadmaps"
    for d in (plans, archive, shared, roadmaps):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(plans))
    monkeypatch.setenv("PLAN_FOLLOW_ARCHIVE_DIR", str(archive))
    monkeypatch.setenv("PLAN_FOLLOW_SHARED_DIR", str(shared))
    monkeypatch.setenv("PLAN_FOLLOW_ROADMAPS_DIR", str(roadmaps))
    monkeypatch.setattr(api, "_stage_info", lambda pid, tid: None)
    api._CACHE.clear()
    return {"plans": plans, "archive": archive, "shared": shared, "roadmaps": roadmaps}


def test_r19_b2_parallel_groups_array_guard():
    app_js = (Path(__file__).resolve().parent.parent / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert "Array.isArray(g.tasks) ? g.tasks : []" in app_js


def test_r19_b3_overview_stage_info_einmal_je_task(env, monkeypatch):
    _write(env["plans"] / "p1.json", {
        "plan_id": "p1", "goal": "g", "current_task": "t1",
        "tasks": {
            "t1": {"name": "A", "status": "in_progress"},
            "t2": {"name": "B", "status": "pending"},
        },
    })
    calls = []
    monkeypatch.setattr(api, "_stage_info", lambda pid, tid: calls.append(tid) or None)
    out = asyncio.run(api.overview())
    assert isinstance(out, dict)
    assert len(calls) <= 3, calls


def test_r19_b4_completion_rate_mit_blocked(env):
    _write(env["plans"] / "p1.json", {
        "plan_id": "p1", "goal": "g", "current_task": "t2",
        "tasks": {
            "t1": {"name": "A", "status": "completed"},
            "t2": {"name": "B", "status": "blocked"},
        },
    })
    stats = asyncio.run(api.get_stats())
    assert stats["pending_tasks"] == 1
    assert stats["completion_rate"] == 50.0


def test_r19_b5_suche_findet_task_namen(env):
    _write(env["plans"] / "p1.json", {
        "plan_id": "p1", "goal": "g", "current_task": "t1",
        "tasks": {
            "t1": {"name": "Erster Task", "status": "in_progress"},
            "t2": {"name": "Zweiter Task Migration", "status": "pending"},
        },
    })
    out = asyncio.run(api.list_plans(limit=20, offset=0, scope="open", sort="updated", q="migration"))
    assert out["total"] == 1


def test_r19_b6_fortschritt_label_mit_aborted():
    app_js = (Path(__file__).resolve().parent.parent / "dashboard" / "app.js").read_text(encoding="utf-8")
    assert app_js.count("(prog.completed || 0) + (prog.aborted || 0)") >= 2


def test_r19_b7_review_open_ignoriert_aborted(env):
    _write(env["plans"] / "p1.json", {
        "plan_id": "p1", "goal": "g", "current_task": None,
        "tasks": {"t1": {"name": "A", "status": "aborted", "review_profile": "full"}},
    })
    out = asyncio.run(api.list_plans(limit=20, offset=0, scope="all", sort="updated", q=""))
    assert out["plans"][0]["review_open"] == 0


def _load_ar():
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "adoption_report_r19", root / "scripts" / "adoption_report.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_r19_b8_adoption_report_bridge_und_dedupe(tmp_path):
    ar = _load_ar()
    db = tmp_path / "state.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "create table messages (id integer primary key, role text, tool_name text, "
        "content text, timestamp real)"
    )
    now = time.time()
    rows = [
        ("tool", "stage", json.dumps({"ok": True, "op": "gate", "task_id": "t1"}), now),
        ("tool", "stage",
         "[tool_call] calls=[{'name': 'stage', 'arguments': {'op': 'advance', 'plan_id': 'p'}}] "
         "(294 chars result)", now),
        ("tool", "stage",
         "[tool_call] calls=[{'name': 'stage', 'arguments': {'op': 'gate', 'ok': False}}] "
         "(3 chars result)", now),
        ("tool", "stage", "[Duplicate tool output — same content as a more recent call]", now),
        ("tool", "stage", "{kaputt", now),
    ]
    conn.executemany("insert into messages (role, tool_name, content, timestamp) values (?,?,?,?)", rows)
    conn.commit()
    rep = ar.build_report(conn, days=7)
    conn.close()
    assert rep["stage"]["ops"].get("gate") == 2
    assert rep["stage"]["ops"].get("advance") == 1
    assert rep["stage"]["ops"].get("?") == 1
    assert rep["stage"]["errors"].get("gate") == 1


def test_r19_b9_tote_sessions_gefiltert(env):
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    _write(env["shared"] / "sessions.json", {
        "dead-old": {"plan_id": "p1", "last_seen": old, "cwd": "/x", "pid": 999999},
    })
    assert api._load_sessions_map() == {}


def test_r19_c5_intent_hint_skip_plattformen():
    from plan_follow import plan_hooks

    msg = "bitte erstelle einen Plan fuer die Migration"
    assert plan_hooks._plan_intent_hint({"user_message": msg, "platform": "cron"}) is None
    assert plan_hooks._plan_intent_hint({"user_message": msg, "platform": "api_server"}) is None
    cli = plan_hooks._plan_intent_hint({"user_message": msg, "platform": "cli"})
    assert isinstance(cli, str) and "plan_create" in cli
