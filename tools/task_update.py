"""task_update.py — update_task/mutate_task, Validierung, set_active_plan, plan_update/select (aus task.py, 0.8.13)."""

from __future__ import annotations

from datetime import datetime, timezone

from .. import plan_core
from .._fmt import fmt_err, fmt_ok
from .base import (
    PlanConflictError,
    _plan_disk_signature,
    _safe_plan_id,
    _update_plans_index,
    logger,
    plan_for_write,
)
from .coordination import (
    _auto_lock_task_files,
)
from .review import _scope_matches
from .state import STATE
from .task_complete import _advance_linear, _advance_parallel_group  # noqa: F401
from .task_create import (  # noqa: F401
    _as_str_list,
    _stage_activate_and_bind,
    _stage_bind_for_plan,
    _utc_now_iso,
)

_VALID_GROUP_STATUS = ("pending", "in_progress", "completed", "aborted")


_SETTABLE_STATUSES = ("pending", "in_progress", "aborted", "blocked")


_PLAN_LEVEL_UPDATE_KEYS = ("parallel_groups",)


def _validate_changes(changes: dict, plan: dict | None = None) -> list[str]:
    """Meldet Fehler in ``plan_update``-changes im Klartext.

    Deckt Typfehler (R15-B8) und kaputte ``parallel_groups`` ab (R15-B2): ein
    von Hand gesetztes Gruppen-Dict ohne ``status`` liess plan_current,
    plan_complete und plan_verify mit KeyError 'status' sterben.
    """
    problems: list[str] = []
    for key in ("files", "depends_on", "globs", "acceptance"):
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
    for key in ("files", "depends_on", "globs", "acceptance"):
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
    if scope_before is not None and not _scope_matches(task, scope_before):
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
        # R17-C10: ungueltige plan_id (z. B. "../x") ist ein sauberes None —
        # _plan_disk_signature wirft sonst ValueError aus dem Tool-Handler.
        if not _safe_plan_id(str(plan_id)):
            return None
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
    status, review_profile, acceptance).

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


def record_verify_evidence(task_id: str, verify_result: dict | None,
                           plan_id: str = "") -> bool:
    """Schreibt Verify-Evidenz an den Task (0.8.13, D2).

    ``verify_last = {ts, exit, duration_ms}`` und ``verify_history`` (max 3).
    Nur echte Laeufe (status passed/failed) werden aufgezeichnet; ``skipped``
    erzeugt keine Evidenz. Schreibpfad ist ``mutate_task`` (Lock, Konflikt-
    pruefung, updated_at, Stage-Bridge). Wirft nie.
    """
    if not task_id or not isinstance(verify_result, dict):
        return False
    if str(verify_result.get("status") or "") not in ("passed", "failed"):
        return False
    try:
        dur = verify_result.get("duration_ms")
        duration_ms = max(0, int(dur)) if dur is not None else 0
    except (TypeError, ValueError):
        duration_ms = 0
    entry = {
        "ts": _utc_now_iso(),
        "exit": verify_result.get("exit_code"),
        "duration_ms": duration_ms,
    }

    def _apply(_plan: dict, task: dict) -> bool:
        task["verify_last"] = dict(entry)
        history = task.get("verify_history")
        history = list(history) if isinstance(history, list) else []
        history.append(dict(entry))
        task["verify_history"] = history[-3:]
        return True

    try:
        return mutate_task(task_id, {}, plan_id, apply=_apply) is not None
    except Exception as exc:  # noqa: BLE001 — Evidenz darf Abschluss nie sprengen
        logger.warning("record_verify_evidence fehlgeschlagen: %s", exc)
        return False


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


def plan_update_tool(args: dict, **kwargs) -> str:
    """Update a task's properties (files, globs, verify, depends_on, name, kind, stage,
    status, review_profile, acceptance).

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
        "kind", "stage", "status", "parallel_groups", "acceptance",
    )
    unknown = [k for k in changes if k not in supported_keys]
    if unknown:
        # Ein Tippfehler (z. B. 'verfy') darf nicht still verschluckt werden, auch
        # nicht zusammen mit gueltigen Keys (Review p4 R4).
        return fmt_err(
            f"Unbekannte Keys in changes: {', '.join(sorted(str(k) for k in unknown))}. "
            f"Supported keys: files, globs, verify, depends_on, name, review_profile, "
            f"kind, stage, status, parallel_groups, acceptance"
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
            f"kind, stage, status, parallel_groups, acceptance"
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

# ─── Monkeypatch-Fassade ─────────────────────────────────────────────────────

def _save_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._save_plan(*args, **kwargs)


def _load_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._load_plan(*args, **kwargs)
