"""0.8.26: verify-Kommando bleibt bei plan_update synchron (Stage-State).

Regression: plan_update aenderte task.verify, sync_stage_state/apply_update
behielt aber den alten State-Befehl (by=update-Verhalten "nur setzen wenn
leer") — das verify-Gate fuhr bis plan_complete den ALTEN Befehl, erst
R18-A2 richtete den State beim Abschluss aus. Jetzt uebernimmt der Sync-Pfad
(by="sync") den Plan-Befehl und verwirft das alte verify-Gate; stage op=restart
nimmt den Plan-Befehl statt dem archivierten State-Wert.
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
    (root / "b.py").write_text("y = 2\n")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    return root


def _create_plan(repo, verify: str) -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = "verify-sync-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "verify sync", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "T1", "kind": "fix", "files": ["a.py"],
                   "verify": verify, "review_profile": "unit-test"}],
    })
    return pid


def _state(stage_dir, pid: str, tid: str = "T1") -> dict:
    return json.loads((stage_dir / pid / tid / "state.json").read_text(encoding="utf-8"))


def test_apply_update_sync_setzt_verify_und_verwirft_gate():
    from plan_follow.plan_stage import state as stage_state
    from plan_follow.plan_stage.state import create_state

    st = create_state(
        "t1", plan_id="p", grade="M", goal="g", files=["a.py"],
        globs=[], verify="pytest alt", repo="/repo", status="active",
    )
    st["stage"] = "verify"
    st["gates"] = {"verify": {"status": "pass", "reason": "verify exit 0",
                              "evidence": {"cmd": "pytest alt"}}}
    st["stale"] = True
    st["stale_reason"] = "alt"
    res = stage_state.apply_update(st, verify="pytest neu", by="sync")
    assert res["changed"] is True
    assert "verify aktualisiert" in res["applied"]
    assert st["verify"] == "pytest neu"
    assert "verify" not in st["gates"]
    assert st["stale"] is False and st["stale_reason"] is None
    assert st["history"][-1]["by"] == "sync"


def test_apply_update_explizit_bleibt_monoton():
    from plan_follow.plan_stage import state as stage_state
    from plan_follow.plan_stage.state import create_state

    st = create_state(
        "t1", plan_id="p", grade="M", goal="g", files=["a.py"],
        globs=[], verify="pytest alt", repo="/repo", status="active",
    )
    st["gates"] = {"verify": {"status": "pass", "reason": "ok", "evidence": {}}}
    res = stage_state.apply_update(st, verify="pytest neu", by="update")
    assert res["changed"] is False
    assert st["verify"] == "pytest alt"
    assert "verify" in st["gates"]
    assert any("nur setzen wenn leer" in note for note in res["ignored"])


def test_plan_update_sync_verify_in_stage_state(stage_env, repo):
    from plan_follow.tools.task_update import plan_update_tool

    pid = _create_plan(repo, "test -f a.py")
    st_before = _state(stage_env, pid)
    assert st_before["verify"] == "test -f a.py"
    # Gruenes verify-Gate mit ALTEM Befehl simulieren
    path = stage_env / pid / "T1" / "state.json"
    st_before["stage"] = "verify"
    st_before["gates"] = {"verify": {"status": "pass", "reason": "verify exit 0",
                                     "evidence": {"cmd": "test -f a.py"}}}
    path.write_text(json.dumps(st_before), encoding="utf-8")

    out = plan_update_tool({"plan_id": pid, "task_id": "T1",
                            "changes": {"verify": "test -f b.py"}})
    assert isinstance(out, str) and out.strip()
    st_after = _state(stage_env, pid)
    assert st_after["verify"] == "test -f b.py"
    assert "verify" not in (st_after.get("gates") or {})
    assert st_after["stale"] is False


def test_restart_uebernimmt_plan_verify(stage_env, repo, monkeypatch):
    from plan_follow import plan_core
    from plan_follow.plan_stage.tool import stage_tool

    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(plan_core.PLANS_DIR))
    pid = _create_plan(repo, "test -f a.py")
    path = stage_env / pid / "T1" / "state.json"
    # State traegt veraltetes verify; Plan wird direkt geaendert (ohne Sync-Pfad)
    st = _state(stage_env, pid)
    st["verify"] = "pytest alt"
    path.write_text(json.dumps(st), encoding="utf-8")
    plan = plan_core._load_plan(pid)
    plan["tasks"]["T1"]["verify"] = "pytest neu"
    plan_core._save_plan(plan)

    out = json.loads(stage_tool({"op": "abort", "plan_id": pid, "task_id": "T1",
                                 "reason": "Neustart"}))
    assert out.get("ok") is True, out
    res = json.loads(stage_tool({"op": "restart", "plan_id": pid, "task_id": "T1"}))
    assert res.get("ok") is True, res
    st_new = _state(stage_env, pid)
    assert st_new["verify"] == "pytest neu"
