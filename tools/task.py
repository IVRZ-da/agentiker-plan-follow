"""task.py — Task CRUD operations for plan_follow tools/ subpackage."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Optional

from .. import plan_core, plan_peer_review
from .._fmt import fmt_err, fmt_ok
from .base import (
    PlanConflictError,
    _get_active_plan,
    _get_cached_plan,
    _load_plan,
    _plan_disk_signature,
    _safe_plan_id,
    _save_plan,
    _update_plans_index,
    get_session_id,
    invalid_plan_id_message,
    logger,
    plan_for_write,
    reset_tool_metrics,
)
from .coordination import (
    _auto_lock_task_files,
    _auto_unlock_task_files,
    _save_plan_state_to_memory,
)
from .naming import plan_id_from_goal
from .review import _scope_fingerprint
from .state import STATE
from .status import _format_progress

# ─── Plan CRUD ────────────────────────────────────────────────────────────────


def _natural_group_key(gid) -> list:
    """Sortierschluessel, der g10 nach g2 einsortiert statt davor (R16-B12)."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(gid))]


def _default_review_profile() -> str:
    """Review-Profil fuer Tasks ohne explizite Angabe.

    Default ``none``: ein global erzwungenes Review wuerde jeden
    ``plan_complete`` blockieren. Opt-in per ``PLAN_FOLLOW_DEFAULT_REVIEW``
    (z. B. ``unit-test``) — der Default gehoert hierhin, nicht in
    ``is_review_passed`` (dort war er unerreichbar, Bughunt 2026-11-22, P1).
    """
    return os.environ.get("PLAN_FOLLOW_DEFAULT_REVIEW", "none").strip().lower() or "none"


def _utc_now_iso() -> str:
    """ISO-8601 UTC (Sekunden) fuer Task-Zeitstempel (A1, 0.8.11)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_plan(goal: str, tasks: list, repo: str = "", parallel_groups: Optional[dict] = None,
                repos: Optional[list[str]] = None, plan_id_override: str = "") -> Optional[str]:
    """Create a new plan and persist it. Returns plan_id (None bei leeren Tasks).

    Args:
        goal: The plan goal.
        tasks: List of task dicts with id, name, files, verify, depends_on.
        repo: Optional single git repo path (legacy, use repos instead).
        parallel_groups: Optional dict of groups.
        repos: Optional list of git repo paths for drift detection across
            multiple repositories.
        plan_id_override: Optional custom plan_id. If provided, used instead
            of auto-generated from goal.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    # Ein Plan ohne Tasks ist wertlos und war historisch der Ausloeser fuer
    # 2-Byte-"{}"-Dateien. _save_plan verweigert das mit ValueError (v0.5.32);
    # hier sauber und ohne Exception abfangen, damit Aufrufer (Tools, Tests)
    # ein definiertes None bekommen.
    if not tasks:
        logger.warning("create_plan: keine Tasks angegeben — Plan wird nicht erstellt (goal=%r)", goal)
        return None

    # Doppelte IDs wuerden sich beim Bau des tasks-dicts gegenseitig
    # ueberschreiben — ein Task verschwindet still. normalize_tasks macht sie
    # eindeutig; dieser Guard faengt alle Aufrufer, die es umgehen (MCP, direkt).
    # Bughunt 2026-11-22, P1-11.
    _ids = [str(t.get("id", "")) for t in tasks if isinstance(t, dict)]
    if len(_ids) != len(set(_ids)):
        dupes = sorted({i for i in _ids if _ids.count(i) > 1})
        raise ValueError(
            f"create_plan: doppelte Task-IDs {dupes} — ohne eindeutige IDs geht ein "
            f"Task verloren. IDs korrigieren (normalize_tasks vergibt '-2'-Suffixe)."
        )

    # Abhaengigkeitszyklus = unvollendbarer Plan. Bis 0.5.41 wurde er
    # persistiert und der Agent lief in eine Sackgasse (Bughunt P2/B-19).
    _id_set = set(_ids)
    _deps = {
        str(t.get("id", "")): [str(d) for d in (t.get("depends_on") or []) if str(d) in _id_set]
        for t in tasks if isinstance(t, dict)
    }
    _degree = {tid: len(deps) for tid, deps in _deps.items()}
    _queue = [tid for tid, deg in _degree.items() if deg == 0]
    _seen = 0
    while _queue:
        node = _queue.pop()
        _seen += 1
        for tid, deps in _deps.items():
            if node in deps:
                _degree[tid] -= 1
                if _degree[tid] == 0:
                    _queue.append(tid)
    if _seen != len(_deps):
        cycle = sorted(tid for tid, deg in _degree.items() if deg > 0)
        raise ValueError(
            f"create_plan: Abhaengigkeitszyklus zwischen {cycle} — dieser Plan kann nie "
            f"fertig werden. depends_on aufloesen und erneut anlegen."
        )
    # Zeitstempel immer UTC-aware speichern (v0.5.32): vorher war 'created' naiv
    # (lokal interpretierbar), waehrend plans_index['last_updated'] UTC-aware war
    # -> Vergleiche/Sortierung lagen 1-2h daneben bzw. warfen TypeError.
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if plan_id_override:
        # Bughunt 2026-12-02 (R13-20): ein Override mit Pfadanteil landete im
        # mkstemp-Prefix und liess eine rohe FileNotFoundError aus dem Tool fliegen.
        if not _safe_plan_id(plan_id_override):
            raise ValueError(invalid_plan_id_message(plan_id_override))
        plan_id = plan_id_override
    else:
        plan_id = plan_id_from_goal(now[:10], goal)
        # Gleicher Tag + gleiches Ziel ergab denselben plan_id und ueberschrieb
        # den laufenden Plan still — Tasks sprangen auf in_progress zurueck
        # (Bughunt R14, P2). Nicht-destruktiv: Suffix -2, -3, ...
        if _load_plan(plan_id) is not None:
            base = plan_id
            n = 2
            while _load_plan(plan_id) is not None:
                plan_id = f"{base}-{n}"
                n += 1

    tasks_dict = {}
    for t in tasks:
        # files/verify verbatim zu speichern war die Ursache von R16-B2: ein
        # String-files wurde spaeter zeichenweise an `git add` gegeben und das
        # "." in "src/a.py" staged den ganzen Worktree (inkl. .env). Dieselbe
        # Normalisierung wie update_task (_as_str_list), plus subtasks.
        files_val = _as_str_list(t.get("files", []))
        globs_val = _as_str_list(t.get("globs", []))
        verify_val = t.get("verify", "")
        if not isinstance(verify_val, str):
            verify_val = "" if verify_val is None else str(verify_val)
        entry = {
            "id": t["id"],  # preserve for peer review identification
            "status": "pending",
            "name": t.get("name", ""),
            "files": files_val if files_val is not None else [],
            "globs": globs_val if globs_val is not None else [],
            "verify": verify_val,
            "review_profile": t.get("review_profile") or _default_review_profile(),
            "review_result": None,
            "depends_on": t.get("depends_on", []),
            # kind: review muss auf die Platte, sonst greift die Review-Ausnahme
            # nach einem Reload nicht mehr (is_review_task liest das Feld).
            "kind": t.get("kind", ""),
            # A1 (0.8.11): optionale Zeitstempel; Altdaten ohne Felder bleiben gueltig.
            "created_at": created,
        }
        # Stage-Opt-out per Flag (docs/STAGE_BRIDGE.md): nur die explizite
        # Verneinung wird persistiert; fehlt das Feld, ist Stage fuer Code-Tasks an.
        if t.get("stage") is False:
            entry["stage"] = False
        # Frist direkt bei plan_create (0.7.1): "due" wurde hier bisher still
        # verworfen; normalize_due_date loest relative Angaben auf und prueft ISO.
        due_raw = t.get("due")
        if due_raw:
            from .plan_mgmt import normalize_due_date

            due_norm = normalize_due_date(str(due_raw))
            if due_norm is None:
                raise ValueError(
                    f"Task {t['id']}: ungueltiges due {due_raw!r} — erwartet ISO-8601 "
                    "(2026-06-25) oder relativ (+2d, +1w, morgen)."
                )
            entry["due"] = due_norm
        # subtasks wurden hier bis 0.5.48 stillschweigend verworfen: der Task war
        # danach kein Compound mehr und expand_task scheiterte am fehlenden
        # Flag (Bughunt 2026-12-02, R13-06).
        if t.get("subtasks"):
            subs = []
            for st in t["subtasks"]:
                if not isinstance(st, dict):
                    continue
                st = dict(st)
                # Nur normalisieren, wenn der Subtask files ueberhaupt nennt —
                # sonst wuerde jeder Subtask ein neues Feld bekommen (R13-Welle5-
                # Vertrag: uebergebene Dicts bleiben strukturgleich).
                if "files" in st:
                    sub_files = _as_str_list(st.get("files", []))
                    st["files"] = sub_files if sub_files is not None else []
                subs.append(st)
            entry["subtasks"] = subs
            entry["subtasks_expanded"] = False
        tasks_dict[t["id"]] = entry

    plan = {
        "plan_id": plan_id,
        "goal": goal,
        "created": created,
        "plan_version": "1",
        "repo": repo,
        "current_task": None,
        "tasks": tasks_dict,
    }

    if repos:
        plan["repos"] = repos

    # Parallel groups
    if parallel_groups:
        # Auto-create missing tasks referenced in parallel_groups
        all_group_ids: set[str] = set()
        for g in parallel_groups.values():
            all_group_ids.update(g.get("tasks", []))
        for tid in all_group_ids:
            if tid not in tasks_dict:
                tasks_dict[tid] = {
                    "id": tid,
                    "status": "pending",
                    "name": tid,
                    "files": [],
                    "verify": "",
                    "review_profile": _default_review_profile(),
                    "review_result": None,
                    "depends_on": [],
                    "created_at": created,
                }

        plan["parallel_groups"] = {}
        # Natuerliche Sortierung: alphabetisch stand g10 vor g2 und die
        # Ausfuehrungsreihenfolge aenderte sich still (Bughunt R16-B12).
        ordered = sorted(parallel_groups.keys(), key=_natural_group_key)
        for gid in ordered:
            g = parallel_groups[gid]
            plan["parallel_groups"][gid] = {
                "tasks": g.get("tasks", []),
                # Aktivierung uebernimmt _advance_parallel_group direkt darunter.
                # Setzte die erste Gruppe hier schon "in_progress", uebersprang
                # die Aktivierung das Setzen der Task-Status — die Tasks der
                # ersten Gruppe galten nie als laufend (R16-B3/B4).
                "status": "pending",
            }
        # Erste Gruppe mit offener Arbeit aktivieren. Eine leere erste Gruppe
        # liess den Plan bis 0.5.62 ohne current_task zurueck, und kein Tool
        # setzte ihn wieder (Bughunt R16-B3) — dieselbe Routine wie nach einem
        # Task-Abschluss ueberspringt leere Gruppen.
        plan["current_task"] = None
        _advance_parallel_group(plan, "", plan["parallel_groups"])
    else:
        # Linear mode: first task without dependencies becomes current
        for tid, tdef in tasks_dict.items():
            if not tdef["depends_on"]:
                plan["current_task"] = tid
                tdef["status"] = "in_progress"
                tdef["started_at"] = created
                tdef["updated_at"] = created
                break

    reset_tool_metrics()
    _save_plan(plan)

    # Session-Register: der haeufigste Entstehungsweg eines Plans muss ihn fuer
    # die Reload-Recovery merken. Bis 0.5.61 schrieben nur set_active_plan und
    # plan_for_write — ein frisch angelegter Plan war nach einem Reload weg,
    # sobald eine parallele Session den Index-Anker hielt (Bughunt R16-A2).
    try:
        from .session_register import remember_plan

        remember_plan(plan_id)
    except Exception:  # noqa: BLE001 — Register darf plan_create nie verhindern
        logger.debug("session register (create_plan) fehlgeschlagen", exc_info=True)

    # Cross-Session: Session registrieren
    try:
        from ..coord_state import register_session  # noqa: F811 — tools/ liegt eine Ebene tiefer

        register_session(
            get_session_id(),
            plan_id=plan_id,
            goal=goal[:80],
            cwd=os.getcwd(),
        )
    except Exception as exc:
        # Nicht still verschlucken: ohne Registrierung ist die Besitzpruefung der
        # Banner-Recovery wirkungslos (Bughunt 2026-11-22, P1).
        logger.warning("Session-Registrierung fehlgeschlagen: %s", exc)

    # fts5-Memory: Plan-Zustand fuer sessionuebergreifende Recovery spiegeln
    _save_plan_state_to_memory(plan_id, "active", "active")

    return plan_id


def get_current_task() -> Optional[dict]:
    """Return the current task dict, or None if no active plan.

    Uses full recovery chain (cache → disk → fts5-Memory).
    For session-local check, use get_current_task_cached().
    """
    plan = _get_active_plan()
    return _task_from_plan(plan)


def get_current_task_cached() -> Optional[dict]:
    """Return current task from in-memory cache ONLY.

    No disk or fts5-Memory recovery — prevents plan leaks across sessions.
    """
    plan = _get_cached_plan()
    return _task_from_plan(plan)


def get_current_task_fresh(session_id: str = "") -> Optional[dict]:
    """Return current task with Disk-Freshness UND Session-Besitzpruefung.

    Das ist der einzige Einstieg fuer den Banner:

    1. Der Plan wird gegen die Platte revalidiert (Signatur). Externe
       Aenderungen (execute_code, zweiter Prozess, Handedit) sind damit sofort
       sichtbar — vorher meldete der Banner stundenlang einen alten Task.
    2. Der Banner zeigt nur den Plan, den DIESE Session besitzt
       (``coord_state`` session -> plan_id). Sonst wuerde ein Gateway-Prozess
       mit einer STATE den Plan von Session A in Session B anzeigen.
    3. KEINE Disk-Adoption: ein Lesezugriff darf keinen fremden Plan uebernehmen.
       Adoption passiert ausschliesslich in ``_try_session_recovery``.

    Ohne ``session_id`` (Altaufrufe, Skripte) entfaellt die Besitzpruefung.
    """
    plan = _get_active_plan(recover=False)
    if not plan:
        return None

    if session_id:
        owner = ""
        try:
            from ..coord_state import get_session

            owner = (get_session(session_id) or {}).get("plan_id") or ""
        except Exception:  # Koordinations-State ist optional
            owner = ""
        if owner != plan.get("plan_id"):
            return None

    return _task_from_plan(plan)


def _task_from_plan(plan: Optional[dict]) -> Optional[dict]:
    """Extract current task dict from a plan, or None."""
    if not plan or not plan.get("current_task"):
        return None
    tid = plan["current_task"]
    task = plan["tasks"].get(tid)
    if not task:
        return None
    return {
        # Altbestaende (v.a. aus plan_decompose) fuehren nicht alle Felder: ein
        # harter Zugriff liess plan_current/plan_complete mit KeyError sterben
        # (Bughunt R14, P2).
        "plan_id": plan.get("plan_id", ""),
        "goal": plan.get("goal", ""),
        "task_id": tid,
        "name": task.get("name", tid),
        "status": task.get("status", "pending"),
        "files": task.get("files") or [],
        "verify": task.get("verify") or "",
        "review_profile": task.get("review_profile", "none"),
        "review_result": task.get("review_result"),
        "depends_on": task.get("depends_on") or [],
        "progress": _format_progress(plan),
    }


def get_current_tasks() -> list[dict]:
    """Return ALL current tasks (supports parallel groups).

    In linear mode (no parallel_groups), returns a list with one task.
    In group mode, returns all tasks in the active group that are
    still in_progress or pending.

    Uses full recovery chain (cache → disk → fts5-Memory).
    For session-local check, use get_current_tasks_cached().
    """
    plan = _get_active_plan()
    return _tasks_from_plan(plan)


def get_current_tasks_cached() -> list[dict]:
    """Return ALL current tasks from in-memory cache ONLY.

    No disk or Honcho recovery.
    """
    plan = _get_cached_plan()
    return _tasks_from_plan(plan)


def _tasks_from_plan(plan: Optional[dict]) -> list[dict]:
    """Extract current tasks list from a plan."""
    if not plan or not plan.get("current_task"):
        return []

    groups = plan.get("parallel_groups")
    if groups:
        for gid, group in groups.items():
            if group["status"] == "in_progress":
                result = []
                for tid in group["tasks"]:
                    t = plan["tasks"].get(tid)
                    if t and t["status"] in ("in_progress", "pending"):
                        result.append(_format_task(tid, t, plan))
                return result
        return []

    # Linear mode: return single current task
    t = get_current_task()
    return [t] if t else []


def _format_task(tid: str, task: dict, plan: dict) -> dict:
    """Format a task dict for API responses."""
    return {
        # Altbestaende (v.a. aus plan_decompose) fuehren nicht alle Felder: ein
        # harter Zugriff liess plan_current/plan_complete mit KeyError sterben
        # (Bughunt R14, P2).
        "plan_id": plan.get("plan_id", ""),
        "goal": plan.get("goal", ""),
        "task_id": tid,
        "name": task.get("name", tid),
        "status": task.get("status", "pending"),
        "files": task.get("files") or [],
        "verify": task.get("verify") or "",
        "review_profile": task.get("review_profile", "none"),
        "review_result": task.get("review_result"),
        "depends_on": task.get("depends_on") or [],
        "progress": _format_progress(plan),
    }


def complete_task(task_id: str, review_waiver: Optional[dict] = None) -> dict:
    """Mark a task as completed, advance to next. Returns result dict.

    Supports parallel groups: when all tasks in a group are completed,
    the next group is activated (all tasks set to in_progress).
    In linear mode, advances to the next task with satisfied dependencies.

    ``review_waiver`` wird bei ``plan_complete(skip_review=true)`` auf einem
    review-pflichtigen Task mitgeschrieben (``review_waived``), damit ein
    stiller Gate-Bypass spaeter von "nie geprueft" unterscheidbar ist (0.8.8).
    """
    # Frisch von der Platte: mutieren nie auf einem veralteten Objekt
    plan = plan_for_write()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    if plan.get("current_task") != task_id:
        return {"status": "error", "message": f"Task '{task_id}' is not the current task."}

    # Ein Abbruch ist eine Entscheidung, kein Zwischenschritt: bis 0.5.55 liess
    # sich ein abgebrochener Task einfach "fertig" klicken, sobald er wieder
    # current war (Bughunt R15-B4).
    if task.get("status") == "aborted":
        return {
            "status": "error",
            "message": f"Task '{task_id}' ist abgebrochen und kann nicht abgeschlossen "
                       "werden. Setze ihn zuerst per plan_update(status='pending') "
                       "zurueck, wenn er wieder offen sein soll.",
        }

    # Mark as completed
    task["status"] = "completed"
    ts_completed = _utc_now_iso()
    task["completed_at"] = ts_completed
    task["updated_at"] = ts_completed
    if review_waiver:
        task["review_waived"] = dict(review_waiver)
        task.pop("review_invalidated", None)
    _save_plan_state_to_memory(plan["plan_id"], task_id, "completed")
    # Release locks for completed task
    _auto_unlock_task_files(task)

    # Handle parallel groups
    groups = plan.get("parallel_groups")
    if groups:
        _advance_parallel_group(plan, task_id, groups)
    else:
        # Linear mode: find next pending task with completed dependencies
        _advance_linear(plan)

    bind = _stage_bind_for_plan("")
    _save_plan(plan)

    # Ein Mutationspfad (0.6.9): Stage-State des abgeschlossenen Tasks syncen.
    # ensure=False: ein bereits vollstaendiger Task darf keinen neuen pending-State
    # bekommen. Die Aktivierung des Folge-Tasks bleibt beim Handler — sie darf erst
    # NACH dem Auto-Commit laufen (base_head des Folge-Tasks).
    _after_task_mutation(plan, task, plan_id=str(plan.get("plan_id") or ""),
                         activate=False, bind=bind, ensure=False)

    # Cross-Session: Session-Update bei Task-Abschluss
    try:
        from ..coord_state import update_session  # noqa: F811 — tools/ liegt eine Ebene tiefer

        update_session(get_session_id(), plan_id=plan["plan_id"])
    except Exception as exc:
        logger.warning("Session-Update fehlgeschlagen: %s", exc)

    result = {
        "status": "stalled" if plan.get("status") == "stalled" else "completed",
        "task_id": task_id,
        "next_task": plan.get("current_task"),
    }
    if plan.get("status") == "stalled":
        result["message"] = (
            "Task abgeschlossen, aber kein freigebbarer Nachfolger — "
            + str(plan.get("stall_reason") or "")
        )
    if review_waiver:
        result["review_waived"] = dict(review_waiver)
    return result


def _open_task_ids(plan: dict) -> list[str]:
    """Offene Arbeit — eine Definition fuer Stall-Erkennung und Uebersicht.

    ``blocked`` zaehlt offen (sonst meldete ein Plan mit blockiertem Task
    faelschlich "done"), ein expandierter Compound-Container zaehlt NICHT:
    seine Subtasks tragen den Fortschritt. Bis 0.5.62 stand der Container in
    der offenen Menge und der Plan meldete nach dem letzten Subtask dauerhaft
    ``stalled`` mit Selbstbezug (Bughunt R16-B5).
    """
    offen = []
    for tid, tdef in plan["tasks"].items():
        if tdef.get("status") not in ("pending", "in_progress", "blocked"):
            continue
        if tdef.get("subtasks_expanded") and tdef.get("subtasks"):
            continue
        offen.append(tid)
    return offen


def _group_open_tids(plan: dict, group: dict) -> list[str]:
    """Offene Tasks einer Gruppe (pending/in_progress/blocked)."""
    return [
        tid for tid in group.get("tasks", [])
        if plan["tasks"].get(tid, {}).get("status") in ("pending", "in_progress", "blocked")
    ]


def _activate_group(plan: dict, group: dict) -> Optional[str]:
    """Gruppe aktivieren und den ersten offenen Task zurueckgeben.

    Nur ``pending`` wird auf ``in_progress`` gesetzt: bis 0.5.62 bekam JEDER
    Task der Gruppe den Status, ein zuvor abgebrochener wurde damit
    wiederbelebt (R15-B4 umgangen) und ein erledigter doppelt abgeschlossen
    (Bughunt R16-B4).
    """
    group["status"] = "in_progress"
    reset_tool_metrics()
    for tid in group.get("tasks", []):
        t = plan["tasks"].get(tid)
        if t and t.get("status") == "pending":
            t["status"] = "in_progress"
            ts = _utc_now_iso()
            t.setdefault("started_at", ts)
            t["updated_at"] = ts
            _save_plan_state_to_memory(plan["plan_id"], tid, "in_progress")
            _auto_lock_task_files(t)
    return _find_next_in_group(plan, group)


def _mark_plan_completed(plan: dict) -> None:
    """Plan als abgeschlossen markieren, sobald keine offene Arbeit mehr da ist.

    Befund 2026-12-22: 417 von 442 aktiven Plaenen hatten alle Tasks erledigt,
    aber ``status`` blieb leer (nur ``stalled`` wurde je gesetzt) — fertige und
    laufende Plaene waren in plan_list nicht unterscheidbar. ``completed``
    ersetzt zugleich einen frueheren Stall (sonst meldete die letzte Task
    "Fehlgeschlagen status: stalled", Bughunt R16-B6).
    """
    plan["status"] = "completed"
    plan.pop("stall_reason", None)
    plan.setdefault("completed_at", datetime.now(timezone.utc).isoformat())


def _advance_parallel_group(plan: dict, task_id: str, groups: dict) -> None:
    """Advance to next group when all tasks in current group are done."""
    current_group_id = None
    for gid, group in groups.items():
        # .get(): ein von Hand gesetztes parallel_groups ohne status liess die
        # Hot-Path-Tools mit KeyError sterben (Bughunt R15-B2).
        if group.get("status") == "in_progress":
            current_group_id = gid
            break

    if current_group_id:
        current_group = groups[current_group_id]

        # Check if ALL tasks in current group are completed
        all_done = all(
            plan["tasks"].get(tid, {}).get("status") == "completed"
            for tid in current_group.get("tasks", [])
        )

        if not all_done:
            # Keep current group, set current_task to next incomplete task
            next_task = _find_next_in_group(plan, current_group)
            if next_task:
                plan["current_task"] = next_task
                return
            # Kein offener Task mehr (nur abgebrochene): Gruppe schliessen, aber
            # nicht als "completed" ausgeben (Bughunt R15-B4).
            current_group["status"] = "aborted"
        else:
            # Current group is fully done → mark as completed
            current_group["status"] = "completed"

    # Naechste Gruppe mit offener Arbeit suchen. Gruppen ohne offene Tasks
    # (leer oder nur erledigt/abgebrochen) werden dabei geschlossen und
    # uebersprungen — eine leere erste Gruppe liess den Plan bis 0.5.62 mit
    # current_task=None und ohne Stallsignal zurueck (Bughunt R16-B3/B4).
    ids = list(groups)
    start = ids.index(current_group_id) + 1 if current_group_id in ids else 0
    for gid in ids[start:]:
        group = groups[gid]
        if group.get("status") in ("completed", "aborted"):
            continue
        if not _group_open_tids(plan, group):
            group["status"] = "completed" if all(
                plan["tasks"].get(tid, {}).get("status") == "completed"
                for tid in group.get("tasks", [])
            ) else "aborted"
            continue
        plan["current_task"] = _activate_group(plan, group)
        return

    plan["current_task"] = None
    if _open_task_ids(plan):
        # Offene Arbeit, die in keiner Gruppe steht (Task ohne Gruppenzuordnung):
        # nicht still "done" melden, sondern linear weiterziehen (R16-B3).
        _advance_linear(plan)
        return
    _mark_plan_completed(plan)
    _save_plan_state_to_memory(plan["plan_id"], "active", "done")


def _find_next_in_group(plan: dict, group: dict) -> Optional[str]:
    """Find the next open task in a group (for progress within group).

    Nur ``pending``/``in_progress`` gelten als offen: bis 0.5.55 wurde auch
    ``aborted`` geliefert, der Task wurde wieder current und liess sich
    abschliessen (Bughunt R15-B4).
    """
    for tid in group.get("tasks", []):
        t = plan["tasks"].get(tid)
        if t and t.get("status") in ("pending", "in_progress"):
            return tid
    return None


def _advance_linear(plan: dict) -> None:
    """Find next task in linear mode (first pending with satisfied deps)."""
    next_task = None
    for tid, tdef in plan["tasks"].items():
        # in_progress zaehlt wie pending: ein schon laufender (z.B. parallel
        # aktivierter) Task war sonst unsichtbar und der Plan meldete "kein
        # Task", obwohl Arbeit offen ist (Bughunt R15-C3).
        if tdef.get("status") not in ("pending", "in_progress"):
            continue
        # Ein expandierter Compound ist ein Container, kein Arbeitsschritt —
        # seine Subtasks tragen den Fortschritt (Bughunt R15-C1).
        if tdef.get("subtasks_expanded"):
            continue
        deps = tdef.get("depends_on", [])
        if all(plan["tasks"].get(d, {}).get("status") == "completed" for d in deps):
            next_task = tid
            break

    if next_task:
        reset_tool_metrics()
        plan["current_task"] = next_task
        plan["tasks"][next_task]["status"] = "in_progress"
        ts_started = _utc_now_iso()
        plan["tasks"][next_task].setdefault("started_at", ts_started)
        plan["tasks"][next_task]["updated_at"] = ts_started
        _save_plan_state_to_memory(plan["plan_id"], next_task, "in_progress")
        _auto_lock_task_files(plan["tasks"][next_task])
    else:
        # Offene Tasks ohne freigebbaren Nachfolger: dangling depends_on ist
        # erreichbar (plan_update validiert erst seit R15), deshalb NICHT still
        # "done" melden — der Plan lief sonst ins Leere und plan_current sagte
        # "No active plan" mitten in offener Arbeit (Bughunt R15-B5).
        open_tasks = _open_task_ids(plan)
        plan["current_task"] = None
        if open_tasks:
            blockers = sorted({
                dep
                for tid in open_tasks
                for dep in (plan["tasks"].get(tid, {}).get("depends_on") or [])
                if plan["tasks"].get(dep, {}).get("status") != "completed"
            })
            plan["status"] = "stalled"
            plan["stall_reason"] = (
                f"offene Tasks: {', '.join(open_tasks)}; "
                f"unerfüllbare depends_on: {', '.join(blockers) or 'keine (Zyklus?)'}"
            )
            _save_plan_state_to_memory(plan["plan_id"], "active", "stalled")
        else:
            # Ein frueherer Stall darf den Abschluss nicht ueberleben: sonst meldet
            # die letzte fertige Task "Fehlgeschlagen status: stalled", und
            # auto_commit/Drift/TTS (Gating auf status == "completed") fallen aus
            # (Bughunt R16-B6).
            _mark_plan_completed(plan)
            _save_plan_state_to_memory(plan["plan_id"], "active", "done")


def _as_str_list(value) -> list[str] | None:
    """Normalisiert ein Datei-/Dependency-Feld auf eine Liste von Strings.

    ``"src/main.py"`` → ``["src/main.py"]`` (nicht die Zeichen).
    Unbekannte Typen ergeben ``None`` — der Aufrufer laesst das Feld dann
    unangetastet, statt eine kaputte Struktur zu schreiben (Bughunt R15-B8).
    """
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return None


_VALID_GROUP_STATUS = ("pending", "in_progress", "completed", "aborted")
# Status, die per plan_update gesetzt werden duerfen. 'completed'
# fehlt bewusst: das laeuft ueber plan_complete mit Review-Gate und Verify.
_SETTABLE_STATUSES = ("pending", "in_progress", "aborted", "blocked")
# Keys, die den Plan betreffen und ohne task_id auskommen (0.6.7): parallel_groups
# ist keine Task-Eigenschaft. Jeder andere Key braucht eine existierende task_id.
_PLAN_LEVEL_UPDATE_KEYS = ("parallel_groups",)


def _validate_changes(changes: dict, plan: dict | None = None) -> list[str]:
    """Meldet Fehler in ``plan_update``-changes im Klartext.

    Deckt Typfehler (R15-B8) und kaputte ``parallel_groups`` ab (R15-B2): ein
    von Hand gesetztes Gruppen-Dict ohne ``status`` liess plan_current,
    plan_complete und plan_verify mit KeyError 'status' sterben.
    """
    problems: list[str] = []
    for key in ("files", "depends_on", "globs"):
        if key in changes and not isinstance(changes[key], (str, list, tuple)):
            problems.append(
                f"'{key}' muss Liste oder String sein, ist {type(changes[key]).__name__}"
            )
    for key in ("verify", "name", "kind"):
        if key in changes and not isinstance(changes[key], str):
            problems.append(
                f"'{key}' muss String sein, ist {type(changes[key]).__name__}"
            )
    if "stage" in changes and not isinstance(changes["stage"], bool):
        problems.append(
            f"'stage' muss Boolean sein, ist {type(changes['stage']).__name__}"
        )
    if "review_profile" in changes:
        rp = changes["review_profile"]
        if not isinstance(rp, str):
            problems.append(
                f"'review_profile' muss String sein, ist {type(rp).__name__}"
            )
        else:
            try:
                from ..review_profiles import PROFILE_NAMES

                known = set(PROFILE_NAMES or [])
            except Exception:  # pragma: no cover - Registry nicht verfuegbar
                known = set()
            if known and rp not in known:
                # Ein unbekanntes Profil liess Gate und Review unterschiedlich
                # antworten ('skipped' vs. blockiert, Bughunt R15-B9).
                problems.append(
                    f"unbekanntes review_profile {rp!r} (erlaubt: {', '.join(sorted(known))})"
                )
    if "depends_on" in changes:
        deps = _as_str_list(changes["depends_on"]) or []
        task_ids = set((plan or {}).get("tasks", {}) or {})
        if task_ids:
            missing = [d for d in deps if d not in task_ids]
            if missing:
                problems.append(
                    "unbekannte depends_on-IDs: " + ", ".join(missing)
                    + " (dangling dependencies blockieren den Plan)"
                )
    if "status" in changes:
        st = changes["status"]
        if not isinstance(st, str) or st not in _SETTABLE_STATUSES:
            problems.append(
                f"'status' muss einer von {', '.join(_SETTABLE_STATUSES)} sein, "
                f"ist {st!r} (Abschluss laeuft ueber plan_complete)"
            )
    if "parallel_groups" in changes:
        groups = changes["parallel_groups"]
        if not isinstance(groups, dict):
            problems.append(
                f"'parallel_groups' muss ein dict sein, ist {type(groups).__name__}"
            )
        else:
            task_ids = set((plan or {}).get("tasks", {}) or {})
            for gid, group in groups.items():
                if not isinstance(group, dict):
                    problems.append(f"parallel_group '{gid}' muss ein dict sein")
                    continue
                tasks = group.get("tasks")
                if not isinstance(tasks, list) or not all(isinstance(t, str) for t in tasks):
                    problems.append(
                        f"parallel_group '{gid}': 'tasks' muss eine Liste von Task-IDs sein"
                    )
                elif task_ids:
                    missing = [t for t in tasks if t not in task_ids]
                    if missing:
                        problems.append(
                            f"parallel_group '{gid}': unbekannte Task-IDs {', '.join(missing)}"
                        )
                status = group.get("status")
                if status is not None and status not in _VALID_GROUP_STATUS:
                    problems.append(
                        f"parallel_group '{gid}': status '{status}' ungültig "
                        f"(erlaubt: {', '.join(_VALID_GROUP_STATUS)})"
                    )
    return problems


def _after_task_mutation(plan: dict, task: dict | None,
                         plan_id: str = "", activate: bool = True,
                         bind: bool | None = None, ensure: bool = True,
                         extra_tasks=()) -> list[str]:
    """Zentrale Nebenwirkung nach jeder Task-Mutation (0.6.9): Stage-Bruecke.

    Sichert fuer die geaenderten Tasks den Stage-State (``ensure``) und zieht
    Aenderungen monoton nach (sync); mit ``activate`` zusaetzlich Aktivierung +
    Session-Bindung (bisheriges plan_update-Verhalten, 0.6.2). Best-effort: liefert
    Warnungen, wirft nie. ``extra_tasks`` sind mit-mutierte Tasks (z. B. die von
    plan_decompose promoteten Sub-Tasks), ``ensure=False`` legt keinen State an
    (kuerzliche vollstaendige Tasks, die plan_complete gerade abgeschlossen hat).

    ``bind`` muss VOR ``_save_plan`` bestimmt werden (danach haelt der Writer den Plan
    faelschlich fuer den aktiven). Ohne Angabe wird hier bestimmt.
    """
    pid = str(plan_id or (plan or {}).get("plan_id") or "") or None
    repo = str((plan or {}).get("repo") or "")
    if bind is None:
        bind = _stage_bind_for_plan(str(plan_id or ""))
    warnings: list[str] = []
    tasks = ([task] if isinstance(task, dict) else []) + [
        t for t in (extra_tasks or []) if isinstance(t, dict)
    ]
    if tasks:
        stage_bridge = None
        try:
            from .. import plan_stage_bridge as stage_bridge
        except Exception as exc:  # noqa: BLE001 — Import-Fehler kippt die Mutation nicht
            logger.warning("stage_bridge: Import: %s", exc)
            warnings.append(f"stage: {type(exc).__name__}: {exc}")
        if stage_bridge is not None:
            for t in tasks:
                try:
                    if ensure:
                        stage_bridge.ensure_stage_state(pid, t, repo=repo)
                    stage_bridge.sync_stage_state(pid, t, repo=repo, sync_active=bind)
                except Exception as exc:  # noqa: BLE001 — ein Task-Fehler stoppt die anderen nicht
                    logger.warning("stage_bridge: Task %r: %s", t.get("id"), exc)
                    warnings.append(f"stage: Task {t.get('id')!r}: {type(exc).__name__}: {exc}")
    if activate:
        warnings.extend(_stage_activate_and_bind(pid, repo, bind=bind))
    return warnings


def _apply_task_changes(task_id: str, task: dict, changes: dict, plan: dict) -> bool:
    """Task-Felder aus ``changes`` anwenden (Teil des Mutationspfads, 0.6.9)."""
    updated = False
    scope_before = (
        task.get("review_result", {}).get("scope")
        if isinstance(task.get("review_result"), dict)
        else None
    )
    # Typen normalisieren: files/depends_on als String wurden bis 0.5.55
    # zeichenweise gespeichert (auto_commit iterierte dann ueber "src/main.py"
    # und staggte den ganzen Worktree — Bughunt R15-B8).
    for key in ("files", "depends_on", "globs"):
        if key in changes:
            norm = _as_str_list(changes[key])
            if norm is not None and task.get(key) != norm:
                task[key] = norm
                updated = True
    for key in ("verify", "name", "review_profile", "kind"):
        if key in changes:
            val = changes[key]
            if isinstance(val, str) and task.get(key) != val:
                task[key] = val
                updated = True
    # Stage-Opt-out per Flag: False wird persistiert, True entfernt das Flag
    # (zurueck zur Default-Regel code/OFF_KINDS). True ist auch ohne Flag ein
    # gueltiger No-op-Wunsch (kein "no changes applied").
    if "stage" in changes and isinstance(changes["stage"], bool):
        if changes["stage"]:
            if "stage" in task:
                task.pop("stage", None)
                updated = True
        elif task.get("stage") is not False:
            task["stage"] = False
            updated = True

    # Aendert sich der gepruefte Umfang, ist ein vorhandenes Review-Ergebnis
    # wertlos: es deckt den neuen Stand nicht ab (Bughunt R15-B17). Ein neuer
    # Scope-Fingerprint wird nur beim Speichern eines Reviews gesetzt.
    if scope_before is not None and _scope_fingerprint(task) != scope_before:
        task.pop("review_result", None)
        task["review_invalidated"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": "scope_changed",
        }
        updated = True

    # Status: bisher gar nicht unterstuetzt — plan_update(in_progress/pending/
    # cancelled) war ein stiller No-op (Bughunt R15-C5). 'completed' bleibt dem
    # Gate-Pfad (plan_complete) vorbehalten.
    if "status" in changes:
        val = changes["status"]
        if isinstance(val, str) and val in _SETTABLE_STATUSES and task.get("status") != val:
            task["status"] = val
            updated = True
            if val == "in_progress" and not task.get("started_at"):
                task["started_at"] = _utc_now_iso()
            # Abbrechen des current Task muss weiterziehen: sonst bleibt der
            # Plan auf einem abgebrochenen Task stehen, plan_complete meldet
            # "No active plan" und der Rest ist unerreichbar — der R13-22-
            # Deadlock, hier ueber plan_update erneut erreichbar
            # (Bughunt R16-B7). abort_plan machte das schon richtig.
            if val == "aborted" and plan.get("current_task") == task_id:
                plan["current_task"] = None
                groups = plan.get("parallel_groups")
                if groups:
                    _advance_parallel_group(plan, task_id, groups)
                else:
                    _advance_linear(plan)
    return updated


def _apply_parallel_groups(plan: dict, groups) -> bool:
    """Planweite ``parallel_groups`` setzen (Teil des Mutationspfads, 0.6.9)."""
    if not isinstance(groups, dict):
        return False
    normalized_groups = {}
    for gid, group in groups.items():
        if not isinstance(group, dict):
            continue
        entry = dict(group)
        entry.setdefault("status", "pending")
        if not isinstance(entry.get("tasks"), list):
            entry["tasks"] = []
        normalized_groups[gid] = entry
    if plan.get("parallel_groups") == normalized_groups:
        return False  # wertgleich: kein Save/Sync (idempotent, 0.6.9)
    plan["parallel_groups"] = normalized_groups
    # Ersetzte Gruppen duerfen offene Arbeit nicht ohne current_task
    # lassen: ohne laufende Gruppe aktiviert dieselbe Routine wie nach
    # einem Task-Abschluss (Bughunt R16-B3).
    if not any(g.get("status") == "in_progress" for g in normalized_groups.values()):
        _advance_parallel_group(plan, plan.get("current_task") or "", normalized_groups)
    return True


def mutate_task(task_id: str, changes: dict | None = None, plan_id: str = "",
                apply=None, warnings_out: list[str] | None = None,
                after_tasks: list | None = None) -> dict | None:
    """Einziger Schreibpfad fuer Task-Zustand im Plan (0.6.9).

    Feste Reihenfolge: Plan frisch laden -> Task/Keys pruefen -> in-memory anwenden
    (``changes`` und/oder ``apply(plan, task) -> bool``) -> Review-Invalidierung und
    aborted-Weiterzug (in ``_apply_task_changes``) -> ``_save_plan`` -> zentrale
    Stage-Nebenwirkung ``_after_task_mutation``. Wertgleiche ``changes`` aendern nichts
    -> kein Save, kein Sync (idempotent, Rueckgabe ``None``). Rueckgabe: Task-Dict
    (bzw. Plan-Dict bei planweiter Aenderung) oder ``None``.

    ``apply`` ist der Einstieg fuer Writer mit eigener Mutationslogik (plan_decompose);
    ``after_tasks`` nimmt mit-mutierte Tasks (z. B. promotete Sub-Tasks) fuer die
    Stage-Bruecke auf. ``warnings_out`` sammelt die Stage-Bridge-Warnungen fuer die
    Tool-Antwort.
    """
    changes = changes if isinstance(changes, dict) else {}
    if not changes and apply is None:
        return None
    # Ein expliziter fremder plan_id ist ein Update, kein plan_select: _save_plan setzt
    # STATE.active_plan auf den geschriebenen Plan — der vorherige Stand wird danach
    # wiederhergestellt (0.6.9, Review p4 R2).
    fremd = bool(plan_id) and str(plan_id) != str(STATE.active_plan_id or "")
    vor_state = (STATE.active_plan, STATE.active_plan_id, STATE.active_plan_sig) if fremd else None
    sig_vor = None
    if plan_id:
        # Vergleichsbasis fuer die Konfliktpruefung: Stand VOR dem Laden.
        sig_vor = _plan_disk_signature(str(plan_id))
        plan = _load_plan(plan_id)
        if plan is None:
            return None
    else:
        plan = plan_for_write()
    if not plan:
        return None
    task = plan["tasks"].get(task_id) if task_id else None
    if task_id and not task:
        return None
    if not task_id and (apply is not None
                        or any(key not in _PLAN_LEVEL_UPDATE_KEYS for key in changes)):
        return None

    updated = False
    if task is not None and changes and _apply_task_changes(task_id, task, changes, plan):
        updated = True
    if "parallel_groups" in changes and _apply_parallel_groups(plan, changes["parallel_groups"]):
        updated = True
    if apply is not None and task is not None and apply(plan, task):
        updated = True
    if not updated:
        return None

    # A1 (0.8.11): jede echte Task-Mutation stempelt updated_at (nur bei updated=True).
    if task is not None:
        task["updated_at"] = _utc_now_iso()

    # bind VOR dem Save bestimmen: _save_plan setzt STATE.active_plan auf den
    # geschriebenen Plan, danach waere ein fremder plan_id "aktiv mit sich selbst".
    bind = _stage_bind_for_plan(str(plan_id or ""))
    try:
        if plan_id:
            # Konfliktpruefung unter dem Schreib-Lock gegen den geladenen Stand.
            _save_plan(plan, expected_sig=sig_vor)
        else:
            _save_plan(plan)
        warnings = _after_task_mutation(plan, task, plan_id=str(plan_id or ""),
                                        bind=bind, extra_tasks=after_tasks)
    finally:
        if vor_state is not None:
            STATE.active_plan, STATE.active_plan_id, STATE.active_plan_sig = vor_state
    if warnings_out is not None:
        warnings_out.extend(warnings)
    return task if task is not None else plan


def update_task(task_id: str, changes: dict, plan_id: str = "",
                warnings_out: list[str] | None = None) -> dict | None:
    """Update a task's properties (files, globs, verify, depends_on, name, kind, stage,
    status, review_profile).

    Also supports updating plan-level properties (parallel_groups) by passing
    parallel_groups in changes — these are applied to the plan, not the task.

    If plan_id is provided, updates the specified plan instead of the active one.

    Returns the updated task dict if any keys were changed, or None if no
    supported keys matched (silent-ignore prevention).

    Seit 0.6.7 darf ``task_id`` leer bleiben, wenn ``changes`` ausschliesslich
    planweite Keys enthaelt (``parallel_groups``); dann kommt das Plan-Dict
    zurueck. Seit 0.6.9 ist ``update_task`` ein Wrapper um ``mutate_task``
    (ein Mutationspfad: Review-Invalidierung, Stage-Sync, Register/Index).
    """
    return mutate_task(task_id, changes, plan_id, warnings_out=warnings_out)


def set_active_plan(plan_id: str) -> bool:
    """Load a plan from disk and set it as active. Returns True on success."""
    plan = _load_plan(plan_id)
    if not plan:
        return False
    STATE.active_plan = plan
    STATE.active_plan_id = plan_id
    STATE.active_plan_sig = _plan_disk_signature(plan_id)
    # Session-Register: damit diese Session ihren Plan nach einem Reload wiederfindet,
    # auch wenn parallel eine andere Session zuletzt geschrieben hat.
    try:
        from .session_register import remember_plan

        remember_plan(plan_id)
    except Exception:  # noqa: BLE001 — Register darf die Aktivierung nie verhindern
        logger.debug("session register (set_active_plan) fehlgeschlagen", exc_info=True)
    # Index mitfuehren: sonst zeigt plans_index.json nach einem Clear ins Leere,
    # obwohl ein Plan gewaehlt ist (Cross-Session-Recovery braucht den Anker).
    try:
        _update_plans_index(plan)
    except Exception:  # Index ist Komfort, nicht kritisch
        logger.debug("plans_index update bei set_active_plan fehlgeschlagen", exc_info=True)
    # Auto-lock current task's files when activating a plan
    current_task_id = plan.get("current_task")
    if current_task_id:
        current_task = plan["tasks"].get(current_task_id)
        if current_task:
            _auto_lock_task_files(current_task)
    return True


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════


SINGLE_TASK_KEYS = ("id", "name", "title", "task", "summary", "description", "verify", "files")


def normalize_tasks(raw) -> tuple[list, list]:
    """Normalisiert Task-Eingaben zu einer Liste von Task-Dicts.

    Akzeptiert: Liste von Dicts, einen einzelnen Task-Dict, Dict {task_id: {...}},
    JSON-String, Liste von Strings. Ergänzt fehlende ``id`` (laufende Nummer),
    erzwingt ``id`` als String (sonst ist der Task nach dem Reload nicht
    auflösbar), macht doppelte IDs eindeutig und ergänzt fehlendes ``name``
    (aus ``title``/``task``/``summary``/``description``). Gibt
    ``(tasks, notes)`` zurück — ``notes`` beschreibt jede Korrektur, damit der
    Aufrufer sie transparent ausweisen kann (kein stilles Durchwinken).
    """
    notes: list[str] = []
    if raw is None or raw == "":
        return [], notes

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
            notes.append("tasks als JSON-String geparst")
        except (json.JSONDecodeError, ValueError):
            return [], ["tasks-String ist kein gueltiges JSON"]

    if not isinstance(raw, list) and not isinstance(raw, dict):
        return [], [f"tasks hat ungueltigen Typ {type(raw).__name__}"]

    if isinstance(raw, dict) and not raw:
        return [], notes

    if isinstance(raw, dict):
        if any(key in raw for key in SINGLE_TASK_KEYS):
            # Ein einzelner Task wurde direkt uebergeben ({id, name, ...}).
            raw = [raw]
            notes.append("Einzel-Task als Liste interpretiert")
        else:
            if isinstance(raw.get("tasks"), (list, dict)):
                raw = raw["tasks"]
                notes.append("dict['tasks'] entpackt")
            if isinstance(raw, dict):
                # Task-Map: {task_id: {...}} oder {task_id: "Name"}
                items = []
                for key, value in raw.items():
                    if isinstance(value, dict):
                        item = dict(value)
                        item.setdefault("id", str(key))
                        items.append(item)
                    elif isinstance(value, str):
                        items.append({"id": str(key), "name": value})
                notes.append("task-dict (key=id) in Liste umgewandelt")
                raw = items

    # Ab hier ist raw garantiert eine Liste (dict-Zweig oben erzeugt immer eine).
    tasks: list = []
    alias_keys = ("title", "task", "summary", "description")
    seen_ids: dict[str, int] = {}

    # Alle explizit vergebenen IDs vorab einsammeln: eine generierte ID wie
    # 'a-2' darf nicht mit einer echten Task-ID 'a-2' kollidieren, sonst
    # ueberschreibt der spaetere Task den umbenannten im tasks-dict
    # (Bughunt 2026-11-22, P1-11: ['a','a','a-2'] verlor den zweiten 'a').
    reserved: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            rid = item.get("id")
            if rid is not None and str(rid).strip():
                reserved.add(str(rid).strip())

    for index, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            notes.append(f"Task #{index} uebersprungen (kein Objekt)")
            continue
        task: dict = dict(item)

        raw_id = task.get("id")
        if raw_id is None or str(raw_id).strip() == "":
            tid = str(index)
            notes.append(f"Task #{index}: id automatisch vergeben ('{tid}')")
        else:
            tid = str(raw_id).strip()
            if not isinstance(raw_id, str):
                notes.append(f"Task #{index}: id {raw_id!r} als String uebernommen")

        # Doppelte IDs wuerden sich im tasks-dict von create_plan still
        # gegenseitig ueberschreiben (Datenverlust) — eindeutig machen.
        if tid in seen_ids:
            counter = seen_ids[tid] + 1
            unique_id = f"{tid}-{counter}"
            while unique_id in seen_ids or unique_id in reserved:
                counter += 1
                unique_id = f"{tid}-{counter}"
            seen_ids[tid] = counter
            notes.append(f"Task #{index}: doppelte id '{tid}' -> '{unique_id}'")
            tid = unique_id
            seen_ids.setdefault(tid, 1)
        else:
            seen_ids[tid] = 1
        task["id"] = tid

        if not task.get("name"):
            for alias in alias_keys:
                if task.get(alias):
                    task["name"] = str(task[alias])
                    notes.append(f"Task '{tid}': {alias} als name uebernommen")
                    break
        if not task.get("name"):
            task["name"] = f"Task {tid}"
            notes.append(f"Task '{tid}': name fehlte, Platzhalter gesetzt")

        # depends_on ebenfalls stringifizieren: numerische IDs wuerden nach dem
        # Reload nicht mehr aufloesen, die Abhaengigkeit faellt dann still weg.
        deps = task.get("depends_on")
        if isinstance(deps, (list, tuple)):
            fixed = []
            for dep in deps:
                if isinstance(dep, str):
                    fixed.append(dep)
                elif dep is None:
                    continue
                else:
                    fixed.append(str(dep))
                    notes.append(f"Task '{tid}': depends_on {dep!r} als String uebernommen")
            task["depends_on"] = fixed
        elif deps is None:
            task["depends_on"] = []
        # files ebenfalls normalisieren (R16-B2): ein String-files ueberlebt sonst
        # bis zum git add, wo es zeichenweise iteriert wird.
        files_val = _as_str_list(task.get("files", []))
        if files_val is not None and files_val != task.get("files"):
            if isinstance(task.get("files"), str):
                notes.append(f"Task '{tid}': files-String als Liste uebernommen")
            task["files"] = files_val
        tasks.append(task)
    return tasks, notes


def _stage_bind_for_plan(plan_id: str) -> bool:
    """Session-Bindung nur fuer den aktiven Plan (oder ohne bestimmbaren aktiven Plan).

    plan_update mit explizitem fremdem plan_id darf sessions.json/state.session_id
    nicht auf einen anderen Plan umbiegen (0.6.2).
    """
    if not str(plan_id or "").strip():
        return True
    try:
        # recover=False: die Bindung ist ein reiner Lese-Check und darf keinen fremden
        # Plan adoptieren (STATE.active_plan_sig wuerde sonst auf den falschen Plan zeigen).
        active_id = str((plan_core._get_active_plan(recover=False) or {}).get("plan_id") or "")
    except Exception:  # noqa: BLE001
        active_id = ""
    return bool(active_id) and active_id == str(plan_id)


def _stage_bridge_init(plan_id, tasks, repo: str = "", bind: bool = True) -> list[str]:
    """Legt Stage-States fuer Code-Tasks an (pending, ausser der Task laeuft) und
    aktiviert/bindet den aktuellen Plan-Task (0.6.2 Task-Lebenszyklus).

    Der Plan ist zu diesem Zeitpunkt bereits persistiert: Bridge-Fehler duerfen
    ihn nicht kippen, sondern kommen als Warnliste in die Tool-Antwort.
    bind=False (plan_update auf einen fremden, nicht aktiven Plan) unterlaesst
    das Umbiegen von sessions.json/state.session_id.
    Rueckgabe: Warnungen (leer, wenn alles ok oder kein Code-Task).
    """
    from .. import plan_stage_bridge as stage_bridge

    warnings: list[str] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        try:
            stage_bridge.ensure_stage_state(plan_id, task, repo=repo)
            stage_bridge.sync_stage_state(plan_id, task, repo=repo, sync_active=bind)
        except Exception as exc:  # Bridge-Fehler blockieren Plan/Task nicht
            logger.warning("stage_bridge: Task %r: %s", task.get("id"), exc)
            warnings.append(f"stage: Task {task.get('id')!r}: {type(exc).__name__}: {exc}")
    warnings.extend(_stage_activate_and_bind(plan_id, repo, bind=bind))
    return warnings


def _stage_activate_and_bind(plan_id, repo: str = "", bind: bool = True) -> list[str]:
    """Aktiviert Stage-States gemaess Plan-Lebenszyklus und bindet die Session an current_task.

    - activate_plan: pending<->active, base_head beim Task-Start, Geschwister demoten
    - bind=True: sessions.json + state.session_id zeigen auf den aktuellen Task
      (nicht den zuletzt angelegten); bind=False fuer fremde Plaene (plan_update plan_id=...)
    Best-effort: Fehler werden geloggt/als Warnung zurueckgegeben, nie geworfen.
    """
    warnings: list[str] = []
    if not plan_id:
        return warnings
    from .. import plan_stage_bridge as stage_bridge

    try:
        stage_bridge.activate_plan(plan_id, repo=repo, sync_active=bind)
    except Exception as exc:  # noqa: BLE001 — Lifecycle darf Tool-Antwort nicht kippen
        logger.warning("stage_bridge: activate_plan %s: %s", plan_id, exc)
        warnings.append(f"stage: activate_plan: {type(exc).__name__}: {exc}")
    if not bind:
        return warnings
    try:
        plan = plan_core._load_plan(plan_id) or {}
    except Exception:  # noqa: BLE001
        plan = {}
    current_id = str((plan or {}).get("current_task") or "").strip()
    if not current_id:
        return warnings
    try:
        from ..plan_stage.state import bind_plan_session, update_state

        sid = bind_plan_session(plan_id, current_id, None)
        if sid:
            def mark(st: dict) -> bool:
                if st.get("status") != "active" or st.get("session_id") == sid:
                    return False
                st["session_id"] = sid
                return True

            try:
                update_state(plan_id, current_id, mark)
            except Exception:  # noqa: BLE001 — kein Stage-State (z. B. Docs-Task) ist ok
                pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("stage_bridge: Session-Bindung %r: %s", current_id, exc)
        warnings.append(f"stage: Session-Bindung {current_id!r}: {type(exc).__name__}: {exc}")
    return warnings


def _stage_block_for(plan_id, task_id) -> str | None:
    """Blockade-Text der Stage-Bruecke (p1c) oder None, wenn der Abschluss frei ist."""
    from .. import plan_stage_bridge as stage_bridge

    try:
        state = stage_bridge.read_stage_state(plan_id, task_id)
    except stage_bridge.StageBridgeError as exc:
        return f"Stage-State nicht lesbar — Abschluss blockiert bis das geklaert ist: {exc}"
    return stage_bridge.stage_block_reason(state)


def _stage_verify_for_complete(plan_id, task_id) -> dict | None:
    """Verify-Dedupe (p2c): verify-Ergebnis ueber das Stage-Gate, wenn ein State existiert.

    - State aktiv auf Stufe 'verify': das Gate laeuft hier genau einmal (der
      verify-Command wird nicht zusaetzlich von plan_core.auto_verify_task
      gestartet) und schreibt Evidence + Fingerprint in den Stage-State.
      Grade S advance't dabei automatisch nach 'done'.
    - State mit frischem gruenen verify-Gate: Eintrag wird wiederverwendet.
    - Sonst None — plan_complete verhaelt sich wie bisher.
    """
    from .. import plan_stage_bridge as stage_bridge
    from ..plan_stage.gates import cached_verify_pass, verify_result_from_gate

    try:
        state = stage_bridge.read_stage_state(plan_id, task_id)
    except stage_bridge.StageBridgeError:
        return None  # _stage_block_for meldet den kaputten State
    if state is None:
        return None
    # cached-first (0.6.4): ein frischer gruener verify-Gate-Eintrag wird
    # wiederverwendet, BEVOR das Gate (und damit der verify-Command) erneut laeuft.
    entry = cached_verify_pass(state)
    if entry is not None:
        # Aktiver Grade-S-State: Cache-Hit muss den Auto-Advance nachziehen
        # (wie es der Gate-Lauf tun wuerde), sonst blockiert der State weiter.
        if (
            state.get("status") == "active"
            and state.get("stage") == "verify"
            and str(state.get("grade") or "") == "S"
        ):
            from ..plan_stage.state import advance as advance_state
            from ..plan_stage.state import update_state

            def _advance_cached(fresh: dict):
                if (
                    fresh.get("status") != "active"
                    or fresh.get("stage") != "verify"
                    or str(fresh.get("grade") or "") != "S"
                ):
                    return False
                if cached_verify_pass(fresh) is None:
                    return False
                fresh["stale"] = False
                fresh["stale_reason"] = None
                advance_state(fresh)
                return {"advanced": True}

            try:
                info = update_state(plan_id, task_id, _advance_cached)
            except Exception as exc:  # noqa: BLE001 — State-Fehler = Gate nicht bestanden
                return {
                    "status": "failed", "exit_code": None, "stdout": "", "stderr": "",
                    "source": "stage_gate", "deduped": True,
                    "message": f"Stage-Gate nicht ausfuehrbar: {type(exc).__name__}: {exc}",
                }
            if isinstance(info, dict) and info.get("advanced"):
                return verify_result_from_gate(entry)
        return verify_result_from_gate(entry)
    if state.get("status") == "active" and state.get("stage") == "verify":
        from ..plan_stage.tool import stage_tool

        gate_args: dict = {"op": "gate", "task_id": task_id}
        if plan_id:
            gate_args["plan_id"] = plan_id
        try:
            gate_out = json.loads(stage_tool(gate_args))
        except Exception as exc:  # noqa: BLE001 — Gate-Fehler = Verify nicht bestanden
            return {
                "status": "failed", "exit_code": None, "stdout": "", "stderr": "",
                "source": "stage_gate", "deduped": True,
                "message": f"Stage-Gate nicht ausfuehrbar: {type(exc).__name__}: {exc}",
            }
        if not gate_out.get("ok"):
            return {
                "status": "failed", "exit_code": None, "stdout": "", "stderr": "",
                "source": "stage_gate", "deduped": True,
                "message": str(gate_out.get("error") or "Stage-Gate fehlgeschlagen"),
            }
        return verify_result_from_gate({
            "status": gate_out.get("status"),
            "reason": gate_out.get("reason"),
            "evidence": gate_out.get("evidence") or {},
        })
    return None


def plan_create_tool(args: dict, **kwargs) -> str:
    """Create a new structured plan with enforceable tasks."""
    goal = args.get("goal", "")
    repo = args.get("repo", "")
    plan_id_override = args.get("plan_id", "")
    template_name = args.get("template", "")
    template_params = dict(args.get("params", {}) or {})
    parallel_groups = args.get("parallel_groups")
    # p0-Peer-Review-Task voranstellen? (Default: ja — bisheriges Verhalten)
    # bool("false") ist True: ein String-Opt-out wurde bisher still ignoriert
    # und der p0-Review-Task trotzdem angelegt (Bughunt R15-B13).
    from ..plan_templates import _as_bool as _as_bool_param

    template_params.setdefault("p0_review", _as_bool_param(args.get("p0_review"), default=True))

    normalized_notes: list = []
    tasks_raw = args.get("tasks")

    if template_name:
        # Template expansion
        from ..plan_templates import expand_template

        # Merge top-level tasks into params — erlaubt tasks auch mit template
        if tasks_raw:
            merged_params = dict(template_params)
            merged_params["tasks"] = tasks_raw
            template_params = merged_params

        # params.tasks (free/multi-Zweig) genauso normalisieren wie top-level tasks
        if template_params.get("tasks"):
            norm_params_tasks, param_notes = normalize_tasks(template_params["tasks"])
            normalized_notes.extend(param_notes)
            if norm_params_tasks:
                template_params = dict(template_params)
                template_params["tasks"] = norm_params_tasks
            else:
                detail = "; ".join(param_notes) or "unbekannter Fehler"
                return fmt_err(f"params.tasks konnte nicht gelesen werden: {detail}")

        expanded = expand_template(template_name, goal, template_params)
        if "error" in expanded:
            return fmt_err(str(expanded["error"]), title="❌ Template-Fehler")
        # Ein Plan, der nur aus dem Review-Task besteht, ist kein Plan. free/multi
        # ohne params.tasks erzeugten bisher genau das (und der p0 ist von allen
        # Pruefungen ausgenommen, also meldete auch der Review nichts).
        from ..plan_peer_review import is_review_task as _is_review_task

        if not any(not _is_review_task(t) for t in expanded["tasks"]):
            return fmt_err(
                f"Template '{template_name}' ohne echte Tasks — es blieb nur der "
                "Review-Task uebrig. Uebergib params={'tasks': [...]} bzw. tasks=[...] "
                "mit mindestens einem Arbeits-Task.",
                title="❌ Leerer Plan",
            )
        # Template-Tasks normalisieren: expand_template kann mit params.tasks
        # kollidieren (z.B. eine User-id 'p0' verdrängt den Review-Task im
        # tasks-dict von create_plan). normalize_tasks dedupliziert und
        # stringifiziert die IDs.
        expanded_tasks, expanded_notes = normalize_tasks(expanded["tasks"])
        if expanded_notes:
            normalized_notes.extend(expanded_notes)
        tasks = expanded_tasks or expanded["tasks"]
        # Use goal from template description if no goal provided
        if not goal and expanded.get("description"):
            goal = expanded["description"]
    else:
        # Direct tasks (tasks wins over template; template is only one way to supply tasks)
        tasks, notes = normalize_tasks(tasks_raw)
        normalized_notes.extend(notes)
        if not tasks:
            from ..plan_templates import get_template_names
            names = ", ".join(get_template_names())
            # Wenn tasks angegeben war, aber unlesbar ist, ist das die Diagnose
            # (sonst raet das Modell wieder, statt den Input zu korrigieren).
            if normalized_notes:
                return fmt_err(
                    "tasks konnte nicht gelesen werden: " + "; ".join(normalized_notes[:5])
                )
            return fmt_err(
                "Keine Tasks: gib entweder 'tasks' ODER 'template' an "
                "(sind beide gesetzt, gewinnt 'tasks').\n"
                "Beispiel:\n"
                "  plan_create(goal=\"...\", tasks=[{\"id\": \"T1\", \"name\": \"Erster Schritt\", "
                "\"files\": [\"a.txt\"], \"verify\": \"test -f a.txt\"}])\n"
                f"Verfuegbare Templates: {names}"
            )

    if not goal:
        return fmt_err("goal is required")
    if not tasks:
        return fmt_err("tasks is required (at least 1 task)")

    for t in tasks:
        if "id" not in t or "name" not in t:
            return fmt_err(
                "Each task needs 'id' and 'name' — Beispiel: "
                "[{\"id\": \"T1\", \"name\": \"Erster Schritt\", \"verify\": \"test -f a.txt\"}]"
            )

    # ─── Auto Peer Review VOR dem Persistieren (v0.5.34) ──────────────────
    # Frueher wurde erst create_plan() aufgerufen und danach reviewt. Ein
    # blockierter Plan hinterliess damit eine halbe Datei auf der Platte,
    # obwohl die Antwort "nicht erstellt" sagte. Jetzt wird auf einem Draft
    # geprueft; persistiert wird nur, was den Review ueberlebt.
    peer_review_findings = []
    applied_fixes = 0
    peer_review_error = None
    draft = {
        "plan_id": plan_id_override or "draft",
        "goal": goal,
        "repo": repo,
        "tasks": {t["id"]: t for t in tasks},
        "parallel_groups": parallel_groups or {},
    }
    try:
        findings = plan_peer_review.run_peer_review(draft)
        if findings:
            peer_review_findings = findings
            updated = plan_peer_review.apply_findings(draft, findings)
            remaining = plan_peer_review.run_peer_review(updated)
            remaining_critical = [f for f in remaining if f.get("severity") == "critical"]
            if remaining_critical:
                logger.warning(
                    "Plan draft blocked: %d critical findings survived auto-fix.",
                    len(remaining_critical),
                )
                return fmt_err(
                    "Plan NICHT erstellt — critical findings ueberleben den Auto-Fix:\n"
                    + "\n".join(
                        f"- [{f.get('severity')}] {f.get('check')}: {f.get('description')}"
                        for f in remaining_critical[:3]
                    )
                    + "\nBehebe die genannten Findings und rufe plan_create erneut auf.",
                    title="❌ Blocked",
                )
            # Auto-Fixes uebernehmen: die korrigierten Tasks werden persistiert.
            tasks = list(updated.get("tasks", {}).values()) or tasks
            # Zaehlen, wie viele Findings wirklich einen anwendbaren Fix hatten —
            # und ob der Fix den Task tatsaechlich VERAENDERT hat. Ein Fix wie
            # {"depends_on": []} auf einen Task, der schon [] hat, ist keine
            # Anwendung; bis 0.5.42 zaehlte er trotzdem mit und die Response
            # behauptete "N auto-fixes angewendet" (Bughunt 2026-11-22, P3-18).
            applied_fixes = 0
            for f in findings:
                tid = f.get("task_id")
                fix = f.get("fix") or {}
                keys = [k for k in fix if k in plan_peer_review.APPLYABLE_FIX_KEYS]
                if not tid or not keys:
                    continue
                before = draft["tasks"].get(tid) or {}
                after = updated.get("tasks", {}).get(tid) or {}
                if any(before.get(k) != after.get(k) for k in keys):
                    applied_fixes += 1
    except Exception as e:
        # Sichtbar machen statt verschlucken (Bughunt 2026-11-22, P2/B-5): der
        # Plan wurde erstellt, aber ohne Peer-Review. Bis 0.5.41 sah die Antwort
        # aus wie "0 Findings" — gruene Box, kein peer_review-Feld.
        peer_review_error = f"{type(e).__name__}: {e}"
        logger.warning("Auto peer review failed (non-blocking): %s", e)

    try:
        plan_id = plan_core.create_plan(goal, tasks, repo, parallel_groups, plan_id_override=plan_id_override)
    except ValueError as exc:
        # Nur erwartbare Eingabefehler (plan_id mit Pfadanteil, Zyklus) werden zur
        # Antwort; alles andere bleibt ein echter Fehler mit Traceback.
        return fmt_err(str(exc), title="❌ Ungueltiger Plan")
    if not plan_id:
        return fmt_err("Plan konnte nicht gespeichert werden (create_plan lieferte keine plan_id).")
    status = plan_core.get_plan_status()

    # ─── Stage-Bruecke (Phase 1, docs/STAGE_BRIDGE.md): Code-Tasks bekommen
    # automatisch ihren Stage-State. Fehler blockieren den Plan nicht.
    persisted_tasks = list(((_load_plan(plan_id) or {}).get("tasks") or {}).values())
    stage_warnings = _stage_bridge_init(plan_id, persisted_tasks, repo)

    # ─── TTS: Plan erstellt — eigene Queue, NICHT die Plan-Datei ─────────
    try:
        from . import tts_queue

        tts_queue.enqueue(
            "plan_created",
            plan_id,
            message=goal[:60],
            name=str(len(tasks)),
        )
    except Exception as e:
        logger.warning("TTS event (plan_created) failed (non-blocking): %s", e)

    response = {
        "status": "created",
        "plan_id": plan_id,
        "current_task": status["current_task"] if status else None,
    }
    if peer_review_error:
        response["status"] = "warning"
        response["peer_review"] = {"status": "error", "error": peer_review_error}
        response["peer_review_summary"] = (
            "Peer-Review nicht gelaufen — Plan ist UNGEPRUEFT gespeichert. "
            f"Fehler: {peer_review_error}. Prüfe die Task-Liste von Hand oder "
            "wiederhole plan_create."
        )
    if peer_review_findings:
        critical = [f for f in peer_review_findings if f.get("severity") == "critical"]
        important = [f for f in peer_review_findings if f.get("severity") == "important"]
        cosmetic = [f for f in peer_review_findings if f.get("severity") == "cosmetic"]
        # warning nur, wenn wirklich etwas offen blieb — "1 auto-fix, 0 offen"
        # ist ein Erfolg und darf nicht wie ein Problem aussehen.
        if len(critical) > applied_fixes:
            response["status"] = "warning"
        # Kompakt halten UND nach Severity priorisieren: die sichtbaren 3 muessen
        # die wichtigsten sein, nicht die ersten in Check-Reihenfolge.
        severity_rank = {"critical": 0, "important": 1, "cosmetic": 2}
        ordered = sorted(
            peer_review_findings,
            key=lambda f: severity_rank.get(str(f.get("severity") or ""), 3),
        )
        response["peer_review"] = ordered[:3]
        remaining = len(peer_review_findings) - len(ordered[:3])
        open_findings = len(peer_review_findings) - applied_fixes
        response["peer_review_summary"] = (
            f"{len(peer_review_findings)} finding(s): {len(critical)} critical, "
            f"{len(important)} important, {len(cosmetic)} cosmetic — "
            + (
                f"{applied_fixes} auto-fixes angewendet, {open_findings} offen"
                if applied_fixes
                else f"keine Auto-Fixes moeglich, {open_findings} offen"
            )
        )
        if remaining > 0:
            response["peer_review_more"] = remaining
    if template_name:
        response["template"] = template_name
    if normalized_notes:
        # Transparenz: Normalisierungen werden ausgewiesen, nicht still durchgewunken.
        # Kappung sichtbar machen, sonst wirkt die Liste vollstaendig.
        shown = normalized_notes[:5]
        if len(normalized_notes) > 5:
            shown = shown + [f"… +{len(normalized_notes) - 5} weitere Korrekturen"]
        response["normalized"] = shown
    if stage_warnings:
        response["stage_bridge_warnings"] = stage_warnings
    return fmt_ok(response)


def plan_complete_tool(args: dict, **kwargs) -> str:
    """Complete the current task, verify it, advance to next."""
    task_id = args.get("task_id", "")
    # bool("false") is True: ein String-Opt-out oeffnete das Review-Gate und
    # committete gegen die Absicht des Aufrufers (Bughunt R16-B1). _as_bool kennt
    # die Modell-Schreibweisen "false"/"0"/"no" und ist dieselbe Semantik, die
    # R15-B13 fuer p0_review eingefuehrt hat.
    from ..plan_templates import _as_bool as _flag

    skip_review = _flag(args.get("skip_review"), default=False)
    auto_verify = _flag(args.get("auto_verify"), default=False)
    auto_commit_enabled = _flag(args.get("auto_commit"), default=False)
    if not task_id:
        return fmt_err("task_id is required")

    # Run verification first
    current = plan_core.get_current_task()
    if not current:
        return fmt_err("No active plan.")

    if current["task_id"] != task_id:
        return fmt_err(f"Task '{task_id}' is not the current task. Aktuell: {current['task_id']}")

    # STAGE GATE (Phase 1, docs/STAGE_BRIDGE.md): ein aktiver Stage-State
    # blockiert den Abschluss bis zum gruenen Gate auf der letzten Stufe.
    active_plan_for_stage = plan_core._get_active_plan()
    active_plan_id = str((active_plan_for_stage or {}).get("plan_id") or "") or None

    # Verify-Dedupe (p2c): Bei Tasks mit Stage-State laeuft der verify-Command
    # genau einmal — ueber das Stage-Gate. Steht der State auf 'verify' und
    # auto_verify ist aktiv, faehrt plan_complete das Gate selbst; ein frischer
    # gruener verify-Gate-Eintrag wird wiederverwendet (kein zweiter Lauf).
    stage_verify_result = None
    if auto_verify:
        stage_verify_result = _stage_verify_for_complete(active_plan_id, task_id)
        if stage_verify_result is not None and stage_verify_result.get("status") == "failed":
            return fmt_err(
                "Auto-verify failed (Stage-Gate) — task not completed.\n"
                f"task_id: {task_id}  exit_code: {stage_verify_result.get('exit_code')}  "
                f"reason: {stage_verify_result.get('message') or stage_verify_result.get('reason') or ''}\n"
                "Suggestion: Ursache fixen und plan_complete(task_id, auto_verify=true) erneut.\n\n"
                + (stage_verify_result.get("stdout") or ""),
                title="⛔ Verify rot",
            )

    stage_block = _stage_block_for(active_plan_id, task_id)
    if stage_block:
        return fmt_err(stage_block, title="⛔ Stage-Gate offen")

    # REVIEW GATE
    if not skip_review and not plan_core.is_review_passed(current):
        review_state = plan_core.get_task_review_state(current)

        # Kein Auto-Pass (Bughunt 2026-11-22, P0): bis 0.5.40 schrieb das Tool
        # hier selbst {"status": "passed"} und schloss ab — das Gate blockierte
        # nur noch den Fall "Review lief und fiel durch", und die Plan-Datei
        # behauptete danach ein Review, das nie stattfand.
        # Als FEHLER melden (P3-16): eine gruene Success-Box mit dem Feld
        # "error" liest sich wie ein Erfolg.
        return fmt_err(
            "Review not passed — task cannot be completed.\n"
            f"task_id: {task_id}\n"
            f"review_state: {review_state}\n"
            "Suggestion: Führe plan_review(task_id) aus um den Review zu starten, dann "
            "plan_review_save_result(status='passed'). "
            "Mit skip_review=true in plan_complete() überspringen (nicht empfohlen).",
            title="⛔ Review verweigert",
        )

    # Review-Verzicht sichtbar machen (0.8.8): skip_review=true auf einem
    # review-pflichtigen Task landete bisher als "review_result=None" und war
    # nicht von "nie geprueft"/"verworfen" zu unterscheiden (Befund 22.12.:
    # 372 von 518 review-pflichtigen Tasks abgeschlossen ohne Ergebnis).
    review_waiver = None
    if (
        skip_review
        and str(current.get("review_profile") or "none") not in ("none", "")
        and not plan_core.is_review_passed(current)
    ):
        review_waiver = {
            "at": datetime.now(timezone.utc).isoformat(),
            "session": get_session_id(),
            "reason": str(args.get("skip_review_reason") or "").strip()[:200],
        }

    # Auto-Verify: execute the verify command
    if auto_verify:
        verify_cmd = current.get("verify", "")
        # Der Befehl gehoert ins Plan-Repo, nicht in den Session-cwd
        # (Bughunt R15-B19: pytest exit 4 "no tests ran" bei relativen Pfaden).
        verify_cwd = plan_core.plan_verify_cwd(plan_core._get_active_plan())
        if stage_verify_result is not None:
            # Dedupe (p2c): das Stage-Gate hat den verify-Command bereits ausgefuehrt.
            verify_result = stage_verify_result
            max_retries = 0
            retry_count = 0
        elif not str(verify_cmd or "").strip():
            # Kein verify hinterlegt: der Task darf fertig werden (Ops-Tasks ohne
            # pruefbares Artefakt sind legitim), aber nicht STILL (Bughunt
            # 2026-11-22, P2/B-10) — das Ergebnis nennt die Luecke.
            verify_result = {
                "status": "skipped",
                "message": "Task hat keinen verify-Command — Abschluss ohne Prüfung.",
                "no_verify_command": True,
            }
            max_retries = 0
            retry_count = 0
        else:
            # auto_retry kommt als String aus JSON ("2"); ein Vergleich
            # retry_count < "2" warf einen TypeError aus dem Tool, ohne
            # fmt_err und nachdem der Verify schon gelaufen war (Bughunt R16-B10).
            try:
                max_retries = int(args.get("auto_retry") or 0)
            except (TypeError, ValueError):
                return fmt_err(
                    f"auto_retry muss eine Ganzzahl sein, ist {args.get('auto_retry')!r}",
                    title="⛔ auto_retry ungueltig",
                )
            retry_count = 0
            verify_result = plan_core.auto_verify_task(verify_cmd, cwd=verify_cwd)
        while verify_result["status"] == "failed" and retry_count < max_retries:
            retry_count += 1
            import time
            time.sleep(3)  # Kurze Pause vor Retry
            verify_result = plan_core.auto_verify_task(verify_cmd, cwd=verify_cwd)
        if verify_result["status"] == "failed":
            # Das Review-Ergebnis gehoert zum Stand VOR diesem Verify-Versuch.
            # Scheitert der Verify, ist es wertlos und wuerde das Gate dauerhaft
            # offen lassen (Bughunt 2026-11-22, P2/B-15).
            from .review import invalidate_review_result

            review_dropped = invalidate_review_result(task_id, reason="verify_failed")
            stdout_tail = (verify_result.get("stdout") or "").strip().splitlines()
            tail = "\n".join(stdout_tail[-12:])
            return fmt_err(
                "Auto-verify failed — task not completed.\n"
                f"task_id: {task_id}  exit_code: {verify_result.get('exit_code')}  "
                f"retries: {retry_count}\n"
                f"review_invalidated: {review_dropped}\n"
                "Suggestion: Fix das Problem und versuche "
                "plan_complete(task_id, auto_verify=true) erneut."
                + (" Das Review-Ergebnis wurde verworfen — nach dem Fix erneut reviewen."
                   if review_dropped else "")
                + (f"\n\n{tail}" if tail else ""),
                title="⛔ Verify rot",
            )
    else:
        verify_result = {"status": "skipped", "message": "auto_verify nicht aktiviert"}

    # Drift check
    drift_report = plan_core.check_drift_report()
    drift_info = {}
    if drift_report.get("files"):
        drift_info["unplanned_files"] = drift_report["files"]
        drift_info["drift_warning"] = "Ungeplante Änderungen gefunden. Entweder plan_update() oder revert."
    elif not drift_report.get("checked"):
        # "Nicht geprueft" ist nicht "kein Drift" (Bughunt 2026-11-22, P2/B-2).
        drift_info["drift_checked"] = False
        drift_info["drift_reason"] = drift_report.get("reason", "")

    # Complete the task
    try:
        result = plan_core.complete_task(task_id, review_waiver=review_waiver)
    except PlanConflictError as exc:
        # Zwei Prozesse, gleicher Task: der Verlierer bekam einen Traceback am
        # Tool-Rand statt einer Fehlerbox (Bughunt R16-B14). Die Integritaet
        # hielt (Konfliktkopie), nur die Meldung war unbrauchbar.
        return fmt_err(
            f"{exc}\nDer Plan wurde von einem anderen Prozess geaendert. "
            "Erneut plan_current() lesen und den Schritt wiederholen.",
            title="⛔ Plan-Konflikt",
        )

    if result.get("status") == "completed":
        result["auto_verify"] = verify_result
        result["drift"] = drift_info

        # Auto-Commit after completion (VOR der Aktivierung des Folge-Tasks: dessen
        # base_head muss NACH dem Auto-Commit des Vorgaengers liegen)
        if auto_commit_enabled:
            plan_obj = plan_core._get_active_plan()
            repo_single = plan_obj.get("repo", "") if plan_obj else ""
            repo_list = plan_obj.get("repos", []) if plan_obj else None
            commit_result = plan_core.auto_commit(
                task_id, current.get("files", []), repo_single, repo_list,
            )
            result["auto_commit"] = commit_result

        # Task-Lebenszyklus (0.6.2): Folge-Task erst nach Auto-Commit aktivieren + binden
        try:
            plan_after = plan_core._load_plan(active_plan_id) if active_plan_id else None
            repo_after = str((plan_after or {}).get("repo") or "")
            stage_warn = _stage_activate_and_bind(active_plan_id, repo_after)
            if stage_warn:
                result["stage_bridge_warnings"] = stage_warn
        except Exception as exc:  # noqa: BLE001 — Aktivierung ist best-effort
            logger.warning("stage_bridge: Aktivierung nach plan_complete: %s", exc)

        # ─── TTS: Task abgeschlossen — eigene Queue, NICHT die Plan-Datei ─
        try:
            from . import tts_queue

            task_name = ""
            try:
                plan_obj = plan_core._get_active_plan()
                if plan_obj:
                    task_name = plan_obj.get("tasks", {}).get(task_id, {}).get("name", "")
            except Exception:
                task_name = ""
            tts_queue.enqueue(
                "task_completed",
                STATE.active_plan_id or "",
                task_id=task_id,
                name=task_name,
                session_id=get_session_id(),
            )
        except Exception as e:
            logger.warning("TTS event (task_completed) failed: %s", e)

    return fmt_ok(result)


def plan_update_tool(args: dict, **kwargs) -> str:
    """Update a task's properties (files, globs, verify, depends_on, name, kind, stage,
    status, review_profile).

    Supports optional plan_id to update a different plan than the active one.
    Seit 0.6.7 darf task_id fehlen, wenn changes nur planweite Keys enthaelt
    (parallel_groups); die Antwort traegt dann scope="plan". Status: pending,
    in_progress, aborted, blocked — 'completed' laeuft ueber plan_complete.
    """
    task_id = str(args.get("task_id") or "").strip()
    changes = args.get("changes", {})
    plan_id = args.get("plan_id", "")
    if not changes:
        return fmt_err("changes is required (at least one field)")

    # 0.6.7: parallel_groups ist planweit — task_id darf dafuer fehlen. Fuer jede
    # andere Aenderung bleibt sie Pflicht.
    plan_level_only = isinstance(changes, dict) and bool(changes) and all(
        key in _PLAN_LEVEL_UPDATE_KEYS for key in changes
    )
    if not task_id and not plan_level_only:
        return fmt_err("task_id is required (nur parallel_groups ist planweit)")

    plan_for_validation = (
        plan_core._load_plan(plan_id) if plan_id else plan_core._get_active_plan()
    )
    problems = plan_core._validate_changes(changes, plan_for_validation)
    if problems:
        return fmt_err("Ungültige changes: " + "; ".join(problems))

    # Stage-Bruecke laeuft seit 0.6.9 im Writer (mutate_task -> _after_task_mutation);
    # Warnungen kommen gesammelt ueber warnings_out zurueck.
    supported_keys = (
        "files", "globs", "verify", "depends_on", "name", "review_profile",
        "kind", "stage", "status", "parallel_groups",
    )
    unknown = [k for k in changes if k not in supported_keys]
    if unknown:
        # Ein Tippfehler (z. B. 'verfy') darf nicht still verschluckt werden, auch
        # nicht zusammen mit gueltigen Keys (Review p4 R4).
        return fmt_err(
            f"Unbekannte Keys in changes: {', '.join(sorted(str(k) for k in unknown))}. "
            f"Supported keys: files, globs, verify, depends_on, name, review_profile, "
            f"kind, stage, status, parallel_groups"
        )
    stage_warnings: list[str] = []
    try:
        result = plan_core.update_task(task_id, changes, plan_id, warnings_out=stage_warnings)
    except PlanConflictError as exc:
        # Wie plan_complete (R16-B14): Konflikt als Fehlerbox statt Traceback am Tool-Rand.
        return fmt_err(
            f"{exc}\nDer Plan wurde von einem anderen Prozess geaendert. "
            "Erneut plan_current() lesen und den Schritt wiederholen."
        )
    if result is None:
        hat_key = isinstance(changes, dict) and any(k in changes for k in supported_keys)
        if not task_id:
            if isinstance(plan_for_validation, dict) and isinstance(changes, dict) and any(
                k in changes for k in _PLAN_LEVEL_UPDATE_KEYS
            ):
                payload_plan_unchanged: dict[str, object] = {"status": "unchanged", "scope": "plan"}
                if stage_warnings:
                    payload_plan_unchanged["stage_bridge_warnings"] = stage_warnings
                return fmt_ok(payload_plan_unchanged)
            return fmt_err(
                "kein Plan gefunden (plan_id/aktiver Plan nicht ladbar) oder 'changes' "
                "enthaelt keinen planweiten Key (parallel_groups)"
            )
        # Task vorhanden, unterstuetzte Keys, aber die Werte stehen schon so: kein Fehler,
        # sondern eine ehrliche "unchanged"-Antwort (kein Save, kein Sync; 0.6.9).
        # Frisch nachsehen (nicht der Validierungs-Schnappschuss): ist der Plan/Task
        # inzwischen weg, darf daraus keine "unchanged"-Erfolgsmeldung werden.
        frisch = plan_core._load_plan(plan_id) if plan_id else plan_core._get_active_plan()
        t = (frisch or {}).get("tasks", {}).get(task_id)
        if isinstance(t, dict) and hat_key:
            payload_unchanged: dict[str, object] = {"status": "unchanged", "task_id": task_id}
            if stage_warnings:
                payload_unchanged["stage_bridge_warnings"] = stage_warnings
            return fmt_ok(payload_unchanged)
        return fmt_err(
            f"Task '{task_id}' not found, no changes applied, "
            f"or 'changes' contains no supported keys. "
            f"Supported keys: files, globs, verify, depends_on, name, review_profile, "
            f"kind, stage, status, parallel_groups"
        )

    payload: dict[str, object] = {"status": "updated", "task_id": task_id}
    if not task_id:
        payload["scope"] = "plan"
    if stage_warnings:
        payload["stage_bridge_warnings"] = stage_warnings
    return fmt_ok(payload)


def plan_select_tool(args: dict, **kwargs) -> str:
    """Switch to a different saved plan as the active one."""
    plan_id = args.get("plan_id", "")
    if not plan_id:
        return fmt_err("plan_id is required.")
    result = plan_core.select_plan(plan_id)
    # Stage-Lebenszyklus (0.6.2): aktuellen Task-State aktivieren + Session binden
    try:
        plan_obj = plan_core._load_plan(plan_id) or {}
        repo = str((plan_obj or {}).get("repo") or "")
        _stage_activate_and_bind(plan_id, repo)
    except Exception as exc:  # noqa: BLE001 — Bindung ist best-effort
        logger.warning("stage_bridge: Aktivierung nach plan_select: %s", exc)
    return fmt_ok(result)
