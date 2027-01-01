"""task_complete.py — Task-Ansicht, complete_task, Advance-Logik, plan_complete_tool (aus task.py, 0.8.13)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from .. import plan_core
from .._fmt import fmt_err, fmt_ok
from .base import (
    PlanConflictError,
    _get_active_plan,
    _get_cached_plan,
    get_session_id,
    logger,
    plan_for_write,
    reset_tool_metrics,
)
from .coordination import (
    _auto_lock_task_files,
    _auto_unlock_task_files,
    _save_plan_state_to_memory,
)
from .state import STATE
from .status import _format_progress
from .task_create import (  # noqa: F401
    _as_str_list,
    _stage_activate_and_bind,
    _stage_bind_for_plan,
    _utc_now_iso,
)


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


def _stage_block_for(plan_id, task_id) -> str | None:
    """Blockade-Text der Stage-Bruecke (p1c) oder None, wenn der Abschluss frei ist."""
    from .. import plan_stage_bridge as stage_bridge

    try:
        state = stage_bridge.read_stage_state(plan_id, task_id)
    except stage_bridge.StageBridgeError as exc:
        return f"Stage-State nicht lesbar — Abschluss blockiert bis das geklaert ist: {exc}"
    return stage_bridge.stage_block_reason(state)


def _stage_verify_for_complete(plan_id, task_id, plan_verify: str | None = None) -> dict | None:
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
    # R17-A1: Dedupe und Gate gelten nur fuer den Befehl, der bei ihrem Lauf
    # galt. plan_update kann task.verify aendern (der Stage-State behaelt den
    # alten, monotone apply_update) — dann muss der NEUE Befehl laufen und
    # nicht der alte gruene Cache den Abschluss freigeben.
    if (
        plan_verify is not None
        and str(state.get("verify") or "").strip() != str(plan_verify or "").strip()
    ):
        # R18-A2: statt Sackgasse ("Stage-Gate offen", Gate faehrt den ALTEN Befehl)
        # den State auf den Plan-Befehl ausrichten und das alte verify-Gate verwerfen
        # — danach laeuft das Gate mit dem NEUEN Befehl.
        from ..plan_stage.state import update_state as _update_stage_state

        want = str(plan_verify or "").strip()

        def _align_verify(fresh: dict) -> bool:
            if str(fresh.get("verify") or "").strip() == want:
                return False
            fresh["verify"] = want
            gates = fresh.get("gates")
            if isinstance(gates, dict):
                gates.pop("verify", None)
            return True

        try:
            _update_stage_state(plan_id, task_id, _align_verify)
            state = stage_bridge.read_stage_state(plan_id, task_id)
        except Exception:  # noqa: BLE001 — fehlende Ausrichtung = Gate nicht verfuegbar
            return None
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


def _record_verify_evidence(*args, **kwargs) -> bool:
    """Lazy-Bruecke zu task_update.record_verify_evidence (Zyklus + Fassade)."""
    from . import task as _facade

    return _facade.record_verify_evidence(*args, **kwargs)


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
    stage_attempts = 0
    if auto_verify:
        stage_verify_result = _stage_verify_for_complete(
            active_plan_id, task_id, plan_verify=current.get("verify")
        )
        # R17-A8: auto_retry gilt auch fuer das Stage-Gate-Verify — sonst lief
        # der Verify genau einmal und ein transienter Fehler blockierte.
        if stage_verify_result is not None and stage_verify_result.get("status") == "failed":
            try:
                max_stage_retries = int(args.get("auto_retry") or 0)
            except (TypeError, ValueError):
                return fmt_err(
                    f"auto_retry muss eine Ganzzahl sein, ist {args.get('auto_retry')!r}",
                    title="⛔ auto_retry ungueltig",
                )
            while (
                stage_verify_result.get("status") == "failed"
                and stage_attempts < max_stage_retries
            ):
                stage_attempts += 1
                import time

                time.sleep(3)
                retried = _stage_verify_for_complete(
                    active_plan_id, task_id, plan_verify=current.get("verify")
                )
                if retried is None:
                    break
                stage_verify_result = retried

    stage_block = _stage_block_for(active_plan_id, task_id)
    if stage_block:
        if stage_verify_result is not None and stage_verify_result.get("status") == "failed":
            # R17-B3: Evidenz festhalten UND das Review-Ergebnis verwerfen (wie im
            # regulaeren Verify-Pfad) — ein rotes Gate macht den alten Review wertlos.
            _record_verify_evidence(task_id, stage_verify_result, active_plan_id or "")
            from .review import invalidate_review_result

            review_dropped = invalidate_review_result(task_id, reason="verify_failed")
            return fmt_err(
                "Auto-verify failed (Stage-Gate) — task not completed.\n"
                f"task_id: {task_id}  exit_code: {stage_verify_result.get('exit_code')}  "
                f"retries: {stage_attempts}\n"
                f"reason: {stage_verify_result.get('message') or stage_verify_result.get('reason') or ''}\n"
                f"review_invalidated: {review_dropped}\n"
                "Suggestion: Ursache fixen und plan_complete(task_id, auto_verify=true) erneut.\n\n"
                + (stage_verify_result.get("stdout") or ""),
                title="⛔ Verify rot",
            )
        return fmt_err(stage_block, title="⛔ Stage-Gate offen")

    # B1 (2027-01-01): skip_review=true auf einem review-pflichtigen Task braucht
    # eine Begruendung (Analyse: 1.741 von 1.916 skips ohne Grund) und am Plan-Ende
    # ein Gesamt-Review, wenn Tasks gewaived oder invalidiert sind.
    review_required = str(current.get("review_profile") or "none") not in ("none", "")
    final_review_note = str(args.get("final_review") or "").strip()
    if skip_review and review_required and not plan_core.is_review_passed(current):
        if not str(args.get("skip_review_reason") or "").strip():
            return fmt_err(
                "Review-Gate uebersprungen ohne Begruendung — skip_review=true braucht "
                "skip_review_reason (z. B. 'Stage-Review-Gate gruen (REVIEW.md)' oder "
                "'Review ueber Gesamt-Diff am Planende').\n"
                f"Suggestion: plan_complete(task_id='{task_id}', skip_review=true, "
                "skip_review_reason='...').",
                title="⛔ Review-Begruendung fehlt",
            )
    plan_for_end = plan_core._get_active_plan() or {}
    tasks_for_end = plan_for_end.get("tasks") or {}
    is_last_open = not any(
        tid != task_id and isinstance(item, dict)
        and item.get("status") not in ("completed", "aborted")
        for tid, item in tasks_for_end.items()
    )
    if is_last_open and not final_review_note and not plan_for_end.get("final_review"):
        waived_tasks = [
            item for item in tasks_for_end.values()
            if isinstance(item, dict) and item.get("review_waived")
        ]
        will_waive = (
            skip_review and review_required and not plan_core.is_review_passed(current)
            and not current.get("review_waived")
        )
        waived_count = len(waived_tasks) + (1 if will_waive else 0)
        invalid_tasks = [
            tid for tid, item in tasks_for_end.items()
            if isinstance(item, dict) and item.get("review_invalidated")
            and not plan_core.is_review_passed(item) and item.get("status") != "aborted"
        ]
        if waived_count or invalid_tasks:
            return fmt_err(
                f"Plan-Ende: {waived_count} review-waived Task(s), "
                f"{len(invalid_tasks)} invalidiertes Review ohne Ersatz — "
                "Gesamt-Review ueber den Plan-Diff fehlt.\n"
                "Suggestion: Gesamt-Diff pruefen, dann plan_complete(..., final_review="
                "'<Ergebnis des Gesamt-Reviews>') erneut aufrufen.",
                title="⛔ Gesamt-Review fehlt (Plan-Ende)",
            )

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
            # Evidenz VOR dem Abbruch festhalten (D2, 0.8.13).
            _record_verify_evidence(task_id, verify_result, active_plan_id or "")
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
    if auto_verify:
        _record_verify_evidence(task_id, verify_result, active_plan_id or "")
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
        if final_review_note and active_plan_id:
            # B1: Gesamt-Review-Ergebnis am Plan festhalten
            try:
                plan_final = plan_core._load_plan(active_plan_id)
                if isinstance(plan_final, dict):
                    plan_final["final_review"] = {
                        "at": datetime.now(timezone.utc).isoformat(),
                        "by": get_session_id(),
                        "note": final_review_note[:500],
                    }
                    plan_core._save_plan(plan_final)
                    result["final_review"] = plan_final["final_review"]
            except Exception as exc:  # noqa: BLE001 — Buchhaltung nach dem Abschluss
                logger.warning("final_review speichern fehlgeschlagen: %s", exc)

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

# ─── Lazy-Bruecken (Zyklen) + Monkeypatch-Fassade ────────────────────────────

def _save_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._save_plan(*args, **kwargs)


def _load_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._load_plan(*args, **kwargs)


def _after_task_mutation(*args, **kwargs):
    # R17-B7: ueber die Monkeypatch-Fassade (tools.task) wie _save_plan/_load_plan.
    from . import task as _facade

    return _facade._after_task_mutation(*args, **kwargs)
