"""Tests fuer scripts/check_live_stage.py (p2g)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_live_stage.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_live_stage", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _home(tmp_path: Path, *, version: str = "0.6.0", stage_files: bool = True,
          enabled: list | None = None, disabled: list | None = None) -> Path:
    home = tmp_path / "home"
    live = home / "plugins" / "plan_follow"
    (live / "plan_stage").mkdir(parents=True)
    (live / "VERSION").write_text(version + "\n", encoding="utf-8")
    if stage_files:
        (live / "plan_stage" / "tool.py").write_text("", encoding="utf-8")
    cfg = {
        "plugins": {
            "enabled": enabled if enabled is not None else ["agentiker-plan-follow", "plan_follow"],
            "disabled": disabled if disabled is not None else ["agentiker-stage"],
        }
    }
    (home / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return home


def test_alle_checks_gruen(tmp_path):
    mod = _load()
    ok, lines = mod.check_live(_home(tmp_path), check_import=False)
    assert ok, lines
    assert any("live plan_follow 0.6.0" in line for line in lines)


def test_falsche_version_ist_rot(tmp_path):
    mod = _load()
    ok, lines = mod.check_live(_home(tmp_path, version="0.5.67"), check_import=False)
    assert not ok
    assert any("VERSION='0.5.67'" in line for line in lines)


def test_fehlendes_plan_stage_ist_rot(tmp_path):
    mod = _load()
    ok, lines = mod.check_live(_home(tmp_path, stage_files=False), check_import=False)
    assert not ok
    assert any("plan_stage/ fehlt" in line for line in lines)


def test_stage_noch_aktiv_ist_rot(tmp_path):
    mod = _load()
    home = _home(tmp_path, enabled=["agentiker-plan-follow", "agentiker-stage"], disabled=[])
    ok, lines = mod.check_live(home, check_import=False)
    assert not ok
    assert any("agentiker-stage ist noch aktiv" in line for line in lines)


def test_plan_follow_deaktiviert_ist_rot(tmp_path):
    mod = _load()
    home = _home(tmp_path, enabled=["agentiker-stage"], disabled=["agentiker-plan-follow"])
    ok, lines = mod.check_live(home, check_import=False)
    assert not ok
    assert any("nicht aktiv" in line for line in lines)
