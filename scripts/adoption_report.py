#!/usr/bin/env python3
"""Adoptions-Report plan_follow (state.db, read-only).

Zaehlt Tool-Nutzung, stage-Ops und Policy-Ersatzleistungen im Zeitfenster:
    python3 scripts/adoption_report.py --days 7 [--db ~/.hermes/state.db] [--json]

Vorbild: ~/.hermes/scripts/code_intel_adoption.py. Standard: 30 Tage, Tabelle.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from typing import Any

PLAN_PREFIX = "plan_"
GUARD_PREFIX = "[plan_follow Policy]"


def open_db(path: str | None = None) -> sqlite3.Connection:
    db = path or os.environ.get("HERMES_STATE_DB") or os.path.join(
        os.path.expanduser("~"), ".hermes", "state.db"
    )
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def cutoff_ts(days: int, now: float | None = None) -> float:
    return (now if now is not None else time.time()) - max(0, int(days)) * 86400.0


def tool_counts(conn: sqlite3.Connection, days: int = 30) -> dict[str, int]:
    """Tool-Ergebnisse (role=tool) im Zeitfenster."""
    cur = conn.execute(
        "select tool_name, count(*) from messages where role='tool' and tool_name is not null "
        "and timestamp >= ? group by 1 order by 2 desc",
        (cutoff_ts(days),),
    )
    return {str(name): int(cnt) for name, cnt in cur.fetchall()}


def stage_op_counts(conn: sqlite3.Connection, days: int = 30) -> dict[str, Any]:
    """stage-Ops + Fehlerzaehler aus den JSON-Ergebnissen."""
    cur = conn.execute(
        "select content from messages where role='tool' and tool_name='stage' and timestamp >= ?",
        (cutoff_ts(days),),
    )
    ops: dict[str, int] = {}
    errors: dict[str, int] = {}
    total = 0
    for (content,) in cur:
        text = content if isinstance(content, str) else ""
        if "[Duplicate tool output" in text:
            continue  # R19-B8: Host-Dedupe-Platzhalter ist kein stage-Call
        total += 1
        data: Any = None
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            data = None
        if not isinstance(data, dict):
            # Bridge-Wrapper von tool_call: calls=[{'name': 'stage', 'arguments': {'op': ...}}]
            if "[tool_call]" in text or "calls=" in text or '"calls"' in text:
                m = re.search(r"['\"]op['\"]\s*:\s*['\"]([A-Za-z_]+)['\"]", text)
                op = m.group(1) if m else "?"
                ops[op] = ops.get(op, 0) + 1
                if re.search(r"['\"]ok['\"]\s*:\s*(?:False|false)", text):
                    errors[op] = errors.get(op, 0) + 1
                continue
            data = {}
        op = str(data.get("op") or "?") if isinstance(data, dict) else "?"
        ops[op] = ops.get(op, 0) + 1
        if isinstance(data, dict) and data.get("ok") is False:
            errors[op] = errors.get(op, 0) + 1
    return {"total": total, "ops": ops, "errors": errors}


def guard_counts(conn: sqlite3.Connection, days: int = 30) -> dict[str, Any]:
    """Policy-Ersatzleistungen (Erfolg statt Dateitext/Block)."""
    cur = conn.execute(
        "select count(*) from messages where role='tool' and timestamp >= ? "
        "and content like ?",
        (cutoff_ts(days), GUARD_PREFIX + "%"),
    )
    total = int(cur.fetchone()[0])
    kinds: dict[str, int] = {}
    cur = conn.execute(
        "select content from messages where role='tool' and timestamp >= ? and content like ?",
        (cutoff_ts(days), GUARD_PREFIX + "%"),
    )
    import re

    for (content,) in cur:
        m = re.search(r"read_file\(|search_files\(|write_file\(|patch\(|terminal", str(content or ""))
        key = m.group(0).strip("(") if m else "other"
        kinds[key] = kinds.get(key, 0) + 1
    return {"total": total, "by_tool": kinds}


def build_report(conn: sqlite3.Connection, days: int = 30) -> dict[str, Any]:
    tools = tool_counts(conn, days)
    plan = {k: v for k, v in tools.items() if k.startswith(PLAN_PREFIX) or k == "stage"}
    return {
        "days": days,
        "tools_total": sum(tools.values()),
        "plan_and_stage": plan,
        "stage": stage_op_counts(conn, days),
        "guards": guard_counts(conn, days),
        "top_tools": dict(list(tools.items())[:15]),
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [f"plan_follow Adoptions-Report ({report['days']} Tage)", ""]
    stage = report["stage"]
    lines.append(f"stage: {stage['total']} Calls")
    ops = sorted(stage["ops"].items(), key=lambda kv: -kv[1])
    lines.append("  Ops: " + ", ".join(f"{k}={v}" for k, v in ops))
    if stage["errors"]:
        lines.append(
            "  ok:false: " + ", ".join(f"{k}={v}" for k, v in sorted(stage["errors"].items()))
        )
    lines.append(f"Policy-Ersatz: {report['guards']['total']} (" + ", ".join(
        f"{k}={v}" for k, v in sorted(report["guards"]["by_tool"].items())) + ")")
    lines.append("")
    lines.append("Tools (plan_* + stage):")
    for name, cnt in sorted(report["plan_and_stage"].items(), key=lambda kv: -kv[1]):
        lines.append(f"  {name:24s} {cnt}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="plan_follow Adoptions-Report (state.db, read-only)")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--db", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    conn = open_db(args.db)
    try:
        report = build_report(conn, args.days)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
