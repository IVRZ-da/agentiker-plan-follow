"""R16 Welle 2 — Regressionstests für C1, C2, B8, B6, A1, A2 (2026-12-13).

C1  plan_verify meldete ``status="drift_detected"`` und rendert grün.
C2  plan_git_status hardcodierte ``status="ok"``, Repo-Fehler wurden grün.
B8  auto_verify lief ``bash -c`` ohne pipefail — jede Pipeline war grün.
B6  ``plan["status"]="stalled"`` wurde nie zurückgesetzt: letzte Task „Fehlgeschlagen".
A1  Die Register-Adoption prüfte den Fremdbesitz nicht (einzige Lücke der Kette).
A2  ``create_plan`` schrieb kein Session-Register.
"""
import json

from plan_follow import _fmt, coord_state
from plan_follow.tools import auto as auto_mod
from plan_follow.tools import base as base_mod
from plan_follow.tools import git as git_mod
from plan_follow.tools import session_register
from plan_follow.tools import task as task_mod
from plan_follow.tools.state import STATE

TASK = {"id": "a", "name": "A", "files": [], "verify": "", "review_profile": "none"}


def _create(goal: str, tasks: list, **kwargs) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kwargs}))


def _reset_active_state() -> None:
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


def _fremd_plan(pid: str = "p-fremd") -> dict:
    return {
        "plan_id": pid, "goal": "fremd", "created": "2026-12-13T10:00:00Z",
        "plan_version": "1", "repo": "", "current_task": "t1", "status": "active",
        "tasks": {"t1": {"id": "t1", "name": "T", "status": "in_progress",
                         "files": [], "verify": "", "review_profile": "none",
                         "review_result": None, "depends_on": [], "kind": ""}},
    }


# ── C1: drift_detected rendert als Fehlschlag ────────────────────────────────

def test_drift_detected_rendert_als_fehler():
    assert "drift_detected" in _fmt._FAILURE_STATUS
    assert _fmt._payload_failed({"status": "drift_detected"}) is True


# ── C2: plan_git_status aggregiert ───────────────────────────────────────────

def test_git_status_meldet_repo_fehler(tmp_path):
    kein_repo = tmp_path / "kein-repo"
    kein_repo.mkdir()
    _create("git status probe", [TASK], repo=str(kein_repo))
    out = json.loads(git_mod.plan_git_status_tool({}))
    assert out["status"] == "error", out
    # Einzelstatus ist no_git/error — entscheidend ist, dass der Panel-Status
    # nicht mehr hartkodiert "ok" ist.
    assert out["repos"][0]["status"] in ("error", "no_git"), out


# ── B8: pipefail ─────────────────────────────────────────────────────────────

def test_pipefail_macht_pipeline_rot():
    result = auto_mod.auto_verify_task("false | cat", timeout=30)
    assert result["status"] == "failed", result


def test_pipefail_gruene_pipeline_bleibt_gruen():
    result = auto_mod.auto_verify_task("true | cat", timeout=30)
    assert result["status"] == "passed", result


# ── B6: stalled wird beim Abschluss zurückgesetzt ────────────────────────────

def test_abschluss_entfernt_stalled_status():
    created = _create("stall probe", [TASK])
    pid = created["plan_id"]
    plan = base_mod._load_plan(pid)
    plan["status"] = "stalled"
    base_mod._save_plan(plan)
    _reset_active_state()

    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert out.get("status") == "completed", out
    assert base_mod._load_plan(pid).get("status") == "completed"


# ── A2: create_plan schreibt ins Register ────────────────────────────────────

def test_create_plan_schreibt_session_register(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-r16")
    created = _create("register probe", [TASK])
    assert session_register.recall_plan("s-r16") == created["plan_id"]


# ── A1: Register-Adoption prüft Fremdbesitz ──────────────────────────────────

def test_register_adoption_verweigert_fremden_besitz(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base_mod._save_plan(_fremd_plan())
    coord_state.register_session("s-b", plan_id="p-fremd", goal="fremd", cwd=str(tmp_path))
    session_register.remember_plan("p-fremd", session="s-a")
    _reset_active_state()

    assert base_mod._get_active_plan(recover=True) is None


def test_register_adoption_adoptiert_eigenen_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-a")
    base_mod._save_plan(_fremd_plan())
    session_register.remember_plan("p-fremd", session="s-a")
    _reset_active_state()

    plan = base_mod._get_active_plan(recover=True)
    assert plan is not None and plan["plan_id"] == "p-fremd"
