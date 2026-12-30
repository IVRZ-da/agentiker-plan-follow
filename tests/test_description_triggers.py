"""Trigger-Praefix in Tool-Descriptions (Task descriptions, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))

EAGER = {"plan_create", "plan_current", "plan_complete"}


def test_deferred_descriptions_beginnen_mit_use_when():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    deferred = {k: v for k, v in TOOL_DESCRIPTIONS.items() if k not in EAGER}
    assert len(deferred) == 23
    for name, desc in deferred.items():
        assert desc.startswith("Use when"), name


def test_erste_zeile_ist_der_trigger():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    for name, desc in TOOL_DESCRIPTIONS.items():
        if name in EAGER:
            continue
        first = desc.splitlines()[0]
        assert first.startswith("Use when"), name
        assert len(first) <= 160, (name, len(first))


def test_eager_tools_unveraendert():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    assert TOOL_DESCRIPTIONS["plan_create"].startswith("Create the tracked plan")
    assert TOOL_DESCRIPTIONS["plan_current"].startswith("Show the current task")
    assert not TOOL_DESCRIPTIONS["plan_create"].startswith("Use when")


def test_stage_schema_beginnt_mit_use_when():
    from plan_follow.plan_stage.tool import STAGE_SCHEMA

    assert STAGE_SCHEMA["description"].startswith("Use when")
    assert "stage op=" in STAGE_SCHEMA["description"]


def test_trigger_nennen_deutsche_und_englische_stichworte():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    first = lambda n: TOOL_DESCRIPTIONS[n].splitlines()[0].lower()  # noqa: E731
    assert "frist" in first("plan_duedate")
    assert "status" in first("plan_status")
    assert "export" in first("plan_admin")
    assert "konsistenz" in first("plan_admin")
    assert "suchen" in first("plan_search")
    assert "roadmap" in first("plan_roadmap")
    assert "archiv" in first("plan_archive")
    assert "review" in first("plan_review")
