"""Regressionstests Bughunt 2026-12-02 (Runde 13), Welle 5 — Rest.

R13-04  collapse_task ohne expand markierte den Compound als 'completed'.
R13-05  collapse_task liess depends_on auf geloeschte Subtasks zeigen.
R13-06  expand_task warf KeyError, wenn das Flag fehlte (und create_plan warf
        'subtasks' stillschweigend weg).
R13-11  measure_coverage nutzte os.chdir (prozessweit).
R13-12  plan_suggest erzeugte verify-Kommandos, die das eigene Peer-Review
        als critical blockt.
R13-13  simulate_plan: ValueError bei Phantom-Dependency.
R13-15  expand_template: p0_review="false" (String) wurde ignoriert; b2 hing an
        einem nicht existierenden p0.
R13-16  plan_validate kannte das Profil 'code-intel' nicht.
R13-18  time_track: ValueError bei kaputtem Startwert, nicht-atomares Schreiben.
R13-19  plan_todo zeigte abgebrochene Tasks als pending; blocked-Zahl verworfen.
R13-30  tts_queue warf bei falschen Typen in tts_queue.json.
"""

import json
from unittest.mock import MagicMock, patch

from plan_follow import plan_core, plan_decompose, plan_peer_review, plan_suggest, plan_templates, plan_todo
from plan_follow.tools import base as base_mod
from plan_follow.tools import status as status_mod
from plan_follow.tools import tts_queue


def _make_compound_plan(goal, compound_id="C1", sub_id="s1", extra_tasks=None):
    tasks = [{
        "id": compound_id, "name": "compound", "files": [], "verify": "test -f c",
        "subtasks": [{"id": sub_id, "name": "sub eins"}],
    }]
    tasks.extend(extra_tasks or [])
    pid = plan_core.create_plan(goal, tasks)
    assert pid and plan_core.set_active_plan(pid)
    return pid


# ─── R13-06 (+ subtasks nicht mehr verworfen) ────────────────────────────────

def test_create_plan_keeps_subtasks_and_flag():
    pid = _make_compound_plan("compound keep")
    plan = base_mod._load_plan(pid)
    task = plan["tasks"]["C1"]
    assert task["subtasks"] == [{"id": "s1", "name": "sub eins"}]
    assert task["subtasks_expanded"] is False


def test_expand_task_without_flag_does_not_raise():
    pid = _make_compound_plan("compound expand")
    result = plan_decompose.expand_task("C1")
    assert result["status"] == "expanded", result
    plan = base_mod._load_plan(pid)
    assert "s1" in plan["tasks"]
    assert plan["tasks"]["C1"]["subtasks_expanded"] is True


# ─── R13-04 ──────────────────────────────────────────────────────────────────

def test_collapse_without_expand_refuses():
    pid = _make_compound_plan("compound noexpand")
    result = plan_decompose.collapse_task("C1")
    assert result["status"] == "error"
    assert "nicht expandiert" in result["message"]
    assert base_mod._load_plan(pid)["tasks"]["C1"]["status"] != "completed"


# ─── R13-05 ──────────────────────────────────────────────────────────────────

def test_collapse_cleans_depends_on_of_deleted_subtasks():
    pid = plan_core.create_plan("dep cleanup", [
        {"id": "C1", "name": "compound", "files": [], "verify": "test -f c",
         "subtasks": [{"id": "s1", "name": "sub"}]},
        {"id": "T9", "name": "after", "files": [], "verify": "test -f t",
         "depends_on": ["s1"]},
    ])
    assert plan_core.set_active_plan(pid)
    assert plan_decompose.expand_task("C1")["status"] == "expanded"
    assert plan_decompose.collapse_task("C1")["status"] == "collapsed"

    plan = base_mod._load_plan(pid)
    assert "s1" not in plan["tasks"]
    assert plan["tasks"]["T9"]["depends_on"] == [], (
        "depends_on zeigt weiter auf den geloeschten Subtask — T9 wuerde nie current"
    )


# ─── R13-11 (+ R13-10 im Vorbeigehen) ────────────────────────────────────────

def test_measure_coverage_does_not_change_process_cwd(tmp_path, monkeypatch):
    from plan_follow import plan_coverage

    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    chdir_calls = []
    monkeypatch.setattr(plan_coverage.os, "chdir", lambda p: chdir_calls.append(p))

    with patch.object(plan_coverage.subprocess, "run") as mock_run, \
         patch.object(plan_coverage.tempfile, "NamedTemporaryFile") as mock_tmp:
        mock_tmp.return_value.__enter__.return_value.name = str(tmp_path / "cov_tmp.json")
        mock_run.side_effect = [
            MagicMock(returncode=0, stdout="pytest-cov 4.1.0", stderr=""),
            MagicMock(returncode=0, stdout="TOTAL                20049    805    96%", stderr=""),
        ]
        result = plan_coverage.measure_coverage(str(tmp_path))

    assert chdir_calls == [], f"measure_coverage hat os.chdir benutzt: {chdir_calls}"
    assert result["success"] is True
    assert result["pct"] == 96.0, "TOTAL-Zeile wurde nicht gelesen"


# ─── R13-12 ──────────────────────────────────────────────────────────────────

def test_suggested_tasks_pass_their_own_peer_review(tmp_path):
    suggestion = plan_suggest.suggest_plan("add payment provider", project_root=str(tmp_path))
    draft = {
        "plan_id": "draft",
        "goal": "add payment provider",
        "tasks": {t["id"]: t for t in suggestion["suggested_tasks"]},
    }
    findings = plan_peer_review.run_peer_review(draft)
    critical = [f for f in findings if f["severity"] == "critical"]
    assert critical == [], f"plan_suggest liefert Tasks, die das Gate blockt: {critical}"


# ─── R13-13 ──────────────────────────────────────────────────────────────────

def test_simulate_plan_with_phantom_dependency_does_not_raise():
    plan = {"plan_id": "x", "tasks": {
        "T1": {"id": "T1", "name": "a", "status": "pending", "depends_on": ["ghost"]},
        "T2": {"id": "T2", "name": "b", "status": "pending"},
    }}
    result = plan_suggest.simulate_plan(plan)
    assert result.get("status") != "error" or "max()" not in str(result)


# ─── R13-15 ──────────────────────────────────────────────────────────────────

def test_p0_review_false_as_string_is_honoured():
    expanded = plan_templates.expand_template("bugfix", params={"p0_review": "false"})
    assert not any(t["id"] == "p0" for t in expanded["tasks"])


def test_skip_refactor_without_p0_has_no_phantom_dependency():
    expanded = plan_templates.expand_template(
        "bugfix", params={"skip_refactor": "true", "p0_review": "false"}
    )
    ids = {t["id"] for t in expanded["tasks"]}
    for task in expanded["tasks"]:
        for dep in task.get("depends_on") or []:
            assert dep in ids, f"Task '{task['id']}' haengt an unbekanntem '{dep}'"


# ─── R13-16 ──────────────────────────────────────────────────────────────────

def test_validate_accepts_code_intel_profile():
    pid = plan_core.create_plan("profile", [{
        "id": "T1", "name": "a", "files": ["a.py"], "verify": "test -f a.py",
        "review_profile": "code-intel",
    }])
    result = plan_core.validate_plan(pid)
    assert not any("code-intel" in w for w in result.get("warnings", [])), result.get("warnings")


# ─── R13-18 ──────────────────────────────────────────────────────────────────

def test_time_track_survives_broken_start_timestamp():
    from plan_follow import plan_suggest as ps

    ps._ensure_tracking_file()
    ps._TRACKING_FILE.write_text(
        json.dumps({"T1": {"started": "kaputt", "status": "running"}}), encoding="utf-8"
    )
    result = ps.time_track("stop", "T1")
    assert result["status"] == "stopped"
    assert result["duration_min"] is None
    assert "warning" in result
    assert isinstance(json.loads(ps._TRACKING_FILE.read_text()), dict)
    assert not list(ps._TRACKING_FILE.parent.glob(".time_tracking.*.tmp"))


def test_time_track_roundtrip():
    from plan_follow import plan_suggest as ps

    ps._ensure_tracking_file()
    ps._TRACKING_FILE.write_text("{}", encoding="utf-8")
    assert ps.time_track("start", "T-rt")["status"] == "started"
    stopped = ps.time_track("stop", "T-rt")
    assert stopped["status"] == "stopped"
    assert stopped["duration_min"] is not None


# ─── R13-19 ──────────────────────────────────────────────────────────────────

def test_plan_status_reports_blocked_count():
    plan = {
        "plan_id": "r13-blocked",
        "goal": "g",
        "created": "2026-12-02T00:00:00+00:00",
        "current_task": None,
        "tasks": {
            "T1": {"id": "T1", "status": "blocked", "name": "a", "files": [],
                   "verify": "", "depends_on": []},
            "T2": {"id": "T2", "status": "pending", "name": "b", "files": [],
                   "verify": "", "depends_on": []},
        },
    }
    base_mod._save_plan(plan)
    assert plan_core.set_active_plan("r13-blocked")
    status = status_mod.get_plan_status()
    assert status["blocked"] == 1
    assert status["tasks"][0]["blocked_by"] == []


def test_plan_todo_maps_aborted_to_cancelled():
    pid = plan_core.create_plan("todo", [
        {"id": "p1", "name": "erster", "files": [], "verify": "test -f p1"},
        {"id": "p2", "name": "zweiter", "files": [], "verify": "test -f p2"},
    ])
    assert plan_core.set_active_plan(pid)
    assert plan_core.abort_plan("p1")["status"] == "aborted"

    todos = plan_todo._get_todo_list()
    by_id = {t["id"]: t for t in todos}
    assert by_id["p1"]["status"] == "cancelled"


# ─── R13-30 ──────────────────────────────────────────────────────────────────

def test_tts_queue_survives_wrong_field_types():
    path = tts_queue.queue_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"seq": "abc", "events": {}, "emitted": ["a"], "last_seq": 3}),
        encoding="utf-8",
    )
    state = tts_queue.read_state()
    assert state["seq"] == 0
    assert tts_queue.read_events("p") == []
    assert tts_queue.enqueue("task_completed", "P1", task_id="T1") == 1
