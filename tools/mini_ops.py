"""mini_ops.py — plan_search, plan_diff, plan_export (0.6.15).

Drei kleine deferred Tools auf den vorhandenen Plan-Dateien:

* ``plan_search`` — case-insensitive Suche ueber goal + Task-Felder aller Plaene.
* ``plan_diff``   — Vergleich gegen den Vergleichsstand vom Session-Ende
  (``.diff_snapshot.json`` im Plans-Verzeichnis, Env ``PLAN_FOLLOW_DIFF_SNAPSHOT``).
  Geschrieben wird der Stand in ``plan_hooks.on_session_finalize``
  (``write_diff_snapshot``); das Tool selbst schreibt nie.
* ``plan_export`` — Plan (Default: aktiver) als Markdown, optional in eine Datei.

Alle drei sind lesend bis auf den expliziten ``output``-Pfad von plan_export.

Nebenlaeufigkeit: kein Lock noetig — die Reads sind reine Datei-Lesevorgaenge und
einzelne Lesevorgaenge koennen nur einen leicht veralteten Stand sehen (Snapshot
ist ein Abzug, kein Schreibpfad).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from .._fmt import fmt_err, fmt_ok
from .base import _get_active_plan, _load_plan, _safe_plan_id
from .resolver import resolve_archive_dir, resolve_plans_dir
from .status import list_plans

logger = logging.getLogger("plan_follow.mini_ops")

SNAPSHOT_VERSION = 1
SNAPSHOT_FILENAME = ".diff_snapshot.json"
_SEARCH_LIMIT_DEFAULT = 20
_SEARCH_LIMIT_MAX = 100
_SNIPPET_RADIUS = 40


# ─── Snapshot (plan_diff) ────────────────────────────────────────────────────


def snapshot_path() -> Path:
    """Pfad des Vergleichsstands: Env PLAN_FOLLOW_DIFF_SNAPSHOT > Plans-Verzeichnis."""
    raw = os.environ.get("PLAN_FOLLOW_DIFF_SNAPSHOT", "").strip()
    if raw:
        return Path(os.path.expanduser(raw))
    return resolve_plans_dir() / SNAPSHOT_FILENAME


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_plan_by_id(plan_id: str, include_archived: bool = False) -> Optional[dict]:
    """Laedt einen Plan; mit include_archived auch aus dem Archiv (ID validiert).

    ``_load_plan`` liest nur ``<PLANS_DIR>/<plan_id>.json``; archivierte Plaene
    liegen unter ``<ARCHIVE_DIR>/<plan_id>.json`` und waeren sonst unsichtbar
    (Review 2026-12-22: include_archived war wirkungslos).
    """
    plan = _load_plan(plan_id)
    if plan is not None or not include_archived or not _safe_plan_id(plan_id):
        return plan
    try:
        data = json.loads(
            (resolve_archive_dir() / f"{plan_id}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _plan_task_statuses(plan: Optional[dict]) -> dict[str, str]:
    tasks = (plan or {}).get("tasks")
    if not isinstance(tasks, dict):
        return {}
    return {
        str(tid): str(tdef.get("status") or "pending")
        for tid, tdef in tasks.items()
        if isinstance(tdef, dict)
    }


def current_plan_snapshot() -> dict:
    """Kompakter Stand aller nicht-archivierten Plaene (Task-Status + current_task)."""
    plans: dict[str, dict] = {}
    for entry in list_plans(include_archived=False):
        plan_id = str(entry.get("plan_id") or "")
        if not plan_id:
            continue
        plan = _load_plan(plan_id) or {}
        plans[plan_id] = {
            "current_task": plan.get("current_task"),
            "tasks": _plan_task_statuses(plan),
        }
    return {"version": SNAPSHOT_VERSION, "saved_at": _now_iso(), "plans": plans}


def write_diff_snapshot() -> Optional[Path]:
    """Schreibt den Vergleichsstand atomar (tmp + replace); wirft nie (Hook-Pfad)."""
    tmp: Optional[Path] = None
    try:
        snap = current_plan_snapshot()
        path = snapshot_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
        tmp.write_text(
            json.dumps(snap, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
        tmp = None
        return path
    except Exception as e:  # pragma: no cover - best effort im Session-Hook
        logger.debug("write_diff_snapshot failed: %s", e)
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def load_diff_snapshot() -> Optional[dict]:
    """Liest den Vergleichsstand; None wenn keiner da oder kaputt."""
    try:
        data = json.loads(snapshot_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("plans"), dict):
        return None
    if data.get("version") != SNAPSHOT_VERSION:
        return None
    return data


def compute_diff(old_snapshot: dict, new_snapshot: dict) -> dict:
    """Diff zweier Snapshots: Plaene dazu/weg, Tasks dazu/weg, Statuswechsel, current_task."""
    old_raw = old_snapshot.get("plans")
    new_raw = new_snapshot.get("plans")
    old: dict = old_raw if isinstance(old_raw, dict) else {}
    new: dict = new_raw if isinstance(new_raw, dict) else {}

    def _tasks(entry: Any) -> dict:
        tasks = entry.get("tasks") if isinstance(entry, dict) else None
        return tasks if isinstance(tasks, dict) else {}

    added_plans = sorted(set(new) - set(old))
    removed_plans = sorted(set(old) - set(new))
    plans: list[dict] = []
    for pid in sorted(set(old) | set(new)):
        if pid in added_plans:
            plans.append({"plan_id": pid, "new_plan": True, "tasks": sorted(_tasks(new[pid]))})
            continue
        if pid in removed_plans:
            plans.append({"plan_id": pid, "removed_plan": True})
            continue
        old_t, new_t = _tasks(old[pid]), _tasks(new[pid])
        added = sorted(set(new_t) - set(old_t))
        removed = sorted(set(old_t) - set(new_t))
        changed = [
            {"task_id": tid, "from": old_t[tid], "to": new_t[tid]}
            for tid in sorted(set(old_t) & set(new_t))
            if old_t[tid] != new_t[tid]
        ]
        old_cur = old[pid].get("current_task") if isinstance(old[pid], dict) else None
        new_cur = new[pid].get("current_task") if isinstance(new[pid], dict) else None
        if added or removed or changed or old_cur != new_cur:
            plans.append(
                {
                    "plan_id": pid,
                    "added_tasks": added,
                    "removed_tasks": removed,
                    "changed_tasks": changed,
                    "current_task": [old_cur, new_cur],
                }
            )
    return {
        "since": old_snapshot.get("saved_at"),
        "added_plans": added_plans,
        "removed_plans": removed_plans,
        "plans": plans,
        "changed": bool(added_plans or removed_plans or plans),
    }


# ─── Suche (plan_search) ─────────────────────────────────────────────────────


def _snippet(text: str, needle_lower: str) -> str:
    flat = text.replace("\n", " ").strip()
    idx = flat.lower().find(needle_lower)
    if idx < 0:
        return flat[: 2 * _SNIPPET_RADIUS]
    start = max(0, idx - _SNIPPET_RADIUS)
    end = min(len(flat), idx + len(needle_lower) + _SNIPPET_RADIUS)
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def _task_search_blobs(task_id: str, tdef: dict) -> list[tuple[str, str]]:
    blobs = [("task_id", task_id), ("name", str(tdef.get("name") or ""))]
    for key in ("verify", "kind", "review_profile"):
        val = tdef.get(key)
        if isinstance(val, str) and val:
            blobs.append((key, val))
    files = tdef.get("files")
    if isinstance(files, list) and files:
        blobs.append(("files", " ".join(str(f) for f in files)))
    return blobs


def search_plans(
    query: str,
    plan_id: str = "",
    include_archived: bool = False,
    limit: int = _SEARCH_LIMIT_DEFAULT,
) -> dict:
    """Sucht case-insensitiv in goal + Task-Feldern; liefert Treffer + Gesamtzahl."""
    needle = query.strip().lower()
    if not needle:
        return {"query": query, "total": 0, "shown": 0, "truncated": False, "matches": []}
    matches: list[dict] = []
    total = 0

    plans: list[dict] = []
    if plan_id:
        plan = load_plan_by_id(plan_id, include_archived=include_archived)
        if plan:
            plans.append(plan)
    else:
        for entry in list_plans(include_archived=include_archived):
            pid = str(entry.get("plan_id") or "")
            plan = load_plan_by_id(pid, include_archived=include_archived) if pid else None
            if plan:
                plans.append(plan)

    for plan in plans:
        pid = str(plan.get("plan_id") or "")
        goal = str(plan.get("goal") or "")
        if needle and needle in goal.lower():
            total += 1
            matches.append(
                {"plan_id": pid, "task_id": "", "field": "goal", "snippet": _snippet(goal, needle)}
            )
        tasks_raw = plan.get("tasks")
        tasks = tasks_raw if isinstance(tasks_raw, dict) else {}
        for tid, tdef in tasks.items():
            if not isinstance(tdef, dict):
                continue
            for field, value in _task_search_blobs(str(tid), tdef):
                if needle in value.lower():
                    total += 1
                    matches.append(
                        {
                            "plan_id": pid,
                            "task_id": str(tid),
                            "field": field,
                            "snippet": _snippet(value, needle),
                        }
                    )
    shown = matches[: max(limit, 0)]
    return {
        "query": query,
        "total": total,
        "shown": len(shown),
        "truncated": total > len(shown),
        "matches": shown,
    }


def plan_search_tool(args: dict, **kwargs) -> str:
    """Sucht in Plaenen/Tasks (goal, task_id, name, verify, files, kind, review_profile).

    Parameter:
    - query (str, required): Suchbegriff
    - plan_id (str, optional): nur diesen Plan durchsuchen
    - include_archived (bool, optional): archivierte Plaene mitnehmen
    - limit (int, optional): max. Treffer (Default 20, max 100)
    """
    query = str(args.get("query") or "").strip()
    if not query:
        return fmt_err("query is required")
    plan_id = str(args.get("plan_id") or "").strip()
    # R17-B8: "false"/"0" sind Opt-out-Strings — bool() waere truthy.
    from ..plan_templates import _as_bool

    include_archived = _as_bool(args.get("include_archived"), default=False)
    if plan_id and not load_plan_by_id(plan_id, include_archived=True):
        return fmt_err(f"Plan '{plan_id}' not found")
    try:
        limit = int(args.get("limit") or _SEARCH_LIMIT_DEFAULT)
    except (TypeError, ValueError):
        limit = _SEARCH_LIMIT_DEFAULT
    limit = max(1, min(limit, _SEARCH_LIMIT_MAX))
    result = search_plans(
        query, plan_id=plan_id, include_archived=include_archived, limit=limit
    )
    return fmt_ok(result)


# ─── Diff (plan_diff) ────────────────────────────────────────────────────────


def plan_diff_tool(args: dict, **kwargs) -> str:
    """Vergleicht den aktuellen Plan-Stand mit dem Snapshot vom letzten Session-Ende.

    Parameter:
    - plan_id (str, optional): nur diesen Plan betrachten
    """
    plan_id = str(args.get("plan_id") or "").strip()
    snap = load_diff_snapshot()
    if snap is None:
        return fmt_ok(
            {
                "snapshot": "fehlt",
                "path": str(snapshot_path()),
                "hint": "Vergleichsstand entsteht am Session-Ende (on_session_finalize)",
            }
        )
    diff = compute_diff(snap, current_plan_snapshot())
    if plan_id:
        diff["added_plans"] = [p for p in diff["added_plans"] if p == plan_id]
        diff["removed_plans"] = [p for p in diff["removed_plans"] if p == plan_id]
        diff["plans"] = [p for p in diff["plans"] if p.get("plan_id") == plan_id]
        diff["changed"] = bool(diff["added_plans"] or diff["removed_plans"] or diff["plans"])
        snap_plans = snap.get("plans")
        known = (
            diff["changed"]
            or (isinstance(snap_plans, dict) and plan_id in snap_plans)
            or load_plan_by_id(plan_id, include_archived=True) is not None
        )
        if not known:
            return fmt_err(f"Plan '{plan_id}' not found")
    diff["plan_id"] = plan_id or "(alle)"
    return fmt_ok(diff)


# ─── Export (plan_export) ────────────────────────────────────────────────────


def render_plan_markdown(plan: dict) -> str:
    """Rendert einen Plan (Tasks, Status, Felder) als Markdown."""
    plan_id = str(plan.get("plan_id") or "?")
    goal = str(plan.get("goal") or "")
    tasks_raw = plan.get("tasks")
    tasks = tasks_raw if isinstance(tasks_raw, dict) else {}
    completed = sum(
        1
        for t in tasks.values()
        if isinstance(t, dict) and t.get("status") == "completed"
    )
    lines = [f"# Plan {plan_id}", "", f"**Goal:** {goal}", ""]
    meta = [f"**Fortschritt:** {completed}/{len(tasks)} completed"]
    if plan.get("created"):
        meta.insert(0, f"**Erstellt:** {plan['created']}")
    if plan.get("current_task"):
        meta.append(f"**Aktueller Task:** {plan['current_task']}")
    lines.append(" | ".join(meta))
    lines.append("")
    lines.append("## Tasks")
    for tid, tdef in tasks.items():
        tdef = tdef if isinstance(tdef, dict) else {}
        lines.append("")
        lines.append(f"### {tid} — {tdef.get('name') or tid}")
        lines.append("")
        lines.append(f"- **Status:** {tdef.get('status') or 'pending'}")
        for key in ("kind", "review_profile"):
            if tdef.get(key):
                lines.append(f"- **{key}:** {tdef[key]}")
        deps = tdef.get("depends_on")
        if isinstance(deps, list) and deps:
            lines.append(f"- **depends_on:** {', '.join(str(d) for d in deps)}")
        files = tdef.get("files")
        if isinstance(files, list) and files:
            lines.append(f"- **files:** {', '.join(str(f) for f in files)}")
        if tdef.get("verify"):
            lines.append(f"- **verify:** `{tdef['verify']}`")
    return "\n".join(lines) + "\n"


def plan_export_tool(args: dict, **kwargs) -> str:
    """Exportiert einen Plan als Markdown (Default: aktiver Plan).

    Parameter:
    - plan_id (str, optional): Plan-ID (Default: aktiver Plan)
    - output (str, optional): Dateipfad; ohne Pfad kommt das Markdown als Wert
    """
    plan_id = str(args.get("plan_id") or "").strip()
    if plan_id:
        plan = load_plan_by_id(plan_id, include_archived=True)
        if not plan:
            return fmt_err(f"Plan '{plan_id}' not found")
    else:
        plan = _get_active_plan()
        if not plan:
            return fmt_err("no active plan (pass plan_id)")
        plan_id = str(plan.get("plan_id") or "")
    markdown = render_plan_markdown(plan)
    output = str(args.get("output") or "").strip()
    if not output:
        return fmt_ok({"plan_id": plan_id, "markdown": markdown})
    try:
        path = Path(os.path.expanduser(output))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
    except (OSError, ValueError, RuntimeError) as e:
        return fmt_err(f"cannot write {output}: {e}")
    return fmt_ok({"plan_id": plan_id, "path": str(path), "chars": len(markdown)})
