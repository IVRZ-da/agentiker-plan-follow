"""coordination.py — fts5-Memory + Git + Lock integration for plan_follow tools/ subpackage."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

from .base import (
    get_session_id,
    logger,
)
from .resolver import (
    resolve_memory_db,
    resolve_memory_scope,
    resolve_plans_dir,
)

# ─── fts5-Memory Integration (lose Kopplung, best-effort) ─────────────────────
#
# Bis 0.5.46 gingen die Plan-State-Events an Honcho. Der Pfad war seit 0.5.32
# faktisch tot: der Lesepfad war ein No-op (Workspace/Peer passten nicht zu
# ~/.hermes/honcho.json, die Query antwortete 422) und der Schreibpfad hing
# hinter einem Opt-in, weil jeder Aufruf bei nicht laufendem Dienst 3 s Backoff
# kostete (Bughunt 2026-11-22, P1).
#
# Seit 0.5.47 spiegelt das Plugin den Plan-Zustand ins lokale
# agentiker-fts5-memory (Schwester-Plugin). Zwei Wege, in dieser Reihenfolge:
#   1. direkter Import von ``fts5_memory.store.Store`` (schnell, nutzt
#      ``replace_origins`` — pro Plan bleibt genau EINE gueltige Zeile),
#   2. Registry-Dispatch auf das Tool ``fts5_memory_add`` (falls das Paket im
#      Prozess nicht importierbar ist — Hermes laedt Plugins unter eigenem Namen).
# Beide Wege sind best-effort: ein Fehler darf plan_complete nie blockieren.

_MEMORY_ORIGIN_PREFIX = "plan_follow/"
_RECENT_TTL = 120.0
_recent_cache: dict[str, Any] = {"ts": 0.0, "state": None}


def _memory_sync_enabled() -> bool:
    """Opt-out fuer den fts5-Spiegel (Default: an).

    Anders als beim Honcho-Pfad ist „an" hier billig: der Store schreibt lokal
    in SQLite, ``replace_origins`` ist ein Diff (unveraenderter Stand = null
    Zeilen) und es gibt keinen Netzwerk-Timeout. ``PLAN_FOLLOW_MEMORY_SYNC=0``
    schaltet den Spiegel ab — conftest.py macht das fuer die Test-Suite.
    """
    return os.environ.get("PLAN_FOLLOW_MEMORY_SYNC", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _memory_store(read_only: bool = False):
    """Store des Schwester-Plugins oder None, wenn nicht verfuegbar.

    Bewusst ohne harten Import auf Modulebene: plan_follow muss auch dann
    importierbar bleiben, wenn agentiker-fts5-memory nicht installiert ist.
    ``read_only=True`` fuer Lesezugriffe (kein WAL-Flush, kein Query-Log-Write).
    """
    try:
        from fts5_memory.store import Store  # type: ignore[import-not-found]
    except Exception as exc:  # ImportError, aber auch kaputte Installation
        logger.debug("fts5-Memory nicht verfuegbar: %s", exc)
        return None
    try:
        # resolver liefert Path|str; Store erwartet Optional[str]
        db_path = str(resolve_memory_db() or "") or None
        return Store(db_path=db_path, read_only=read_only)
    except Exception as exc:
        logger.debug("fts5-Memory-Store nicht oeffenbar: %s", exc)
        return None


def _close_store(store) -> None:
    try:
        store.close()
    except Exception:
        logger.debug("fts5-Memory-Store nicht schliessbar (ignoriert)")


def _memory_tool_call(tool_name: str, args: dict) -> Optional[dict]:
    """Registry-Dispatch auf ein fts5-Memory-Tool — None, wenn nicht vorhanden."""
    try:
        from tools.registry import registry
    except Exception:
        return None
    try:
        entry = registry.get_entry(tool_name)
    except Exception:
        return None
    handler = getattr(entry, "handler", None) if entry is not None else None
    if not callable(handler):
        return None
    try:
        result = handler(args)
    except Exception:
        logger.debug("fts5-Memory-Dispatch fehlgeschlagen (best-effort)")
        return None
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return None
    return result if isinstance(result, dict) else None


def _plan_state_content(plan_id: str, task_id: str, status: str) -> str:
    """Kompakter, parsebarer Zustand — eine Zeile, keine Prosa."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f"plan_follow state: plan_id={plan_id} task={task_id} "
        f"status={status} session={get_session_id()} updated={ts}"
    )


def _parse_plan_state(content: str) -> Optional[dict]:
    """``key=value``-Tokens aus dem Zustands-String lesen."""
    if not content or "plan_id=" not in content:
        return None
    fields: dict[str, str] = {}
    for token in content.split():
        key, sep, value = token.partition("=")
        if sep and key in {"plan_id", "task", "status", "session", "updated"}:
            fields[key] = value
    return fields if fields.get("plan_id") else None


def _save_plan_state_to_memory(plan_id: str, task_id: str, status: str) -> None:
    """Plan-Zustand ins fts5-Memory spiegeln — best-effort, nie scheiternd.

    ``replace_origins`` haelt pro Plan genau eine gueltige Zeile (origin
    ``plan_follow/<plan_id>``); aeltere Fassungen werden als Historie
    geschlossen. Der Zeitstempel im Content macht jeden Aufruf zu einer neuen
    Fassung — ein wiederholter Aufruf schreibt also eine neue Zeile und
    schliesst die alte (kein Blind-Replace); ``prune_superseded`` raeumt sie.

    Der Aufruf darf ``plan_create``/``plan_complete`` nie scheitern lassen:
    Session-Lookup, Store-Aufbau und Write sind vollstaendig gekapselt. Bei
    parallelem Schreiber kann SQLite intern kurz warten — der Preis fuer einen
    lokalen Store ohne Netzwerk-Timeout.
    """
    try:
        if not _memory_sync_enabled() or not plan_id:
            return

        content = _plan_state_content(plan_id, task_id, status)
        parsed = _parse_plan_state(content)

        store = _memory_store()
        if store is not None:
            origin = f"{_MEMORY_ORIGIN_PREFIX}{plan_id}"
            try:
                store.replace_origins({
                    origin: [{
                        "content": content,
                        "source": "plan_follow",
                        "scope": resolve_memory_scope(),
                    }],
                })
            except Exception as exc:
                logger.debug("fts5 state save failed (non-fatal): %s", exc)
            else:
                # Lese-Cache sofort auf den neuen Stand ziehen. Sonst liefert
                # _memory_recent_state bis zu _RECENT_TTL Sekunden den alten
                # Status — und die Recovery adoptiert einen fertigen Plan.
                if parsed:
                    _recent_cache.update(ts=time.monotonic(), state=parsed)
                return
            finally:
                _close_store(store)

        # Fallback: Registry-Tool. add() ist per Inhalts-Hash idempotent, ein
        # wiederholter Aufruf erzeugt also kein Duplikat.
        result = _memory_tool_call("fts5_memory_add", {
            "content": content,
            "source": "plan_follow",
            "scope": resolve_memory_scope(),
        })
        # Auch im Fallback den Cache ziehen: sonst meldet die Recovery bis zu
        # _RECENT_TTL Sekunden den alten Status (Review-Nachlauf 2026-12-02).
        if result is not None and parsed:
            _recent_cache.update(ts=time.monotonic(), state=parsed)
    except Exception as exc:  # noqa: BLE001 — Spiegel darf nie blockieren
        logger.debug("fts5 state save failed (non-fatal): %s", exc)


def _memory_rows(limit: int = 200) -> list[dict]:
    """Die letzten Zustands-Zeilen dieses Plugins (neueste zuerst).

    ``limit`` grosszuegig: gefiltert wird erst nach dem Origin, sonst
    verdraengen fremde Eintraege im selben Scope die eigenen.
    """
    store = _memory_store(read_only=True)
    if store is None:
        return []
    try:
        rows = store.list_recent(limit=limit, scope=resolve_memory_scope())
    except Exception as exc:
        logger.debug("fts5 state read failed: %s", exc)
        return []
    finally:
        _close_store(store)
    return [row for row in rows
            if str(row.get("origin") or "").startswith(_MEMORY_ORIGIN_PREFIX)]


def _load_plan_state_from_memory(plan_id: str = "", *args, **kwargs) -> Optional[dict]:
    """Letzten gespiegelten Zustand lesen.

    Ohne ``plan_id`` wird der neueste Zustand ueberhaupt zurueckgegeben (fuer
    die Recovery in ``base._get_active_plan``). Mit ``plan_id`` wird exakt
    dieser Plan gesucht. Akzeptiert aus Kompatibilitaetsgruenden beliebige
    Positions-/Keyword-Argumente der alten Honcho-Signatur.

    Rueckgabe: ``{"plan_id", "task", "status", "session", "updated"}`` oder None.
    """
    if not plan_id:
        plan_id = args[0] if args else kwargs.get("plan_id", "")
    plan_id = str(plan_id or "")

    rows = _memory_rows(limit=200)
    for row in rows:
        parsed = _parse_plan_state(str(row.get("content") or ""))
        if parsed and (not plan_id or parsed.get("plan_id") == plan_id):
            return parsed

    # Fallback: Registry-Tool (nur lesend, wenn das Paket nicht importierbar ist).
    result = _memory_tool_call("fts5_memory_list", {
        "limit": 50,
        "scope": resolve_memory_scope(),
    })
    for item in (result or {}).get("entries", []) or (result or {}).get("results", []):
        content = str(item.get("content") or "")
        # Nur eigene Zustands-Zeilen: fts5_memory_list kennt keinen Origin-Filter,
        # ein fremder Fakt mit "plan_id=" im Text darf keine Adoption ausloesen.
        if not content.startswith("plan_follow state:"):
            continue
        parsed = _parse_plan_state(content)
        if parsed and (not plan_id or parsed.get("plan_id") == plan_id):
            return parsed
    return None


def _memory_recent_state() -> Optional[dict]:
    """Neuester gespiegelter Zustand, mit 2-Minuten-Cache.

    ``_get_active_plan`` laeuft mehrmals pro Turn; ohne Cache wuerde jeder
    Lesezugriff ohne aktiven Plan eine SQLite-Query ausloesen.
    """
    now = time.monotonic()
    if now - _recent_cache["ts"] < _RECENT_TTL:
        return _recent_cache["state"]
    state = _load_plan_state_from_memory("")
    _recent_cache.update(ts=now, state=state)
    return state


def _reset_memory_cache() -> None:
    """Cache leeren (Tests, nach Konfigurationswechsel)."""
    _recent_cache.update(ts=0.0, state=None)


# ─── Git Commit Integration ────────────────────────────────────────────────────


def _git_commit_if_active(plan: dict) -> None:
    """Git-Commit des Plan-JSONs wenn PLANS_DIR/.git existiert.

    Nur bei relevanten Events (create/complete) — nicht bei jedem update.
    Fehlertolerant: Git-Fehler blockieren nicht das Speichern.
    """
    git_dir = resolve_plans_dir() / ".git"
    if not git_dir.exists():
        return  # Optional — kein Git-Repo, stille Skip

    plan_id = plan.get("plan_id", "unknown")
    current_task = plan.get("current_task", "none")
    done = sum(1 for t in plan.get("tasks", {}).values() if t.get("status") == "completed")
    total = len(plan.get("tasks", {}))

    msg = f"plan: {plan_id[:50]} — task {current_task} ({done}/{total})"

    import subprocess
    try:
        # Add only this plan's JSON file
        add = subprocess.run(
            ["git", "add", "--", f"{plan_id}.json"],
            cwd=resolve_plans_dir(), capture_output=True, text=True, timeout=10,
        )
        if add.returncode != 0:
            return  # Git add failed — silent skip

        # Check if there's anything to commit
        diff = subprocess.run(
            ["git", "diff", "--cached", "--stat"],
            cwd=resolve_plans_dir(), capture_output=True, text=True, timeout=10,
        )
        if not diff.stdout.strip():
            return  # No changes — silent skip

        # Commit — mit expliziter Identitaet: ohne globale git-Config (Server,
        # CI, frisches Test-Root) schlug er fehl und der Plan blieb
        # unversioniert, ohne dass es jemand merkte (Bughunt R14).
        commit = subprocess.run(
            ["git", "-c", "user.name=plan-follow", "-c", "user.email=plan-follow@localhost",
             "commit", "-m", msg],
            cwd=resolve_plans_dir(), capture_output=True, text=True, timeout=30,
        )
        if commit.returncode != 0:
            logger.debug("Auto Git-commit skipped: %s", (commit.stderr or "").strip()[:200])
    except Exception:
        logger.debug("Auto Git-commit failed (best-effort)")
        pass  # Silent skip — Git-Fehler blockieren nicht


# ─── Auto Lock / Unlock ───────────────────────────────────────────────────────


def _auto_lock_task_files(task: dict) -> None:
    """Auto-acquire locks for all files in a task on activation.

    Best-effort: if coord_state isn't available, silently skip.
    Seit v0.5.33 nur mit PLAN_FOLLOW_LOCKS=1 — ohne Flag wuerde die Aktivierung
    eines Plans (auch die Recovery-Adoption) wieder Locks erzeugen, die niemand
    mehr freigibt.
    """
    import os

    if os.environ.get("PLAN_FOLLOW_LOCKS", "").strip().lower() not in ("1", "true", "yes", "on"):
        return
    files = task.get("files", [])
    if not files:
        return
    try:
        from ..coord_state import acquire_lock
        for f in files:
            acquire_lock(f, get_session_id())
    except Exception:
        logger.debug("Auto lock failed (best-effort)")
        pass  # Best-effort


def _auto_unlock_task_files(task: dict) -> None:
    """Auto-release locks for all files in a completed task."""
    files = task.get("files", [])
    if not files:
        return
    try:
        from ..coord_state import release_lock
        for f in files:
            release_lock(f, get_session_id())
    except Exception:
        logger.debug("Auto unlock failed (best-effort)")
        pass  # Best-effort
