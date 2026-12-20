"""Hooks (warn): Banner, pre_verify-Nudge, stale nach Edit, Latenz, Robustheit."""

from __future__ import annotations

import json
import time

from plan_follow.plan_stage import hooks
from plan_follow.plan_stage.paths import active_pointer
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import stage_tool


def _make_active(grade: str = "S", **kw) -> dict:
    state = create_state("t1", grade=grade, **kw)
    save_state(state)
    return state


def test_pre_llm_call_without_task_returns_none():
    assert hooks.on_pre_llm_call(session_id="x") is None


def test_pre_llm_call_returns_short_banner():
    _make_active()
    text = hooks.on_pre_llm_call(session_id="x")
    assert text and "[STAGE 1/2 implement]" in text and "task: t1" in text
    assert len(text) <= 400


def test_pre_verify_none_without_task():
    assert hooks.on_pre_verify(changed_paths=["a.py"]) is None


def test_extract_review_fenced():
    summary = (
        "Bewertung:\n```json\n"
        '{"verdict": "pass", "findings": [], "nonce": "abc"}\n'
        "```\nRest {kein json}\n"
    )
    data = hooks._extract_review(summary)
    assert data is not None and data["verdict"] == "pass" and data["nonce"] == "abc"


def _start_bound(task_id: str, session: tuple[str, str], *, repo: str = "", files=None) -> dict:
    result = json.loads(stage_tool(
        {"op": "start", "task_id": task_id, "grade": "S", "repo": repo,
         "files": list(files or []), "verify": "true"},
        session_id=session[0], conversation_id=session[1],
    ))
    assert result["ok"]
    state = load_state(None, task_id)
    state["gates"]["verify"] = {"status": "pass"}
    save_state(state)
    return state


def test_hooks_session_scoped():
    _start_bound("ta", ("s1", "c1"))
    tb = _start_bound("tb", ("s2", "c2"))
    tb["gates"]["implement"] = {"status": "pass"}
    save_state(tb)
    assert "task: ta" in hooks.on_pre_llm_call(session_id="s1")
    assert "task: tb" in hooks.on_pre_llm_call(session_id="s2")
    hooks.on_post_tool_call(tool_name="patch", conversation_id="c1", session_id="s1")
    assert load_state(None, "ta")["stale"] is True
    assert load_state(None, "tb")["stale"] is False
    assert hooks.on_pre_verify(session_id="s2", changed_paths=["x"]) is None
    assert isinstance(hooks.on_pre_verify(session_id="s1", changed_paths=["x"]), dict)


def test_multi_active_selection(tmp_path):
    repo1 = tmp_path / "r1"
    repo2 = tmp_path / "r2"
    repo1.mkdir()
    repo2.mkdir()
    (repo1 / "a.py").write_text("a\n")
    (repo2 / "b.py").write_text("b\n")
    _start_bound("t2", ("s2", "c2"), repo=str(repo2), files=["b.py"])
    _start_bound("t1", ("s1", "c1"), repo=str(repo1), files=["a.py"])
    # Pointer zeigt auf t1; ein Edit in repo2 muss t2 stale machen, nicht t1.
    hooks.on_post_tool_call(
        tool_name="patch", args={"path": str(repo2 / "b.py")}, session_id="unbekannt"
    )
    assert load_state(None, "t2")["stale"] is True
    assert load_state(None, "t1")["stale"] is False


def test_banner_next_command():
    state = _make_active()
    text = hooks.on_pre_llm_call(session_id="x")
    assert "stage op=gate task_id=t1" in text
    state["gates"]["implement"] = {"status": "pass"}
    save_state(state)
    text = hooks.on_pre_llm_call(session_id="x")
    assert "stage op=advance task_id=t1" in text
    state["stale"] = True
    save_state(state)
    text = hooks.on_pre_llm_call(session_id="x")
    assert "stage op=gate task_id=t1" in text


def test_pre_verify_nudges_open_gate_for_declared_paths():
    _make_active(files=["a.py"])
    result = hooks.on_pre_verify(changed_paths=["a.py"])
    assert isinstance(result, dict)
    assert result["action"] == "continue" and "offen" in result["message"]


def test_pre_verify_ignores_unrelated_paths():
    _make_active(globs=["src/**"])
    assert hooks.on_pre_verify(changed_paths=["docs/readme.md"]) is None


def test_pre_verify_silent_when_gate_green_and_not_stale():
    state = _make_active(files=["a.py"])
    state["gates"]["implement"] = {"status": "pass"}
    save_state(state)
    assert hooks.on_pre_verify(changed_paths=["a.py"]) is None


def test_post_tool_call_marks_stale_after_verify_pass():
    state = _make_active()
    state["gates"]["verify"] = {"status": "pass"}
    save_state(state)
    hooks.on_post_tool_call(tool_name="patch")
    assert load_state(None, "t1")["stale"] is True


def test_post_tool_call_ignores_unrelated_tool_and_missing_verify():
    _make_active()
    hooks.on_post_tool_call(tool_name="patch")      # kein verify-pass -> nichts
    assert load_state(None, "t1")["stale"] is False
    hooks.on_post_tool_call(tool_name="terminal")   # kein Edit-Tool
    assert load_state(None, "t1")["stale"] is False


def test_hooks_survive_corrupt_state():
    pointer = active_pointer()
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text("{kaputt", encoding="utf-8")
    assert hooks.on_pre_llm_call() is None
    assert hooks.on_pre_verify(changed_paths=["a.py"]) is None
    hooks.on_post_tool_call(tool_name="patch")      # darf nicht werfen


def test_hooks_ignore_skip_paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("x\n", encoding="utf-8")
    state = create_state("t1", grade="S", repo=str(repo), files=["a.py"], globs=["**/*"])
    state["gates"]["verify"] = {"status": "pass"}
    save_state(state)
    cache = repo / "__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"x")
    hooks.on_post_tool_call(tool_name="write_file", args={"path": str(cache / "x.pyc")})
    assert load_state(None, "t1")["stale"] is False
    assert hooks.on_pre_verify(changed_paths=["__pycache__/x.pyc"]) is None
    hooks.on_post_tool_call(tool_name="write_file", args={"path": str(repo / "a.py")})
    assert load_state(None, "t1")["stale"] is True


def test_pre_llm_call_latency_under_5ms():
    _make_active()
    hooks.on_pre_llm_call()                          # warm
    runs = 100
    start = time.perf_counter()
    for _ in range(runs):
        assert hooks.on_pre_llm_call() is not None
    avg_ms = (time.perf_counter() - start) * 1000 / runs
    assert avg_ms < 5.0, f"pre_llm_call avg {avg_ms:.2f} ms"


def test_pre_llm_call_silent_for_plan_bound_state():
    """p1e: plan-gebundene States (plan_id gesetzt) zeigt der plan_follow-Banner."""
    _make_active(plan_id="2026-12-20-plan-1")
    assert hooks.on_pre_llm_call(session_id="x") is None


def test_pre_llm_call_banner_bleibt_fuer_manuelle_states():
    """Gegenprobe: manuelle States (plan_id None) behalten das Stage-Banner."""
    _make_active()
    text = hooks.on_pre_llm_call(session_id="x")
    assert text and "[STAGE 1/2 implement]" in text


def test_pre_verify_bleibt_fuer_plan_gebundene_states_aktiv():
    """p1e unterdrueckt nur das Banner, nicht den pre_verify-Nudge."""
    _make_active(plan_id="2026-12-20-plan-1", files=["a.py"])
    assert isinstance(hooks.on_pre_verify(changed_paths=["a.py"]), dict)
