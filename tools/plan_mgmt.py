"""plan_mgmt.py — Plan lifecycle (abort, delete, select, due dates, archive) for plan_follow tools/ subpackage."""

from __future__ import annotations

import glob
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .. import plan_core
from .._fmt import fmt_err, fmt_info, fmt_ok
from .base import (
    _clear_plans_index,
    _get_active_plan,
    _plan_path,
    _safe_plan_id,
    _save_plan,
    get_session_id,
    invalid_plan_id_message,
    logger,
)
from .coordination import (
    _auto_unlock_task_files,
    _save_plan_state_to_memory,
)
from .paths import assert_writable
from .resolver import resolve_archive_dir, resolve_plans_dir
from .state import STATE
from .task import _advance_linear, _advance_parallel_group, set_active_plan


def _forget_own_register(plan_id: str) -> None:
    """Session-Register aufraeumen, wenn es auf diesen Plan zeigt.

    Bis 0.5.63 hatte ``forget_plan`` keinen Aufrufer: abort/delete/archive
    liessen den Registereintrag stehen, bis er nach 14 Tagen verfiel
    (Bughunt R16-A5).
    """
    try:
        from .session_register import forget_plan, recall_plan

        if plan_id and recall_plan() == plan_id:
            forget_plan()
    except Exception:  # noqa: BLE001 — Register ist Komfort, nicht kritisch
        logger.debug("Session-Register-Aufraeumen fehlgeschlagen", exc_info=True)


def abort_plan(task_id: str = "") -> dict:
    """Abort the active plan or a specific task.

    Args:
        task_id: If provided, abort only this task. Otherwise abort entire plan.

    Returns:
        Dict with status and plan_id.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    if task_id:
        task = plan["tasks"].get(task_id)
        if not task:
            return {"status": "error", "message": f"Task '{task_id}' not found."}
        task["status"] = "aborted"
        _auto_unlock_task_files(task)
        if plan.get("current_task") == task_id:
            # Bis 0.5.48 blieb current_task=None zurueck, ohne Advance: kein
            # Tool konnte einen pending Task wieder aktivieren (complete_task
            # akzeptiert nur den current_task, plan_update setzt ihn nie),
            # plan_complete antwortete "No active plan." — der Rest des Plans
            # war unerreichbar (Bughunt 2026-12-02, R13-22).
            plan["current_task"] = None
            groups = plan.get("parallel_groups")
            if groups:
                _advance_parallel_group(plan, task_id, groups)
            else:
                _advance_linear(plan)
        _save_plan(plan)
        # Spiegel mitziehen: ein abgebrochener Task ohne offenen current_task
        # darf nicht als "in_progress" stehenbleiben. Laeuft der Plan weiter
        # (anderer Task), bleibt er aktiv.
        open_task = plan.get("current_task")
        _save_plan_state_to_memory(
            plan["plan_id"], open_task or "active",
            "in_progress" if open_task else "paused",
        )
        msg = f"Task '{task_id}' aborted."
    else:
        for tid, t in plan["tasks"].items():
            if t["status"] == "in_progress":
                t["status"] = "aborted"
                _auto_unlock_task_files(t)
        plan["current_task"] = None
        _save_plan(plan)

        # Fix A: Clear cache + index so aborted plan isn't recovered
        STATE.active_plan = None
        STATE.active_plan_id = None
        try:
            _clear_plans_index()
        except Exception:
            logger.debug("Plans index clear failed (best-effort)")

        # Auch den fts5-Spiegel auf 'aborted' ziehen: die Plandatei bleibt
        # liegen, und die Recovery wuerde den Plan sonst beim naechsten
        # Prozessstart wieder aktivieren (Review 2026-12-02, P1-1).
        _save_plan_state_to_memory(plan["plan_id"], "active", "aborted")
        _forget_own_register(plan["plan_id"])

        msg = "Whole plan aborted."

    # Cross-Session: Deregistrierung bei Abbruch
    try:
        from ..coord_state import unregister_session  # noqa: F811 — tools/ liegt eine Ebene tiefer

        unregister_session(get_session_id())
    except Exception as exc:
        logger.warning("Session-Deregistrierung fehlgeschlagen: %s", exc)

    return {"status": "aborted", "plan_id": plan["plan_id"], "message": msg}


def delete_plan(plan_id: str) -> dict:
    """Permanently delete a plan from disk.

    Args:
        plan_id: The plan ID to delete.

    Returns:
        Dict with status and message.
    """
    if not _safe_plan_id(plan_id):
        return {"status": "error", "message": invalid_plan_id_message(plan_id)}
    path = _plan_path(plan_id)
    if not path.exists():
        return {"status": "error", "message": f"Plan '{plan_id}' not found."}

    was_active = STATE.active_plan_id == plan_id

    if was_active:
        STATE.active_plan = None
        STATE.active_plan_id = None

    assert_writable(path)
    path.unlink()
    _forget_own_register(plan_id)

    # Sicherungsdateien mitloeschen: bis 0.5.42 blieben die Konfliktkopie und
    # das .bak liegen und der "geloeschte" Plan tauchte weiter in plan_list auf
    # (Bughunt 2026-11-22, P2/B-18).
    removed_extras: list[str] = []
    for pattern in (f"{glob.escape(plan_id)}.conflict-*.json",):
        for extra in sorted(path.parent.glob(pattern)):
            try:
                extra.unlink()
                removed_extras.append(extra.name)
            except OSError as exc:
                logger.warning("Konfliktkopie %s nicht loeschbar: %s", extra.name, exc)
    bak = path.with_suffix(path.suffix + ".bak")
    if bak.exists():
        try:
            bak.unlink()
            removed_extras.append(bak.name)
        except OSError as exc:
            logger.warning("Backup %s nicht loeschbar: %s", bak.name, exc)

    # Clear index if deleted plan was the active one
    if was_active:
        try:
            _clear_plans_index()
        except Exception:
            logger.debug("Plans index clear failed (best-effort)")

    # Cross-Session: Deregistrierung NUR, wenn der geloeschte Plan der eigene
    # ist. Vorher deregistrierte jedes plan_delete die aufrufende Session —
    # auch wenn sie einen fremden Plan loeschte und selbst weiterarbeitete
    # (Bughunt R15-B14).
    try:
        from .. import coord_state

        own = coord_state.get_session(get_session_id()) or {}
        if own.get("plan_id") == plan_id:
            coord_state.unregister_session(get_session_id())
    except Exception as exc:
        logger.warning("Session-Deregistrierung fehlgeschlagen: %s", exc)

    return {
        "status": "deleted",
        "plan_id": plan_id,
        "message": f"Plan '{plan_id}' deleted.",
        "removed_backups": removed_extras,
    }


def select_plan(plan_id: str) -> dict:
    """Switch to a different plan as the active one.

    Args:
        plan_id: The plan ID to activate.

    Returns:
        Dict with status and current_task info.
    """
    ok = set_active_plan(plan_id)
    if not ok:
        return {"status": "error", "message": f"Plan '{plan_id}' not found."}
    return {
        "status": "selected",
        "plan_id": plan_id,
        "goal": STATE.active_plan.get("goal", "")[:60],
        "current_task": STATE.active_plan.get("current_task"),
    }


def _parse_relative_date(s: str) -> str | None:
    """Parse relative date shortcut into ISO-8601 date string.

    Supported formats:
      '+Nd' or '+N days'  — N days from now
      '+Nw' or '+N weeks' — N weeks from now
      'tomorrow'          — 1 day from now

    Returns ISO-8601 date string (YYYY-MM-DD) or None if unparseable.
    """
    now = datetime.now(timezone.utc)
    s = s.strip().lower()

    if s in ("today", "heute"):
        return now.strftime("%Y-%m-%d")

    if s in ("tomorrow", "morgen"):
        return (now + timedelta(days=1)).strftime("%Y-%m-%d")

    m = re.match(r"^\+(\d+)\s*(d|day|days|w|week|weeks)$", s)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        if unit in ("d", "day", "days"):
            return (now + timedelta(days=n)).strftime("%Y-%m-%d")
        elif unit in ("w", "week", "weeks"):
            return (now + timedelta(weeks=n)).strftime("%Y-%m-%d")

    return None


def normalize_due_date(due_date: str) -> Optional[str]:
    """Due-Angabe normalisieren: relativ (+2d, +1w, heute/morgen) oder ISO-8601.

    Returns ISO-8601-Datum (YYYY-MM-DD) oder None, wenn die Angabe unbrauchbar ist.
    Gemeinsam genutzt von set_task_due (plan_duedate) und create_plan (due am Task).
    """
    s = (due_date or "").strip()
    if not s:
        return None
    parsed = _parse_relative_date(s)
    if parsed:
        return parsed
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s
    return None


def set_task_due(task_id: str, due_date: str) -> dict:
    """Set a due date for a task.

    Args:
        task_id: Task ID.
        due_date: ISO-8601 date string (e.g. '2026-06-25') or empty string to clear.

    Returns:
        Dict with status and task info, or error dict.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}
    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    if due_date:
        normalized = normalize_due_date(due_date)
        if normalized is None:
            return {
                "status": "error",
                "message": f"Invalid date format '{due_date}'. Expected: ISO-8601 (e.g. 2026-06-25), +2d, +1w, or 'tomorrow'.",
            }
        plan["tasks"][task_id]["due"] = normalized
    else:
        plan["tasks"][task_id].pop("due", None)

    _save_plan(plan)
    return {"status": "ok", "task_id": task_id, "due": due_date or None}


def get_task_due_info(task_id: str = "") -> Optional[dict]:
    """Get due date info for a task. Returns None if no due date or no active plan.

    Args:
        task_id: Task ID. If empty, uses current task.

    Returns:
        Dict with task_id, due (ISO date string), overdue (bool), days_remaining (int), or None.
    """
    plan = _get_active_plan()
    if not plan:
        return None
    if not task_id:
        task_id = plan.get("current_task", "")
    if not task_id or task_id not in plan["tasks"]:
        return None

    task = plan["tasks"][task_id]
    due = task.get("due", "")
    if not due:
        return None

    from datetime import datetime, timezone

    days_remaining = 0
    overdue = False
    try:
        due_dt = datetime.fromisoformat(due)
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=timezone.utc)
        # Ein Datum ohne Uhrzeit bedeutet "bis Ende dieses Tages": mit
        # due_dt=00:00 war eine Frist fuer HEUTE schon ab Mitternacht UTC
        # ueberfaellig (Bughunt R15-B10).
        if len(str(due).strip()) <= 10:
            due_dt = due_dt + timedelta(days=1)
        now = datetime.now(timezone.utc)
        delta = (due_dt - now).days
        days_remaining = max(delta, 0) if delta >= 0 else delta
        overdue = delta < 0
    except (ValueError, TypeError):
        return {"task_id": task_id, "due": due, "error": "Cannot parse date"}

    return {
        "task_id": task_id,
        "due": due,
        "overdue": overdue,
        "days_remaining": days_remaining,
        "status": "overdue" if overdue else "pending",
    }


def archive_plan(plan_id: str) -> dict:
    """Move a plan to the archive directory.

    Args:
        plan_id: The plan ID to archive.

    Returns:
        Dict with status and message.
    """
    if not _safe_plan_id(plan_id):
        return {"status": "error", "message": invalid_plan_id_message(plan_id)}
    path = _plan_path(plan_id)
    if not path.exists():
        return {"status": "error", "message": f"Plan '{plan_id}' not found."}

    resolve_archive_dir().mkdir(parents=True, exist_ok=True)
    dest = resolve_archive_dir() / f"{plan_id}.json"

    import shutil
    assert_writable(path)
    assert_writable(dest)
    try:
        shutil.move(str(path), str(dest))
    except OSError as e:
        return {"status": "error", "message": f"Archiving failed: {e}"}
    _forget_own_register(plan_id)

    # Clear from active cache if it was the active plan
    if STATE.active_plan_id == plan_id:
        STATE.active_plan = None
        STATE.active_plan_id = None
        try:
            _clear_plans_index()
        except Exception:
            logger.debug("Plans index clear failed (best-effort)")

    archive_rel = (
        resolve_archive_dir().relative_to(Path.home())
        if Path.home() in resolve_archive_dir().parents
        else resolve_archive_dir()
    )
    return {
        "status": "archived", "plan_id": plan_id,
        "message": f"Plan '{plan_id}' archived (→ {archive_rel}/).",
    }


def restore_plan(plan_id: str) -> dict:
    """Restore a plan from the archive back to the plans directory.

    Args:
        plan_id: The plan ID to restore.

    Returns:
        Dict with status and message.
    """
    archived = resolve_archive_dir() / f"{plan_id}.json"
    if not archived.exists():
        return {
            "status": "error",
            "message": f"Archived plan '{plan_id}' not found. "
            "Use plan_list(include_archived=true) to search.",
        }

    dest = _plan_path(plan_id)
    import shutil
    assert_writable(archived)
    assert_writable(dest)
    try:
        shutil.move(str(archived), str(dest))
    except OSError as e:
        return {"status": "error", "message": f"Restore failed: {e}"}

    return {
        "status": "restored", "plan_id": plan_id,
        "message": f"Plan '{plan_id}' restored from archive.",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════




# ─── Alte Plaene archivieren (0.8.10) ────────────────────────────────────────

_STALE_ARCHIVE_LIST_CAP = 30
_INPROGRESS_GRACE_DAYS = 7


def archive_stale_plans(
    older_than_days: int = 14,
    dry_run: bool = True,
    force: bool = False,
) -> dict:
    """Plaene mit letzter Aktivitaet aelter als N Tage ins Archiv verschieben.

    Aktivitaet = mtime der Plan-Datei. Geschont werden der aktive Plan dieser
    Session und jeder Plan, auf den eine registrierte Session zeigt; leere oder
    beschaedigte Dateien werden nie angefasst. Plaene mit in_progress-Tasks
    werden zusaetzlich geschont, solange die mtime juenger als 7 Tage ist
    (danach normaler Kandidat; ``force=True`` umgeht den 7-Tage-Schutz).
    ``dry_run=True`` (Default) meldet nur. Rueckgabe: status preview|archived|
    error, count, candidates (max 30), skipped_in_progress, force.
    """
    try:
        days = int(older_than_days)
    except (TypeError, ValueError):
        return {"status": "error", "message": "older_than_days muss eine Ganzzahl sein"}
    if days < 1:
        return {"status": "error", "message": "older_than_days muss >= 1 sein"}

    cutoff = time.time() - days * 86400
    protected: set[str] = set()
    active = STATE.active_plan_id
    if active:
        protected.add(str(active))
    try:
        from .. import coord_state

        for sess in (coord_state.get_sessions() or {}).values():
            pid = str((sess or {}).get("plan_id") or "") if isinstance(sess, dict) else ""
            if pid:
                protected.add(pid)
    except Exception:
        logger.debug("archive_stale: Sessions nicht lesbar", exc_info=True)
    # Session-Register lesen: ueberlebt coord_state-Cleanup/Reload. Ein per
    # remember_plan gebundener Plan darf nie archiviert werden (Review 0.8.10).
    try:
        from . import session_register

        for reg in session_register.register_dir().glob("*.json"):
            try:
                daten = json.loads(reg.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            pid = str((daten or {}).get("plan_id") or "") if isinstance(daten, dict) else ""
            if pid:
                protected.add(pid)
    except Exception:
        logger.debug("archive_stale: Session-Register nicht lesbar", exc_info=True)

    candidates: list[tuple[float, str]] = []
    skipped_in_progress = 0
    now_ts = time.time()
    grace_cutoff = now_ts - _INPROGRESS_GRACE_DAYS * 86400
    for path in resolve_plans_dir().glob("*.json"):
        name = path.name
        if name == "plans_index.json" or ".conflict-" in name or name.endswith(".bak"):
            continue
        try:
            mtime = path.stat().st_mtime
            if mtime >= cutoff:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        pid = str(data.get("plan_id") or "")
        if not pid or pid != path.stem or not _safe_plan_id(pid):
            continue
        if not isinstance(data.get("tasks"), dict) or not data["tasks"]:
            continue  # leere/beschaedigte Datei liegen lassen
        if pid in protected:
            continue
        has_in_progress = any(
            isinstance(t, dict) and t.get("status") == "in_progress"
            for t in data["tasks"].values()
        )
        if has_in_progress and not force and mtime >= grace_cutoff:
            skipped_in_progress += 1
            continue
        candidates.append((mtime, pid))

    candidates.sort()
    ids = [pid for _, pid in candidates]
    result: dict = {
        # R17-B12: non-dry-run ohne Kandidaten meldete vorher "archived".
        "status": "preview" if dry_run else ("archived" if ids else "nothing_to_archive"),
        "older_than_days": days,
        "dry_run": bool(dry_run),
        "force": bool(force),
        "count": len(ids),
        "candidates": ids[:_STALE_ARCHIVE_LIST_CAP],
        "truncated": len(ids) > _STALE_ARCHIVE_LIST_CAP,
        "protected": len(protected),
        "skipped_in_progress": skipped_in_progress,
        "in_progress_grace_days": _INPROGRESS_GRACE_DAYS,
    }
    if dry_run or not ids:
        return result

    archived: list[str] = []
    errors: list[str] = []
    for pid in ids:
        res = archive_plan(pid)
        if res.get("status") == "archived":
            archived.append(pid)
        else:
            errors.append(f"{pid}: {res.get('message', '?')}")
    result["archived"] = len(archived)
    result["archived_ids"] = archived[:_STALE_ARCHIVE_LIST_CAP]
    if errors:
        result["errors"] = errors[:10]
        # R17-B12: Fehler sichtbar machen — nicht faelschlich "archived".
        result["status"] = "partial" if archived else "error"
    # Hygiene (0.8.11): nach dem Archivieren liegen .bak-Waisen herum; alte
    # Backups (TTL) und tts-Wasserzeichen nicht mehr existierender Plaene
    # werden hier mit aufgeraeumt (best effort, Zaehler im Ergebnis).
    try:
        from .base import prune_plan_backups

        result["backups_removed"] = prune_plan_backups()
    except Exception:
        logger.debug("archive_stale: bak prune failed", exc_info=True)
    try:
        from . import tts_queue

        result["tts_gc"] = tts_queue.gc().get("removed")
    except Exception:
        logger.debug("archive_stale: tts gc failed", exc_info=True)
    return result


_ANALYZE_MAX_FINDINGS = 50
_ANALYZE_CLOSED_STATUSES = ("completed", "aborted", "done", "skipped")
_ANALYZE_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}


def analyze_plan_consistency(
    plan_id: str = "",
    older_than_days: int = 14,
    max_findings: int = _ANALYZE_MAX_FINDINGS,
) -> dict:
    """Read-only Konsistenzbericht fuer einen Plan (0.8.12, plan_admin op=analyze).

    Prueft ohne jeden Schreibzugriff:
      * missing_verify (warning): offener Task ohne verify und ohne files/globs
      * orphan_depends_on (error): depends_on verweist auf unbekannte Task-ID
      * review_pending (warning): review_profile != none, kein Ergebnis/Waiver
      * review_waived (info) / review_invalidated (warning) auf offenen Tasks
      * stale_open_task (warning): created_at aelter als older_than_days
      * overdue_due (warning): due vor heute (UTC)
      * duplicate_name (warning): Task-Namen case-insensitiv doppelt
    Findings werden nach Severity sortiert und auf max_findings (max 50) gekappt.
    """
    try:
        days = int(older_than_days)
    except (TypeError, ValueError):
        return {"status": "error", "message": "older_than_days muss eine Ganzzahl sein"}
    if days < 1:
        return {"status": "error", "message": "older_than_days muss >= 1 sein"}
    try:
        cap = int(max_findings)
    except (TypeError, ValueError):
        cap = _ANALYZE_MAX_FINDINGS
    cap = max(1, min(cap, _ANALYZE_MAX_FINDINGS))

    pid = str(plan_id or "").strip() or str(STATE.active_plan_id or "")
    if not pid:
        # R17-B1: im Frischprozess (MCP/CLI/erster Tool-Call) ist STATE leer —
        # der aktive Plan ist ueber Session-Register/plans_index aufloesbar.
        # R18-C7: READ-ONLY — _get_active_plan() adoptiert per Disk-Scan
        # (set_active_plan) und schrieb plans_index/sessions, obwohl stats/analyze
        # read_only: True melden. Erst recover=False, dann Register/Index lesen.
        from .base import _get_active_plan, _load_plans_index

        active = _get_active_plan(recover=False)
        pid = str((active or {}).get("plan_id") or "")
        if not pid:
            try:
                from .session_register import recall_plan

                pid = str(recall_plan() or "")
            except Exception:  # noqa: BLE001 — Register ist Komfort, nie Voraussetzung
                pid = ""
        if not pid:
            pid = str(_load_plans_index().get("active_plan_id") or "").strip()
    if not pid:
        return {"status": "error", "message": "Kein aktiver Plan und keine plan_id angegeben"}

    from .base import _load_plan

    plan = _load_plan(pid)
    if not isinstance(plan, dict):
        return {"status": "error", "message": f"Plan '{pid}' nicht gefunden"}
    tasks = plan.get("tasks")
    if not isinstance(tasks, dict):
        tasks = {}

    def _parse_dt(value):
        text = str(value or "").strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    now = datetime.now(timezone.utc)
    today = now.date()
    cutoff = now - timedelta(days=days)
    findings: list[dict] = []

    def add(kind: str, severity: str, task_id: str, message: str) -> None:
        findings.append({"type": kind, "severity": severity,
                         "task_id": task_id, "message": message})

    open_count = 0
    review_pending = 0
    waived = 0
    invalidated = 0
    missing_acceptance = 0
    names: dict[str, list[str]] = {}

    for tid, task in tasks.items():
        if not isinstance(task, dict):
            continue
        status = str(task.get("status") or "pending")
        is_open = status not in _ANALYZE_CLOSED_STATUSES
        if is_open:
            open_count += 1

        verify = str(task.get("verify") or "").strip()
        files = task.get("files") or []
        globs = task.get("globs") or []
        if is_open and not verify and not files and not globs:
            add("missing_verify", "warning", tid,
                "Offener Task ohne verify und ohne files/globs")

        kind = str(task.get("kind") or "").strip().lower()
        if kind in ("feature", "bugfix"):
            acc = task.get("acceptance")
            valid_acc = isinstance(acc, list) and any(
                isinstance(item, str) and item.strip() for item in acc
            )
            if not valid_acc:
                missing_acceptance += 1
                add("missing_acceptance", "warning", tid,
                    f"Task mit kind '{kind}' ohne acceptance-Kriterien")

        deps = task.get("depends_on")
        if isinstance(deps, str):
            deps = [deps]
        elif isinstance(deps, (list, tuple)):
            deps = list(deps)
        elif deps is None:
            deps = []
        else:
            # R18-C4: skalarer Wert (int/bool/dict) — als unbekannte ID melden
            # statt TypeError in der Iteration.
            deps = [deps]
        for dep in deps:
            if str(dep) not in tasks:
                add("orphan_depends_on", "error", tid,
                    f"depends_on verweist auf unbekannte Task-ID '{dep}'")

        profile = str(task.get("review_profile") or "none").strip().lower()
        if is_open:
            if task.get("review_waived"):
                waived += 1
                add("review_waived", "info", tid,
                    "Review-Waiver gesetzt — Review wurde uebersprungen")
            if task.get("review_invalidated"):
                invalidated += 1
                add("review_invalidated", "warning", tid,
                    "Review-Ergebnis wurde invalidiert (Dateien nach Review geaendert)")
            if (profile not in ("none", "") and not task.get("review_result")
                    and not task.get("review_waived") and not task.get("review_invalidated")):
                review_pending += 1
                add("review_pending", "warning", tid,
                    f"Review-Profil '{profile}' ohne review_result")
            created = _parse_dt(task.get("created_at"))
            if created is not None and created < cutoff:
                age = (now - created).days
                add("stale_open_task", "warning", tid,
                    f"Offen seit {age} Tagen (> {days})")
            due = _parse_dt(task.get("due"))
            if due is not None:
                due_utc_date = due.astimezone(timezone.utc).date()
                if due_utc_date < today:
                    add("overdue_due", "warning", tid,
                        f"Faellig seit {due_utc_date.isoformat()}")

        name = str(task.get("name") or "").strip().casefold()
        if name:
            names.setdefault(name, []).append(str(tid))

    for name, tids in names.items():
        if len(tids) > 1:
            for tid in tids:
                add("duplicate_name", "warning", tid,
                    f"Name doppelt ({', '.join(tids)})")

    findings.sort(key=lambda f: (_ANALYZE_SEVERITY_RANK.get(f["severity"], 9),
                                 f["type"], str(f["task_id"])))
    by_severity: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for item in findings:
        by_severity[item["severity"]] = by_severity.get(item["severity"], 0) + 1
        by_type[item["type"]] = by_type.get(item["type"], 0) + 1
    total = len(findings)
    return {
        "status": "ok",
        "plan_id": pid,
        "older_than_days": days,
        "read_only": True,
        "total": total,
        "returned": min(total, cap),
        "truncated": total > cap,
        "findings": findings[:cap],
        "counts": {"severity": by_severity, "type": by_type},
        "summary": {
            "tasks": len(tasks),
            "open_tasks": open_count,
            "review_pending": review_pending,
            "waived": waived,
            "invalidated": invalidated,
            "missing_acceptance": missing_acceptance,
        },
    }


def _stats_parse_dt(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def plan_stats(plan_id: str = "") -> dict:
    """Read-only Kennzahlen eines Plans aus Task-Zeitstempeln (0.8.13, op=stats).

    Missing-Policy: Tasks ohne (gueltigen) ``created_at``/``completed_at``
    werden aus der jeweiligen Kennzahl ausgeschlossen und in ``missing``
    gezaehlt (Alt-Tasks ohne Zeitstempel erscheinen dort). Zykluszeiten nur
    fuer ``status=completed`` mit beiden Zeitstempeln und Delta >= 0.
    """
    pid = str(plan_id or "").strip() or str(STATE.active_plan_id or "")
    if not pid:
        # R17-B1: im Frischprozess (MCP/CLI/erster Tool-Call) ist STATE leer —
        # der aktive Plan ist ueber Session-Register/plans_index aufloesbar.
        # R18-C7: READ-ONLY — _get_active_plan() adoptiert per Disk-Scan
        # (set_active_plan) und schrieb plans_index/sessions, obwohl stats/analyze
        # read_only: True melden. Erst recover=False, dann Register/Index lesen.
        from .base import _get_active_plan, _load_plans_index

        active = _get_active_plan(recover=False)
        pid = str((active or {}).get("plan_id") or "")
        if not pid:
            try:
                from .session_register import recall_plan

                pid = str(recall_plan() or "")
            except Exception:  # noqa: BLE001 — Register ist Komfort, nie Voraussetzung
                pid = ""
        if not pid:
            pid = str(_load_plans_index().get("active_plan_id") or "").strip()
    if not pid:
        return {"status": "error", "message": "Kein aktiver Plan und keine plan_id angegeben"}

    from .base import _load_plan

    plan = _load_plan(pid)
    if not isinstance(plan, dict):
        return {"status": "error", "message": f"Plan '{pid}' nicht gefunden"}
    tasks = plan.get("tasks")
    if not isinstance(tasks, dict):
        tasks = {}

    today = datetime.now(timezone.utc).date()
    status_counts: dict[str, int] = {}
    missing_created = 0
    missing_completed = 0
    missing_cycle = 0
    invalid_cycle = 0
    cycles: list[float] = []
    review_required = 0
    review_with_result = 0
    review_pending = 0
    waived = 0
    invalidated = 0
    overdue_due = 0
    open_tasks = 0
    verify_runs = 0
    verify_failed = 0
    verify_tasks = 0

    for _tid, task in tasks.items():
        if not isinstance(task, dict):
            missing_created += 1
            missing_completed += 1
            continue
        status = str(task.get("status") or "pending").strip().lower() or "pending"
        status_counts[status] = status_counts.get(status, 0) + 1
        is_open = status not in _ANALYZE_CLOSED_STATUSES
        if is_open:
            open_tasks += 1

        created = _stats_parse_dt(task.get("created_at"))
        completed = _stats_parse_dt(task.get("completed_at"))
        if created is None:
            missing_created += 1
        if completed is None:
            missing_completed += 1

        if status == "completed":
            if created is None or completed is None:
                missing_cycle += 1
            else:
                delta = (completed - created).total_seconds()
                if delta < 0:
                    invalid_cycle += 1
                else:
                    cycles.append(delta)

        profile = str(task.get("review_profile") or "none").strip().lower()
        if profile not in ("none", ""):
            review_required += 1
            if task.get("review_result"):
                review_with_result += 1
            elif not task.get("review_waived") and not task.get("review_invalidated"):
                review_pending += 1
        if task.get("review_waived"):
            waived += 1
        if task.get("review_invalidated"):
            invalidated += 1

        # D2: Verify-Fehlerquote aus Evidenz (verify_history, sonst verify_last).
        entries = task.get("verify_history")
        if not isinstance(entries, list) or not entries:
            entries = [task["verify_last"]] if isinstance(task.get("verify_last"), dict) else []
        task_entries = [e for e in entries if isinstance(e, dict)]
        if task_entries:
            verify_tasks += 1
            for e in task_entries:
                verify_runs += 1
                if e.get("exit") != 0:
                    verify_failed += 1

        if is_open:
            due = _stats_parse_dt(task.get("due"))
            if due is not None and due.astimezone(timezone.utc).date() < today:
                overdue_due += 1

    def _pct(part: int, base: int) -> float:
        return round(part * 100.0 / base, 1) if base else 0.0

    ordered = sorted(cycles)
    if ordered:
        n = len(ordered)
        median = (ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0)
        avg = sum(ordered) / n
        cycle_time = {
            "samples": n,
            "avg_seconds": round(avg, 2),
            "median_seconds": round(median, 2),
            "min_seconds": round(ordered[0], 2),
            "max_seconds": round(ordered[-1], 2),
            "excluded_missing": missing_cycle,
            "excluded_invalid": invalid_cycle,
        }
    else:
        cycle_time = {
            "samples": 0,
            "avg_seconds": None,
            "median_seconds": None,
            "min_seconds": None,
            "max_seconds": None,
            "excluded_missing": missing_cycle,
            "excluded_invalid": invalid_cycle,
        }

    return {
        "status": "ok",
        "plan_id": pid,
        "read_only": True,
        "tasks_total": len(tasks),
        "tasks_by_status": dict(sorted(status_counts.items())),
        "open_tasks": open_tasks,
        "missing": {
            "created_at": missing_created,
            "completed_at": missing_completed,
            "cycle": missing_cycle,
        },
        "cycle_time": cycle_time,
        "review": {
            "required": review_required,
            "with_result": review_with_result,
            "pending": review_pending,
            "coverage_pct": _pct(review_with_result, review_required),
            "waived": waived,
            "waived_pct": _pct(waived, review_required),
            "invalidated": invalidated,
            "invalidated_pct": _pct(invalidated, review_required),
        },
        "overdue_due": overdue_due,
        "verify": {
            "runs": verify_runs,
            "failed": verify_failed,
            "failure_rate_pct": _pct(verify_failed, verify_runs),
            "tasks_with_evidence": verify_tasks,
        },
    }


def stage_stats_tool(args: dict, **kwargs) -> str:
    """Tool-Wrapper: plan_admin(op=stage_stats) — read-only Stage-Aggregat (0.8.34)."""
    result = stage_stats()
    if result.get("status") == "error":
        return fmt_err(str(result.get("message") or "stage_stats fehlgeschlagen"),
                       title="⛔ stage_stats")
    return fmt_ok(result)


def stage_stats() -> dict:
    """Read-only Aggregat ueber alle Stage-States (C2, 0.8.34).

    Gate-Raten je Stufe, Top-Fail-Reasons, Verify-Dauern, Review-Waived-Quote aus den
    plan_follow-Plaenen, offene States (Deckel 20).
    """
    from ..plan_stage.state import list_states

    states = list_states(limit=None)
    status_counts: dict[str, int] = {}
    grade_counts: dict[str, int] = {}
    gate_counts: dict[str, dict[str, int]] = {}
    fail_reasons: dict[str, int] = {}
    durations: dict[str, list[float]] = {}
    open_states: list[dict] = []
    for state in states:
        status = str(state.get("status") or "?")
        status_counts[status] = status_counts.get(status, 0) + 1
        grade = str(state.get("grade") or "?")
        grade_counts[grade] = grade_counts.get(grade, 0) + 1
        for stage, gate in (state.get("gates") or {}).items():
            if not isinstance(gate, dict):
                continue
            counts = gate_counts.setdefault(stage, {"pass": 0, "fail": 0})
            gate_status = str(gate.get("status") or "offen")
            counts[gate_status] = counts.get(gate_status, 0) + 1
            if gate_status == "fail":
                raw = str(gate.get("reason") or "?").strip()
                key = raw.split(":", 1)[0].split("—", 1)[0].strip()[:60] or "?"
                fail_reasons[key] = fail_reasons.get(key, 0) + 1
            duration = gate.get("duration_s")
            if isinstance(duration, (int, float)) and duration > 0:
                durations.setdefault(stage, []).append(float(duration))
        if status in ("active", "pending"):
            open_states.append({
                "task_id": state.get("task_id"), "plan_id": state.get("plan_id"),
                "stage": state.get("stage"), "status": status,
                "updated_at": state.get("updated_at"),
            })
    gates: dict[str, dict] = {}
    for stage, counts in sorted(gate_counts.items()):
        runs = counts["pass"] + counts["fail"]
        gates[stage] = {
            "pass": counts["pass"], "fail": counts["fail"], "runs": runs,
            "fail_rate_pct": round(100.0 * counts["fail"] / runs, 1) if runs else 0.0,
        }
    duration_summary = {
        stage: {
            "n": len(values),
            "mean_s": round(sum(values) / len(values), 2),
            "max_s": round(max(values), 2),
        }
        for stage, values in sorted(durations.items())
    }
    # Review-Waived-Quote aus den plan_follow-Plaenen (Tasks mit review_profile != none)
    review = {"tasks_with_profile": 0, "passed": 0, "waived": 0, "invalidated": 0}
    try:
        from .base import resolve_plans_dir

        for plan_file in sorted(resolve_plans_dir().glob("*.json")):
            if plan_file.name == "plans_index.json":
                continue
            try:
                data = json.loads(plan_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for task in (data.get("tasks") or {}).values():
                if not isinstance(task, dict):
                    continue
                if str(task.get("review_profile") or "none") in ("none", ""):
                    continue
                review["tasks_with_profile"] += 1
                result = task.get("review_result")
                if isinstance(result, dict) and result.get("status") == "passed":
                    review["passed"] += 1
                if task.get("review_waived"):
                    review["waived"] += 1
                if task.get("review_invalidated"):
                    review["invalidated"] += 1
    except Exception:  # noqa: BLE001 — Plan-Quote ist Bonus, Aggregat steht
        pass
    review["waived_quote_pct"] = (
        round(100.0 * review["waived"] / review["tasks_with_profile"], 1)
        if review["tasks_with_profile"] else 0.0
    )
    return {
        "status": "ok",
        "states": {"total": len(states), "by_status": status_counts, "by_grade": grade_counts},
        "gates": gates,
        "fail_reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(fail_reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        ],
        "durations": duration_summary,
        "review_waived": review,
        "open_states": open_states[:20],
        "open_states_total": len(open_states),
    }


def plan_admin_stats_tool(args: dict, **kwargs) -> str:
    """Tool-Wrapper: plan_admin(op=stats, plan_id=...)."""
    result = plan_stats(plan_id=str(args.get("plan_id") or ""))
    if result.get("status") == "error":
        return fmt_err(str(result.get("message") or "stats fehlgeschlagen"),
                       title="⛔ stats")
    return fmt_ok(result)


def plan_admin_analyze_tool(args: dict, **kwargs) -> str:
    """Tool-Wrapper: plan_admin(op=analyze, plan_id=..., older_than_days=14)."""
    raw_days = args.get("older_than_days")
    days = 14 if raw_days in (None, "") else raw_days
    raw_cap = args.get("max_findings")
    cap = _ANALYZE_MAX_FINDINGS if raw_cap in (None, "") else raw_cap
    result = analyze_plan_consistency(
        plan_id=str(args.get("plan_id") or ""),
        older_than_days=days,
        max_findings=cap,
    )
    if result.get("status") == "error":
        return fmt_err(str(result.get("message") or "analyze fehlgeschlagen"),
                       title="⛔ analyze")
    return fmt_ok(result)


def plan_archive_stale_tool(args: dict, **kwargs) -> str:
    """Tool-Wrapper: plan_admin(op=archive_stale, older_than_days=14, dry_run=true, force=false)."""
    from ..plan_templates import _as_bool

    dry_run = _as_bool(args.get("dry_run"), default=True)
    force = _as_bool(args.get("force"), default=False)
    raw_days = args.get("older_than_days")
    days = 14 if raw_days in (None, "") else raw_days
    result = archive_stale_plans(older_than_days=days, dry_run=dry_run, force=force)
    if result.get("status") == "error":
        return fmt_err(str(result.get("message") or "archive_stale fehlgeschlagen"),
                       title="⛔ archive_stale")
    return fmt_ok(result)


def plan_abort_tool(args: dict, **kwargs) -> str:
    """Abort the active plan or a specific task."""
    task_id = args.get("task_id", "")
    result = plan_core.abort_plan(task_id)
    return fmt_ok(result)


def plan_delete_tool(args: dict, **kwargs) -> str:
    """Permanently delete a plan from disk."""
    plan_id = args.get("plan_id", "")
    if not plan_id:
        return fmt_err("plan_id is required.")
    result = plan_core.delete_plan(plan_id)
    return fmt_ok(result)


def plan_duedate_tool(args: dict, **kwargs) -> str:
    """Set or view the due date for a task.

    Parameters:
    - task_id (str, optional): Task ID. If empty, shows current task's due date.
    - due (str, optional): ISO-8601 date string (e.g. '2026-06-25'). Omit to view.
      Pass empty string to clear the due date.
    """
    task_id = args.get("task_id", "")
    due = args.get("due")

    if due is not None:
        # Set/clear due date
        if not task_id:
            # If no task_id specified, use current task
            current = plan_core.get_current_task()
            if not current:
                return fmt_err("No active task and no task_id provided.")
            task_id = current["task_id"]
        result = plan_core.set_task_due(task_id, due)
        return fmt_ok(result)
    else:
        info = plan_core.get_task_due_info(task_id)
        if not info:
            return fmt_info("No due date set.")
        return fmt_ok({"status": "ok", **info})


def plan_archive_tool(args: dict, **kwargs) -> str:
    """Move a plan to the archive directory."""
    plan_id = args.get("plan_id", "")
    if not plan_id:
        return fmt_err("plan_id is required.")
    result = plan_core.archive_plan(plan_id)
    return fmt_ok(result)


def plan_restore_tool(args: dict, **kwargs) -> str:
    """Restore a plan from the archive back to the plans directory."""
    plan_id = args.get("plan_id", "")
    if not plan_id:
        return fmt_err("plan_id is required.")
    result = plan_core.restore_plan(plan_id)
    return fmt_ok(result)
