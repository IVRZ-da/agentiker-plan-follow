"""status.py — Status + List + Progress for plan_follow tools/ subpackage."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from .. import plan_core
from .._fmt import fmt_err, fmt_info, fmt_ok
from .base import (
    _get_active_plan,
    index_status_hint,
)
from .resolver import resolve_plans_dir
from .state import STATE


def get_plan_status() -> Optional[dict]:
    """Return full plan status overview."""
    plan = _get_active_plan()
    if not plan:
        return None

    total = len(plan["tasks"])
    done = sum(1 for t in plan["tasks"].values() if t["status"] == "completed")
    # Vorher ein nackter sum()-Ausdruck: die Zahl wurde berechnet und verworfen
    # (Bughunt 2026-12-02, R13-19).
    blocked = sum(1 for t in plan["tasks"].values() if t["status"] == "blocked")

    tasks_list = []
    for tid, tdef in plan["tasks"].items():
        status = tdef.get("status", "pending")
        entry = {"id": tid, "name": tdef.get("name", tid), "status": status}
        # 0.8.8: Review-Lebenszyklus sichtbar machen (waived vs. verworfen).
        if tdef.get("review_waived"):
            entry["review"] = "waived"
        elif tdef.get("review_invalidated"):
            entry["review"] = "invalidated"
        # D2 (0.8.13): letzte Verify-Evidenz sichtbar machen.
        if isinstance(tdef.get("verify_last"), dict):
            entry["verify_last"] = dict(tdef["verify_last"])
        if isinstance(tdef.get("verify_history"), list) and tdef["verify_history"]:
            entry["verify_history"] = list(tdef["verify_history"])
        if status == "blocked":
            deps = [d for d in tdef.get("depends_on", [])
                    if plan["tasks"].get(d, {}).get("status") != "completed"]
            entry["blocked_by"] = deps
        tasks_list.append(entry)

    return {
        "plan_id": plan.get("plan_id", "?"),
        "goal": plan.get("goal", ""),
        "progress": f"{done}/{total} tasks ({total and done*100//total}%)",
        "current_task": plan.get("current_task"),
        "blocked": blocked,
        "tasks": tasks_list,
    }


def list_plans(include_archived: bool = False, limit: int = 0) -> list[dict]:
    """List all plans from PLANS_DIR, newest first (including completed/aborted).

    Args:
        include_archived: If True, also list plans from the archive directory.
        limit: If > 0, nur die ersten N Eintraege zurueckgeben.

    Returns:
        List of plan summary dicts.
    """
    plans = _list_plans_from_dir(resolve_plans_dir(), is_active=True)

    if include_archived:
        arch_dir = resolve_plans_dir() / "archived"
        if arch_dir.exists():
            archived_plans = _list_plans_from_dir(arch_dir, is_active=False)
            for ap in archived_plans:
                ap["is_archived"] = True
            plans.extend(archived_plans)

    if limit and limit > 0:
        return plans[:limit]
    return plans


def _list_plans_from_dir(directory: Path, is_active: bool = False) -> list[dict]:
    """List plans from a specific directory.

    Leere/beschaedigte Plan-Dateien (kein ``plan_id`` oder keine ``tasks``) werden
    uebersprungen — nach dem Datenverlust vom 10.11.2026 lagen 80 solcher
    2-Byte-``{}``-Dateien im Verzeichnis und machten das Listing unbrauchbar.
    Sortiert wird nach ``created`` (nicht nach Dateiname), damit die Reihenfolge
    der Realitaet entspricht.
    """
    plans = []
    active_id = STATE.active_plan_id
    for f in directory.glob("*.json"):
        if f.name == "plans_index.json":
            continue
        # Konfliktkopien (``<plan_id>.conflict-<ts>.json``) sind Sicherungen des
        # eigenen Standes, keine eigenstaendigen Plaene. Ohne diesen Filter
        # listete plan_list denselben Plan mehrfach und plan_delete liess die
        # Kopie zurueck (Bughunt 2026-11-22, P2/B-18).
        if ".conflict-" in f.name or f.name.endswith(".json.bak"):
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        plan_id = data.get("plan_id")
        tasks = data.get("tasks")
        if not plan_id or not isinstance(tasks, dict) or not tasks:
            continue  # leere/beschaedigte Datei ueberspringen

        total = len(tasks)
        completed = sum(1 for t in tasks.values() if t.get("status") == "completed")
        # Fertig = keine offene Arbeit mehr (erledigt oder abgebrochen). Plaene
        # aus der Zeit vor 0.8.2 tragen keinen status="completed"; das Flag
        # macht sie trotzdem unterscheidbar (Befund 2026-12-22: 417 von 442).
        finished = total > 0 and not any(
            t.get("status") in ("pending", "in_progress", "blocked")
            for t in tasks.values()
        )
        plans.append({
            "plan_id": plan_id,
            "goal": str(data.get("goal", ""))[:60],
            "created": data.get("created", ""),
            "current_task": data.get("current_task"),
            "total_tasks": total,
            "progress": f"{completed}/{total}",
            "finished": finished,
            "is_active": bool(is_active and active_id) and plan_id == active_id,
            # Nur Sortierhilfe: 'created' hat Sekundengenauigkeit, zwei kurz
            # nacheinander erzeugte Plaene sind damit gleich alt.
            "_mtime": f.stat().st_mtime,
        })

    plans.sort(key=lambda p: (str(p.get("created") or ""), p.get("_mtime", 0.0)), reverse=True)
    for p in plans:
        p.pop("_mtime", None)
    return plans


def _format_progress(plan: dict) -> str:
    total = len(plan["tasks"])
    done = sum(1 for t in plan["tasks"].values() if t["status"] == "completed")
    if total == 0:
        return "0/0"

    groups = plan.get("parallel_groups")
    if groups:
        # Show group-level progress
        group_parts = []
        for gid, group in groups.items():
            g_tasks = group.get("tasks", [])
            g_done = sum(1 for t in g_tasks if plan["tasks"].get(t, {}).get("status") == "completed")
            g_total = len(g_tasks)
            if group.get("status") == "completed":
                group_parts.append(f"\u2705{gid}({g_done}/{g_total})")
            elif group.get("status") == "in_progress":
                group_parts.append(f"\u25b6\ufe0f{gid}({g_done}/{g_total})")
            else:
                group_parts.append(f"\u2b1c{gid}({g_done}/{g_total})")
        return f"{done}/{total} " + " \u2192 ".join(group_parts)

    # Linear mode: show individual task progress
    # Status-basiert, nicht positionsbasiert: mit dem Index-Sprung wurden
    # abgeschlossene Tasks hinter dem Cursor als offen gerendert (Bughunt R15-B11).
    task_ids = list(plan["tasks"].keys())
    current = plan.get("current_task")
    parts = []
    for tid in task_ids:
        st = plan["tasks"][tid].get("status")
        if st == "completed":
            parts.append(f"\u2705{tid}")
        elif st == "aborted":
            parts.append(f"\u26d4{tid}")
        elif tid == current or st == "in_progress":
            parts.append(f"\u25b6\ufe0f{tid}")
        else:
            parts.append(f"\u2b1c{tid}")
    return f"{done}/{total} " + " \u2192 ".join(parts)


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════


def plan_current_tool(args: dict, **kwargs) -> str:
    """Show the current task. Only ONE task is visible at a time."""
    current = plan_core.get_current_task()
    if not current:
        # Ein aktiver Plan mit offenen Tasks, aber ohne current_task ist
        # blockiert, nicht "kein Plan" (Bughunt R15-B5).
        plan = plan_core._get_active_plan()
        if isinstance(plan, dict) and plan.get("tasks"):
            open_tasks = [
                tid for tid, tdef in plan["tasks"].items()
                if tdef.get("status") in ("pending", "in_progress")
            ]
            if open_tasks:
                reason = plan.get("stall_reason") or "kein Task ist freigebbar (depends_on/Zyklus)"
                return fmt_info(
                    f"Plan '{plan.get('plan_id')}' ist blockiert: {len(open_tasks)} offene "
                    f"Task(s), aber kein freigebbarer — {reason}. "
                    "Korrigiere die Abhaengigkeiten mit plan_update(task_id, "
                    "{depends_on: [...]}) oder breche die Tasks mit plan_abort ab.",
                    title="⛔ Plan blockiert",
                )
        hint = index_status_hint()
        if hint:
            return fmt_info("No active plan in dieser Session. " + hint
                            + " Use plan_select(<eigene plan_id>) to continue.")
        return fmt_info("No active plan. Use plan_create() to start one.")
    payload = dict(current) if isinstance(current, dict) else {"task": current}
    hint = index_status_hint()
    if hint:
        payload["hinweis"] = hint
    return fmt_ok(payload)


def plan_status_tool(args: dict, **kwargs) -> str:
    """Show all tasks with their status."""
    status = plan_core.get_plan_status()
    if not status:
        return fmt_info("No active plan.")
    hint = index_status_hint()
    if hint:
        status = dict(status)
        status["hinweis"] = hint
    return fmt_ok(status)


def plan_list_tool(args: dict, **kwargs) -> str:
    """List plans, newest first — Default nur OFFENE (seit 0.8.10).

    Parameter:
    - filter (str, optional): open (Default) | finished | all
    - all (bool, optional): Kurzform fuer filter=all (Historie)
    - include_archived (bool, optional): auch archivierte Plaene einbeziehen
    - limit (int, optional): max. Eintraege (default 20, 0 = alle)

    Befund 22.12.: 444 Plaene, davon 418 fertig/abgebrochen — die letzten 20
    waren fast immer alte abgeschlossene Plaene, offene Arbeit unsichtbar.
    """
    # include_archived="false" (String) ist truthy (Bughunt R16-B1, gleiche Klasse).
    from ..plan_templates import _as_bool as _flag

    include_archived = _flag(args.get("include_archived"), default=False)
    filter_arg = str(args.get("filter") or "").strip().lower()
    if _flag(args.get("all"), default=False) or filter_arg == "all":
        filter_mode = "all"
    elif filter_arg in ("", "open"):
        filter_mode = "open"
    elif filter_arg in ("finished", "completed"):
        filter_mode = "finished"
    else:
        return fmt_err("filter muss open | finished | all sein (oder all=true)")
    try:
        limit = int(args.get("limit", 20) or 0)
    except (TypeError, ValueError):
        limit = 20

    all_plans = plan_core.list_plans(include_archived=include_archived)
    stale_ids: list[str] = []
    if filter_mode == "open":
        all_plans = [
            p for p in all_plans
            if not p.get("finished") and not p.get("is_archived")
        ]
    elif filter_mode == "finished":
        all_plans = [p for p in all_plans if p.get("finished")]
    if filter_mode == "open":
        # Stale-Hinweis (0.8.12): offene Plaene ohne Datei-Aktivitaet seit
        # 14 Tagen. Zaehlt ALLE offenen (limit-unabhaengig); die Datei-mtime
        # ist die Aktivitaet (jeder Save beruehrt sie).
        stale_cutoff = time.time() - 14 * 86400
        for p in all_plans:
            try:
                pfad = resolve_plans_dir() / f"{p.get('plan_id')}.json"
                if pfad.stat().st_mtime < stale_cutoff:
                    stale_ids.append(str(p.get("plan_id")))
            except OSError:
                continue
    total = len(all_plans)
    shown = all_plans[:limit] if limit and limit > 0 else all_plans
    payload = {
        "status": "ok",
        "filter": filter_mode,
        "count": len(shown),
        "total": total,
        "has_more": total > len(shown),
        "plans": shown,
    }
    if filter_mode == "open":
        payload["stale_count"] = len(stale_ids)
        if stale_ids:
            payload["stale_hint"] = (
                f"{len(stale_ids)} offene Plaene aelter als 14 Tage ohne Aktivitaet "
                "(plan_admin op=analyze oder op=archive_stale)"
            )
    return fmt_ok(payload)
