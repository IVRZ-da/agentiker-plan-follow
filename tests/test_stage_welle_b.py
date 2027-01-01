"""Welle B1 (2027-01-01): skip_review-Begruendungspflicht + Gesamt-Review am Plan-Ende.

Grundlage: Analyse references/stage-analyse-2027-01.md (B4) — 1.916 von 2.904
plan_complete-Aufrufen mit skip_review=true, 1.741 ohne Begruendung.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import pytest
from plan_follow import plan_core
from plan_follow.plan_tools import plan_complete_tool, plan_create_tool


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


def _task(task_id: str, *, stage: bool = False) -> dict:
    return {
        "id": task_id, "name": f"Fix {task_id}", "kind": "fix", "stage": stage,
        "files": ["a.py"], "verify": "test -f a.py", "review_profile": "unit-test",
    }


def _mk_plan(repo, tasks: list[dict]) -> str:
    pid = "welleb-" + uuid.uuid4().hex[:8]
    out = json.loads(plan_create_tool({
        "goal": "Welle B Tests", "plan_id": pid, "repo": str(repo), "tasks": tasks,
    }))
    assert out.get("status") in ("created", "warning"), out
    return pid


def _complete(**args) -> dict:
    return json.loads(plan_complete_tool(args))


def test_skip_review_ohne_grund_wird_abgelehnt(repo):
    _mk_plan(repo, [_task("t1")])
    out = _complete(task_id="t1", skip_review=True)
    text = json.dumps(out, ensure_ascii=False)
    assert "skip_review_reason" in text, out
    task = plan_core._get_active_plan()["tasks"]["t1"]
    assert task["status"] != "completed"


def test_skip_review_mit_grund_am_planende_verlangt_gesamt_review(repo):
    _mk_plan(repo, [_task("t1")])
    out = _complete(task_id="t1", skip_review=True, skip_review_reason="Stage-Review gruen")
    text = json.dumps(out, ensure_ascii=False)
    assert "Gesamt-Review" in text, out
    task = plan_core._get_active_plan()["tasks"]["t1"]
    assert task["status"] != "completed"


def test_gesamt_review_final_review_erfuellt_die_pflicht(repo):
    pid = _mk_plan(repo, [_task("t1")])
    out = _complete(
        task_id="t1", skip_review=True, skip_review_reason="Stage-Review gruen",
        final_review="Gesamt-Diff geprueft: keine Findings, Tests gruen",
    )
    text = json.dumps(out, ensure_ascii=False)
    assert "completed" in text, out
    plan = plan_core._load_plan(pid)
    assert plan["final_review"]["note"].startswith("Gesamt-Diff geprueft")
    task = plan["tasks"]["t1"]
    assert task["status"] == "completed"
    assert task["review_waived"]["reason"] == "Stage-Review gruen"


def test_nicht_letzter_task_braucht_kein_gesamt_review(repo):
    _mk_plan(repo, [_task("t1"), _task("t2")])
    out = _complete(task_id="t1", skip_review=True, skip_review_reason="Stage-Review gruen")
    text = json.dumps(out, ensure_ascii=False)
    assert "Gesamt-Review" not in text, out
    assert plan_core._get_active_plan()["tasks"]["t1"]["status"] == "completed"


def test_invalidiertes_review_ohne_ersatz_zaehlt_am_planende(repo):
    pid = _mk_plan(repo, [_task("t1")])
    plan = plan_core._load_plan(pid)
    plan["tasks"]["t1"]["review_invalidated"] = {
        "at": "2027-01-01T00:00:00+00:00", "reason": "scope_changed",
    }
    plan_core._save_plan(plan)
    out = _complete(task_id="t1", skip_review=True, skip_review_reason="Stage-Review gruen")
    text = json.dumps(out, ensure_ascii=False)
    assert "invalid" in text.lower() and "Gesamt-Review" in text, out


# ── Welle B2 (2027-01-01): Stage-Review substanzieller ───────────────────────


def _review_state(grade: str) -> dict:
    from plan_follow.plan_stage.state import create_state

    state = create_state("r1", grade=grade, repo="", files=[], verify="true")
    state["stage"] = "review"
    return state


def test_m_review_verdikt_allein_ist_rot():
    from plan_follow.plan_stage.gates import check_gate
    from plan_follow.plan_stage.paths import task_dir

    state = _review_state("M")
    task_dir(state).mkdir(parents=True, exist_ok=True)
    (task_dir(state) / "REVIEW.md").write_text("Verdict: pass\n", encoding="utf-8")
    status, reason, _ = check_gate(state, "review")
    assert status == "fail" and "Selbstcheck" in reason

    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: pass\n\nSelbstcheck: Tests gruen, keine Findings\n", encoding="utf-8"
    )
    assert check_gate(state, "review")[0] == "pass"


def test_l_review_verlangt_frische_quelle():
    from plan_follow.plan_stage.gates import check_gate
    from plan_follow.plan_stage.paths import task_dir

    state = _review_state("L")
    task_dir(state).mkdir(parents=True, exist_ok=True)
    (task_dir(state) / "REVIEW.md").write_text(
        "Verdict: pass\n\nSelbstcheck: ok\n", encoding="utf-8"
    )
    status, reason, _ = check_gate(state, "review")
    assert status == "fail" and "Grade L" in reason

    state["review"] = {"source": "subagent_stop"}
    assert check_gate(state, "review")[0] == "pass"
