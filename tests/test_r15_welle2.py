"""Regressionstests fuer Bug-Hunt Runde 15 — Fixwelle 2 (0.5.56).

Datenintegritaet: verify-cwd, Typvalidierung, dangling Deps, abgebrochene
Gruppen-Tasks, git_sync-Pathspec. Repros: ~/.hermes/cache/scratch/r15/.
"""
from __future__ import annotations

# ─── R15-B19: verify laeuft im Plan-Repo ────────────────────────────────────


class TestVerifyCwd:
    def test_verify_cwd_uses_plan_repo(self, tmp_path):
        from plan_follow.tools.auto import plan_verify_cwd

        assert plan_verify_cwd({"repo": str(tmp_path)}) == str(tmp_path)

    def test_verify_cwd_falls_back_to_first_repo(self, tmp_path):
        from plan_follow.tools.auto import plan_verify_cwd

        plan = {"repos": [str(tmp_path), "/does/not/exist"]}
        assert plan_verify_cwd(plan) == str(tmp_path)

    def test_verify_cwd_ignores_missing_path(self, tmp_path):
        from plan_follow.tools.auto import plan_verify_cwd

        assert plan_verify_cwd({"repo": "/does/not/exist"}) is None
        assert plan_verify_cwd({}) is None
        assert plan_verify_cwd(None) is None

    def test_verify_cwd_command_runs_in_repo(self, tmp_path):
        from plan_follow.tools.auto import auto_verify_task

        result = auto_verify_task("pwd", cwd=str(tmp_path))
        assert result["status"] == "passed"
        assert str(tmp_path) in result["stdout"]

    def test_verify_cwd_invalid_cwd_does_not_crash(self):
        from plan_follow.tools.auto import auto_verify_task

        result = auto_verify_task("echo ok", cwd="/does/not/exist")
        assert result["status"] == "passed"
        assert "ok" in result["stdout"]

    def test_verify_cwd_passed_from_plan_complete(self, monkeypatch, tmp_path):
        """plan_complete_tool reicht das Plan-Repo an auto_verify_task durch."""
        from plan_follow.tools import task as task_mod

        plan = {"plan_id": "p", "repo": str(tmp_path),
                "current_task": "t1",
                "tasks": {"t1": {"id": "t1", "name": "T", "status": "in_progress",
                                 "files": [], "verify": "true", "review_profile": "none",
                                 "review_result": {"status": "passed", "passed": True}}}}
        monkeypatch.setattr(task_mod.plan_core, "_get_active_plan", lambda: plan)
        monkeypatch.setattr(task_mod.plan_core, "get_current_task",
                            lambda: {"task_id": "t1", "plan_id": "p", "name": "T",
                                     "verify": "true", "review_profile": "none",
                                     "review_result": {"status": "passed", "passed": True}})
        monkeypatch.setattr(task_mod.plan_core, "is_review_passed", lambda t: True)
        seen = {}

        def _verify(cmd, cwd=None, **kw):
            seen["cwd"] = cwd
            return {"status": "passed", "exit_code": 0}

        monkeypatch.setattr(task_mod.plan_core, "auto_verify_task", _verify)
        monkeypatch.setattr(task_mod.plan_core, "complete_task",
                            lambda tid, **kw: {"status": "completed", "next_task": None})

        task_mod.plan_complete_tool({"task_id": "t1", "auto_verify": True, "skip_review": False})
        assert seen.get("cwd") == str(tmp_path)


# ─── R15-B8: plan_update-Typen ──────────────────────────────────────────────


class TestUpdateTypes:
    def test_update_types_string_files_normalized(self):
        from plan_follow.tools.task import _as_str_list

        assert _as_str_list("src/main.py") == ["src/main.py"]
        assert _as_str_list(["a.py", "b.py"]) == ["a.py", "b.py"]
        assert _as_str_list([]) == []
        assert _as_str_list(42) is None
        assert _as_str_list(None) is None

    def test_update_types_handler_rejects_non_string_exotic(self):
        from plan_follow.tools import task as task_mod

        out = task_mod.plan_update_tool({"task_id": "t1", "changes": {"files": 42}})
        assert "Ungültige changes" in out
        assert "files" in out

    def test_update_types_rejects_non_string_verify(self):
        from plan_follow.tools import task as task_mod

        out = task_mod.plan_update_tool({"task_id": "t1", "changes": {"verify": ["a"]}})
        assert "Ungültige changes" in out

    def test_update_types_files_string_stored_as_list(self, tmp_path):
        from plan_follow import plan_core

        pid = plan_core.create_plan("R15 Typen", [
            {"id": "t1", "name": "erster", "files": [], "verify": "true"},
        ])
        plan_core.update_task("t1", {"files": "src/main.py"}, plan_id=pid)
        plan = plan_core._load_plan(pid)
        assert plan["tasks"]["t1"]["files"] == ["src/main.py"]


# ─── R15-B2: parallel_groups validieren ─────────────────────────────────────


class TestParallelGroups:
    def _plan(self, tmp_path):
        from plan_follow import plan_core

        pid = plan_core.create_plan("R15 Gruppen", [
            {"id": "X1", "name": "eins", "files": [], "verify": "true"},
            {"id": "X2", "name": "zwei", "files": [], "verify": "true"},
        ])
        return pid

    def test_parallel_groups_missing_status_gets_default(self):
        from plan_follow import plan_core

        pid = self._plan(None)
        plan_core.update_task("X1", {"parallel_groups": {"g1": {"tasks": ["X1", "X2"]}}},
                              plan_id=pid)
        plan = plan_core._load_plan(pid)
        assert plan["parallel_groups"]["g1"]["status"] == "in_progress"

    def test_parallel_groups_hot_path_survives(self):
        from plan_follow import plan_core

        pid = self._plan(None)
        plan_core.update_task("X1", {"parallel_groups": {"g1": {"tasks": ["X1", "X2"]}}},
                              plan_id=pid)
        # Vor dem Fix: KeyError 'status' in _format_progress/plan_current
        current = plan_core.get_current_task()
        assert current is None or "task_id" in current

    def test_parallel_groups_handler_rejects_unknown_task(self):
        from plan_follow.tools import task as task_mod

        self._plan(None)  # aktiver Plan, sonst sind Task-IDs nicht pruefbar
        out = task_mod.plan_update_tool({
            "task_id": "X1",
            "changes": {"parallel_groups": {"g1": {"tasks": ["X1", "ghost"]}}},
        })
        assert "unbekannte Task-IDs" in out

    def test_parallel_groups_handler_rejects_bad_status(self):
        from plan_follow.tools import task as task_mod

        self._plan(None)
        out = task_mod.plan_update_tool({
            "task_id": "X1",
            "changes": {"parallel_groups": {"g1": {"tasks": ["X1"], "status": "done-irgendwas"}}},
        })
        assert "status" in out and "ungültig" in out

    def test_parallel_groups_handler_rejects_non_dict(self):
        from plan_follow.tools import task as task_mod

        self._plan(None)
        out = task_mod.plan_update_tool({"task_id": "X1", "changes": {"parallel_groups": ["g1"]}})
        assert "muss ein dict sein" in out


# ─── R15-B5: dangling depends_on blockiert statt "fertig" ───────────────────


class TestDanglingDeps:
    def _plan(self):
        from plan_follow import plan_core

        return plan_core.create_plan("R15 dangling", [
            {"id": "T1", "name": "eins", "files": [], "verify": "true"},
            {"id": "T2", "name": "zwei", "files": [], "verify": "true"},
        ])

    def _inject_dangling(self, pid):
        """Setzt depends_on=['ghost'] direkt auf Platte (plan_update blockt es jetzt)."""
        from plan_follow import plan_core

        plan = plan_core._load_plan(pid)
        plan["tasks"]["T2"]["depends_on"] = ["ghost"]
        plan_core._save_plan(plan)
        return plan

    def test_dangling_dep_plan_update_is_rejected(self):
        from plan_follow.tools import task as task_mod

        self._plan()
        out = task_mod.plan_update_tool({"task_id": "T2", "changes": {"depends_on": ["ghost"]}})
        assert "unbekannte depends_on-IDs" in out and "ghost" in out

    def test_dangling_dep_complete_reports_stalled(self):
        from plan_follow import plan_core

        pid = self._plan()
        self._inject_dangling(pid)
        result = plan_core.complete_task("T1")
        assert result["status"] == "stalled", result
        assert result["next_task"] is None
        assert "T2" in result.get("message", "")

    def test_dangling_dep_plan_current_explains_blockage(self):
        from plan_follow import plan_core
        from plan_follow.tools.status import plan_current_tool

        pid = self._plan()
        self._inject_dangling(pid)
        plan_core.complete_task("T1")
        out = plan_current_tool({})
        assert "blockiert" in out.lower()
        assert "offene Task" in out
        assert "No active plan" not in out


# ─── R15-B4: abgebrochene Tasks in Gruppen ──────────────────────────────────


class TestAbortedGroup:
    def _group_plan(self):
        from plan_follow import plan_core

        pid = plan_core.create_plan("R15 aborted", [
            {"id": "A", "name": "a", "files": [], "verify": "true"},
            {"id": "B", "name": "b", "files": [], "verify": "true"},
        ])
        plan_core.update_task(
            "A",
            {"parallel_groups": {"g1": {"tasks": ["A", "B"], "status": "in_progress"}}},
            plan_id=pid,
        )
        return pid

    def _set_status(self, pid, task_id, status, current=None):
        from plan_follow import plan_core

        plan = plan_core._load_plan(pid)
        plan["tasks"][task_id]["status"] = status
        if current is not None:
            plan["current_task"] = current
        plan_core._save_plan(plan)

    def test_aborted_group_find_next_skips_aborted(self):
        from plan_follow.tools.task import _find_next_in_group

        plan = {"tasks": {"A": {"status": "completed"}, "B": {"status": "aborted"}}}
        assert _find_next_in_group(plan, {"tasks": ["A", "B"]}) is None
        plan["tasks"]["B"]["status"] = "pending"
        assert _find_next_in_group(plan, {"tasks": ["A", "B"]}) == "B"

    def test_aborted_group_task_cannot_be_completed(self):
        from plan_follow import plan_core

        pid = self._group_plan()
        self._set_status(pid, "B", "aborted", current="B")
        result = plan_core.complete_task("B")
        assert result["status"] == "error"
        assert "abgebrochen" in result["message"]
        # Status auf Platte unveraendert
        assert plan_core._load_plan(pid)["tasks"]["B"]["status"] == "aborted"

    def test_aborted_group_closes_group_without_marking_completed(self):
        from plan_follow import plan_core

        pid = self._group_plan()
        self._set_status(pid, "B", "aborted", current="A")
        plan_core.complete_task("A")
        plan = plan_core._load_plan(pid)
        assert plan["parallel_groups"]["g1"]["status"] == "aborted"
        assert plan["current_task"] is None


# ─── R15-B3: git_sync committet nur Task-Dateien ────────────────────────────


def _run(args, cwd):
    import subprocess as _sp
    return _sp.run(args, cwd=cwd, capture_output=True, text=True)


class TestGitSyncPathspec:
    def _setup(self, tmp_path):
        import subprocess

        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        repo = tmp_path / "repo"
        repo.mkdir()
        _run(["git", "init", "-q", "-b", "main"], repo)
        _run(["git", "config", "user.email", "t@t"], repo)
        _run(["git", "config", "user.name", "t"], repo)
        (repo / "README").write_text("x")
        _run(["git", "add", "README"], repo)
        _run(["git", "commit", "-qm", "init"], repo)
        _run(["git", "remote", "add", "origin", str(origin)], repo)
        _run(["git", "push", "-q", "-u", "origin", "main"], repo)
        return repo

    def _head_files(self, repo):
        out = _run(["git", "show", "--name-only", "--format=", "HEAD"], repo)
        return [line for line in out.stdout.splitlines() if line.strip()]

    def test_git_sync_pathspec_does_not_take_foreign_staged(self, tmp_path):
        from plan_follow.tools.auto import git_sync

        repo = self._setup(tmp_path)
        (repo / "foreign.txt").write_text("fremd")
        (repo / "own.txt").write_text("eigen")
        _run(["git", "add", "foreign.txt"], repo)  # fremde Session stagt

        out = git_sync(str(repo), "T1", ["own.txt"], "origin", None, False)

        files = self._head_files(repo)
        assert "own.txt" in files, out
        assert "foreign.txt" not in files, out

    def test_git_sync_pathspec_empty_files_skips(self, tmp_path):
        from plan_follow.tools.auto import git_sync

        repo = self._setup(tmp_path)
        (repo / "foreign.txt").write_text("fremd")
        _run(["git", "add", "foreign.txt"], repo)

        out = git_sync(str(repo), "T2", [], "origin", None, False)

        assert out["status"] == "skipped", out
        assert "Task nennt keine Dateien" in out.get("message", "")
        assert "foreign.txt" not in self._head_files(repo)

    def test_git_sync_pathspec_no_push_when_nothing_committed(self, tmp_path):
        from plan_follow.tools.auto import git_sync

        repo = self._setup(tmp_path)
        (repo / "foreign.txt").write_text("fremd")
        _run(["git", "add", "foreign.txt"], repo)

        out = git_sync(str(repo), "T3", [], "origin", None, True)
        steps = {s["step"]: s["status"] for s in out["steps"]}
        assert "push" not in steps, out
