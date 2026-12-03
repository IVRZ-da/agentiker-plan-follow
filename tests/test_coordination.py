"""Tests for coordination.py — fts5-Memory-Spiegel + Git + Lock integration."""

import json
import sys
import time
import types
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

# Ensure plugin is importable (same pattern as test_coord_state.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# Create tools.registry module mock so from tools.registry import registry works.
# _memory_tool_call ist der einzige Nutzer (Registry-Fallback, kein harter Import).
_tools_reg_mock = types.ModuleType("tools.registry")
_tools_reg_mock.registry = MagicMock()
sys.modules["tools.registry"] = _tools_reg_mock

from plan_follow.tools import coordination  # noqa: E402
from plan_follow.tools.coordination import (  # noqa: E402
    _auto_lock_task_files,
    _auto_unlock_task_files,
    _git_commit_if_active,
    _load_plan_state_from_memory,
    _memory_recent_state,
    _memory_store,
    _memory_tool_call,
    _parse_plan_state,
    _reset_memory_cache,
    _save_plan_state_to_memory,
)

# ─── Hilfen ─────────────────────────────────────────────────────────────────────


class FakeStore:
    """Minimaler Store-Ersatz — zeichnet Aufrufe auf, kennt origin/origin-Diff."""

    def __init__(self, db_path=None, read_only=False, rows=None,
                 fail_replace=False, fail_list=False):
        self.db_path = db_path
        self.read_only = read_only
        self.rows = list(rows or [])
        self.fail_replace = fail_replace
        self.fail_list = fail_list
        self.replace_calls = []
        self.list_calls = 0
        self.closed = False

    def replace_origins(self, mapping):
        if self.fail_replace:
            raise RuntimeError("store kaputt")
        self.replace_calls.append(mapping)
        for origin, items in mapping.items():
            self.rows = [r for r in self.rows if r.get("origin") != origin]
            for item in items:
                self.rows.insert(0, {"origin": origin, **item})
        return {"added": len(mapping), "removed": 0}

    def list_recent(self, limit=20, scope=""):
        self.list_calls += 1
        if self.fail_list:
            raise RuntimeError("list kaputt")
        rows = [r for r in self.rows if not scope or r.get("scope") == scope]
        return rows[:limit]

    def close(self):
        self.closed = True


def _row(plan_id="p1", task="T1", status="active", session="s1", scope="plan_follow"):
    return {
        "origin": f"plan_follow/{plan_id}",
        "scope": scope,
        "content": (
            f"plan_follow state: plan_id={plan_id} task={task} "
            f"status={status} session={session} updated=2026-12-02T10:00:00Z"
        ),
    }


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Recovery-Cache zwischen Tests leeren (sonst leckt ein Zustand)."""
    _reset_memory_cache()
    yield
    _reset_memory_cache()


@pytest.fixture(autouse=True)
def _sync_on(monkeypatch):
    """Suite-weit steht PLAN_FOLLOW_MEMORY_SYNC=0 (conftest, Prod-DB-Schutz).

    Diese Datei testet den Spiegel selbst — hier also explizit einschalten.
    """
    monkeypatch.setenv("PLAN_FOLLOW_MEMORY_SYNC", "1")


@pytest.fixture
def fake_pkg(monkeypatch):
    """Installiert ein Fake-fts5_memory-Paket in sys.modules."""

    def _install(store_cls):
        pkg = types.ModuleType("fts5_memory")
        mod = types.ModuleType("fts5_memory.store")
        mod.Store = store_cls
        pkg.store = mod
        monkeypatch.setitem(sys.modules, "fts5_memory", pkg)
        monkeypatch.setitem(sys.modules, "fts5_memory.store", mod)
        return store_cls

    return _install


# ─── _parse_plan_state ──────────────────────────────────────────────────────────


class TestParsePlanState:
    def test_parses_all_fields(self):
        parsed = _parse_plan_state(
            "plan_follow state: plan_id=abc task=T2 status=in_progress "
            "session=s-1 updated=2026-12-02T10:00:00Z"
        )
        assert parsed == {
            "plan_id": "abc",
            "task": "T2",
            "status": "in_progress",
            "session": "s-1",
            "updated": "2026-12-02T10:00:00Z",
        }

    def test_ignores_unknown_tokens(self):
        parsed = _parse_plan_state("plan_follow state: plan_id=abc noise=1 task=T1")
        assert parsed == {"plan_id": "abc", "task": "T1"}

    def test_returns_none_without_plan_id(self):
        assert _parse_plan_state("irgendwas anderes") is None
        assert _parse_plan_state("") is None
        assert _parse_plan_state(None) is None


# ─── Sync-Schalter ──────────────────────────────────────────────────────────────


class TestMemorySyncEnabled:
    def test_enabled_by_default(self, monkeypatch):
        monkeypatch.delenv("PLAN_FOLLOW_MEMORY_SYNC", raising=False)
        assert coordination._memory_sync_enabled() is True

    @pytest.mark.parametrize("value", ["0", "false", "no", "off", "OFF", " 0 "])
    def test_opt_out_values(self, monkeypatch, value):
        monkeypatch.setenv("PLAN_FOLLOW_MEMORY_SYNC", value)
        assert coordination._memory_sync_enabled() is False


# ─── _memory_store ──────────────────────────────────────────────────────────────


class TestMemoryStore:
    def test_returns_none_when_package_missing(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "fts5_memory", None)
        monkeypatch.setitem(sys.modules, "fts5_memory.store", None)
        assert _memory_store() is None

    def test_passes_db_path_from_env(self, monkeypatch, tmp_path, fake_pkg):
        seen = {}

        class _S:
            def __init__(self, db_path=None, read_only=False):
                seen["db_path"] = db_path

        fake_pkg(_S)
        monkeypatch.setenv("PLAN_FOLLOW_MEMORY_DB", str(tmp_path / "m.db"))
        _memory_store()
        assert seen["db_path"] == str(tmp_path / "m.db")

    def test_default_db_when_env_empty(self, monkeypatch, fake_pkg):
        seen = {}

        class _S:
            def __init__(self, db_path=None, read_only=False):
                seen["db_path"] = db_path

        fake_pkg(_S)
        monkeypatch.delenv("PLAN_FOLLOW_MEMORY_DB", raising=False)
        _memory_store()
        assert seen["db_path"] is None

    def test_store_constructor_error_returns_none(self, fake_pkg):
        class _S:
            def __init__(self, db_path=None, read_only=False):
                raise RuntimeError("db locked")

        fake_pkg(_S)
        assert _memory_store() is None


# ─── _memory_tool_call (Registry-Fallback) ──────────────────────────────────────


class TestMemoryToolCall:
    def _registry(self, get_entry):
        reg_mod = types.ModuleType("tools.registry")
        reg_mod.registry = MagicMock()
        reg_mod.registry.get_entry = get_entry
        sys.modules["tools.registry"] = reg_mod
        return reg_mod.registry

    def test_json_string_is_parsed(self):
        entry = MagicMock()
        entry.handler = lambda args: json.dumps({"result": "ok"})
        self._registry(MagicMock(return_value=entry))

        assert _memory_tool_call("fts5_memory_add", {"x": 1}) == {"result": "ok"}

    def test_dict_is_returned_as_is(self):
        entry = MagicMock()
        entry.handler = lambda args: {"result": "ok"}
        self._registry(MagicMock(return_value=entry))

        assert _memory_tool_call("fts5_memory_add", {}) == {"result": "ok"}

    def test_missing_entry_returns_none(self):
        self._registry(MagicMock(return_value=None))
        assert _memory_tool_call("gibts_nicht", {}) is None

    def test_handler_not_callable_returns_none(self):
        entry = MagicMock()
        entry.handler = "kein_callable"
        self._registry(MagicMock(return_value=entry))
        assert _memory_tool_call("x", {}) is None

    def test_exception_returns_none(self):
        self._registry(MagicMock(side_effect=ValueError("registry kaputt")))
        assert _memory_tool_call("x", {}) is None

    def test_non_json_string_returns_none(self):
        entry = MagicMock()
        entry.handler = lambda args: "kein json"
        self._registry(MagicMock(return_value=entry))
        assert _memory_tool_call("x", {}) is None

    def test_list_result_returns_none(self):
        entry = MagicMock()
        entry.handler = lambda args: [1, 2]
        self._registry(MagicMock(return_value=entry))
        assert _memory_tool_call("x", {}) is None


# ─── _save_plan_state_to_memory ─────────────────────────────────────────────────


class TestSavePlanStateToMemory:
    def test_disabled_makes_no_call(self, monkeypatch):
        monkeypatch.setenv("PLAN_FOLLOW_MEMORY_SYNC", "0")
        store = FakeStore()
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        _save_plan_state_to_memory("p1", "T1", "active")

        assert store.replace_calls == []
        assert store.closed is False

    def test_writes_one_valid_row_per_plan(self, monkeypatch):
        store = FakeStore()
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        _save_plan_state_to_memory("p1", "T1", "active")
        _save_plan_state_to_memory("p1", "T2", "in_progress")

        assert len(store.replace_calls) == 2
        origin, items = next(iter(store.replace_calls[0].items()))
        assert origin == "plan_follow/p1"
        assert items[0]["scope"] == "plan_follow"
        assert items[0]["source"] == "plan_follow"
        assert "plan_id=p1" in items[0]["content"]
        assert "task=T1" in items[0]["content"]
        assert "status=active" in items[0]["content"]
        # nur die zweite Fassung bleibt gueltig
        assert len(store.rows) == 1
        assert "task=T2" in store.rows[0]["content"]
        assert store.closed is True

    def test_uses_session_id(self, monkeypatch):
        store = FakeStore()
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)
        monkeypatch.setattr(coordination, "get_session_id", lambda: "sess-42")

        _save_plan_state_to_memory("p1", "T1", "active")

        content = next(iter(store.replace_calls[0].values()))[0]["content"]
        assert "session=sess-42" in content

    def test_store_error_falls_back_to_registry(self, monkeypatch):
        store = FakeStore(fail_replace=True)
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)
        dispatched = []

        def _fake_tool(name, args):
            dispatched.append((name, args))
            return {"id": 7}

        monkeypatch.setattr(coordination, "_memory_tool_call", _fake_tool)

        _save_plan_state_to_memory("p9", "T1", "active")

        assert store.closed is True
        assert dispatched and dispatched[0][0] == "fts5_memory_add"
        assert dispatched[0][1]["source"] == "plan_follow"
        assert "plan_id=p9" in dispatched[0][1]["content"]

    def test_missing_plan_id_is_noop(self, monkeypatch):
        store = FakeStore()
        monkeypatch.setattr(coordination, "_memory_store", lambda: store)

        _save_plan_state_to_memory("", "T1", "active")

        assert store.replace_calls == []

    def test_write_updates_recent_cache(self, monkeypatch):
        """Nach dem Write darf der Lese-Cache nicht den alten Status liefern."""
        store = FakeStore()
        monkeypatch.setattr(coordination, "_memory_store", lambda: store)
        coordination._recent_cache.update(
            ts=time.monotonic(), state={"plan_id": "p1", "status": "in_progress"},
        )

        _save_plan_state_to_memory("p1", "active", "done")

        assert coordination._recent_cache["state"]["status"] == "done"

    def test_registry_fallback_updates_cache_too(self, monkeypatch):
        """Auch der Registry-Fallback darf keinen alten Cache stehen lassen."""
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: None)
        monkeypatch.setattr(coordination, "_memory_tool_call", lambda n, a: {"id": 1})
        coordination._recent_cache.update(
            ts=time.monotonic(), state={"plan_id": "p1", "status": "in_progress"},
        )

        _save_plan_state_to_memory("p1", "active", "done")

        assert coordination._recent_cache["state"]["status"] == "done"

    def test_outer_exception_is_swallowed(self, monkeypatch):
        """Auch ein Fehler ausserhalb des Store-Writes darf nicht durchschlagen."""
        def _boom():
            raise RuntimeError("session kaputt")

        monkeypatch.setattr(coordination, "get_session_id", _boom)
        _save_plan_state_to_memory("p1", "T1", "active")  # darf nicht werfen


# ─── _load_plan_state_from_memory / _memory_recent_state ────────────────────────


class TestLoadPlanStateFromMemory:
    def test_exact_plan_id(self, monkeypatch):
        store = FakeStore(rows=[_row("p2"), _row("p1")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        state = _load_plan_state_from_memory("p1")

        assert state["plan_id"] == "p1"
        assert store.closed is True

    def test_without_plan_id_returns_newest(self, monkeypatch):
        store = FakeStore(rows=[_row("neu"), _row("alt")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        assert _load_plan_state_from_memory()["plan_id"] == "neu"

    def test_ignores_foreign_origins(self, monkeypatch):
        foreign = _row("p1")
        foreign["origin"] = "anderes_plugin/p1"
        store = FakeStore(rows=[foreign])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        assert _load_plan_state_from_memory("p1") is None

    def test_unknown_plan_returns_none(self, monkeypatch):
        store = FakeStore(rows=[_row("p2")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        assert _load_plan_state_from_memory("p999") is None

    def test_reads_use_read_only_store(self, monkeypatch):
        """Lesezugriffe oeffnen den Store read_only (kein WAL-Write)."""
        store = FakeStore(rows=[_row("p1")])
        seen = []

        def _store(read_only=False):
            seen.append(read_only)
            return store

        monkeypatch.setattr(coordination, "_memory_store", _store)

        _load_plan_state_from_memory("p1")

        assert seen == [True]

    def test_accepts_legacy_positional_and_keyword_args(self, monkeypatch):
        store = FakeStore(rows=[_row("p1")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        assert _load_plan_state_from_memory("p1", "s1")["plan_id"] == "p1"
        assert _load_plan_state_from_memory(plan_id="p1", session_id="s1")["plan_id"] == "p1"

    def test_store_list_error_returns_none(self, monkeypatch):
        store = FakeStore(rows=[_row("p1")], fail_list=True)
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        assert _load_plan_state_from_memory("p1") is None
        assert store.closed is True

    def test_registry_fallback_when_store_missing(self, monkeypatch):
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: None)
        monkeypatch.setattr(
            coordination, "_memory_tool_call",
            lambda name, args: {"entries": [_row("p1")]},
        )

        assert _load_plan_state_from_memory("p1")["plan_id"] == "p1"

    def test_registry_fallback_ignores_foreign_content(self, monkeypatch):
        """Ein fremder Fakt mit 'plan_id=' im Text darf keine Recovery ausloesen."""
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: None)
        monkeypatch.setattr(
            coordination, "_memory_tool_call",
            lambda name, args: {"entries": [
                {"content": "Notiz: plan_id=p1 status=active (kein plan_follow state)"},
            ]},
        )

        assert _load_plan_state_from_memory("p1") is None

    def test_registry_fallback_with_results_key(self, monkeypatch):
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: None)
        monkeypatch.setattr(
            coordination, "_memory_tool_call",
            lambda name, args: {"results": [_row("p1")]},
        )

        assert _load_plan_state_from_memory("p1")["plan_id"] == "p1"


class TestMemoryRecentState:
    def test_caches_result(self, monkeypatch):
        store = FakeStore(rows=[_row("p1")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        first = _memory_recent_state()
        second = _memory_recent_state()

        assert first == second
        assert store.list_calls == 1, "zweiter Aufruf muss aus dem Cache kommen"

    def test_cache_expires(self, monkeypatch):
        store = FakeStore(rows=[_row("p1")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        _memory_recent_state()
        coordination._recent_cache["ts"] = time.monotonic() - 999
        _memory_recent_state()

        assert store.list_calls == 2

    def test_reset_clears_cache(self, monkeypatch):
        store = FakeStore(rows=[_row("p1")])
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: store)

        _memory_recent_state()
        _reset_memory_cache()
        _memory_recent_state()

        assert store.list_calls == 2

    def test_none_when_store_missing(self, monkeypatch):
        monkeypatch.setattr(coordination, "_memory_store", lambda *a, **k: None)
        assert _memory_recent_state() is None


# ─── _git_commit_if_active ──────────────────────────────────────────────────────


class TestGitCommitIfActive:
    """Test _git_commit_if_active — auto Git-commit of plan JSON."""

    def test_no_git_dir_returns_early(self):
        """If .git dir does not exist under plans_dir, return early."""
        with patch("plan_follow.tools.coordination.resolve_plans_dir") as mock_resolve:
            mock_resolve.return_value = Path("/tmp/nonexistent_plans")
            _git_commit_if_active({"plan_id": "p1", "current_task": "t1", "tasks": {}})

    def test_git_add_fails_returns_early(self):
        """If git add returns non-zero, return early."""
        plan = {"plan_id": "plan-1", "current_task": "task-1", "tasks": {"t1": {"status": "completed"}}}
        with patch("plan_follow.tools.coordination.resolve_plans_dir") as mock_resolve:
            mock_plans_dir = MagicMock(spec=Path)
            mock_resolve.return_value = mock_plans_dir
            mock_git_dir = MagicMock(spec=Path)
            mock_plans_dir.__truediv__.return_value = mock_git_dir
            mock_git_dir.exists.return_value = True

            with patch("subprocess.run") as mock_run:
                mock_run.return_value.returncode = 1

                _git_commit_if_active(plan)

                assert mock_run.call_count >= 1

    def test_no_changes_returns_early(self):
        """If git diff --cached --stat is empty, return early."""
        plan = {"plan_id": "plan-1", "current_task": "task-1", "tasks": {"t1": {"status": "completed"}}}
        with patch("plan_follow.tools.coordination.resolve_plans_dir") as mock_resolve:
            mock_plans_dir = MagicMock(spec=Path)
            mock_resolve.return_value = mock_plans_dir
            mock_git_dir = MagicMock(spec=Path)
            mock_plans_dir.__truediv__.return_value = mock_git_dir
            mock_git_dir.exists.return_value = True

            with patch("subprocess.run") as mock_run:
                add_result = MagicMock()
                add_result.returncode = 0
                diff_result = MagicMock()
                diff_result.stdout = ""
                diff_result.stderr = ""
                mock_run.side_effect = [add_result, diff_result]

                _git_commit_if_active(plan)

                assert mock_run.call_count == 2

    def test_git_succeeds_commits(self):
        """If git add succeeds and there are changes, git commit is called."""
        plan = {"plan_id": "plan-1", "current_task": "task-1", "tasks": {"t1": {"status": "completed"}, "t2": {"status": "pending"}}}  # noqa: E501
        with patch("plan_follow.tools.coordination.resolve_plans_dir") as mock_resolve:
            mock_plans_dir = MagicMock(spec=Path)
            mock_resolve.return_value = mock_plans_dir
            mock_git_dir = MagicMock(spec=Path)
            mock_plans_dir.__truediv__.return_value = mock_git_dir
            mock_git_dir.exists.return_value = True

            with patch("subprocess.run") as mock_run:
                add_result = MagicMock()
                add_result.returncode = 0
                diff_result = MagicMock()
                diff_result.stdout = "1 file changed"
                diff_result.stderr = ""
                commit_result = MagicMock()
                commit_result.returncode = 0
                mock_run.side_effect = [add_result, diff_result, commit_result]

                _git_commit_if_active(plan)

                assert mock_run.call_count == 3
                commit_call = mock_run.call_args_list[2]
                assert commit_call[0][0][0] == "git"
                # Seit R14 mit expliziter Identitaet (-c user.name/-c user.email)
                assert "commit" in commit_call[0][0]

    @patch("plan_follow.tools.coordination.logger")
    def test_exception_during_git_logs_debug(self, mock_logger):
        """Exception during git operations is caught and logged at debug."""
        plan = {"plan_id": "plan-1", "current_task": "task-1", "tasks": {}}
        with patch("plan_follow.tools.coordination.resolve_plans_dir") as mock_resolve:
            mock_plans_dir = MagicMock(spec=Path)
            mock_resolve.return_value = mock_plans_dir
            mock_git_dir = MagicMock(spec=Path)
            mock_plans_dir.__truediv__.return_value = mock_git_dir
            mock_git_dir.exists.return_value = True

            with patch("subprocess.run", side_effect=OSError("git not found")):
                _git_commit_if_active(plan)
                mock_logger.debug.assert_called_once_with("Auto Git-commit failed (best-effort)")


# ─── _auto_lock_task_files ──────────────────────────────────────────────────────


class TestAutoLockTaskFiles:
    @pytest.fixture(autouse=True)
    def _locks_enabled(self, monkeypatch):
        """Auto-Lock ist seit v0.5.33 opt-in (PLAN_FOLLOW_LOCKS=1)."""
        monkeypatch.setenv("PLAN_FOLLOW_LOCKS", "1")

    """Test _auto_lock_task_files — auto-acquire locks for task files."""

    def test_no_files_returns_early(self):
        """If task has no files, return immediately without calling acquire_lock."""
        with patch("plan_follow.coord_state.acquire_lock") as mock_lock:
            _auto_lock_task_files({"files": []})
            mock_lock.assert_not_called()

        with patch("plan_follow.coord_state.acquire_lock") as mock_lock:
            _auto_lock_task_files({"name": "no-files"})
            mock_lock.assert_not_called()

    def test_acquires_locks_for_each_file(self):
        """For each file, acquire_lock is called with the file path and session_id."""
        files = ["file1.py", "file2.py", "file3.py"]
        with patch("plan_follow.coord_state.acquire_lock") as mock_lock:
            with patch("plan_follow.tools.coordination.get_session_id", return_value="sess-1"):
                _auto_lock_task_files({"files": files})
                assert mock_lock.call_count == 3
                mock_lock.assert_has_calls([
                    call("file1.py", "sess-1"),
                    call("file2.py", "sess-1"),
                    call("file3.py", "sess-1"),
                ])

    def test_exception_caught_and_logged(self, caplog):
        """Exception during locking is caught, logged at debug."""
        caplog.set_level("DEBUG")
        with patch("plan_follow.coord_state.acquire_lock", side_effect=ValueError("lock error")):
            _auto_lock_task_files({"files": ["f1.py"]})
            assert "Auto lock failed (best-effort)" in caplog.text


# ─── _auto_unlock_task_files ────────────────────────────────────────────────────


class TestAutoUnlockTaskFiles:
    """Test _auto_unlock_task_files — auto-release locks for task files."""

    def test_no_files_returns_early(self):
        """If task has no files, return immediately without calling release_lock."""
        with patch("plan_follow.coord_state.release_lock") as mock_unlock:
            _auto_unlock_task_files({"files": []})
            mock_unlock.assert_not_called()

        with patch("plan_follow.coord_state.release_lock") as mock_unlock:
            _auto_unlock_task_files({"name": "no-files"})
            mock_unlock.assert_not_called()

    def test_releases_locks_for_each_file(self):
        """For each file, release_lock is called with the file path and session_id."""
        files = ["f1.py", "f2.py"]
        with patch("plan_follow.coord_state.release_lock") as mock_unlock:
            with patch("plan_follow.tools.coordination.get_session_id", return_value="sess-2"):
                _auto_unlock_task_files({"files": files})
                assert mock_unlock.call_count == 2
                mock_unlock.assert_has_calls([
                    call("f1.py", "sess-2"),
                    call("f2.py", "sess-2"),
                ])

    def test_exception_caught_and_logged(self, caplog):
        """Exception during unlocking is caught and logged at debug."""
        caplog.set_level("DEBUG")
        with patch("plan_follow.coord_state.release_lock", side_effect=RuntimeError("unlock error")):
            _auto_unlock_task_files({"files": ["f.py"]})
            assert "Auto unlock failed (best-effort)" in caplog.text
