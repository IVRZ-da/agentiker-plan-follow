"""Tests fuer plan_admin(op=stats) — read-only Kennzahlen aus Zeitstempeln (0.8.13)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from plan_follow import plan_admin, plan_core
from plan_follow.tools.plan_mgmt import plan_stats


def _write_plan(plan_id: str, tasks: dict) -> None:
    path = plan_core.PLANS_DIR / f"{plan_id}.json"
    path.write_text(
        json.dumps({"plan_id": plan_id, "goal": "stats", "tasks": tasks}),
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


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _plan_stats_fertig() -> dict:
    now = datetime.now(timezone.utc)
    created_ok = now - timedelta(hours=3)
    return {
        "c1": _task(name="C1", status="completed", review_profile="unit-test",
                    review_result={"status": "passed"},
                    created_at=_iso(created_ok),
                    completed_at=_iso(now - timedelta(hours=1))),  # 7200 s
        "c2": _task(name="C2", status="completed",
                    created_at=_iso(now - timedelta(hours=5)),
                    completed_at=_iso(now - timedelta(hours=2)),
                    due="2020-01-01"),  # 10800 s, closed -> due zaehlt nicht
        "c3": _task(name="C3", status="completed",
                    created_at=_iso(now - timedelta(hours=2)),
                    completed_at=_iso(now - timedelta(hours=4))),  # negativ -> invalid
        "legacy": {"id": "legacy", "name": "Alt-Task", "status": "completed",
                   "review_profile": "none", "review_result": None},  # keine Stempel
        "open_due": _task(name="Open Due", status="pending",
                          created_at=_iso(now - timedelta(hours=1)),
                          due="2020-01-01"),
        "rev_pending": _task(name="Rev Pending", status="pending",
                             created_at=_iso(now - timedelta(hours=2)),
                             review_profile="unit-test", due="2099-01-01"),
        "rev_waived": _task(name="Rev Waived", status="pending",
                            created_at=_iso(now - timedelta(hours=2)),
                            review_profile="unit-test",
                            review_waived={"reason": "doku"}),
        "rev_invalid": _task(name="Rev Invalid", status="pending",
                             created_at=_iso(now - timedelta(hours=2)),
                             review_profile="unit-test",
                             review_invalidated={"reason": "geaendert"}),
    }


def test_kennzahlen_vollstaendig():
    _write_plan("stats-voll", _plan_stats_fertig())
    res = plan_stats("stats-voll")

    assert res["status"] == "ok" and res["read_only"] is True
    assert res["plan_id"] == "stats-voll"
    assert res["tasks_total"] == 8
    assert res["tasks_by_status"] == {"completed": 4, "pending": 4}
    assert res["open_tasks"] == 4

    assert res["missing"] == {"created_at": 1, "completed_at": 5, "cycle": 1}

    ct = res["cycle_time"]
    assert ct["samples"] == 2
    assert ct["avg_seconds"] == 9000.0
    assert ct["median_seconds"] == 9000.0
    assert ct["min_seconds"] == 7200.0
    assert ct["max_seconds"] == 10800.0
    assert ct["excluded_missing"] == 1
    assert ct["excluded_invalid"] == 1

    rv = res["review"]
    assert rv["required"] == 4
    assert rv["with_result"] == 1
    assert rv["pending"] == 1
    assert rv["coverage_pct"] == 25.0
    assert rv["waived"] == 1 and rv["waived_pct"] == 25.0
    assert rv["invalidated"] == 1 and rv["invalidated_pct"] == 25.0
    assert res["overdue_due"] == 1


def test_median_bei_gerader_und_ungerader_anzahl():
    now = datetime.now(timezone.utc)
    tasks = {}
    for i, hours in enumerate((1, 2, 3)):
        tasks[f"t{i}"] = _task(
            status="completed",
            created_at=_iso(now - timedelta(hours=hours)),
            completed_at=_iso(now),
        )
    _write_plan("stats-median", tasks)
    ct = plan_stats("stats-median")["cycle_time"]
    assert ct["samples"] == 3
    assert ct["median_seconds"] == 7200.0  # 3600, 7200, 10800
    assert ct["avg_seconds"] == 7200.0


def test_alt_tasks_ohne_stempel_werden_gezaehlt_nicht_geworfen():
    now = datetime.now(timezone.utc)
    tasks = {
        "alt1": {"id": "alt1", "name": "Alt 1", "status": "completed"},
        "alt2": {"id": "alt2", "name": "Alt 2", "status": "pending"},
        "neu": _task(status="completed", created_at=_iso(now - timedelta(hours=1)),
                     completed_at=_iso(now)),
    }
    _write_plan("stats-legacy", tasks)
    res = plan_stats("stats-legacy")
    assert res["status"] == "ok"
    assert res["missing"]["created_at"] == 2
    assert res["missing"]["completed_at"] == 2
    assert res["missing"]["cycle"] == 1
    assert res["cycle_time"]["samples"] == 1
    assert res["cycle_time"]["avg_seconds"] == 3600.0


def test_ungueltige_zeitstempel_zaehlen_als_missing():
    tasks = {
        "kaputt": _task(status="completed", created_at="kein-datum",
                        completed_at="2026-12-23T10:00:00Z"),
    }
    _write_plan("stats-kaputt", tasks)
    res = plan_stats("stats-kaputt")
    assert res["missing"]["created_at"] == 1
    assert res["missing"]["completed_at"] == 0
    assert res["cycle_time"]["samples"] == 0
    assert res["cycle_time"]["avg_seconds"] is None
    assert res["cycle_time"]["median_seconds"] is None


def test_keine_abgeschlossenen_tasks_none_werte():
    _write_plan("stats-leer", {"t": _task()})
    res = plan_stats("stats-leer")
    assert res["cycle_time"]["samples"] == 0
    assert res["review"]["coverage_pct"] == 0.0
    assert res["overdue_due"] == 0


def test_stats_ist_read_only_bytes_und_mtime_unveraendert():
    _write_plan("stats-ro", _plan_stats_fertig())
    path = plan_core.PLANS_DIR / "stats-ro.json"
    vorher_bytes = path.read_bytes()
    vorher_mtime = os.stat(path).st_mtime_ns
    vorher_dateien = sorted(p.name for p in plan_core.PLANS_DIR.iterdir())

    assert plan_stats("stats-ro")["status"] == "ok"

    assert path.read_bytes() == vorher_bytes
    assert os.stat(path).st_mtime_ns == vorher_mtime
    assert sorted(p.name for p in plan_core.PLANS_DIR.iterdir()) == vorher_dateien


def test_unbekannter_plan_und_fehlender_plan_id():
    res = plan_stats("gibt-es-nicht")
    assert res["status"] == "error" and "nicht gefunden" in res["message"]
    res2 = plan_stats("")
    assert res2["status"] == "error"
    assert "Kein aktiver Plan" in res2["message"] or res2["status"] == "error"


def test_stats_ueber_plan_admin_dispatcher_und_fehlerbox():
    _write_plan("stats-tool", _plan_stats_fertig())
    out = plan_admin.plan_admin_tool({"op": "stats", "plan_id": "stats-tool"})
    assert "read_only" in out or "tasks_total" in out
    err = plan_admin.plan_admin_tool({"op": "stats", "plan_id": "fehlt-sehr"})
    assert "nicht gefunden" in err


def test_stats_op_wird_geroutet(monkeypatch):
    monkeypatch.setitem(
        plan_admin._ADMIN_OPS, "stats", lambda args, **kw: f"stats:{args.get('plan_id')}"
    )
    assert plan_admin.plan_admin_tool({"op": "stats", "plan_id": "p9"}) == "stats:p9"


def test_schema_und_description_nennen_stats():
    from plan_follow.tools import descriptions, schemas
    assert "stats" in schemas.PER_TOOL_SCHEMAS["plan_admin"]["properties"]["op"]["enum"]
    assert "op=stats" in descriptions.TOOL_DESCRIPTIONS["plan_admin"]


def test_stats_verify_fehlerquote_aus_history_und_last():
    tasks = {
        "a": _task(verify_history=[
            {"ts": "2026-12-23T10:00:00+00:00", "exit": 0, "duration_ms": 1},
            {"ts": "2026-12-23T10:01:00+00:00", "exit": 1, "duration_ms": 2},
            {"ts": "2026-12-23T10:02:00+00:00", "exit": 0, "duration_ms": 3},
        ]),
        "b": _task(verify_last={"ts": "2026-12-23T10:03:00+00:00", "exit": 2,
                                "duration_ms": 4}),
        "c": _task(),  # keine Evidenz
    }
    _write_plan("stats-verify", tasks)
    v = plan_stats("stats-verify")["verify"]
    assert v == {
        "runs": 4,
        "failed": 2,
        "failure_rate_pct": 50.0,
        "tasks_with_evidence": 2,
    }
