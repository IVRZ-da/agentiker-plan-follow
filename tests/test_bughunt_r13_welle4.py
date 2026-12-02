"""Regressionstests Bughunt 2026-12-02 (Runde 13), Welle 4 — Banner/Hooks.

R13-27  _get_coord_snapshot cachete my_sid+notifs prozessweit (30 s TTL): eine
        Session sah die Nachrichten und die eigene ID einer anderen.
R13-28  Banner-Frequenz hing nur an task_id; Task-IDs wiederholen sich
        planuebergreifend -> der neue Plan bekam bis zu 4 Turns keinen Banner.
R13-29  _build_task_header lief ohne _safe_section: files=null riss alle
        Banner-Sektionen mit.
R13-31  Padding mit len() statt Zellbreite: Emoji-Zeilen standen ueber.
"""

import contextvars
import sys
import types
from datetime import datetime, timezone

from plan_follow import coord_state, plan_core, plan_hooks
from plan_follow.tools import base as base_mod


def _fake_session_context(monkeypatch):
    """Gateway-ContextVar nachbilden (session_scope liest genau diesen Weg)."""
    cv = contextvars.ContextVar("sid", default="")

    def get_session_env(name, default=None):
        return cv.get() if name == "HERMES_SESSION_ID" else default

    mod = types.ModuleType("gateway.session_context")
    mod.get_session_env = get_session_env
    pkg = types.ModuleType("gateway")
    pkg.session_context = mod
    monkeypatch.setitem(sys.modules, "gateway", pkg)
    monkeypatch.setitem(sys.modules, "gateway.session_context", mod)
    return cv


# ─── R13-27 ──────────────────────────────────────────────────────────────────

def test_coord_snapshot_is_session_scoped(monkeypatch):
    cv = _fake_session_context(monkeypatch)
    coord_state.clear_notifications("r13-a")
    coord_state.clear_notifications("r13-b")
    coord_state.send_notification("r13-sender", "r13-a", "GEHEIM A")
    plan_hooks._coord_cache.clear()

    cv.set("r13-a")
    snap_a = plan_hooks._get_coord_snapshot()
    cv.set("r13-b")
    snap_b = plan_hooks._get_coord_snapshot()

    assert snap_a["my_sid"] == "r13-a"
    assert [n["message"] for n in snap_a["notifs"]] == ["GEHEIM A"]
    assert snap_b["my_sid"] == "r13-b"
    assert snap_b["notifs"] == [], "Session B sieht die Nachrichten von Session A"
    # Sessions/Locks duerfen weiterhin aus dem Cache kommen
    assert snap_a["sessions"] == snap_b["sessions"]


def test_coord_snapshot_cache_holds_no_session_fields():
    plan_hooks._coord_cache.clear()
    plan_hooks._get_coord_snapshot()
    cached, _ts = plan_hooks._coord_cache["snapshot"]
    assert set(cached) == {"sessions", "locks"}


# ─── R13-28 ──────────────────────────────────────────────────────────────────

def test_new_plan_with_same_task_id_gets_start_banner():
    sid = "sess-r13"
    pid_a = plan_core.create_plan(
        "Plan A", [{"id": "1", "name": "erster", "files": [], "verify": "test -f a"}]
    )
    assert plan_core.set_active_plan(pid_a)
    coord_state.register_session(sid, plan_id=pid_a, goal="Plan A")
    out_a = plan_hooks.on_pre_llm_call(session_id=sid, is_first_turn=False)
    assert out_a and "CURRENT TASK" in out_a

    # Zweiter Plan mit derselben Task-ID (normalize_tasks vergibt '1', '2', ...)
    pid_b = plan_core.create_plan(
        "Plan B", [{"id": "1", "name": "zweiter", "files": [], "verify": "test -f b"}]
    )
    assert plan_core.set_active_plan(pid_b)
    coord_state.register_session(sid, plan_id=pid_b, goal="Plan B")
    out_b = plan_hooks.on_pre_llm_call(session_id=sid, is_first_turn=False)
    assert out_b and "CURRENT TASK" in out_b, (
        "neuer Plan bekam keinen Startbanner (Frequenz haengt nur an task_id)"
    )
    assert "zweiter" in out_b


def test_banner_frequency_key_contains_plan_and_session():
    sid = "sess-key"
    plan_hooks._last_task_id = None
    pid = plan_core.create_plan("Key-Test", [{"id": "1", "name": "x", "files": [],
                                              "verify": "test -f x"}])
    assert plan_core.set_active_plan(pid)
    coord_state.register_session(sid, plan_id=pid, goal="Key-Test")
    plan_hooks.on_pre_llm_call(session_id=sid, is_first_turn=False)
    key = plan_hooks._last_task_key
    assert len(key) == 3
    assert key[0] == sid
    assert key[2] == "1"
    assert key[1], "plan_id fehlt im Frequenz-Schluessel"


# ─── R13-29 ──────────────────────────────────────────────────────────────────

def make_plan_dict(plan_id, files):
    return {
        "plan_id": plan_id,
        "goal": "files null",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "current_task": "t1",
        "tasks": {
            "t1": {"id": "t1", "status": "in_progress", "name": "Task Eins",
                   "files": files, "verify": "", "review_profile": "none",
                   "depends_on": []},
        },
    }


def test_task_header_survives_null_files():
    lines = plan_hooks._build_task_header({"task_id": "t1", "name": "x", "files": None})
    assert len(lines) == 4
    assert any("CURRENT TASK" in ln for ln in lines)


def test_banner_survives_plan_file_with_null_files():
    sid = "sess-null"
    base_mod._save_plan(make_plan_dict("r13-null-files", None))
    assert plan_core.set_active_plan("r13-null-files")
    coord_state.register_session(sid, plan_id="r13-null-files", goal="files null")

    out = plan_hooks.on_pre_llm_call(session_id=sid, is_first_turn=False)

    assert out is not None, "ein Task mit files=null hat den ganzen Banner verschluckt"
    assert "CURRENT TASK" in out


# ─── R13-31 ──────────────────────────────────────────────────────────────────

def test_cells_counts_wide_characters():
    assert plan_hooks._cells("abc") == 3
    assert plan_hooks._cells("✅") == 2
    assert plan_hooks._cells("✅ REVIEW PASSED") == 16


def test_banner_box_is_cell_wide_uniform():
    out = plan_hooks._build_banner(["║  ✅ REVIEW PASSED", "║  plain ascii line"])
    box = [ln.replace("[PLAN] ", "", 1) for ln in out.splitlines() if "║" in ln]
    widths = {plan_hooks._cells(ln) for ln in box}
    assert len(widths) == 1, f"Zellbreiten weichen ab: {sorted(widths)}"
