"""Bug-Hunt R19 Welle 1 — Regressionstests fuer Stage-Sync/Gates/Guard-Hooks.

R19-C2: apply_update(by="sync") verwirft nur gates["verify"], spaetere Gates
    (review/release) blieben gruen -> advance setzte done ohne gueltiges verify.
    Jetzt: alle Gates ab 'verify' weg + Stufe auf 'verify' zurueck.
R19-C1: sync wischt stale/gate_fingerprint auch bei Datei-Staleness spaeterer
    Stufen -> advance(done) trotz geaenderter Dateien. Jetzt nur bei Stufe verify.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import pytest
from plan_follow import plan_core
from plan_follow.plan_stage.state import StageError, advance, apply_update, create_state


def _state(stage: str = "review", grade: str = "M", stale: bool = False) -> dict:
    st = create_state(
        "t1", plan_id="p", grade=grade, goal="g", files=["a.py"], globs=[],
        verify="pytest alt", repo="/repo", status="active",
    )
    st["stage"] = stage
    st["gates"] = {
        "understand": {"status": "pass", "reason": "ok", "evidence": {}},
        "implement": {"status": "pass", "reason": "ok", "evidence": {}},
        "verify": {"status": "pass", "reason": "verify exit 0",
                   "evidence": {"cmd": "pytest alt"}},
        "review": {"status": "pass", "reason": "Verdict: pass", "evidence": {}},
    }
    st["gate_fingerprint"] = "fp-alt"
    st["stale"] = stale
    st["stale_reason"] = "Datei-Edit via patch nach dem verify-Gate" if stale else None
    return st


def test_r19_c2_sync_verwirft_alle_gates_ab_verify_und_rewindet():
    st = _state("review")
    res = apply_update(st, verify="pytest neu", by="sync")
    assert res["changed"] is True
    assert "verify aktualisiert" in res["applied"]
    assert st["verify"] == "pytest neu"
    assert set(st["gates"]) == {"understand", "implement"}
    assert st["stage"] == "verify"
    assert st["gate_fingerprint"] is None
    assert st["history"][-1]["by"] == "sync"


def test_r19_c2_advance_blockiert_nach_sync_ohne_neues_verify_gate():
    st = _state("review")
    apply_update(st, verify="pytest neu", by="sync")
    with pytest.raises(StageError):
        advance(st)
    assert st["status"] == "active"
    assert st["stage"] == "verify"


def test_r19_c1_sync_erhaelt_datei_staleness():
    st = _state("review", stale=True)
    apply_update(st, verify="pytest neu", by="sync")
    assert st["stale"] is True
    assert st["stale_reason"]
    assert st["stage"] == "verify"
    with pytest.raises(StageError):
        advance(st)


def test_r19_c2_grades_stages_bleiben_unberuehrt():
    # Grade S kennt kein review; verify-Gate faellt weg, implement bleibt.
    st = _state("verify", grade="S")
    st["stages"] = ["implement", "verify"]
    st["gates"] = {"implement": {"status": "pass", "reason": "ok", "evidence": {}},
                   "verify": {"status": "pass", "reason": "verify exit 0",
                              "evidence": {"cmd": "pytest alt"}}}
    apply_update(st, verify="pytest neu", by="sync")
    assert st["stage"] == "verify"
    assert set(st["gates"]) == {"implement"}
    assert st["stale"] is False


def _git_repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"),
                 ("config", "user.email", "test@example.com")):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True, env=env)
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True, text=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True,
                   capture_output=True, text=True, env=env)
    return root


def _plan_with_verify(repo, verify: str) -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = "r19c3-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "c3", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "T1", "kind": "fix", "files": ["a.py"],
                   "verify": verify, "review_profile": "unit-test"}],
    })
    return pid


def test_r19_c3_sync_leeres_verify_leert_state_und_gates():
    st = _state("verify")
    res = apply_update(st, verify="", by="sync")
    assert res["changed"] is True
    assert st["verify"] == ""
    assert "verify" not in (st.get("gates") or {})
    assert st["stale"] is False


def test_r19_c3_restart_uebernimmt_leeres_plan_verify(tmp_path, monkeypatch):
    from plan_follow.plan_stage.tool import stage_tool

    stage_dir = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(stage_dir))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(plan_core.PLANS_DIR))
    repo = _git_repo(tmp_path)
    pid = _plan_with_verify(repo, "pytest alt")
    path = stage_dir / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    st["verify"] = "pytest alt"
    path.write_text(json.dumps(st), encoding="utf-8")
    plan = plan_core._load_plan(pid)
    plan["tasks"]["T1"]["verify"] = ""
    plan_core._save_plan(plan)

    assert json.loads(stage_tool({"op": "abort", "plan_id": pid, "task_id": "T1",
                                  "reason": "Neustart"})).get("ok") is True
    res = json.loads(stage_tool({"op": "restart", "plan_id": pid, "task_id": "T1"}))
    assert res.get("ok") is True, res
    st_new = json.loads(path.read_text(encoding="utf-8"))
    assert st_new["verify"] == ""


def test_r19_c3_plan_verify_for_none_vs_leer(tmp_path, monkeypatch):
    from plan_follow.plan_stage.tool import _plan_verify_for

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(plan_core.PLANS_DIR))
    repo = _git_repo(tmp_path)
    pid = _plan_with_verify(repo, "")
    assert _plan_verify_for(pid, "T1") == ""
    assert _plan_verify_for(None, "T1") is None
    assert _plan_verify_for("gibt-es-nicht-" + uuid.uuid4().hex[:6], "T1") is None


def test_r19_c3_restart_fallback_auf_state_bei_none(tmp_path, monkeypatch):
    from plan_follow.plan_stage import tool as stage_tool_mod

    stage_dir = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(stage_dir))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(plan_core.PLANS_DIR))
    repo = _git_repo(tmp_path)
    pid = _plan_with_verify(repo, "pytest neu")
    path = stage_dir / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    st["verify"] = "pytest alt"
    path.write_text(json.dumps(st), encoding="utf-8")
    monkeypatch.setattr(stage_tool_mod, "_plan_verify_for", lambda *_a: None)

    assert json.loads(stage_tool_mod.stage_tool(
        {"op": "abort", "plan_id": pid, "task_id": "T1", "reason": "Neustart"})).get("ok") is True
    res = json.loads(stage_tool_mod.stage_tool(
        {"op": "restart", "plan_id": pid, "task_id": "T1"}))
    assert res.get("ok") is True, res
    st_new = json.loads(path.read_text(encoding="utf-8"))
    assert st_new["verify"] == "pytest alt"


def test_r19_b1_plan_detail_ohne_scope_archived():
    """R19-B1: PlanDetail darf die Detail-URL nicht auf scope=archived einschraenken.

    app.js schickte ?scope=archived, wenn der Listenfilter 'Archiviert' aktiv war;
    Overview-Panels zeigen aktive Plaene unabhaengig vom Filter -> Klick = 404.
    """
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    app_js = (repo / "dashboard" / "app.js").read_text(encoding="utf-8")
    marker = app_js.index("function PlanDetail")
    detail_block = app_js[marker:marker + 900]
    assert 'props.scope === "archived"' not in detail_block
    assert "var qs" not in detail_block
    assert '"/plans/" + encodeURIComponent(props.planId))' in detail_block


def test_r19_c4_hint_unterdrueckt_stage_banner_nicht(tmp_path, monkeypatch):
    """R19-C4: der truthy Intent-Hint darf das [STAGE i/n]-Banner manueller States nicht schlucken."""
    from plan_follow import plan_hooks as hooks
    from plan_follow.plan_stage.tool import stage_tool

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(plan_core.PLANS_DIR))
    repo = _git_repo(tmp_path)
    started = json.loads(stage_tool({
        "op": "start", "task_id": "manual-r19", "grade": "M", "verify": "true",
        "files": ["a.py"], "repo": str(repo), "goal": "manuell",
    }))
    assert started.get("ok") is True, started
    sid = "s-r19c4-" + uuid.uuid4().hex[:8]
    hooks.on_pre_llm_call(session_id=sid, user_message="bitte Status pruefen")
    out = hooks.on_pre_llm_call(session_id=sid, user_message="Was ist der Status?")
    text = str(out or "")
    assert "[STAGE " in text
    assert "passende Tools" in text
