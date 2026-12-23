"""Coverage-Tests fuer tools/base.py (0.8.13, c1a) — Fehler- und Grenzpfade."""

from __future__ import annotations

import builtins
import fcntl
import json
import os
import time
from pathlib import Path

import pytest
from plan_follow import coord_state
from plan_follow.tools import base, coordination, session_register, session_scope
from plan_follow.tools.state import STATE


def _reset_state(monkeypatch):
    monkeypatch.setattr(STATE, "active_plan", None, raising=False)
    monkeypatch.setattr(STATE, "active_plan_id", None, raising=False)
    monkeypatch.setattr(STATE, "active_plan_sig", None, raising=False)


# ─── Kleine Helfer / Index ───────────────────────────────────────────────────


def test_parse_ts_und_index_owner(monkeypatch):
    assert base._parse_ts(None) is None
    assert base._parse_ts("kein-datum") is None
    assert base._parse_ts("2026-01-01T10:00:00Z") is not None

    monkeypatch.setattr(base, "get_session_id", lambda: "me")
    monkeypatch.setattr(base, "_session_registry",
                        lambda: {"other": {"plan_id": "p", "last_seen": "ungueltig"}})
    assert base.index_owner("p") == ""
    assert base.index_owner("") == ""

    monkeypatch.undo()
    monkeypatch.setattr(coord_state, "get_sessions",
                        lambda: (_ for _ in ()).throw(RuntimeError("kaputt")))
    assert base._session_registry() == {}


def test_write_json_atomic_mkdir_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base.Path, "mkdir",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("mkdir")))
    ziel = tmp_path / "i.json"
    base._write_json_atomic(ziel, {"a": 1})
    assert json.loads(ziel.read_text(encoding="utf-8")) == {"a": 1}


def test_write_json_atomic_cleanup_bei_baseexception(monkeypatch, tmp_path):
    monkeypatch.setattr(base.os, "replace",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("replace")))
    with pytest.raises(RuntimeError):
        base._write_json_atomic(tmp_path / "j.json", {"a": 1})
    assert list(tmp_path.glob("*.tmp")) == []


def test_register_own_plan_ohne_scope_und_sid(monkeypatch):
    monkeypatch.setattr(session_scope, "scope_key", lambda: "")
    base._register_own_plan({"plan_id": "p"})
    monkeypatch.setattr(session_scope, "scope_key", lambda: "scope")
    monkeypatch.setattr(base, "get_session_id", lambda: "")
    base._register_own_plan({"plan_id": "p"})


def test_index_status_hint_fehler(monkeypatch, tmp_path):
    idx = tmp_path / "idx.json"
    idx.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(base, "resolve_plans_index", lambda: idx)
    monkeypatch.setattr(base, "_load_plans_index",
                        lambda: (_ for _ in ()).throw(RuntimeError("index")))
    assert base.index_status_hint() == ""


def test_plans_index_lock_open_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(builtins, "open",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("open")))
    entered = False
    with base.plans_index_lock():
        entered = True
    assert entered


def test_plans_index_lock_flock_und_unlock_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(fcntl, "flock",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("flock")))
    with base.plans_index_lock():
        pass  # flock-Fehler beim Acquire wird geloggt

    calls = []

    def fake_flock(fd, op):
        calls.append(op)
        if op == fcntl.LOCK_UN:
            raise OSError("unlock")

    monkeypatch.setattr(fcntl, "flock", fake_flock)
    with base.plans_index_lock():
        pass  # unlock-Fehler wird geloggt
    assert fcntl.LOCK_UN in calls


def test_plans_index_lock_close_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(fcntl, "flock", lambda *a, **k: None)

    class FakeFH:
        def fileno(self):
            return 0

        def close(self):
            raise OSError("close")

    monkeypatch.setattr(builtins, "open", lambda *a, **k: FakeFH())
    with base.plans_index_lock():
        pass


def test_prune_index_sessions_invalid_updated():
    idx = {"sessions": {"s1": {"plan_id": "p", "updated": "kein-iso"}}}
    assert base._prune_index_sessions(idx) == 1
    assert "s1" not in idx["sessions"]


def test_update_plans_index_locked_fremder_owner_und_schreibfehler(monkeypatch):
    idx = {"active_plan_id": "fremd", "sessions": {}}
    monkeypatch.setattr(base, "_load_plans_index", lambda: idx)
    monkeypatch.setattr(base, "_own_index_session", lambda: "sid")
    monkeypatch.setattr(base, "index_owner", lambda pid: "other-session")
    monkeypatch.setattr(base, "_register_own_plan", lambda p: None)
    monkeypatch.setattr(base, "record_drift_warning", lambda hint: None, raising=False)
    monkeypatch.setattr(base, "_write_json_atomic",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("write")))
    plan = {"plan_id": "mine-c1a", "goal": "G", "current_task": "t1",
            "created": "2026-01-01T00:00:00+00:00"}
    base._update_plans_index_locked(plan)  # Schreibfehler im Fremd-Besitz-Zweig geloggt
    assert idx["active_plan_id"] == "fremd"


def test_update_plans_index_locked_fertiger_plan_und_schreibfehler(monkeypatch):
    idx = {"active_plan_id": "fremd", "sessions": {}}
    monkeypatch.setattr(base, "_load_plans_index", lambda: idx)
    monkeypatch.setattr(base, "_own_index_session", lambda: "")
    monkeypatch.setattr(base, "index_owner", lambda pid: "owner")
    monkeypatch.setattr(base, "_write_json_atomic", lambda *a, **k: None)
    base._update_plans_index_locked({"plan_id": "done", "goal": "G", "current_task": None})
    assert idx["active_plan_id"] == "fremd"

    idx2 = {"active_plan_id": "x", "sessions": {}}
    monkeypatch.setattr(base, "_load_plans_index", lambda: idx2)
    monkeypatch.setattr(base, "index_owner", lambda pid: "")
    monkeypatch.setattr(base, "_write_json_atomic",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("write")))
    base._update_plans_index_locked({"plan_id": "done2", "goal": "G", "current_task": None})
    assert "active_plan_id" not in idx2


def test_clear_plans_index_locked_schreibfehler(monkeypatch):
    idx = {"active_plan_id": "x", "sessions": {}}
    monkeypatch.setattr(base, "_load_plans_index", lambda: idx)
    monkeypatch.setattr(base, "_own_index_session", lambda: "")
    monkeypatch.setattr(base, "index_owner", lambda pid: "")
    monkeypatch.setattr(base, "_write_json_atomic",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("write")))
    base._clear_plans_index_locked()
    assert "active_plan_id" not in idx


def test_recover_plan_from_disk_index_oserror(monkeypatch, tmp_path):
    idx = tmp_path / "idx.json"
    idx.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(base, "resolve_plans_index", lambda: idx)
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_load_plans_index",
                        lambda: (_ for _ in ()).throw(OSError("index kaputt")))
    assert base._recover_plan_from_disk() is None


# ─── Schreib-Lock ────────────────────────────────────────────────────────────


def test_plan_write_lock_mkdir_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    monkeypatch.setattr(base.Path, "mkdir",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("mkdir")))
    entered = False
    with base.plan_write_lock("p1"):
        entered = True
    assert entered


def test_plan_write_lock_permission_error_holder(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    lock_dir = tmp_path / ".locks"
    lock_dir.mkdir()
    (lock_dir / "p2.lock").write_text("12345", encoding="utf-8")
    monkeypatch.setattr(os, "kill",
                        lambda pid, sig: (_ for _ in ()).throw(PermissionError("fremd")))
    entered = False
    with base.plan_write_lock("p2", timeout=-1):
        entered = True
    assert entered


def test_plan_write_lock_stat_oserror_und_alte_leere_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    lock_dir = tmp_path / ".locks"
    lock_dir.mkdir()
    lock_path = lock_dir / "p3.lock"
    lock_path.write_text("12345", encoding="utf-8")
    monkeypatch.setattr(os, "kill", lambda pid, sig: None)
    original_stat = Path.stat

    def fake_stat(self, *a, **k):
        if self == lock_path:
            raise OSError("stat")
        return original_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", fake_stat)
    entered = False
    with base.plan_write_lock("p3", timeout=-1):
        entered = True
    assert entered
    monkeypatch.undo()

    # Alte leere Lock-Datei gilt als Leiche und wird uebernommen
    lock_path.write_text("", encoding="utf-8")
    alt = time.time() - 120
    os.utime(lock_path, (alt, alt))
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    with base.plan_write_lock("p3", timeout=0):
        pass
    assert not lock_path.exists()


def test_plan_write_lock_valueerror_im_lockinhalt(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    lock_dir = tmp_path / ".locks"
    lock_dir.mkdir()
    (lock_dir / "p4.lock").write_text("abc", encoding="utf-8")
    entered = False
    with base.plan_write_lock("p4", timeout=-1):
        entered = True
    assert entered


def test_plan_write_lock_os_open_und_close_fehler(monkeypatch, tmp_path):
    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    (tmp_path / ".locks").mkdir()
    monkeypatch.setattr(base.os, "open",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("open")))
    entered = False
    with base.plan_write_lock("p5", timeout=0):
        entered = True
    assert entered
    monkeypatch.undo()

    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    monkeypatch.setattr(base.os, "close",
                        lambda fd: (_ for _ in ()).throw(OSError("close")))
    entered = False
    with base.plan_write_lock("p6", timeout=0):
        entered = True
    assert entered
    monkeypatch.undo()

    monkeypatch.setattr(base, "resolve_plans_dir", lambda: tmp_path)
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    monkeypatch.setattr(base.Path, "unlink",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("unlink")))
    entered = False
    with base.plan_write_lock("p7", timeout=0):
        entered = True
    assert entered


def test_looks_like_python_process_oserror():
    assert base._looks_like_python_process(999_999_999) is False


def test_prune_plan_backups_fehlerpfade(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "glob",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("glob")))
    assert base.prune_plan_backups(dir_path=tmp_path) == 0
    monkeypatch.undo()

    bak = tmp_path / "x.json.bak"
    bak.write_text("{}", encoding="utf-8")
    original_stat = Path.stat

    def fake_stat(self, *a, **k):
        if self == bak:
            raise OSError("stat bak")
        return original_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", fake_stat)
    assert base.prune_plan_backups(dir_path=tmp_path) == 0
    assert os.path.exists(bak)


# ─── _save_plan_locked / _load_plan ─────────────────────────────────────────


def _plan(pid="p", **kw):
    plan = {"plan_id": pid, "goal": "G", "created": "2026-01-01T00:00:00+00:00",
            "tasks": {"t1": {"id": "t1", "name": "T", "status": "pending"}},
            "current_task": "t1"}
    plan.update(kw)
    return plan


def test_save_plan_locked_ohne_plan_id(monkeypatch):
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    with pytest.raises(ValueError):
        base._save_plan_locked({"tasks": {"t1": {}}})


def test_save_plan_locked_konfliktkopie_oserror(monkeypatch):
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    path = base._plan_path("conflict-p")
    path.write_text(json.dumps(_plan("conflict-p")), encoding="utf-8")
    _reset_state(monkeypatch)
    monkeypatch.setattr(Path, "write_text",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("kopie")))
    with pytest.raises(base.PlanConflictError):
        base._save_plan_locked(_plan("conflict-p"), expected_sig="veraltet")


def test_save_plan_locked_kaputte_datei_ohne_backup(monkeypatch):
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    _reset_state(monkeypatch)
    monkeypatch.setattr(base, "_maybe_prune_plan_backups", lambda: None)
    path = base._plan_path("corrupt-existing")
    path.write_text("{kaputt", encoding="utf-8")
    base._save_plan_locked(_plan("corrupt-existing"))
    assert json.loads(path.read_text(encoding="utf-8"))["plan_id"] == "corrupt-existing"


def test_save_plan_locked_backup_utime_und_copy_fehler(monkeypatch):
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    monkeypatch.setattr(base, "_maybe_prune_plan_backups", lambda: None)
    _reset_state(monkeypatch)
    for pid in ("bak-utime", "bak-copy"):
        base._plan_path(pid).write_text(json.dumps(_plan(pid)), encoding="utf-8")

    monkeypatch.setattr(base.os, "utime",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("utime")))
    base._save_plan_locked(_plan("bak-utime", goal="neu"))

    monkeypatch.setattr(base.os, "utime", os.utime)
    monkeypatch.setattr(base.shutil, "copy2",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("copy")))
    base._save_plan_locked(_plan("bak-copy", goal="neu"))


def test_save_plan_locked_cleanup_unlink_oserror(monkeypatch):
    monkeypatch.setattr(base, "_ensure_dirs", lambda: None)
    _reset_state(monkeypatch)
    monkeypatch.setattr(base.os, "replace",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("replace")))
    monkeypatch.setattr(base.Path, "unlink",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("unlink")))
    with pytest.raises(OSError):
        base._save_plan_locked(_plan("cleanup-p"))


def test_load_plan_oserror_und_nicht_dict_backup():
    pfad = base._plan_path("dirplan")
    pfad.mkdir()
    assert base._load_plan("dirplan") is None
    pfad.rmdir()

    p2 = base._plan_path("bakkp")
    p2.write_text("{kaputt", encoding="utf-8")
    p2.with_suffix(".json.bak").write_text("[]", encoding="utf-8")
    assert base._load_plan("bakkp") is None


# ─── _get_active_plan / plan_for_write ───────────────────────────────────────


def test_get_active_plan_corrupt_cache_keep(monkeypatch):
    cache = _plan("cache-p")
    monkeypatch.setattr(STATE, "active_plan", cache)
    monkeypatch.setattr(STATE, "active_plan_id", "cache-p")
    monkeypatch.setattr(STATE, "active_plan_sig", None)
    monkeypatch.setattr(base, "_load_plan", lambda pid: None)
    monkeypatch.setattr(base, "_keep_cache_on_corruption", lambda pid: True)
    assert base._get_active_plan() is cache


def test_get_active_plan_recall_fehler_und_recover_false(monkeypatch):
    _reset_state(monkeypatch)
    monkeypatch.setattr(session_register, "recall_plan",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("register")))
    assert base._get_active_plan(recover=False) is None


def test_get_active_plan_disk_recovery_set_active(monkeypatch):
    _reset_state(monkeypatch)
    path = base._plan_path("recover-disk")
    plan = _plan("recover-disk")
    path.write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(session_register, "recall_plan", lambda *a, **k: None)
    monkeypatch.setattr(base, "_recover_plan_from_disk", lambda: "recover-disk")
    monkeypatch.setattr(base, "_foreign_plan_owner", lambda pid: "")
    got = base._get_active_plan()
    assert got is not None and STATE.active_plan_id == "recover-disk"


def test_get_active_plan_fts5_owner_guard(monkeypatch):
    _reset_state(monkeypatch)
    monkeypatch.setattr(session_register, "recall_plan", lambda *a, **k: None)
    monkeypatch.setattr(base, "_recover_plan_from_disk", lambda: None)
    monkeypatch.setattr(coordination, "_memory_recent_state",
                        lambda: {"plan_id": "mem-plan", "status": "active"})
    monkeypatch.setattr(base, "_foreign_plan_owner", lambda pid: "fremde-session")
    assert base._get_active_plan() is None


def test_plan_for_write_register_fehler(monkeypatch):
    _reset_state(monkeypatch)
    pid = "pf-reg"
    base._plan_path(pid).write_text(json.dumps(_plan(pid)), encoding="utf-8")
    monkeypatch.setattr(session_register, "remember_plan",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("register")))
    got = base.plan_for_write(pid)
    assert got is not None and got["plan_id"] == pid
