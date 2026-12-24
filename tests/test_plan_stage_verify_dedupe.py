"""Verify-Dedupe (p2c): plan_complete(auto_verify=true) nutzt fuer Tasks mit
Stage-State das Stage-Gate — der verify-Command laeuft genau einmal."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage.gates import tree_fingerprint
from plan_follow.plan_tools import plan_complete_tool, plan_create_tool


def _parse(output: str) -> dict:
    text = output.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


@pytest.fixture
def temp_plans(monkeypatch, tmp_path):
    test_plans = tmp_path / "plans_verify_dedupe"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    plan_core._reset_cache()
    yield test_plans


@pytest.fixture
def stage_dir(tmp_path, monkeypatch):
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


CODE_TASK = {"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"}
DOCS_TASK = {"id": "D1", "name": "Doku", "kind": "docs", "verify": "test -f docs/a.md"}


def _create(plan_id: str, tasks: list) -> dict:
    out = _parse(plan_create_tool({
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": tasks,
        "repo": str(plan_core.PLANS_DIR),
    }))
    assert out["status"] in ("created", "warning"), out
    return out


def _set_state(plan_id: str, task_id: str, **fields) -> None:
    state = bridge.read_stage_state(plan_id, task_id)
    assert state is not None
    state.update(fields)
    bridge.save_stage_state(state)


def _complete(task_id: str, **extra) -> dict:
    args = {"task_id": task_id, "skip_review": True}
    args.update(extra)
    return _parse(plan_complete_tool(args))


def _boom(*args, **kwargs):
    raise AssertionError("plan_core.auto_verify_task darf hier nicht laufen")


# ─── Done-State: frischer Gate-Eintrag wird wiederverwendet ──────────────────


def test_done_state_nutzt_frischen_verify_gate_ohne_zweiten_lauf(temp_plans, stage_dir, monkeypatch):
    _create("p-dedup", [CODE_TASK])
    fp = tree_fingerprint("", [], [], None)
    state = bridge.read_stage_state("p-dedup", "T1")
    last = state["stages"][-1]
    _set_state(
        "p-dedup", "T1", status="done", stage=last,
        gates={
            "verify": {"status": "pass", "fingerprint": fp,
                       "evidence": {"cmd": "test -f a.py", "exit": 0,
                                    "stdout_tail": "verify ok"}},
            last: {"status": "pass"},
        },
    )
    monkeypatch.setattr(plan_core, "auto_verify_task", _boom)

    out = _complete("T1", auto_verify=True)
    assert out.get("status") == "completed", out
    result = out["auto_verify"]
    assert result["status"] == "passed"
    assert result["source"] == "stage_gate" and result["deduped"] is True
    assert result["exit_code"] == 0
    assert plan_core._load_plan("p-dedup")["tasks"]["T1"]["status"] == "completed"


def test_done_state_mit_veraltetem_gate_faellt_auf_auto_verify_zurueck(temp_plans, stage_dir, monkeypatch):
    _create("p-stale", [CODE_TASK])
    state = bridge.read_stage_state("p-stale", "T1")
    last = state["stages"][-1]
    _set_state(
        "p-stale", "T1", status="done", stage=last,
        gates={
            "verify": {"status": "pass", "fingerprint": "deadbeef0000",
                       "evidence": {"exit": 0}},
            last: {"status": "pass"},
        },
    )
    calls: list = []

    def fake_verify(cmd, timeout=None, cwd=None):
        calls.append((cmd, cwd))
        return {"status": "passed", "exit_code": 0, "stdout": "frisch", "stderr": ""}

    monkeypatch.setattr(plan_core, "auto_verify_task", fake_verify)
    out = _complete("T1", auto_verify=True)
    assert out.get("status") == "completed", out
    assert len(calls) == 1
    assert out["auto_verify"].get("source") != "stage_gate"
    assert out["auto_verify"]["stdout"] == "frisch"


# ─── Aktiver verify-State: Gate laeuft genau einmal ──────────────────────────


def test_aktiver_verify_state_faehrt_gate_genau_einmal(temp_plans, stage_dir, monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("print('a')\n", encoding="utf-8")
    _create("p-run", [{**CODE_TASK, "verify": "printf 'run\\n' >> runs.txt"}])
    _set_state(
        "p-run", "T1", grade="S", stages=["implement", "verify"], stage="verify",
        status="active", repo=str(repo), files=["a.py"], base_head=None,
        verify="printf 'run\\n' >> runs.txt",
    )
    monkeypatch.setattr(plan_core, "auto_verify_task", _boom)

    out = _complete("T1", auto_verify=True)
    assert out.get("status") == "completed", out
    result = out["auto_verify"]
    assert result["status"] == "passed" and result["exit_code"] == 0
    assert result["source"] == "stage_gate" and result["deduped"] is True
    runs = (repo / "runs.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(runs) == 1, runs
    state = bridge.read_stage_state("p-run", "T1")
    assert state["status"] == "done"


def test_aktiver_verify_state_rot_blockiert_mit_verify_fehler(temp_plans, stage_dir, monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _create("p-red", [{**CODE_TASK, "verify": "exit 3"}])
    _set_state(
        "p-red", "T1", grade="S", stages=["implement", "verify"], stage="verify",
        status="active", repo=str(repo), files=["a.py"], base_head=None,
        verify="exit 3",
    )
    monkeypatch.setattr(plan_core, "auto_verify_task", _boom)

    out = _complete("T1", auto_verify=True)
    assert out["status"] == "error", out
    assert "Auto-verify failed (Stage-Gate)" in out["error"]
    assert "exit_code: 3" in out["error"]
    assert plan_core._load_plan("p-red")["tasks"]["T1"]["status"] != "completed"
    state = bridge.read_stage_state("p-red", "T1")
    assert state["gates"]["verify"]["status"] == "fail"


def test_aktiver_verify_state_mit_frischem_gate_nutzt_cache_und_advance(
    temp_plans, stage_dir, monkeypatch, tmp_path
):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("print('a')\n", encoding="utf-8")
    _create("p-cached", [{**CODE_TASK, "verify": "printf 'run\\n' >> runs.txt"}])
    fp = tree_fingerprint(str(repo), ["a.py"], [], None)
    _set_state(
        "p-cached", "T1", grade="S", stages=["implement", "verify"], stage="verify",
        status="active", repo=str(repo), files=["a.py"], base_head=None,
        verify="printf 'run\\n' >> runs.txt",
        gates={"verify": {"status": "pass", "fingerprint": fp,
                          "evidence": {"cmd": "printf 'run\\n' >> runs.txt", "exit": 0,
                                       "stdout_tail": "cached ok"}}},
    )
    monkeypatch.setattr(plan_core, "auto_verify_task", _boom)

    out = _complete("T1", auto_verify=True)
    assert out.get("status") == "completed", out
    result = out["auto_verify"]
    assert result["status"] == "passed" and result["source"] == "stage_gate"
    assert result["deduped"] is True and result["exit_code"] == 0
    assert not (repo / "runs.txt").exists()
    state = bridge.read_stage_state("p-cached", "T1")
    assert state["status"] == "done"


def test_aktiver_implement_state_blockiert_weiterhin(temp_plans, stage_dir, monkeypatch):
    _create("p-impl", [CODE_TASK])
    _set_state("p-impl", "T1", stage="implement", status="active")
    monkeypatch.setattr(plan_core, "auto_verify_task", _boom)

    out = _complete("T1", auto_verify=True)
    assert out["status"] == "error", out
    assert "Stage-Gate offen" in out["error"]


# ─── Ohne Stage-State: unveraendertes Verhalten ──────────────────────────────


def test_ohne_stage_state_laeuft_auto_verify_wie_bisher(temp_plans, stage_dir, monkeypatch):
    _create("p-docs", [DOCS_TASK])
    assert bridge.read_stage_state("p-docs", "D1") is None
    calls: list = []

    def fake_verify(cmd, timeout=None, cwd=None):
        calls.append(cmd)
        return {"status": "passed", "exit_code": 0, "stdout": "ok", "stderr": ""}

    monkeypatch.setattr(plan_core, "auto_verify_task", fake_verify)
    out = _complete("D1", auto_verify=True)
    assert out.get("status") == "completed", out
    assert len(calls) == 1
    assert out["auto_verify"]["exit_code"] == 0
    assert "deduped" not in out["auto_verify"]
