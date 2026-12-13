"""Regressionstests fuer Bug-Hunt Runde 15 — Fixwelle 3 (0.5.57).

Session-Isolation: Thread-Vererbung, Housekeeping-Marker, plans_index-Lock,
Heartbeat-Frequenz, Drift-Dedupe. Repros: ~/.hermes/cache/scratch/r15/.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone

# ─── R15-A1: get_session_id vererbt nicht an fremde Threads ─────────────────


class TestSessionIdThread:
    def test_session_id_thread_does_not_inherit_main_id(self, monkeypatch):
        from plan_follow.tools import base

        base.reset_session_id()
        monkeypatch.setattr(base, "_runtime_session_id", lambda: "sess-A")
        assert base.get_session_id() == "sess-A"

        # Im fremden Thread liefert die Laufzeit nichts (Env gehoert dem Main-Thread)
        monkeypatch.setattr(base, "_runtime_session_id", lambda: "")
        seen = {}

        def worker():
            seen["first"] = base.get_session_id()
            seen["second"] = base.get_session_id()

        t = threading.Thread(target=worker)
        t.start()
        t.join()

        assert seen["first"] != "sess-A", "Thread erbte die Main-Session"
        assert seen["first"] == seen["second"], "Thread-ID muss stabil sein"
        # Der Main-Thread behaelt seine gecachte ID
        assert base.get_session_id() == "sess-A"

    def test_session_id_thread_two_threads_get_different_ids(self, monkeypatch):
        from plan_follow.tools import base

        base.reset_session_id()
        monkeypatch.setattr(base, "_runtime_session_id", lambda: "")
        results = {}

        def worker(name):
            results[name] = base.get_session_id()

        threads = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert results["t0"] != results["t1"]

    def test_session_id_thread_own_runtime_wins(self, monkeypatch):
        from plan_follow.tools import base

        base.reset_session_id()
        results = {}

        def worker():
            # Im Thread mit eigenem Kontext gewinnt die Laufzeit-ID
            monkeypatch.setattr(base, "_runtime_session_id", lambda: "sess-T")
            results["id"] = base.get_session_id()

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        assert results["id"] == "sess-T"

    def test_session_id_thread_reset_clears(self, monkeypatch):
        from plan_follow.tools import base

        base.reset_session_id()
        monkeypatch.setattr(base, "_runtime_session_id", lambda: "")
        base.reset_session_id()
        first = base.get_session_id()
        base.reset_session_id()
        second = base.get_session_id()
        assert first != second


# ─── R15-A2: Housekeeping darf keinen fremden Besitz-Marker loeschen ────────


class TestHousekeepingMarker:
    def test_housekeeping_marker_keeps_foreign_plan(self, monkeypatch):
        from plan_follow import coord_state, plan_hooks

        coord_state.register_session("sess-A", plan_id="P1", goal="Demo")
        monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: None)
        monkeypatch.setattr(plan_hooks, "_release_locks_for_plan", lambda *a, **k: 0)

        plan_hooks._do_coordination_housekeeping(None, session_id="sess-A")

        entry = coord_state.get_session("sess-A")
        assert entry["plan_id"] == "P1", entry
        assert entry["goal"] == "Demo", entry

    def test_housekeeping_marker_writes_known_plan(self, monkeypatch):
        from plan_follow import coord_state, plan_hooks

        coord_state.register_session("sess-C", plan_id="", goal="")
        monkeypatch.setattr(
            plan_hooks, "_hook_active_plan",
            lambda: {"plan_id": "P9", "goal": "X", "tasks": {}},
        )
        monkeypatch.setattr(plan_hooks, "_release_locks_for_plan", lambda *a, **k: 0)
        monkeypatch.setattr(plan_hooks, "_plan_finished", lambda plan: False)

        plan_hooks._do_coordination_housekeeping(None, session_id="sess-C")

        entry = coord_state.get_session("sess-C")
        assert entry["plan_id"] == "P9"
        assert entry["goal"] == "X"

    def test_housekeeping_marker_update_session_semantics(self):
        from plan_follow import coord_state

        coord_state.register_session("sess-B", plan_id="P2", goal="G")
        coord_state.update_session("sess-B", plan_id=None, goal=None, cwd=None)
        entry = coord_state.get_session("sess-B")
        assert entry["plan_id"] == "P2"
        assert entry["goal"] == "G"

        coord_state.update_session("sess-B", plan_id="")
        assert coord_state.get_session("sess-B")["plan_id"] == ""


# ─── R15-A3: plans_index RMW unter Lock ─────────────────────────────────────


class TestIndexLock:
    def test_index_lock_registers_own_plan(self, monkeypatch):
        import json

        from plan_follow import coord_state
        from plan_follow.tools import base

        # Session-Kontext setzen: seit R16-A3 traegt _register_own_plan ohne
        # Session (scope_key() == "") keinen Besitz ein.
        monkeypatch.setenv("HERMES_SESSION_ID", "s-own")

        base._update_plans_index(
            {"plan_id": "P-A", "goal": "g", "current_task": "t1", "created": ""}
        )

        index = json.loads(base.resolve_plans_index().read_text(encoding="utf-8"))
        assert index["active_plan_id"] == "P-A"
        # Eigene Session steht in sessions.json (sonst kennt die Besitz-Pruefung
        # den ersten Schreiber nicht)
        sid = base.get_session_id()
        entry = coord_state.get_session(sid)
        assert entry is not None and entry["plan_id"] == "P-A"

    def test_index_lock_serializes_two_writers(self, monkeypatch):
        import json
        import threading

        from plan_follow import coord_state
        from plan_follow.tools import base

        ids = {"t0": "sess-0", "t1": "sess-1"}
        monkeypatch.setattr(
            base, "get_session_id",
            lambda: ids[threading.current_thread().name],
        )
        # scope_key() muss einen Kontext sehen, sonst tritt A3 in Kraft.
        monkeypatch.setenv("HERMES_SESSION_ID", "sess-env")
        errors = []

        def worker(pid):
            try:
                base._update_plans_index(
                    {"plan_id": pid, "goal": pid, "current_task": "t1", "created": ""}
                )
            except Exception as exc:  # noqa: BLE001 - im Thread sichtbar machen
                errors.append((pid, exc))

        threads = [
            threading.Thread(target=worker, args=(f"P-{i}",), name=f"t{i}")
            for i in range(2)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, errors
        index = json.loads(base.resolve_plans_index().read_text(encoding="utf-8"))
        assert index["active_plan_id"] in ("P-0", "P-1")
        # Beide Sessions haben ihren Plan registriert — keine ist verloren
        registered = {s.get("plan_id") for s in coord_state.get_sessions().values()}
        assert {"P-0", "P-1"} <= registered, coord_state.get_sessions()

    def test_index_lock_file_exists(self):
        from plan_follow.tools import base

        base._update_plans_index({"plan_id": "P-B", "goal": "g", "current_task": "t1"})
        assert (base.resolve_plans_dir() / ".plans_index.lock").exists()


# ─── R15-A4: Heartbeat entkoppelt von der Banner-Frequenz ───────────────────


class TestHeartbeat:
    def test_heartbeat_stale_cleanup_keeps_live_pid(self):
        from plan_follow import coord_state

        coord_state.register_session("sess-live", plan_id="P1")
        sessions = coord_state.get_sessions()
        # last_seen 90 Min alt — PID lebt, also innerhalb der Gnadenfrist
        sessions["sess-live"]["last_seen"] = (
            datetime.now(timezone.utc) - timedelta(minutes=90)
        ).isoformat()
        sessions["sess-dead"] = {
            "registered": "2020-01-01T00:00:00+00:00",
            "last_seen": "2020-01-01T00:00:00+00:00",
            "plan_id": "P2",
            "goal": "",
            "cwd": "",
            "pid": 999999,  # existiert nicht
        }
        coord_state.SESSIONS_FILE.write_text(json.dumps(sessions))

        removed = coord_state.cleanup_stale_sessions(60)
        assert removed == 1
        assert coord_state.get_session("sess-live") is not None
        assert coord_state.get_session("sess-dead") is None
        assert coord_state.get_session("sess-live")["pid"] == os.getpid()

    def test_heartbeat_runs_every_turn(self, monkeypatch):
        from plan_follow import plan_hooks

        calls = []
        monkeypatch.setattr(
            plan_hooks, "_do_coordination_housekeeping",
            lambda current, session_id="": calls.append(session_id) or 0,
        )
        monkeypatch.setattr(plan_hooks, "_try_session_recovery", lambda kwargs: None)
        monkeypatch.setattr(
            plan_hooks.plan_core, "get_current_task_fresh",
            lambda sid: {"task_id": "t1", "plan_id": "p"},
        )
        monkeypatch.setattr(
            plan_hooks.plan_core, "_get_active_plan",
            lambda recover=False: {"plan_id": "p"},
        )
        monkeypatch.setattr(plan_hooks, "_safe_section", lambda *a, **k: None)
        monkeypatch.setattr(plan_hooks, "_build_banner", lambda lines, session_id="": "BANNER")

        plan_hooks._banner_turn_counter = 0
        plan_hooks._last_task_id = None
        plan_hooks._last_task_key = ()

        plan_hooks.on_pre_llm_call(session_id="sess-X")
        plan_hooks.on_pre_llm_call(session_id="sess-X")

        assert len(calls) == 2, f"Housekeeping lief {len(calls)}x statt 2x"


# ─── R15-A5: Drift-Dedupe je Session ────────────────────────────────────────


class TestDriftReported:
    def _entry(self):
        return {"git": {}, "git_ts": 0.0, "drift": ["src/x.py"], "drift_ts": 0.0}

    def test_drift_reported_per_session(self, monkeypatch):
        from plan_follow import plan_hooks

        state = {"sid": "A"}
        plan_hooks._drift_reported.clear()
        plan_hooks._snapshots.clear()
        monkeypatch.setattr(plan_hooks, "_snap_key", lambda: state["sid"])
        monkeypatch.setattr(plan_hooks.plan_core, "get_drift_warnings", lambda: [])
        plan_hooks._snapshots["A"] = self._entry()
        plan_hooks._snapshots["B"] = self._entry()

        state["sid"] = "A"
        lines_a = plan_hooks._build_drift_banner()
        state["sid"] = "B"
        lines_b = plan_hooks._build_drift_banner()

        assert any("DRIFT DETECTED" in line for line in lines_a), lines_a
        assert any("DRIFT DETECTED" in line for line in lines_b), lines_b

    def test_drift_reported_same_session_is_deduped(self, monkeypatch):
        from plan_follow import plan_hooks

        plan_hooks._drift_reported.clear()
        plan_hooks._snapshots.clear()
        monkeypatch.setattr(plan_hooks, "_snap_key", lambda: "A")
        monkeypatch.setattr(plan_hooks.plan_core, "get_drift_warnings", lambda: [])
        plan_hooks._snapshots["A"] = self._entry()

        first = plan_hooks._build_drift_banner()
        second = plan_hooks._build_drift_banner()
        assert first, "erster Banner muss Drift zeigen"
        assert second == [], "zweiter Banner darf nichts wiederholen"

    def test_drift_reported_finalize_clears(self, monkeypatch):
        from plan_follow import plan_hooks

        plan_hooks._drift_reported["S"] = (("x",), ())
        monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: None)
        monkeypatch.setattr(plan_hooks, "_release_locks_for_plan", lambda *a, **k: 0)

        plan_hooks.on_session_finalize(session_id="S")

        assert "S" not in plan_hooks._drift_reported
