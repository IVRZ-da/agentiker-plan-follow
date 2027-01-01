"""Auto-Advance (p1f/A1): Grade S und M advance'n bei gruenem Gate automatisch; L manuell."""

from __future__ import annotations

import json

from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import stage_tool


def call(**args):
    return json.loads(stage_tool(args))


def _s_task(repo, verify="true"):
    started = call(op="start", task_id="t1", grade="S", repo=str(repo),
                   files=["a.py"], verify=verify)
    assert started["ok"] and started["stage"] == "implement"
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")


def test_s_gruenes_implement_gate_advanced_automatisch(repo):
    _s_task(repo)
    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass"
    assert gate["auto_advanced"] is True
    assert gate["stage"] == "verify"
    assert gate["task_status"] == "active"
    assert gate["next"] == "auto-advanced auf 'verify' — stage op=gate"

    state = load_state(None, "t1")
    assert state["stage"] == "verify" and state["status"] == "active"
    assert state["history"][-1]["by"] == "advance"
    # Briefing zeigt die neue Stufe
    brief = (task_dir(state) / "BRIEFING.md").read_text(encoding="utf-8")
    assert "STAGE 2/2 — verify" in brief


def test_s_gruenes_verify_gate_schliesst_task_ab(repo):
    _s_task(repo)
    assert call(op="gate", task_id="t1")["stage"] == "verify"

    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass"
    assert gate["auto_advanced"] is True
    assert gate["task_status"] == "done"
    assert gate["next"] == "auto-advanced — Task done"

    state = load_state(None, "t1")
    assert state["status"] == "done" and state["stage"] == "verify"
    assert state["history"][-1]["by"] == "advance" and state["history"][-1]["to"] == "done"


def test_s_rotes_verify_gate_advanced_nicht(repo):
    _s_task(repo, verify="false")
    assert call(op="gate", task_id="t1")["auto_advanced"] is True  # implement auto

    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "fail"
    assert gate["auto_advanced"] is False
    assert gate["stage"] == "verify"
    assert gate["task_status"] == "active"
    assert gate["next"].startswith("Ursache fixen, Gate erneut")
    assert load_state(None, "t1")["status"] == "active"


def test_m_advanced_default(repo):
    state = create_state("t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "implement"
    save_state(state)
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")

    first = call(op="gate", task_id="t1")
    assert first["status"] == "pass"
    assert first["auto_advanced"] is True
    assert first["stage"] == "verify"
    assert first["next"] == "auto-advanced auf 'verify' — stage op=gate"
    assert load_state(None, "t1")["stage"] == "verify"


def test_m_mit_advance_false_bleibt_manuell(repo):
    state = create_state("t1", grade="M", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "implement"
    save_state(state)
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")

    first = call(op="gate", task_id="t1", advance=False)
    assert first["status"] == "pass"
    assert first["auto_advanced"] is False
    assert first["stage"] == "implement"
    assert first["next"] == "stage op=advance"
    assert load_state(None, "t1")["stage"] == "implement"

    advanced = call(op="advance", task_id="t1")
    assert advanced["stage"] == "verify"


def test_l_bleibt_manuell(repo):
    state = create_state("t1", grade="L", repo=str(repo), files=["a.py"], verify="true")
    state["stage"] = "implement"
    save_state(state)
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")

    gate = call(op="gate", task_id="t1")
    assert gate["status"] == "pass"
    assert gate["auto_advanced"] is False
    assert gate["stage"] == "implement"
    assert gate["next"] == "stage op=advance"
    assert load_state(None, "t1")["stage"] == "implement"
