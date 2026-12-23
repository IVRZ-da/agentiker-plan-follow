"""Tests fuer die Mini-Ops plan_search / plan_diff / plan_export (0.6.15)."""

from __future__ import annotations

import json

import pytest
from plan_follow.tools import mini_ops


def _plan(pid="p1", goal="Build search", tasks=None, current="t1"):
    if tasks is None:
        tasks = {
            "t1": {
                "name": "Task eins",
                "status": "completed",
                "files": ["a.py"],
                "verify": "pytest -q",
            },
            "t2": {
                "name": "Zweiter Task",
                "status": "pending",
                "kind": "feature",
                "review_profile": "unit-test",
                "depends_on": ["t1"],
                "files": ["b.py"],
            },
        }
    return {
        "plan_id": pid,
        "goal": goal,
        "created": "2026-12-21T09:00:00Z",
        "current_task": current,
        "tasks": tasks,
    }


@pytest.fixture
def fake_plans(monkeypatch):
    plans = {"p1": _plan(), "p2": _plan("p2", goal="Zweiter Plan", current=None)}

    def _list(include_archived=False):
        entries = [{"plan_id": pid} for pid in plans]
        if include_archived:
            entries.append({"plan_id": "p-arch"})
        return entries

    monkeypatch.setattr(mini_ops, "list_plans", _list)
    monkeypatch.setattr(mini_ops, "_load_plan", lambda pid: plans.get(pid))
    return plans


@pytest.fixture
def snap_env(monkeypatch, tmp_path):
    path = tmp_path / "snap" / ".diff_snapshot.json"
    monkeypatch.setenv("PLAN_FOLLOW_DIFF_SNAPSHOT", str(path))
    return path


# ─── plan_search ─────────────────────────────────────────────────────────────


def test_search_findet_goal_und_taskfelder(fake_plans):
    res = mini_ops.search_plans("build search")
    assert res["total"] == 1
    assert res["matches"][0]["field"] == "goal"
    assert res["matches"][0]["plan_id"] == "p1"

    res = mini_ops.search_plans("pytest")
    assert any(m["field"] == "verify" and m["task_id"] == "t1" for m in res["matches"])

    res = mini_ops.search_plans("zweiter task")
    assert any(m["field"] == "name" and m["task_id"] == "t2" for m in res["matches"])

    res = mini_ops.search_plans("b.py")
    assert any(m["field"] == "files" for m in res["matches"])


def test_search_limit_und_truncated(fake_plans):
    res = mini_ops.search_plans("t", limit=2)
    assert res["shown"] == 2
    assert res["truncated"] is True
    assert res["total"] > 2


def test_search_plan_id_filter(fake_plans):
    res = mini_ops.search_plans("pytest", plan_id="p2")
    assert res["total"] == 1
    assert all(m["plan_id"] == "p2" for m in res["matches"])


def test_search_include_archived_laedt_aus_dem_archiv(monkeypatch, tmp_path, fake_plans):
    arch = tmp_path / "archived"
    arch.mkdir()
    (arch / "p-arch.json").write_text(
        json.dumps(_plan("p-arch", goal="Archived Needle")), encoding="utf-8"
    )
    monkeypatch.setattr(mini_ops, "resolve_archive_dir", lambda: arch)

    ohne = mini_ops.search_plans("Archived Needle")
    assert ohne["total"] == 0
    mit = mini_ops.search_plans("Archived Needle", include_archived=True)
    assert mit["total"] == 1
    assert mit["matches"][0]["plan_id"] == "p-arch"
    # explizite plan_id findet archivierten Plan ebenso
    direkt = mini_ops.plan_search_tool({"query": "needle", "plan_id": "p-arch"})
    assert "not found" not in direkt


def test_search_findet_kind_review_profile_und_task_id(fake_plans):
    res = mini_ops.search_plans("feature")
    assert any(m["field"] == "kind" and m["task_id"] == "t2" for m in res["matches"])
    res = mini_ops.search_plans("unit-test")
    assert any(m["field"] == "review_profile" for m in res["matches"])
    res = mini_ops.search_plans("t2")
    assert any(m["field"] == "task_id" and m["task_id"] == "t2" for m in res["matches"])


def test_search_plans_leere_query_kein_treffer(fake_plans):
    assert mini_ops.search_plans("   ")["total"] == 0


def test_search_tool_requires_query():
    out = mini_ops.plan_search_tool({"query": "  "})
    assert "query is required" in out


def test_search_tool_unknown_plan(fake_plans):
    out = mini_ops.plan_search_tool({"query": "x", "plan_id": "gibtsnicht"})
    assert "not found" in out


def test_search_tool_ok(fake_plans):
    out = mini_ops.plan_search_tool({"query": "pytest"})
    assert "total" in out


# ─── Snapshot + plan_diff ────────────────────────────────────────────────────


def test_snapshot_path_env(snap_env):
    assert mini_ops.snapshot_path() == snap_env


def test_write_and_load_snapshot_roundtrip(fake_plans, snap_env):
    path = mini_ops.write_diff_snapshot()
    assert path == snap_env and snap_env.is_file()
    snap = mini_ops.load_diff_snapshot()
    assert snap["version"] == mini_ops.SNAPSHOT_VERSION
    assert snap["saved_at"]
    assert snap["plans"]["p1"]["tasks"] == {"t1": "completed", "t2": "pending"}
    assert snap["plans"]["p1"]["current_task"] == "t1"


def test_load_snapshot_missing_und_kaputt(snap_env):
    assert mini_ops.load_diff_snapshot() is None
    snap_env.parent.mkdir(parents=True, exist_ok=True)
    snap_env.write_text("{kaputt", encoding="utf-8")
    assert mini_ops.load_diff_snapshot() is None
    snap_env.write_text(json.dumps(["liste"]), encoding="utf-8")
    assert mini_ops.load_diff_snapshot() is None


def test_compute_diff_erkennt_plaene_tasks_status_und_current(fake_plans):
    alt = mini_ops.current_plan_snapshot()
    neu = json.loads(json.dumps(alt))
    neu["plans"]["p1"]["tasks"]["t2"] = "in_progress"
    neu["plans"]["p1"]["current_task"] = "t2"
    neu["plans"]["p1"]["tasks"]["t3"] = "pending"
    del neu["plans"]["p1"]["tasks"]["t1"]
    neu["plans"]["p9"] = {"current_task": None, "tasks": {}}
    neu["plans"].pop("p2")

    diff = mini_ops.compute_diff(alt, neu)
    assert diff["changed"] is True
    assert diff["added_plans"] == ["p9"]
    assert diff["removed_plans"] == ["p2"]
    p1 = next(p for p in diff["plans"] if p["plan_id"] == "p1")
    assert p1["added_tasks"] == ["t3"]
    assert p1["removed_tasks"] == ["t1"]
    assert {"task_id": "t2", "from": "pending", "to": "in_progress"} in p1["changed_tasks"]
    assert p1["current_task"] == ["t1", "t2"]


def test_compute_diff_ohne_aenderung(fake_plans):
    alt = mini_ops.current_plan_snapshot()
    diff = mini_ops.compute_diff(alt, alt)
    assert diff["changed"] is False


def test_plan_diff_tool_ohne_snapshot(snap_env):
    out = mini_ops.plan_diff_tool({})
    assert "fehlt" in out


def test_plan_diff_tool_zeigt_aenderung(fake_plans, snap_env):
    mini_ops.write_diff_snapshot()
    fake_plans["p1"]["tasks"]["t2"]["status"] = "in_progress"
    out = mini_ops.plan_diff_tool({})
    assert "in_progress" in out
    out2 = mini_ops.plan_diff_tool({"plan_id": "p2"})
    assert "in_progress" not in out2  # Aenderung von p1 herausgefiltert
    assert "p2" in out2
    assert "not found" in mini_ops.plan_diff_tool({"plan_id": "gibtsnicht"})


def test_load_snapshot_falsche_version_abgelehnt(snap_env):
    snap_env.parent.mkdir(parents=True, exist_ok=True)
    snap_env.write_text(
        json.dumps({"version": 99, "saved_at": "x", "plans": {}}), encoding="utf-8"
    )
    assert mini_ops.load_diff_snapshot() is None


def test_write_snapshot_raeumt_tmp_bei_fehler(monkeypatch, fake_plans, snap_env):
    def _boom(a, b):
        raise OSError("replace failed")

    monkeypatch.setattr(mini_ops.os, "replace", _boom)
    assert mini_ops.write_diff_snapshot() is None
    assert list(snap_env.parent.glob("*.tmp-*")) == []
    assert not snap_env.exists()


# ─── plan_export ─────────────────────────────────────────────────────────────


def test_render_plan_markdown_enthaelt_felder(fake_plans):
    md = mini_ops.render_plan_markdown(fake_plans["p1"])
    assert md.startswith("# Plan p1")
    assert "**Goal:** Build search" in md
    assert "1/2 completed" in md
    assert "### t1 — Task eins" in md
    assert "### t2 — Zweiter Task" in md
    assert "- **Status:** pending" in md
    assert "- **kind:** feature" in md
    assert "- **review_profile:** unit-test" in md
    assert "- **depends_on:** t1" in md
    assert "- **files:** b.py" in md
    assert "- **verify:** `pytest -q`" in md


def test_plan_export_tool_aktiver_plan(monkeypatch, fake_plans):
    monkeypatch.setattr(mini_ops, "_get_active_plan", lambda: fake_plans["p1"])
    out = mini_ops.plan_export_tool({})
    assert "# Plan p1" in out


def test_plan_export_tool_plan_id_und_datei(tmp_path, fake_plans):
    ziel = tmp_path / "export" / "plan.md"
    out = mini_ops.plan_export_tool({"plan_id": "p2", "output": str(ziel)})
    assert ziel.is_file()
    assert "# Plan p2" in ziel.read_text(encoding="utf-8")
    assert str(ziel) in out


def test_plan_export_tool_unbekannter_plan(fake_plans):
    assert "not found" in mini_ops.plan_export_tool({"plan_id": "gibtsnicht"})


def test_plan_export_tool_ohne_aktiven_plan(monkeypatch):
    monkeypatch.setattr(mini_ops, "_get_active_plan", lambda: None)
    assert "no active plan" in mini_ops.plan_export_tool({})


def test_plan_export_tool_schreibfehler(tmp_path, fake_plans):
    # Verzeichnis als Datei-Ziel -> OSError -> fmt_err
    out = mini_ops.plan_export_tool({"plan_id": "p1", "output": str(tmp_path)})
    assert "cannot write" in out


# ─── Registrierung + Hook ────────────────────────────────────────────────────


def test_mini_ops_sind_registriert():
    from plan_follow import PLAN_TOOLS
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS
    from plan_follow.tools.schemas import PER_TOOL_SCHEMAS

    namen = {name for name, _h in PLAN_TOOLS}
    for name in ("plan_search", "plan_admin"):
        assert name in namen
        assert name in PER_TOOL_SCHEMAS and name in TOOL_DESCRIPTIONS
    for name in ("plan_diff", "plan_export", "plan_template"):
        assert name not in namen
        assert name not in PER_TOOL_SCHEMAS and name not in TOOL_DESCRIPTIONS
    assert len(PLAN_TOOLS) == 26  # 0.8.3: -plan_suggest; 0.8.4: -plan_todo; 0.8.5: 3→1 plan_admin; 0.8.12: -plan_verify; +1 stage = 27


def test_session_finalize_schreibt_snapshot(monkeypatch, tmp_path):
    from plan_follow import plan_hooks

    ziel = tmp_path / "finalize_snap.json"
    monkeypatch.setenv("PLAN_FOLLOW_DIFF_SNAPSHOT", str(ziel))
    plan_hooks.on_session_finalize(session_id="mini-ops-test")
    assert ziel.is_file()
