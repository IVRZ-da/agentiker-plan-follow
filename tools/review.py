"""review.py — Review helpers and tool handlers for plan_follow tools/ subpackage."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone

from .. import plan_core
from .._fmt import fmt_err, fmt_ok, fmt_table

logger = logging.getLogger("plan_follow")

# ─── Review Helpers ────────────────────────────────────────────────────────────


def _scope_fingerprint(task: dict, *, legacy: bool = False) -> str:
    """Signatur des geprueften Umfangs: files + globs + verify + review_profile.

    Ein Review gilt fuer genau diesen Umfang. Waechst der Scope danach (Datei
    ergaenzt, verify geaendert), deckt das alte ``passed`` den neuen Stand nicht
    mehr ab (Bughunt R15-B17).

    ``legacy=True`` rechnet das Format von vor 0.6.3 (ohne ``globs``-Schluessel) —
    fuer Alt-Reviews, die beim Vergleich sonst nie mehr passen (R17-B2).
    """
    fields = {
        "files": sorted(str(f) for f in (task.get("files") or [])),
        "verify": task.get("verify") or "",
        "review_profile": task.get("review_profile") or "none",
    }
    if not legacy:
        fields["globs"] = sorted(str(g) for g in (task.get("globs") or []))
    payload = json.dumps(fields, sort_keys=True, ensure_ascii=False)
    # usedforsecurity=False: der Wert ist ein Cache-Schluessel, kein
    # Sicherheitsmerkmal — im FIPS-Modus wirft sha1() sonst ValueError und es
    # liesse sich kein Review speichern (Bughunt R16-C13).
    return hashlib.sha1(payload.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _scope_matches(task: dict, stored_scope: str) -> bool:
    """Passt ein gespeicherter Scope-Fingerprint zum aktuellen Task (R17-B2)?

    Alte Fingerprints (vor dem globs-Schluessel) gelten weiter, solange der Task
    keine globs hat — sonst wuerde jedes Alt-Review beim naechsten plan_update
    entwertet.
    """
    if stored_scope == _scope_fingerprint(task):
        return True
    if not (task.get("globs") or []):
        return stored_scope == _scope_fingerprint(task, legacy=True)
    return False


def save_review_result(task_id: str, result: dict) -> bool:
    """Persist review result for a task.

    Das Ergebnis wird durch ``validate_review_result`` normalisiert, statt den
    ``status`` des Aufrufers zu uebernehmen (Bughunt 2026-11-22, P1-9): bis
    0.5.41 konnte ein Agent ``{"status": "passed", "issues": [error, …]}``
    speichern — ``passed`` und ``status`` sagten dann Verschiedenes, und das
    Gate glaubte dem Status.

    Zusaetzlich wird der gepruefte Umfang als ``scope`` gespeichert
    (Bughunt R15-B17): nur so laesst sich spaeter feststellen, ob das Review
    noch zu den aktuellen ``files``/``verify`` passt.

    Args:
        task_id: Task ID
        result: Dict mit 'passed'/'status'/'issues'/'summary'

    Returns:
        True if saved successfully, False otherwise.
    """
    from ..plan_review import validate_review_result

    if not task_id:
        return False
    normalized = validate_review_result(result)

    def _apply(plan, task):
        # R17-C9: via mutate_task laufen (updated_at, Stage-Sync).
        task["review_result"] = {
            "status": normalized["status"],
            "passed": normalized["passed"],
            "issues": normalized["issues"],
            "summary": normalized["summary"],
            "scope": _scope_fingerprint(task),
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        }
        # Ein frisches Ergebnis ersetzt jeden frueheren Verzicht/Verwurf (0.8.8).
        task.pop("review_waived", None)
        task.pop("review_invalidated", None)
        return True

    from .task_update import mutate_task

    return mutate_task(task_id, apply=_apply) is not None


def invalidate_review_result(task_id: str, reason: str = "scope_changed") -> bool:
    """Verwirft ein gespeichertes Review-Ergebnis und haelt den Grund fest.

    Ein Review gilt fuer einen Code-Stand. Scheitert danach der Verify oder
    aendert sich der Scope, hat sich der Stand geaendert — das alte ``passed``
    darf den Task nicht dauerhaft freischalten (Bughunt 2026-11-22, P2/B-15).
    Seit 0.8.8 bleibt die Verwerfung sichtbar (``review_invalidated``), statt
    wie ein nie geprueftes Task-Review auszusehen (Befund 22.12.: 372 von 518
    review-pflichtigen Tasks endeten ohne Ergebnis und ohne Grund).
    """
    from .task_update import mutate_task

    if not task_id:
        return False

    def _apply(plan, task):
        # R17-C9: via mutate_task laufen (updated_at, Stage-Sync).
        if not task.get("review_result"):
            return False
        task.pop("review_result", None)
        task["review_invalidated"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": str(reason or "scope_changed"),
        }
        return True

    return mutate_task(task_id, apply=_apply) is not None


def invalidate_review_result_for(plan_id: str, task_id: str, reason: str = "stage_back") -> bool:
    """Entwertet ein Review-Ergebnis in einem expliziten Plan (R17-A2).

    Wie ``invalidate_review_result``, aber nicht an den gerade aktiven Plan
    gebunden: der Stage-Flow (``stage op=back``) arbeitet auf ``plan_id``/``task_id``
    des States und darf nicht den aktiven fremden Plan entwerten.

    Konfliktgeschuetzt wie ``mutate_task``: Signatur VOR dem Laden, Schreiben mit
    ``expected_sig``; STATE wird danach wiederhergestellt. Rueckgabe ``True`` nur,
    wenn ein ``review_result`` entfernt wurde.
    """
    from . import base as base_mod

    plan_id = str(plan_id or "").strip()
    task_id = str(task_id or "").strip()
    if not plan_id or not task_id:
        return False
    sig_vor = base_mod._plan_disk_signature(plan_id)
    plan = base_mod._load_plan(plan_id)
    if not isinstance(plan, dict):
        return False
    task = (plan.get("tasks") or {}).get(task_id)
    if not isinstance(task, dict) or not task.get("review_result"):
        return False
    vor_state = (
        base_mod.STATE.active_plan,
        base_mod.STATE.active_plan_id,
        base_mod.STATE.active_plan_sig,
    )
    try:
        task.pop("review_result", None)
        task["review_invalidated"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": str(reason or "stage_back"),
        }
        base_mod._save_plan(plan, expected_sig=sig_vor)
    finally:
        (
            base_mod.STATE.active_plan,
            base_mod.STATE.active_plan_id,
            base_mod.STATE.active_plan_sig,
        ) = vor_state
    return True


def is_review_passed(task: dict) -> bool:
    """Check if a task has passed its review (if required).

    ``review_profile == 'none'`` gilt als bestanden. Sonst ist ein
    ``review_result`` mit ``status == 'passed'`` Pflicht.

    Der frueher hier stehende Auto-Default („Tasks ohne ``review_profile``
    gelten als ``unit-test``") war unerreichbar: ``create_plan`` schreibt das
    Feld immer, die Bedingung ``"review_profile" not in task`` war damit nie
    wahr. Der Default gehoert in die Plan-Erzeugung (``create_plan``,
    ``PLAN_FOLLOW_DEFAULT_REVIEW``) — nicht in die Pruefung.
    (Bughunt 2026-11-22, P1)

    Args:
        task: Task dict from the plan

    Returns:
        True if review passed or not required.
    """
    profile = task.get("review_profile") or "none"
    if profile == "none":
        return True
    result = task.get("review_result")
    if not result:
        return False
    if result.get("status") != "passed":
        return False
    stored_scope = result.get("scope")
    if stored_scope and not _scope_matches(task, stored_scope):
        # Der Scope hat sich seit dem Review geaendert (Datei ergaenzt, verify
        # umgestellt): das alte passed deckt den neuen Stand nicht ab
        # (Bughunt R15-B17). Alte Ergebnisse ohne ``scope`` bleiben gueltig.
        logger.info(
            "Review fuer %s ist veraltet (Scope geaendert) — gilt als nicht bestanden",
            task.get("id") or task.get("name") or "?",
        )
        return False
    return True


def get_task_review_state(task: dict) -> str:
    """Get the human-readable review state for a task.

    Returns one of:
      - 'not_required' — no review_profile set
      - 'in_review' — review_profile != none, but no result yet
      - 'passed' — review passed
      - 'failed' — review failed
      - 'pending' — review in progress (result exists, but neither passed nor failed)

    Args:
        task: Task dict from the plan

    Returns:
        String status
    """
    profile = task.get("review_profile", "none")
    if profile == "none":
        return "not_required"
    result = task.get("review_result")
    if not result:
        # Seit 0.8.8: Verzicht und Verwurf sind eigene Zustaende, nicht "in_review".
        if task.get("review_waived"):
            return "waived"
        if task.get("review_invalidated"):
            return "invalidated"
        return "in_review"
    status = result.get("status", "pending")
    if status in ("passed", "failed"):
        stored_scope = result.get("scope")
        if status == "passed" and stored_scope and not _scope_matches(task, stored_scope):
            return "stale"
        return status
    return "pending"


# ─── Review Tool Handlers ──────────────────────────────────────────────────────


def plan_review_tool(args: dict, **kwargs) -> str:
    """Review a task's files using an independent reviewer subagent.

    Prepares review data based on the task's review_profile and current state.
    The Agent should use build_review_prompt() to get the prompt for delegate_task.
    """
    task_id = args.get("task_id", "")
    profile = args.get("profile", "auto")
    depth = args.get("depth", "normal")

    if not task_id:
        return fmt_err("task_id is required")

    from ..plan_review import dispatch_review

    current = plan_core.get_current_task()
    if not current:
        return fmt_err("No active plan.")

    if current["task_id"] != task_id:
        return fmt_err(f"Task '{task_id}' is not the current task. Aktuell: {current['task_id']}")

    # Profile resolution
    profile_name = profile
    if profile_name == "auto":
        profile_name = current.get("review_profile", "none")

    # Dispatch
    result = dispatch_review(profile_name, current, depth)
    if result.get("status") == "ready":
        return fmt_ok({
            "status": "ready",
            "task_id": task_id,
            "profile": profile_name,
            "message": "Review bereit → delegate_task ausführen.",
            "checks": result.get("checks", []),
            "checks_count": len(result.get("checks", [])),
            "description": result.get("description", ""),
            "suggestion": (
                "Nutze plan_review_profiles() für eine Übersicht aller Profile. "
                "Nach dem Review: save_review_result() aufrufen."
            ),
        })

    return fmt_ok(result)


def plan_review_profiles_tool(args: dict, **kwargs) -> str:
    """Show all available review profiles with their descriptions and checks."""
    from ..review_profiles import PROFILES
    profiles = [
        {"name": name, "description": p["description"], "checks": p["checks"]}
        for name, p in PROFILES.items()
    ]
    return fmt_table(profiles, title="Review Profiles")


def plan_review_save_result_tool(args: dict, **kwargs) -> str:
    """Save a review result for a task. Persists the result so plan_complete can pass the review gate.

    Parameters:
    - task_id (str, required): The task ID
    - status (str, required): 'passed' or 'failed'
    - issues (list, optional): List of issue dicts
    - summary (str, optional): Review summary
    """
    task_id = args.get("task_id", "")
    # Kein Default "passed": ein Aufruf ohne status speicherte bisher einen
    # bestandenen Review — der Task war damit ohne Pruefung freigegeben
    # (Bughunt R15-B15).
    raw_status = args.get("status")
    if raw_status is None:
        return fmt_err("status ist Pflicht: 'passed' oder 'failed'.")
    status = str(raw_status).strip().lower()
    if status not in ("passed", "failed"):
        return fmt_err(f"Ungueltiger status {raw_status!r}: erlaubt sind 'passed' und 'failed'.")
    issues = args.get("issues", [])
    summary = args.get("summary", "")
    if not task_id:
        return fmt_err("task_id is required")
    ok = plan_core.save_review_result(task_id, {
        "status": status,
        "issues": issues,
        "summary": summary,
    })
    if not ok:
        return fmt_err(f"Task '{task_id}' not found or no active plan.")
    return fmt_ok({"status": "saved", "task_id": task_id, "review_status": status})


def plan_auto_review_tool(args: dict, **kwargs) -> str:
    """Prepare a complete review in one call — files, coverage, prompt.

    Bundles the entire review preparation:
    1. Reads task files
    2. Measures test coverage (if profile has coverage checks)
    3. Builds the delegate_task prompt
    4. Returns everything ready for use

    Parameters:
    - task_id (str, required): The task ID to review
    - profile (str, optional): Review profile (auto|none|unit-test|api-route|ui-component|security|full). Default: auto
    - depth (str, optional): Review depth (quick|normal|deep). Default: normal

    Returns:
    - status: 'ready' → run delegate_task with the prompt
    - status: 'coverage_failed' → coverage too low, write more tests first
    - status: 'skipped' → no review needed
    - status: 'error' → something went wrong
    """
    task_id = args.get("task_id", "")
    profile = args.get("profile", "auto")
    depth = args.get("depth", "normal")

    if not task_id:
        return fmt_err("task_id is required")

    current = plan_core.get_current_task()
    if not current:
        return fmt_err("No active plan.")

    if current["task_id"] != task_id:
        return fmt_err(f"Task '{task_id}' is not the current task. Aktuell: {current['task_id']}")

    # Get full plan for coverage path resolution
    plan = plan_core._get_active_plan()

    # Use auto_review() from plan_review
    from ..plan_review import auto_review
    result = auto_review(current, plan, profile, depth)

    return fmt_ok(result)
