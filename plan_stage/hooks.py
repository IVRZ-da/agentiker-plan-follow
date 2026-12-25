"""Hooks (warn-Modus): Banner, pre_verify-Nudge, stale nach Edits. Nie werfen, schnell."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from .brief import banner_text
from .gates import allowed, check_gate, filter_skipped, load_config, tree_fingerprint
from .paths import task_dir
from .state import (
    active_states,
    bump_counter,
    load_active,
    now_iso,
    record_gate_telemetry,
    update_state,
)

EDIT_TOOLS = frozenset({"patch", "write_file", "code_edit", "delete_file"})
_PATH_KEYS = ("path", "file_path", "file", "filename", "target_path")
_LIST_PATH_KEYS = ("paths", "files", "file_paths")


def _arg_paths(args: Any) -> list[str]:
    """Pfadangaben aus den Tool-Args (patch/write_file/code_edit ...), leer wenn unbekannt."""
    if not isinstance(args, dict):
        return []
    out: list[str] = []
    for key in _PATH_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            out.append(value.strip())
    for key in _LIST_PATH_KEYS:
        value = args.get(key)
        if isinstance(value, (list, tuple)):
            out.extend(str(item).strip() for item in value if str(item).strip())
    return out


def _rel_in_repo(repo: str, path_text: str) -> str | None:
    """Repo-relativer Pfad oder None, wenn der Pfad ausserhalb des Task-Repos liegt."""
    if not repo:
        return None
    try:
        cand = Path(path_text)
        if not cand.is_absolute():
            cand = Path(repo) / cand
        return cand.resolve().relative_to(Path(repo).resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _matches_changes(state: dict, changed_paths: Any) -> bool:
    files = state.get("files") or []
    globs = state.get("globs") or []
    if not changed_paths:
        return True
    if not files and not globs:
        return True
    repo = state.get("repo") or ""
    if repo:
        changed_paths = filter_skipped([str(p) for p in changed_paths], repo)
        if not changed_paths:
            return False
    for path in changed_paths:
        text = str(path)
        if text in files or any(fnmatch.fnmatch(text, glob) for glob in globs):
            return True
    return False


def _session_key(kwargs: dict) -> str:
    return str(kwargs.get("conversation_id") or kwargs.get("session_id") or "").strip()


def on_pre_llm_call(**kwargs: Any) -> str | None:
    """Ein-Zeilen-Banner fuer den aktiven Task (<= 80 Token)."""
    try:
        state = load_active(_session_key(kwargs))
        if not state:
            return None
        if load_config(state.get("repo")).get("strictness") == "off":
            return None
        # Phase 1 (docs/STAGE_BRIDGE.md, p1e): plan-gebundene States zeigt der
        # plan_follow-Banner (dortige Stage-Zeile) — hier kein zweites Banner.
        if state.get("plan_id"):
            return None
        return banner_text(state)
    except Exception:
        return None


def on_pre_verify(**kwargs: Any) -> dict | None:
    """Nudge, wenn nach Edits das Gate der gerade offenen Stufe fehlt/rot ist."""
    try:
        state = load_active(_session_key(kwargs))
        if not state:
            return None
        cfg = load_config(state.get("repo"))
        if cfg.get("strictness") == "off":
            return None
        stage = state.get("stage")
        if stage not in ("implement", "verify"):
            return None
        if not _matches_changes(state, kwargs.get("changed_paths")):
            return None
        gate = (state.get("gates") or {}).get(stage) or {}
        if gate.get("status") == "pass" and not state.get("stale"):
            return None
        status = gate.get("status", "offen")
        message = (
            f"Stage-Gate: Stufe {stage!r} ist offen (status={status}). "
            "stage(op=gate) laufen lassen, bei gruenem Gate stage(op=advance)."
        )
        if cfg.get("strictness") == "enforce":
            return {"decision": "block", "reason": message}
        return {"action": "continue", "message": message}
    except Exception:
        return None


def _candidates(primary: dict | None, include_all: bool = False) -> list[dict]:
    """Primaeres (gebundenes) State zuerst; mit Pfadangaben zusaetzlich alle aktiven Tasks."""
    pool = [primary, *active_states()] if include_all else [primary]
    out: list[dict] = []
    seen: set[tuple[str | None, str]] = set()
    for state in pool:
        if not state:
            continue
        ident = (state.get("plan_id"), str(state.get("task_id")))
        if ident in seen:
            continue
        seen.add(ident)
        out.append(state)
    return out


def on_post_tool_call(**kwargs: Any) -> None:
    """Nach Datei-Edits wird eine vorhandene verify-Evidence stale."""
    try:
        tool = str(kwargs.get("tool_name") or "")
        if tool not in EDIT_TOOLS:
            return None
        paths = _arg_paths(kwargs.get("args"))
        for state in _candidates(load_active(_session_key(kwargs)), include_all=bool(paths)):
            if not state:
                continue
            plan_id = state.get("plan_id")
            task_id = str(state.get("task_id") or "")

            def mutate(fresh: dict) -> Any:
                if fresh.get("stale"):
                    return False
                if load_config(fresh.get("repo")).get("strictness") == "off":
                    return False
                verify = (fresh.get("gates") or {}).get("verify") or {}
                if verify.get("status") != "pass":
                    return False
                # Pfad-Scoping: fremde Edits duerfen den Task nicht stale machen.
                # Ohne Pfadangaben in den Args konservativ markieren (P1-Verhalten).
                if paths:
                    repo = fresh.get("repo") or ""
                    files = fresh.get("files") or []
                    globs = fresh.get("globs") or []
                    has_decl = bool(files or globs)
                    relevant_paths = [
                        rel for rel in (_rel_in_repo(repo, raw) for raw in paths) if rel is not None
                    ]
                    relevant_paths = filter_skipped(relevant_paths, repo)
                    relevant = False
                    for rel in relevant_paths:
                        relevant = relevant or (allowed(rel, files, globs) if has_decl else True)
                    if not relevant:
                        return False
                fresh["stale"] = True
                fresh["stale_reason"] = f"Datei-Edit via {tool} nach dem verify-Gate"
                return True

            try:
                update_state(plan_id, task_id, mutate)
            except Exception:
                continue
    except Exception:
        return None
    return None


def _extract_review(summary: str) -> dict | None:
    """Letztes gueltiges JSON-Review-Objekt aus der Subagent-Antwort (Codefences/Text tolerant)."""
    decoder = json.JSONDecoder()
    found: dict | None = None
    idx = 0
    while True:
        start = summary.find("{", idx)
        if start == -1:
            break
        try:
            data, end = decoder.raw_decode(summary, start)
        except ValueError:
            idx = start + 1
            continue
        if isinstance(data, dict) and "verdict" in data:
            found = data
            idx = end
        else:
            idx = start + 1
    return found


def on_subagent_stop(**kwargs: Any) -> None:
    """Review-Antwort eines Subagenten (JSON + Nonce) -> REVIEW.md, state.review, review-Gate."""
    try:
        data = _extract_review(str(kwargs.get("child_summary") or ""))
        if not data:
            return None
        token = str(data.get("verdict") or "").strip().lower()
        if token not in ("pass", "changes"):
            return None
        nonce = str(data.get("nonce") or data.get("review_nonce") or "").strip()
        if not nonce:
            return None
        key = str(
            kwargs.get("parent_session_id") or kwargs.get("session_id") or kwargs.get("conversation_id") or ""
        )
        pool = [load_active(key), *active_states()]
        state: dict | None = None
        seen: set[tuple[str | None, str]] = set()
        for cand in pool:
            if not cand:
                continue
            ident = (cand.get("plan_id"), str(cand.get("task_id")))
            if ident in seen:
                continue
            seen.add(ident)
            if cand.get("status") != "active" or cand.get("stage") != "review":
                continue
            expected = str((cand.get("pending_review") or {}).get("nonce") or "").strip()
            if expected and nonce == expected:
                state = cand
                break
        if state is None:
            return None
        findings = data.get("findings") if isinstance(data.get("findings"), list) else []

        def mutate(fresh: dict) -> Any:
            if fresh.get("status") != "active" or fresh.get("stage") != "review":
                return False
            expected_nonce = str((fresh.get("pending_review") or {}).get("nonce") or "").strip()
            if not expected_nonce or nonce != expected_nonce:
                return False
            lines = [
                f"# REVIEW — {fresh['task_id']} (frischer Kontext, Subagent)", "",
                f"## Verdict: {token}", "",
            ]
            if findings:
                for item in findings[:50]:
                    if isinstance(item, dict):
                        lines.append(
                            f"- {item.get('file', '-')}:{item.get('line', '?')} "
                            f"[{item.get('severity', '-')}] {item.get('text', '')}"
                        )
            else:
                lines.append("Keine Findings.")
            path = task_dir(fresh) / "REVIEW.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            review_text = "\n".join(lines) + "\n"
            path.write_text(review_text, encoding="utf-8")
            started = time.monotonic()
            status, reason, evidence = check_gate(fresh, "review")
            duration_s = round(time.monotonic() - started, 3)
            entry = {"status": status, "reason": reason, "evidence": evidence, "at": now_iso(),
                     "by": "subagent_stop", "duration_s": duration_s}
            if status == "pass":
                fingerprint = tree_fingerprint(
                    fresh.get("repo") or "",
                    fresh.get("files") or [],
                    fresh.get("globs") or [],
                    fresh.get("base_head"),
                )
                entry["fingerprint"] = fingerprint
                fresh["gate_fingerprint"] = fingerprint
            bump_counter(fresh, "gates_pass" if status == "pass" else "gates_fail")
            record_gate_telemetry(fresh, "review", status, reason, duration_s, evidence)
            if token == "changes":
                bump_counter(fresh, "review_changes")
            fresh.setdefault("gates", {})["review"] = entry
            fresh["review_counted"] = {
                "digest": hashlib.sha1(review_text.encode("utf-8"), usedforsecurity=False).hexdigest()[:12],
                "verdict": token, "at": now_iso(),
            }
            fresh["review"] = {
                "verdict": token, "findings": len(findings), "source": "subagent_stop",
                "at": now_iso(),
            }
            fresh["pending_review"] = None
            return True

        update_state(state.get("plan_id"), str(state.get("task_id") or ""), mutate)
    except Exception:
        return None
    return None
