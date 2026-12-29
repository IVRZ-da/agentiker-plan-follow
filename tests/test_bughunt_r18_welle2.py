"""Regressionstests Bug-Hunt Runde 18, Welle 2 (plan_follow 0.8.20, Session bed6ed4c-3f7).

- R18-A5: stage op=back meldet keinen Fehler nach bereits committetem Back.
- R18-B1/B2: Hooks-Housekeeping (verwaiste plan_id, fremder Plan).
- R18-B3: MCP set_plan_status(fremde plan_id) laesst aktiven Plan stehen.
- R18-B4: on_session_finalize nutzt den Plan der Session.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import pytest


@pytest.fixture
def stage_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "stage-data"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args: str) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    (root / "a.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    return root


def _create_plan(repo, *, kind: str = "chore", review_profile: str = "none",
                 plan_id: str | None = None) -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = plan_id or ("r18w2-" + uuid.uuid4().hex[:8])
    plan_create_tool({
        "goal": "w2", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "T1", "kind": kind, "files": ["a.py"],
                   "verify": "test -f a.py", "review_profile": review_profile}],
    })
    return pid


# ─── R18-A5: back kapselt die Review-Invalidierung ───────────────────────────


def test_r18_a5_back_meldet_ok_trotz_invalidierungsfehler(stage_env, repo, monkeypatch):
    """Invalidierung wirft nach committetem Back -> ok:true + Fehlerfeld, kein Retry-Druck."""
    from plan_follow import plan_core
    from plan_follow.plan_stage import tool as stage_tool_mod
    from plan_follow.tools import review as review_mod

    pid = _create_plan(repo)
    (repo / "a.py").write_text("x = 2\n")
    g = json.loads(stage_tool_mod.stage_tool({"op": "gate", "plan_id": pid, "task_id": "T1"}))
    assert g.get("ok") is True and g.get("status") == "pass", g
    state_path = stage_env / pid / "T1" / "state.json"
    st = json.loads(state_path.read_text(encoding="utf-8"))
    assert st["stage"] == "verify"

    plan = plan_core._load_plan(pid)
    plan["tasks"]["T1"]["review_result"] = {"status": "passed", "passed": True}
    plan_core._save_plan(plan)

    def boom(*_a, **_k):
        raise OSError("plans-Verzeichnis read-only")

    monkeypatch.setattr(review_mod, "invalidate_review_result_for", boom)
    back = json.loads(stage_tool_mod.stage_tool({
        "op": "back", "plan_id": pid, "task_id": "T1", "reason": "Test",
    }))

    assert back.get("ok") is True, back
    assert back.get("review_result_invalidated") is False, back
    assert "OSError" in str(back.get("review_invalidation_error") or ""), back
    st2 = json.loads(state_path.read_text(encoding="utf-8"))
    assert st2["stage"] == "implement" and st2["backs"] == 1
    assert "review_result" in plan_core._load_plan(pid)["tasks"]["T1"]


# ─── R18-B1/B2: Housekeeping und Session-Bindung ─────────────────────────────


def _plain_plan(plan_id: str, task_id: str, *, name: str) -> dict:
    return {
        "plan_id": plan_id,
        "goal": f"Ziel {plan_id}",
        "current_task": task_id,
        "tasks": {task_id: {"id": task_id, "name": name, "status": "in_progress"}},
    }


def test_r18_b1_verwaiste_plan_id_bleibt_marker_ohne_guard():
    """Nicht aufloesbare plan_id: kein Cleanup-Zwang (R15-A2-Marker bleibt), Guard False."""
    from plan_follow import coord_state
    from plan_follow import plan_hooks as ph

    coord_state.register_session("S-orphan", plan_id="plan-archiviert-weg", goal="x")
    assert ph._coordination_cleanup_due("S-orphan") is False


def test_r18_b1_beendeter_plan_wird_bereinigt_und_guard_false():
    from plan_follow import coord_state, plan_core
    from plan_follow import plan_hooks as ph
    from plan_follow.tools import base

    base._ensure_dirs()
    done = {
        "plan_id": "P-done", "goal": "d",
        "tasks": {"T1": {"id": "T1", "name": "t", "status": "completed"}},
    }
    (plan_core.PLANS_DIR / "P-done.json").write_text(json.dumps(done), encoding="utf-8")
    coord_state.register_session("S-done", plan_id="P-done", goal="d")
    assert ph._coordination_cleanup_due("S-done") is True

    ph._do_coordination_housekeeping(None, session_id="S-done")

    assert not (coord_state.get_session("S-done") or {}).get("plan_id")
    assert ph._coordination_cleanup_due("S-done") is False


def test_r18_b1_planlose_turns_schreiben_nicht_jeden_turn(monkeypatch):
    """4 planlose Turns mit verwaister plan_id schreiben sessions.json NICHT (vorher 4x)."""
    from plan_follow import coord_state
    from plan_follow import plan_hooks as ph

    coord_state.register_session("S-leb", plan_id="plan-archiviert-weg", goal="x")
    calls = {"n": 0}
    orig = coord_state.update_session

    def counting(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)

    monkeypatch.setattr(coord_state, "update_session", counting)
    monkeypatch.setattr(ph, "_heartbeat_due", lambda *a, **k: False)

    deltas = []
    for _ in range(4):
        vor = calls["n"]
        ph._on_pre_llm_call_impl(session_id="S-leb", platform="cli")
        deltas.append(calls["n"] - vor)

    assert deltas == [0, 0, 0, 0], f"planlose Turns schreiben: {deltas}"


def test_r18_b2_housekeeping_bindet_keinen_fremden_plan(monkeypatch):
    """Session B (eigener Plan PB) bekommt nicht PA aus dem Prozess-Slot."""
    from plan_follow import coord_state, plan_core
    from plan_follow import plan_hooks as ph
    from plan_follow.tools import base
    from plan_follow.tools import state as state_mod

    monkeypatch.setenv("PLAN_FOLLOW_NUDGE", "0")
    pa = _plain_plan("PA", "T1", name="a")
    pb = _plain_plan("PB", "T9", name="b")
    (plan_core.PLANS_DIR / "PA.json").write_text(json.dumps(pa), encoding="utf-8")
    (plan_core.PLANS_DIR / "PB.json").write_text(json.dumps(pb), encoding="utf-8")
    base._reset_cache()
    state_mod.STATE.active_plan = pa
    state_mod.STATE.active_plan_id = "PA"
    state_mod.STATE.active_plan_sig = base._plan_disk_signature("PA")
    coord_state.register_session("S-A", plan_id="PA", goal="a")
    coord_state.register_session("S-B", plan_id="PB", goal="b")

    for _ in range(2):
        out = ph._on_pre_llm_call_impl(session_id="S-B", platform="cli")
        assert (coord_state.get_session("S-B") or {}).get("plan_id") == "PB", (
            f"Session B wurde auf PA umgebogen: {coord_state.get_session('S-B')}"
        )
        assert not (out and "T1" in out), f"Banner zeigt fremden Task: {out!r}"


# ─── R18-B3: MCP set_plan_status laesst den aktiven Plan stehen ──────────────


def _write_mcp_plan(plan_id: str) -> None:
    from plan_follow import plan_core

    plan = {
        "plan_id": plan_id, "goal": f"g-{plan_id}", "current_task": "T1",
        "created": "2026-12-29T00:00:00+00:00",
        "tasks": {"T1": {"id": "T1", "name": "t", "kind": "chore",
                         "status": "in_progress", "files": ["a.py"],
                         "verify": "true", "review_profile": "none"}},
    }
    (plan_core.PLANS_DIR / f"{plan_id}.json").write_text(json.dumps(plan), encoding="utf-8")


def test_r18_b3_set_plan_status_fremder_plan_laesst_aktiven_stehen():
    from plan_follow import mcp_server, plan_core
    from plan_follow.tools import base
    from plan_follow.tools.state import STATE
    from plan_follow.tools.task import set_active_plan

    base._ensure_dirs()
    _write_mcp_plan("PA")
    _write_mcp_plan("PB")
    base._reset_cache()
    assert set_active_plan("PB") is True
    idx_path = plan_core.PLANS_DIR / "plans_index.json"
    assert json.loads(idx_path.read_text(encoding="utf-8")).get("active_plan_id") == "PB"

    out = json.loads(mcp_server.set_plan_status("T1", "aborted", plan_id="PA"))
    assert out.get("success") is True, out

    assert STATE.active_plan_id == "PB", "aktiver Plan wurde auf PA umgebogen"
    assert json.loads(idx_path.read_text(encoding="utf-8")).get("active_plan_id") == "PB", (
        "plans_index-Anker wurde auf PA umgebogen"
    )
    pa = json.loads((plan_core.PLANS_DIR / "PA.json").read_text(encoding="utf-8"))
    assert pa["tasks"]["T1"]["status"] == "aborted"


def test_r18_b3_set_plan_status_eigener_plan_bleibt_aktiv():
    from plan_follow import mcp_server, plan_core
    from plan_follow.tools import base
    from plan_follow.tools.state import STATE
    from plan_follow.tools.task import set_active_plan

    base._ensure_dirs()
    _write_mcp_plan("PC")
    base._reset_cache()
    assert set_active_plan("PC") is True

    out = json.loads(mcp_server.set_plan_status("T1", "pending", plan_id="PC"))
    assert out.get("success") is True, out
    assert STATE.active_plan_id == "PC"
    pc = json.loads((plan_core.PLANS_DIR / "PC.json").read_text(encoding="utf-8"))
    assert pc["tasks"]["T1"]["status"] == "pending"


# ─── R18-B4: on_session_finalize nutzt den Plan der Session ──────────────────


def _setup_two_sessions():
    from plan_follow import coord_state, plan_core
    from plan_follow.tools import base
    from plan_follow.tools import state as state_mod

    pa = _plain_plan("PA", "T1", name="a")
    pb = _plain_plan("PB", "T2", name="b")
    (plan_core.PLANS_DIR / "PA.json").write_text(json.dumps(pa), encoding="utf-8")
    (plan_core.PLANS_DIR / "PB.json").write_text(json.dumps(pb), encoding="utf-8")
    base._reset_cache()
    state_mod.STATE.active_plan = pa
    state_mod.STATE.active_plan_id = "PA"
    state_mod.STATE.active_plan_sig = base._plan_disk_signature("PA")
    coord_state.register_session("S-A", plan_id="PA", goal="a")
    coord_state.register_session("S-B", plan_id="PB", goal="b")


def test_r18_b4_finalize_loescht_nur_eigene_plan_maps():
    from plan_follow import plan_core
    from plan_follow import plan_hooks as ph
    from plan_follow.tools import tts_queue

    tts_queue.reset()
    _setup_two_sessions()
    ph._tts_announced_seq.clear()
    ph._tts_announced_seq.update({"PA": 2, "PB": 2})
    ph._tts_announced_legacy.clear()
    ph._tts_announced_legacy.update({"PA:task_completed:T1", "PB:task_completed:T2"})
    ph._tts_pending_watermark.clear()
    ph._tts_pending_watermark.update({"PA": 2, "PB": 2})

    ph.on_session_finalize(session_id="S-B")

    assert "PA" in ph._tts_announced_seq, "Plan A verlor sein Wasserzeichen"
    assert "PB" not in ph._tts_announced_seq
    assert "PA:task_completed:T1" in ph._tts_announced_legacy
    assert "PB:task_completed:T2" not in ph._tts_announced_legacy
    # Seit R18-A9 (0.8.21) committet finalize die pending-Watermarks vor dem Drop —
    # A's Wasserzeichen ist damit persistent statt nur im Prozess.
    marks = tts_queue.read_state().get("last_seq") or {}
    assert int(marks.get("PA", 0)) == 2, marks
    pa_disk = json.loads((plan_core.PLANS_DIR / "PA.json").read_text(encoding="utf-8"))
    assert "_last_session_end" not in pa_disk, "fremde Session schrieb in PA.json"


def test_r18_b4_finalize_eigener_plan_schreibt_last_session_end():
    from plan_follow import plan_core
    from plan_follow import plan_hooks as ph

    _setup_two_sessions()
    ph.on_session_finalize(session_id="S-A")

    pa_disk = json.loads((plan_core.PLANS_DIR / "PA.json").read_text(encoding="utf-8"))
    assert pa_disk.get("_last_session_end"), "eigener Plan ohne _last_session_end"
