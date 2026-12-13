"""plan_todo.py — Eigene Todo-API backed by plan_follow Daten.

Ersetzt das built-in Hermes `todo` Tool im Plan-Workflow.
Statt session-lokalem In-Memory-Store werden die plan_follow Tasks
als Todo-Liste dargestellt und Status-Änderungen werden an plan_core
delegiert (complete_task, update_task, get_plan_status).

Usage:
    plan_todo()                                 → Alle Tasks als Todo-Liste
    plan_todo(todos=[{id,status,...}], merge=True) → Status updaten (completed → plan_complete)

Output-Format identisch zu built-in todo:
    {"todos": [...], "summary": {total, pending, in_progress, completed, cancelled}}
"""

import logging
import sys
from pathlib import Path

from ._fmt import fmt_ok

logger = logging.getLogger("plan_follow")

# Relative Import (Plugin-Kontext) oder absoluter Fallback (Standalone-Test)
try:
    from . import plan_core
except ImportError as e:
    logger.warning("plan_todo: relative import failed, trying sys.path fallback: %s", e)
    # Fallback: sys.path vor Plugin-root setzen
    _plugin_root = Path(__file__).resolve().parent
    if str(_plugin_root) not in sys.path:
        sys.path.insert(0, str(_plugin_root))
    import plan_core

VALID_STATUSES = {"pending", "in_progress", "completed", "cancelled"}

PLAN_STATUS_MAP = {
    "pending": "pending",
    "in_progress": "in_progress",
    "completed": "completed",
    "blocked": "pending",  # blocked tasks erscheinen als pending in der Todo-Liste
    # aborted fehlte: abgebrochene Tasks fielen auf "pending" und sahen wie
    # offene Arbeit aus (Bughunt 2026-12-02, R13-19).
    "aborted": "cancelled",
}


def _get_todo_list() -> list:
    """Lese alle Tasks aus dem aktiven Plan und formatiere als Todo-Liste.

    Returns: Liste von {id, content, status} passend zum built-in todo Format.
    """
    status = plan_core.get_plan_status()
    if not status:
        return []

    todos = []
    for t in status.get("tasks", []):
        tid = t["id"]
        raw_status = t.get("status", "pending")
        mapped_status = PLAN_STATUS_MAP.get(raw_status, "pending")
        content = t.get("name", f"Task {tid}")

        # Bei blocked: Hinweis in content
        if raw_status == "blocked" and t.get("blocked_by"):
            blocked_by = ", ".join(t["blocked_by"])
            content = f"{content} (blocked by: {blocked_by})"

        todos.append({
            "id": tid,
            "content": content,
            "status": mapped_status,
        })

    return todos


def _build_summary(todos: list) -> dict:
    """Baue Summary-Counts identisch zum built-in todo Tool."""
    return {
        "total": len(todos),
        "pending": sum(1 for t in todos if t["status"] == "pending"),
        "in_progress": sum(1 for t in todos if t["status"] == "in_progress"),
        "completed": sum(1 for t in todos if t["status"] == "completed"),
        "cancelled": sum(1 for t in todos if t["status"] == "cancelled"),
    }


def _complete_with_gates(tid: str) -> bool:
    """Abschluss mit denselben Invarianten wie ``plan_complete`` (Bughunt R15-C4).

    ``plan_todo`` ist ein zweiter Schreibpfad auf denselben Task-Zustand; bis
    0.5.54 rief es ``plan_core.complete_task`` direkt auf und umging damit
    Review-Gate und Auto-Verify. Ein Task ohne verify-Command bleibt
    abschliessbar (Ops-Tasks ohne pruefbares Artefakt sind legitim).
    """
    try:
        current = plan_core.get_current_task()
    except Exception as e:
        logger.warning("plan_todo: current task lookup failed: %s", e)
        return False
    if not current or str(current.get("task_id")) != tid:
        return False
    if not plan_core.is_review_passed(current):
        logger.warning(
            "plan_todo: Review-Gate blockiert '%s' (review_state=%s)",
            tid, plan_core.get_task_review_state(current),
        )
        return False
    verify_cmd = str(current.get("verify") or "").strip()
    if verify_cmd:
        try:
            # Plan-Repo statt Session-cwd (R15-B19).
            verify_cwd = plan_core.plan_verify_cwd(plan_core._get_active_plan())
            verify_result = plan_core.auto_verify_task(verify_cmd, cwd=verify_cwd)
        except Exception as e:
            logger.warning("plan_todo: auto_verify fuer '%s' fehlgeschlagen: %s", tid, e)
            return False
        if (verify_result or {}).get("status") != "passed":
            logger.warning(
                "plan_todo: verify fuer '%s' nicht bestanden (status=%s)",
                tid, (verify_result or {}).get("status"),
            )
            return False
    try:
        result = plan_core.complete_task(tid)
    except Exception as e:
        logger.warning("plan_todo: complete_task(%s) failed: %s", tid, e)
        return False
    return bool(result and result.get("status") in ("completed", "already_completed"))


def _apply_write(todos: list) -> tuple[list, list[dict]]:
    """Wende Status-Änderungen an und melde je Item ein Ergebnis.

    Bis 0.5.63 verschluckte ``continue`` jeden uebersprungenen Eintrag: ein
    ``completed`` auf dem zweiten Task einer parallelen Gruppe antwortete
    "✅ Success", tat aber nichts (Bughunt R16-B11).
    """
    ergebnisse: list[dict] = []
    for item in todos:
        tid = str(item.get("id", "")).strip()
        new_status = str(item.get("status", "")).strip().lower()
        if not tid or new_status not in VALID_STATUSES:
            continue

        # Hole aktuellen Task-Status aus dem Plan
        status = plan_core.get_plan_status()
        if not status:
            ergebnisse.append({"id": tid, "result": "skipped", "reason": "no_plan"})
            continue
        current_task = next(
            (t for t in status.get("tasks", []) if t["id"] == tid),
            None,
        )
        if not current_task:
            ergebnisse.append({"id": tid, "result": "skipped", "reason": "unknown_task"})
            continue
        old_status = current_task.get("status", "")

        if old_status == new_status:
            ergebnisse.append({"id": tid, "result": "unchanged"})
            continue  # Nichts zu tun

        if new_status == "completed":
            # plan_todo schreibt denselben Zustand wie plan_complete — Gate und
            # Verify gelten hier genauso (Bughunt R15-C4).
            if not _complete_with_gates(tid):
                ergebnisse.append({
                    "id": tid, "result": "skipped",
                    "reason": "not_current_or_gate_blocked",
                })
                continue
            ergebnisse.append({"id": tid, "result": "completed"})
        elif new_status == "cancelled":
            # 'cancelled' ist der LESE-Status fuer 'aborted'; der Rueckschreib-
            # pfad war ein stiller No-op — der Aufruf meldete Erfolg, der Task
            # blieb in_progress (Bughunt R15-C5).
            try:
                plan_core.update_task(tid, {"status": "aborted"})
                ergebnisse.append({"id": tid, "result": "aborted"})
            except Exception as e:
                logger.warning("plan_todo: cancelled -> aborted fuer '%s' fehlgeschlagen: %s", tid, e)
                ergebnisse.append({"id": tid, "result": "error", "reason": str(e)})
        elif new_status in ("in_progress", "pending"):
            # Bei in_progress/pending: Versuche update_task (wenn unterstützt)
            try:
                result = plan_core.update_task(tid, {"status": new_status})
                if result:
                    pass
                ergebnisse.append({"id": tid, "result": new_status})
            except Exception as e:
                # update_task unterstützt kein status-Feld → silent skip
                logger.debug("update_task status change failed: %s", e)
                ergebnisse.append({"id": tid, "result": "error", "reason": str(e)})

    # Neu einlesen nach Änderungen
    todos = _get_todo_list()

    return todos, ergebnisse


def plan_todo_tool(args: dict, **kwargs) -> str:
    """Eigene Todo-API backed by plan_follow Daten.

    Ersetzt das built-in Hermes `todo` Tool im Plan-Workflow.

    Read mode (keine todos):
        Gibt alle Tasks des aktiven Plans als Todo-Liste zurück.
        Format identisch zu built-in todo: {todos: [...], summary: {...}}

    Write mode (todos + merge):
        Erlaubt Status-Änderungen:
        - 'completed' → delegiert an plan_core.complete_task()
        - Andere → werden ignoriert (Plan verwaltet Status selbst)

    Returns:
        JSON mit {todos: [...], summary: {total, pending, in_progress, completed, cancelled}}
    """
    write_todos = args.get("todos", None)
    # merge="false" (String) ist truthy: ohne _as_bool landete ein Read-Aufruf im
    # Schreibpfad (Bughunt R16-B1, gleiche Klasse wie skip_review).
    from .plan_templates import _as_bool as _flag

    merge = _flag(args.get("merge"), default=False)

    if write_todos is not None and merge:
        # Write mode
        result_todos, item_results = _apply_write(write_todos)
    else:
        # Read mode
        result_todos = _get_todo_list()
        item_results = []

    summary = _build_summary(result_todos)

    payload = {
        "todos": result_todos,
        "summary": summary,
    }
    if item_results:
        # Je Item ein Ergebnis: ein uebersprungenes "completed" war vorher ein
        # stilles "✅ Success" ohne Wirkung (Bughunt R16-B11).
        payload["applied"] = item_results
        payload["skipped"] = [r for r in item_results if r.get("result") == "skipped"]

    return fmt_ok(payload)
