"""Tests fuer dashboard/plugin_api.py — Dashboard-Tab (0.8.25)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from plan_follow.dashboard import plugin_api as api


def _due(days: int) -> str:
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _plan(plan_id: str, *, tasks=None, current="t1", goal=None, created="2026-01-01T10:00:00+00:00", **extra) -> dict:
    data = {
        "plan_id": plan_id,
        "goal": goal if goal is not None else f"Ziel {plan_id}",
        "created": created,
        "current_task": current,
        "tasks": tasks if tasks is not None else {
            "t1": {"name": "Erster Task", "status": "in_progress", "files": ["a.py"],
                   "verify": "pytest", "depends_on": [], "review_profile": "none"},
            "t2": {"name": "Zweiter Task", "status": "pending", "files": [], "verify": "",
                   "depends_on": ["t1"], "review_profile": "full", "acceptance": ["ok"]},
        },
    }
    data.update(extra)
    return data


@pytest.fixture
def env(tmp_path, monkeypatch):
    plans = tmp_path / "plans"
    archive = plans / "archived"
    shared = tmp_path / "shared"
    roadmaps = tmp_path / "roadmaps"
    plans.mkdir()
    archive.mkdir()
    shared.mkdir()
    roadmaps.mkdir()
    monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(plans))
    monkeypatch.setenv("PLAN_FOLLOW_ARCHIVE_DIR", str(archive))
    monkeypatch.setenv("PLAN_FOLLOW_SHARED_DIR", str(shared))
    monkeypatch.setenv("PLAN_FOLLOW_ROADMAPS_DIR", str(roadmaps))
    monkeypatch.setattr(api, "_stage_info", lambda pid, tid: None)
    api._CACHE.clear()
    return {"plans": plans, "archive": archive, "shared": shared, "roadmaps": roadmaps}


def _fill(env) -> None:
    _write(env["plans"] / "p-open.json", _plan(
        "p-open", goal="Offener Plan", current="t1",
        tasks={
            "t1": {"name": "Laeuft", "status": "in_progress", "due": _due(-2), "files": ["x.py"],
                   "verify": "pytest x", "depends_on": [], "review_profile": "full"},
            "t2": {"name": "Wartet", "status": "pending", "due": _due(3), "depends_on": ["t1"],
                   "review_profile": "none", "acceptance": ["ok"]},
            "t3": {"name": "Fertig", "status": "completed", "completed_at": "2026-01-02T00:00:00+00:00"},
        },
        parallel_groups={"g1": {"tasks": ["t1", "t2"]}},
        repo="/repo/a",
    ))
    _write(env["plans"] / "p-finished-old.json", _plan(
        "p-finished-old", current=None, created="2025-12-01T00:00:00+00:00",
        tasks={
            "t1": {"name": "A", "status": "completed", "completed_at": "2025-12-02T00:00:00+00:00"},
            "t2": {"name": "B", "status": "aborted"},
        },
    ))
    _write(env["plans"] / "p-finished-status.json", _plan(
        "p-finished-status", status="completed", current=None,
        tasks={"t1": {"name": "A", "status": "blocked"}},
    ))
    _write(env["archive"] / "p-arch.json", _plan(
        "p-arch", current=None, tasks={"t1": {"name": "Alt", "status": "completed"}},
    ))
    _write(env["plans"] / "kaputt.json", "{kaputt")
    _write(env["plans"] / "liste.json", [1, 2, 3])
    _write(env["plans"] / ".hidden.json", _plan(".hidden"))
    _write(env["plans"] / "plans_index.json", {"active_plan_id": "p-open"})


# ─── Klassifikation / Scopes ─────────────────────────────────────────────────


def test_load_plans_ignoriert_kaputt_nichtdict_hidden_index(env):
    _fill(env)
    plans = api._load_plans()
    ids = [p["plan_id"] for p in plans]
    assert "p-open" in ids
    assert "kaputt" not in ids and "liste" not in ids
    assert ".hidden" not in ids and "plans_index" not in ids


def test_scope_open_finished_archived_all(env):
    _fill(env)
    open_ = asyncio.run(api.list_plans(limit=50, scope="open"))
    assert [p["plan_id"] for p in open_["plans"]] == ["p-open"]
    assert open_["total"] == 1

    finished = asyncio.run(api.list_plans(limit=50, scope="finished"))
    assert {p["plan_id"] for p in finished["plans"]} == {"p-finished-old", "p-finished-status"}
    assert finished["total"] == 2

    archived = asyncio.run(api.list_plans(limit=50, scope="archived"))
    assert [p["plan_id"] for p in archived["plans"]] == ["p-arch"]
    assert archived["plans"][0]["archived"] is True
    assert archived["plans"][0]["status"] == "archived"

    every = asyncio.run(api.list_plans(limit=50, scope="all"))
    assert {p["plan_id"] for p in every["plans"]} == {"p-open", "p-finished-old", "p-finished-status"}


def test_altplan_ohne_completed_at_gilt_als_umgesetzt(env):
    _fill(env)
    by_id = {p["plan_id"]: p for p in asyncio.run(api.list_plans(limit=50))["plans"]}
    old = by_id["p-finished-old"]
    assert old["status"] == "finished"
    assert old["completed_at"] == ""
    assert old["progress"]["percent"] == 100

    status_plan = by_id["p-finished-status"]
    assert status_plan["status"] == "finished"


def test_offener_plan_mit_unbekanntem_taskstatus_bleibt_offen(env):
    _write(env["plans"] / "p-weird.json", _plan(
        "p-weird", current=None, tasks={"t1": {"name": "X", "status": "weird"}},
    ))
    by_id = {p["plan_id"]: p for p in asyncio.run(api.list_plans(limit=50))["plans"]}
    assert by_id["p-weird"]["status"] == "open"


def test_summary_felder_fortschritt_ueberfaellig(env):
    _fill(env)
    by_id = {p["plan_id"]: p for p in asyncio.run(api.list_plans(limit=50))["plans"]}
    plan = by_id["p-open"]
    assert plan["current_task"] == "t1"
    assert plan["current_task_name"] == "Laeuft"
    assert plan["overdue_count"] == 1
    assert plan["next_due"] == _due(3)
    assert plan["review_open"] == 1
    assert plan["progress"] == {"total": 3, "completed": 1, "aborted": 0, "percent": 33}
    assert plan["status_summary"] == {"in_progress": 1, "pending": 1, "completed": 1}
    assert plan["open_tasks"] == 2
    assert plan["repo"] == "/repo/a"


def test_suche_filtert_goal_id_taskname(env):
    _fill(env)
    by_goal = asyncio.run(api.list_plans(limit=50, q="offener"))
    assert [p["plan_id"] for p in by_goal["plans"]] == ["p-open"]
    by_task = asyncio.run(api.list_plans(limit=50, q="laeuft"))
    assert by_task["total"] == 1
    by_repo = asyncio.run(api.list_plans(limit=50, q="/repo/a"))
    assert by_repo["total"] == 1
    none = asyncio.run(api.list_plans(limit=50, q="gibtsnicht"))
    assert none == {"plans": [], "total": 0}
    arch_only = asyncio.run(api.list_plans(limit=50, q="p-arch", scope="all"))
    assert arch_only["total"] == 0


def test_sortierung_und_pagination(env):
    _fill(env)
    _write(env["plans"] / "p-a.json", _plan(
        "p-a", goal="Aaa", current=None, created="2026-02-01T00:00:00+00:00",
        tasks={"t1": {"name": "A", "status": "completed"}},
    ))
    by_id = asyncio.run(api.list_plans(limit=50, sort="plan_id"))
    ids = [p["plan_id"] for p in by_id["plans"]]
    assert ids == sorted(ids)

    by_progress = asyncio.run(api.list_plans(limit=50, sort="progress"))
    assert by_progress["plans"][0]["plan_id"] in ("p-a", "p-finished-old", "p-finished-status")

    by_created = asyncio.run(api.list_plans(limit=50, sort="created"))
    assert by_created["plans"][0]["plan_id"] == "p-a"

    by_goal = asyncio.run(api.list_plans(limit=50, sort="goal"))
    assert by_goal["plans"][0]["plan_id"] == "p-a"

    page1 = asyncio.run(api.list_plans(limit=1, offset=0, sort="plan_id", scope="finished"))
    page2 = asyncio.run(api.list_plans(limit=1, offset=1, sort="plan_id", scope="finished"))
    assert page1["total"] == 3 and len(page1["plans"]) == 1
    assert len(page2["plans"]) == 1
    assert page1["plans"][0]["plan_id"] != page2["plans"][0]["plan_id"]


def test_ungueltiger_scope_und_sort_400(env):
    with pytest.raises(api.HTTPException) as exc:
        asyncio.run(api.list_plans(limit=10, scope="quatsch"))
    assert exc.value.status_code == 400
    with pytest.raises(api.HTTPException) as exc2:
        asyncio.run(api.list_plans(limit=10, sort="quatsch"))
    assert exc2.value.status_code == 400


def test_cache_invalidierung_bei_aenderung(env):
    path = env["plans"] / "p-cache.json"
    _write(path, _plan("p-cache", goal="Alt", tasks={"t1": {"status": "pending"}}))
    first = asyncio.run(api.list_plans(limit=10))
    assert first["plans"][0]["goal"] == "Alt"
    _write(path, _plan("p-cache", goal="Neu und deutlich laenger", tasks={
        "t1": {"status": "completed", "name": "Neu"},
    }))
    second = asyncio.run(api.list_plans(limit=10))
    assert second["plans"][0]["goal"] == "Neu und deutlich laenger"
    assert second["plans"][0]["status"] == "finished"


# ─── Stats ───────────────────────────────────────────────────────────────────


def test_stats_zaehler(env, monkeypatch):
    _fill(env)
    monkeypatch.setattr(
        api, "_stage_info",
        lambda pid, tid: {"stage": "implement", "status": "active", "stale": True}
        if pid == "p-open" and tid == "t1" else None,
    )
    stats = asyncio.run(api.get_stats())
    assert stats["total_plans"] == 3
    assert stats["active_plans"] == 1
    assert stats["open_plans"] == 1
    assert stats["finished_plans"] == 2
    assert stats["archived_plans"] == 1
    assert stats["completed_tasks"] == 2
    # R19-B4: blocked zaehlt als offen (vorher fehlte blocked im Nenner -> 100% bei offenem Plan)
    assert stats["pending_tasks"] == 3
    assert stats["overdue_tasks"] == 1
    assert stats["stage_stale_tasks"] == 1
    assert stats["completion_rate"] == 40.0


# ─── Detail ──────────────────────────────────────────────────────────────────


def test_detail_liefert_task_felder_und_gruppen(env, monkeypatch):
    _fill(env)
    monkeypatch.setattr(
        api, "_stage_info",
        lambda pid, tid: {"stage": "implement", "gate": "pass", "status": "active", "stale": False}
        if pid == "p-open" and tid == "t1" else None,
    )
    data = asyncio.run(api.get_plan("p-open"))
    assert data["plan_id"] == "p-open"
    assert data["status"] == "open"
    assert data["parallel_groups"] == {"g1": {"tasks": ["t1", "t2"]}}
    by_id = {t["id"]: t for t in data["tasks"]}
    t1 = by_id["t1"]
    assert t1["verify"] == "pytest x"
    assert t1["files"] == ["x.py"]
    assert t1["overdue"] is True
    assert t1["stage"]["stage"] == "implement"
    t2 = by_id["t2"]
    assert t2["depends_on"] == ["t1"]
    assert t2["review_profile"] == "none"
    assert t2["acceptance"] == ["ok"]
    assert t2["stage"] is None
    assert data["task_count"] == 3
    assert data["progress"]["percent"] == 33


def test_detail_akzeptiert_string_tasks_und_kaputte_task_objects(env):
    _write(env["plans"] / "p-malformed.json", {
        "plan_id": "p-malformed", "goal": "G", "created": "2026-01-01",
        "tasks": {"t1": "string", "t2": {"status": "completed"}},
    })
    data = asyncio.run(api.get_plan("p-malformed"))
    assert data["task_count"] == 2
    assert {t["id"] for t in data["tasks"]} == {"t1", "t2"}


def test_detail_archiv_und_fehlerfaelle(env):
    _fill(env)
    archived = asyncio.run(api.get_plan("p-arch"))
    assert archived["archived"] is True
    assert archived["status"] == "archived"
    archived2 = asyncio.run(api.get_plan("p-arch", scope="archived"))
    assert archived2["plan_id"] == "p-arch"

    with pytest.raises(api.HTTPException) as not_found:
        asyncio.run(api.get_plan("gibtsnicht"))
    assert not_found.value.status_code == 404

    for bad in ("../etc/passwd", "a/b", "", ".hidden"):
        with pytest.raises(api.HTTPException) as invalid:
            asyncio.run(api.get_plan(bad))
        assert invalid.value.status_code == 400

    with pytest.raises(api.HTTPException) as bad_scope:
        asyncio.run(api.get_plan("p-open", scope="quatsch"))
    assert bad_scope.value.status_code == 400

    with pytest.raises(api.HTTPException) as broken:
        asyncio.run(api.get_plan("kaputt"))
    assert broken.value.status_code == 500
    assert "/" not in str(broken.value.detail)


# ─── Overview / Panels ───────────────────────────────────────────────────────


def test_overview_panels(env, monkeypatch):
    _fill(env)
    sid = "session-1"
    # R19-B9: Session gilt nur als laufend, wenn sie frisch ist und der pid lebt.
    _write(env["shared"] / "sessions.json", {
        sid: {"plan_id": "p-open", "last_seen": datetime.now(timezone.utc).isoformat(),
              "cwd": "/repo/a", "pid": None},
    })
    _write(env["shared"] / "locks.json", {
        "/repo/a/x.py": {"session_id": sid, "since": "2026-02-01T00:00:00+00:00",
                         "heartbeat": "2026-02-01T00:01:00+00:00"},
    })
    _write(env["roadmaps"] / "r1.yaml",
           "name: r1\ngoal: Roadmap-Ziel\nphases:\n- id: a\n  name: A\n  status: done\n"
           "- id: b\n  name: B\n  status: pending\n")
    _write(env["roadmaps"] / "kaputt.yaml", "das: ist: kein: gueltiges: yaml: [")

    def fake_stage(pid, tid):
        if pid == "p-open" and tid == "t1":
            return {"stage": "implement", "status": "active", "stale": True, "gate": "offen"}
        return None

    monkeypatch.setattr(api, "_stage_info", fake_stage)
    data = asyncio.run(api.overview(limit=50))

    assert data["stats"]["open_plans"] == 1
    assert data["overdue"] and data["overdue"][0]["task_id"] == "t1"
    assert data["due_soon"] and data["due_soon"][0]["task_id"] == "t2"
    assert data["due_soon"][0]["days_left"] == 3
    assert data["stage_hot"]
    assert data["stage_hot"][0]["task_id"] == "t1"
    assert data["sessions"] and data["sessions"][0]["plan_id"] == "p-open"
    assert data["sessions"][0]["plan_status"] == "open"
    assert data["locks"] and data["locks"][0]["session_id"] == sid
    assert data["roadmaps"] and data["roadmaps"][0]["name"] == "r1"
    assert data["roadmaps"][0]["phases_done"] == 1
    assert data["roadmaps"][0]["percent"] == 50
    assert [p["plan_id"] for p in data["open_plans"]] == ["p-open"]
    assert {p["plan_id"] for p in data["finished_plans"]} == {"p-finished-old", "p-finished-status"}
    assert data["generated_at"]


def test_overview_toleriert_kaputte_shared_und_roadmap_dateien(env):
    _write(env["shared"] / "sessions.json", "{kaputt")
    _write(env["shared"] / "locks.json", [1, 2])
    _write(env["roadmaps"] / "x.yaml", "{ kein yaml")
    _write(env["plans"] / "p-eins.json", _plan("p-eins", tasks={"t1": {"status": "pending"}}))
    data = asyncio.run(api.overview(limit=10))
    assert data["sessions"] == []
    assert data["locks"] == []
    assert data["roadmaps"] == []


def test_router_ohne_prefix_und_mit_routen():
    paths = [getattr(route, "path", "") for route in api.router.routes]
    assert api.router.prefix == ""
    for expected in ("/plans", "/plans/{plan_id}", "/stats", "/overview"):
        assert expected in paths
    assert all(not p.startswith("/plan-follow-dashboard") for p in paths)


def test_roadmaps_ohne_yaml_modul_fallback_json(env, monkeypatch):
    _write(env["roadmaps"] / "r2.json", {
        "name": "r2", "goal": "G", "phases": [{"id": "a", "status": "completed"}],
    })
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "yaml":
            raise ImportError("kein yaml")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    roadmaps = api._load_roadmaps()
    assert len(roadmaps) == 1
    assert roadmaps[0]["phases_done"] == 1
