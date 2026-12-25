"""Regressionstests Bug-Hunt Runde 17 (2026-12-24), Welle 4 — offene P3.

R17-A9  mutate_state_file migriert v0 ohne .bak.
R17-A10 plan_create ignoriert stage='false' (String): State wird angelegt.
R17-B6  plan_create verwirft ungueltiges acceptance still, plan_update lehnt es ab.
R17-B7  Task-Split: Monkeypatch-Fassade deckt nur _save_plan/_load_plan.
R17-B8  plan_search include_archived='false' ist truthy.
R17-B9  Kaputtes User-Template (tasks kein Liste) -> AttributeError in plan_create.
R17-B10 analyze: depends_on als String erzeugt Phantom-Findings je Zeichen.
R17-B11 Schema/Description-Drift: D2-Verify-Kennzahlen fehlen in plan_admin-Doku.
R17-B12 archive_stale meldet status archived auch wenn kein Plan archiviert wurde.
R17-C6  _drop_session_maps raeumt Session-Maps mit falschen Schluesselformaten auf.
R17-C7  Naiver Timestamp in notifications.json laesst TTL-Pruning mit TypeError scheitern.
R17-C8  Stale-Lock-Banner nutzt since statt heartbeat.
R17-C9  save/invalidate_review_result umgehen mutate_task.
R17-C10 plan_update mit ungueltiger plan_id wirft rohe ValueError aus dem Handler.
R17-C11 MCP beantwortet JSON-RPC-Notifications mit Error-Objekten.
R17-C12 Review-Banner verschluckt Fehler still (except Exception: pass).
R17-D1  plan_stage nutzt sha1() ohne usedforsecurity=False (4 Stellen).
"""

from __future__ import annotations

import ast
import json
import uuid
from pathlib import Path


def _new_id(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:8]


def _create_plan(pid: str, tasks: list) -> None:
    from plan_follow.plan_tools import plan_create_tool

    plan_create_tool({"goal": f"Ziel {pid}", "plan_id": pid, "tasks": tasks})


def _task(tid: str = "t1") -> dict:
    return {"id": tid, "name": f"Fix {tid}", "kind": "fix", "files": ["a.py"],
            "verify": "test -f a.py"}


# ─── R17-A9: mutate_state_file migriert v0 mit Backup ────────────────────────


def test_r17_a9_mutate_state_file_migriert_mit_backup(tmp_path):
    from plan_follow.plan_stage import state as st

    path = tmp_path / "state.json"
    data = st.create_state("T1", grade="M")
    data["version"] = 0
    path.write_text(json.dumps(data), encoding="utf-8")

    out = st.mutate_state_file(path, lambda s: (s.update(note="x") or True))
    assert out is not None and out.get("note") == "x"
    bak = tmp_path / "state.json.bak.v0"
    assert bak.exists(), "Migrations-Backup .bak.v0 fehlt"
    assert json.loads(bak.read_text(encoding="utf-8"))["version"] == 0
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == st.STATE_VERSION


# ─── R17-A10: stage='false' (String) = Opt-out ───────────────────────────────


def test_r17_a10_stage_false_string_erzeugt_keinen_stage_state():
    from plan_follow import plan_stage_bridge as bridge
    from plan_follow.plan_tools import plan_create_tool

    pid = _new_id("r17a10")
    plan_create_tool({"goal": "g", "plan_id": pid, "tasks": [{
        "id": "T1", "name": "X", "kind": "fix", "files": ["a.py"],
        "verify": "test -f a.py", "stage": "false",
    }]})
    assert bridge.read_stage_state(pid, "T1") is None


# ─── R17-B6: ungueltiges acceptance abgelehnt ────────────────────────────────


def test_r17_b6_ungueltiges_acceptance_wird_abgelehnt():
    from plan_follow.plan_tools import plan_create_tool

    pid = _new_id("r17b6")
    out = plan_create_tool({"goal": "g", "plan_id": pid, "tasks": [{
        "id": "T1", "name": "X", "kind": "fix", "files": ["a.py"],
        "verify": "test -f a.py", "acceptance": 123,
    }]})
    assert "acceptance" in str(out), out


# ─── R17-B10: depends_on als String ──────────────────────────────────────────


def test_r17_b10_depends_on_string_nicht_zeichenweise():
    from plan_follow.plan_tools import plan_create_tool
    from plan_follow.tools import plan_mgmt

    pid = _new_id("r17b10")
    plan_create_tool({"goal": "g", "plan_id": pid, "tasks": [
        {"id": "T1", "name": "A", "kind": "fix", "files": ["a.py"],
         "verify": "test -f a.py", "stage": False},
        {"id": "T2", "name": "B", "kind": "fix", "files": ["b.py"],
         "verify": "test -f b.py", "stage": False, "depends_on": "T1"},
    ]})
    from plan_follow import plan_core

    plan = plan_core._load_plan(pid)
    assert plan["tasks"]["T2"]["depends_on"] == ["T1"]
    res = plan_mgmt.analyze_plan_consistency(pid)
    import json as _json

    assert "orphan_depends_on" not in _json.dumps(res), res


# ─── R17-B11: stats-Doku nennt verify ────────────────────────────────────────


def test_r17_b11_stats_doku_nennt_verify():
    from plan_follow.tools import descriptions

    text = descriptions.TOOL_DESCRIPTIONS["plan_admin"]
    assert "Verify-Auswertung" in text
    assert "tasks_with_evidence" in text


# ─── R17-B12: archive_stale ohne Kandidaten nicht "archived" ─────────────────


def test_r17_b12_archive_stale_ohne_kandidaten_nicht_archived():
    from plan_follow.tools.plan_mgmt import archive_stale_plans

    res = archive_stale_plans(older_than_days=14, dry_run=False)
    assert res["status"] == "nothing_to_archive", res


# ─── R17-C6: _drop_session_maps raeumt alle Keyformate ───────────────────────


def test_r17_c6_drop_session_maps_raeumt_alle_keyformate():
    from plan_follow import plan_hooks as ph

    ph._epilogue_shown.add("p1:S-C6")
    ph._epilogue_shown.add("p2:S-C6")
    ph._epilogue_shown.add("p1:S-ANDERE")
    ph._tts_announced_seq["p1"] = 3
    ph._tts_pending_watermark["p1"] = 3
    ph._tts_announced_legacy.add("p1:task_completed:T1")
    ph._tts_announced_legacy.add("p2:task_completed:T1")
    ph._snapshots["S-C6"] = {}
    try:
        ph._drop_session_maps("S-C6", "p1")
        assert "p1:S-C6" not in ph._epilogue_shown
        assert "p2:S-C6" not in ph._epilogue_shown
        assert "p1:S-ANDERE" in ph._epilogue_shown
        assert "p1" not in ph._tts_announced_seq
        assert "p1" not in ph._tts_pending_watermark
        assert "p1:task_completed:T1" not in ph._tts_announced_legacy
        assert "p2:task_completed:T1" in ph._tts_announced_legacy
        assert "S-C6" not in ph._snapshots
    finally:
        ph._epilogue_shown.discard("p1:S-ANDERE")
        ph._tts_announced_legacy.discard("p2:task_completed:T1")


# ─── R17-C7: naiver Timestamp blockiert TTL-Pruning nicht ────────────────────


def test_r17_c7_naiver_timestamp_blockiert_ttl_pruning_nicht():
    from datetime import datetime, timezone

    from plan_follow import coord_state as cs

    sid = "S-C7"
    notifs = {sid: [
        {"timestamp": "2020-01-01T00:00:00", "message": "alt-naiv"},
        {"timestamp": datetime.now(timezone.utc).isoformat(), "message": "frisch"},
    ]}
    cs._atomic_write(cs.NOTIFICATIONS_FILE, notifs)
    removed = cs._prune_notifications_locked(set())
    assert removed == 1, removed
    left = cs._atomic_read(cs.NOTIFICATIONS_FILE)
    assert [e["message"] for e in left.get(sid, [])] == ["frisch"]


# ─── R17-C8: Stale-Lock-Banner nutzt heartbeat ───────────────────────────────


def test_r17_c8_stale_lock_banner_nutzt_heartbeat(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from plan_follow import plan_hooks as ph

    alt = (datetime.now(timezone.utc) - timedelta(minutes=90)).isoformat()
    frisch = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "sessions": {}, "notifs": [], "my_sid": "S-C8",
        "locks": {"x.py": {"session_id": "S-C8", "since": alt, "heartbeat": frisch}},
    }
    monkeypatch.setattr(ph, "_get_coord_snapshot", lambda: snapshot)
    monkeypatch.setattr(ph, "_prev_coord_sig", None)
    lines = ph._build_coordination_banner()
    assert not any("Stale-Locks" in ln for ln in lines), lines
    # Gegenprobe: heartbeat alt → Banner meldet stale
    snapshot["locks"]["x.py"]["heartbeat"] = alt
    monkeypatch.setattr(ph, "_prev_coord_sig", None)
    lines = ph._build_coordination_banner()
    assert any("Stale-Locks" in ln for ln in lines), lines


# ─── R17-C11: MCP-Notifications bekommen keine Antwort ───────────────────────


def test_r17_c11_mcp_notification_bekommt_keine_antwort():
    from plan_follow.mcp_server import handle_request

    assert handle_request({
        "jsonrpc": "2.0", "method": "tools/call",
        "params": {"name": "gibt-es-nicht", "arguments": {}},
    }) is None
    assert handle_request({"jsonrpc": "2.0", "method": "unbekannt"}) is None
    out = handle_request({"jsonrpc": "2.0", "id": 1, "method": "unbekannt"})
    assert out and out.get("error", {}).get("code") == -32601


# ─── R17-C12: Review-Banner meldet Fehler sichtbar ───────────────────────────


def test_r17_c12_review_banner_fehler_sichtbar(monkeypatch):
    from plan_follow import plan_hooks as ph

    def boom(*a, **k):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(ph.plan_core, "get_task_review_state", boom)
    lines = ph._build_review_banner({"task_id": "T1", "review_profile": "unit-test"})
    assert any("review fehlgeschlagen" in ln for ln in lines), lines


# ─── R17-B7: Bruecken laufen ueber die Monkeypatch-Fassade ───────────────────


def test_r17_b7_brucken_gehen_ueber_fassade(monkeypatch):
    from plan_follow.tools import task as facade
    from plan_follow.tools import task_complete as tc
    from plan_follow.tools import task_create as tcr

    pairs = [
        (tc, "_after_task_mutation", "_after_task_mutation"),
        (tc, "_record_verify_evidence", "record_verify_evidence"),
        (tcr, "_advance_parallel_group", "_advance_parallel_group"),
    ]
    for mod, attr, fac_attr in pairs:
        marker = object()
        monkeypatch.setattr(facade, fac_attr, lambda *a, _m=marker, **k: _m)
        assert getattr(mod, attr)(1, x=2) is marker, attr


# ─── R17-B8: include_archived="false" ist false ──────────────────────────────


def test_r17_b8_include_archived_string_false(monkeypatch):
    from plan_follow.tools import mini_ops

    seen: dict = {}

    def fake_search(query, **kw):
        seen.update(kw)
        return {"matches": []}

    monkeypatch.setattr(mini_ops, "search_plans", fake_search)
    mini_ops.plan_search_tool({"query": "x", "include_archived": "false"})
    assert seen.get("include_archived") is False, seen
    mini_ops.plan_search_tool({"query": "x", "include_archived": "true"})
    assert seen.get("include_archived") is True, seen


# ─── R17-B9: kaputtes User-Template wird uebersprungen ───────────────────────


def test_r17_b9_kaputtes_user_template_wird_uebersprungen(tmp_path, monkeypatch):
    from plan_follow import plan_templates as tpl

    tdir = tmp_path / "templates"
    tdir.mkdir()
    (tdir / "bad.yaml").write_text("name: bad\ntasks: {x1: {id: x1}}\n", encoding="utf-8")
    monkeypatch.setattr(tpl, "TEMPLATES_DIR", tdir)
    templates = tpl._load_user_templates()
    assert "bad" not in templates
    res = tpl.expand_template("bad")
    assert "error" in res, res


# ─── R17-C9: save/invalidate_review_result laufen ueber mutate_task ─────────


def test_r17_c9_save_invalidate_review_setzt_updated_at():
    from plan_follow import plan_core
    from plan_follow.plan_tools import plan_create_tool
    from plan_follow.tools.review import invalidate_review_result, save_review_result

    pid = _new_id("r17c9")
    plan_create_tool({"goal": "g", "plan_id": pid, "tasks": [{
        "id": "T1", "name": "A", "kind": "fix", "files": ["a.py"],
        "verify": "test -f a.py", "stage": False,
    }]})
    assert save_review_result("T1", {"passed": True, "status": "passed",
                                     "issues": [], "summary": "ok"}) is True
    task = plan_core._load_plan(pid)["tasks"]["T1"]
    assert task.get("review_result") and task.get("updated_at"), task
    assert invalidate_review_result("T1", reason="verify_failed") is True
    task2 = plan_core._load_plan(pid)["tasks"]["T1"]
    assert "review_result" not in task2
    assert task2["review_invalidated"]["reason"] == "verify_failed"
    assert task2.get("updated_at"), task2


# ─── R17-C10: ungueltige plan_id -> saubere Fehlermeldung ────────────────────


def test_r17_c10_plan_update_ungueltige_plan_id_wirft_nicht():
    from plan_follow.plan_tools import plan_update_tool

    out = plan_update_tool({"plan_id": "../x", "task_id": "T1", "changes": {"name": "n"}})
    assert isinstance(out, str)
    assert "Traceback" not in out and "ValueError" not in out, out


# ─── R17-D1: sha1 nur mit usedforsecurity=False ─────────────────────────────


def test_r17_d1_sha1_aufrufe_mit_usedforsecurity_false():
    root = Path(__file__).resolve().parent.parent / "plan_stage"
    fehlend = []
    for name in ("gates.py", "hooks.py", "tool.py", "state.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "sha1"
            ):
                kws = {k.arg for k in node.keywords}
                if "usedforsecurity" not in kws:
                    fehlend.append(f"{name}:{node.lineno}")
    assert not fehlend, fehlend
