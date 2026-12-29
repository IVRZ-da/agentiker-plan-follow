"""base.py — Module state + Persistence + Session for plan_follow tools/ subpackage."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .paths import assert_writable
from .resolver import (
    resolve_archive_dir,
    resolve_plans_dir,
    resolve_plans_index,
    resolve_roadmaps_dir,
)
from .state import STATE

logger = logging.getLogger("plan_follow")

# Main-Thread-Identitaet einmal festhalten: threading.main_thread() ist stabil,
# aber der Vergleich laeuft im Hot-Path (jeder get_session_id()-Aufruf).
_MAIN_THREAD_IDENT = threading.main_thread().ident
# Pro-Thread-Session-ID (R15-A1). STATE.session_id gilt nur fuer den Main-Thread.
_THREAD_SESSION = threading.local()


def _is_main_thread() -> bool:
    """True, wenn der aktuelle Thread der Hauptthread dieses Prozesses ist."""
    return threading.get_ident() == _MAIN_THREAD_IDENT


class PlanConflictError(RuntimeError):
    """Ein anderer Prozess hat den Plan seit dem Laden veraendert.

    Der Schreibvorgang wird abgewiesen und der fremde Stand bleibt erhalten;
    der eigene Stand wird als ``<plan_id>.conflict-<ts>.json`` gesichert.
    """


class PlanGoneError(RuntimeError):
    """Der Plan wurde archiviert oder geloescht — er darf nicht auferstehen."""


def _runtime_session_id() -> str:
    """Echte Session-ID zur Laufzeit — ContextVar des Gateways zuerst.

    ``os.environ`` ist prozessglobal: im Gateway, wo mehrere Sessions im selben Prozess
    laufen, gewinnt sonst die Session, die zuerst gefragt hat — alle anderen erben deren
    ID. Die Auflösung liegt in ``tools/session_scope.py``, weil ``tools/state.py`` sie
    ebenfalls braucht und nicht von hier importieren darf.
    """
    from .session_scope import runtime_session_id

    return runtime_session_id()


def get_session_id() -> str:
    """Get the current Hermes session ID, with fallback.

    Reihenfolge: ContextVar des Gateways (pro Session korrekt) → Env → prozessweiter
    Cache (nur Main-Thread) → UUID.

    Fremde Threads bekommen eine **thread-lokale** ID. ``STATE.session_id`` ist
    prozessweit; im Gateway laufen mehrere Sessions im selben Prozess, und ein
    Worker-/MCP-Thread ohne eigenen Runtime-Kontext erbte bisher die ID des
    Main-Threads — Locks, ``sessions.json`` und Drift-Zustand landeten damit unter
    einer fremden Session (Bughunt R15-A1).
    """
    runtime = _runtime_session_id()
    if runtime:
        if _is_main_thread() and STATE.session_id != runtime:
            STATE.session_id = runtime
        return runtime
    if not _is_main_thread():
        sid = getattr(_THREAD_SESSION, "session_id", None)
        if not sid:
            sid = str(uuid.uuid4())
            _THREAD_SESSION.session_id = sid
        return sid
    if STATE.session_id:
        return STATE.session_id
    sid = str(uuid.uuid4())
    STATE.session_id = sid
    return sid


def reset_session_id() -> None:
    """Reset the cached session ID (for testing)."""
    STATE.session_id = None
    _THREAD_SESSION.session_id = None


# ─── In-Memory Cache ─────────────────────────────────────────────────────────

def _reset_cache():
    STATE.active_plan = None
    STATE.active_plan_id = None
    STATE.active_plan_sig = None


# ─── Tool Usage Metrics ────────────────────────────────────────────────────────

def reset_tool_metrics():
    """Reset metrics and drift warnings for a new task."""
    STATE.tool_metrics = {}
    STATE.drift_warnings = []
    STATE.drift_warnings_scope = _drift_scope()


def _drift_scope() -> str:
    """Zuordnung einer Drift-Warnung: (Session, Task).

    ``STATE`` ist prozessweit; mehrere Sessions koennen sich einen Prozess
    teilen (Gateway). Ohne Scope zeigte der Banner einer Session die
    Drift-Meldungen einer fremden (Bughunt 2026-11-22, P3-1).
    """
    tid = ""
    if STATE.active_plan:
        tid = str(STATE.active_plan.get("current_task") or "")
    return f"{get_session_id() or '-'}:{tid}"


def record_tool_call(tool_name: str, duration_ms: int, status: str):
    """Record a tool call for the active plan/task."""
    if not STATE.active_plan or not STATE.active_plan.get("current_task"):
        return
    tid = STATE.active_plan.get("current_task", "?")
    if tid not in STATE.tool_metrics:
        STATE.tool_metrics[tid] = {"total_calls": 0, "total_ms": 0, "by_category": {}}
    STATE.tool_metrics[tid]["total_calls"] += 1
    STATE.tool_metrics[tid]["total_ms"] += duration_ms
    cat = tool_name.split("_")[0] if "_" in tool_name else tool_name
    STATE.tool_metrics[tid].setdefault("by_category", {}).setdefault(cat, {"calls": 0, "ms": 0})
    STATE.tool_metrics[tid]["by_category"][cat]["calls"] += 1
    STATE.tool_metrics[tid]["by_category"][cat]["ms"] += duration_ms

def record_drift_warning(message: str):
    """Record a proactive drift warning from the post_tool_call hook."""
    scope = _drift_scope()
    if STATE.drift_warnings_scope != scope:
        # Fremder Scope: die alten Meldungen gehoeren einer anderen
        # Session/Task und duerfen hier nicht weiterleben.
        STATE.drift_warnings = []
        STATE.drift_warnings_scope = scope
    if message not in STATE.drift_warnings:
        STATE.drift_warnings.append(message)
        logger.info("Drift warning recorded: %s", message)


def get_tool_metrics() -> dict:
    """Get current task's tool usage metrics."""
    if not STATE.active_plan or not STATE.active_plan.get("current_task"):
        return {}
    tid = STATE.active_plan["current_task"]
    return STATE.tool_metrics.get(tid, {})


def get_drift_warnings() -> list[str]:
    """Get drift warnings der EIGENEN Session/Task.

    Warnungen einer fremden Session werden nicht angezeigt; eine Warnung ohne
    gesetzten Scope (Altbestand) bleibt sichtbar.
    """
    if STATE.drift_warnings_scope is not None and STATE.drift_warnings_scope != _drift_scope():
        return []
    return list(STATE.drift_warnings)


# ─── Plans Index (Cross-Session Recovery) ─────────────────────────────────────


def _to_utc_iso(value: object) -> str:
    """Best-effort: beliebigen ISO-Timestamp nach UTC-aware normalisieren.

    Legacy-Werte in plans_index.json waren naiv/lokal, neue sind UTC-aware.
    Gemischte Werte machen jeden Vergleich/Sortierung um 1-2h falsch bzw. werfen
    TypeError beim Subtrahieren.
    """
    if not value:
        return ""
    text = str(value)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if dt.tzinfo is None:
        dt = dt.astimezone()  # naiver Wert = lokale Zeit
    return dt.astimezone(timezone.utc).isoformat()


INDEX_OWNER_TTL_MINUTES = 180
_INDEX_WARNED: set = set()


def _parse_ts(value: object) -> Optional[datetime]:
    """ISO-Timestamp tolerant lesen (naiv = UTC annehmen, wie coord_state es schreibt)."""
    text = str(value or "")
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _session_registry() -> dict:
    try:
        from .. import coord_state

        return coord_state.get_sessions() or {}
    except Exception:  # Koordination ist Komfort, nie Pflicht
        logger.debug("sessions.json nicht lesbar", exc_info=True)
        return {}


def index_owner(plan_id: str, ttl_minutes: int = INDEX_OWNER_TTL_MINUTES) -> str:
    """Session-ID, die diesen Plan laut sessions.json frisch hält — sonst ``""``.

    „Frisch" heißt: ``last_seen`` liegt innerhalb von ``ttl_minutes``. Eine tote Session
    darf den Index nicht blockieren, sonst wäre ein abgestürzter Prozess eine Dauerbremse.
    Die eigene Session zählt nicht als fremder Besitzer.
    """
    if not plan_id:
        return ""
    me = get_session_id()
    now = datetime.now(timezone.utc)
    for sid, info in _session_registry().items():
        if sid == me or not isinstance(info, dict):
            continue
        if (info.get("plan_id") or "") != plan_id:
            continue
        seen = _parse_ts(info.get("last_seen") or info.get("registered"))
        if seen is None:
            continue
        if (now - seen).total_seconds() <= ttl_minutes * 60:
            return sid
    return ""


def _foreign_plan_owner(plan_id: str) -> str:
    """Session-ID, die diesen Plan gerade haelt — ``""`` wenn frei oder eigener Plan.

    Die Disk-Recovery ist kein Besitzakt: ohne diese Pruefung adoptiert eine
    frische Session im selben Gateway den Plan einer anderen und mutiert dessen
    Tasks (Bughunt R14, P1).
    """
    if not plan_id:
        return ""
    try:
        return index_owner(plan_id)
    except Exception:  # Koordination ist Komfort, nie Pflicht
        logger.debug("Besitzpruefung fuer '%s' nicht moeglich", plan_id, exc_info=True)
        return ""


def _write_json_atomic(path: Path, data: dict) -> None:
    """JSON atomar schreiben — tempfile + os.replace, kein halber Index bei Crash."""
    assert_writable(path)
    # parent anlegen: mkstemp scheiterte in einem frischen PLANS_DIR und der
    # OSError wurde vom Aufrufer als Warnung geschluckt — der Index blieb still
    # veraltet (Bughunt R15-A13).
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.debug("mkdir fuer %s fehlgeschlagen", path.parent, exc_info=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _register_own_plan(plan: dict) -> None:
    """Eigenen Plan in sessions.json führen, wenn der globale Index belegt ist."""
    try:
        from .. import coord_state
        from .session_scope import scope_key

        # Ohne Gateway-Kontext (CLI-Skript, Fremd-Thread) liefert
        # get_session_id() eine frische UUID. Sie als Besitzer einzutragen
        # machte den eigenen Plan 180 min lang "fremd" — und das Register wurde
        # in genau diesem Fall gar nicht geschrieben (Bughunt R16-A3).
        if not scope_key():
            return
        sid = get_session_id()
        if not sid:
            return
        payload = {"plan_id": plan.get("plan_id", ""), "goal": plan.get("goal", "")}
        if coord_state.get_session(sid):
            coord_state.update_session(sid, **payload)
        else:
            coord_state.register_session(sid, **payload)
    except Exception:  # pragma: no cover - defensiv
        logger.debug("eigene Session konnte nicht registriert werden", exc_info=True)


def index_status_hint() -> str:
    """Hinweis, wenn plans_index.json auf den Plan einer anderen lebenden Session zeigt."""
    try:
        if not resolve_plans_index().exists():
            return ""
        index = _load_plans_index()
    except Exception:
        return ""
    mine = STATE.active_plan_id or ""
    # Session-faehiger Index (0.6.8): traegt der eigene sessions-Eintrag den aktiven
    # Plan, ist der geteilte Legacy-Anker kein Problem mehr — kein Hinweis.
    sid = _own_index_session()
    if sid and mine:
        eigener = _index_sessions(index).get(sid)
        if isinstance(eigener, dict) and (eigener.get("plan_id") or "") == mine:
            return ""
    foreign_plan = (index.get("active_plan_id") or "").strip()
    if not foreign_plan or foreign_plan == mine:
        return ""
    owner = index_owner(foreign_plan)
    if not owner:
        return ""
    return (f"plans_index.json zeigt auf '{foreign_plan}' (Session {owner[:20]}), nicht auf "
            f"deinen Plan '{mine or '-'}'. Der Index ist geteilt, dein Plan bleibt davon "
            f"unberührt — fremde Task-IDs in Fehlermeldungen kommen daher.")


@contextmanager
def plans_index_lock():
    """Prozessuebergreifender Lock fuer den plans_index-Read-modify-write.

    ``_update_plans_index`` las, entschied und schrieb ohne Lock; zwei
    gleichzeitige Plananlagen sahen beide einen freien Index und der letzte
    Write gewann — der Recovery-Anker des Verlierers war weg (Bughunt R15-A3).
    """
    lock_path = resolve_plans_dir() / ".plans_index.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+")  # noqa: SIM115 - muss ueber den Lock-Block leben
    except OSError:
        logger.debug("plans_index-Lock nicht anlegbar, RMW ohne Lock", exc_info=True)
        yield
        return
    try:
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            logger.debug("plans_index flock nicht verfuegbar", exc_info=True)
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        try:
            fh.close()
        except OSError:
            pass


INDEX_VERSION = 2
#: sessions-Eintraege im Index aelter als die TTL gelten als verwaist (Stale-Cleanup
#: beim Schreiben, 0.6.8). Ob eine Session noch lebt, fuehrt coord_state/sessions.json.
_INDEX_SESSION_TTL_SECONDS = 14 * 24 * 3600


def _load_plans_index() -> dict:
    """plans_index.json lesen (v1 wie v2); fehlende/kaputte Datei -> leeres dict."""
    try:
        data = json.loads(resolve_plans_index().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _index_sessions(index: dict) -> dict:
    """sessions-Map des Index (v2) — v1-Indexe haben keine."""
    sessions = index.get("sessions") if isinstance(index, dict) else None
    return sessions if isinstance(sessions, dict) else {}


def _prune_index_sessions(index: dict, now: datetime | None = None) -> int:
    """Entfernt kaputte und verwaiste sessions-Eintraege (0.6.8).

    Kaputt = kein dict oder ohne ``plan_id``; verwaist = ``updated`` fehlt/unlesbar oder
    liegt mehr als die TTL zurueck.
    """
    sessions = _index_sessions(index)
    if not sessions:
        return 0
    jetzt = now or datetime.now(timezone.utc)
    entfernt = 0
    for sid, entry in list(sessions.items()):
        if not isinstance(entry, dict) or not entry.get("plan_id"):
            sessions.pop(sid, None)
            entfernt += 1
            continue
        stamp = entry.get("updated")
        try:
            ts = datetime.fromisoformat(str(stamp))
        except (TypeError, ValueError):
            sessions.pop(sid, None)
            entfernt += 1
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if (jetzt - ts).total_seconds() > _INDEX_SESSION_TTL_SECONDS:
            sessions.pop(sid, None)
            entfernt += 1
    if entfernt:
        index["sessions"] = sessions
    return entfernt


def _own_index_session() -> str:
    """Eigene Session-ID fuers Index-Mapping ("" ohne Gateway-Kontext)."""
    try:
        from .session_scope import scope_key

        return scope_key()
    except Exception:  # pragma: no cover - Session-Kontext ist Komfort
        return ""


def _update_plans_index(plan: dict) -> None:
    """Write active plan info to a small index file for session recovery.

    Der Index ist EIN geteiltes Feld. Hält ihn gerade eine andere lebende Session, wird er
    nicht überschrieben: der eigene Plan lebt dann in ``sessions.json`` weiter (und in der
    eigenen Plan-Datei), der fremde Anker bleibt für dessen Recovery intakt. Vorher gewann
    schlicht der letzte Schreiber — und die andere Session verlor ihren aktiven Plan.

    Seit 0.6.8 fuehrt der Index zusaetzlich ``sessions: {sid: {plan_id, ...}}``: der eigene
    Eintrag wird IMMER geschrieben (auch wenn der Legacy-Anker fremd ist).

    Lesen und Schreiben laufen unter ``plans_index_lock()`` (Bughunt R15-A3), und der
    eigene Plan wird *vor* dem Schreiben in ``sessions.json`` registriert — sonst sieht
    die Besitz-Prüfung den ersten Schreiber nicht.
    """
    with plans_index_lock():
        _update_plans_index_locked(plan)


def _update_plans_index_locked(plan: dict) -> None:
    index = _load_plans_index()
    index["index_version"] = INDEX_VERSION
    sessions = _index_sessions(index)
    index["sessions"] = sessions
    index["last_updated"] = datetime.now(timezone.utc).isoformat()
    _prune_index_sessions(index)

    sid = _own_index_session()
    owns_current = bool(plan.get("current_task"))
    if sid:
        if owns_current:
            sessions[sid] = {
                "plan_id": plan.get("plan_id", ""),
                "goal": (plan.get("goal") or "")[:80],
                "since": _to_utc_iso(plan.get("created", "")),
                "updated": index["last_updated"],
            }
        else:
            sessions.pop(sid, None)

    if owns_current:
        foreign = (index.get("active_plan_id") or "").strip()
        if foreign and foreign != plan.get("plan_id"):
            owner = index_owner(foreign)
            if owner:
                _register_own_plan(plan)
                key = (owner, plan.get("plan_id", ""))
                if key not in _INDEX_WARNED:
                    _INDEX_WARNED.add(key)
                    wo = (f"steht in sessions['{sid[:20]}']" if sid
                          else "hat keinen sessions-Eintrag (kein Session-Kontext)")
                    hint = (f"plans_index.json gehört Session {owner[:20]} (Plan '{foreign}') — "
                            f"eigener Plan '{plan.get('plan_id')}' {wo}, "
                            f"nicht als globaler Anker")
                    # record_drift_warning setzt den Scope; ein roher append landete
                    # im Scope der zuletzt schreibenden fremden Session (R15-A12).
                    try:
                        from .. import plan_core

                        plan_core.record_drift_warning(hint)
                    except Exception:  # pragma: no cover - Anzeige darf nie werfen
                        STATE.drift_warnings.append(hint)
                    logger.info(hint)
                # Eigener sessions-Eintrag + last_updated muessen trotzdem auf Platte.
                try:
                    _write_json_atomic(resolve_plans_index(), index)
                except OSError:
                    logger.warning("plans_index.json could not be written")
                return
        # Eigene Registrierung VOR dem Anker: damit ist der Besitz fuer die
        # naechste Session auch dann sichtbar, wenn sie den Index liest.
        _register_own_plan(plan)
        index["active_plan_id"] = plan["plan_id"]
        index["active_goal"] = plan.get("goal", "")[:80]
        index["active_since"] = _to_utc_iso(plan.get("created", ""))
    else:
        # Erledigter/abgebrochener Plan darf nicht als "aktiv" gelten. Sonst
        # zeigt plans_index.json dauerhaft auf einen 14/14-Plan und jede
        # Recovery adoptiert ihn erneut. Zeigt der Anker aber auf den Plan
        # einer ANDEREN lebenden Session, bleibt er unangetastet (Bughunt R14).
        current = (index.get("active_plan_id") or "").strip()
        if current and index_owner(current):
            logger.info("plans_index bleibt auf Plan '%s' (fremde lebende Session)", current)
        else:
            index.pop("active_plan_id", None)
            index.pop("active_goal", None)
            index.pop("active_since", None)
    try:
        _write_json_atomic(resolve_plans_index(), index)
    except OSError:
        logger.warning("plans_index.json could not be written")


def _clear_plans_index() -> None:
    """Remove active plan entry from plans_index.json — unter plans_index_lock.

    Seit 0.6.8 mutiert Clear auch die geteilte ``sessions``-Map; ohne Lock konnte ein
    paralleler ``_update_plans_index`` dessen frischen Eintrag ueberschreiben.
    """
    with plans_index_lock():
        _clear_plans_index_locked()


def _clear_plans_index_locked() -> None:
    """Remove active plan entry from plans_index.json — nur eigene/freie Anker.

    Der Index ist geteilt: zeigt er auf den Plan einer anderen lebenden Session,
    bleibt der Legacy-Anker stehen, sonst verliert diese Session ihren Recovery-Anker
    und adoptiert beim naechsten Aufruf irgendeinen fremden Plan (Bughunt R14).
    Der eigene ``sessions``-Eintrag (0.6.8) wird immer entfernt; die sessions-Map wird
    dabei mit derselben TTL geprueft wie beim Schreiben.
    """
    index = _load_plans_index()
    index["index_version"] = INDEX_VERSION
    _prune_index_sessions(index)
    sessions = _index_sessions(index)
    sid = _own_index_session()
    if sid:
        sessions.pop(sid, None)
    index["sessions"] = sessions
    current = (index.get("active_plan_id") or "").strip()
    if current and index_owner(current):
        logger.info("plans_index bleibt auf Plan '%s' (fremde lebende Session)", current)
    else:
        index.pop("active_plan_id", None)
        index.pop("active_goal", None)
        index.pop("active_since", None)
    index["last_updated"] = datetime.now(timezone.utc).isoformat()
    try:
        _write_json_atomic(resolve_plans_index(), index)
    except OSError:
        logger.warning("plans_index.json could not be written")


def _recover_plan_from_disk() -> Optional[str]:
    """Find the most recent active plan on disk.

    Search order:
    1. plans_index.json → sessions[eigene Session] zuerst, dann active_plan_id (Legacy),
       only if plan has a current_task
    2. Newest .json with current_task set (actively in progress)

    Returns plan_id or None (no in-progress plan on disk).
    """
    # 1. Index file — only if the plan has a valid current_task
    #    0.6.8: zuerst der sessions-Eintrag der eigenen Session, dann der Legacy-Anker.
    if resolve_plans_index().exists():
        try:
            index = _load_plans_index()
            kandidaten: list[str] = []
            sid = _own_index_session()
            if sid:
                eintrag = _index_sessions(index).get(sid)
                if isinstance(eintrag, dict) and eintrag.get("plan_id"):
                    kandidaten.append(str(eintrag["plan_id"]))
            if index.get("active_plan_id"):
                kandidaten.append(str(index.get("active_plan_id")))
            for pid in kandidaten:
                if pid and _safe_plan_id(pid) and _plan_path(pid).exists():
                    plan = _load_plan(pid)
                    if plan and plan.get("current_task"):
                        logger.info("Disk-Recovery (Index): Plan '%s' loaded from index", pid)
                        return pid
        except (json.JSONDecodeError, KeyError, OSError):
            pass

    # 2. Neueste JSON mit current_task != null
    # stat() im Sort-Key absichern: zwischen glob() und stat() kann eine andere
    # Session die Datei loeschen (plan_delete/plan_archive) — der
    # FileNotFoundError traf sonst _get_active_plan und jeden Lesepfad
    # (Bughunt R15-A9).
    def _mtime_key(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    json_files = sorted(
        resolve_plans_dir().glob("*.json"),
        key=_mtime_key, reverse=True,
    )
    for f in json_files:
        if f.name == "plans_index.json":
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("current_task"):
                pid = data.get("plan_id", f.stem)
                logger.info("Disk-Recovery (Active): Plan '%s' loaded from active JSON", pid)
                return pid
        except (json.JSONDecodeError, OSError):
            continue

    # No in-progress plan found — return None so _get_active_plan() stays empty
    return None


# ─── JSON Persistence ─────────────────────────────────────────────────────────

def _ensure_dirs() -> None:
    """Lazy init: create data dirs on first write (not at module import)."""
    plans_dir = resolve_plans_dir()
    roadmaps_dir = resolve_roadmaps_dir()
    assert_writable(plans_dir)
    assert_writable(roadmaps_dir)
    plans_dir.mkdir(parents=True, exist_ok=True)
    roadmaps_dir.mkdir(parents=True, exist_ok=True)


def invalid_plan_id_message(plan_id: str) -> str:
    """Klartext-Fehler fuer eine plan_id, die aus PLANS_DIR herausfuehren wuerde."""
    return (
        f"Ungueltige plan_id {plan_id!r}: Pfadtrenner, '..' und ein fuehrender Punkt "
        f"sind nicht erlaubt — Plan-Dateien liegen flach in {resolve_plans_dir()}."
    )


def _plan_path(plan_id: str) -> Path:
    """Pfad einer Plan-Datei — nur fuer IDs, die PLANS_DIR nicht verlassen koennen.

    Bughunt 2026-12-02 (R13-20): ``_safe_plan_id`` existierte, wurde aber nur fuer den
    fts5-Spiegel benutzt. ``plan_delete(plan_id="../x")`` loeschte damit jede beliebige
    ``*.json`` ausserhalb von PLANS_DIR, ``create_plan(plan_id_override="../x")`` liess
    eine rohe FileNotFoundError aus dem Tool entkommen. Die Pruefung sitzt jetzt in der
    einzigen Pfad-Fabrik, damit jeder Lese-/Schreib-/Loeschpfad sie zwangslaeufig nutzt.
    """
    if not _safe_plan_id(plan_id):
        raise ValueError(invalid_plan_id_message(plan_id))
    return resolve_plans_dir() / f"{plan_id}.json"


def _plan_disk_signature(plan_id: str) -> Optional[tuple]:
    """Signatur der Plan-Datei: (mtime_ns, size, sha256).

    Die Signatur ist die einzige Verbindung zwischen Prozess-Cache und Platte.
    Sie wird nach jedem Write gesetzt und bei jedem ``_get_active_plan()``
    geprueft — damit kann der Banner keinen Stand behaupten, der auf der Platte
    nicht (mehr) gilt.
    """
    path = _plan_path(plan_id)
    try:
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        logger.warning("Signatur fuer Plan '%s' nicht lesbar: %s", plan_id, exc)
        return None
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = 0
    return (mtime, len(data), hashlib.sha256(data).hexdigest())


def _looks_like_python_process(pid: int) -> bool:
    """True, wenn /proc/<pid>/cmdline auf einen Python-Prozess deutet.

    Fuer die Stale-Erkennung des Plan-Locks: eine lebende PID, die nicht zu
    einem Python-Prozess gehoert, ist nach einem Reboot eine wiederverwendete
    PID (Bughunt R15-A8).
    """
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        return False
    return "python" in cmdline.lower()


@contextmanager
def plan_write_lock(plan_id: str, timeout: float = 5.0):
    """Exklusiver Lock um das Schreiben eines Plans (Bughunt 2026-11-22, P1).

    Ohne Lock lagen Signaturpruefung und ``os.replace`` in zwei Schritten: zwei
    Schreiber konnten beide die Pruefung bestehen und dann beide schreiben —
    der letzte gewinnt, der erste Commit ist weg. Der Lock serialisiert nur das
    Fenster; die Signaturpruefung bleibt die eigentliche Konflikterkennung.

    Fail-open: laesst sich der Lock nach ``timeout`` nicht nehmen, wird trotzdem
    geschrieben (mit Warnung) — ein haengender Lock darf den Plan nicht sperren.
    """
    _ensure_dirs()
    # Pfad-Validierung VOR dem Lock-Pfad: bis 0.5.56 entstand die Datei
    # "{plan_id}.lock" auch fuer plan_id="../../x" ausserhalb von PLANS_DIR
    # (Bughunt R15-A7).
    if not _safe_plan_id(plan_id):
        raise ValueError(invalid_plan_id_message(plan_id))
    lock_dir = resolve_plans_dir() / ".locks"
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        yield
        return

    lock_path = lock_dir / f"{plan_id}.lock"
    fd = None
    owned = False
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}".encode())
            owned = True
            break
        except FileExistsError:
            # Nur echte Leichen uebernehmen: PID aus der Datei lesen und pruefen,
            # ob der Prozess noch lebt. Die reine mtime-Regel stahl den Lock auch
            # einem gesunden Halter >60 s (Bughunt R14, P2) — danach schrieben
            # zwei Prozesse gleichzeitig und der finally-Block unlinkte einen
            # fremden Lock.
            stale = False
            try:
                raw = lock_path.read_text(encoding="utf-8", errors="replace").strip()
                holder = int(raw.split()[0]) if raw else 0
                if holder > 0:
                    try:
                        os.kill(holder, 0)
                    except ProcessLookupError:
                        stale = True
                    except PermissionError:
                        stale = False  # fremder Nutzer, aber lebendig
                    else:
                        # Lebt die PID, kann sie trotzdem fremd sein (Reboot mit
                        # PID-Reuse, anderer PID-Namespace): dann blockierte die
                        # Datei JEDEN Write dauerhaft 5 s (Bughunt R15-A8).
                        # Nur ein alter Lock auf einen Nicht-Python-Prozess gilt
                        # als Leiche; ein echter Halter schreibt in Sekunden.
                        try:
                            age = time.time() - lock_path.stat().st_mtime
                        except OSError:
                            age = 0.0
                        if age > 300 and not _looks_like_python_process(holder):
                            stale = True
                elif time.time() - lock_path.stat().st_mtime > 60:
                    stale = True  # Altbestand ohne PID
            except (OSError, ValueError):
                pass
            if stale:
                # Atomar uebernehmen: ``os.replace`` gelingt nur einem Prozess,
                # zwei gleichzeitige Stealer koennen nicht beide gewinnen.
                stale_path = lock_path.with_name(f"{lock_path.name}.stale.{os.getpid()}")
                try:
                    os.replace(lock_path, stale_path)
                    stale_path.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            if time.monotonic() > deadline:
                logger.warning(
                    "plan_write_lock(%s): Timeout nach %.1fs — schreibe ohne Lock", plan_id, timeout
                )
                break
            time.sleep(0.02)
        except OSError as exc:
            logger.warning("plan_write_lock(%s) nicht moeglich: %s", plan_id, exc)
            break

    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if owned:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass


_BAK_MAX_AGE_DAYS = 30
_BAK_ORPHAN_AGE_DAYS = 14
_BAK_PRUNE_INTERVAL = 3600.0
_bak_pruned_at = 0.0


def prune_plan_backups(
    max_age_days: int = _BAK_MAX_AGE_DAYS,
    dir_path: Optional[Path] = None,
    now: Optional[float] = None,
    orphan_age_days: int = _BAK_ORPHAN_AGE_DAYS,
) -> int:
    """Alte ``*.json.bak``-Backups der Plan-Dateien entfernen.

    ``_save_plan_locked`` kopiert vor jedem Ueberschreiben den alten Stand nach
    ``<plan_id>.json.bak``; gelesen wird die Kopie nur bei beschaedigter JSON
    (``_load_plan``). Aufgeraeumt wurde sie nie: 463 Dateien / 2,7 MB lagen in
    ``~/.hermes/plans`` (Befund 2026-12-22). Sehr alte Backups sind fuer die
    Recovery wertlos — TTL statt Anzahl, damit jeder Plan seine letzte Sicherung
    behaelt.

    Waisen (keine passende ``<plan_id>.json`` mehr im Verzeichnis, z. B. nach
    Archivieren/Loeschen) verfallen frueher: ``orphan_age_days`` (14) statt
    ``max_age_days`` (30). Junge Backups bleiben in jedem Fall liegen.
    """
    directory = Path(dir_path) if dir_path is not None else Path(resolve_plans_dir())
    now_ts = time.time() if now is None else now
    cutoff = now_ts - max_age_days * 86400
    orphan_cutoff = now_ts - orphan_age_days * 86400
    removed = 0
    try:
        kandidaten = list(directory.glob("*.json.bak"))
    except OSError:
        return 0
    for bak in kandidaten:
        try:
            plan_file = directory / (bak.name[: -len(".json.bak")] + ".json")
            limit = cutoff if plan_file.is_file() else orphan_cutoff
            if bak.stat().st_mtime < limit:
                bak.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _maybe_prune_plan_backups() -> None:
    """Throttled: hoechstens einmal pro Stunde pro Prozess (Save-Hotpath)."""
    global _bak_pruned_at
    now = time.monotonic()
    if _bak_pruned_at and now - _bak_pruned_at < _BAK_PRUNE_INTERVAL:
        return
    _bak_pruned_at = now
    try:
        prune_plan_backups()
    except Exception:  # pragma: no cover - Aufraeumen darf Speichern nie stoeren
        logger.debug("prune_plan_backups failed", exc_info=True)


def _save_plan(plan: dict, expected_sig=None) -> None:
    """Persist a plan unter exklusivem Lock (siehe ``plan_write_lock``).

    ``expected_sig`` ist der Stand, den der Aufrufer geladen hat; ``None`` heisst
    "gegen die Signatur des aktiven Plans pruefen".
    """
    plan_id = plan.get("plan_id") if isinstance(plan, dict) else None
    if not plan_id:
        raise ValueError("_save_plan: 'plan_id' fehlt — Schreiben abgelehnt (Datenverlust-Schutz)")
    with plan_write_lock(plan_id):
        _save_plan_locked(plan, expected_sig=expected_sig)


def _save_plan_locked(plan: dict, expected_sig=None) -> None:
    """Persist a plan — konfliktgeschuetzt und atomar.

    Datenverlust-Schutz (v0.5.32): ein Plan ohne ``plan_id`` oder ohne ``tasks``
    wird nie geschrieben.

    v0.5.33 (Schreibpfad):
    * Ein archivierter/geloeschter Plan wird nicht wiederbelebt (PlanGoneError).
    * Hat ein anderer Prozess seit dem Laden geschrieben, wird nicht
      ueberschrieben (PlanConflictError + Konfliktkopie).
    * Geschrieben wird ueber tempfile + os.replace (kein halber Plan bei Crash).
    * Die Signatur wird NACH dem Write gesetzt, sonst meldet der naechste
      Lesezugriff einen Konflikt mit sich selbst.
    """
    _ensure_dirs()
    plan_id = plan.get("plan_id") if isinstance(plan, dict) else None
    if not plan_id:
        raise ValueError("_save_plan: 'plan_id' fehlt — Schreiben abgelehnt (Datenverlust-Schutz)")
    if not plan.get("tasks"):
        raise ValueError(
            f"_save_plan: Plan '{plan_id}' hat keine Tasks — Schreiben abgelehnt (Datenverlust-Schutz)"
        )

    path = _plan_path(plan_id)
    assert_writable(path)

    # Archivierter Plan darf nicht auferstehen
    archived = resolve_archive_dir() / f"{plan_id}.json"
    if archived.exists():
        raise PlanGoneError(
            f"Plan '{plan_id}' ist archiviert — Schreiben abgelehnt. "
            "Zum Weiterarbeiten plan_restore() benutzen."
        )

    disk_sig = _plan_disk_signature(plan_id)
    # Vergleichsbasis: der vom Aufrufer geladene Stand (expected_sig) oder — beim
    # aktiven Plan — die Signatur in STATE. Die Pruefung laeuft HIER unter dem
    # Schreib-Lock (kein TOCTOU-Fenster mehr, Review p4 R3); fremde plan_id-Updates
    # bringen ihre erwartete Signatur mit (vorher war die Pruefung fuer sie aus).
    erwartet = expected_sig
    if erwartet is None and str(STATE.active_plan_id or "") == str(plan_id):
        erwartet = STATE.active_plan_sig
    if disk_sig is not None and erwartet is not None and disk_sig != erwartet:
        conflict_path = path.with_name(
            f"{plan_id}.conflict-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        )
        try:
            conflict_path.write_text(
                json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning("Konfliktkopie fuer '%s' fehlgeschlagen: %s", plan_id, exc)
        raise PlanConflictError(
            f"Plan '{plan_id}' wurde von einem anderen Prozess geaendert. "
            f"Eigener Stand gesichert unter {conflict_path.name}. "
            "Bitte plan_select()/plan_current() neu laden und wiederholen."
        )

    # .bak aus dem alten Inhalt
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing = {}
        if isinstance(existing, dict) and existing.get("tasks"):
            try:
                bak = path.with_suffix(".json.bak")
                shutil.copy2(path, bak)
                # copy2 uebernimmt die mtime des ALTEN Plans: ein seit >30 Tagen
                # nicht gespeicherter Plan haette sonst einen "frischen" Backup
                # mit altem Datum, den der TTL-Prunierer sofort loescht (Review
                # a2, 23.12.). Backup-Zeitpunkt = jetzt.
                try:
                    os.utime(bak, None)
                except OSError:
                    pass
            except OSError:
                logger.warning("plan backup failed for %s", path)

    payload = json.dumps(plan, indent=2, ensure_ascii=False)
    tmp_path = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{plan_id}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass

    STATE.active_plan = plan
    STATE.active_plan_id = plan["plan_id"]
    STATE.active_plan_sig = (path.stat().st_mtime_ns, len(payload.encode("utf-8")), hashlib.sha256(payload.encode("utf-8")).hexdigest())
    _update_plans_index(plan)
    _maybe_prune_plan_backups()

    # Optional: Git-Commit wenn PLANS_DIR ein Git-Repo ist
    # Nur bei create_plan oder complete_task (nicht bei jedem update)
    from .coordination import _git_commit_if_active  # noqa: F811
    _git_commit_if_active(plan)


# Plaene, deren Datei existiert, aber nicht parsebar ist. Ein solcher Plan
# darf NICHT still durch einen anderen ersetzt werden (Bughunt 2026-11-22,
# P2/B-17): der Nutzer arbeitet sonst unwissentlich in einem fremden Plan.
_CORRUPT_PLANS: dict[str, str] = {}


def plan_corrupt_info() -> Optional[dict]:
    """Zuletzt erkannte Beschaedigung melden (oder None).

    Der Banner/Hook fragt das ab, statt eine JSONDecodeError-Exception zu
    schlucken und mit dem naechsten Plan weiterzumachen.
    """
    if not _CORRUPT_PLANS:
        return None
    # Zuletzt eingetragener Plan (dict ist insertion-ordered). next(iter(...))
    # lieferte den AELTESTEN offenen Eintrag: nach mehreren beschaedigten
    # Plaenen im selben Prozess (Tests unter xdist) meldete der Banner den
    # falschen — und Tests, die auf ihre eigene plan_id pruefen, wurden flaky.
    pid, reason = next(reversed(_CORRUPT_PLANS.items()))
    return {"plan_id": pid, "reason": reason}


def _keep_cache_on_corruption(plan_id: str) -> bool:
    """True, wenn die Datei existiert, aber kaputt ist.

    In dem Fall bleibt der zuletzt bekannte Stand im Cache und wird
    zurueckgegeben, statt die Kette zum naechsten Plan auf der Platte
    weiterzulaufen — der stille Planwechsel war der eigentliche Schaden
    (Bughunt 2026-11-22, P2/B-17).
    """
    if plan_id not in _CORRUPT_PLANS:
        return False
    logger.error(
        "Plan '%s' ist beschaedigt (%s) — Cache-Stand bleibt aktiv, "
        "kein Wechsel in einen anderen Plan. Siehe plan_corrupt_info().",
        plan_id, _CORRUPT_PLANS[plan_id],
    )
    return True


def _load_plan(plan_id: str) -> Optional[dict]:
    """Plan von der Platte lesen. Kaputte/unlesbare Dateien liefern None.

    Bewusst tolerant: ein gleichzeitiger Writer darf den Banner nicht mit einer
    JSONDecodeError-Exception aus dem Hook katapultieren. Ist die Datei
    nachweislich beschaedigt, wird der Grund in ``_CORRUPT_PLANS`` vermerkt und
    — falls vorhanden — die ``.bak`` gelesen (die bis 0.5.42 zwar geschrieben,
    aber nie benutzt wurde).
    """
    if not _safe_plan_id(plan_id):
        # Lesepfad bleibt tolerant: ein Hook oder Banner darf an einer kaputten ID
        # nicht werfen (Bughunt 2026-12-02, R13-20).
        logger.warning("Plan-ID %r enthaelt Pfadanteile — Lesezugriff verweigert", plan_id)
        return None
    path = _plan_path(plan_id)
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        _CORRUPT_PLANS.pop(plan_id, None)
        return None
    except OSError as exc:
        logger.warning("Plan '%s' nicht lesbar: %s", plan_id, exc)
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        _CORRUPT_PLANS[plan_id] = f"JSON beschaedigt: {exc}"
        logger.warning("Plan '%s' ist beschaedigt (JSON): %s", plan_id, exc)
        bak = path.with_suffix(path.suffix + ".bak")
        try:
            backup = json.loads(bak.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if isinstance(backup, dict):
            logger.warning(
                "Plan '%s': Stand aus %s gelesen (unbestaetigt — Datei ist kaputt)",
                plan_id, bak.name,
            )
            return backup
        return None
    _CORRUPT_PLANS.pop(plan_id, None)
    return data if isinstance(data, dict) else None


_SAFE_PLAN_ID_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
)


def _safe_plan_id(plan_id: str) -> bool:
    """plan_id ohne Pfadanteile — schuetzt vor Traversal ueber den Spiegel.

    Eine Whitelist waere zu streng: 36 von 138 Bestands-IDs enthalten '&', ':'
    oder Umlaute (Legacy-IDs, ``plan_id_override``). Verboten wird nur, was aus
    PLANS_DIR herausfuehren kann: Pfadtrenner, ``..``, fuehrender Punkt,
    Steuerzeichen.
    """
    # R18-C6: Handler reichen plan_id ungecastet durch — int/list/dict wuerden
    # bei len()/startswith() mit TypeError/AttributeError aus dem Tool fliegen.
    if not isinstance(plan_id, str) or not plan_id or len(plan_id) > 200:
        return False
    if plan_id.startswith(".") or ".." in plan_id:
        return False
    return not any(bad in plan_id for bad in ("/", "\\", "\x00", "\n", "\r"))


def _get_active_plan(recover: bool = True) -> Optional[dict]:
    """Get the active plan — der Disk-Stand gewinnt gegen den Cache.

    ``recover=False`` schaltet die Disk-Adoption ab. Der Banner benutzt das:
    Adoption ist ein Besitzakt (``_try_session_recovery``) und darf nicht als
    Nebeneffekt eines Lesezugriffs passieren — sonst adoptiert ein Gateway-
    Prozess den Plan einer fremden Session.

    Fallback-Kette:
    1. In-Memory-Cache, aber nur solange die Signatur der Datei unveraendert ist
       (sonst neu laden bzw. Cache leeren, wenn die Datei verschwunden ist)
    2. Ohne Signatur (Altbestand/Restart): Datei ist autoritativ
    3. Disk-Scan via plans_index.json / newest JSON (nur mit ``recover=True``)
    """
    # 1. In-Memory mit Freshness-Pruefung
    if STATE.active_plan is not None:
        pid = STATE.active_plan_id or STATE.active_plan.get("plan_id") or ""
        if not pid:
            return STATE.active_plan

        if STATE.active_plan_sig is None:
            # Kein Signatur-Anker (Altbestand, Test-Setup, Restart): Platte gewinnt.
            fresh = _load_plan(pid)
            if fresh is None:
                if _keep_cache_on_corruption(pid):
                    return STATE.active_plan
                logger.info("Plan '%s' nicht auf der Platte — Cache geleert", pid)
                _reset_cache()
                return None
            if fresh != STATE.active_plan:
                logger.info("Plan '%s' auf der Platte neuer — Cache neu geladen", pid)
                STATE.active_plan = fresh
            STATE.active_plan_sig = _plan_disk_signature(pid)
            return STATE.active_plan

        disk_sig = _plan_disk_signature(pid)
        if disk_sig == STATE.active_plan_sig:
            return STATE.active_plan
        if disk_sig is None:
            logger.info("Plan '%s' ist von der Platte verschwunden — Cache geleert", pid)
            _reset_cache()
            return None

        fresh = _load_plan(pid)
        if fresh is None:
            if _keep_cache_on_corruption(pid):
                return STATE.active_plan
            _reset_cache()
            return None
        logger.info("Plan '%s' hat sich auf der Platte geaendert — neu geladen", pid)
        STATE.active_plan = fresh
        STATE.active_plan_sig = disk_sig
        return fresh

    # 2. Session-Register — der Plan, den DIESE Session zuletzt aktiv hatte.
    # Vor dem globalen Index, denn der spiegelt die zuletzt schreibende Session, nicht meine
    # (siehe tools/session_register.py). Der Lesezugriff (recover=False, Banner) setzt keinen
    # State und nimmt keine Locks; erst recover=True adoptiert.
    try:
        from .session_register import recall_plan

        eigen = recall_plan()
    except Exception:  # noqa: BLE001 — Register ist Komfort, nie Voraussetzung
        eigen = None
    if eigen:
        plan = _load_plan(eigen)
        if plan is not None and plan.get("current_task") and plan.get("status") not in (
            "aborted", "archived", "completed",
        ):
            # Auch dieser Zweig prueft den Besitz: Disk-Scan (:971) und fts5 (:1000)
            # taten es, das Register war die einzige Luecke — eine Session adoptierte
            # den Plan, den eine andere lebende Session haelt, und trug sich als
            # Co-Owner in sessions.json ein (Bughunt R16-A1).
            owner = _foreign_plan_owner(eigen)
            if owner:
                logger.info(
                    "Register-Recovery uebersprungen: Plan '%s' gehoert der lebenden Session %s",
                    eigen, owner[:8],
                )
            elif not recover:
                return plan
            else:
                from .task import set_active_plan  # noqa: F811
                if set_active_plan(eigen):
                    return STATE.active_plan

    # 3. Disk-Scan
    if not recover:
        return None
    plan_id = _recover_plan_from_disk()
    if plan_id:
        owner = _foreign_plan_owner(plan_id)
        if owner:
            logger.info(
                "Recovery uebersprungen: Plan '%s' gehoert der lebenden Session %s",
                plan_id, owner[:8],
            )
            return None
        # Lazy import to avoid circular dependency
        from .task import set_active_plan  # noqa: F811
        if set_active_plan(plan_id):
            return STATE.active_plan

    # 3. fts5-Memory — liefert nur die plan_id, nie den Planinhalt
    # (die Disk-Datei bleibt die einzige Wahrheit; ohne sie keine Adoption).
    # Seit 0.5.47 ersetzt dieser lokale Spiegel den Honcho-Fallback, der an
    # Workspace-Mismatch und HTTP 422 scheiterte (v0.5.32). Best-effort: ein
    # Fehler im Spiegel darf den Lesezugriff nicht sprengen.
    try:
        from .coordination import _memory_recent_state

        state = _memory_recent_state() or {}
        pid = state.get("plan_id")
        if not pid or state.get("status") not in ("active", "in_progress"):
            return None
        # Der Spiegel ist beschreibbar — eine manipulative plan_id darf nicht
        # aus PLANS_DIR herausfuehren (Path-Traversal, Review 2026-12-02).
        if not _safe_plan_id(pid):
            logger.warning("fts5-Recovery: ungueltige plan_id %r ignoriert", pid)
            return None
        owner = _foreign_plan_owner(pid)
        if owner:
            logger.info(
                "fts5-Recovery uebersprungen: Plan '%s' gehoert der lebenden Session %s",
                pid, owner[:8],
            )
            return None
        plan = _load_plan(pid)
        # Disk-Recovery verlangt ebenfalls einen offenen Task: ein
        # abgebrochener/abgeschlossener Plan liegt weiter auf der Platte und
        # darf nicht wieder aktiv werden.
        if plan is None or not plan.get("current_task"):
            return None
        from .task import set_active_plan  # noqa: F811
        if set_active_plan(pid):
            return STATE.active_plan
    except Exception as exc:  # noqa: BLE001 — Recovery ist best-effort
        logger.debug("fts5-Memory-Recovery fehlgeschlagen: %s", exc)
    return None


def plan_for_write(plan_id: str = "") -> Optional[dict]:
    """Plan frisch von der Platte laden — fuer mutierende Tools.

    Mutierende Tools duerfen nicht auf einem beliebig alten In-Memory-Objekt
    arbeiten: sonst wird eine Aenderung auf Basis eines veralteten Standes
    geschrieben (Lost Update). ``_save_plan`` prueft zusaetzlich die Signatur.
    """
    # Explizite ``plan_id`` ist eine bewusste Wahl (plan_select) und bleibt erlaubt.
    pid = plan_id or STATE.active_plan_id or ""
    if not pid:
        # R18-A1: zuerst die EIGENE Session fragen — der Disk-Scan kennt nur den
        # globalen Index (zuletzt schreibende Session), nicht meine Zugehoerigkeit.
        # Ohne diesen Schritt landete ein Review im Frischprozess (MCP, One-Shot-CLI)
        # im fremden Plan oder scheiterte, obwohl der eigene Plan offen ist.
        try:
            from .session_register import recall_plan

            eigen = recall_plan()
        except Exception:  # noqa: BLE001 — Register ist Komfort, nie Voraussetzung
            eigen = None
        if eigen:
            owner = _foreign_plan_owner(eigen)
            if owner:
                logger.info(
                    "plan_for_write: Register-Plan '%s' gehoert der lebenden Session %s — nicht adoptiert",
                    eigen, owner[:8],
                )
            elif _load_plan(eigen) is not None:
                pid = eigen
    if not pid:
        candidate = _recover_plan_from_disk() or ""
        owner = _foreign_plan_owner(candidate)
        if owner:
            logger.info(
                "plan_for_write: Plan '%s' gehoert der lebenden Session %s — nicht adoptiert",
                candidate, owner[:8],
            )
            candidate = ""
        pid = candidate
    if not pid:
        return None
    # Signatur VOR dem Laden merken: aendert ein anderer Prozess zwischen Signatur-
    # Messung und Laden, traegt der Cache die alte Signatur -> der Save meldet einen
    # Konflikt (fail-safe) statt still zu ueberschreiben (Review p4 R4).
    sig_vor = _plan_disk_signature(pid)
    plan = _load_plan(pid)
    if plan is None:
        _reset_cache()
        return None
    neu_aktiv = STATE.active_plan_id != pid
    STATE.active_plan = plan
    STATE.active_plan_id = pid
    STATE.active_plan_sig = sig_vor
    if neu_aktiv:
        # Der Plan wurde hier (nicht ueber set_active_plan) aktiv — ins Session-Register,
        # damit ein Reload ihn wiederfindet. Nur beim Wechsel schreiben, nicht bei jeder Mutation.
        try:
            from .session_register import remember_plan

            remember_plan(pid)
        except Exception:  # noqa: BLE001
            logger.debug("session register (plan_for_write) fehlgeschlagen", exc_info=True)
    return plan


def _get_cached_plan() -> Optional[dict]:
    """Get active plan from in-memory cache ONLY — no disk/Honcho recovery.

    Use this in the pre_llm_call hook to avoid leaking plans
    from other sessions. Plans on disk are still accessible
    via plan_list() + plan_select().
    """
    return STATE.active_plan


# ─── Module __getattr__: backward-compatible attribute access ────────────────
# These proxy to STATE so that `from .base import _active_plan` works correctly.
# (PEP 562 — Python 3.7+)

def __getattr__(name: str):
    if name == "_active_plan":
        return STATE.active_plan
    if name == "_active_plan_id":
        return STATE.active_plan_id
    if name == "_active_plan_sig":
        return STATE.active_plan_sig
    if name == "_tool_metrics":
        return STATE.tool_metrics
    if name == "_drift_warnings":
        return STATE.drift_warnings
    if name == "_SESSION_ID":
        return STATE.session_id
    raise AttributeError(f"module 'plan_follow.tools.base' has no attribute '{name}'")


# ─── Archive ───────────────────────────────────────────────────────────────────
