"""Adoptions-Report-Tests (Task adoption, 0.8.23)."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import adoption_report as ar  # noqa: E402


def _db(path: Path, now: float) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.execute(
        "create table messages (id integer primary key, role text, tool_name text, "
        "content text, timestamp real)"
    )
    rows = [
        ("tool", "stage", '{"ok": true, "op": "gate"}', now),
        ("tool", "stage", '{"ok": true, "op": "advance"}', now),
        ("tool", "stage", '{"ok": false, "op": "lesson", "error": "x"}', now),
        ("tool", "plan_status", "STATUS", now),
        ("tool", "read_file", "[plan_follow Policy] read_file('/x') ...", now),
        ("tool", "stage", '{"ok": true, "op": "gate"}', now - 40 * 86400),
    ]
    conn.executemany(
        "insert into messages (role, tool_name, content, timestamp) values (?,?,?,?)", rows
    )
    conn.commit()
    return conn


def test_cutoff_ts():
    assert ar.cutoff_ts(7, now=1000.0) == 1000.0 - 7 * 86400


def test_build_report_7_days(tmp_path):
    now = time.time()
    conn = _db(tmp_path / "state.db", now)
    report = ar.build_report(conn, days=7)
    assert report["days"] == 7
    assert report["stage"]["total"] == 3
    assert report["stage"]["ops"] == {"gate": 1, "advance": 1, "lesson": 1}
    assert report["stage"]["errors"] == {"lesson": 1}
    assert report["guards"]["total"] == 1
    assert report["guards"]["by_tool"]["read_file"] == 1
    assert report["plan_and_stage"]["plan_status"] == 1
    assert report["plan_and_stage"]["stage"] == 3


def test_build_report_60_days_enthaelt_alte(tmp_path):
    now = time.time()
    conn = _db(tmp_path / "state.db", now)
    report = ar.build_report(conn, days=60)
    assert report["stage"]["total"] == 4


def test_format_report_nennt_ops(tmp_path):
    now = time.time()
    conn = _db(tmp_path / "state.db", now)
    text = ar.format_report(ar.build_report(conn, days=7))
    assert "stage: 3 Calls" in text
    assert "gate=1" in text
    assert "Policy-Ersatz: 1" in text


def test_cli_json(tmp_path, capsys):
    now = time.time()
    db = tmp_path / "state.db"
    conn = _db(db, now)
    conn.close()
    rc = ar.main(["--db", str(db), "--days", "7", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["days"] == 7
    assert out["stage"]["total"] == 3
