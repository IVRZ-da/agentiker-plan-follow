"""Regressionstests Bug-Hunt Runde 18 (plan_follow 0.8.19, Hunt-Session bed6ed4c-3f7).

- R18-A1: plan_for_write nutzt das Session-Register (Review landet im eigenen Plan).
- R18-A2: verify-Drift im Stage-State (apply_update + _stage_verify_for_complete).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
import uuid

import pytest


def _fake_gateway(monkeypatch, value: str):
    """Minimal-``gateway.session_context`` mit fester Session-ID (wie test_r16_session_register)."""

    class _Ctx:
        def get_session_env(self, name, default=""):
            return value if name == "HERMES_SESSION_ID" else default

    pkg = types.ModuleType("gateway")
    pkg.session_context = _Ctx()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gateway", pkg)
    monkeypatch.setitem(sys.modules, "gateway.session_context", pkg.session_context)


@pytest.fixture
def reg(monkeypatch):
    from plan_follow.tools import session_register

    monkeypatch.setattr(session_register, "_letzte_pruenung", 0.0, raising=False)
    return session_register


@pytest.fixture
def stage_env(tmp_path, monkeypatch):
    """Stage-States in ein tmp-Verzeichnis; GIT_* aus dem Pre-Commit-Hook entfernen."""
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


def _task(task_id: str = "t1", **over):
    task = {
        "id": task_id,
        "name": f"Task {task_id}",
        "files": [],
        "verify": "",
        "review_profile": "unit-test",
        "status": "pending",
    }
    task.update(over)
    return task


def _write_plan(plan_id: str, *, current_task: str | None = "t1", status: str = "active",
                task_id: str = "t1") -> dict:
    from plan_follow import plan_core

    plan = {
        "plan_id": plan_id,
        "goal": f"Ziel von {plan_id}",
        "status": status,
        "current_task": current_task,
        "tasks": {task_id: _task(task_id, status="in_progress")},
    }
    (plan_core.PLANS_DIR / f"{plan_id}.json").write_text(json.dumps(plan), encoding="utf-8")
    return plan


def _load_disk(plan_id: str) -> dict:
    from plan_follow import plan_core

    return json.loads((plan_core.PLANS_DIR / f"{plan_id}.json").read_text(encoding="utf-8"))


def _stage_state(stage_dir, plan_id: str, task_id: str) -> dict:
    return json.loads((stage_dir / plan_id / task_id / "state.json").read_text(encoding="utf-8"))


# ─── R18-A1: plan_for_write nutzt das Session-Register ───────────────────────


def test_r18_a1_plan_for_write_nimmt_register_plan_statt_disk_scan(reg, monkeypatch):
    """Frischprozess: Register zeigt auf A, der Disk-Scan wuerde B (neuester) waehlen."""
    from plan_follow.tools import base

    _write_plan("plan-a")
    _write_plan("plan-b")
    _fake_gateway(monkeypatch, "s-a")
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._reset_cache()
    reg.remember_plan("plan-a")

    plan = base.plan_for_write()
    assert plan is not None, "plan_for_write hat den eigenen Register-Plan nicht gefunden"
    assert plan["plan_id"] == "plan-a", f"fremder Plan {plan['plan_id']} adoptiert"
    assert base.STATE.active_plan_id == "plan-a"


def test_r18_a1_save_review_result_landet_im_eigenen_plan(reg, monkeypatch):
    """save_review_result (ueber mutate_task -> plan_for_write) schreibt in A, nicht in B."""
    from plan_follow import plan_core
    from plan_follow.tools import base

    _write_plan("plan-a")
    _write_plan("plan-b")
    _fake_gateway(monkeypatch, "s-a")
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._reset_cache()
    reg.remember_plan("plan-a")

    ok = plan_core.save_review_result("t1", {"status": "passed", "summary": "ok A"})
    assert ok is True, "save_review_result scheiterte trotz eigenem Register-Plan"

    a = _load_disk("plan-a")["tasks"]["t1"].get("review_result") or {}
    b = _load_disk("plan-b")["tasks"]["t1"].get("review_result") or {}
    assert a.get("status") == "passed", "Review fehlt im eigenen Plan A"
    assert a.get("summary") == "ok A"
    assert not b, f"Review landete im fremden Plan B: {b}"
    assert base.STATE.active_plan_id == "plan-a"


def test_r18_a1_register_plan_fremder_besitz_wird_nicht_adoptiert(reg, monkeypatch):
    """Register zeigt auf einen Plan, den eine lebende Session haelt -> keine Adoption."""
    from plan_follow import coord_state
    from plan_follow.tools import base

    _write_plan("plan-a")
    _fake_gateway(monkeypatch, "s-a")
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base._reset_cache()
    reg.remember_plan("plan-a")
    # lebende Session s-b haelt plan-a (Besitz-Check greift)
    coord_state.register_session("s-b", plan_id="plan-a", goal="fremd")
    base._reset_cache()

    assert base.plan_for_write() is None
    assert base.STATE.active_plan_id is None


# ─── R18-A2: verify-Drift im Stage-State ─────────────────────────────────────


def _create_verify_plan(repo, verify: str, *, kind: str = "chore") -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = "r18a2-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "a2", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "Fix", "kind": kind, "files": ["a.py"], "verify": verify}],
    })
    return pid


def _gate(plan_id: str, task_id: str = "T1") -> dict:
    from plan_follow.plan_stage.tool import stage_tool

    return json.loads(stage_tool({"op": "gate", "plan_id": plan_id, "task_id": task_id}))


def test_r18_a2_verify_aenderung_fuehrt_nach_rotem_gate_zum_neuen_lauf(stage_env, repo):
    """plan_update verify 'rot'->'true': plan_complete richtet aus und faehrt den NEUEN Befehl."""
    from plan_follow import plan_core
    from plan_follow.plan_tools import plan_complete_tool, plan_update_tool

    pid = _create_verify_plan(repo, "test -f missing")
    (repo / "a.py").write_text("x = 2\n")

    g = _gate(pid)
    assert g.get("ok") is True and g.get("status") == "pass", g
    st = _stage_state(stage_env, pid, "T1")
    assert st["stage"] == "verify", "Grade-S-auto-advance nach implement erwartet"

    out = plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] != "completed", out
    st = _stage_state(stage_env, pid, "T1")
    assert (st.get("gates", {}).get("verify") or {}).get("status") == "fail"

    ch = plan_update_tool({"plan_id": pid, "task_id": "T1", "changes": {"verify": "true"}})
    assert "updated" in str(ch).lower(), ch
    # 0.8.26: Sync uebernimmt den Plan-Befehl sofort und verwirft das alte verify-Gate.
    st_after_update = _stage_state(stage_env, pid, "T1")
    assert st_after_update["verify"] == "true"
    assert "verify" not in (st_after_update.get("gates") or {})

    # plan_complete laesst das Gate mit dem NEUEN Befehl laufen.
    plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] == "completed"
    st = _stage_state(stage_env, pid, "T1")
    assert st["verify"] == "true"
    ev = (st.get("gates", {}).get("verify") or {}).get("evidence") or {}
    assert ev.get("cmd") == "true", ev


def test_r18_a2_drift_ohne_sync_wird_in_complete_ausgerichtet(stage_env, repo):
    """Plan-Datei direkt geaendert (kein Sync): plan_complete richtet den State aus."""
    from plan_follow import plan_core
    from plan_follow.plan_tools import plan_complete_tool

    pid = _create_verify_plan(repo, "test -f missing")
    (repo / "a.py").write_text("x = 2\n")
    assert _gate(pid).get("status") == "pass"
    plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] != "completed"

    # Drift ohne plan_update/Sync: nur die Plan-Datei auf den korrigierten Befehl setzen
    plan = plan_core._load_plan(pid)
    plan["tasks"]["T1"]["verify"] = "true"
    plan_core._save_plan(plan)
    st = _stage_state(stage_env, pid, "T1")
    assert st["verify"] == "test -f missing"

    plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] == "completed"
    assert _stage_state(stage_env, pid, "T1")["verify"] == "true"


def test_r18_a2_geaendertes_verify_nach_gruenem_gate_erzwingt_neuen_lauf(stage_env, repo):
    """Gruenes verify-Gate fuer 'true' deckt einen spaeteren Befehl 'false' nicht."""
    from plan_follow import plan_core
    from plan_follow.plan_tools import plan_complete_tool, plan_update_tool

    pid = _create_verify_plan(repo, "test -f a.py")
    (repo / "a.py").write_text("x = 2\n")
    assert _gate(pid).get("status") == "pass"
    assert _gate(pid).get("status") == "pass", "verify-Gate gruen"
    st = _stage_state(stage_env, pid, "T1")
    assert (st.get("gates", {}).get("verify") or {}).get("status") == "pass"
    assert st["status"] == "done", "Grade-S-auto-advance nach gruenem verify erwartet"

    plan_update_tool({"plan_id": pid, "task_id": "T1", "changes": {"verify": "false"}})
    plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] != "completed", (
        "Task completed, obwohl der geaenderte verify-Befehl nie gruen lief"
    )


# ─── R18-A3: validate_state Typ-Guard + Bindungspfad ─────────────────────────


def test_r18_a3_validate_state_meldet_typfehler_als_stageerror():
    """grade/status/stage mit falschem Typ -> StageError, nie TypeError."""
    from plan_follow.plan_stage.state import StageError, create_state, validate_state

    def gut():
        return create_state("T1", plan_id="p-a3", grade="M")

    validate_state(gut())
    for feld, wert in (("grade", []), ("grade", {"m": "M"}), ("status", {}), ("stage", 123)):
        st = gut()
        st[feld] = wert
        with pytest.raises(StageError):
            validate_state(st)


def test_r18_a3_kaputter_state_laesst_plan_complete_und_stage_tool_nicht_crashen(stage_env, repo):
    from plan_follow import plan_stage_bridge as bridge
    from plan_follow.plan_stage import state as stage_state
    from plan_follow.plan_stage.tool import stage_tool
    from plan_follow.plan_tools import plan_complete_tool

    pid = _create_verify_plan(repo, "test -f a.py")
    path = stage_env / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    st["grade"] = []
    path.write_text(json.dumps(st), encoding="utf-8")

    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state(pid, "T1")

    out = plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    assert isinstance(out, str) and out.strip(), "plan_complete lieferte keine Antwort"
    assert "T1" in out or "Stage" in out or "error" in out.lower()

    cur = json.loads(stage_tool({"op": "current", "plan_id": pid, "task_id": "T1"}))
    assert cur.get("ok") is False, cur

    stage_state.bind_session(("S-BOUND", None), pid, "T1")
    gebunden = json.loads(stage_tool({"op": "current"}, conversation_id="S-BOUND"))
    assert gebunden.get("ok") is False, gebunden


def test_r18_a3_list_states_ueberspringt_kaputten_state(stage_env, repo):
    from plan_follow.plan_stage.state import list_states

    pid = _create_verify_plan(repo, "test -f a.py")
    path = stage_env / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    st["status"] = {}
    path.write_text(json.dumps(st), encoding="utf-8")

    treffer = [s for s in list_states() if s.get("task_id") == "T1" and s.get("plan_id") == pid]
    assert treffer == [], "kaputter State taucht in list_states auf"


# ─── R18-A4: back invalidiert review_result immer ────────────────────────────


def _create_plan_tool(repo, *, kind: str, review_profile: str, verify: str = "test -f a.py") -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = "r18a4-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "a4", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "T1", "kind": kind, "files": ["a.py"],
                   "verify": verify, "review_profile": review_profile}],
    })
    return pid


def _set_review_result(plan_id: str) -> None:
    from plan_follow import plan_core

    plan = plan_core._load_plan(plan_id)
    plan["tasks"]["T1"]["review_result"] = {
        "status": "passed", "passed": True, "issues": [], "summary": "ok",
    }
    plan_core._save_plan(plan)


def test_r18_a4_back_auf_review_entwertet_review_result(stage_env, repo):
    """Grade L: back release->review (Ziel = review) entwertet das alte Review."""
    from plan_follow import plan_core
    from plan_follow.plan_stage.tool import stage_tool

    pid = _create_plan_tool(repo, kind="release", review_profile="full")
    path = stage_env / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    assert st["grade"] == "L" and "review" in st["stages"], st.get("stages")
    st["stage"] = "release"
    st["status"] = "active"
    st["gates"] = {
        "review": {"status": "pass", "reason": "ok", "evidence": {}},
        "release": {"status": "pass", "reason": "ok", "evidence": {}},
    }
    path.write_text(json.dumps(st), encoding="utf-8")
    _set_review_result(pid)
    (path.parent / "REVIEW.md").write_text("Verdict: pass\n", encoding="utf-8")

    back = json.loads(stage_tool({
        "op": "back", "plan_id": pid, "task_id": "T1", "target": "review",
        "reason": "release gate rot",
    }))
    assert back.get("ok") is True, back
    assert back.get("review_result_invalidated") is True, back
    t = plan_core._load_plan(pid)["tasks"]["T1"]
    assert "review_result" not in t, "altes Review-Ergebnis steht noch im Plan"
    assert (t.get("review_invalidated") or {}).get("reason") == "stage_back"


def test_r18_a4_back_auf_grade_s_entwertet_review_result(stage_env, repo):
    """Grade S (keine review-Stufe): back verify->implement entwertet das Review."""
    from plan_follow import plan_core
    from plan_follow.plan_stage.tool import stage_tool

    pid = _create_plan_tool(repo, kind="chore", review_profile="none")
    path = stage_env / pid / "T1" / "state.json"
    st = json.loads(path.read_text(encoding="utf-8"))
    assert st["grade"] == "S" and "review" not in st["stages"], st.get("stages")
    (repo / "a.py").write_text("x = 2\n")
    g = json.loads(stage_tool({"op": "gate", "plan_id": pid, "task_id": "T1"}))
    assert g.get("ok") is True and g.get("status") == "pass", g
    assert json.loads(path.read_text(encoding="utf-8"))["stage"] == "verify", g
    _set_review_result(pid)

    back = json.loads(stage_tool({
        "op": "back", "plan_id": pid, "task_id": "T1", "reason": "implement zurueck",
    }))
    assert back.get("ok") is True, back
    assert back.get("review_result_invalidated") is True, back
    t = plan_core._load_plan(pid)["tasks"]["T1"]
    assert "review_result" not in t, "altes Review-Ergebnis steht noch im Plan"


def test_r18_a4_back_ohne_review_result_meldet_false(stage_env, repo):
    from plan_follow.plan_stage.tool import stage_tool

    pid = _create_plan_tool(repo, kind="chore", review_profile="none")
    (repo / "a.py").write_text("x = 2\n")
    g = json.loads(stage_tool({"op": "gate", "plan_id": pid, "task_id": "T1"}))
    assert g.get("ok") is True and g.get("status") == "pass", g
    back = json.loads(stage_tool({
        "op": "back", "plan_id": pid, "task_id": "T1", "reason": "zurueck",
    }))
    assert back.get("ok") is True, back
    assert back.get("review_result_invalidated") is False, back
