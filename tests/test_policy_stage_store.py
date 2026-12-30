"""Stage-Store-Guard (Task stage_guard, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


@pytest.fixture(autouse=True)
def _reset_policy(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_CTX", None)
    monkeypatch.delenv("PLAN_FOLLOW_POLICY", raising=False)


def _state(tmp_path, scope="planX", task="t1"):
    path = tmp_path / scope / task / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    return path


def test_classify_stage_path(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = _state(tmp_path)
    assert policy.classify_stage_path(str(state)) == ("state", "planX", "t1")
    manual = _state(tmp_path, scope="manual", task="m1")
    assert policy.classify_stage_path(str(manual)) == ("state", None, "m1")
    (tmp_path / "active.json").write_text("{}", encoding="utf-8")
    assert policy.classify_stage_path(str(tmp_path / "active.json")) == ("index", None, None)
    notes = tmp_path / "planX" / "t1" / "NOTES.md"
    assert policy.classify_stage_path(str(notes)) is None
    assert policy.classify_stage_path("/tmp/other.json") is None


def test_read_state_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = _state(tmp_path)
    monkeypatch.setattr(policy, "_stage_current", lambda p, t: f"CUR<{p}/{t}>")
    out = policy._stage_read_replacement({"path": str(state)})
    assert out is not None
    assert "CUR<planX/t1>" in out
    assert "stage" in out


def test_read_index_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    (tmp_path / "active.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(policy, "_stage_list", lambda: "LISTE")
    out = policy._stage_read_replacement({"path": str(tmp_path / "active.json")})
    assert out is not None
    assert "LISTE" in out


def test_read_doku_bleibt_passthrough(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    (tmp_path / "planX" / "t1").mkdir(parents=True)
    notes = tmp_path / "planX" / "t1" / "NOTES.md"
    notes.write_text("x", encoding="utf-8")
    assert policy._stage_read_replacement({"path": str(notes)}) is None


def test_write_state_blockiert(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = _state(tmp_path)
    out = policy._stage_write_replacement("write_file", {"path": str(state), "content": "{}"})
    assert out is not None
    assert "stage" in out
    assert "NICHT geschrieben" in out
    out2 = policy._stage_write_replacement(
        "patch", {"path": str(state), "old_string": "a", "new_string": "b"}
    )
    assert out2 is not None


def test_middleware_write_state_blockiert_next_nicht_gerufen(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = _state(tmp_path)
    calls = []

    def next_call(args):
        calls.append(args)
        return "ORIGINAL"

    out = policy.on_tool_execution(
        "write_file", {"path": str(state), "content": "{}"}, next_call
    )
    assert "Policy" in out
    assert calls == []


def test_terminal_state_wird_ersetzt(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    state = _state(tmp_path)
    monkeypatch.setattr(policy, "_stage_list", lambda: "LISTE")
    out = policy._stage_terminal_replacement(f"cat {state}")
    assert out is not None
    assert "Policy" in out
    assert "LISTE" in out
    assert policy._stage_terminal_replacement(f"ls {tmp_path}") is None


def test_env_aus_passthrough(tmp_path, monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PLAN_FOLLOW_POLICY", "0")
    state = _state(tmp_path)
    out = policy.on_tool_execution("read_file", {"path": str(state)}, lambda a: "ORIGINAL")
    assert out == "ORIGINAL"
