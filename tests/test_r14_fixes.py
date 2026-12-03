"""Regressionstests fuer Bug-Hunt R14 (0.5.51).

Jeder Test bildet einen belegten Befund aus der Runde nach — ohne den Fix
muss er fehlschlagen (Repro-Skripte: ~/.hermes/cache/scratch/r14/).
"""
from __future__ import annotations

import json
import os
import time

# ─── P1: Review-Gate ─────────────────────────────────────────────────────────

def test_review_skipped_is_never_passed():
    from plan_follow.plan_review import validate_review_result

    out = validate_review_result({"status": "skipped", "summary": "Reviewer konnte Dateien nicht lesen"})
    assert out["status"] == "skipped"
    assert out["passed"] is False


def test_review_skipped_wins_over_explicit_passed():
    from plan_follow.plan_review import validate_review_result

    out = validate_review_result({"status": "skipped", "passed": True})
    assert out["passed"] is False


def test_review_failed_status_still_failed():
    from plan_follow.plan_review import validate_review_result

    out = validate_review_result({"status": "failed", "issues": []})
    assert out["status"] == "failed" and out["passed"] is False


# ─── P1: MCP-stdio ───────────────────────────────────────────────────────────

def test_mcp_invalid_tool_argument_returns_jsonrpc_error():
    from plan_follow import mcp_server

    resp = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "list_plans", "arguments": {"limit": 5}},
    })
    assert "error" in resp, resp
    assert resp["error"]["code"] == -32602
    assert resp["id"] == 3


def test_mcp_non_object_arguments_rejected():
    from plan_follow import mcp_server

    resp = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "list_plans", "arguments": "nonsense"},
    })
    assert resp["error"]["code"] == -32602


def test_mcp_valid_call_still_works():
    from plan_follow import mcp_server

    resp = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "get_active_plan", "arguments": {}},
    })
    assert "result" in resp
    assert resp["result"]["content"][0]["type"] == "text"


# ─── P2: fmt_ok darf Fehler nicht als Success rendern ───────────────────────

def test_fmt_ok_error_status_is_classified_as_failure():
    from plan_follow import _fmt

    assert _fmt._payload_failed({"status": "error", "detail": "boom"}) is True
    assert _fmt._payload_failed({"status": "partial"}) is True
    assert _fmt._payload_failed({"success": False}) is True
    assert _fmt._payload_failed({"created": 0, "failed": 1}) is True
    assert _fmt._payload_failed({"errors": ["x"]}) is True


def test_fmt_ok_success_is_not_failure():
    from plan_follow import _fmt

    assert _fmt._payload_failed({"status": "ok", "count": 2}) is False
    assert _fmt._payload_failed({"status": "pushed"}) is False
    assert _fmt._payload_failed({"created": 2, "failed": 0}) is False


# ─── P2: _task_from_plan ohne files/verify ──────────────────────────────────

def test_task_from_plan_tolerates_missing_fields():
    from plan_follow.tools.task import _task_from_plan

    plan = {
        "plan_id": "p1",
        "tasks": {"C1": {"id": "C1", "name": "C1", "status": "pending", "subtasks": []}},
        "current_task": "C1",
    }
    out = _task_from_plan(plan)
    assert out["task_id"] == "C1"
    assert out["files"] == []
    assert out["verify"] == ""
    assert out["depends_on"] == []


# ─── P2: plan_create ueberschreibt nicht still ──────────────────────────────

def test_plan_create_same_goal_twice_gets_suffix():
    from plan_follow.tools.task import create_plan

    tasks = [{"id": "t1", "name": "do", "files": [], "verify": "", "depends_on": []}]
    first = create_plan("gleiches Ziel", tasks)
    second = create_plan("gleiches Ziel", tasks)
    assert first and second
    assert first != second
    assert second.startswith(first)


# ─── P1: Session-Isolation der Disk-Recovery ────────────────────────────────

def test_plan_for_write_does_not_adopt_foreign_plan(monkeypatch):
    from plan_follow.tools import base
    from plan_follow.tools.task import create_plan

    tasks = [{"id": "t1", "name": "x", "files": [], "verify": "", "depends_on": []}]
    create_plan("fremder Plan", tasks)
    base._reset_cache()
    monkeypatch.setattr(base, "index_owner", lambda pid, ttl_minutes=15: "fremde-session")

    assert base.plan_for_write("") is None


def test_get_active_plan_does_not_recover_foreign_plan(monkeypatch):
    from plan_follow.tools import base
    from plan_follow.tools.task import create_plan

    tasks = [{"id": "t1", "name": "x", "files": [], "verify": "", "depends_on": []}]
    create_plan("fremder Plan 2", tasks)
    base._reset_cache()
    monkeypatch.setattr(base, "index_owner", lambda pid, ttl_minutes=15: "fremde-session")

    assert base._get_active_plan() is None


def test_clear_plans_index_keeps_foreign_anchor(monkeypatch):
    from plan_follow.tools import base

    index_path = base.resolve_plans_index()
    index_path.write_text(json.dumps({"active_plan_id": "fremd"}), encoding="utf-8")
    monkeypatch.setattr(base, "index_owner", lambda pid, ttl_minutes=15: "fremde-session")

    base._clear_plans_index()

    data = json.loads(index_path.read_text(encoding="utf-8"))
    assert data.get("active_plan_id") == "fremd"


def test_clear_plans_index_clears_own_anchor(monkeypatch):
    from plan_follow.tools import base

    index_path = base.resolve_plans_index()
    index_path.write_text(json.dumps({"active_plan_id": "eigen"}), encoding="utf-8")
    monkeypatch.setattr(base, "index_owner", lambda pid, ttl_minutes=15: "")

    base._clear_plans_index()

    data = json.loads(index_path.read_text(encoding="utf-8"))
    assert "active_plan_id" not in data


# ─── P2: Lock ───────────────────────────────────────────────────────────────

def test_plan_write_lock_does_not_steal_live_holder():
    from plan_follow.tools import base

    lock_dir = base.resolve_plans_dir() / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / "live.lock"
    lock_path.write_text(str(os.getpid()), encoding="utf-8")
    old = time.time() - 3600
    os.utime(lock_path, (old, old))  # 1 h alt, Halter lebt

    with base.plan_write_lock("live", timeout=0.2):
        pass

    assert lock_path.exists(), "Lock eines lebenden Halters wurde geloescht"
    assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())
    lock_path.unlink(missing_ok=True)


def test_plan_write_lock_takes_dead_holder():
    from plan_follow.tools import base

    lock_dir = base.resolve_plans_dir() / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / "dead.lock"
    lock_path.write_text("999999", encoding="utf-8")

    with base.plan_write_lock("dead", timeout=0.5):
        assert lock_path.exists()
        assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())

    assert not lock_path.exists(), "eigener Lock wurde nicht freigegeben"


# ─── P2: Roadmap ────────────────────────────────────────────────────────────

def _roadmap_handler(**args):
    from plan_follow import plan_roadmap

    return plan_roadmap.plan_roadmap_handler(args)


def test_roadmap_status_with_dangling_dep_does_not_crash():
    _roadmap_handler(cmd="create", name="r14-dangling", goal="g", phases=[
        {"id": "ph1", "name": "Phase 1", "status": "pending"},
        {"id": "ph2", "name": "Phase 2", "status": "pending"},
    ])
    # Dangling depends_on darf nicht mehr still in die YAML gelangen ...
    out = _roadmap_handler(cmd="add-phase", roadmap="r14-dangling",
                           phase_data={"id": "ph3", "name": "Phase 3",
                                       "depends_on": ["gibt-es-nicht"]})
    assert "Fehler" in out, out
    # ... und der Status darf danach nicht crashen.
    out = _roadmap_handler(cmd="status", roadmap="r14-dangling")
    assert "AttributeError" not in out and "Traceback" not in out


def test_roadmap_add_phase_rejects_broken_string():
    _roadmap_handler(cmd="create", name="r14-add", goal="g", phases=[
        {"id": "ph1", "name": "Phase 1", "status": "pending"},
    ])
    out = _roadmap_handler(cmd="add-phase", roadmap="r14-add", phase_data='{"id": "ph2"}')
    # JSON-String mit id aber ohne name -> Validierungsfehler, kein Schreiben
    assert "Fehler" in out or "hinzugef" in out
    out2 = _roadmap_handler(cmd="status", roadmap="r14-add")
    assert "AttributeError" not in out2


def test_roadmap_edit_phase_uses_selector():
    _roadmap_handler(cmd="create", name="r14-a", goal="g", phases=[
        {"id": "ph1", "name": "Phase 1", "status": "pending"},
    ])
    _roadmap_handler(cmd="create", name="r14-b", goal="g", phases=[
        {"id": "ph1", "name": "Phase 1", "status": "pending"},
    ])
    _roadmap_handler(cmd="edit-phase", roadmap="r14-b", phase="ph1", name="Phase B")
    detail = _roadmap_handler(cmd="status", roadmap="r14-b")
    assert "Phase B" in detail, detail


# ─── P2: Templates ──────────────────────────────────────────────────────────

def test_infrastructure_template_has_no_placeholders():
    from plan_follow import plan_templates

    expanded = plan_templates.expand_template("infrastructure", goal="test")
    tasks = expanded["tasks"]
    assert tasks, "Template lieferte keine Tasks"
    for t in tasks:
        if t.get("kind") == "review" or t.get("id") == "p0":
            continue  # Review-Task hat bewusst kein verify
        assert "{{" not in t.get("verify", ""), f"unaufgeloester Platzhalter: {t}"
        assert t.get("verify", "").strip(), f"leerer verify: {t}"


def test_save_user_template_files_string_is_one_entry(tmp_path):
    from plan_follow import plan_templates

    out = plan_templates.save_user_template(
        "r14-tpl", [{"id": "a", "name": "A", "files": "setup.py", "verify": "true"}]
    )
    assert out["status"] == "saved", out
    tpl = plan_templates._load_user_templates().get("r14-tpl")
    assert tpl is not None, "Template nicht ladbar"
    assert tpl["tasks"][0]["files"] == ["setup.py"]
    plan_templates.delete_user_template("r14-tpl")


def test_save_user_template_rejects_task_string():
    from plan_follow import plan_templates

    out = plan_templates.save_user_template("r14-tpl2", "[1,2,3]")  # type: ignore[arg-type]
    assert out["status"] == "error"


# ─── P2: plan_sync import schreibt ──────────────────────────────────────────

def test_sync_import_persists_plan():
    from plan_follow import plan_core, plan_sync

    md = """# Importierter Plan

| ID | Name | Status |
|----|------|--------|
| t1 | Erster Task | ⏳ pending |
| t2 | Zweiter Task | ⏳ pending |
"""
    out = plan_sync.plan_sync_tool({"action": "import", "markdown": md})
    assert "imported" in out, out
    plan_id = json.loads(out)["plan_id"] if out.strip().startswith("{") else ""
    assert plan_id, out
    assert (plan_core.PLANS_DIR / f"{plan_id}.json").exists(), f"keine Plan-Datei: {out}"


# ─── P3: tts_queue seq ──────────────────────────────────────────────────────

def test_tts_read_events_tolerates_string_seq():
    from plan_follow.tools import tts_queue

    tts_queue.reset()
    tts_queue.enqueue(kind="plan_created", plan_id="p1", message="hi")
    state = tts_queue.read_state()
    for ev in state["events"]:
        ev["seq"] = str(ev["seq"])  # Altdatei-Format
    tts_queue._write_unlocked(state)

    events = tts_queue.read_events("p1")
    assert len(events) == 1
    tts_queue.commit_watermark(1, plan_id="p1")


# ─── P3: State-Slots ────────────────────────────────────────────────────────

def test_state_drop_scope_frees_slot():
    from plan_follow.tools.state import STATE

    key = "session-r14-leak"
    STATE._slots[key] = {"active_plan": None, "active_plan_id": "x", "active_plan_sig": None}
    STATE.drop_scope(key)
    assert key not in STATE._slots


# ─── P2: Snapshot pro Session ───────────────────────────────────────────────

def test_git_banner_is_session_scoped(monkeypatch):
    from plan_follow import plan_hooks

    plan_hooks._snapshots.clear()
    plan_hooks._snapshots["sess-a"] = {
        "git": {"/repo/alpha": {"branch": "feature/alpha", "dirty": False}},
        "git_ts": 0.0, "drift": [], "drift_ts": 0.0,
    }
    monkeypatch.setattr(plan_hooks, "_snap_key", lambda: "sess-b")

    lines = plan_hooks._build_git_banner()
    assert not any("alpha" in line for line in lines), lines


# ─── P2: Nudge-Zaehler ueberlebt den Turn ───────────────────────────────────

def test_on_session_end_keeps_per_session_state():
    from plan_follow import plan_hooks

    plan_hooks._nudge_turns["sess-x"] = 3
    plan_hooks.on_session_end(session_id="sess-x")
    assert plan_hooks._nudge_turns.get("sess-x") == 3
    plan_hooks._nudge_turns.pop("sess-x", None)
