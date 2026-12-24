"""Regressionstests Bug-Hunt Runde 17 (2026-12-24), Welle 3 — Tools/Rendering/Coverage.

R17-B1  plan_admin(op=stats/analyze) findet den aktiven Plan im Frischprozess nicht.
R17-B2  Review-Scope-Fingerprint mit globs invalidiert Alt-Reviews (Migration fehlt).
R17-B4  save_user_template verwirft acceptance (und weitere Task-Felder) still.
R17-B5  plan_git(op=...) crasht bei nicht-hashbarem/unguensstigem op.
R17-C2  Banner-Renderpfad schreibt Shared-State (Cleanup im pre_llm_call).
R17-C3  pre_llm_call ohne aktiven Plan schreibt sessions.json in jedem Turn.
R17-C4  Fehler beim Plan-Save in on_session_finalize bricht Cleanup ab.
R17-C5  plan_coverage.measure_coverage vererbt PYTHONPATH/VIRTUAL_ENV an pytest.
"""

from __future__ import annotations

import uuid


def _new_id(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:8]


def _create_plan(pid: str, tasks: list) -> None:
    from plan_follow.plan_tools import plan_create_tool

    plan_create_tool({"goal": f"Ziel {pid}", "plan_id": pid, "tasks": tasks})


def _task(tid: str = "t1") -> dict:
    return {"id": tid, "name": f"Fix {tid}", "kind": "fix", "files": ["a.py"],
            "verify": "test -f a.py"}


# ─── R17-B1: plan_admin-Fallback auf _get_active_plan ────────────────────────


def test_r17_b1_plan_admin_nutzt_get_active_plan_fallback(monkeypatch):
    from plan_follow.tools import base, plan_mgmt
    from plan_follow.tools.state import STATE

    pid = _new_id("r17b1")
    _create_plan(pid, [_task()])
    monkeypatch.setattr(STATE, "active_plan_id", "")
    monkeypatch.setattr(base, "_get_active_plan", lambda recover=True: {"plan_id": pid})

    stats = plan_mgmt.plan_stats("")
    assert stats.get("status") != "error", stats
    analyze = plan_mgmt.analyze_plan_consistency("")
    assert analyze.get("status") != "error", analyze


# ─── R17-B2: Review-Scope-Altformat bleibt gueltig ───────────────────────────


def test_r17_b2_alt_scope_ohne_globs_bleibt_gueltig():
    from plan_follow.tools.review import (
        _scope_fingerprint,
        _scope_matches,
        is_review_passed,
    )

    task = {"id": "T1", "files": ["a.py"], "globs": [], "verify": "test -f a.py",
            "review_profile": "unit-test"}
    legacy = _scope_fingerprint(task, legacy=True)
    new = _scope_fingerprint(task)
    assert legacy != new
    assert _scope_matches(task, legacy) is True
    assert _scope_matches(task, new) is True
    assert _scope_matches({**task, "globs": ["src/**"]}, legacy) is False

    reviewed = {**task, "review_result": {"status": "passed", "scope": legacy}}
    assert is_review_passed(reviewed) is True


# ─── R17-B4: save_user_template erhaelt acceptance et al. ────────────────────


def test_r17_b4_save_user_template_erhaelt_acceptance(tmp_path, monkeypatch):
    import yaml
    from plan_follow import plan_templates as tpl

    monkeypatch.setattr(tpl, "TEMPLATES_DIR", tmp_path / "templates")
    out = tpl.save_user_template("my-tpl", [{
        "id": "x1", "name": "X", "files": ["a.py"], "verify": "test -f a.py",
        "acceptance": ["test laeuft", "kein lint"], "kind": "bugfix",
        "review_profile": "unit-test", "globs": ["src/**"],
    }])
    assert out.get("status") == "saved", out
    data = yaml.safe_load((tpl.TEMPLATES_DIR / "my-tpl.yaml").read_text(encoding="utf-8"))
    task = data["tasks"][0]
    assert task["acceptance"] == ["test laeuft", "kein lint"]
    assert task["kind"] == "bugfix"
    assert task["review_profile"] == "unit-test"
    assert task["globs"] == ["src/**"]


# ─── R17-B5: plan_git op tolerant/typsicher ──────────────────────────────────


def test_r17_b5_plan_git_op_normalisiert_und_crasht_nicht(monkeypatch):
    from plan_follow.tools import git as git_mod

    for bad in (["status"], {"a": 1}):
        out = git_mod.plan_git_tool({"op": bad})
        assert "unbekannter op" in out, out

    monkeypatch.setitem(git_mod.GIT_HANDLERS, "status", lambda *a, **k: "HANDLED")
    assert git_mod.plan_git_tool({"op": " Status "}) == "HANDLED"
    assert git_mod.plan_git_tool({"op": "STATUS"}) == "HANDLED"


# ─── R17-C5: measure_coverage sanitisiert die Env ────────────────────────────


def test_r17_c5_measure_coverage_sanitized_env(tmp_path, monkeypatch):
    import plan_follow.plan_coverage as cov

    calls: list = []

    class _Result:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls.append(kwargs.get("env"))
        return _Result()

    monkeypatch.setenv("PYTHONPATH", "/home/jo/dev/plugins:/tmp/runtime-venv-path")
    monkeypatch.setenv("VIRTUAL_ENV", "/tmp/runtime-venv")
    monkeypatch.setattr(cov.subprocess, "run", fake_run)

    project = tmp_path / "proj"
    project.mkdir()
    (project / "tests").mkdir()
    cov.measure_coverage(str(project))
    assert calls, "kein subprocess-Aufruf"
    for env in calls:
        assert env is not None, "env nicht uebergeben"
        assert "PYTHONPATH" not in env and "VIRTUAL_ENV" not in env


# ─── R17-C2: Banner-Renderpfad ist read-only ─────────────────────────────────


def test_r17_c2_banner_ruft_kein_cleanup(monkeypatch):
    from plan_follow import coord_state, plan_hooks

    calls: list = []
    monkeypatch.setattr(coord_state, "cleanup_stale_sessions",
                        lambda *a, **k: calls.append("sessions") or 0)
    monkeypatch.setattr(coord_state, "cleanup_stale_locks",
                        lambda *a, **k: calls.append("locks") or 0)
    monkeypatch.setattr(plan_hooks, "_get_coord_snapshot",
                        lambda: {"sessions": {}, "locks": {}, "notifs": [], "my_sid": "x"})
    plan_hooks._build_coordination_banner()
    assert calls == []


# ─── R17-C3: pre_llm_call ohne Plan drosselt das Housekeeping ────────────────


def test_r17_c3_pre_llm_ohne_plan_housekeeping_gedrosselt(monkeypatch):
    from plan_follow import plan_hooks

    monkeypatch.setattr(plan_hooks.plan_core, "get_current_task_fresh", lambda sid: None)
    heartbeats: list = []

    def due(sid):
        heartbeats.append(sid)
        return len(heartbeats) == 1

    monkeypatch.setattr(plan_hooks, "_heartbeat_due", due)
    housekeep: list = []
    monkeypatch.setattr(plan_hooks, "_do_coordination_housekeeping",
                        lambda cur=None, session_id="": housekeep.append(session_id) or 0)
    monkeypatch.setattr(plan_hooks, "_epilogue_lines", lambda *a, **k: [])
    monkeypatch.setattr(plan_hooks, "_nudge_lines", lambda *a, **k: [])

    for _ in range(3):
        plan_hooks._on_pre_llm_call_impl(session_id="idle-x", platform="cli")
    assert len(heartbeats) == 3
    assert len(housekeep) == 1


# ─── R17-C4: on_session_finalize isoliert den Plan-Save ──────────────────────


def test_r17_c4_finalize_save_fehler_bricht_cleanup_nicht_ab(monkeypatch):
    from plan_follow import coord_state, plan_hooks

    sid = _new_id("s-fin")
    coord_state.register_session(sid, plan_id="p-fin", goal="g")
    coord_state.acquire_lock("/tmp/file-x", sid)
    assert coord_state.get_locks_by_session(sid), "Lock nicht akquiriert"

    monkeypatch.setattr(plan_hooks, "_hook_active_plan",
                        lambda: {"plan_id": "p-fin", "tasks": {}})

    def boom(plan):
        raise RuntimeError("simulierter save-Fehler")

    monkeypatch.setattr(plan_hooks.plan_core, "_save_plan", boom)
    plan_hooks.on_session_finalize(session_id=sid)
    assert coord_state.get_session(sid) is None, "Session nicht unregistriert"
    assert not coord_state.get_locks_by_session(sid), "Lock nicht freigegeben"
