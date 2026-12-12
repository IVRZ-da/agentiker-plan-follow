"""Regressionstests fuer Bug-Hunt Runde 15 — Fixwelle 4 (0.5.58).

Decompose/Roadmap, Auto-Advance, plan_todo, Persistenz-Robustheit, Session-Maps,
Validierungs-Randfaelle. Repros: ~/.hermes/cache/scratch/r15/.
"""
from __future__ import annotations

import os
import subprocess

import pytest

# git-Subprozesse in Tests erben beim `git commit` eine gesetzte GIT_INDEX_FILE
# (der Commit haelt den Index), und `git worktree add` scheitert dann mit
# "index: Ist kein Verzeichnis". Alle Test-Repos laufen mit bereinigter Env.
_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(*args: str, cwd) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=_GIT_ENV,
        check=True, capture_output=True, text=True,
    )

# ─── R15-C1/C2/C11/C12/C13: Decompose ───────────────────────────────────────


class TestDecompose:
    def _setup(self):
        from plan_follow import plan_core

        return plan_core.create_plan("R15 decompose", [
            {"id": "C1", "name": "comp", "files": [], "verify": "true",
             "subtasks": [
                 {"id": "s1", "name": "a", "files": [], "verify": "true"},
                 {"id": "s2", "name": "b", "files": [], "verify": "true"},
             ]},
            {"id": "T2", "name": "danach", "files": [], "verify": "true"},
        ])

    def test_decompose_subtasks_chain_instead_of_parent(self):
        from plan_follow import plan_core, plan_decompose

        pid = self._setup()
        plan_decompose.expand_task("C1")
        plan = plan_core._load_plan(pid)

        assert plan["tasks"]["s1"]["depends_on"] == []
        assert plan["tasks"]["s2"]["depends_on"] == ["s1"], plan["tasks"]["s2"]

        out = plan_core.complete_task("s1")
        plan = plan_core._load_plan(pid)
        assert plan["current_task"] == "s2", out
        assert plan["tasks"]["s2"]["status"] == "in_progress"

    def test_decompose_expand_completed_compound_is_rejected(self):
        from plan_follow import plan_core, plan_decompose

        pid = self._setup()
        plan_decompose.expand_task("C1")
        plan = plan_core._load_plan(pid)
        plan["tasks"]["C1"]["status"] = "completed"
        plan_core._save_plan(plan)

        out = plan_decompose.expand_task("C1")
        assert out["status"] == "error"
        assert "completed" in out["message"]
        assert plan_core._load_plan(pid)["tasks"]["C1"]["status"] == "completed"

    def test_decompose_collapse_completed_compound_clears_cursor(self):
        from plan_follow import plan_core, plan_decompose

        pid = self._setup()
        plan_decompose.expand_task("C1")
        for stid in ("s1", "s2"):
            plan_core.complete_task(stid)

        out = plan_decompose.collapse_task("C1")
        plan = plan_core._load_plan(pid)

        assert out["aggregate_status"] == "completed"
        assert out["current_task"] != "C1", out
        assert plan["current_task"] != "C1", plan["current_task"]

    def test_decompose_collapse_counts_only_promoted(self):
        from plan_follow import plan_core, plan_decompose

        pid = self._setup()
        plan_decompose.expand_task("C1")
        plan = plan_core._load_plan(pid)
        # einen Subtask aus dem Plan entfernen -> nur einer ist promotet
        del plan["tasks"]["s2"]
        plan_core._save_plan(plan)

        out = plan_decompose.collapse_task("C1")
        assert out["subtasks_collapsed"] == 1, out

    def test_decompose_compound_id_collision(self):
        from plan_follow import plan_core, plan_decompose

        plan_core.create_plan("R15 ct", [
            {"id": "ct2", "name": "belegt", "files": [], "verify": "true"},
        ])
        out = plan_decompose.create_compound_task("neu", [{"id": "n1", "name": "x"}])
        assert out.get("task_id") not in (None, "ct2"), out


# ─── R15-C3: Auto-Advance sieht in_progress-Tasks ───────────────────────────


class TestAdvance:
    def test_advance_includes_in_progress(self):
        from plan_follow import plan_core

        pid = plan_core.create_plan("R15 advance", [
            {"id": "A", "name": "a", "files": [], "verify": "true"},
            {"id": "B", "name": "b", "files": [], "verify": "true"},
        ])
        plan = plan_core._load_plan(pid)
        # B laeuft bereits (Parallel-Gruppe, zweite Session) — fruehere
        # _advance_linear uebersprang es und meldete next_task=None.
        plan["tasks"]["B"]["status"] = "in_progress"
        plan_core._save_plan(plan)

        out = plan_core.complete_task("A")
        assert out["status"] == "completed", out
        assert out["next_task"] == "B", out


# ─── R15-C5: plan_todo cancelled -> aborted ────────────────────────────────


class TestTodoCancelled:
    def test_todo_cancelled_aborts_task(self):
        from plan_follow import plan_core, plan_todo

        pid = plan_core.create_plan("R15 cancel", [
            {"id": "T1", "name": "eins", "files": [], "verify": ""},
            {"id": "T2", "name": "zwei", "files": [], "verify": ""},
        ])
        plan_todo.plan_todo_tool({
            "todos": [{"id": "T1", "status": "cancelled"}],
            "merge": True,
        })
        plan = plan_core._load_plan(pid)
        assert plan["tasks"]["T1"]["status"] == "aborted", plan["tasks"]["T1"]


# ─── R15-C6/C7: Roadmap ────────────────────────────────────────────────────


class TestRoadmap:
    def _setup(self, tmp_path, monkeypatch):
        from plan_follow import plan_core, plan_roadmap

        rm_dir = tmp_path / "rm"
        rm_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(plan_core, "ROADMAPS_DIR", rm_dir, raising=False)
        plan_roadmap.reset_active_roadmap()
        data = {
            "name": "r15",
            "goal": "Test",
            "phases": [
                {"id": "a", "name": "A", "status": "in_progress", "priority": "high",
                 "effort": "s", "impact": "high", "tasks": [], "depends_on": []},
                {"id": "b", "name": "B", "status": "blocked", "priority": "medium",
                 "effort": "s", "impact": "high", "tasks": [], "depends_on": ["ghost"]},
            ],
        }
        (tmp_path / "rm" / "r15.yaml").write_text(
            __import__("yaml").safe_dump(data), encoding="utf-8"
        )
        plan_roadmap.set_active_roadmap("r15")
        return plan_roadmap

    def test_roadmap_dangling_dep_does_not_crash(self, tmp_path, monkeypatch):
        pr = self._setup(tmp_path, monkeypatch)
        out = pr.plan_roadmap_handler({"cmd": "set", "phase": "a", "status": "completed"})
        assert "Traceback" not in out
        assert "Phase 'a'" in out

    def test_roadmap_edit_phase_rejects_invalid_status(self, tmp_path, monkeypatch):
        pr = self._setup(tmp_path, monkeypatch)
        out = pr.plan_roadmap_handler({
            "cmd": "edit-phase", "phase": "a", "status": "done-irgendwas",
        })
        assert "❌" in out, out
        _, data = pr.get_active_roadmap()
        statuses = [p["status"] for p in data["phases"] if p["id"] == "a"]
        assert statuses == ["in_progress"], statuses

    def test_roadmap_edit_phase_rejects_invalid_priority(self, tmp_path, monkeypatch):
        pr = self._setup(tmp_path, monkeypatch)
        out = pr.plan_roadmap_handler({
            "cmd": "edit-phase", "phase": "a", "priority": "dringend",
        })
        assert "❌" in out, out


# ─── R15-C9: Worktree (.git als Datei) ─────────────────────────────────────


class TestWorktree:
    def test_worktree_branch_warning_appears(self, tmp_path):
        from plan_follow.tools.validation import validate_plan

        repo = tmp_path / "repo"
        repo.mkdir()
        _git("init", "-q", "-b", "main", cwd=repo)
        for key, val in (("user.email", "t@t"), ("user.name", "t")):
            _git("config", key, val, cwd=repo)
        (repo / "a.txt").write_text("x")
        _git("add", "a.txt", cwd=repo)
        _git("commit", "-qm", "init", cwd=repo)
        # Branch ohne Checkout: der Worktree kann keinen Branch uebernehmen,
        # der im Haupt-Repo bereits ausgecheckt ist.
        _git("branch", "weird-branch", cwd=repo)

        wt = tmp_path / "wt"
        _git("worktree", "add", "-q", str(wt), "weird-branch", cwd=repo)
        assert (wt / ".git").is_file(), "Worktree-Marker muss eine Datei sein"

        from plan_follow import plan_core

        pid = plan_core.create_plan(
            "worktree", [{"id": "A", "name": "a", "files": [], "verify": "true"}],
            repo=str(wt),
        )
        result = validate_plan(pid)
        warnings = result.get("warnings") or []
        assert any("weird-branch" in str(w) for w in warnings), result


# ─── R15-A6..A9: Persistenz-Robustheit ─────────────────────────────────────


class TestPersistenz:
    def test_persistenz_corrupt_sessions_json_quarantined(self):
        from plan_follow import coord_state

        coord_state.SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        coord_state.SESSIONS_FILE.write_text('{"a": {', encoding="utf-8")

        data = coord_state.get_sessions()

        assert data == {}
        quarantined = list(coord_state.SESSIONS_FILE.parent.glob("sessions.json.corrupt-*"))
        assert quarantined, "korrupte Datei muss in Quarantaene liegen"
        # Kein stilles Ueberschreiben mit {}
        assert not coord_state.SESSIONS_FILE.exists()

    def test_persistenz_lock_rejects_traversal_plan_id(self, tmp_path):
        from plan_follow.tools import base

        plan_dir = base.resolve_plans_dir()
        plan_dir.mkdir(parents=True, exist_ok=True)
        with pytest.raises(ValueError):
            with base.plan_write_lock("../../r15-pwned"):
                pass
        assert not (plan_dir.parent / "r15-pwned.lock").exists()

    def test_persistenz_lock_stale_pid_reuse(self, tmp_path):
        """Lebende PID eines Nicht-Python-Prozesses mit altem Lock gilt als Leiche."""
        import subprocess
        import time as _time

        from plan_follow.tools import base

        plan_dir = base.resolve_plans_dir()
        lock_dir = plan_dir / ".locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_file = lock_dir / "PSTALE.lock"
        proc = subprocess.Popen(["sleep", "30"])
        try:
            lock_file.write_text(str(proc.pid), encoding="utf-8")
            old = _time.time() - 3600
            os.utime(lock_file, (old, old))

            start = _time.monotonic()
            with base.plan_write_lock("PSTALE", timeout=5.0):
                pass
            elapsed = _time.monotonic() - start
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        assert elapsed < 2.0, f"Lock blockierte {elapsed:.1f}s trotz PID-Reuse"

    def test_persistenz_recovery_survives_dangling_link(self, tmp_path):
        from plan_follow import plan_core
        from plan_follow.tools import base

        plan_dir = base.resolve_plans_dir()
        plan_dir.mkdir(parents=True, exist_ok=True)
        ghost = plan_dir / "ghost.json"
        if not ghost.exists():
            ghost.symlink_to(tmp_path / "does-not-exist.json")

        # darf nicht werfen
        plan_core._get_active_plan(recover=True)
        assert ghost.is_symlink()

    def test_persistenz_write_creates_parent_dir(self, tmp_path):
        from plan_follow.tools import base

        target = tmp_path / "neu" / "tief" / "index.json"
        base._write_json_atomic(target, {"ok": True})
        assert target.exists()


# ─── R15-A10/A11/A14: Session-Maps, Slot-Leak, Notification-IDs ────────────


class TestMapCleanup:
    def test_map_cleanup_finalize_drops_session_maps(self, monkeypatch):
        from plan_follow import plan_hooks

        plan_hooks._snapshots["S9"] = {"git": {}, "git_ts": 0.0, "drift": [], "drift_ts": 0.0}
        plan_hooks._epilogue_shown.add("S9")
        plan_hooks._hook_cache["S9"] = 1
        monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: None)
        monkeypatch.setattr(plan_hooks, "_release_locks_for_plan", lambda *a, **k: 0)

        plan_hooks.on_session_finalize(session_id="S9")

        assert "S9" not in plan_hooks._snapshots
        assert "S9" not in plan_hooks._epilogue_shown
        assert "S9" not in plan_hooks._hook_cache

    def test_map_cleanup_getter_does_not_leak_slots(self, monkeypatch):
        from plan_follow.tools import state as state_mod

        keys = {"i": 0}

        def fake_key():
            keys["i"] += 1
            return f"sess-{keys['i']}"

        monkeypatch.setattr(state_mod, "scope_key", fake_key)

        for _ in range(50):
            assert state_mod.STATE.active_plan is None
            assert state_mod.STATE.active_plan_id is None

        assert state_mod.STATE._slots == {}, f"{len(state_mod.STATE._slots)} Slots geleakt"

    def test_map_cleanup_notification_ids_unique_after_drain(self):
        from plan_follow import coord_state

        coord_state.send_notification("A", "B", "erste")
        coord_state.get_notifications("B")  # Drain leert die Liste
        coord_state.send_notification("A", "B", "zweite")
        pending = coord_state.get_notifications("B")

        assert len(pending) >= 1
        ids = [n["id"] for n in pending]
        assert len(set(ids)) == len(ids), ids
        assert ids[0] != "A-1", f"ID kollidiert mit der gedrainten Nachricht: {ids}"


# ─── R15-B9/B10/B14/B15/B16/B18: Validierung + Randmodule ──────────────────


class TestValidierung:
    def test_validierung_review_profile_rejected(self):
        from plan_follow import plan_core
        from plan_follow.tools import task as task_mod

        plan_core.create_plan("R15 rp", [
            {"id": "T1", "name": "eins", "files": [], "verify": "true"},
        ])
        out = task_mod.plan_update_tool({
            "task_id": "T1", "changes": {"review_profile": "gibt-es-nicht"},
        })
        assert "unbekanntes review_profile" in out, out

    def test_validierung_due_today_not_overdue(self):
        from plan_follow import plan_core
        from plan_follow.tools import plan_mgmt  # noqa: F401 - registriert set_task_due

        pid = plan_core.create_plan("R15 due", [
            {"id": "T1", "name": "eins", "files": [], "verify": "true"},
        ])
        plan_core.set_task_due("T1", "heute")
        info = plan_core.get_task_due_info("T1")
        assert info is not None
        assert info["overdue"] is False, info
        plan = plan_core._load_plan(pid)
        assert plan["tasks"]["T1"]["due"], plan["tasks"]["T1"]

    def test_validierung_save_result_requires_status(self):
        from plan_follow import plan_core
        from plan_follow.tools import review as review_mod

        plan_core.create_plan("R15 rev", [
            {"id": "T1", "name": "eins", "files": [], "verify": "true",
             "review_profile": "unit-test"},
        ])
        out = review_mod.plan_review_save_result_tool({"task_id": "T1"})
        assert "Pflicht" in out, out
        task = plan_core._get_active_plan()["tasks"]["T1"]
        assert not task.get("review_result"), task.get("review_result")

    def test_validierung_stash_uses_counter_not_locale(self, tmp_path):
        from plan_follow.tools.auto import git_stash

        repo = tmp_path / "repo"
        repo.mkdir()
        _git("init", "-q", "-b", "main", cwd=repo)
        for key, val in (("user.email", "t@t"), ("user.name", "t")):
            _git("config", key, val, cwd=repo)
        (repo / "a.txt").write_text("x")
        _git("add", "a.txt", cwd=repo)
        _git("commit", "-qm", "init", cwd=repo)

        out = git_stash(str(repo), "push")
        assert out["status"] == "ok", out
        assert out["stashed"] is False, "sauberes Repo darf nicht 'gestasht' melden"

        (repo / "a.txt").write_text("geaendert")
        out2 = git_stash(str(repo), "push")
        assert out2["stashed"] is True, out2

    def test_validierung_progress_line_uses_status(self, monkeypatch):
        from plan_follow import plan_core, plan_hooks
        from plan_follow.tools.status import _format_progress

        pid = plan_core.create_plan("R15 prog", [
            {"id": "T1", "name": "eins", "files": [], "verify": "true"},
            {"id": "T2", "name": "zwei", "files": [], "verify": "true"},
            {"id": "T3", "name": "drei", "files": [], "verify": "true"},
        ])
        plan_core.complete_task("T1")
        plan_core.complete_task("T2")
        plan = plan_core._load_plan(pid)
        plan["tasks"]["T3"]["status"] = "completed"
        plan["tasks"]["T2"]["status"] = "pending"
        plan["current_task"] = "T1"
        line = _format_progress(plan)
        assert "✅T3" in line, line
        assert "⬜T2" in line, line
        _ = plan_hooks

    def test_validierung_p0_review_string_false_is_optout(self):
        from plan_follow.plan_templates import expand_template

        # bool("false") == True: bis 0.5.57 blieb der p0-Review trotz Opt-out
        # stehen, wenn das Modell "false" als String schickte (R15-B13).
        res = expand_template("free", "", {
            "tasks": [{"id": "A", "name": "a", "files": [], "verify": "true"}],
            "p0_review": "false",
        })
        ids = [t.get("id") for t in res.get("tasks", [])]
        assert "p0" not in ids, ids

        res_on = expand_template("free", "", {
            "tasks": [{"id": "A", "name": "a", "files": [], "verify": "true"}],
        })
        ids_on = [t.get("id") for t in res_on.get("tasks", [])]
        assert "p0" in ids_on, ids_on
