"""Regressionstests Bug-Hunt Runde 17 (2026-12-24), Welle 1 — die drei P1.

R17-A1  Verify-Dedupe nahm einen alten gruenen Gate-Lauf an, obwohl der
        verify-Command (state.verify bzw. task.verify) geaendert war.
R17-A2  stage op=back entwertete das plan_follow-review_result nicht → das
        naechste Review-Gate meldete „plan_follow review_result=pass".
R17-C1  MCP set_plan_status schrieb mit expliziter plan_id ohne expected_sig →
        fremde Parallel-Updates gingen verloren.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import pytest
from plan_follow import plan_core
from plan_follow.plan_stage import gates
from plan_follow.plan_stage.tool import stage_tool


@pytest.fixture(autouse=True)
def _stage_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(tmp_path / "stage-plans"))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)
    yield


@pytest.fixture()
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


def _call(**args):
    return json.loads(stage_tool(args))


def _state_path(plan_id: str, task_id: str):
    return os.path.join(os.environ["STAGE_GATE_DATA_DIR"], plan_id, task_id, "state.json")


def _read_state(plan_id: str, task_id: str) -> dict:
    with open(_state_path(plan_id, task_id), encoding="utf-8") as fh:
        return json.load(fh)


# ─── R17-A1: Verify-Dedupe an den verify-Command binden ──────────────────────


def _green_verify_state(repo, verify: str = "true", cmd: str = "true") -> dict:
    fingerprint = gates.tree_fingerprint(str(repo), ["a.py"], [], None)
    return {
        "task_id": "t1", "stage": "verify", "stages": ["implement", "verify", "review"],
        "status": "active", "verify": verify, "repo": str(repo), "files": ["a.py"],
        "globs": [], "base_head": None,
        "gates": {"verify": {
            "status": "pass", "reason": "verify exit 0",
            "evidence": {"cmd": cmd, "exit": 0}, "fingerprint": fingerprint,
        }},
    }


def test_r17_a1_dedupe_gilt_nur_fuer_den_gelaufenen_cmd(repo):
    state = _green_verify_state(repo, verify="true", cmd="true")
    assert gates.cached_verify_pass(state) is not None
    state["verify"] = "false"
    assert gates.cached_verify_pass(state) is None


def test_r17_a1_dedupe_lehnt_eintrag_ohne_cmd_ab(repo):
    state = _green_verify_state(repo, verify="true", cmd="true")
    state["gates"]["verify"]["evidence"] = {"exit": 0}
    assert gates.cached_verify_pass(state) is None


def test_r17_a1_complete_nach_verify_aenderung_erzwingt_neuen_lauf(repo):
    from plan_follow.plan_tools import plan_complete_tool, plan_create_tool, plan_update_tool

    pid = "r17a1-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "a1", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "Fix", "kind": "chore", "files": ["a.py"],
                   "verify": "test -f a.py"}],
    })
    (repo / "a.py").write_text("x = 2\n")
    for _ in range(6):
        result = _call(op="gate", plan_id=pid, task_id="T1")
        assert result.get("ok") is True and result.get("status") == "pass", result
        if _read_state(pid, "T1").get("gates", {}).get("verify", {}).get("status") == "pass":
            break
    state = _read_state(pid, "T1")
    assert state["gates"].get("verify", {}).get("status") == "pass", state.get("gates")
    assert state.get("verify") == "test -f a.py"

    changed = plan_update_tool({"plan_id": pid, "task_id": "T1", "changes": {"verify": "false"}})
    assert "updated" in str(changed).lower() or "verify" in str(changed)
    assert plan_core._load_plan(pid)["tasks"]["T1"]["verify"] == "false"

    plan_complete_tool({"task_id": "T1", "auto_verify": True, "skip_review": True})
    task = plan_core._load_plan(pid)["tasks"]["T1"]
    assert task["status"] != "completed", (
        "Task wurde completed, obwohl task.verify nach dem gruenen Gate geaendert wurde"
    )


# ─── R17-A2: stage op=back invalidiert plan_follow review_result ─────────────


def _write_notes(plan_id: str, task_id: str, text: str = "notes: a.py\n") -> None:
    path = os.path.join(os.environ["STAGE_GATE_DATA_DIR"], plan_id, task_id, "NOTES.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _finde_stufe_bis_review(plan_id: str, task_id: str, repo) -> None:
    """Stage-State ueber understand/implement/verify bis review durchspielen (manuell)."""
    _write_notes(plan_id, task_id)
    assert _call(op="gate", plan_id=plan_id, task_id=task_id, advance=False)["status"] == "pass"
    assert _call(op="advance", plan_id=plan_id, task_id=task_id)["ok"] is True
    (repo / "a.py").write_text("x = 2\n")
    assert _call(op="gate", plan_id=plan_id, task_id=task_id, advance=False)["status"] == "pass"
    assert _call(op="advance", plan_id=plan_id, task_id=task_id)["ok"] is True
    assert _call(op="gate", plan_id=plan_id, task_id=task_id, advance=False)["status"] == "pass"
    assert _call(op="advance", plan_id=plan_id, task_id=task_id)["ok"] is True
    assert _read_state(plan_id, task_id)["stage"] == "review"


def test_r17_a2_back_entwertet_plan_follow_review_result(repo):
    from plan_follow.plan_tools import plan_create_tool
    from plan_follow.tools.review import save_review_result

    pid = "r17a2-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "a2", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
                   "verify": "test -f a.py", "review_profile": "unit-test"}],
    })
    _finde_stufe_bis_review(pid, "T1", repo)
    assert save_review_result("T1", {"passed": True, "status": "passed",
                                     "issues": [], "summary": "ok"}) is True
    assert _call(op="gate", plan_id=pid, task_id="T1", advance=False)["status"] == "pass"

    back = _call(op="back", plan_id=pid, task_id="T1", reason="findings")
    assert back["ok"] is True
    assert back.get("review_result_invalidated") is True
    task = plan_core._load_plan(pid)["tasks"]["T1"]
    assert "review_result" not in task, "alter Review bleibt nach back gueltig"
    assert task["review_invalidated"]["reason"] == "stage_back"

    for _ in range(2):
        assert _call(op="advance", plan_id=pid, task_id="T1",
                     force_reason="rework")["ok"] is True
    gate = _call(op="gate", plan_id=pid, task_id="T1")
    assert gate["ok"] is True and gate["status"] == "fail", gate


def test_r17_a2_back_ohne_review_result_meldet_false(repo):
    from plan_follow.plan_tools import plan_create_tool

    pid = "r17a2b-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "a2b", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
                   "verify": "test -f a.py", "review_profile": "unit-test"}],
    })
    _finde_stufe_bis_review(pid, "T1", repo)
    back = _call(op="back", plan_id=pid, task_id="T1", reason="findings")
    assert back["ok"] is True and back.get("review_result_invalidated") is False


# ─── R17-C1: MCP set_plan_status konfliktgeschuetzt ──────────────────────────


def test_r17_c1_mcp_set_plan_status_erkennt_paralleles_update(monkeypatch):
    from plan_follow import mcp_server
    from plan_follow.plan_tools import plan_create_tool
    from plan_follow.tools import base as base_mod

    pid = "r17c1-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "c1", "plan_id": pid, "repo": str(base_mod.resolve_plans_dir()),
        "tasks": [
            {"id": "T1", "name": "A", "kind": "chore", "files": ["a.py"],
             "verify": "test -f a.py"},
            {"id": "T2", "name": "B", "kind": "chore", "files": ["b.py"],
             "verify": "test -f b.py"},
        ],
    })
    # Ein anderer Plan ist aktiv (sonst deckt STATE.active_plan_sig den Konflikt
    # auch ohne expected_sig ab — der Bug betrifft den expliziten fremden Plan).
    plan_create_tool({
        "goal": "other", "plan_id": pid + "-other",
        "repo": str(base_mod.resolve_plans_dir()),
        "tasks": [{"id": "X1", "name": "X", "kind": "chore", "files": ["x.py"],
                   "verify": "test -f x.py"}],
    })
    plan_file = base_mod.resolve_plans_dir() / f"{pid}.json"
    original_load = plan_core._load_plan
    first = {"done": False}

    def load_mit_fremdschreiber(plan_id):
        plan = original_load(plan_id)
        if not first["done"]:
            first["done"] = True
            disk = json.loads(plan_file.read_text(encoding="utf-8"))
            disk["tasks"]["T1"]["status"] = "completed"
            plan_file.write_text(
                json.dumps(disk, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        return plan

    monkeypatch.setattr(plan_core, "_load_plan", load_mit_fremdschreiber)
    try:
        out = json.loads(mcp_server.set_plan_status("T2", "aborted", plan_id=pid))
    finally:
        monkeypatch.setattr(plan_core, "_load_plan", original_load)
    disk = json.loads(plan_file.read_text(encoding="utf-8"))
    assert out["success"] is False, out
    assert disk["tasks"]["T1"]["status"] == "completed", "fremdes Update ueberschrieben"
    assert disk["tasks"]["T2"]["status"] != "aborted"


def test_r17_c1_mcp_set_plan_status_ohne_konflikt_speichert(repo):
    from plan_follow import mcp_server
    from plan_follow.plan_tools import plan_create_tool

    pid = "r17c1b-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "c1b", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "A", "kind": "chore", "files": ["a.py"],
                   "verify": "test -f a.py"}],
    })
    out = json.loads(mcp_server.set_plan_status("T1", "aborted", plan_id=pid))
    assert out["success"] is True, out
    assert plan_core._load_plan(pid)["tasks"]["T1"]["status"] == "aborted"
