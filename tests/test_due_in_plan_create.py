"""Tests: due direkt am Task in plan_create (0.7.1) + Trigger-Doku.

Bis 0.7.0 verwarf create_plan() das Feld "due" still (Whitelist der Task-Felder);
Fristen waren nur per plan_duedate nach dem Anlegen setzbar — und niemand rief es
(0x in 48.425 Calls). Seit 0.7.1 nimmt plan_create due direkt an.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _today_plus(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def test_iso_due_wird_gespeichert():
    from plan_follow import plan_core

    pid = plan_core.create_plan("due-iso", [{"id": "t1", "name": "T", "due": "2026-06-25"}])
    assert plan_core._load_plan(pid)["tasks"]["t1"]["due"] == "2026-06-25"


def test_relative_due_plus_tage():
    from plan_follow import plan_core

    pid = plan_core.create_plan("due-plus", [{"id": "t1", "name": "T", "due": "+2d"}])
    assert plan_core._load_plan(pid)["tasks"]["t1"]["due"] == _today_plus(2)


def test_relative_due_morgen():
    from plan_follow import plan_core

    pid = plan_core.create_plan("due-morgen", [{"id": "t1", "name": "T", "due": "morgen"}])
    assert plan_core._load_plan(pid)["tasks"]["t1"]["due"] == _today_plus(1)


def test_ohne_due_kein_feld():
    from plan_follow import plan_core

    pid = plan_core.create_plan("due-none", [{"id": "t1", "name": "T"}])
    assert "due" not in plan_core._load_plan(pid)["tasks"]["t1"]


def test_ungueltige_due_wirft_valueerror():
    from plan_follow import plan_core

    with pytest.raises(ValueError, match="due"):
        plan_core.create_plan("due-bad", [{"id": "t1", "name": "T", "due": "irgendwann"}])


def test_plan_create_tool_ende_zu_ende():
    from plan_follow import plan_core
    from plan_follow.tools.task import plan_create_tool

    out = json.loads(plan_create_tool({
        "goal": "Frist im Plan",
        "tasks": [{"id": "t1", "name": "T", "due": "+1w"}],
    }))
    assert "error" not in out, out
    pid = out["plan_id"]
    assert plan_core._load_plan(pid)["tasks"]["t1"]["due"] == _today_plus(7)


def test_plan_create_tool_meldet_ungueltige_due():
    from plan_follow.tools.task import plan_create_tool

    out = json.loads(plan_create_tool({
        "goal": "Frist kaputt",
        "tasks": [{"id": "t1", "name": "T", "due": "bald"}],
    }))
    assert "error" in out
    assert "due" in out["error"]


def test_banner_quelle_liest_due():
    from plan_follow import plan_core
    from plan_follow.tools import plan_mgmt

    plan_core.create_plan("due-banner", [{"id": "t1", "name": "T", "due": "+1d"}])
    info = plan_mgmt.get_task_due_info("t1")
    assert info and info["due"] == _today_plus(1)


def test_normalize_due_date():
    from plan_follow.tools.plan_mgmt import normalize_due_date

    assert normalize_due_date("2026-06-25") == "2026-06-25"
    assert normalize_due_date("+3d") == _today_plus(3)
    assert normalize_due_date("+2w") == _today_plus(14)
    assert normalize_due_date("heute") == _today_plus(0)
    assert normalize_due_date("tomorrow") == _today_plus(1)
    assert normalize_due_date("irgendwann") is None
    assert normalize_due_date("") is None


def test_skill_nennt_trigger_fuer_duedate_und_simulate():
    skill = (ROOT / "skills" / "SKILL.md").read_text(encoding="utf-8")
    assert "`plan_simulate(" in skill
    assert "`plan_duedate(" in skill
    assert "DEADLINE SOON" in skill
    assert "**Trigger:**" in skill
