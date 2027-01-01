"""Doku-Test (p3a): plan_stage-Referenz im plan-follow-Skill verankert."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_referenz_datei_existiert_und_deckt_die_regeln_ab():
    text = (ROOT / "skills" / "references" / "plan_stage.md").read_text(encoding="utf-8")
    assert not (ROOT / "references" / "plan_stage.md").exists()
    for needle in (
        "stage=false", "docs", "research", "analysis", "spec", "ops",
        "auto_advanced", "review_result=pass", "STAGE_GATE_DATA_DIR",
        "STAGE_GATE_VERIFY_TIMEOUT", "pre_verify", "subagent_stop",
        "plan_stage_bridge.py", "sessions.json",
    ):
        assert needle in text, f"references/plan_stage.md: {needle!r} fehlt"
    for op in ("start", "current", "brief", "gate", "advance", "back",
               "review", "update", "status", "abort", "cleanup", "restart"):
        assert f"`{op}`" in text, f"Op {op!r} fehlt in references/plan_stage.md"
    for op in ("next", "lesson", "handoff"):
        assert f"`{op}`" in text  # als entfernt dokumentiert (0.8.34)


def test_skill_verweist_auf_plan_stage_referenz():
    skill = (ROOT / "skills" / "SKILL.md").read_text(encoding="utf-8")
    assert "references/plan_stage.md" in skill
    assert "Tools (27)" in skill
    assert "Stage-Gate" in skill
    assert "`stage(" in skill


def test_manifest_deckt_stage_tool_und_hooks():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    assert "stage" in manifest["provides_tools"]
    assert {"pre_verify", "subagent_stop"} <= set(manifest["provides_hooks"])
