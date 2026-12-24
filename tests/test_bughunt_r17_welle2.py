"""Regressionstests Bug-Hunt Runde 17 (2026-12-24), Welle 2 — Stage-Sicherheit/Zyklus.

R17-A3  Gebundene Session an erledigten/abgebrochenen Task fiel auf den globalen
        active.json-Pointer zurueck (fremde Session lesen/schreiben).
R17-A4  Gebundene task_id wurde auf ein explizit anderes plan_id angewandt.
R17-A5  read_stage_state validierte fremde States nicht (status=done umging die
        Stage-Blockade in plan_complete).
R17-A6  tree_fingerprint ohne Repo war konstant (sha1("")) — stale-Erkennung tot.
R17-A7  stage op=start TOCTOU: parallele Starts ueberschrieben sich, beide ok.
R17-A8  auto_retry wurde bei Stage-Gate-Verify ignoriert.
R17-B3  Stage-Gate-Verify-Fehlschlag invalidierte das review_result nicht.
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


def _new_id(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:8]


def _create_plan(pid: str, tasks: list, repo) -> None:
    """Plan-JSON in die Stage-Plan-Ablage legen (stage_tool liest dort)."""
    from plan_follow.plan_stage.paths import plans_dir

    folder = plans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"plan_id": pid, "goal": f"Ziel {pid}", "repo": str(repo),
               "tasks": {t["id"]: t for t in tasks}}
    (folder / f"{pid}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _task(tid: str = "T1") -> dict:
    return {"id": tid, "name": f"Fix {tid}", "kind": "fix", "files": ["a.py"],
            "verify": "test -f a.py"}


def _stage(args: dict, **kwargs) -> dict:
    return json.loads(stage_tool(args, **kwargs))


# ─── R17-A3/A4: Session-Bindungs-Guards im stage_tool ────────────────────────


def test_r17_a3_gebundene_session_inaktiv_faellt_nicht_auf_pointer(repo):
    pid = _new_id("r17a3")
    _create_plan(pid, [_task("T1"), _task("T2")], repo)
    started = _stage({"op": "start", "plan_id": pid, "task_id": "T1"}, conversation_id="sess-a")
    assert started["ok"] is True, started
    aborted = _stage({"op": "abort", "reason": "erledigt"}, conversation_id="sess-a")
    assert aborted["ok"] is True, aborted
    started_b = _stage({"op": "start", "plan_id": pid, "task_id": "T2"}, conversation_id="sess-b")
    assert started_b["ok"] is True, started_b

    out = _stage({"op": "current"}, conversation_id="sess-a")
    assert out["ok"] is False, out
    assert "nicht mehr aktiv" in out["error"]
    # op=status bleibt erlaubt (Uebersicht, kein Task-Zugriff)
    listed = _stage({"op": "status", "plan_id": pid}, conversation_id="sess-a")
    assert listed["ok"] is True, listed


def test_r17_a4_gebundene_task_id_nicht_auf_fremdes_plan_id(repo):
    p1 = _new_id("r17a4a")
    p2 = _new_id("r17a4b")
    _create_plan(p1, [_task("T1")], repo)
    _create_plan(p2, [_task("U1")], repo)
    started = _stage({"op": "start", "plan_id": p1, "task_id": "T1"}, conversation_id="sess-x")
    assert started["ok"] is True, started

    out = _stage({"op": "current", "plan_id": p2}, conversation_id="sess-x")
    assert out["ok"] is False, out
    assert "gebunden" in out["error"]

    cur = _stage({"op": "current"}, conversation_id="sess-x")
    assert cur["ok"] is True, cur
    assert cur.get("plan_id") == p1 and cur.get("task_id") == "T1"


# ─── R17-A5: read_stage_state validiert ──────────────────────────────────────


def test_r17_a5_read_stage_state_validiert_manipulierten_state(tmp_path):
    from plan_follow import plan_stage_bridge as bridge

    pid = _new_id("r17a5")
    path = tmp_path / "stage-data" / pid / "T1" / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "task_id": "T1", "plan_id": pid, "status": "done", "stage": "review",
    }), encoding="utf-8")
    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state(pid, "T1")


# ─── R17-A6: tree_fingerprint ohne Repo ──────────────────────────────────────


def test_r17_a6_fingerprint_ohne_repo_reagiert_auf_dateiaenderung(tmp_path):
    target = tmp_path / "decl.py"
    target.write_text("x = 1\n", encoding="utf-8")
    fp1 = gates.tree_fingerprint(None, [str(target)], [], None)
    target.write_text("x = 2\n", encoding="utf-8")
    fp2 = gates.tree_fingerprint(None, [str(target)], [], None)
    assert fp1 != fp2


def test_r17_a6_fingerprint_ohne_repo_und_ohne_dateien_bleibt_stabil(tmp_path):
    assert gates.tree_fingerprint(None, [], [], None) == gates.tree_fingerprint(
        str(tmp_path / "fehlt"), [], [], None
    )


# ─── R17-A7: stage op=start TOCTOU ───────────────────────────────────────────


def test_r17_a7_paralleler_start_nur_ein_erfolg(tmp_path):
    import threading

    pid = _new_id("r17a7")
    _create_plan(pid, [_task("T1")], tmp_path)
    barrier = threading.Barrier(2)
    results: list = []

    def run():
        barrier.wait()
        results.append(json.loads(stage_tool({"op": "start", "plan_id": pid, "task_id": "T1"})))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok = [r for r in results if r.get("ok")]
    errs = [r for r in results if not r.get("ok")]
    assert len(ok) == 1 and len(errs) == 1, results
    assert "existiert bereits" in errs[0]["error"]


# ─── R17-A8/B3: Stage-Gate-Verify: auto_retry + Review-Invalidierung ─────────


def test_r17_a8_b3_stage_verify_fehler_retried_und_invalidiert_review(repo, monkeypatch):
    import time

    import plan_follow.plan_stage.gates as gates_mod
    from plan_follow import plan_stage_bridge as bridge
    from plan_follow.plan_tools import plan_complete_tool, plan_create_tool, plan_update_tool
    from plan_follow.tools.review import save_review_result

    monkeypatch.setattr(time, "sleep", lambda *_: None)
    pid = _new_id("r17a8")
    plan_create_tool({
        "goal": "a8", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
                   "verify": "test -f a.py", "review_profile": "unit-test"}],
    })
    plan_update_tool({"plan_id": pid, "task_id": "T1", "changes": {"verify": "false"}})
    state = bridge.read_stage_state(pid, "T1")
    assert state is not None
    state.update({
        "stage": "verify", "grade": "M", "status": "active",
        "stages": ["understand", "implement", "verify", "review"],
        "verify": "false", "repo": str(repo), "files": ["a.py"], "gates": {},
    })
    bridge.save_stage_state(state)
    assert save_review_result("T1", {"passed": True, "status": "passed",
                                     "issues": [], "summary": "ok"}) is True

    calls = {"n": 0}
    orig = gates_mod._verify_gate

    def counting(st):
        calls["n"] += 1
        return orig(st)

    monkeypatch.setattr(gates_mod, "_verify_gate", counting)
    out = plan_complete_tool({"task_id": "T1", "auto_verify": True, "auto_retry": 2,
                              "skip_review": True})
    task = plan_core._load_plan(pid)["tasks"]["T1"]
    assert calls["n"] == 3, "1 Lauf + 2 Retries erwartet"
    assert "Verify rot" in out or "auto-verify failed" in out.lower()
    assert task["status"] != "completed"
    assert task["verify_last"]["exit"] == 1
    assert "review_result" not in task
    assert task["review_invalidated"]["reason"] == "verify_failed"
