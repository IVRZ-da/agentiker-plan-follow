"""plugin_api.py — FastAPI Router fuer den plan_follow-Dashboard-Tab.

Vom Hermes-Dashboard gemountet unter /api/plugins/agentiker-plan-follow/*.
Read-only: liest Plan-JSONs, Stage-States, Sessions/Locks und Roadmaps,
schreibt nichts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger("plan-follow-dashboard")

router = APIRouter(tags=["plan-follow"])

# plan_id landet im Dateinamen und (bei der Prefix-Suche) in einem glob-Muster.
# Nur harmlose Zeichen zulassen, ".." ausschliessen: sonst liest
# GET /plans/../../../etc/passwd beliebige JSON-Dateien (Bughunt R15-C15).
_SAFE_PLAN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_OPEN_TASK_STATUSES = ("pending", "in_progress", "blocked")
_FINISHED_PLAN_STATUSES = ("completed", "done", "aborted", "cancelled", "canceled")
_VALID_SCOPES = ("open", "finished", "archived", "all")
_VALID_SORTS = ("updated", "created", "progress", "plan_id", "goal")
_SOON_DAYS = 7
_CACHE_MAX = 800
_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


def _get_plans_dir() -> Path:
    """Plans-Verzeichnis, das auch der Rest des Plugins benutzt.

    Vorher hartkodiert auf ~/.hermes/plans: PLAN_FOLLOW_PLANS_DIR und ein
    gepatchtes plan_core.PLANS_DIR (Tests, mehrere Instanzen) wurden ignoriert
    (Bughunt R15-C15).
    """
    env = os.environ.get("PLAN_FOLLOW_PLANS_DIR")
    if env:
        return Path(env)
    for name in ("plan_follow.plan_core", "plan_core"):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "PLANS_DIR", None):
            return Path(mod.PLANS_DIR)
    for name, mod in list(sys.modules.items()):
        if name.endswith("plan_core") and getattr(mod, "PLANS_DIR", None):
            return Path(mod.PLANS_DIR)
    return Path.home() / ".hermes" / "plans"


def _get_archive_dir() -> Path:
    env = os.environ.get("PLAN_FOLLOW_ARCHIVE_DIR")
    if env:
        return Path(env)
    return _get_plans_dir() / "archived"


def _get_shared_dir() -> Path:
    env = os.environ.get("PLAN_FOLLOW_SHARED_DIR")
    if env:
        return Path(env)
    return Path.home() / ".hermes" / "shared"


def _get_roadmaps_dir() -> Path:
    env = os.environ.get("PLAN_FOLLOW_ROADMAPS_DIR")
    if env:
        return Path(env)
    for name in ("plan_follow.plan_core", "plan_core"):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "ROADMAPS_DIR", None):
            return Path(mod.ROADMAPS_DIR)
    return Path.home() / ".hermes" / "roadmaps"


def _safe_plan_path(plans_dir: Path, plan_id: str) -> Path:
    """Loest plan_id zu einer Datei INNERHALB von plans_dir auf."""
    if not plan_id or not _SAFE_PLAN_ID.match(plan_id) or ".." in plan_id:
        raise HTTPException(status_code=400, detail="ungueltige plan_id")

    root = plans_dir.resolve()
    candidate = (plans_dir / f"{plan_id}.json")
    target: Path | None = candidate if candidate.exists() else None
    if target is None:
        # Prefix-Fallback nur bei EINDEUTIGEM Treffer, dessen Inhalt zur
        # angefragten plan_id passt. Bisher lieferte ein geloeschter Plan
        # einfach den naechsten mit gleichem Prefix und HTTP 200 (Bughunt R16-C8).
        treffer = sorted(plans_dir.glob(f"{plan_id}*.json"))
        if len(treffer) == 1:
            try:
                inhalt = json.loads(treffer[0].read_text(encoding="utf-8"))
            except (OSError, ValueError):
                inhalt = {}
            if str(inhalt.get("plan_id") or treffer[0].stem) == plan_id:
                target = treffer[0]

    if target is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found")

    resolved = target.resolve()
    if resolved != root and root not in resolved.parents:
        # Symlink oder Pfad-Ausbruch — nach aussen wie "nicht gefunden".
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found")
    return resolved


def _stage_bridge():
    """plan_stage_bridge aus den geladenen Modulen (None, wenn nicht importierbar)."""
    for name in ("plan_follow.plan_stage_bridge", "plan_stage_bridge"):
        mod = sys.modules.get(name)
        if mod is not None:
            return mod
    import importlib

    for name in ("plan_follow.plan_stage_bridge", "plan_stage_bridge"):
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
        except Exception as exc:
            logger.warning("plan-follow-dashboard: plan_stage_bridge (%s) nicht ladbar: %s", name, exc)
            return None
    logger.warning("plan-follow-dashboard: plan_stage_bridge nicht importierbar — keine Stage-Daten")
    return None


def _stage_info(plan_id: str, task_id: str) -> dict | None:
    """Kompakte Stage-Auswertung eines Tasks (stage_summary + gates), None ohne State.

    Kaputte Stage-States (unlesbares JSON, Nicht-UTF-8, semantisch falsche Felder)
    werden geloggt und als None behandelt — die Plan-Auflistung darf daran nicht
    scheitern. Die Bruecke validiert das Schema nicht, daher hier Feldtypen pruefen.
    """
    bridge = _stage_bridge()
    if bridge is None:
        return None
    try:
        state = bridge.read_stage_state(plan_id or None, task_id)
    except (bridge.StageBridgeError, ValueError) as exc:  # ValueError inkl. UnicodeDecodeError
        logger.warning("plan-follow-dashboard: Stage-State %s/%s nicht lesbar: %s", plan_id, task_id, exc)
        return None
    if not state:
        return None
    try:
        info = dict(bridge.stage_summary(state))
        gates = state.get("gates") or {}
        if not isinstance(gates, dict):
            raise ValueError(f"gates ist kein Objekt ({type(gates).__name__})")
        info["gates"] = {
            str(name): (entry.get("status") if isinstance(entry, dict) else None)
            for name, entry in gates.items()
        }
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        logger.warning("plan-follow-dashboard: Stage-State %s/%s semantisch kaputt: %s", plan_id, task_id, exc)
        return None
    return info


# ─── Zeit-/Task-Helfer ───────────────────────────────────────────────────────


def _parse_ts(value: object) -> datetime | None:
    """ISO-Timestamp tolerant lesen; naiv = UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text[:10])
            except ValueError:
                return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _ts_key(value: object) -> float:
    dt = _parse_ts(value)
    return dt.timestamp() if dt else 0.0


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _parse_due_date(value: object) -> date | None:
    dt = _parse_ts(value)
    return dt.date() if dt else None


def _task_due(task: dict) -> str:
    for key in ("due", "due_date"):
        val = task.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _task_is_overdue(task: dict, today: date) -> bool:
    if str(task.get("status") or "") in ("completed", "aborted"):
        return False
    due = _parse_due_date(_task_due(task))
    return bool(due and due < today)


# ─── Datei-Cache ─────────────────────────────────────────────────────────────


def _read_plan_file(path: Path) -> dict | None:
    """Plan-JSON mit mtime/size-Cache lesen; kaputte/fehlende Dateien -> None."""
    try:
        st = path.stat()
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    key = str(path)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("plan-follow-dashboard: %s nicht lesbar: %s", path.name, exc)
        return None
    if not isinstance(raw, dict):
        return None
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = (sig, raw)
    return raw


def _plan_files(directory: Path, *, skip_archived_parts: bool) -> list[Path]:
    if not directory.exists():
        return []
    try:
        entries = sorted(directory.glob("*.json"), key=lambda p: p.name, reverse=True)
    except OSError:
        return []
    files: list[Path] = []
    for path in entries:
        if path.name.startswith(".") or path.name == "plans_index.json" or path.name.endswith(".bak"):
            continue
        if skip_archived_parts and "archived" in path.parts:
            continue
        files.append(path)
    return files


# ─── Sessions / Locks / Roadmaps ─────────────────────────────────────────────


_DEAD_SESSION_AGE_S = 7 * 86400


def _session_alive(sess: dict) -> bool:
    """R19-B9: uralte Sessions (>7d) und Sessions mit totem pid nicht als laufend zeigen."""
    last_seen = sess.get("last_seen") or sess.get("registered") or ""
    dt = _parse_ts(last_seen) if last_seen else None
    if dt is not None and (datetime.now(timezone.utc) - dt).total_seconds() > _DEAD_SESSION_AGE_S:
        return False
    pid = sess.get("pid")
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return True
    if pid_int <= 0:
        return True
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _load_sessions_map() -> dict[str, list[dict]]:
    path = _get_shared_dir() / "sessions.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[dict]] = {}
    for sid, sess in raw.items():
        if not isinstance(sess, dict):
            continue
        if not _session_alive(sess):
            continue
        pid = str(sess.get("plan_id") or "")
        if not pid:
            continue
        out.setdefault(pid, []).append({
            "session_id": str(sid),
            "last_seen": str(sess.get("last_seen") or sess.get("registered") or ""),
            "cwd": str(sess.get("cwd") or ""),
            "pid": sess.get("pid"),
        })
    return out


def _load_locks() -> list[dict]:
    path = _get_shared_dir() / "locks.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    out: list[dict] = []
    for lock_path, info in raw.items():
        if not isinstance(info, dict):
            continue
        out.append({
            "path": str(lock_path),
            "session_id": str(info.get("session_id") or ""),
            "since": str(info.get("since") or ""),
            "heartbeat": str(info.get("heartbeat") or ""),
        })
    return out


def _load_roadmaps() -> list[dict]:
    directory = _get_roadmaps_dir()
    if not directory.exists():
        return []
    try:
        import yaml  # type: ignore[import-untyped]
    except Exception:
        yaml = None
    out: list[dict] = []
    roadmap_paths = sorted(
        [p for pattern in ("*.yaml", "*.yml", "*.json") for p in directory.glob(pattern)]
    )[:100]
    for path in roadmap_paths:
        try:
            text = path.read_text(encoding="utf-8")
            if yaml is not None:
                data = yaml.safe_load(text)
            else:
                data = json.loads(text)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        phases = data.get("phases")
        phase_list = phases if isinstance(phases, list) else []
        total = len(phase_list)
        done = sum(
            1 for p in phase_list
            if isinstance(p, dict) and str(p.get("status") or "").lower() in ("done", "completed")
        )
        status_counts: dict[str, int] = {}
        for p in phase_list:
            if isinstance(p, dict):
                s = str(p.get("status") or "pending")
                status_counts[s] = status_counts.get(s, 0) + 1
        out.append({
            "id": str(data.get("name") or path.stem),
            "name": str(data.get("name") or path.stem),
            "goal": str(data.get("goal") or ""),
            "created": str(data.get("created") or ""),
            "phases_total": total,
            "phases_done": done,
            "percent": round(done / total * 100) if total else 0,
            "status_counts": status_counts,
            "phases": [
                {
                    "id": str(p.get("id") or ""),
                    "name": str(p.get("name") or ""),
                    "status": str(p.get("status") or ""),
                    "priority": str(p.get("priority") or ""),
                    "impact": str(p.get("impact") or ""),
                    "effort": str(p.get("effort") or ""),
                    "tasks": len(p.get("tasks") or []) if isinstance(p.get("tasks"), list) else 0,
                }
                for p in phase_list if isinstance(p, dict)
            ],
        })
    return out


# ─── Plan-Klassifikation & Summaries ─────────────────────────────────────────


def _task_counts(tasks: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for task in tasks.values():
        if not isinstance(task, dict):
            continue
        status = str(task.get("status") or "pending")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _is_finished(data: dict, counts: dict[str, int]) -> bool:
    plan_status = str(data.get("status") or "").lower()
    if plan_status in _FINISHED_PLAN_STATUSES:
        return True
    total = sum(counts.values())
    if total == 0:
        return False
    closed = int(counts.get("completed", 0)) + int(counts.get("aborted", 0))
    return closed == total


def _plan_updated(data: dict, path: Path, tasks: dict) -> str:
    best: datetime | None = None
    candidates: list[object] = [data.get("updated_at"), data.get("completed_at"), data.get("created")]
    for task in tasks.values():
        if isinstance(task, dict):
            candidates.extend([task.get("updated_at"), task.get("completed_at"), task.get("started_at")])
    for cand in candidates:
        dt = _parse_ts(cand)
        if dt and (best is None or dt > best):
            best = dt
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        mtime = None
    if mtime and (best is None or mtime > best):
        best = mtime
    return best.isoformat() if best else ""


def _build_summary(
    plan_id: str,
    data: dict,
    path: Path,
    *,
    archived: bool,
    sessions_by_plan: dict[str, list[dict]],
    today: date,
    compute_stage: bool = True,
) -> dict:
    tasks_raw = data.get("tasks")
    tasks = tasks_raw if isinstance(tasks_raw, dict) else {}
    counts = _task_counts(tasks)
    total = sum(counts.values())
    completed = int(counts.get("completed", 0))
    aborted = int(counts.get("aborted", 0))
    closed = completed + aborted
    percent = round(closed / total * 100) if total else 0
    finished = _is_finished(data, counts)
    status = "archived" if archived else ("finished" if finished else "open")
    current_tid = data.get("current_task")
    current_name = ""
    overdue = 0
    next_due_text = ""
    next_due_date: date | None = None
    review_open = 0
    stage_stale = 0
    stage_current = None
    task_stages: dict[str, dict] = {}
    for tid, task in tasks.items():
        if not isinstance(task, dict):
            continue
        info = _stage_info(plan_id, str(tid)) if compute_stage else None
        if info:
            task_stages[str(tid)] = info
        if info and info.get("stale"):
            stage_stale += 1
        if current_tid is not None and str(tid) == str(current_tid):
            stage_current = info
            current_name = str(task.get("name") or "")
        if _task_is_overdue(task, today):
            overdue += 1
        task_status = str(task.get("status") or "pending")
        due_text = _task_due(task)
        due_date = _parse_due_date(due_text)
        if due_date and due_date >= today and task_status not in ("completed", "aborted"):
            if next_due_date is None or due_date < next_due_date:
                next_due_date = due_date
                next_due_text = due_text
        review_profile = str(task.get("review_profile") or "none")
        if review_profile != "none" and not task.get("review_result") and task_status not in ("completed", "aborted"):
            review_open += 1
    effective_id = str(data.get("plan_id") or plan_id)
    return {
        "plan_id": effective_id,
        "goal": str(data.get("goal") or ""),
        "status": status,
        "plan_status": str(data.get("status") or ""),
        "archived": archived,
        "created": str(data.get("created") or data.get("created_at") or ""),
        "updated": _plan_updated(data, path, tasks),
        "completed_at": str(data.get("completed_at") or ""),
        "current_task": current_tid,
        "current_task_name": current_name,
        "repo": str(data.get("repo") or ""),
        "task_count": total,
        "task_names": [
            str(t.get("name") or "") for t in tasks.values()
            if isinstance(t, dict) and t.get("name")
        ],
        "status_summary": counts,
        "progress": {"total": total, "completed": completed, "aborted": aborted, "percent": percent},
        "overdue_count": overdue,
        "next_due": next_due_text,
        "open_tasks": int(counts.get("pending", 0)) + int(counts.get("in_progress", 0)) + int(counts.get("blocked", 0)),
        "review_open": review_open,
        "active_sessions": sessions_by_plan.get(effective_id, []),
        "stage_current": stage_current,
        "stage_stale": stage_stale,
        "task_stages": task_stages,
        "has_tasks": total > 0,
    }


def _scan_rows(
    *,
    include_archived: bool,
    only_archived: bool = False,
    sessions_by_plan: dict[str, list[dict]] | None = None,
    today: date | None = None,
) -> list[tuple[dict, dict, bool]]:
    today = today or _today()
    if sessions_by_plan is None:
        sessions_by_plan = _load_sessions_map()
    rows: list[tuple[dict, dict, bool]] = []
    dirs: list[tuple[Path, bool, bool]] = []
    if not only_archived:
        dirs.append((_get_plans_dir(), False, True))
    if include_archived:
        dirs.append((_get_archive_dir(), True, False))
    for directory, archived, skip_archived_parts in dirs:
        for path in _plan_files(directory, skip_archived_parts=skip_archived_parts):
            data = _read_plan_file(path)
            if data is None:
                continue
            plan_id = str(data.get("plan_id") or path.stem)
            summary = _build_summary(
                plan_id,
                data,
                path,
                archived=archived,
                sessions_by_plan=sessions_by_plan,
                today=today,
                compute_stage=not archived,
            )
            rows.append((summary, data, archived))
    return rows


def _load_plans() -> list[dict]:
    """Load all plan JSON files from the plans directory."""
    return [row[0] for row in _scan_rows(include_archived=False)]


def _load_archived() -> list[dict]:
    # R19-B3: nur das Archiv-Verzeichnis scannen (vorher doppelter Aktiv-Scan).
    return [row[0] for row in _scan_rows(include_archived=True, only_archived=True) if row[2]]


def _summary_scope(summary: dict) -> str:
    if summary.get("archived"):
        return "archived"
    status = summary.get("status")
    if status in ("open", "finished", "archived"):
        return str(status)
    counts = summary.get("status_summary")
    if isinstance(counts, dict) and counts:
        closed = int(counts.get("completed", 0) or 0) + int(counts.get("aborted", 0) or 0)
        total = sum(int(v or 0) for v in counts.values() if isinstance(v, (int, float)))
        if total > 0 and closed >= total:
            return "finished"
    return "open"


def _summary_matches(summary: dict, needle: str) -> bool:
    fields = (
        summary.get("plan_id"),
        summary.get("goal"),
        summary.get("current_task_name"),
        summary.get("current_task"),
        summary.get("repo"),
        " ".join(summary.get("task_names") or []) if isinstance(summary.get("task_names"), list) else "",
    )
    return any(needle in str(f).lower() for f in fields if f)


def _sort_summaries(items: list[dict], sort: str) -> list[dict]:
    if sort == "plan_id":
        return sorted(items, key=lambda p: str(p.get("plan_id") or ""))
    if sort == "goal":
        return sorted(items, key=lambda p: str(p.get("goal") or "").lower())
    if sort == "created":
        return sorted(items, key=lambda p: _ts_key(p.get("created")), reverse=True)
    if sort == "progress":
        def progress_key(p: dict) -> float:
            progress = p.get("progress")
            if isinstance(progress, dict) and "percent" in progress:
                try:
                    return float(progress.get("percent") or 0)
                except (TypeError, ValueError):
                    return 0.0
            counts = p.get("status_summary")
            if isinstance(counts, dict) and counts:
                total = sum(int(v or 0) for v in counts.values() if isinstance(v, (int, float)))
                done = int(counts.get("completed", 0) or 0)
                return (done / total * 100) if total else 0.0
            return 0.0
        return sorted(items, key=progress_key, reverse=True)
    # "updated" (Default): neueste zuerst; gleiche/fehlende Zeitstempel stabil.
    return sorted(
        items,
        key=lambda p: max(_ts_key(p.get("updated")), _ts_key(p.get("created"))),
        reverse=True,
    )


def _compute_stats(plans: list[dict], archived: list[dict]) -> dict:
    total_plans = len(plans)
    active_plans = sum(1 for p in plans if p.get("current_task"))
    completed_tasks = 0
    pending_tasks = 0
    open_plans = 0
    finished_plans = 0
    overdue_tasks = 0
    stage_stale = 0
    for p in plans:
        s = p.get("status_summary") or {}
        if not isinstance(s, dict):
            s = {}
        completed_tasks += int(s.get("completed", 0) or 0)
        pending_tasks += (
            int(s.get("pending", 0) or 0)
            + int(s.get("in_progress", 0) or 0)
            + int(s.get("blocked", 0) or 0)
        )
        if _summary_scope(p) == "finished":
            finished_plans += 1
        else:
            open_plans += 1
        overdue_tasks += int(p.get("overdue_count") or 0)
        stage_stale += int(p.get("stage_stale") or 0)
    return {
        "total_plans": total_plans,
        "active_plans": active_plans,
        "open_plans": open_plans,
        "finished_plans": finished_plans,
        "archived_plans": len(archived),
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "overdue_tasks": overdue_tasks,
        "stage_stale_tasks": stage_stale,
        "completion_rate": round(completed_tasks / (completed_tasks + pending_tasks) * 100, 1)
        if (completed_tasks + pending_tasks) > 0 else 0,
    }


def _compact_review(value: Any) -> Any:
    if isinstance(value, dict):
        keep: dict[str, Any] = {}
        for key in ("status", "verdict", "passed", "profile", "at", "reason", "summary", "issues"):
            if key in value:
                val = value[key]
                if isinstance(val, list):
                    keep[key] = val[:10]
                else:
                    keep[key] = val
        return keep
    if isinstance(value, str):
        return value[:500]
    return None


def _coerce_scope(scope: object) -> str:
    text = scope if isinstance(scope, str) else "all"
    text = text.strip().lower() or "all"
    if text not in _VALID_SCOPES:
        raise HTTPException(status_code=400, detail=f"ungueltiger scope: {text}")
    return text


# ─── Endpunkte ───────────────────────────────────────────────────────────────


@router.get("/plans")
async def list_plans(
    limit: int = Query(20, ge=1, le=500),
    scope: str = Query("all"),
    q: str = Query(""),
    sort: str = Query("updated"),
    offset: int = Query(0, ge=0),
):
    """List plans with status summaries."""
    if not isinstance(limit, int):
        limit = 20
    if not isinstance(offset, int):
        offset = 0
    scope_norm = _coerce_scope(scope)
    sort_text = sort if isinstance(sort, str) else "updated"
    sort_norm = sort_text.strip().lower() or "updated"
    if sort_norm not in _VALID_SORTS:
        raise HTTPException(status_code=400, detail=f"ungueltige Sortierung: {sort_norm}")
    needle = (q if isinstance(q, str) else "").strip().lower()

    items: list[dict] = []
    if scope_norm == "archived":
        items = _load_archived()
    else:
        active = _load_plans()
        for plan in active:
            if _summary_scope(plan) == "archived":
                continue
            if scope_norm == "all" or _summary_scope(plan) == scope_norm:
                items.append(plan)
    if needle:
        items = [p for p in items if _summary_matches(p, needle)]
    items = _sort_summaries(items, sort_norm)
    total = len(items)
    sliced = items[offset: offset + limit]
    return {"plans": sliced, "total": total}


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str, scope: str = Query("all")):
    """Get a plan by ID with full task details."""
    scope_norm = _coerce_scope(scope)
    candidates: list[tuple[Path, bool]] = []
    if scope_norm in ("open", "finished", "all"):
        candidates.append((_get_plans_dir(), False))
    if scope_norm in ("archived", "all"):
        candidates.append((_get_archive_dir(), True))

    path: Path | None = None
    archived = False
    for directory, is_archived in candidates:
        try:
            path = _safe_plan_path(directory, plan_id)
            archived = is_archived
            break
        except HTTPException as exc:
            if exc.status_code == 400:
                raise
    if path is None:
        raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found")

    data = _read_plan_file(path)
    if data is None:
        logger.error("plan_follow dashboard: Plan '%s' nicht lesbar", plan_id)
        raise HTTPException(status_code=500, detail="Plan konnte nicht gelesen werden")

    today = _today()
    sessions_by_plan = _load_sessions_map()
    plan_id_eff = str(data.get("plan_id") or plan_id)
    tasks_raw = data.get("tasks")
    tasks = tasks_raw if isinstance(tasks_raw, dict) else {}
    task_list: list[dict] = []
    for tid, task in tasks.items():
        if not isinstance(task, dict):
            task = {}
        review_result = task.get("review_result")
        review_state = review_result.get("status") if isinstance(review_result, dict) else None
        task_list.append({
            "id": str(tid),
            "name": str(task.get("name") or ""),
            "status": str(task.get("status") or "pending"),
            "kind": str(task.get("kind") or ""),
            "files": task.get("files") if isinstance(task.get("files"), list) else [],
            "globs": task.get("globs") if isinstance(task.get("globs"), list) else [],
            "verify": task.get("verify") if isinstance(task.get("verify"), str) else "",
            "depends_on": task.get("depends_on") if isinstance(task.get("depends_on"), list) else [],
            "acceptance": task.get("acceptance") if isinstance(task.get("acceptance"), list) else [],
            "due": _task_due(task),
            "overdue": _task_is_overdue(task, today),
            "review_profile": str(task.get("review_profile") or "none"),
            "review_state": review_state,
            "review_result": _compact_review(review_result),
            "started_at": str(task.get("started_at") or ""),
            "updated_at": str(task.get("updated_at") or ""),
            "completed_at": str(task.get("completed_at") or ""),
            "stage": _stage_info(plan_id_eff, str(tid)),
        })

    summary = _build_summary(
        plan_id_eff,
        data,
        path,
        archived=archived,
        sessions_by_plan=sessions_by_plan,
        today=today,
    )
    return {
        "plan_id": plan_id_eff,
        "goal": str(data.get("goal") or ""),
        "status": summary["status"],
        "plan_status": summary["plan_status"],
        "archived": archived,
        "created": summary["created"],
        "updated": summary["updated"],
        "completed_at": summary["completed_at"],
        "current_task": data.get("current_task"),
        "current_task_name": summary["current_task_name"],
        "repo": str(data.get("repo") or ""),
        "parallel_groups": data.get("parallel_groups"),
        "roadmap": data.get("roadmap"),
        "roadmap_id": data.get("roadmap_id"),
        "phase": data.get("phase"),
        "tasks": task_list,
        "task_count": len(task_list),
        "status_summary": summary["status_summary"],
        "progress": summary["progress"],
        "overdue_count": summary["overdue_count"],
        "next_due": summary["next_due"],
        "sessions": sessions_by_plan.get(plan_id_eff, []),
        "stage_stale": summary["stage_stale"],
    }


@router.get("/stats")
async def get_stats():
    """Get overall plan statistics."""
    plans = _load_plans()
    archived = _load_archived()
    return _compute_stats(plans, archived)


@router.get("/overview")
async def overview(limit: int = Query(100, ge=1, le=500)):
    """Dashboard-Gesamtbild: KPI, Faelligkeiten, Stage-Brennpunkte, Sessions, Roadmaps."""
    if not isinstance(limit, int):
        limit = 100
    today = _today()
    sessions_map = _load_sessions_map()
    active_rows = _scan_rows(include_archived=False, sessions_by_plan=sessions_map, today=today)
    archived_rows = _scan_rows(
        include_archived=True, only_archived=True, sessions_by_plan=sessions_map, today=today
    )
    active_summaries = [row[0] for row in active_rows]
    archived_summaries = [row[0] for row in archived_rows if row[2]]
    stats = _compute_stats(active_summaries, archived_summaries)

    due_items: list[dict] = []
    overdue_items: list[dict] = []
    stage_hot: list[dict] = []
    for summary, data, is_archived in active_rows:
        if summary.get("status") == "finished":
            continue
        plan_id = summary["plan_id"]
        tasks_raw = data.get("tasks")
        tasks = tasks_raw if isinstance(tasks_raw, dict) else {}
        for tid, task in tasks.items():
            if not isinstance(task, dict):
                continue
            status = str(task.get("status") or "pending")
            if status in ("completed", "aborted"):
                continue
            due_text = _task_due(task)
            due_date = _parse_due_date(due_text)
            if due_date:
                days_left = (due_date - today).days
                entry = {
                    "plan_id": plan_id,
                    "plan_goal": summary.get("goal", ""),
                    "task_id": str(tid),
                    "task_name": str(task.get("name") or ""),
                    "due": due_text,
                    "days_left": days_left,
                    "status": status,
                }
                if days_left < 0:
                    overdue_items.append(entry)
                elif days_left <= _SOON_DAYS:
                    due_items.append(entry)
            if not is_archived:
                info = (summary.get("task_stages") or {}).get(str(tid))
                if info and str(info.get("status") or "") not in ("done", "completed"):
                    stage_hot.append({
                        "plan_id": plan_id,
                        "plan_goal": summary.get("goal", ""),
                        "task_id": str(tid),
                        "task_name": str(task.get("name") or ""),
                        "status": status,
                        "stage_info": info,
                    })
    due_items.sort(key=lambda e: e["due"])
    overdue_items.sort(key=lambda e: e["due"])
    stage_hot.sort(
        key=lambda e: (
            not bool((e.get("stage_info") or {}).get("stale")),
            str(e.get("plan_id")),
            str(e.get("task_id")),
        )
    )

    summaries_by_id = {str(s.get("plan_id")): s for s in active_summaries}
    active_sessions: list[dict] = []
    for pid, entries in sessions_map.items():
        plan_summary = summaries_by_id.get(pid)
        for entry in entries:
            item = dict(entry)
            item["plan_id"] = pid
            item["plan_goal"] = plan_summary.get("goal", "") if plan_summary else ""
            item["plan_status"] = plan_summary.get("status", "") if plan_summary else "unknown"
            active_sessions.append(item)
    active_sessions.sort(key=lambda e: _ts_key(e.get("last_seen")), reverse=True)

    open_summaries = _sort_summaries(
        [p for p in active_summaries if _summary_scope(p) == "open"], "updated"
    )
    finished_summaries = _sort_summaries(
        [p for p in active_summaries if _summary_scope(p) == "finished"], "updated"
    )
    return {
        "stats": stats,
        "due_soon": due_items[:limit],
        "overdue": overdue_items[:limit],
        "stage_hot": stage_hot[:limit],
        "sessions": active_sessions[:limit],
        "locks": _load_locks()[:limit],
        "roadmaps": _load_roadmaps()[:limit],
        "open_plans": open_summaries[:limit],
        "finished_plans": finished_summaries[:limit],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
