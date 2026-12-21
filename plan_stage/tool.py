"""Dispatcher `stage` — ein Tool, Ops als Enum (deferred geladen)."""

from __future__ import annotations

import contextlib
import hashlib
import json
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
    run_gate,
    tree_fingerprint,
)
from .gates import (
    normalize_files as _normalize_files,
)
from .paths import data_dir, plans_dir, state_path, task_dir
from .state import (
    BACK_LIMIT,
    StageError,
    add_history,
    apply_update,
    bind_session,
    bump_counter,
    create_state,
    list_states,
    load_active,
    load_state,
    now_iso,
    record_gate_telemetry,
    save_state,
    status_metrics,
    update_state,
    validate_ids,
)
from .state import (
    abort as abort_state,
)
from .state import (
    advance as advance_state,
)

OPS = (
    "start", "current", "next", "brief", "gate", "advance", "back", "review", "lesson",
    "update", "status", "abort", "handoff", "cleanup", "restart",
)

STAGE_SCHEMA = {
    "name": "stage",
    "description": (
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
        raise StageError(f"State existiert bereits fuer {task_id!r} — stage op=status/abort")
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
    save_state(state)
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


def _op_gate(args: dict) -> dict:
    plan_id, task_id = _resolve_task(args)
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
            review_digest = hashlib.sha1(review_text.encode("utf-8")).hexdigest()[:12]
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
        # p1f: Grade S laeuft bei gruenem Gate automatisch weiter (kein
        # manuelles advance). M/L bleiben manuell — dort ist der Stufenwechsel
        # der gewollte Kontext-Rollover.
        auto_advanced = False
        if (
            final_entry["status"] == "pass"
            and not fresh.get("stale")
            and str(fresh.get("grade") or "") == "S"
            and fresh.get("status") == "active"
        ):
            advance_state(fresh)
            auto_advanced = True
        return {
            "entry": final_entry, "task_id": fresh["task_id"],
            "stage": fresh["stage"], "stage_before": stage,
            "task_status": fresh["status"], "auto_advanced": auto_advanced,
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
    else:
        next_hint = "Ursache fixen, Gate erneut"
    return {
        "ok": True, "op": "gate", "task_id": result["task_id"], "stage": result["stage"],
        "status": entry["status"], "reason": entry["reason"], "evidence": entry["evidence"],
        "duration_s": entry.get("duration_s"),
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
        raise StageError("reason fehlt fuer back")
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
    _write_brief(state)
    hint = _next_hint(state)
    return {
        "ok": True, "op": "back", "task_id": result["task_id"],
        "stage": result["stage"], "backs": result["backs"], "forced": result["forced"],
        "reason": reason, "deliverable": hint["deliverable"], "next": hint["next"],
        "next_op": hint["next_op"],
    }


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
    return {
        "ok": True, "op": "review", "task_id": state["task_id"], "stage": state["stage"],
        "files": digest["files"], "diff_bytes": digest["bytes"], "truncated": digest["truncated"],
        "prompt": str(path), "nonce": nonce, "delegate_block": block,
    }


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
    return {
        "ok": True, "op": "status", "count": len(tasks),
        "filter": wanted or None, "plan_id": plan_filter,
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
        raise StageError("Task ist noch aktiv — kein restart (erst abort oder abschliessen)")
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
    restart_args.setdefault("verify", state.get("verify") or "")
    restart_args.setdefault("repo", state.get("main_repo") or state.get("repo") or "")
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
        bound = load_active(ctx_key)
        if bound:
            work["task_id"] = bound["task_id"]
            if not work.get("plan_id") and bound.get("plan_id"):
                work["plan_id"] = bound["plan_id"]
    try:
        result = handler(work)
    except StageError as exc:
        return _dumps({"ok": False, "op": op, "error": str(exc)})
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
