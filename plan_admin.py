"""plan_admin.py — ein Dispatcher für seltene Plan-Verwaltungsfunktionen (0.8.5).

Ersetzt die drei Einzel-Tools ``plan_export``, ``plan_diff`` und
``plan_template`` (0 Aufrufe in 6 Wochen):

* ``op=export``   — Plan als Markdown (Default: aktiver Plan), optional in Datei
* ``op=diff``     — Aenderungen seit Session-Ende (Snapshot-Vergleich)
* ``op=template`` — User-Templates verwalten (action=list|detail|save|delete)

Die Implementierungen bleiben in ihren Modulen (tools/mini_ops.py,
plan_templates.py); dieser Handler verteilt nur anhand von ``op``.
"""

from __future__ import annotations

from ._fmt import fmt_err
from .plan_templates import plan_template_tool
from .tools.mini_ops import plan_diff_tool, plan_export_tool
from .tools.plan_mgmt import (
    plan_admin_analyze_tool,
    plan_admin_stats_tool,
    plan_archive_stale_tool,
    stage_stats_tool,
)

_ADMIN_OPS = {
    "export": plan_export_tool,
    "diff": plan_diff_tool,
    "template": plan_template_tool,
    "archive_stale": plan_archive_stale_tool,
    "analyze": plan_admin_analyze_tool,
    "stats": plan_admin_stats_tool,
    "stage_stats": stage_stats_tool,
}


def plan_admin_tool(args: dict, **kwargs) -> str:
    """Dispatcher: op=export | diff | template | archive_stale | analyze | stats | stage_stats."""
    op = str(args.get("op") or "").strip().lower()
    handler = _ADMIN_OPS.get(op)
    if handler is None:
        return fmt_err(
            "plan_admin: op required (export | diff | template | archive_stale | analyze | stats | stage_stats)"
        )
    return handler(args, **kwargs)
