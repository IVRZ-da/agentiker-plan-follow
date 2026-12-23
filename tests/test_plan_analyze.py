"""Tests fuer plan_admin(op=analyze) — read-only Konsistenzbericht (0.8.12)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from plan_follow import PLAN_TOOLS, plan_admin, plan_core
from plan_follow.tools import plan_mgmt
from plan_follow.tools.plan_mgmt import analyze_plan_consistency


def _write_plan(plan_id: str, tasks: dict) -> None:
    path = plan_core.PLANS_DIR / f"{plan_id}.json"
    path.write_text(
        json.dumps({"plan_id": plan_id, "goal": "analyze", "tasks": tasks}),
        encoding="utf-8",
    )


def _task(**kw) -> dict:
    base = {
        "id": "t", "name": "T", "status": "pending", "verify": "true",
        "files": ["x.py"], "globs": [], "depends_on": [],
        "review_profile": "none", "review_result": None,
    }
    base.update(kw)
    return base


def _plan_fertig() -> dict:
    now = datetime.now(timezone.utc)
    alt = (now - timedelta(days=30)).isoformat()
    tasks = {
        "t_ok": {**_task(name="ok", status="completed", files=["a.py"], verify="pytest"),
                 "created_at": (now - timedelta(days=45)).isoformat()},
        "t_missing": _task(name="Ohne Verify", verify="", files=[], globs=[]),
        "t_orphan": _task(name="Orphan", depends_on=["ghost"]),
        "t_dup1": _task(name="Same Name"),
        "t_dup2": _task(name="same name"),  # case-insensitiv doppelt
        "t_review": _task(name="Needs Review", review_profile="unit-test"),
        "t_due": _task(name="Overdue", due="2020-01-01"),
        "t_stale": {**_task(name="Stale"), "created_at": alt},
        "t_waived": _task(name="Waived", review_profile="unit-test",
                          review_waived={"reason": "doku"}),
        "t_invalid": {**_task(name="Invalid", review_profile="unit-test"),
                      "review_result": {"status": "passed"},
                      "review_invalidated": {"reason": "datei geaendert"}},
        "t_done_old": {**_task(name="DoneAlt", status="completed", verify="",
                              files=[], globs=[]),
                       "created_at": alt},
    }
    return tasks


def test_alle_finding_typen_und_summary():
    _write_plan("analyze-test", _plan_fertig())
    res = analyze_plan_consistency(plan_id="analyze-test")

    assert res["status"] == "ok" and res["read_only"] is True
    assert res["plan_id"] == "analyze-test"
    assert res["truncated"] is False
    types = res["counts"]["type"]
    assert types == {
        "missing_verify": 1,
        "orphan_depends_on": 1,
        "review_pending": 1,
        "review_waived": 1,
        "review_invalidated": 1,
        "stale_open_task": 1,
        "overdue_due": 1,
        "duplicate_name": 2,
    }
    assert res["total"] == res["returned"] == 9
    by_type = {}
    for f in res["findings"]:
        by_type.setdefault(f["type"], []).append(f)
    assert by_type["orphan_depends_on"][0]["severity"] == "error"
    assert by_type["orphan_depends_on"][0]["task_id"] == "t_orphan"
    assert by_type["review_waived"][0]["severity"] == "info"
    assert {f["task_id"] for f in by_type["duplicate_name"]} == {"t_dup1", "t_dup2"}
    # Severity-Sortierung: error zuerst, dann warning, dann info (stabil)
    assert res["findings"][0]["severity"] == "error"
    ranks = {"error": 0, "warning": 1, "info": 2}
    sev_seq = [ranks[f["severity"]] for f in res["findings"]]
    assert sev_seq == sorted(sev_seq)
    summary = res["summary"]
    assert summary["review_pending"] == 1
    assert summary["waived"] == 1 and summary["invalidated"] == 1
    assert summary["open_tasks"] == 9
    assert summary["tasks"] == 11


def test_analyze_ist_strikt_readonly():
    _write_plan("analyze-ro", _plan_fertig())
    path = plan_core.PLANS_DIR / "analyze-ro.json"
    before_bytes = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns
    before_list = sorted(p.name for p in plan_core.PLANS_DIR.iterdir())

    res = analyze_plan_consistency(plan_id="analyze-ro")
    assert res["status"] == "ok"

    assert path.read_bytes() == before_bytes
    assert path.stat().st_mtime_ns == before_mtime
    assert sorted(p.name for p in plan_core.PLANS_DIR.iterdir()) == before_list
    assert not (path.with_suffix(".json.bak")).exists()


def test_cap_50_findings_und_truncated():
    tasks = {
        f"t{i:03d}": _task(name=f"Task {i}", verify="", files=[], globs=[])
        for i in range(60)
    }
    _write_plan("analyze-cap", tasks)

    res = analyze_plan_consistency(plan_id="analyze-cap")
    assert res["total"] == 60
    assert res["returned"] == 50
    assert len(res["findings"]) == 50
    assert res["truncated"] is True

    small = analyze_plan_consistency(plan_id="analyze-cap", max_findings=5)
    assert small["returned"] == 5 and small["truncated"] is True
    clamped = analyze_plan_consistency(plan_id="analyze-cap", max_findings=999)
    assert clamped["returned"] == 50
    minimum = analyze_plan_consistency(plan_id="analyze-cap", max_findings=-3)
    assert minimum["returned"] == 1


def test_default_plan_ist_der_aktive(monkeypatch):
    _write_plan("analyze-active", {"t1": _task(name="A")})
    monkeypatch.setattr(plan_mgmt.STATE, "active_plan_id", "analyze-active", raising=False)
    res = analyze_plan_consistency()
    assert res["status"] == "ok" and res["plan_id"] == "analyze-active"


def test_fehlerfaelle(monkeypatch):
    monkeypatch.setattr(plan_mgmt.STATE, "active_plan_id", None, raising=False)
    assert analyze_plan_consistency()["status"] == "error"
    assert analyze_plan_consistency(plan_id="fehlt-gibt-es-nicht")["status"] == "error"
    assert analyze_plan_consistency(plan_id="x", older_than_days="abc")["status"] == "error"
    assert analyze_plan_consistency(plan_id="x", older_than_days=0)["status"] == "error"


def test_legacy_plan_ohne_timestamps_kein_stale_finding():
    tasks = {"t1": {"id": "t1", "name": "Legacy", "status": "pending",
                    "verify": "true", "files": ["a"], "depends_on": []}}
    _write_plan("analyze-legacy", tasks)
    res = analyze_plan_consistency(plan_id="analyze-legacy")
    assert res["status"] == "ok" and res["total"] == 0


def test_corruptes_tasks_feld_wird_toleriert():
    path = plan_core.PLANS_DIR / "analyze-odd.json"
    path.write_text(json.dumps({"plan_id": "analyze-odd", "tasks": ["x"]}), encoding="utf-8")
    res = analyze_plan_consistency(plan_id="analyze-odd")
    assert res["status"] == "ok" and res["total"] == 0


def test_tool_wrapper_und_routing(monkeypatch):
    _write_plan("analyze-tool", _plan_fertig())
    out = plan_mgmt.plan_admin_analyze_tool({"plan_id": "analyze-tool"})
    assert "analyze-tool" in out and "read_only" in out
    err = plan_mgmt.plan_admin_analyze_tool({"plan_id": "analyze-tool", "older_than_days": "x"})
    assert "Ganzzahl" in err

    monkeypatch.setitem(plan_admin._ADMIN_OPS, "analyze", lambda a, **k: "ANALYZE")
    assert plan_admin.plan_admin_tool({"op": "ANALYZE"}) == "ANALYZE"
    assert "plan_admin" in {name for name, _h in PLAN_TOOLS}


def test_plan_datei_mtime_bleibt_auch_bei_findings_unveraendert():
    _write_plan("analyze-mtime", {"t1": _task(name="X", verify="", files=[], globs=[])})
    path = plan_core.PLANS_DIR / "analyze-mtime.json"
    os.utime(path, (1_600_000_000, 1_600_000_000))
    analyze_plan_consistency(plan_id="analyze-mtime")
    assert int(path.stat().st_mtime) == 1_600_000_000


def test_task_mit_files_aber_ohne_verify_ist_ok():
    tasks = {
        "t_files": _task(name="Mit Files", verify="", files=["a.py"]),
        "t_globs": _task(name="Mit Globs", verify="", files=[], globs=["src/*.py"]),
    }
    _write_plan("analyze-files", tasks)
    res = analyze_plan_consistency(plan_id="analyze-files")
    assert res["counts"]["type"].get("missing_verify", 0) == 0


def test_ungueltige_zeitstempel_werden_ignoriert():
    tasks = {
        "t_created": {**_task(name="BadCreated"), "created_at": "kein-datum"},
        "t_due": {**_task(name="BadDue"), "due": "morgen-irgendwann"},
    }
    _write_plan("analyze-badts", tasks)
    res = analyze_plan_consistency(plan_id="analyze-badts")
    types = res["counts"]["type"]
    assert "stale_open_task" not in types and "overdue_due" not in types


def test_overdue_due_vergleicht_utc_datum_nicht_lokales():
    """due mit Nicht-UTC-Offset: lokales Datum = heute, UTC-Datum = gestern -> ueberfaellig."""
    today_utc = datetime.now(timezone.utc).date()
    yesterday = today_utc - timedelta(days=1)
    utc_dt = datetime.combine(yesterday, datetime.min.time(), tzinfo=timezone.utc).replace(hour=23)
    plus14 = timezone(timedelta(hours=14))
    local_dt = utc_dt.astimezone(plus14)
    assert local_dt.date() != utc_dt.date()
    tasks = {"t_due": _task(name="TZ Overdue", due=local_dt.isoformat())}
    _write_plan("analyze-tz", tasks)
    res = analyze_plan_consistency(plan_id="analyze-tz")
    overdue = [f for f in res["findings"] if f["type"] == "overdue_due"]
    assert len(overdue) == 1 and overdue[0]["task_id"] == "t_due"
