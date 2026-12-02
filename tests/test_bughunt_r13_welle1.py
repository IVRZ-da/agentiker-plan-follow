"""Regressionstests Bughunt 2026-12-02 (Runde 13), Welle 1 — die drei P1.

R13-01  Template-Name war ungeprueft → Schreiben/Loeschen von *.yaml ausserhalb
        TEMPLATES_DIR ("../x").
R13-02  Sessions/Notifications ohne _state_lock → Lost Updates (24 Prozesse:
        22/24 Sessions, 22/24 Notifications).
R13-20  plan_id wurde als Pfadanteil benutzt → plan_delete loeschte beliebige
        *.json ausserhalb PLANS_DIR; create_plan(plan_id_override="../../x")
        liess eine rohe FileNotFoundError aus dem Tool entkommen.

Ohne die Fixes sind die ersten fuenf Tests rot (ValueError/kein Fehlerstatus bzw.
Datei verschwindet), die Lock-Tests rot, weil kein Lock gehalten wird.
"""

import json
import threading

import pytest
from plan_follow import coord_state, plan_core, plan_templates
from plan_follow.tools import base as base_mod
from plan_follow.tools import plan_mgmt


@pytest.fixture()
def victim(tmp_path):
    """Eine *.json ausserhalb von PLANS_DIR, die ein Traversal-Angriff trifft."""
    target = base_mod.resolve_plans_dir().parent / "victim.json"
    target.write_text(json.dumps({"secret": True}), encoding="utf-8")
    return target


# ─── R13-20: plan_id als Pfadanteil ──────────────────────────────────────────

def test_plan_path_rejects_traversal():
    with pytest.raises(ValueError, match="Ungueltige plan_id"):
        base_mod._plan_path("../victim")
    with pytest.raises(ValueError):
        base_mod._plan_path("a/b")
    with pytest.raises(ValueError):
        base_mod._plan_path(".hidden")


def test_plan_delete_rejects_traversal(victim):
    result = plan_mgmt.delete_plan("../victim")
    assert result["status"] == "error"
    assert "Ungueltige plan_id" in result["message"]
    assert victim.exists(), "Datei ausserhalb PLANS_DIR wurde geloescht"


def test_plan_archive_and_restore_reject_traversal(victim):
    assert plan_mgmt.archive_plan("../victim")["status"] == "error"
    assert plan_mgmt.restore_plan("../victim")["status"] == "error"
    assert victim.exists()


def test_create_plan_rejects_traversal_override():
    with pytest.raises(ValueError, match="Ungueltige plan_id"):
        plan_core.create_plan("x", [{"id": "T1", "name": "a", "files": [], "verify": ""}],
                              plan_id_override="../../../outside")


def test_plan_create_tool_reports_invalid_id_instead_of_traceback():
    from plan_follow import plan_tools

    out = plan_tools.plan_create_tool({
        "goal": "x",
        "tasks": [{"id": "T1", "name": "a", "files": [], "verify": ""}],
        "plan_id": "../../outside",
    })
    assert "Ungueltige plan_id" in out
    assert "Traceback" not in out


def test_load_plan_is_tolerant_for_unsafe_id():
    """Lesepfade (Banner/Hooks) duerfen an einer kaputten ID nicht werfen."""
    assert base_mod._load_plan("../victim") is None


# ─── R13-01 + R13-03: Template-Name und YAML ─────────────────────────────────

def test_save_template_rejects_traversal(tmp_path):
    outside = plan_templates.TEMPLATES_DIR.parent / "ausserhalb.yaml"
    result = plan_templates.save_user_template(
        "../ausserhalb", [{"id": "T1", "name": "x", "files": [], "verify": "test -f x"}]
    )
    assert result["status"] == "error"
    assert not outside.exists()
    assert not (plan_templates.TEMPLATES_DIR / ".." / "ausserhalb.yaml").exists()


def test_delete_template_rejects_traversal():
    result = plan_templates.delete_user_template("../../etc/passwd")
    assert result["status"] == "error"


def test_template_with_colon_and_quote_roundtrips():
    """':' in description und \"'\" in verify machten die YAML unlesbar (R13-03)."""
    name = "r13-quote-test"
    tasks = [{"id": "T1", "name": "a", "files": ["a.py"],
              "verify": "bash -c 'exit 1' || true", "depends_on": []}]
    saved = plan_templates.save_user_template(name, tasks, description="Fix: Fehler beheben")
    try:
        assert saved["status"] == "saved"
        assert name in plan_templates.get_template_names()
        detail = plan_templates.get_template_detail(name)
        assert detail is not None and detail["task_count"] == 1
        expanded = plan_templates.expand_template(name)
        by_id = {t["id"]: t for t in expanded["tasks"]}
        assert by_id["T1"]["verify"] == "bash -c 'exit 1' || true"
    finally:
        plan_templates.delete_user_template(name)


# ─── R13-02: State-Lock um Sessions/Notifications ────────────────────────────

def test_coord_mutations_take_state_lock(monkeypatch):
    """Jede mutierende Funktion muss die State-Lock betreten."""
    calls = []

    from contextlib import contextmanager

    from plan_follow import coord_state as cs

    @contextmanager
    def _counting_lock():
        calls.append("enter")
        try:
            yield
        finally:
            calls.append("exit")

    monkeypatch.setattr(cs, "_state_lock", _counting_lock)
    sid = "r13-lock-session"
    cs.register_session(sid, plan_id="p", goal="g")
    calls.clear()
    cs.update_session(sid, plan_id="p2")
    assert calls == ["enter", "exit"], f"update_session ohne State-Lock: {calls}"
    calls.clear()
    cs.unregister_session(sid)
    assert calls == ["enter", "exit"], f"unregister_session ohne State-Lock: {calls}"
    calls.clear()
    cs.send_notification("a", "b", "msg")
    assert calls == ["enter", "exit"], f"send_notification ohne State-Lock: {calls}"
    calls.clear()
    cs.get_notifications("b")
    assert calls == ["enter", "exit"], f"get_notifications ohne State-Lock: {calls}"
    calls.clear()
    cs.clear_notifications("b")
    assert calls == ["enter", "exit"], f"clear_notifications ohne State-Lock: {calls}"


def test_state_lock_is_reentrant():
    """acquire_lock haelt die Lock und ruft send_notification — sonst Deadlock."""
    done = []

    def worker():
        with coord_state._state_lock():
            coord_state.send_notification("r13", "r13-ziel", "verschachtelt")
            done.append(True)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(10)
    assert done == [True], "verschachtelter Erwerb blockiert (Selbst-Deadlock)"


def test_register_session_loses_nothing_under_threads():
    sid = "r13-race"
    coord_state.clear_notifications(sid)

    def worker(n):
        for i in range(3):
            coord_state.register_session(f"r13-{n}-{i}", plan_id="p", goal="g")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    sessions = coord_state.get_sessions()
    missing = [f"r13-{n}-{i}" for n in range(12) for i in range(3) if f"r13-{n}-{i}" not in sessions]
    assert not missing, f"Sessions verloren (Lost Update): {missing}"


def test_notification_ids_are_unique_per_recipient():
    coord_state.clear_notifications("r13-dup")
    ids = [coord_state.send_notification(f"sender{i}", "r13-dup", "m")["id"] for i in range(5)]
    assert len(set(ids)) == len(ids), f"kollidierende Notification-IDs: {ids}"
    got = coord_state.get_notifications("r13-dup")
    assert len(got) == 5
    assert coord_state.get_notifications("r13-dup") == []
