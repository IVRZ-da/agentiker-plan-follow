"""Logger-Filter erweitert (Task stage_intent_log, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    from plan_follow import plan_core

    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path / "plans")


def _log(tmp_path: Path) -> Path:
    return tmp_path / "plans" / ".session-logs" / "tool-calls.log"


@pytest.mark.parametrize(
    "tool",
    ["stage", "read_file", "write_file", "search_files", "execute_code", "tool_call"],
)
def test_extra_tools_werden_geloggt(tool, tmp_path):
    from plan_follow import plan_hooks as hooks

    hooks._on_post_tool_call_impl(tool_name=tool, status="ok", duration_ms=7)
    log = _log(tmp_path)
    assert log.exists()
    assert f"] {tool} | ok | 7ms" in log.read_text(encoding="utf-8")


def test_fremdes_tool_wird_nicht_geloggt(tmp_path):
    from plan_follow import plan_hooks as hooks

    hooks._on_post_tool_call_impl(tool_name="delegate_task", status="ok", duration_ms=3)
    log = _log(tmp_path)
    assert not log.exists() or "delegate_task" not in log.read_text(encoding="utf-8")
