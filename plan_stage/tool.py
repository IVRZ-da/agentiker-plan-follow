"""Dispatcher `stage` — ein Tool, Ops als Enum (deferred geladen)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import secrets
from pathlib import Path
from typing import Any

from .brief import DELIVERABLES, render_brief
from .gates import _git as git_cmd
from .gates import (
    collect_diff,
    git_head,
    load_config,
    parse_verdict,
    refresh_stale,
    repair_existing_state,
    resolve_repo,
    run_gate,
    tree_fingerprint,
)
from .gates import (
    normalize_files as _normalize_files,
)
from .paths import data_dir, plans_dir, state_path, task_dir
from .state import (
    BACK_LIMIT,
    STATE_VERSION,
    StageError,
    _bound_active,
    _locked,
    _sync_active,
    _tmp_suffix,
    _write_unlocked,
    add_history,
    apply_update,
    bind_session,
    bump_counter,
    create_state,
    list_states,
    load_active,
    load_state,
    mutate_state_file,
    now_iso,
    read_state_file,
    record_gate_telemetry,
    save_state,
    state_version,
    status_metrics,
    str_list,
    update_state,
    validate_ids,
    validate_state,
)
from .state import (
    abort as abort_state,
)
from .state import (
    advance as advance_state,
)

logger = logging.getLogger(__name__)

OPS = (
    "start", "current", "next", "brief", "gate", "advance", "back", "review", "lesson",
    "update", "status", "abort", "handoff", "cleanup", "restart",
)

STAGE_SCHEMA = {
    "name": "stage",
    "description": (
        "Use when a code task needs the Stage-Gate state machine (Stufe, Gate, Briefing, "
        "Evidence; stage op=gate|advance|back|update|status|brief|review|lesson|handoff): "
        "Stage-Gate fuer Code-Aufgaben: Stufen-State-Machine mit ausfuehrbaren Gates "
        "(verify, Pfad-Ownership, stale) und Briefing. Ops: start/current/next/brief/gate/"
        "advance/back/review/lesson/update/status/abort/handoff/cleanup/restart; "
        "update erweitert den State monoton (files/globs Union, verify/goal nur wenn leer, "
        "grade nur hoch, opt_out beendet); status filtert per "
        "status=pending|active|done|aborted und plan_id; worktree=true legt ein eigenes git worktree an."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": list(OPS)},
            "task_id": {"type": "string"},
            "plan_id": {"type": "string"},
            "grade": {"type": "string", "enum": ["S", "M", "L"]},
            "goal": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}},
            "globs": {"type": "array", "items": {"type": "string"}},
            "verify": {"type": "string"},
            "repo": {"type": "string"},
            "reason": {"type": "string"},
            "target": {"type": "string"},
            "worktree": {"type": "boolean"},
            "force_reason": {"type": "string"},
            "status": {"type": "string", "enum": ["pending", "active", "done", "aborted"]},
            "opt_out": {
                "type": "boolean",
                "description": "op=update: Stage-Gate fuer den Task beenden (Status aborted)",
            },
            "advance": {
                "type": "boolean",
                "description": (
                    "op=gate: bei gruenem Gate sofort weiter (true erzwingt, false verbietet; "
                    "sonst gilt .stage.json auto_advance, Default Grade S+M automatisch)"
                ),
            },
            "verbose": {
                "type": "boolean",
                "description": (
                    "op=status: alle Tasks statt neueste 25; op=review: fertiger delegate_block "
                    "(Diff-Volltext) statt kompaktem Pfad+Nonce"
                ),
            },
        },
        "required": ["op"],
    },
}


def _dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _resolve_task(args: dict) -> tuple[str | None, str]:
    """(plan_id, task_id): explizit oder aktiver Task aus active.json."""
    plan_id = args.get("plan_id") or None
    task_id = str(args.get("task_id") or "").strip()
    if task_id:
        return plan_id, task_id
    active = load_active()
    if active and (not plan_id or active.get("plan_id") == plan_id):
        fallback = str(active.get("task_id") or "")
        if fallback:
            return plan_id or active.get("plan_id"), fallback
    raise StageError("task_id fehlt (und kein aktiver Task)")


def _load_plan(plan_id: str) -> dict:
    validate_ids(plan_id=plan_id)
    path = plans_dir() / f"{plan_id}.json"
    if not path.exists():
        raise StageError(f"Plan nicht gefunden: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StageError(f"Plan nicht lesbar ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise StageError(f"Plan ungueltig: {path}")
    return data


def _plan_task(plan: dict, task_id: str) -> dict | None:
    tasks = plan.get("tasks")
    if isinstance(tasks, dict):
        task = tasks.get(task_id)
        return task if isinstance(task, dict) else None
    if isinstance(tasks, list):
        for task in tasks:
            if isinstance(task, dict) and task.get("id") == task_id:
                return task
    return None


def _write_brief(state: dict) -> Path:
    path = task_dir(state) / "BRIEFING.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_brief(state), encoding="utf-8")
    return path


def _prepare_worktree(task_id: str, plan_id: str | None, repo: str) -> tuple[str, str | None, str]:
    """Legt ein eigenes git worktree + Branch fuer den Task an (parallele Tasks, kein Shared Tree)."""
    if not repo or not Path(repo).is_dir():
        raise StageError("worktree=true braucht ein lokales Git-Repo (repo=...)")
    head = git_head(repo)
    if not head:
        raise StageError("worktree=true braucht mindestens einen Commit im Repo")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", task_id).strip("-") or "task"
    safe_plan = re.sub(r"[^A-Za-z0-9._-]+", "-", plan_id or "").strip("-")
    root = data_dir() / "worktrees"
    root.mkdir(parents=True, exist_ok=True)
    name = f"{safe_plan}__{safe}" if safe_plan else safe
    path = root / name
    branch = f"stage/{name}"
    rc, out = git_cmd(repo, ["worktree", "add", "-q", "-b", branch, str(path)])
    if rc != 0:
        raise StageError(f"git worktree add fehlgeschlagen: {(out or '').strip()[:200]}")
    return str(path), head, branch


def _grade_from_plan_task(task: dict) -> str:
    """Plan-Task -> Grade: full/release/deploy/infrastructure=L, Bugfix/Feature/Profile=M, sonst S."""
    kind = str(task.get("kind") or "").strip().lower()
    profile = str(task.get("review_profile") or "none").strip().lower()
    if profile == "full" or kind in ("release", "deploy", "infrastructure"):
        return "L"
    if profile in ("unit-test", "api-route", "ui-component", "security") or kind in (
        "feature", "fix", "bugfix", "refactor", "refactoring", "code", "implementation", "test", "testing",
    ):
        return "M"
    return "S"


def _plan_verify_for(plan_id: str | None, task_id: str) -> str | None:
    """Aktueller verify-Befehl des Plan-Tasks; None = Plan/Task nicht ermittelbar.

    Rueckgabe "" heisst: Task existiert, hat aber (bewusst) keinen verify-Befehl
    (R19-C3); nur bei None darf der Aufrufer auf den archivierten State-Wert
    zurueckfallen. Wirft nie.
    """
    if not plan_id:
        return None
    try:
        plan = _load_plan(str(plan_id))
        task = _plan_task(plan, task_id) if plan else None
    except Exception:  # noqa: BLE001 — Plan-Lesen darf Restart nicht blockieren
        return None
    if isinstance(task, dict):
        return str(task.get("verify") or "").strip()
    return None


def _op_start(args: dict) -> dict:
    task_id = str(args.get("task_id") or "").strip()
    if not task_id:
        raise StageError("task_id fehlt")
    plan_id = args.get("plan_id") or None
    grade = args.get("grade") or ""
    files = list(args.get("files") or [])
    globs = list(args.get("globs") or [])
    verify = args.get("verify") or ""
    repo = args.get("repo") or ""
    goal = args.get("goal") or ""
    plan_grade = ""
    if plan_id:
        plan = _load_plan(str(plan_id))
        repo = repo or plan.get("repo") or ""
        task = _plan_task(plan, task_id)
        if task is None:
            raise StageError(f"Task {task_id!r} nicht im Plan {plan_id!r} gefunden")
        plan_grade = _grade_from_plan_task(task)
        if not files and not globs:
            files = list(task.get("files") or [])
        verify = verify or (task.get("verify") or "")
        goal = goal or (task.get("name") or "")
    cfg = load_config(repo)
    if grade:
        grade_source = "arg"
    elif cfg.get("grade"):
        grade_source = "config"
    elif plan_grade:
        grade_source = "plan"
    else:
        grade_source = "default"
    grade = str(grade or cfg.get("grade") or plan_grade or "M").upper()
    verify = verify or str(cfg.get("verify") or "")
    if state_path(plan_id, task_id).exists():
        raise StageError(
            f"State existiert bereits fuer {task_id!r} — stage(op=status) zeigt ihn; "
            "Neustart nur ueber stage(op=abort, reason=…) + stage(op=restart) "
            "(nicht start erneut)"
        )
    base_head = git_head(repo)
    worktree: str | None = None
    worktree_branch: str | None = None
    main_repo = repo
    if args.get("worktree"):
        worktree, base_head, worktree_branch = _prepare_worktree(task_id, plan_id, repo)
        repo = worktree
    state = create_state(
        task_id, plan_id=plan_id, grade=grade, goal=goal,
        files=files, globs=globs, verify=verify, repo=repo,
    )
    state["base_head"] = base_head
    if worktree:
        state["worktree"] = worktree
        state["worktree_branch"] = worktree_branch
        state["main_repo"] = main_repo
    save_state(state, expect_absent=True)
    _write_brief(state)
    return {
        "ok": True, "op": "start", "task_id": task_id, "plan_id": plan_id,
        "grade": grade, "grade_source": grade_source,
        "stage": state["stage"], "stages": state["stages"],
        "repo": repo, "worktree": worktree,
        "deliverable": DELIVERABLES.get(state["stage"], "-"),
        "brief": str(task_dir(state) / "BRIEFING.md"),
    }


def _next_hint(state: dict) -> dict:
    """Naechster Schritt fuer die aktuelle Stufe (gate vs. advance) + Deliverable."""
    gate = ((state.get("gates") or {}).get(state["stage"]) or {}).get("status") or "offen"
    deliverable = DELIVERABLES.get(state["stage"], "-")
    if state.get("status") != "active":
        return {
            "gate": gate, "deliverable": deliverable, "next_op": state.get("status") or "done",
            "next": f"kein Schritt — Task ist {state.get('status')}",
        }
    if gate == "pass" and not state.get("stale"):
        return {
            "gate": gate, "deliverable": deliverable, "next_op": "advance",
            "next": f"stage op=advance task_id={state['task_id']}",
        }
    return {
        "gate": gate, "deliverable": deliverable, "next_op": "gate",
        "next": f"stage op=gate task_id={state['task_id']}",
    }


def _op_current(args: dict) -> dict:
    def read(state: dict) -> dict:
        refresh_stale(state)
        hint = _next_hint(state)
        return {
            "task_id": state["task_id"], "plan_id": state.get("plan_id"),
            "grade": state["grade"], "stage": state["stage"], "stages": list(state["stages"]),
            "status": state["status"], "stale": bool(state.get("stale")), "hint": hint,
        }

    info = update_state(*_resolve_task(args), mutate=read)
    hint = info["hint"]
    return {
        "ok": True, "op": "current", "task_id": info["task_id"],
        "plan_id": info["plan_id"], "grade": info["grade"],
        "stage": info["stage"], "stages": info["stages"], "status": info["status"],
        "gate": hint["gate"] if hint["gate"] != "offen" else "offen",
        "stale": info["stale"],
        "deliverable": hint["deliverable"],
        "next": hint["next"] if info["status"] == "active" else info["status"],
        "next_op": hint["next_op"],
    }


def _op_next(args: dict) -> dict:
    """Ein Call: aktuellen Gate-Stand pruefen und den naechsten Schritt liefern."""

    def read(state: dict) -> dict:
        refresh_stale(state)
        hint = _next_hint(state)
        return {
            "task_id": state["task_id"], "stage": state["stage"], "status": state["status"],
            "stale": bool(state.get("stale")), **hint,
        }

    info = update_state(*_resolve_task(args), mutate=read)
    return {"ok": True, "op": "next", **info}


def _op_brief(args: dict) -> dict:
    state = load_state(*_resolve_task(args))
    path = _write_brief(state)
    return {"ok": True, "op": "brief", "path": str(path), "brief": render_brief(state)}


def _advance_arg(args: dict) -> bool | None:
    """op=gate(advance=...): True erzwingt Auto-Advance, False verbietet ihn, None = Config."""
    value = args.get("advance")
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes"):
            return True
        if text in ("0", "false", "no"):
            return False
    return None


def _op_gate(args: dict) -> dict:
    plan_id, task_id = _resolve_task(args)
    advance_arg = _advance_arg(args)
    state = load_state(plan_id, task_id)
    if state["status"] != "active":
        raise StageError(f"Task ist {state['status']} — kein Gate mehr")
    refresh_stale(state)
    stage = state["stage"]
    pre_fp = tree_fingerprint(
        state.get("repo") or "", state.get("files") or [], state.get("globs") or [],
        state.get("base_head"),
    )
    # Gate (inkl. verify-Subprozess) ausserhalb des State-Locks laufen lassen.
    # pre_fp dient als erwarteter Fingerprint; unter dem Lock wird einmal
    # gegengeprueft (statt vierfacher Baum-/Git-Scans).
    entry = run_gate(state, fingerprint=pre_fp)

    def persist(fresh: dict) -> dict:
        if fresh["status"] != "active":
            raise StageError(f"Task ist {fresh['status']} — kein Gate mehr")
        if fresh["stage"] != stage:
            raise StageError("Stufe hat sich waehrend des Gates geaendert — Gate erneut")
        final_entry = entry
        if entry["status"] == "pass":
            current = tree_fingerprint(
                fresh.get("repo") or "", fresh.get("files") or [], fresh.get("globs") or [],
                fresh.get("base_head"),
            )
            if current != entry.get("fingerprint"):
                final_entry = {
                    "status": "fail", "reason": "Dateien seit dem Gate geaendert — Gate erneut",
                    "evidence": entry.get("evidence") or {}, "at": now_iso(),
                    "duration_s": entry.get("duration_s", 0.0),
                }
            else:
                fresh["gate_fingerprint"] = entry.get("fingerprint")
                fresh["stale"] = False
                fresh["stale_reason"] = None
        review_kind: str | None = None
        review_digest = ""
        review_idempotent = False
        if stage == "review":
            try:
                review_text = (task_dir(fresh) / "REVIEW.md").read_text(encoding="utf-8")
            except OSError:
                review_text = ""
            review_kind, review_token = parse_verdict(review_text)
            review_digest = hashlib.sha1(review_text.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
            counted = fresh.get("review_counted")
            review_idempotent = (
                isinstance(counted, dict)
                and counted.get("digest") == review_digest
                and counted.get("verdict") == (review_kind or "unknown")
            )
        if not review_idempotent:
            bump_counter(fresh, "gates_pass" if final_entry["status"] == "pass" else "gates_fail")
            record_gate_telemetry(
                fresh, stage, final_entry["status"], final_entry.get("reason") or "",
                final_entry.get("duration_s", entry.get("duration_s")),
                final_entry.get("evidence") or {},
            )
            if stage == "review":
                fresh["review"] = {
                    "verdict": review_kind or "unknown", "verdict_token": review_token,
                    "source": "gate", "at": now_iso(),
                }
                if review_kind == "changes":
                    existing = fresh.get("counters") if isinstance(fresh.get("counters"), dict) else {}
                    counted = fresh.get("review_counted")
                    legacy_seeded = (
                        int(existing.get("review_changes") or 0) > 0 and not isinstance(counted, dict)
                    )
                    if not legacy_seeded:
                        bump_counter(fresh, "review_changes")
                fresh["review_counted"] = {
                    "digest": review_digest, "verdict": review_kind or "unknown", "at": now_iso(),
                }
        fresh.setdefault("gates", {})[stage] = final_entry
        # Auto-Advance (A1 2027-01-01): Default Grade S+M (`.stage.json`
        # auto_advance, Default "SM"; "S" nur S, "SML" alle, ""/false aus).
        # Grade L bleibt manuell; op=gate(advance=true|false) uebersteuert
        # pro Aufruf.
        auto_advanced = False
        auto_grades = str((load_config(fresh.get("repo") or "") or {}).get("auto_advance") or "")
        auto_wanted = str(fresh.get("grade") or "") in auto_grades
        if advance_arg is True:
            auto_wanted = True
        elif advance_arg is False:
            auto_wanted = False
        if (
            final_entry["status"] == "pass"
            and not fresh.get("stale")
            and auto_wanted
            and fresh.get("status") == "active"
        ):
            advance_state(fresh)
            auto_advanced = True
        # A2 (2027-01-01): Scope-Fail liefert den fertigen Reparaturschritt
        # (files-Union aus bisherigen files + Offendern) statt nur die Liste.
        suggested = None
        if final_entry["status"] == "fail" and stage == "implement":
            offenders = [str(p) for p in (final_entry.get("evidence") or {}).get("offenders") or []]
            if offenders:
                merged = list(dict.fromkeys([*(fresh.get("files") or []), *offenders]))
                suggested = {
                    "op": "update", "task_id": fresh["task_id"], "files": merged,
                    "then": "stage(op=gate)",
                }
        return {
            "entry": final_entry, "task_id": fresh["task_id"],
            "stage": fresh["stage"], "stage_before": stage,
            "task_status": fresh["status"], "auto_advanced": auto_advanced,
            "suggested": suggested,
        }

    result = update_state(plan_id, task_id, mutate=persist)
    entry = result["entry"]
    if result["auto_advanced"]:
        if result["task_status"] == "active":
            _write_brief(load_state(plan_id, task_id))
            next_hint = f"auto-advanced auf {result['stage']!r} — stage op=gate"
        else:
            next_hint = f"auto-advanced — Task {result['task_status']}"
    elif entry["status"] == "pass":
        next_hint = "stage op=advance"
    elif result.get("suggested"):
        sug = result["suggested"]
        files_arg = json.dumps(sug["files"], ensure_ascii=False)
        next_hint = (
            f"stage(op=update, task_id={sug['task_id']}, files={files_arg}) "
            "— oder Implementierung auf die deklarierten Pfade begrenzen; danach op=gate"
        )
    else:
        next_hint = 'Ursache fixen, Gate erneut; oder stage(op=back, reason="<Grund>")'
    return {
        "ok": True, "op": "gate", "task_id": result["task_id"], "stage": result["stage"],
        "status": entry["status"], "reason": entry["reason"], "evidence": entry["evidence"],
        "duration_s": entry.get("duration_s"), "suggested": result.get("suggested"),
        "auto_advanced": result["auto_advanced"], "task_status": result["task_status"],
        "next": next_hint,
    }


def _op_advance(args: dict) -> dict:
    force = str(args.get("force_reason") or "").strip()

    def mutate(state: dict) -> tuple[dict, bool]:
        refresh_stale(state)
        forced = False
        if force:
            gate = (state.get("gates") or {}).get(state["stage"]) or {}
            if gate.get("status") != "pass" or state.get("stale"):
                state.setdefault("gates", {})[state["stage"]] = {
                    "status": "pass", "reason": f"forced: {force}",
                    "evidence": {"forced": True, "at": now_iso()},
                }
                state["stale"] = False
                state["stale_reason"] = None
                state["gate_fingerprint"] = None
                add_history(state, "force", state["stage"], state["stage"], force)
                forced = True
        advance_state(state)
        return state, forced

    state, forced = update_state(*_resolve_task(args), mutate=mutate)
    if state["status"] == "active":
        _write_brief(state)
    hint = _next_hint(state)
    return {
        "ok": True, "op": "advance", "task_id": state["task_id"],
        "stage": state["stage"], "status": state["status"], "stages": state["stages"],
        "forced": forced, "deliverable": hint["deliverable"], "next": hint["next"],
        "next_op": hint["next_op"],
    }


def _op_back(args: dict) -> dict:
    """Stufe um eins zurueck (Review-Finding, rotes Gate) — Default max 2x, Lead-Override force_reason."""
    reason = str(args.get("reason") or "").strip()
    if not reason:
        raise StageError(
            'reason fehlt fuer back — z. B. stage(op=back, reason="<Grund aus rotem Gate/Review>")'
        )
    target_arg = str(args.get("target") or "").strip()
    force_reason = str(args.get("force_reason") or "").strip()

    def mutate(state: dict) -> dict:
        if state["status"] != "active":
            raise StageError(f"Task ist {state['status']}, kein back moeglich")
        stages = state["stages"]
        current = state["stage"]
        idx = stages.index(current)
        if idx == 0:
            raise StageError(f"Stufe {current!r} ist die erste — kein back")
        target = target_arg
        if target:
            if target not in stages:
                raise StageError(f"target {target!r} ist keine Stufe dieses Tasks ({', '.join(stages)})")
            target_idx = stages.index(target)
            if target_idx >= idx:
                raise StageError(f"target {target!r} liegt nicht vor der aktuellen Stufe {current!r}")
        else:
            # Default: Review-Findings fuehren zurueck in die Implementierung (verify wird neu durchlaufen)
            target_idx = stages.index("implement") if current == "review" and "implement" in stages else idx - 1
        backs = int(state.get("backs") or 0)
        forced = False
        if backs >= BACK_LIMIT:
            if not force_reason:
                raise StageError(
                    f"back-Limit erreicht (max {BACK_LIMIT} pro Task) — Lead entscheidet "
                    "mit force_reason"
                )
            forced = True
        prev = stages[target_idx]
        state["stage"] = prev
        state["backs"] = backs + 1
        state["gate_fingerprint"] = None
        # Gates ab der Zielstufe sind durch die Ruecknahme verbraucht: implement/verify/review muessen neu laufen.
        gates_state = state.setdefault("gates", {})
        for later in stages[target_idx:]:
            gates_state.pop(later, None)
        # Alte Review-Artefakte duerfen nach einem back nicht wieder gruen werden.
        state["pending_review"] = None
        state["review"] = None
        if "review" in stages[target_idx:]:
            review_file = task_dir(state) / "REVIEW.md"
            try:
                if review_file.exists():
                    review_file.unlink()
            except OSError:
                pass
        state["stale"] = False
        state["stale_reason"] = None
        add_history(state, "back", current, prev, reason)
        if forced:
            add_history(state, "force", current, prev, f"back-Limit {BACK_LIMIT}: {force_reason}")
        return {"task_id": state["task_id"], "stage": prev, "backs": backs + 1, "forced": forced}

    result = update_state(*_resolve_task(args), mutate=mutate)
    state = load_state(*_resolve_task(args))
    # R17-A2/R18-A4: ein back entwertet das plan_follow-review_result, sobald der Task
    # eines hat — unabhaengig davon, ob eine Review-Stufe in `stages` liegt (Grade S
    # hat keine) und ob das Ziel genau `review` ist (release->review: index gleich).
    # Sonst meldet das naechste Review-Gate mit dem alten Ergebnis wieder pass, obwohl
    # Gates und REVIEW.md geloescht wurden. Ohne review_result liefert die Funktion False.
    review_invalidated = False
    invalidation_error = ""
    if state.get("plan_id"):
        # R18-A5: der Back ist an dieser Stelle bereits committet (Stufe, backs,
        # Gates, REVIEW.md). Wirft die Invalidierung (PlanConflictError/OSError/…),
        # darf das nicht als ok:false gemeldet werden — ein Retry wuerde einen
        # ZWEITEN Back ausfuehren. Fehler wird mitgeliefert, review_result bleibt.
        try:
            from ..tools.review import invalidate_review_result_for

            review_invalidated = invalidate_review_result_for(
                state.get("plan_id") or "", state.get("task_id") or "", "stage_back"
            )
        except Exception as exc:  # noqa: BLE001 — Back ist bereits durchgefuehrt
            invalidation_error = f"{type(exc).__name__}: {exc}"
    _write_brief(state)
    hint = _next_hint(state)
    payload = {
        "ok": True, "op": "back", "task_id": result["task_id"],
        "stage": result["stage"], "backs": result["backs"], "forced": result["forced"],
        "reason": reason, "deliverable": hint["deliverable"], "next": hint["next"],
        "next_op": hint["next_op"], "review_result_invalidated": review_invalidated,
    }
    if invalidation_error:
        payload["review_invalidation_error"] = invalidation_error
    return payload


REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "changes"]},
        "nonce": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "text": {"type": "string"},
                },
                "required": ["file", "severity", "text"],
            },
        },
    },
    "required": ["verdict", "findings", "nonce"],
}


def _op_review(args: dict) -> dict:
    """Delegate-Payload fuer Clean-Context-Review: delegate_task-Block + REVIEW_PROMPT.md."""
    state = load_state(*_resolve_task(args))
    repo = state.get("repo") or ""
    digest = collect_diff(repo, state.get("base_head"))
    verify = (state.get("gates") or {}).get("verify") or {}
    evidence = verify.get("evidence") or {}
    goal = state.get("goal") or "-"
    nonce = secrets.token_hex(4)
    prompt = "\n".join([
        f"Unabhaengiges Review (frischer Kontext) fuer Task {state['task_id']} in {repo}.",
        f"Ziel: {goal}",
        f"Deklarierte Pfade: {', '.join(state.get('files') or []) or '-'}",
        f"Geaenderte Pfade: {', '.join(digest['files']) or '-'}",
        f"verify-Evidence: status={verify.get('status', 'offen')} "
        f"exit={evidence.get('exit')} cmd={evidence.get('cmd', '-')}",
        f"Review-Nonce: {nonce}",
        "Regeln: KEINE Dateien aendern, nichts committen, nur lesen/pruefen.",
        "Antworte als JSON-Objekt: {\"verdict\": \"pass|changes\", "
        "\"findings\": [{\"file\", \"line\", \"severity\", \"text\"}], \"nonce\": \"<nonce>\"}.",
    ])
    context = prompt + "\n\nDiff:\n```diff\n" + (digest["diff"] or "(kein Diff)") + "\n```"
    payload = {
        "tasks": [{
            "goal": f"Unabhaengiges Code-Review Task {state['task_id']}: {goal}",
            "context": context,
            "output_schema": REVIEW_SCHEMA,
        }]
    }
    block = "tool_call(" + json.dumps(
        {"calls": [{"name": "delegate_task", "arguments": payload}]}, ensure_ascii=False
    ) + ")"
    path = task_dir(state) / "REVIEW_PROMPT.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(context + "\n", encoding="utf-8")

    def store_pending(fresh: dict) -> str:
        fresh["pending_review"] = {"nonce": nonce, "at": now_iso()}
        return str(fresh["task_id"])

    update_state(state.get("plan_id"), str(state["task_id"]), store_pending)
    result = {
        "ok": True, "op": "review", "task_id": state["task_id"], "stage": state["stage"],
        "files": digest["files"], "diff_bytes": digest["bytes"], "truncated": digest["truncated"],
        "prompt": str(path), "nonce": nonce,
        "delegate_args": {
            "goal": f"Unabhaengiges Code-Review Task {state['task_id']}: {goal}",
            "context_file": str(path),
            "output_schema": REVIEW_SCHEMA,
        },
    }
    # A5 (2027-01-01): Default kompakt (Pfad+Nonce, 7,6 KB -> ~1 KB); der fertige
    # delegate_task-Block (mit Diff-Volltext) nur mit verbose=true.
    if args.get("verbose"):
        result["delegate_block"] = block
    else:
        result["hint"] = (
            "delegate_task mit tasks=[{goal: delegate_args.goal, context: <Inhalt von "
            "delegate_args.context_file>, output_schema: delegate_args.output_schema}]; "
            "verbose=true liefert den fertigen Block. Kein REVIEW.md nach Subagent-Ende? "
            "Dann REVIEW.md selbst schreiben (Verdict-Zeile) oder op=review wiederholen."
        )
    return result


def _op_lesson(args: dict) -> dict:
    """REVIEW.md-Findings >= medium -> LESSON.md + Skill-Patch-Vorschlag."""
    state = load_state(*_resolve_task(args))
    review = task_dir(state) / "REVIEW.md"
    if not review.exists():
        raise StageError("REVIEW.md fehlt — erst Review einsammeln")
    text = review.read_text(encoding="utf-8", errors="replace")
    lessons: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("- "):
            continue
        match = re.search(r"\[(high|medium|low)\]", line, re.IGNORECASE)
        if not match or match.group(1).lower() not in ("high", "medium"):
            continue
        lessons.append(line[2:].strip())
    body = "\n".join(f"- {item}" for item in lessons) if lessons else "Keine Findings >= medium."
    content = f"# LESSON — {state['task_id']}\n\n{body}\n"
    path = task_dir(state) / "LESSON.md"
    path.write_text(content, encoding="utf-8")
    patch_text = f"## Lessons ({state['task_id']})\n\n" + (body if lessons else "- keine")
    return {
        "ok": True, "op": "lesson", "task_id": state["task_id"], "count": len(lessons),
        "path": str(path), "lesson": content, "skill_patch": patch_text,
    }


def _update_list_arg(value):
    if value is None:
        return None
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    raise StageError(f"files/globs muss Liste oder String sein, ist {type(value).__name__}")


def _op_update(args: dict) -> dict:
    """Monotone State-Erweiterung: files/globs Union, verify/goal nur wenn leer, grade nur hoch."""
    plan_id, task_id = _resolve_task(args)
    state_before = load_state(plan_id, task_id)
    repo = str(state_before.get("repo") or "")
    files_arg = _update_list_arg(args.get("files")) if "files" in args else None
    files = _normalize_files(files_arg, repo) if files_arg is not None else None
    globs = _update_list_arg(args.get("globs")) if "globs" in args else None
    verify = args.get("verify") if isinstance(args.get("verify"), str) else None
    goal = args.get("goal") if isinstance(args.get("goal"), str) else None
    grade = args.get("grade") if isinstance(args.get("grade"), str) else None
    opt_out = args.get("opt_out") is True
    if (
        files is None and globs is None and verify is None
        and goal is None and grade is None and not opt_out
    ):
        raise StageError("op=update: mindestens eines von files/globs/verify/goal/grade/opt_out angeben")
    out: dict = {}

    def mutate(state: dict) -> bool:
        res = apply_update(
            state, files=files, globs=globs, verify=verify, goal=goal,
            grade=grade, opt_out=opt_out, by="update",
        )
        out.clear()
        out.update(res)
        return bool(res.get("changed"))

    update_state(plan_id, task_id, mutate)
    state = load_state(plan_id, task_id)
    if out.get("changed"):
        _write_brief(state)
    return {
        "ok": True, "op": "update", "task_id": task_id, "plan_id": state.get("plan_id"),
        "changed": bool(out.get("changed")),
        "applied": list(out.get("applied") or []),
        "ignored": list(out.get("ignored") or []),
        "grade": state["grade"], "stage": state["stage"], "status": state["status"],
        "files": list(state.get("files") or []), "globs": list(state.get("globs") or []),
        "verify": state.get("verify") or "", "goal": state.get("goal") or "",
    }


def _op_status(args: dict) -> dict:
    wanted = str(args.get("status") or "").strip()
    plan_filter = str(args.get("plan_id") or "").strip() or None
    verbose = bool(args.get("verbose"))
    tasks = []
    selected: list[dict] = []
    for state in list_states(limit=None):
        if wanted and state.get("status") != wanted:
            continue
        if plan_filter and (state.get("plan_id") or "") != plan_filter:
            continue
        gate = (state.get("gates") or {}).get(state["stage"]) or {}
        selected.append(state)
        tasks.append({
            "task_id": state["task_id"], "plan_id": state.get("plan_id"),
            "grade": state.get("grade"), "stage": state["stage"],
            "status": state["status"], "stale": bool(state.get("stale")),
            "gate": gate.get("status", "offen"), "updated_at": state.get("updated_at"),
        })
    total = len(tasks)
    # A5 (2027-01-01): status war 10,3 KB im Schnitt (alle States). Default: neueste 25;
    # verbose=true liefert alle.
    if not verbose and total > 25:
        tasks = sorted(tasks, key=lambda item: item.get("updated_at") or "", reverse=True)[:25]
    return {
        "ok": True, "op": "status", "count": total, "shown": len(tasks),
        "truncated": len(tasks) < total, "filter": wanted or None, "plan_id": plan_filter,
        "metrics": status_metrics(selected), "tasks": tasks,
    }


def _op_abort(args: dict) -> dict:
    def mutate(state: dict) -> dict:
        abort_state(state, str(args.get("reason") or ""))
        return {"task_id": state["task_id"], "status": state["status"]}

    result = update_state(*_resolve_task(args), mutate=mutate)
    return {"ok": True, "op": "abort", "task_id": result["task_id"], "status": result["status"]}


def _op_handoff(args: dict) -> dict:
    state = load_state(*_resolve_task(args))
    gate = (state.get("gates") or {}).get(state["stage"]) or {}
    history = state.get("history") or []
    lines = [
        f"# HANDOFF — {state['task_id']} ({now_iso()})",
        "",
        f"Stufe: {state['stage']} (Grade {state['grade']}, Status {state['status']})",
        f"Gate dieser Stufe: {gate.get('status', 'offen')}"
        + (f" — {gate.get('reason')}" if gate.get("reason") else ""),
        f"Stale: {state.get('stale')}" + (f" — {state.get('stale_reason')}" if state.get("stale_reason") else ""),
        f"Repo: {state.get('repo') or '-'}",
        f"Pfade: {', '.join(state.get('files') or []) or '-'}",
        f"verify: {state.get('verify') or '-'}",
    ]
    if history:
        last = history[-1]
        lines.append(f"Letzter Schritt: {last.get('from') or '-'} -> {last.get('to') or '-'} ({last.get('by')})")
    lines += ["", "Naechster Schritt: stage op=current, dann Gate/Advance wie angezeigt.", ""]
    path = task_dir(state) / "HANDOFF.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return {"ok": True, "op": "handoff", "path": str(path)}


def _op_cleanup(args: dict) -> dict:
    """Entfernt das Task-Worktree und den stage-Branch (nur nach done/abort)."""
    plan_id, task_id = _resolve_task(args)

    def mutate(state: dict) -> dict | bool:
        if state["status"] == "active":
            raise StageError("Task ist aktiv — cleanup erst nach done/abort")
        removed: list[str] = []
        wt = state.get("worktree")
        branch = state.get("worktree_branch") or ""
        main_repo = state.get("main_repo") or ""
        if main_repo and (wt or branch):
            if wt:
                wt_path = Path(str(wt))
                if wt_path.exists():
                    rc, out = git_cmd(main_repo, ["worktree", "remove", str(wt)])
                    if rc != 0 and wt_path.exists():
                        rc, out = git_cmd(main_repo, ["worktree", "remove", "--force", str(wt)])
                    if rc != 0 and wt_path.exists():
                        raise StageError(f"worktree nicht entfernbar: {(out or '').strip()[:200]}")
                else:
                    git_cmd(main_repo, ["worktree", "prune"])
                removed.append(str(wt))
            if branch:
                _, listing = git_cmd(main_repo, ["branch", "--list", branch])
                if (listing or "").strip():
                    rc, out = git_cmd(main_repo, ["branch", "-D", branch])
                    if rc != 0:
                        raise StageError(f"branch nicht entfernbar: {(out or '').strip()[:200]}")
        state["worktree"] = None
        state["worktree_branch"] = None
        return {"task_id": state["task_id"], "removed": removed}

    result = update_state(plan_id, task_id, mutate=mutate)
    return {"ok": True, "op": "cleanup", **result}


def _op_restart(args: dict) -> dict:
    """Startet einen abgebrochenen/erledigten Task neu; alte Dateien wandern nach archive-<ts>/."""
    plan_id, task_id = _resolve_task(args)
    state = load_state(plan_id, task_id)
    if state["status"] == "active":
        raise StageError(
            "Task ist noch aktiv — kein restart: zulaessig ist stage(op=advance) bis done "
            "(oder plan_complete), oder vorher stage(op=abort, reason=…)"
        )
    if state.get("worktree") and args.get("worktree"):
        _op_cleanup(args)
        state = load_state(plan_id, task_id)
    folder = task_dir(state)
    stamp = now_iso().replace(":", "").replace("-", "")
    archive = folder / f"archive-{stamp}"
    counter = 2
    while archive.exists():
        archive = folder / f"archive-{stamp}-{counter}"
        counter += 1
    restart_args = dict(args)
    restart_args["task_id"] = state["task_id"]
    if state.get("plan_id"):
        restart_args.setdefault("plan_id", state.get("plan_id"))
    restart_args.setdefault("grade", state.get("grade") or "M")
    restart_args.setdefault("goal", state.get("goal") or "")
    restart_args.setdefault("files", list(state.get("files") or []))
    restart_args.setdefault("globs", list(state.get("globs") or []))
    if not str(restart_args.get("verify") or "").strip():
        # 0.8.26/0.8.27 (R19-C3): Restart uebernimmt den aktuellen Plan-Befehl
        # (auch ein leeres verify) statt des archivierten State-Werts; der State
        # ist nur Fallback, wenn der Plan-Task nicht lesbar ist (None).
        plan_verify = _plan_verify_for(state.get("plan_id"), state["task_id"])
        restart_args["verify"] = (
            plan_verify if plan_verify is not None else (state.get("verify") or "")
        )
    restart_args.setdefault("repo", state.get("main_repo") or state.get("repo") or "")
    # R17-A7: Archivierung + Neustart unter dem Task-Lock (reentrant im Thread).
    with _locked(state_path(plan_id, state["task_id"])):
        try:
            archive.mkdir(parents=True)
            for item in list(folder.iterdir()):
                if item.name == ".lock" or item == archive:
                    continue
                item.replace(archive / item.name)
        except OSError as exc:
            raise StageError(f"restart-Archiv fehlgeschlagen: {exc}") from exc
        try:
            result = _op_start(restart_args)
        except Exception:
            # Rollback: nichts darf verloren gehen, wenn der Neustart nicht validiert.
            for item in list(archive.iterdir()):
                with contextlib.suppress(OSError):
                    item.replace(folder / item.name)
            with contextlib.suppress(OSError):
                archive.rmdir()
            raise
    result["restarted"] = True
    result["archived"] = str(archive)
    return result


_HANDLERS: dict[str, Any] = {
    "start": _op_start,
    "current": _op_current,
    "next": _op_next,
    "brief": _op_brief,
    "gate": _op_gate,
    "advance": _op_advance,
    "back": _op_back,
    "review": _op_review,
    "lesson": _op_lesson,
    "update": _op_update,
    "status": _op_status,
    "abort": _op_abort,
    "handoff": _op_handoff,
    "cleanup": _op_cleanup,
    "restart": _op_restart,
}


_ERROR_HINTS: list[tuple[str, str]] = [
    ("Kein Stage-State",
     "Plan-Task: plan_update (stage=true) legt den State an; manuell stage(op=start, {ctx}, grade=S|M|L); "
     "kind docs/research/analysis/spec/ops braucht keinen State (stage=false)."),
    ("Evidence ist stale",
     "Dateien seit dem Gate geaendert: stage(op=gate, {ctx}) erneut laufen lassen."),
    ("noch aktiv",
     "Erst stage(op=abort, {ctx}, reason=…) oder plan_complete, danach stage(op=restart, {ctx})."),
    ("State existiert bereits",
     "stage(op=status, {ctx}) fuer den Stand oder stage(op=abort, {ctx}, reason=…); kein Neustart ueber start."),
    ("reason fehlt fuer back",
     'stage(op=back, {ctx}, reason="<Grund>").'),
    ("op=update: mindestens eines",
     "stage(op=update, {ctx}, files=[...]) oder opt_out=true."),
]


def _error_call_context(work: Any) -> str:
    """Fertiges Args-Fragment (task_id/plan_id) fuer Korrektur-Hinweise."""
    data = work if isinstance(work, dict) else {}
    task = str(data.get("task_id") or "").strip() or "<task_id>"
    plan = str(data.get("plan_id") or "").strip()
    parts = [f"task_id={task}"]
    if plan:
        parts.append(f"plan_id={plan}")
    return ", ".join(parts)


def _enrich_stage_error(message: str, work: Any) -> str:
    """Haengt den konkreten Korrektur-Aufruf an bekannte Stage-Fehler (idempotent)."""
    if not isinstance(message, str) or "Hinweis:" in message:
        return message
    ctx = _error_call_context(work)
    low = message.lower()
    for needle, template in _ERROR_HINTS:
        if needle.lower() in low:
            return f"{message} — Hinweis: {template.format(ctx=ctx)}"
    return message


def _optout_info(work: dict, op: str) -> dict | None:
    """A3 (2027-01-01): Task hat bewusst kein Stage-Gate (OFF_KINDS / stage=false).

    Statt "Kein Stage-State ... erst stage(op=start)" (26x in 12 Tagen) antwortet der
    Aufruf ok:true mit Auskunft — der Agent soll nichts anlegen.
    """
    try:
        plan_id, task_id = _resolve_task(work)
    except StageError:
        return None
    if not plan_id:
        return None
    plan = None
    try:
        plan = _load_plan(plan_id)
    except StageError:
        return None
    plan = plan or {}
    tasks = plan.get("tasks") if isinstance(plan, dict) else None
    task = tasks.get(task_id) if isinstance(tasks, dict) else None
    if not isinstance(task, dict) or is_code_task(task):
        return None
    why = "stage=false" if task.get("stage") is False else f"kind={task.get('kind') or '-'}"
    return {
        "ok": True, "op": op, "task_id": task_id, "plan_id": plan_id,
        "stage": None, "status": "no_stage", "opted_out": True,
        "message": (
            f"Task {task_id!r} hat bewusst kein Stage-Gate ({why}) — nichts zu tun; "
            "weiter mit plan_complete."
        ),
    }


def stage_tool(args: dict, **kwargs: Any) -> str:
    """Tool-Handler: args = {"op": ..., ...}. Fehler kommen als JSON, nie als Traceback."""
    raw_op = args.get("op") if isinstance(args, dict) else None
    op = raw_op.strip() if isinstance(raw_op, str) else ""
    handler = _HANDLERS.get(op)
    if handler is None:
        return _dumps({
            "ok": False, "error": f"Unbekannter op {raw_op!r} (erlaubt: {', '.join(OPS)})",
        })
    work = dict(args) if isinstance(args, dict) else {}
    ctx_key = str(kwargs.get("conversation_id") or kwargs.get("session_id") or "").strip()
    if ctx_key and op != "start" and not str(work.get("task_id") or "").strip():
        try:
            bound, bound_state = _bound_active(ctx_key)
        except Exception as exc:  # noqa: BLE001 — Bindung kaputt = JSON-Fehler, kein Traceback
            return _dumps({
                "ok": False, "op": op,
                "error": f"Session-Bindung nicht lesbar: {type(exc).__name__}: {exc}",
            })
        if bound and bound_state is None and op != "status":
            # R17-A3: Session ist an einen erledigten/abgebrochenen Task gebunden —
            # NICHT auf den globalen active.json-Pointer (fremde Session) fallen.
            return _dumps({
                "ok": False, "op": op,
                "error": "Die Session ist an einen Task gebunden, der nicht mehr aktiv ist "
                         "(done/aborted) — task_id explizit angeben oder op=start.",
            })
        if bound and bound_state is not None:
            work_plan = str(work.get("plan_id") or "").strip()
            bound_plan = str(bound_state.get("plan_id") or "").strip()
            if work_plan and bound_plan and work_plan != bound_plan:
                # R17-A4: gebundene task_id nicht auf ein anderes plan_id anwenden.
                return _dumps({
                    "ok": False, "op": op,
                    "error": f"Die Session ist an Plan {bound_plan!r} gebunden, nicht an "
                             f"{work_plan!r} — task_id explizit angeben.",
                })
            work["task_id"] = bound_state["task_id"]
            if not work_plan and bound_plan:
                work["plan_id"] = bound_plan
    try:
        result = handler(work)
    except StageError as exc:
        message = str(exc)
        if message.startswith("Kein Stage-State"):
            opted = _optout_info(work, op)
            if opted is not None:
                return _dumps(opted)
        return _dumps({"ok": False, "op": op, "error": _enrich_stage_error(message, work)})
    except Exception as exc:
        return _dumps({"ok": False, "op": op, "error": f"{type(exc).__name__}: {exc}"})
    if ctx_key and result.get("ok") and op != "status":
        try:
            if op == "start":
                plan_id = result.get("plan_id") or work.get("plan_id")
                task_id = str(result.get("task_id") or work.get("task_id") or "")
            else:
                plan_id, task_id = _resolve_task(work)
            bind_session((kwargs.get("conversation_id"), kwargs.get("session_id")), plan_id, task_id)
        except StageError:
            pass
    return _dumps(result)


# ─── Plan-Follow-Bruecke: Grade, Lebenszyklus, Auswertung ────────────────────

# kind-Werte, die Code-Arbeit sind -> Stage automatisch an (auch ohne verify).
CODE_KINDS: frozenset[str] = frozenset({
    "feature", "fix", "bugfix", "refactor", "refactoring", "code", "implementation",
    "test", "testing", "release", "deploy", "infrastructure",
})
# kind-Werte, die ohne Stage laufen (Opt-out per Konvention).
OFF_KINDS: frozenset[str] = frozenset({
    "docs", "documentation", "research", "analysis", "spec", "ops",
    "review", "plan", "report",
})


def grade_for_task(task: dict) -> str:
    """Plan-Task -> Grade (S/M/L)."""
    return _grade_from_plan_task(task)


def is_code_task(task: dict) -> bool:
    """Entscheidet, ob fuer einen Task automatisch ein Stage-State entsteht.

    Opt-out-Regel (Entscheidung 2026-12-20):
      * task["stage"] is False        -> nie
      * kind in OFF_KINDS             -> nie (docs/research/analysis/spec/ops)
      * kind in CODE_KINDS            -> ja
      * kind fehlt/unbekannt          -> nur mit nicht-leerem verify
        (ein Task ohne verify ist nicht Gate-faehig und wuerde sonst am
        verify-Gate haengenbleiben)
    """
    if not isinstance(task, dict):
        return False
    if task.get("stage") is False:
        return False
    kind = str(task.get("kind") or "").strip().lower()
    if kind in OFF_KINDS:
        return False
    if kind in CODE_KINDS:
        return True
    return bool(str(task.get("verify") or "").strip())


def _stage_path(plan_id: str | None, task_id: str) -> Path:
    validate_ids(plan_id, task_id)
    if not str(task_id or "").strip():
        raise StageError("task_id fehlt")
    return state_path(plan_id, str(task_id))


def _plan_running_ids(plan: dict | None) -> set[str]:
    """Task-IDs, die laut plan_follow laufen: current_task + alle status=in_progress."""
    if not isinstance(plan, dict):
        return set()
    ids: set[str] = set()
    current = str(plan.get("current_task") or "").strip()
    if current:
        ids.add(current)
    tasks = plan.get("tasks")
    if isinstance(tasks, dict):
        for tid, task in tasks.items():
            if isinstance(task, dict) and task.get("status") == "in_progress":
                ids.add(str(tid))
    return ids


def _no_repo_gate_passed(state: dict) -> bool:
    """True, solange kein repo-abhaengiges Gate (implement/verify/review/release) gruen ist."""
    if int(state.get("backs") or 0) > 0:
        return False
    gates = state.get("gates") or {}
    passed = {
        str(name) for name, entry in gates.items()
        if isinstance(entry, dict) and entry.get("status") == "pass"
    }
    return passed <= {"understand", "design"}


def _untouched_state(state: dict) -> bool:
    """Aktiver State ohne jeden gruenen Gate-Lauf und ohne Steuer-Ereignisse (demotierbar)."""
    if not _no_repo_gate_passed(state):
        return False
    if any(isinstance(e, dict) and e.get("status") == "pass" for e in (state.get("gates") or {}).values()):
        return False
    allowed = {"start", "repair", "lead", "activate", "lifecycle"}
    return all(
        str(entry.get("by") or "") in allowed
        for entry in (state.get("history") or [])
        if isinstance(entry, dict)
    )


def _has_activate_marker(state: dict) -> bool:
    return any(
        isinstance(entry, dict) and str(entry.get("by") or "") == "activate"
        for entry in (state.get("history") or [])
    )


def _sync_active_pointer(state: dict) -> None:
    """active.json (Fallback-Pointer) auf einen aktiven State synchronisieren."""
    try:
        _sync_active(state)
    except Exception:  # noqa: BLE001 — Pointer ist Komfort, nie blockierend
        logger.debug("stage_bridge: active.json nicht synchronisiert", exc_info=True)


def write_briefing(state: dict, folder: Path) -> None:
    """BRIEFING.md atomar schreiben (Komfort, nie blockierend)."""
    try:
        path = folder / "BRIEFING.md"
        tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
        tmp.write_text(render_brief(state), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:  # noqa: BLE001 — Briefing ist Komfort, nie blockierend
        logger.warning("stage_bridge: BRIEFING.md nicht geschrieben: %s", exc)


def ensure_stage_state(
    plan_id: str | None,
    task: dict,
    *,
    repo: str = "",
    load_plan=None,
    git_head_fn=None,
    guard=None,
) -> dict | None:
    """Legt fuer einen Code-Task den initialen Stage-State an (idempotent)."""
    if not is_code_task(task):
        return None
    task_id = str(task.get("id") or task.get("task_id") or "").strip()
    if not task_id:
        raise StageError("Task ohne id — kann keinen Stage-State anlegen")
    path = _stage_path(plan_id, task_id)
    if guard is not None:
        guard(path)
    head_fn = git_head_fn or git_head
    loader = load_plan or (lambda _pid: None)
    pre_repo = ""
    if not path.exists():
        pre_repo = resolve_repo(repo, task)
        if not pre_repo:
            logger.warning(
                "stage_bridge: Task %r uebersprungen — kein Repo aufloesbar (repo/files/verify)",
                task_id,
            )
            return None
    with _locked(path):
        # R18-A6: Altversion (v0) vor dem Reparatur-Write als .bak.v<N> sichern —
        # read_state_file migriert nur in-memory, _write_unlocked haette die
        # Altdatei ohne Backup ueberschrieben (R17-A9-Luecke im Repair-Pfad).
        raw_before = ""
        version_before = STATE_VERSION
        if path.exists():
            try:
                raw_before = path.read_text(encoding="utf-8")
                parsed_before = json.loads(raw_before)
                if isinstance(parsed_before, dict):
                    version_before = state_version(parsed_before)
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                raw_before = ""
        existing = read_state_file(path)
        if existing is not None:
            if isinstance(existing, dict):
                repaired = repair_existing_state(existing, repo, task, git_head_fn=head_fn)
                briefing_stale = False
                if repaired is not None:
                    try:
                        validate_state(repaired)
                    except StageError as exc:
                        logger.warning("stage_bridge: Reparatur verworfen (%s): %s", task_id, exc)
                    else:
                        schreibbar = True
                        if raw_before and version_before != STATE_VERSION:
                            backup = path.with_name(f"{path.name}.bak.v{version_before}")
                            try:
                                backup.write_text(raw_before, encoding="utf-8")
                            except OSError as exc:
                                schreibbar = False
                                logger.warning(
                                    "stage_bridge: Backup %s fehlgeschlagen (%s) — Reparatur "
                                    "nicht geschrieben", backup, exc,
                                )
                        if schreibbar:
                            _write_unlocked(repaired, path)
                            existing = repaired
                            briefing_stale = True
                if briefing_stale or not (path.parent / "BRIEFING.md").exists():
                    write_briefing(existing, path.parent)
            return existing
        task_repo = pre_repo or resolve_repo(repo, task)
        if not task_repo:
            logger.warning(
                "stage_bridge: Task %r uebersprungen — kein Repo aufloesbar (repo/files/verify)",
                task_id,
            )
            return None
        plan = loader(plan_id)
        desired_status = (
            "active" if plan is None or task_id in _plan_running_ids(plan) else "pending"
        )
        state = create_state(
            task_id,
            plan_id=plan_id,
            grade=grade_for_task(task),
            goal=str(task.get("name") or ""),
            files=_normalize_files(str_list(task.get("files")), task_repo),
            globs=str_list(task.get("globs")),
            verify=str(task.get("verify") or ""),
            repo=task_repo,
            status=desired_status,
            base_head=head_fn(task_repo) if desired_status == "active" else None,
        )
        _write_unlocked(state, path)
        write_briefing(state, path.parent)
    return state


def sync_stage_state(
    plan_id: str | None,
    task: dict,
    *,
    repo: str = "",
    sync_active: bool = True,
    load_plan=None,
    git_head_fn=None,
    guard=None,
) -> dict | None:
    """Uebernimmt Aenderungen des Plan-Tasks monoton in einen vorhandenen Stage-State."""
    if not isinstance(task, dict):
        return None
    task_id = str(task.get("id") or task.get("task_id") or "").strip()
    if not task_id:
        return None
    path = _stage_path(plan_id, task_id)
    if not path.exists():
        return None
    existing = read_state_file(path)
    if not isinstance(existing, dict):
        return None
    head_fn = git_head_fn or git_head
    loader = load_plan or (lambda _pid: None)
    task_repo = str(task.get("repo") or "") or str(repo or "")
    repo_for_norm = task_repo or str(existing.get("repo") or "")
    files = _normalize_files(str_list(task.get("files")), repo_for_norm)
    globs = str_list(task.get("globs"))
    verify = str(task.get("verify") or "")
    goal = str(task.get("name") or task.get("goal") or "")
    grade = grade_for_task(task)
    opt_out = not is_code_task(task)
    result: dict[str, Any] = {}

    def mutate(cand: dict) -> bool:
        revived = False
        history = cand.get("history") or []
        last = history[-1] if isinstance(history, list) and history else None
        if (
            not opt_out
            and cand.get("status") == "aborted"
            and isinstance(last, dict)
            and last.get("by") == "opt_out"
            and str(last.get("reason") or "").startswith("opt-out (sync)")
        ):
            plan_obj = loader(plan_id)
            running = True if plan_obj is None else task_id in _plan_running_ids(plan_obj)
            cand["status"] = "active" if running else "pending"
            if running and not cand.get("base_head"):
                cand["base_head"] = head_fn(cand.get("repo") or repo)
            cand.setdefault("history", []).append({
                "at": now_iso(), "by": "reactivate", "from": None,
                "to": cand.get("stage"), "reason": "opt-out aufgehoben",
            })
            revived = True
        res = apply_update(
            cand, files=files, globs=globs, verify=verify, goal=goal,
            grade=grade, opt_out=opt_out, by="sync",
        )
        result.clear()
        result.update({
            "changed": revived or bool(res.get("changed")),
            "applied": (["reactivate"] if revived else []) + list(res.get("applied") or []),
            "ignored": list(res.get("ignored") or []),
        })
        return bool(result.get("changed"))

    updated = mutate_state_file(path, mutate, guard=guard, sync_active=sync_active)
    if updated is None:
        return None
    if result.get("changed"):
        try:
            (path.parent / "BRIEFING.md").write_text(render_brief(updated), encoding="utf-8")
        except Exception:  # noqa: BLE001 — Briefing-Refresh ist best-effort
            logger.debug("stage_bridge: BRIEFING nach sync nicht geschrieben", exc_info=True)
    return result


def activate_plan(
    plan_id: str | None,
    repo: str = "",
    sync_active: bool = True,
    *,
    load_plan=None,
    git_head_fn=None,
    ensure_fn=None,
    guard=None,
) -> list[str]:
    """Aktiviert Stage-States passend zum Plan-Task-Lebenszyklus (idempotent)."""
    if not plan_id:
        return []
    loader = load_plan or (lambda _pid: None)
    head_fn = git_head_fn or git_head
    ensure = ensure_fn or ensure_stage_state
    plan = loader(plan_id)
    if plan is None:
        return []
    tasks = plan.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        return []
    active_ids = _plan_running_ids(plan)
    tids = list(tasks)
    base = data_dir() / plan_id
    if base.is_dir():
        for child in base.iterdir():
            if child.is_dir() and child.name not in tids and (child / "state.json").is_file():
                tids.append(child.name)
    activated: list[str] = []
    for tid in tids:
        task = tasks.get(tid)
        try:
            if tid in active_ids and isinstance(task, dict) and is_code_task({**task, "id": task.get("id") or tid}):
                task_full = {**task, "id": task.get("id") or tid}
                if ensure(plan_id, task_full, repo=repo) is None:
                    continue

                def activate(cand: dict) -> bool:
                    changed = False
                    recompute_fp = False
                    reason = ""
                    if cand.get("status") == "pending":
                        cand["status"] = "active"
                        cand["base_head"] = head_fn(cand.get("repo") or repo)
                        recompute_fp = bool(cand.get("gate_fingerprint"))
                        reason = "Task-Start"
                        changed = True
                    elif cand.get("status") == "active" and not _has_activate_marker(cand):
                        if _no_repo_gate_passed(cand):
                            head = head_fn(cand.get("repo") or repo)
                            if head and cand.get("base_head") != head:
                                cand["base_head"] = head
                                recompute_fp = bool(cand.get("gates") and cand.get("gate_fingerprint"))
                                reason = f"Legacy-base_head -> {head[:8]}"
                            else:
                                reason = "Task-Start bestaetigt"
                        else:
                            reason = "Task-Start (Gate bereits gruen, base_head unveraendert)"
                        changed = True
                    if not changed:
                        return False
                    cand.setdefault("history", []).append({
                        "at": now_iso(), "by": "activate", "from": None,
                        "to": cand.get("stage"), "reason": reason,
                    })
                    if recompute_fp:
                        fp = tree_fingerprint(
                            cand.get("repo") or "", cand.get("files") or [],
                            cand.get("globs") or [], cand.get("base_head"),
                        )
                        cand["gate_fingerprint"] = fp
                        for entry in (cand.get("gates") or {}).values():
                            if isinstance(entry, dict) and "fingerprint" in entry:
                                entry["fingerprint"] = fp
                    return True

                updated = mutate_state_file(
                    _stage_path(plan_id, tid), activate, guard=guard, sync_active=sync_active
                )
                if updated and updated.get("status") == "active":
                    activated.append(tid)
            else:
                def demote(cand: dict) -> bool:
                    if cand.get("status") == "active" and _untouched_state(cand):
                        cand["status"] = "pending"
                        cand["base_head"] = None
                        cand.pop("session_id", None)
                        cand.setdefault("history", []).append({
                            "at": now_iso(), "by": "lifecycle", "from": "active",
                            "to": "pending", "reason": "Task nicht aktuell",
                        })
                        return True
                    return False

                mutate_state_file(
                    _stage_path(plan_id, tid), demote, guard=guard, sync_active=sync_active
                )
        except Exception as exc:  # noqa: BLE001 — ein kaputter Task blockiert den Plan nicht
            logger.warning("stage_bridge: activate_plan %r: %s", tid, exc)
    if activated and sync_active:
        current = str(plan.get("current_task") or "")
        primary = current if current in activated else activated[0]
        try:
            pointer = read_state_file(_stage_path(plan_id, primary))
            if pointer is not None and pointer.get("status") == "active":
                _sync_active_pointer(pointer)
        except Exception:  # noqa: BLE001 — Pointer-Sync ist best-effort
            logger.debug("stage_bridge: active.json Sync (%s) fehlgeschlagen", primary, exc_info=True)
    return activated


def stage_summary(state: dict) -> dict:
    """Kompakte Auswertung eines Stage-States fuer Banner und Blockade-Texte."""
    stages = list(state.get("stages") or [])
    stage = str(state.get("stage") or "")
    index = stages.index(stage) + 1 if stage in stages else 0
    gate_entry = (state.get("gates") or {}).get(stage) or {}
    gate = str(gate_entry.get("status") or "offen") if isinstance(gate_entry, dict) else "offen"
    status = str(state.get("status") or "")
    return {
        "task_id": str(state.get("task_id") or ""),
        "plan_id": state.get("plan_id"),
        "grade": state.get("grade"),
        "stage": stage,
        "index": index,
        "total": len(stages),
        "status": status,
        "stale": bool(state.get("stale")),
        "gate": gate,
        "done": status == "done",
    }


def next_step(state: dict) -> str:
    """Naechster stage-Op fuer den aktuellen Zustand."""
    if str(state.get("status") or "") != "active":
        return str(state.get("status") or "done")
    summary = stage_summary(state)
    if summary["gate"] == "pass" and not summary["stale"]:
        return "advance"
    return "gate"


def stage_banner_line(state: dict) -> str:
    """Ein-Zeilen-Banner (identisches Format wie stage.brief.banner_text)."""
    summary = stage_summary(state)
    stale = " STALE" if summary["stale"] else ""
    return (
        f"[STAGE {summary['index']}/{summary['total']} {summary['stage']}] gate: {summary['gate']}{stale} | "
        f"task: {summary['task_id']} | naechster: stage op={next_step(state)} task_id={summary['task_id']}"
    )


def stage_block_reason(state: dict | None) -> str | None:
    """Blockade-Text fuer plan_complete oder None, wenn der Abschluss erlaubt ist."""
    if state is None:
        return None
    status = str(state.get("status") or "")
    if status in ("done", "aborted"):
        return None
    if status == "pending":
        return (
            f"Stage-Gate pending: Task {state.get('task_id')!r} ist nicht der aktuelle Plan-Task "
            "(Status pending). Abschluss erst, wenn der Task aktiv ist "
            "(current_task/in_progress in plan_follow)."
        )
    summary = stage_summary(state)
    stale = " (stale: Datei seit dem Gate geaendert)" if summary["stale"] else ""
    scope = f", plan_id={summary['plan_id']}" if summary.get("plan_id") else ""
    red = ""
    if summary["gate"] == "fail":
        red = " Rotes Gate: Ursache fixen und stage(op=gate) erneut, oder stage(op=back, task_id=…, reason=…)."
    return (
        f"Stage-Gate offen: Task {summary['task_id']!r} steht auf Stufe "
        f"{summary['index']}/{summary['total']} {summary['stage']!r} "
        f"(Gate: {summary['gate']}{stale}). Abschluss erst nach gruenem Gate und letzter Stufe. "
        f"Naechster Schritt: stage(op={next_step(state)}, task_id={summary['task_id']}{scope}).{red} "
        "Nicht-Code-Tasks: kind in docs/research/analysis/spec/ops/review/plan/report oder stage=false beim Anlegen."
    )


def is_stage_blocking(state: dict | None) -> bool:
    """True, wenn der Stage-State den Abschluss blockiert."""
    return stage_block_reason(state) is not None
