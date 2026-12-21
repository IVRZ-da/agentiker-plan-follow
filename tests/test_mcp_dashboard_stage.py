"""MCP-Server + Dashboard-API auf 0.6.x: Stage-Felder, stage_status, Schema-Budget (0.6.11)."""

from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import pytest
from plan_follow import mcp_server as mcp
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge

TOKEN_BUDGET_CHARS = 1500


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    plans = tmp_path / "plans"
    plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", plans)
    monkeypatch.setenv("PLAN_FOLLOW_PLANS_DIR", str(plans))
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    return plans


def _plan(plans: Path, plan_id: str = "p-1", current_task: str = "t1") -> dict:
    plan = {
        "plan_id": plan_id,
        "goal": "Testplan",
        "created": "2026-12-21T00:00:00Z",
        "current_task": current_task,
        "tasks": {
            "t1": {
                "id": "t1", "name": "T1", "status": "in_progress", "files": ["a.py"],
                "verify": "pytest -q", "kind": "feature", "review_profile": "none",
            },
            "t2": {
                "id": "t2", "name": "T2", "status": "pending", "files": ["b.py"],
                "verify": "pytest -q", "kind": "feature", "review_profile": "none",
            },
        },
        "parallel_groups": {},
    }
    (plans / f"{plan_id}.json").write_text(json.dumps(plan), encoding="utf-8")
    return plan


def _stage_state(plan_id: str = "p-1", task_id: str = "t1", **kw) -> dict:
    state = bridge.build_initial_state(
        plan_id, task_id, grade="M", goal="G", files=["a.py"], verify="pytest -q", **kw
    )
    bridge.save_stage_state(state)
    return state


# ─── Tool-Liste / Schema ──────────────────────────────────────────────────────


def test_tool_liste_enthaelt_stage_status():
    names = [t["name"] for t in mcp.tool_definitions()]
    assert names == [
        "list_plans", "get_plan", "get_active_plan", "stage_status",
        "create_plan_from_mcp", "set_plan_status",
    ]
    assert "stage_status" in mcp._TOOL_HANDLERS


def test_stage_status_schema():
    tool = next(t for t in mcp.tool_definitions() if t["name"] == "stage_status")
    props = tool["inputSchema"]["properties"]
    assert props["plan_id"]["type"] == "string"
    assert props["task_id"]["type"] == "string"
    assert "required" not in tool["inputSchema"]


def test_tool_definitions_unter_token_budget():
    size = sum(len(json.dumps(t, ensure_ascii=False)) for t in mcp.tool_definitions())
    assert size <= TOKEN_BUDGET_CHARS, f"Tool-Definitionen {size} Zeichen > {TOKEN_BUDGET_CHARS}"


def test_tools_list_protokoll_hat_stage_status():
    resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [t["name"] for t in resp["result"]["tools"]]
    assert "stage_status" in names


# ─── MCP: get_plan / get_active_plan ──────────────────────────────────────────


def test_get_plan_liefert_stage_des_current_task(_isolate):
    _plan(_isolate)
    _stage_state()
    out = json.loads(mcp.get_plan("p-1"))
    stage = out["plan"]["stage"]
    assert stage["task_id"] == "t1"
    assert stage["stage"] == "understand"
    assert stage["gate"] == "offen"
    assert stage["stale"] is False
    assert isinstance(stage["gates"], dict)
    assert stage["next"] == "gate"


def test_get_plan_ohne_stage_state_liefert_null(_isolate):
    _plan(_isolate)
    out = json.loads(mcp.get_plan("p-1"))
    assert out["plan"]["stage"] is None


def test_get_plan_ohne_current_task_liefert_null(_isolate):
    _plan(_isolate, current_task=None)
    out = json.loads(mcp.get_plan("p-1"))
    assert out["plan"]["stage"] is None


def test_get_active_plan_liefert_stage(_isolate, monkeypatch):
    plan = _plan(_isolate)
    _stage_state()
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda *a, **k: plan)
    monkeypatch.setattr(plan_core, "get_current_task", lambda *a, **k: {"id": "t1"})
    out = json.loads(mcp.get_active_plan())
    assert out["plan"]["stage"]["task_id"] == "t1"
    assert out["plan"]["stage"]["status"] == "active"


# ─── MCP: stage_status ────────────────────────────────────────────────────────


def test_stage_status_alle_tasks_mit_state(_isolate):
    _plan(_isolate)
    _stage_state("p-1", "t1")
    out = json.loads(mcp.stage_status("p-1"))
    assert out["success"] is True
    assert list(out["stage"].keys()) == ["t1"]
    assert out["stage"]["t1"]["stage"] == "understand"


def test_stage_status_ein_task(_isolate):
    _plan(_isolate)
    _stage_state("p-1", "t1")
    _stage_state("p-1", "t2")
    out = json.loads(mcp.stage_status("p-1", "t2"))
    assert list(out["stage"].keys()) == ["t2"]


def test_stage_status_stale_flag(_isolate):
    _plan(_isolate)
    state = _stage_state("p-1", "t1")
    state["stale"] = True
    bridge.save_stage_state(state)
    out = json.loads(mcp.stage_status("p-1", "t1"))
    assert out["stage"]["t1"]["stale"] is True


def test_stage_status_unbekannter_task(_isolate):
    _plan(_isolate)
    out = json.loads(mcp.stage_status("p-1", "nope"))
    assert out["success"] is False
    assert "not found" in out["error"]


def test_stage_status_unbekannter_plan(_isolate):
    out = json.loads(mcp.stage_status("gibts-nicht"))
    assert out["success"] is False
    assert "not found" in out["error"]


def test_stage_status_ohne_plan_id_nutzt_aktiven_plan(_isolate, monkeypatch):
    plan = _plan(_isolate)
    _stage_state()
    monkeypatch.setattr(plan_core, "_get_active_plan", lambda *a, **k: plan)
    out = json.loads(mcp.stage_status())
    assert out["plan_id"] == "p-1"
    assert "t1" in out["stage"]


def test_stage_status_exception_wird_json_error(_isolate, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(plan_core, "_load_plan", boom)
    out = json.loads(mcp.stage_status("p-1"))
    assert out == {"success": False, "error": "kaputt"}


def test_stage_status_dispatched_ueber_protokoll(_isolate):
    _plan(_isolate)
    _stage_state()
    resp = mcp.handle_request({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "stage_status", "arguments": {"plan_id": "p-1"}},
    })
    content = json.loads(resp["result"]["content"][0]["text"])
    assert content["success"] is True


# ─── Dashboard-API ────────────────────────────────────────────────────────────


def test_dashboard_get_plan_liefert_stage_je_task(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    _stage_state("p-1", "t1")
    data = asyncio.run(plugin_api.get_plan("p-1"))
    by_id = {t["id"]: t for t in data["tasks"]}
    assert by_id["t1"]["stage"]["stage"] == "understand"
    assert by_id["t1"]["stage"]["gate"] == "offen"
    assert by_id["t2"]["stage"] is None


def test_dashboard_load_plans_zaehlt_stale(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    state = _stage_state("p-1", "t1")
    state["stale"] = True
    bridge.save_stage_state(state)
    plans = plugin_api._load_plans()
    assert plans[0]["stage_stale"] == 1
    assert plans[0]["stage_current"]["stale"] is True


def test_dashboard_stats_liefert_stage_stale_tasks(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    state = _stage_state("p-1", "t1")
    state["stale"] = True
    bridge.save_stage_state(state)
    stats = asyncio.run(plugin_api.get_stats())
    assert stats["stage_stale_tasks"] == 1


def test_dashboard_stats_ohne_stage_state(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    stats = asyncio.run(plugin_api.get_stats())
    assert stats["stage_stale_tasks"] == 0


def test_gates_status_und_next_advance(_isolate):
    _plan(_isolate)
    state = _stage_state()
    state["gates"]["understand"] = {"status": "pass", "at": "2026-12-21T00:00:00Z"}
    bridge.save_stage_state(state)
    out = json.loads(mcp.stage_status("p-1", "t1"))["stage"]["t1"]
    assert out["gates"]["understand"] == "pass"
    assert out["gate"] == "pass"
    assert out["next"] == "advance"


def test_kaputter_stage_state_ergibt_errors(_isolate):
    _plan(_isolate)
    path = bridge.stage_state_path("p-1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{kaputt", encoding="utf-8")
    out = json.loads(mcp.stage_status("p-1"))
    assert out["success"] is True
    assert "t1" not in out["stage"]
    assert "t1" in out["errors"]


def test_kaputter_stage_state_get_plan_bleibt_null(_isolate):
    _plan(_isolate)
    path = bridge.stage_state_path("p-1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{kaputt", encoding="utf-8")
    out = json.loads(mcp.get_plan("p-1"))
    assert out["success"] is True
    assert out["plan"]["stage"] is None


def test_kaputter_stage_state_dashboard_bleibt_stabil(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    path = bridge.stage_state_path("p-1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{kaputt", encoding="utf-8")
    plans = plugin_api._load_plans()
    assert plans[0]["stage_stale"] == 0
    assert plans[0]["stage_current"] is None


def test_dashboard_stage_bridge_import_fallback(monkeypatch):
    import importlib
    import sys

    from plan_follow.dashboard import plugin_api

    for name in ("plan_follow.plan_stage_bridge", "plan_stage_bridge"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    versuche = []
    dummy = types.SimpleNamespace(read_stage_state=lambda *a: None)

    def fake(name, *a, **k):
        versuche.append(name)
        if name == "plan_follow.plan_stage_bridge":
            raise ImportError("kein Paket")
        return dummy

    monkeypatch.setattr(importlib, "import_module", fake)
    mod = plugin_api._stage_bridge()
    assert versuche == ["plan_follow.plan_stage_bridge", "plan_stage_bridge"]
    assert mod is dummy


def test_semantisch_kaputter_state_gates_liste(_isolate):
    _plan(_isolate)
    state = _stage_state()
    state["gates"] = ["kaputt"]
    path = bridge.stage_state_path("p-1", "t1")
    path.write_text(json.dumps(state), encoding="utf-8")

    out = json.loads(mcp.stage_status("p-1"))
    assert out["success"] is True
    assert "t1" in out["errors"]
    assert "t1" not in out["stage"]


def test_nicht_utf8_state_ergibt_errors(_isolate):
    _plan(_isolate)
    path = bridge.stage_state_path("p-1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe kaputt")

    out = json.loads(mcp.stage_status("p-1"))
    assert out["success"] is True
    assert "t1" in out["errors"]


def test_kaputter_state_dashboard_wirft_nicht(_isolate):
    from plan_follow.dashboard import plugin_api

    _plan(_isolate)
    state = _stage_state()
    state["gates"] = ["kaputt"]
    path = bridge.stage_state_path("p-1", "t1")
    path.write_text(json.dumps(state), encoding="utf-8")

    plans = plugin_api._load_plans()
    assert plans[0]["stage_current"] is None
    assert plans[0]["stage_stale"] == 0
