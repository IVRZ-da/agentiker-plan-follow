"""Tests 0.8.10: plan_list-Default offen + plan_admin(op=archive_stale).

Befund 22.12.2026: 444 Plaene (418 fertig/abgebrochen, 26 offen; mind. 20 davon
aelter als 7 Tage). plan_list zeigte die letzten 20 nach Datum — fast immer
abgeschlossene — offene Arbeit war unsichtbar; alte Plan-Dateien sammelten sich
in PLANS_DIR (8,4 MB) ohne Archiv-Weg.
"""

from __future__ import annotations

import json
import os
import time

from plan_follow import coord_state, plan_core
from plan_follow.tools import status as status_mod
from plan_follow.tools.plan_mgmt import archive_stale_plans
from plan_follow.tools.state import STATE


def _write_plan(pid: str, statuses: list[str], created: str = "2026-12-01T10:00:00+00:00") -> None:
    plan = {
        "plan_id": pid,
        "goal": pid,
        "created": created,
        "plan_version": "1",
        "repo": "",
        "current_task": None,
        "tasks": {
            f"t{i}": {
                "id": f"t{i}", "name": f"T{i}", "status": st,
                "files": [], "verify": "", "review_profile": "none",
                "review_result": None, "depends_on": [], "kind": "",
            }
            for i, st in enumerate(statuses)
        },
    }
    (plan_core.PLANS_DIR / f"{pid}.json").write_text(json.dumps(plan), encoding="utf-8")


def _age(pid: str, days: float) -> None:
    ts = time.time() - days * 86400
    os.utime(plan_core.PLANS_DIR / f"{pid}.json", (ts, ts))


def _parse(out: str) -> dict:
    return json.loads(out) if isinstance(out, str) else out


def test_plan_list_default_nur_offen():
    _write_plan("alt-fertig", ["completed", "completed"], "2026-12-01T10:00:00+00:00")
    _write_plan("laeuft", ["completed", "in_progress"], "2026-12-05T10:00:00+00:00")

    out = _parse(status_mod.plan_list_tool({}))
    assert out["status"] == "ok"
    assert out["filter"] == "open"
    assert out["total"] == 1
    assert [p["plan_id"] for p in out["plans"]] == ["laeuft"]

    hist = _parse(status_mod.plan_list_tool({"all": True}))
    assert hist["filter"] == "all"
    assert hist["total"] == 2

    fin = _parse(status_mod.plan_list_tool({"filter": "finished"}))
    assert [p["plan_id"] for p in fin["plans"]] == ["alt-fertig"]

    err = _parse(status_mod.plan_list_tool({"filter": "bogus"}))
    assert err.get("status") == "error" and "filter" in err.get("error", "")


def test_plan_list_open_excludes_archived():
    _write_plan("aktiv-offen", ["pending"])
    arch_dir = plan_core.PLANS_DIR / "archived"
    arch_dir.mkdir(parents=True, exist_ok=True)
    (arch_dir / "archiv-offen.json").write_text(json.dumps({
        "plan_id": "archiv-offen", "goal": "alt", "created": "2026-01-01T00:00:00+00:00",
        "tasks": {"t0": {"id": "t0", "name": "T", "status": "pending"}},
    }), encoding="utf-8")
    out = _parse(status_mod.plan_list_tool({"include_archived": True}))
    ids = [p["plan_id"] for p in out["plans"]]
    assert ids == ["aktiv-offen"]


def _setup_stale(monkeypatch) -> None:
    _write_plan("stale-open", ["pending"])
    _write_plan("stale-finished", ["completed"])
    _write_plan("stale-protected", ["pending"])
    _write_plan("fresh", ["pending"])
    for pid in ("stale-open", "stale-finished", "stale-protected"):
        _age(pid, 20)
    STATE.active_plan_id = "stale-protected"
    monkeypatch.setattr(
        coord_state, "get_sessions",
        lambda: {"other": {"plan_id": "stale-protected"}},
    )


def test_archive_stale_preview_nennt_kandidaten_und_schont_geschuetzte(monkeypatch):
    _setup_stale(monkeypatch)
    res = archive_stale_plans(older_than_days=14, dry_run=True)
    assert res["status"] == "preview" and res["dry_run"] is True
    assert res["count"] == 2
    assert set(res["candidates"]) == {"stale-open", "stale-finished"}
    # dry_run verschiebt nichts
    for pid in ("stale-open", "stale-finished", "fresh"):
        assert (plan_core.PLANS_DIR / f"{pid}.json").is_file()


def test_archive_stale_apply_verschiebt_nur_alte_nicht_geschuetzte(monkeypatch):
    _setup_stale(monkeypatch)
    from plan_follow.plan_admin import plan_admin_tool

    out = _parse(plan_admin_tool({
        "op": "archive_stale", "older_than_days": 14, "dry_run": False,
    }))
    assert out["status"] == "archived", out
    assert out["archived"] == 2
    assert set(out["archived_ids"]) == {"stale-open", "stale-finished"}
    for pid in ("stale-open", "stale-finished"):
        assert not (plan_core.PLANS_DIR / f"{pid}.json").exists()
        assert (plan_core.ARCHIVE_DIR / f"{pid}.json").is_file()
    for pid in ("stale-protected", "fresh"):
        assert (plan_core.PLANS_DIR / f"{pid}.json").is_file()


def test_archive_stale_dry_run_string_false_verschiebt(monkeypatch):
    _setup_stale(monkeypatch)
    out = _parse(status_mod.plan_list_tool({"all": True}))
    assert out["total"] >= 4  # Sanity: Listing laeuft

    from plan_follow.plan_admin import plan_admin_tool

    res = _parse(plan_admin_tool({
        "op": "archive_stale", "older_than_days": 14, "dry_run": "false",
    }))
    assert res["status"] == "archived" and res["archived"] == 2


def test_archive_stale_fehlerfaelle():
    assert archive_stale_plans("abc")["status"] == "error"
    assert archive_stale_plans(0)["status"] == "error"
    from plan_follow.plan_admin import plan_admin_tool

    out = _parse(plan_admin_tool({"op": "archive_stale", "older_than_days": "x"}))
    assert out.get("status") == "error"


def test_archive_stale_schont_session_register_unabhaengig_vom_aktiven_plan(monkeypatch):
    from plan_follow.tools import session_register

    _write_plan("reg-only", ["pending"])
    _age("reg-only", 25)
    STATE.active_plan_id = None
    monkeypatch.setattr(coord_state, "get_sessions", lambda: {})
    assert session_register.remember_plan("reg-only", session="other-session")
    res = archive_stale_plans(14, dry_run=True)
    assert "reg-only" not in res["candidates"]
    assert res["count"] == 0


def test_archive_stale_kappt_liste_auf_30_kandidaten():
    for i in range(32):
        _write_plan(f"alt-{i:02d}", ["pending"])
        _age(f"alt-{i:02d}", 30 + i)
    res = archive_stale_plans(14, dry_run=True)
    assert res["count"] == 32
    assert len(res["candidates"]) == 30
    assert res["truncated"] is True


def test_archive_stale_ignoriert_kaputte_und_fremde_dateien(monkeypatch):
    bad = plan_core.PLANS_DIR / "kaputt.json"
    bad.write_text("{kein json", encoding="utf-8")
    empty = plan_core.PLANS_DIR / "leer.json"
    empty.write_text("{}", encoding="utf-8")
    for p in (bad, empty):
        ts = time.time() - 30 * 86400
        os.utime(p, (ts, ts))
    res = archive_stale_plans(14, dry_run=True)
    assert res["status"] == "preview" and res["count"] == 0
    assert bad.exists() and empty.exists()


# ─── B3 (0.8.12): in_progress-Schutz mit 7-Tage-Frist + Stale-Hinweis ────────


def test_archive_stale_schont_frischen_in_progress_plan():
    _write_plan("ip-frisch", ["in_progress"])
    _age("ip-frisch", 3)
    res = archive_stale_plans(1, dry_run=True)
    assert res["status"] == "preview"
    assert res["count"] == 0
    assert res["skipped_in_progress"] == 1
    assert res["in_progress_grace_days"] == 7
    assert (plan_core.PLANS_DIR / "ip-frisch.json").is_file()


def test_archive_stale_force_umgeht_in_progress_schutz():
    _write_plan("ip-force", ["in_progress"])
    _age("ip-force", 3)
    preview = archive_stale_plans(1, dry_run=True, force=True)
    assert preview["count"] == 1 and "ip-force" in preview["candidates"]
    assert preview["force"] is True and preview["skipped_in_progress"] == 0

    from plan_follow.plan_admin import plan_admin_tool

    out = _parse(plan_admin_tool({
        "op": "archive_stale", "older_than_days": 1,
        "dry_run": False, "force": "true",
    }))
    assert out["status"] == "archived"
    assert "ip-force" in out.get("archived_ids", [])
    assert (plan_core.ARCHIVE_DIR / "ip-force.json").is_file()


def test_archive_stale_alter_in_progress_nach_7_tagen_archivierbar():
    _write_plan("ip-alt", ["in_progress"])
    _age("ip-alt", 20)
    res = archive_stale_plans(14, dry_run=True)
    assert res["count"] == 1 and res["candidates"] == ["ip-alt"]
    assert res["skipped_in_progress"] == 0

    # 8 Tage: >7 (kein Schutz) aber <14 (default-Threshold) -> mit 5 Tagen Kandidat
    _write_plan("ip-acht", ["in_progress"])
    _age("ip-acht", 8)
    res2 = archive_stale_plans(5, dry_run=True)
    assert "ip-acht" in res2["candidates"] and res2["skipped_in_progress"] == 0


def test_archive_stale_gemischt_frischer_und_alter_in_progress():
    _write_plan("ip-frisch", ["in_progress"])
    _age("ip-frisch", 2)
    _write_plan("ip-alt", ["in_progress"])
    _age("ip-alt", 15)
    _write_plan("alt-pending", ["pending"])
    _age("alt-pending", 15)

    res = archive_stale_plans(1, dry_run=True)
    assert set(res["candidates"]) == {"ip-alt", "alt-pending"}
    assert res["skipped_in_progress"] == 1


def test_plan_list_stale_hint_zaehlt_nur_offene_alte():
    _write_plan("offen-alt", ["pending"])
    _age("offen-alt", 20)
    _write_plan("offen-neu", ["pending"])
    _write_plan("fertig-alt", ["completed"])
    _age("fertig-alt", 20)

    out = _parse(status_mod.plan_list_tool({}))
    assert out["filter"] == "open"
    assert out["stale_count"] == 1
    assert "1 offene Plaene aelter als 14 Tage" in out["stale_hint"]

    fin = _parse(status_mod.plan_list_tool({"filter": "finished"}))
    assert "stale_count" not in fin


def test_plan_list_ohne_stale_kein_hint():
    _write_plan("offen-frisch", ["pending"])
    out = _parse(status_mod.plan_list_tool({}))
    assert out["stale_count"] == 0
    assert "stale_hint" not in out


def test_plan_list_stale_hint_ist_limit_unabhaengig():
    for idx in range(3):
        _write_plan(f"alt-{idx}", ["pending"])
        _age(f"alt-{idx}", 20)
    out = _parse(status_mod.plan_list_tool({"limit": 1}))
    assert len(out["plans"]) == 1
    assert out["stale_count"] == 3
    assert "3 offene Plaene" in out["stale_hint"]
