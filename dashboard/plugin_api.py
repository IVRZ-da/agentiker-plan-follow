"""plugin_api.py — FastAPI Router für plan-follow-dashboard.

Bereitgestellt unter /api/plugins/plan-follow-dashboard/*
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger("plan-follow-dashboard")

router = APIRouter(prefix="/plan-follow-dashboard", tags=["plan-follow"])

# plan_id landet im Dateinamen und (bei der Prefix-Suche) in einem glob-Muster.
# Nur harmlose Zeichen zulassen, ".." ausschliessen: sonst liest
# GET /plans/../../../etc/passwd beliebige JSON-Dateien (Bughunt R15-C15).
_SAFE_PLAN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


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


def _load_plans() -> list[dict]:
    """Load all plan JSON files from the plans directory."""
    plans_dir = _get_plans_dir()
    plans = []
    if not plans_dir.exists():
        return plans
    for f in sorted(plans_dir.glob("*.json"), reverse=True):
        if f.name == "plans_index.json":
            continue
        if f.parent.parent.name == "archived" or "archived" in f.parts:
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            tasks = data.get("tasks", {})
            status_counts = {}
            for t in tasks.values():
                s = t.get("status", "unknown")
                status_counts[s] = status_counts.get(s, 0) + 1
            pid = str(data.get("plan_id") or f.stem)
            current_tid = data.get("current_task")
            stage_stale = 0
            stage_current = None
            for tid in tasks:
                info = _stage_info(pid, str(tid))
                if info and info.get("stale"):
                    stage_stale += 1
                if current_tid and str(tid) == str(current_tid):
                    stage_current = info
            plans.append({
                "plan_id": data.get("plan_id", f.stem),
                "goal": data.get("goal", "")[:80],
                "created": data.get("created", ""),
                "current_task": data.get("current_task"),
                "task_count": len(tasks),
                "status_summary": status_counts,
                "has_tasks": len(tasks) > 0,
                "stage_current": stage_current,
                "stage_stale": stage_stale,
            })
        except (json.JSONDecodeError, OSError):
            continue
    return plans


@router.get("/plans")
async def list_plans(limit: int = Query(20, ge=1, le=100)):
    """List all plans with status summaries."""
    plans = _load_plans()
    return {"plans": plans[:limit], "total": len(plans)}


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str):
    """Get a plan by ID with full task details."""
    plans_dir = _get_plans_dir()
    f = _safe_plan_path(plans_dir, plan_id)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        tasks = data.get("tasks", {})
        pid = str(data.get("plan_id") or plan_id)
        task_list = []
        for tid, t in tasks.items():
            task_list.append({
                "id": tid,
                "name": t.get("name", ""),
                "status": t.get("status", "pending"),
                "files": t.get("files", []),
                "review_profile": t.get("review_profile", "none"),
                "review_state": t.get("review_result", {}).get("status") if t.get("review_result") else None,
                "stage": _stage_info(pid, str(tid)),
            })
        return {
            "plan_id": data.get("plan_id"),
            "goal": data.get("goal", ""),
            "created": data.get("created", ""),
            "current_task": data.get("current_task"),
            "parallel_groups": data.get("parallel_groups"),
            "tasks": task_list,
            "task_count": len(task_list),
        }
    except (json.JSONDecodeError, OSError) as e:
        # OSError-Text enthaelt den absoluten Pfad (z.B. "Permission denied:
        # '/home/jo/.hermes/plans/x.json'") — der gehoert ins Log, nicht in die
        # HTTP-Antwort (Bughunt R16-C9).
        logger.exception("plan_follow dashboard: Plan '%s' nicht lesbar: %s", plan_id, e)
        raise HTTPException(status_code=500, detail="Plan konnte nicht gelesen werden")


@router.get("/stats")
async def get_stats():
    """Get overall plan statistics."""
    plans = _load_plans()
    total_plans = len(plans)
    active_plans = sum(1 for p in plans if p.get("current_task"))
    completed_tasks = 0
    pending_tasks = 0
    for p in plans:
        s = p.get("status_summary", {})
        completed_tasks += s.get("completed", 0)
        pending_tasks += s.get("pending", 0) + s.get("in_progress", 0)
    return {
        "total_plans": total_plans,
        "active_plans": active_plans,
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "stage_stale_tasks": sum(int(p.get("stage_stale") or 0) for p in plans),
        "completion_rate": round(completed_tasks / (completed_tasks + pending_tasks) * 100, 1)
        if (completed_tasks + pending_tasks) > 0 else 0,
    }
