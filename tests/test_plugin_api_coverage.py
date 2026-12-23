"""Coverage-Tests fuer dashboard/plugin_api.py (0.8.13, c1a)."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest
from fastapi import HTTPException
from plan_follow.dashboard import plugin_api as api

# ─── _get_plans_dir ──────────────────────────────────────────────────────────


def test_get_plans_dir_env_bevorzugt(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(tmp_path))
    assert api._get_plans_dir() == tmp_path


def test_get_plans_dir_plan_core_modul(monkeypatch, tmp_path):
    monkeypatch.delenv("PLAN_FOLLOW_PLANS_DIR", raising=False)
    monkeypatch.setitem(sys.modules, "plan_follow.plan_core",
                        types.SimpleNamespace(PLANS_DIR=tmp_path))
    assert api._get_plans_dir() == tmp_path


def test_get_plans_dir_endung_plan_core_und_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("PLAN_FOLLOW_PLANS_DIR", raising=False)
    for name in [k for k in sys.modules if k.endswith("plan_core")]:
        monkeypatch.setitem(sys.modules, name, None)
    fake_name = "zz_extra_plan_core"
    monkeypatch.setitem(sys.modules, fake_name, types.SimpleNamespace(PLANS_DIR=tmp_path))
    assert api._get_plans_dir() == tmp_path

    monkeypatch.setitem(sys.modules, fake_name, None)
    assert api._get_plans_dir() == Path.home() / ".hermes" / "plans"


# ─── _safe_plan_path ─────────────────────────────────────────────────────────


def test_safe_plan_path_ungueltige_id(tmp_path):
    with pytest.raises(HTTPException) as exc:
        api._safe_plan_path(tmp_path, "../boese")
    assert exc.value.status_code == 400


def test_safe_plan_path_direkt(tmp_path):
    ziel = tmp_path / "good.json"
    ziel.write_text(json.dumps({"plan_id": "good", "tasks": {}}), encoding="utf-8")
    assert api._safe_plan_path(tmp_path, "good") == ziel.resolve()


def test_safe_plan_path_prefix_exakt_eindeutig(tmp_path):
    datei = tmp_path / "abc.extra.json"
    datei.write_text(json.dumps({"plan_id": "abc", "tasks": {}}), encoding="utf-8")
    assert api._safe_plan_path(tmp_path, "abc") == datei.resolve()


def test_safe_plan_path_prefix_falsche_id_404(tmp_path):
    (tmp_path / "abc.extra.json").write_text(
        json.dumps({"plan_id": "abc.extra", "tasks": {}}), encoding="utf-8"
    )
    with pytest.raises(HTTPException) as exc:
        api._safe_plan_path(tmp_path, "abc")
    assert exc.value.status_code == 404


def test_safe_plan_path_prefix_kaputtes_json_404(tmp_path):
    (tmp_path / "bad.x.json").write_text("{kein json", encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        api._safe_plan_path(tmp_path, "bad")
    assert exc.value.status_code == 404


def test_safe_plan_path_symlink_ausserhalb_404(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    (plans / "link.json").symlink_to(outside)
    with pytest.raises(HTTPException) as exc:
        api._safe_plan_path(plans, "link")
    assert exc.value.status_code == 404


# ─── _stage_bridge / _stage_info ─────────────────────────────────────────────


def test_stage_bridge_aus_sys_modules(monkeypatch):
    fake = object()
    monkeypatch.setitem(sys.modules, "plan_follow.plan_stage_bridge", fake)
    assert api._stage_bridge() is fake


def test_stage_bridge_import_fehler_und_exception(monkeypatch):
    for name in ("plan_follow.plan_stage_bridge", "plan_stage_bridge"):
        monkeypatch.setitem(sys.modules, name, None)
    import importlib

    def boom_import(name):
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", boom_import)
    assert api._stage_bridge() is None

    def boom_other(name):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(importlib, "import_module", boom_other)
    assert api._stage_bridge() is None


def test_stage_info_fehlende_bridge(monkeypatch):
    monkeypatch.setattr(api, "_stage_bridge", lambda: None)
    assert api._stage_info("p", "t") is None


def test_stage_info_bridge_fehler_und_semantisch_kaputt(monkeypatch):
    class FakeBridge:
        StageBridgeError = ValueError

        def __init__(self, state):
            self._state = state

        def read_stage_state(self, plan_id, task_id):
            if isinstance(self._state, Exception):
                raise self._state
            return self._state

        def stage_summary(self, state):
            return {"x": 1}

    bridge = FakeBridge(ValueError("zu"))
    monkeypatch.setattr(api, "_stage_bridge", lambda: bridge)
    assert api._stage_info("p", "t") is None

    bridge._state = {}
    assert api._stage_info("p", "t") is None

    bridge._state = {"gates": ["kaputt"]}
    assert api._stage_info("p", "t") is None


# ─── _load_plans / Endpunkte ─────────────────────────────────────────────────


def test_load_plans_fehlendes_verzeichnis(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "_get_plans_dir", lambda: tmp_path / "fehlt")
    assert api._load_plans() == []


def test_load_plans_ueberspringt_index_kaputte_und_archiv(monkeypatch, tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "plans_index.json").write_text("{}", encoding="utf-8")
    (plans / "bad.json").write_text("{kaputt", encoding="utf-8")
    (plans / "good.json").write_text(json.dumps({
        "plan_id": "good", "goal": "G", "created": "2026-01-01", "current_task": "t1",
        "tasks": {"t1": {"status": "pending"}, "t2": {"status": "completed"}},
    }), encoding="utf-8")
    monkeypatch.setattr(api, "_get_plans_dir", lambda: plans)
    monkeypatch.setattr(api, "_stage_info", lambda pid, tid: {"stale": tid == "t1"})

    result = api._load_plans()
    assert [p["plan_id"] for p in result] == ["good"]
    assert result[0]["stage_stale"] == 1
    assert result[0]["stage_current"] == {"stale": True}
    assert result[0]["status_summary"] == {"pending": 1, "completed": 1}

    arch = tmp_path / "archived"
    arch.mkdir()
    (arch / "alt.json").write_text(json.dumps({"plan_id": "alt", "tasks": {}}), encoding="utf-8")
    monkeypatch.setattr(api, "_get_plans_dir", lambda: arch)
    assert api._load_plans() == []


def test_endpunkte_list_plans_und_stats(monkeypatch):
    plans = [
        {"plan_id": "a", "current_task": "t1", "stage_stale": 2,
         "status_summary": {"completed": 3, "pending": 2, "in_progress": 1}},
        {"plan_id": "b", "current_task": None, "stage_stale": 0,
         "status_summary": {"completed": 0}},
    ]
    monkeypatch.setattr(api, "_load_plans", lambda: plans)
    listed = asyncio.run(api.list_plans(limit=1))
    assert listed == {"plans": plans[:1], "total": 2}
    stats = asyncio.run(api.get_stats())
    assert stats["total_plans"] == 2 and stats["active_plans"] == 1
    assert stats["completed_tasks"] == 3 and stats["pending_tasks"] == 3
    assert stats["stage_stale_tasks"] == 2
    assert stats["completion_rate"] == 50.0
