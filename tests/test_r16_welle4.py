"""R16 Welle 4 — Regressionstests für die P3-Befunde (A3-A6, B10-B14, C3-C13)."""
import json
import threading

from plan_follow import coord_state, plan_todo
from plan_follow.tools import base as base_mod
from plan_follow.tools import plan_mgmt, session_register
from plan_follow.tools import task as task_mod
from plan_follow.tools.state import STATE

TASK = {"id": "a", "name": "A", "files": [], "verify": "", "review_profile": "none"}


def _create(goal: str, tasks: list, **kwargs) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kwargs}))


def _reset():
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


def _task(tid: str) -> dict:
    return {"id": tid, "name": tid.upper(), "files": [], "verify": "",
            "review_profile": "none", "depends_on": []}


# ── A4/A6: Register atomar und mit 0600 ─────────────────────────────────────

def test_register_parallele_writes_ohne_verlust():
    session_register._letzte_pruenung = 0
    fehler: list[int] = []

    def schreiben():
        for _ in range(150):
            if not session_register.remember_plan("p-parallel", session="s-w4"):
                fehler.append(1)

    threads = [threading.Thread(target=schreiben) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not fehler, f"{len(fehler)} von 300 Writes fehlgeschlagen"
    assert session_register.recall_plan("s-w4") == "p-parallel"
    assert list(session_register.register_dir().glob("*.tmp")) == []


def test_register_datei_ist_0600():
    assert session_register.remember_plan("p-mode", session="s-w4")
    pfad = next(session_register.register_dir().glob("*.json"))
    assert (pfad.stat().st_mode & 0o777) == 0o600, oct(pfad.stat().st_mode)


# ── A5: forget_plan bei abort/delete/archive ────────────────────────────────

def test_abort_entfernt_register(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-w4")
    created = _create("abort register", [TASK])
    assert session_register.recall_plan() == created["plan_id"]

    plan_mgmt.abort_plan()

    assert session_register.recall_plan() is None


def test_delete_entfernt_register(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-w4")
    created = _create("delete register", [TASK])
    assert session_register.recall_plan() == created["plan_id"]

    plan_mgmt.delete_plan(created["plan_id"])

    assert session_register.recall_plan() is None


def test_archive_entfernt_register(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "s-w4")
    created = _create("archive register", [TASK])
    assert session_register.recall_plan() == created["plan_id"]

    plan_mgmt.archive_plan(created["plan_id"])

    assert session_register.recall_plan() is None


# ── A3: kein Besitz aus einem Thread ohne Session-Kontext ───────────────────

def test_kein_besitz_ohne_session_kontext(monkeypatch):
    monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
    monkeypatch.delenv("SESSION_ID", raising=False)
    vorher = dict(coord_state.get_sessions())

    base_mod._register_own_plan({"plan_id": "p-x", "goal": "x"})

    assert coord_state.get_sessions() == vorher


# ── B10: auto_retry typisiert ───────────────────────────────────────────────

def test_auto_retry_string_ist_ganzzahl():
    _create("retry probe", [{**TASK, "verify": "test -d /", "stage": False}])
    out = json.loads(task_mod.plan_complete_tool(
        {"task_id": "a", "skip_review": True, "auto_verify": True, "auto_retry": "2"}
    ))
    assert out.get("status") == "completed", out


def test_auto_retry_ungueltig_meldet_fehler():
    _create("retry bad", [{**TASK, "verify": "test -d /", "stage": False}])
    out = json.loads(task_mod.plan_complete_tool(
        {"task_id": "a", "skip_review": True, "auto_verify": True, "auto_retry": "viele"}
    ))
    assert "error" in out, out
    assert "auto_retry" in out["error"]


# ── B11: plan_todo meldet übersprungene Items ──────────────────────────────

def test_plan_todo_meldet_uebersprungenes_completed():
    _create("todo skip", [_task("a"), _task("b")],
            parallel_groups={"g1": {"tasks": ["a", "b"]}})
    data = json.loads(plan_todo.plan_todo_tool(
        {"todos": [{"id": "b", "status": "completed"}], "merge": True}
    ))
    assert data["summary"]["completed"] == 0, data["summary"]
    assert data["skipped"] and data["skipped"][0]["id"] == "b", data


# ── B12: Gruppen natürlich sortiert ────────────────────────────────────────

def test_gruppen_natuerlich_sortiert():
    created = _create("group sort", [_task("a"), _task("b")],
                      parallel_groups={"g1": {"tasks": ["a"]},
                                       "g2": {"tasks": []},
                                       "g10": {"tasks": ["b"]}})
    plan = base_mod._load_plan(created["plan_id"])
    assert list(plan["parallel_groups"]) == ["g1", "g2", "g10"], list(plan["parallel_groups"])


# ── B13: Compound-verify kann nicht grün lügen ─────────────────────────────

def test_compound_task_hat_kein_echo_verify():
    from plan_follow import plan_decompose

    created = _create("compound probe", [TASK])
    result = plan_decompose.create_compound_task(
        "Container", [{"id": "s1", "name": "Sub", "files": [], "verify": ""}]
    )
    assert result.get("status") == "created", result
    plan = base_mod._load_plan(created["plan_id"])
    compound = plan["tasks"][result["task_id"]]
    assert compound["verify"] == "", compound["verify"]


# ── B14: PlanConflictError erreicht den Tool-Rand nicht ────────────────────

def test_plan_konflikt_wird_als_fehlerbox_gemeldet(monkeypatch):
    from plan_follow import plan_core
    from plan_follow.tools.base import PlanConflictError

    _create("conflict probe", [TASK])

    def konflikt(task_id):
        raise PlanConflictError("Testkonflikt")

    monkeypatch.setattr(plan_core, "complete_task", konflikt)
    out = json.loads(task_mod.plan_complete_tool({"task_id": "a", "skip_review": True}))
    assert "error" in out, out
    assert "anderen Prozess" in out["error"], out


# ── C3: Heartbeat nur bei alter last_seen ──────────────────────────────────

def test_heartbeat_nur_wenn_last_seen_alt():
    from plan_follow import plan_hooks

    coord_state.register_session("s-hb", plan_id="", goal="", cwd="")
    assert plan_hooks._heartbeat_due("s-hb") is False

    daten = json.loads(coord_state.SESSIONS_FILE.read_text(encoding="utf-8"))
    daten["s-hb"]["last_seen"] = "2020-01-01T00:00:00+00:00"
    coord_state.SESSIONS_FILE.write_text(json.dumps(daten), encoding="utf-8")

    assert plan_hooks._heartbeat_due("s-hb") is True


# ── C4: Notifications toter Sessions verfallen ─────────────────────────────

def test_cleanup_loescht_notifications_toter_sessions():
    coord_state.register_session("s-tot", plan_id="", goal="", cwd="")
    coord_state.send_notification("s-other", "s-tot", "hallo")
    assert coord_state.get_notifications("s-tot", mark_read=False)

    coord_state.cleanup_stale_sessions(0)

    assert coord_state.get_notifications("s-tot", mark_read=False) == []


# ── C5: TTS-Dedupe ist plan-scoped ─────────────────────────────────────────

def test_tts_legacy_dedupe_ist_plan_scoped(monkeypatch):
    from plan_follow import plan_hooks

    plan_hooks._tts_announced_legacy.clear()
    monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: {
        "plan_id": "p1", "goal": "G1", "tasks": {"a": {}},
        "tts_flags": {"plan_created": True},
    })
    erste = plan_hooks._build_tts_banner("s-tts")
    assert any("plan_created" in z for z in erste), erste

    monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: {
        "plan_id": "p2", "goal": "G2", "tasks": {"a": {}},
        "tts_flags": {"plan_created": True},
    })
    zweite = plan_hooks._build_tts_banner("s-tts")
    assert any("plan_created" in z for z in zweite), "zweiter Plan schweigt"


# ── C6: Banner kennt den Review-Zustand "stale" ────────────────────────────

def test_banner_zeigt_review_stale(monkeypatch):
    from plan_follow import plan_core, plan_hooks

    monkeypatch.setattr(plan_core, "get_task_review_state", lambda c: "stale")
    lines = plan_hooks._build_review_banner({"task_id": "a", "review_profile": "unit-test"})
    assert any("VERALTET" in z for z in lines), lines


# ── C7: Lock-since bleibt beim Renew stehen ────────────────────────────────

def test_lock_since_bleibt_beim_renew():
    coord_state.acquire_lock("/tmp/r16-w4-lock", "s-lock")
    since = coord_state.get_locks()["/tmp/r16-w4-lock"]["since"]

    coord_state.acquire_lock("/tmp/r16-w4-lock", "s-lock")

    assert coord_state.get_locks()["/tmp/r16-w4-lock"]["since"] == since


# ── C8/C9: Dashboard ───────────────────────────────────────────────────────

def test_dashboard_prefix_liefert_keinen_fremden_plan(tmp_path):
    from fastapi import HTTPException

    from dashboard import plugin_api

    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "alpha-2.json").write_text(
        json.dumps({"plan_id": "alpha-2", "tasks": {}}), encoding="utf-8"
    )
    try:
        plugin_api._safe_plan_path(plans, "alpha")
    except HTTPException as exc:
        assert exc.status_code == 404, exc.status_code
    else:  # pragma: no cover
        raise AssertionError("Prefix-Fallback lieferte einen fremden Plan")


def test_dashboard_fehler_ohne_pfad(tmp_path, monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from dashboard import plugin_api

    plans = tmp_path / "plans"
    plans.mkdir()
    datei = plans / "geheim.json"
    datei.write_text("{}", encoding="utf-8")
    datei.chmod(0o000)
    monkeypatch.setattr(plugin_api, "_get_plans_dir", lambda: plans)
    try:
        asyncio.run(plugin_api.get_plan("geheim"))
    except HTTPException as exc:
        assert exc.status_code == 500
        assert str(tmp_path) not in str(exc.detail), exc.detail
    else:  # pragma: no cover
        raise AssertionError("get_plan haette scheitern muessen")
    finally:
        datei.chmod(0o600)


# ── C10/C11: MCP ───────────────────────────────────────────────────────────

def test_mcp_notification_bekommt_keine_antwort():
    from plan_follow import mcp_server

    assert mcp_server.handle_request(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}
    ) is None
    antwort = mcp_server.handle_request({"jsonrpc": "2.0", "id": 7, "method": "ping"})
    assert antwort is not None and antwort["id"] == 7


def test_mcp_stdio_meldet_parse_fehler():
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "mcp_server.py", "--transport", "stdio"],
        cwd="/home/jo/dev/plugins/plan_follow",
        input='{kaputt\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n',
        capture_output=True, text=True, timeout=60,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "/home/jo/dev/plugins"},
    )
    zeilen = [z for z in (proc.stdout or "").splitlines() if z.strip()]
    assert any("-32700" in z for z in zeilen), proc.stdout
    assert any('"id": 7' in z for z in zeilen), proc.stdout


# ── C12: Quarantäne-Namen eindeutig ────────────────────────────────────────

def test_quarantaene_namen_kollidieren_nicht(tmp_path):
    datei = tmp_path / "sessions.json"
    for _ in range(2):
        datei.write_text("{kaputt", encoding="utf-8")
        coord_state._atomic_read(datei)

    reste = list(tmp_path.glob("sessions.json.corrupt-*"))
    assert len(reste) == 2, [r.name for r in reste]


# ── C13: Fingerprint bleibt stabil, FIPS-fest ──────────────────────────────

def test_scope_fingerprint_stabil():
    from plan_follow.tools.review import _scope_fingerprint

    fp = _scope_fingerprint({"files": ["a.py"], "verify": "x", "review_profile": "none"})
    assert len(fp) == 16
    assert fp == _scope_fingerprint(
        {"files": ["a.py"], "verify": "x", "review_profile": "none"}
    )
