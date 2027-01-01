"""plan_hooks.py — pre_llm_call hook for plan-follow plugin.

Injects into EVERY user message before the LLM processes it:
1. Current task banner (if a plan is active) — ALWAYS first
2. Drift warnings (if unplanned changes detected)
3. Review status (required / passed / failed)
4. Health check warnings (at the END, never blocks the banner)
"""

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

from . import coord_state, plan_core

logger = logging.getLogger("plan_follow")

# ─── Cross-Session-Projekt-Scope ──────────────────────────────────────────────
# Frueher bekam JEDE andere Session eine Warnung, sobald irgendwer pytest /
# git commit ausfuehrte — ohne Projektbezug ("bin in deinem Projekt aktiv").
# Messung 2026-12-22: 1.532 ungelesene Warnungen / 769 KB in 6 Tagen, 93 Sender,
# 43 Empfaenger, 851 exakte Dubletten. Jetzt warnen wir nur Sessions mit
# nachweisbar ueberlappendem Repo/cwd und hoechstens einmal pro Cooldown.
_CROSS_NOTIFY_COOLDOWN = 600.0  # Sekunden pro (Ziel-Session, Befehl)
_cross_notify_last: dict[tuple, float] = {}
_SAFE_PLAN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _declared_repos(plan: Any) -> list[str]:
    """Repo-Pfade, die ein Plan deklariert (``repos``/``repo``) — ohne cwd-Fallback."""
    if not isinstance(plan, dict):
        return []
    roots: list[str] = []
    repos = plan.get("repos")
    if isinstance(repos, list):
        roots.extend(r for r in repos if isinstance(r, str) and r.strip())
    single = plan.get("repo")
    if isinstance(single, str) and single.strip():
        roots.append(single)
    return roots


def _project_roots(plan: Any, session_entry: Any = None) -> list[str]:
    """Normalisierte Projekt-Wurzeln einer Session (Plan-Repos + cwd)."""
    roots = _declared_repos(plan)
    if isinstance(session_entry, dict):
        cwd = session_entry.get("cwd")
        if isinstance(cwd, str) and cwd.strip():
            roots.append(cwd)
    out: list[str] = []
    for raw in roots:
        norm = os.path.normpath(raw)
        if norm and norm not in out:
            out.append(norm)
    return out


def _load_plan_json(plan_id: str) -> Optional[dict]:
    """Plan-JSON einer fremden Session lesen (None bei ungueltiger ID/Fehler)."""
    if not plan_id or not _SAFE_PLAN_ID.match(plan_id):
        return None
    try:
        data = json.loads((plan_core.PLANS_DIR / f"{plan_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _path_overlap(a: str, b: str) -> bool:
    """Gleich oder ineinander verschachtelt (``/repo`` deckt ``/repo/sub``)."""
    if a == b:
        return True
    return a.startswith(b + os.sep) or b.startswith(a + os.sep)


def _projects_overlap(a_roots: list[str], b_roots: list[str]) -> bool:
    return any(_path_overlap(a, b) for a in a_roots for b in b_roots)


def _cross_notify_allowed(session_id: str, cmd_key: str) -> bool:
    """False, wenn dasselbe Ziel fuer denselben Befehl noch im Cooldown steht."""
    now = time.monotonic()
    key = (session_id, cmd_key)
    last = _cross_notify_last.get(key)
    if last is not None and now - last < _CROSS_NOTIFY_COOLDOWN:
        return False
    if len(_cross_notify_last) > 256:
        _cross_notify_last.clear()
    _cross_notify_last[key] = now
    return True

# ─── TTL Cache ─────────────────────────────────────────────────────────────────
# Cache health_check and drift results so they don't fire on EVERY LLM turn.
_hook_cache: dict = {}
_HOOK_CACHE_TTL = 60  # seconds

# ─── Banner-Frequenz-Reduzierung ────────────────────────────────────────────────
# Vermeidet Banner-Injection auf jedem Turn bei unveraendertem Task
_banner_turn_counter: int = 0
_BANNER_FULL_EVERY_N_TURNS = 4  # Voller Banner nur alle N Turns
_last_task_id: Optional[str] = None  # Task-Wechsel = sofort voller Banner
# Schluessel fuer die Banner-Frequenz: (Session, Plan, Task). Nur die task_id
# reichte nicht — Task-IDs wiederholen sich planuebergreifend ("1", "T1"),
# dadurch fiel der Startbanner des naechsten Plans bis zu 4 Turns aus
# (Bughunt 2026-12-02, R13-28).
_last_task_key: tuple = ()

# ─── Banner-Recovery (einmal pro Session) ───────────────────────────────────────
# Nach einem Hermes-Restart ist der In-Memory-Cache leer. Der Banner kam deshalb
# erst, wenn irgendein plan_-Tool aufgerufen wurde. Recovery passiert jetzt beim
# ersten Turn einer Session — aber nur, wenn die Session den Plan besitzen darf
# (kein Cross-Session-Leak von Plaenen fremder Sessions im Gateway-Prozess).
_recovered_sessions: set[str] = set()

# ─── Cross-Session Auto-Coordination ────────────────────────────────────────────
# Track which task's files are currently locked, so we can release on task change.
_LAST_LOCKED_TASK: Optional[str] = None

#: Mindestabstand zwischen zwei Session-Heartbeats. Das Housekeeping schrieb
#: bis 0.5.63 sessions.json (2x flock + fsync, ~2,7 ms) bei JEDEM Modell-Call
#: (Bughunt R16-C3). 60 s halten das 60-Minuten-Fenster aus R15-A4 offen.
_HEARTBEAT_MIN_SECONDS = 60.0


def _heartbeat_due(session_id: str) -> bool:
    """True, wenn ``last_seen`` der Session aelter als _HEARTBEAT_MIN_SECONDS ist."""
    try:
        entry = coord_state.get_session(session_id) or {}
        last = str(entry.get("last_seen") or "")
        if not last:
            return True
        ts = datetime.fromisoformat(last)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts).total_seconds() >= _HEARTBEAT_MIN_SECONDS
    except Exception:  # noqa: BLE001 — im Zweifel Heartbeat schreiben
        return True


def _coordination_cleanup_due(session_id: str) -> bool:
    """R17-C3/R18-B1: Session haelt Locks oder eine zu bereinigende plan_id.

    Der reine Leerlauf ohne Plan (keine Locks, kein plan_id-Eintrag) darf pro
    Turn NICHT in sessions.json schreiben; der Heartbeat-Guard drosselt ihn.
    R18-B1: „zu bereinigen" heisst AUFLOESBAR und beendet — eine verwaiste
    plan_id ohne Datei bleibt als Marker stehen (R15-A2) und loest deshalb
    keinen Write pro Turn mehr aus (vorher: jede plan_id zaehlte).
    """
    if not session_id:
        return False
    try:
        entry = coord_state.get_session(session_id)
        if entry:
            pid = str(entry.get("plan_id") or "")
            if pid and _plan_done_by_id(pid):
                return True
        return bool(coord_state.get_locks_by_session(session_id))
    except Exception:  # noqa: BLE001 — im Zweifel kein Extra-Write
        return False

# ─── TTS / Snapshot-State (v0.5.33) ───────────────────────────────────────────
# Der Renderpfad darf nichts schreiben. Angezeigte Events werden hier im Prozess
# gemerkt; den persistenten Water mark setzt post_tool_call (Observer).
_tts_announced_seq: dict[str, int] = {}
_tts_announced_legacy: set[str] = set()
_tts_pending_watermark: dict[str, int] = {}
_tts_pending_emitted: set[str] = set()
_epilogue_shown: set[str] = set()

# Git-/Drift-Snapshots: gefuellt in post_tool_call, gelesen im Renderpfad.
_git_snapshot: dict = {}
_git_snapshot_ts: float = 0.0
_drift_snapshot: list = []
_drift_snapshot_ts: float = 0.0
#: Snapshots PRO SESSION. Die globalen Felder oben sind nur noch der Fallback
#: fuer Aufrufe ohne Session (Tests/CLI) — bis 0.5.50 zeigte der Banner von
#: Session B Repo und Branch von Session A (Bughunt R14, P2).
_snapshots: dict[str, dict] = {}


def _snap_key() -> str:
    try:
        return plan_core.get_session_id() or ""
    except Exception:
        return ""


def _snapshot_entry() -> dict:
    return _snapshots.setdefault(
        _snap_key(), {"git": {}, "git_ts": 0.0, "drift": [], "drift_ts": 0.0}
    )
#: Dedupe-Signatur je Session. War prozessweit: Session B mit derselben
#: Drift-Liste (gleiches Repo!) traf die Signatur von A und sah den Banner nie
#: (Bughunt R15-A5). Wird in on_session_finalize mit _snapshots aufgeraeumt.
_drift_reported: dict[str, tuple] = {}
_SNAPSHOT_TTL = 120.0


def _drop_session_maps(session_id: str, plan_id: str = "") -> None:
    """Session-gebundene Prozess-Maps freigeben (Bughunt R15-A10).

    R17-C6: die Maps sind nicht durchweg mit ``session_id`` gekeyt —
    ``_epilogue_shown`` traegt ``plan_id:session_id``, die TTS-Maps ``plan_id``
    und ``_tts_announced_legacy`` ``plan_id:task_completed:<id>``.
    """
    _snapshots.pop(session_id, None)
    _hook_cache.pop(session_id, None)
    if session_id:
        suffix = f":{session_id}"
        for key in [k for k in _epilogue_shown if str(k).endswith(suffix)]:
            _epilogue_shown.discard(key)
        _epilogue_shown.discard(session_id)
        # R18-B5: epilogue:<plan>:<session>-Merker wurden nur von _commit_tts_state
        # entfernt — bei abgebrochenem Commit blieben sie prozesslebenslang liegen.
        for key in [k for k in _tts_pending_emitted if str(k).endswith(suffix)]:
            _tts_pending_emitted.discard(key)
    if plan_id:
        _tts_announced_seq.pop(plan_id, None)
        _tts_pending_watermark.pop(plan_id, None)
        prefix = f"{plan_id}:"
        for key in [k for k in _tts_announced_legacy if str(k).startswith(prefix)]:
            _tts_announced_legacy.discard(key)


def _hook_active_plan():
    """Plan fuer den Renderpfad: disk-frisch, aber OHNE Adoption.

    Tolerant gegen Monkeypatches ohne ``recover``-Parameter (Tests, Fremdcode) —
    in Produktion wird immer der adoptionsfreie Pfad benutzt, damit ein
    Lesezugriff keinen fremden Plan uebernehmen kann.
    """
    try:
        return plan_core._get_active_plan(recover=False)
    except TypeError:
        return plan_core._get_active_plan()


def _cross_notify_enabled() -> bool:
    """Auto-Warnungen an andere Sessions sind opt-in (PLAN_FOLLOW_CROSS_NOTIFY=1).

    Default AUS seit 0.8.9: Befund 22.12. — 1.408 ungelesene Warnungen / 711 KB in
    6 Tagen; der Banner liest mit mark_read=False und setzt nie read=True, der
    Cooldown lebt nur im Prozess. Manuelles plan_notify bleibt unberuehrt.
    """
    return os.environ.get("PLAN_FOLLOW_CROSS_NOTIFY", "").strip().lower() in (
        "1", "true", "yes", "on"
    )


def _locks_enabled() -> bool:
    """Cross-Session-Locks sind opt-in (PLAN_FOLLOW_LOCKS=1), Default aus."""
    return os.environ.get("PLAN_FOLLOW_LOCKS", "").strip().lower() in ("1", "true", "yes", "on")


def _release_locks_for_plan(session_id: str, plan_id: str) -> int:
    """Alle Locks dieser Session freigeben (best-effort)."""
    try:
        return coord_state.release_all_locks(session_id)
    except Exception:
        logger.debug("release_all_locks failed", exc_info=True)
        return 0


def _do_coordination_housekeeping(current: Optional[dict], session_id: str = "") -> int:
    """Session-Heartbeat + optional Auto-Locks fuer den aktuellen Task.

    Aenderungen v0.5.33:
    * ``session_id`` kommt aus dem Hook-Payload — nicht aus dem prozessglobalen
      ``get_session_id()`` (im Gateway teilen sich sonst alle Sessions eine ID).
    * Locks nur mit ``PLAN_FOLLOW_LOCKS=1`` (Default aus): damit verschwindet die
      Fehlerklasse "Lock-Leiche" im Normalfall vollstaendig.
    * Ohne aktiven Task wird aufgeraeumt statt frueh zu returnen.
    """
    global _LAST_LOCKED_TASK

    sid = session_id or plan_core.get_session_id()
    if not sid:
        return 0

    # R17-C2: Stale-Cleanup gehoert ins Housekeeping (heartbeat-gedrosselt),
    # nicht in den Banner-Renderpfad von pre_llm_call.
    try:
        coord_state.cleanup_stale_sessions(60)
        coord_state.cleanup_stale_locks(120)
    except Exception:
        logger.debug("stale cleanup im housekeeping fehlgeschlagen", exc_info=True)

    plan = _hook_active_plan()
    plan_id = plan.get("plan_id", "") if plan else ""
    goal = plan.get("goal", "") if plan else ""

    registered = coord_state.get_session(sid)
    reg_pid = str((registered or {}).get("plan_id") or "")

    # R18-B2: der Prozess-/Fallback-Slot (_hook_active_plan) ist nicht session-gebunden.
    # In den Eintrag dieser Session darf nur ein Plan, der belegbar zu ihr gehoert:
    #   - der Task, den die Session gerade fuehrt (current), oder
    #   - der Plan, den der Session-Eintrag schon traegt.
    if current:
        cur_pid = str(current.get("plan_id") or "")
        if cur_pid:
            plan_id = cur_pid
            goal = str(current.get("goal") or "") or goal
            if str((plan or {}).get("plan_id") or "") != cur_pid:
                plan = None
        # cur_pid leer (Altaufrufer/Tests ohne plan_id im Task): Slot-Plan wie bisher
    elif plan:
        slot_pid = str(plan_id)
        owned_elsewhere = False
        try:
            for other, info in (coord_state.get_sessions() or {}).items():
                if (other != sid and isinstance(info, dict)
                        and str(info.get("plan_id") or "") == slot_pid):
                    owned_elsewhere = True
                    break
        except Exception:  # noqa: BLE001 — Koordinations-State ist optional
            owned_elsewhere = False
        if owned_elsewhere or (reg_pid and reg_pid != slot_pid):
            plan = None
            plan_id = ""
            goal = ""

    # Nur schreiben, was dieser Kontext WIRKLICH kennt. `plan` kommt aus dem
    # Kontext-Slot; in einem fremden Thread ist der leer, waehrend `sid` aus dem
    # Hook-Payload die echte, arbeitende Session ist. Mit plan_id="" wurde deren
    # Besitz-Marker geloescht — Banner leer, Plan adoptierbar (Bughunt R15-A2).
    known_fields = {"plan_id": plan_id, "goal": goal} if (current or plan) else {}

    if registered:
        coord_state.update_session(sid, **known_fields)
    else:
        coord_state.register_session(sid, plan_id=plan_id, goal=goal)

    if not current:
        # Plan abgeschlossen/abgebrochen oder gar keiner: aufraeumen
        _release_locks_for_plan(sid, plan_id)
        _LAST_LOCKED_TASK = None
        finished = bool(plan and _plan_finished(plan))
        if not finished and reg_pid:
            # R18-B1: der Eintrag traegt eine plan_id, deren Plan aufloesbar und
            # beendet ist (z.B. nach Reload ist die Datei nicht mehr "aktiv") —
            # bereinigen. Eine NICHT aufloesbare plan_id bleibt Marker (R15-A2).
            finished = _plan_done_by_id(reg_pid)
        if finished:
            # Abgeschlossener Plan darf nicht als aktiv gelten (Cross-Session)
            coord_state.update_session(sid, plan_id="", goal=goal)
        return 0

    if not _locks_enabled():
        # Kein Lock-Betrieb: nichts akquirieren (Default)
        return 0

    current_task_id = current.get("task_id", "")
    if _LAST_LOCKED_TASK and _LAST_LOCKED_TASK != current_task_id:
        coord_state.release_all_locks(sid)

    acquired_count = 0
    for f in current.get("files", []) or []:
        result = coord_state.acquire_lock(f, sid)
        if result.get("status") == "acquired":
            acquired_count += 1

    _LAST_LOCKED_TASK = current_task_id
    return acquired_count


# ─── Circuit Breaker ──────────────────────────────────────────────────────────────
# Tracked tool failures that should stop work. Set by post_tool_call on error,
# displayed in pre_llm_call banner, auto-expires after _BREAKER_TTL seconds.
_breaker_state: dict[str, dict] = {}  # {tool_name: {"error": str, "ts": float}}
_BREAKER_TTL = 300  # 5 min auto-clear
_BREAKER_CRITICAL_PREFIXES = (
    "mcp_firecrawl_", "analysis_", "bug_hunt_",
    "research_", "code_", "plan_",
)


def _check_breaker() -> dict[str, dict]:
    """Return active breaker entries (auto-expired ones removed)."""
    now = time.monotonic()
    expired = [t for t, info in list(_breaker_state.items()) if now - info["ts"] > _BREAKER_TTL]
    for t in expired:
        _breaker_state.pop(t, None)
    return dict(_breaker_state)


def _set_breaker(tool_name: str, error_msg: str) -> None:
    """Record a circuit-breaker hit for a critical tool."""
    _breaker_state[tool_name] = {"error": error_msg[:80], "ts": time.monotonic()}


def _cached_or_fresh(key: str, fetcher, ttl: int = _HOOK_CACHE_TTL):
    """Generic TTL cache: returns cached value or calls fetcher()."""
    cached = _hook_cache.get(key)
    if cached:
        val, ts = cached
        if time.monotonic() - ts < ttl:
            return val
        del _hook_cache[key]
    try:
        val = fetcher()
        if val is not None:
            _hook_cache[key] = (val, time.monotonic())
        return val
    except Exception:
        logger.debug("_cached_or_fresh: fetcher failed for key '%s'", key, exc_info=True)
        return None


_SEPARATOR = ""


def _safe_section(name: str, builder, *args, **kwargs) -> list[str]:
    """Banner-Teil rendern. Fehler werden sichtbar gemacht, nicht geschluckt."""
    try:
        return list(builder(*args, **kwargs) or [])
    except Exception as exc:
        logger.warning("Banner-Teil '%s' fehlgeschlagen: %s", name, exc)
        return [f"║  ⚠️ Banner-Teil {name} fehlgeschlagen: {type(exc).__name__}"]


def _provenance_line() -> str:
    """Woher kommt der Banner-Stand? Ohne diese Zeile war die Falschmeldung
    't1, 1/15' von einem echten Fortschritt nicht unterscheidbar."""
    stamp = time.strftime("%H:%M:%S")
    plan = None
    try:
        plan = _hook_active_plan()
    except Exception:
        plan = None
    if not plan:
        return f"Stand: {stamp} | Quelle: Hook | Cache: leer"
    plan_id = plan.get("plan_id", "")
    tasks = plan.get("tasks", {}) or {}
    done = sum(1 for t in tasks.values() if t.get("status") in ("completed", "aborted"))
    disk = "?"
    try:
        from .tools.base import _plan_path

        disk = time.strftime("%H:%M", time.localtime(_plan_path(plan_id).stat().st_mtime))
    except Exception:
        disk = "?"
    return f"Stand: {stamp} | Quelle: Disk {disk} | Tasks {done}/{len(tasks)} | Cache: frisch"


def _commit_tts_state() -> None:
    """Water mark + Epilog-Merker schreiben — nur aus Observer-Hooks."""
    global _tts_pending_watermark

    try:
        from .tools import tts_queue
    except Exception:
        return

    if _tts_pending_watermark:
        for pid, seq in list(_tts_pending_watermark.items()):
            try:
                tts_queue.commit_watermark(seq, pid)
                _tts_pending_watermark.pop(pid, None)
            except Exception:
                logger.debug("tts watermark commit failed", exc_info=True)

    for key in list(_tts_pending_emitted):
        try:
            tts_queue.mark_emitted(key)
            _tts_pending_emitted.discard(key)
        except Exception:
            logger.debug("epilogue mark_emitted failed", exc_info=True)


def _plan_finished(plan: dict) -> bool:
    """Alle Tasks completed/aborted? (plan-level 'status' wird nie geschrieben)"""
    tasks = plan.get("tasks") or {}
    if not tasks:
        return False
    return all(t.get("status") in ("completed", "aborted") for t in tasks.values())


def _plan_done_by_id(plan_id: str) -> bool:
    """True wenn der Plan aufloesbar und beendet/abgebrochen/archiviert ist (R18-B1).

    Ein NICHT aufloesbarer Plan heisst nur „keine Datei" — der Besitz-Marker der
    Session bleibt dann stehen (R15-A2: Housekeeping darf keinen Marker loeschen,
    den es nicht belegen kann). Aufloesbare, beendete Plaene sind zu bereinigen.
    """
    if not plan_id:
        return False
    try:
        plan = plan_core._load_plan(plan_id)
    except Exception:  # noqa: BLE001 — kaputte/fehlende Datei = nicht aufloesbar
        return False
    if not isinstance(plan, dict):
        return False
    if str(plan.get("status") or "").strip().lower() in ("completed", "aborted", "archived"):
        return True
    return _plan_finished(plan)


def _epilogue_lines(session_id: str) -> list[str]:
    """Einmaliger Abschluss-Epilog: was ist fertig, was ist noch offen.

    Genau einmal pro (plan_id, session_id). Kein Dauer-Banner — der Banner ist
    bei erledigter Arbeit stumm, bis auf diese zwei Zeilen.
    """
    global _tts_pending_emitted

    plan = _hook_active_plan()
    if not plan or not _plan_finished(plan):
        return []

    plan_id = plan.get("plan_id", "")
    tasks = plan.get("tasks") or {}
    total = len(tasks)
    completed = sum(1 for t in tasks.values() if t.get("status") == "completed")
    aborted = sum(1 for t in tasks.values() if t.get("status") == "aborted")

    key = f"{plan_id}:{session_id}"
    if key in _epilogue_shown:
        return []
    try:
        from .tools import tts_queue

        if session_id and tts_queue.is_emitted(tts_queue.epilogue_key(plan_id, session_id)):
            _epilogue_shown.add(key)
            return []
        _tts_pending_emitted.add(tts_queue.epilogue_key(plan_id, session_id))
    except Exception:
        logger.debug("epilogue dedupe via tts_queue failed", exc_info=True)
    _epilogue_shown.add(key)

    if aborted:
        head = f"⛔ Plan abgebrochen: {plan_id} ({completed}/{total} erledigt, {aborted} abgebrochen)"
    else:
        head = f"✅ Plan abgeschlossen: {plan_id} ({completed}/{total})"

    offen: list[str] = []
    try:
        from .tools.base import resolve_archive_dir, resolve_plans_index

        if resolve_plans_index().exists():
            import json as _json

            try:
                index = _json.loads(resolve_plans_index().read_text(encoding="utf-8"))
            except (ValueError, OSError):
                index = {}
            if index.get("active_plan_id") == plan_id:
                offen.append("Index zeigt noch auf diesen Plan")
        if not (resolve_archive_dir() / f"{plan_id}.json").exists():
            offen.append("nicht archiviert")
    except Exception:
        logger.debug("epilogue open-items failed", exc_info=True)

    if _locks_enabled():
        try:
            own = [
                p
                for p, lock in coord_state.get_locks().items()
                if lock.get("session_id") == (session_id or plan_core.get_session_id())
            ]
            if own:
                offen.append(f"{len(own)} Lock(s) offen")
        except Exception:
            pass

    tail = "→ offen: " + " · ".join(offen) if offen else "→ offen: nichts"
    return [f"║  {head}", f"║  {tail}"]


def _cells(text: str) -> int:
    """Anzeigebreite statt len(): Emoji/Wide-Zeichen belegen zwei Zellen.

    ``len("✅")`` ist 1, im Terminal sind es 2 — dadurch war jede Emoji-Zeile
    eine Zelle zu breit und der Rahmen schief (Bughunt 2026-12-02, R13-31).
    """
    import unicodedata

    width = 0
    for ch in text:
        if ch in ("\ufe0f", "\ufe0e") or unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _truncate_cells(text: str, width: int) -> str:
    """Auf *width* Zellen kuerzen und mit '…' abschliessen."""
    out: list[str] = []
    used = 0
    for ch in text:
        step = _cells(ch)
        if used + step > width - 1:
            break
        out.append(ch)
        used += step
    return "".join(out) + "…"


def _build_banner(lines: list, session_id: str = "") -> Optional[str]:
    """Linien zu einer Box mit einheitlicher Breite machen.

    Bis v0.5.32 mischten die Builder Zeilen mit und ohne ``║``-Abschluss, die
    Box war sichtbar schief. Jetzt wird zentral gepolstert — seit 0.5.49
    zellbasiert, damit Emoji-Zeilen nicht mehr ueberstehen.
    """
    if not lines:
        return None

    footer = _provenance_line()
    body: list[str] = []
    for raw in list(lines) + [footer]:
        text = raw.strip()
        if text.startswith("║"):
            text = text[1:]
        text = text.rstrip()
        if text.endswith("║"):  # alte Builder haben den Rahmen selbst gepolstert
            text = text[:-1].rstrip()
        if text:
            body.append(text)

    width = max((_cells(t) for t in body), default=0)
    width = max(45, min(width, 96))
    body = [(t if _cells(t) <= width else _truncate_cells(t, width)) for t in body]

    full = ["╔" + "═" * (width + 2) + "╗"]
    full.extend("║ " + t + " " * max(width - _cells(t), 0) + " ║" for t in body)
    full.append("╚" + "═" * (width + 2) + "╝")
    return "[PLAN] " + "\n[PLAN] ".join(full)


# ─── Banner-Builder ──────────────────────────────────────────────────────────


def _stage_line_for_current(current: dict) -> str | None:
    """Stage-Bruecke (p1d, docs/STAGE_BRIDGE.md): Banner-Zeile zum Stage-State.

    None, wenn kein State existiert (Nicht-Code-Task, Opt-out, alter Plan).
    Wirft StageBridgeError bei kaputter State-Datei — der Aufrufer macht das
    sichtbar, statt die Zeile still zu verstecken.
    """
    from . import plan_stage_bridge as stage_bridge

    plan_id = str(current.get("plan_id") or "")
    if not plan_id:
        try:
            plan_id = str((plan_core._get_active_plan(recover=False) or {}).get("plan_id") or "")
        except Exception:  # Anzeige-Fallback; leerer plan_id -> manual-Scope
            plan_id = ""
    state = stage_bridge.read_stage_state(plan_id or None, str(current.get("task_id") or ""))
    if state is None:
        return None
    return stage_bridge.stage_banner_line(state)


def _build_task_header(current: dict) -> list[str]:
    """Build task info header lines.

    Defensiv: legacy/extern bearbeitete Plan-Dateien koennen ``files: null``
    enthalten. Der Index-Zugriff warf dann TypeError und riss im Aufrufer den
    kompletten Banner mit (Bughunt 2026-12-02, R13-29).
    """
    progress = current.get("progress") or ""
    if len(progress) > 80:
        progress = progress[:77] + "…"
    files = [str(f) for f in (current.get("files") or [])]
    shown = ", ".join(files[:3])
    lines = [
        f"║  CURRENT TASK: {current.get('task_id', '?')} — {str(current.get('name') or '?')[:50]}",
        f"║  Files: {shown}" + (" ..." if len(files) > 3 else ""),
        f"║  Progress: {progress}",
    ]
    stage_line: Optional[str] = None
    try:
        stage_line = _stage_line_for_current(current)
    except Exception as exc:  # kaputter State sichtbar machen, Banner nicht kippen
        stage_line = f"⚠️ Stage-Banner fehlgeschlagen: {type(exc).__name__}"
    if stage_line:
        lines.append(f"║  Stage: {stage_line}")
    lines.append("║                                       ║")
    return lines


def _build_roadmap_banner() -> list[str]:
    """Build roadmap progress lines (best-effort)."""
    lines = []
    try:
        from .plan_roadmap import _get_next_phases, _get_phase_progress, get_active_roadmap

        rname, rdata = get_active_roadmap()
        if not rdata:
            return lines
        prog = _get_phase_progress(rdata)
        lines.append(f"║  📋 ROADMAP: {rdata.get('name', rname or '?')}")
        lines.append(f"║     {prog['completed']}/{prog['total']} Phasen erledigt")

        next_phases = _get_next_phases(rdata)
        if next_phases:
            next_names = [p.get("name", p.get("id", "?"))[:30] for p in next_phases[:3]]
            lines.append(f"║     👉 Nächste: {', '.join(next_names)}")

        blocked = [p for p in rdata.get("phases", []) if p.get("status") == "blocked"]
        if blocked:
            blocked_names = [p.get("name", p.get("id", "?"))[:25] for p in blocked[:2]]
            lines.append(f"║     🔒 Blockiert: {', '.join(blocked_names)}")
    except Exception:
        logger.debug("_build_roadmap_banner failed (non-blocking)", exc_info=True)
    return lines


def _refresh_snapshots(force: bool = False) -> None:
    """Git-/Drift-Snapshots aktualisieren — nur aus Observer-Hooks aufrufen.

    Der Renderpfad darf keine Subprozesse starten: ``check_drift`` und
    ``get_git_status`` rufen ``git`` mit 10 s Timeout pro Repo. Im pre_llm_call
    war das ein Latenzpfad in jedem Cache-Miss-Turn.
    """
    global _git_snapshot, _git_snapshot_ts, _drift_snapshot, _drift_snapshot_ts

    entry = _snapshot_entry()
    now = time.monotonic()
    if not force and (now - entry["git_ts"]) < _SNAPSHOT_TTL:
        return
    try:
        plan = _hook_active_plan()
        if not plan:
            return
        repos = plan_core._get_repos(plan) or []
        snapshot = {}
        for repo in repos[:3]:
            try:
                status = plan_core.get_git_status(repo)
            except Exception:
                continue
            if status and status.get("status") == "ok":
                snapshot[repo] = status
        _git_snapshot = snapshot
        _git_snapshot_ts = now
        entry["git"] = snapshot
        entry["git_ts"] = now

        try:
            _drift_snapshot = plan_core.check_drift() or []
        except Exception:
            _drift_snapshot = []
        _drift_snapshot_ts = now
        entry["drift"] = _drift_snapshot
        entry["drift_ts"] = now
    except Exception:
        logger.debug("_refresh_snapshots failed (non-blocking)", exc_info=True)


def _build_git_banner() -> list[str]:
    """Git-Status aus dem Snapshot — kein subprocess im Renderpfad."""
    lines = []
    try:
        entry = _snapshots.get(_snap_key())
        snapshot = entry["git"] if entry is not None else _git_snapshot
        if not snapshot:
            return lines
        for repo, status in list(snapshot.items())[:3]:
            repo_name = repo.rstrip("/").split("/")[-1]
            parts = [f"{repo_name}", f"🌿{status.get('branch', '?')}"]
            if status.get("dirty"):
                parts.append(f"💩+{status['dirty_files']}")
            ahead = status.get("ahead", 0)
            behind = status.get("behind", 0)
            if ahead and behind:
                parts.append(f"↑{ahead}↓{behind}")
            elif ahead:
                parts.append(f"↑{ahead}")
            elif behind:
                parts.append(f"↓{behind}")
            lines.append(f"║  📍 {' '.join(parts)}")
    except Exception as exc:
        logger.debug("git-banner failed", exc_info=True)
        lines.append(f"║  ⚠️ Banner-Teil git fehlgeschlagen: {type(exc).__name__}")
    return lines


def _build_drift_banner() -> list[str]:
    """Drift aus dem Snapshot + proaktive Warnungen — je Aenderung nur einmal."""
    lines = []
    try:
        key = _snap_key()
        entry = _snapshots.get(key)
        drift = list(entry["drift"] if entry is not None else _drift_snapshot)
        drift_warnings = plan_core.get_drift_warnings()

        signature = (tuple(drift), tuple(drift_warnings))
        if signature == _drift_reported.get(key):
            return lines
        _drift_reported[key] = signature

        if drift:
            lines.append("║  ⚠️  DRIFT DETECTED")
            for f in drift[:3]:
                lines.append(f"║    {f[:60]}")
            if len(drift) > 3:
                lines.append(f"║    ... and {len(drift) - 3} more")
            lines.append("║  → plan_update() oder revert")

        if drift_warnings:
            lines.append("║  ⚠️  DRIFT WARNING (proaktiv)")
            for w in drift_warnings[:2]:
                lines.append(f"║    • {w[:55]}")
            if len(drift_warnings) > 2:
                lines.append(f"║    ... and {len(drift_warnings) - 2} more")
            lines.append("║  → Task-Eigenschaften prüfen")
    except Exception as exc:
        logger.debug("_build_drift_banner failed", exc_info=True)
        lines.append(f"║  ⚠️ Banner-Teil drift fehlgeschlagen: {type(exc).__name__}")
    return lines


def _build_due_banner() -> list[str]:
    """Build deadline/due-date warning lines (best-effort)."""
    lines = []
    try:
        due_info = plan_core.get_task_due_info()
        if not due_info:
            return lines
        if due_info.get("overdue"):
            due_days = abs(due_info.get("days_remaining", 0))
            lines.append("║  🔴 DEADLINE OVERDUE            ║")
            lines.append(
                f"║    Overdue by {due_days} Tag(en): {due_info['due']}          ║"
            )
        elif due_info.get("days_remaining", 0) <= 3:
            lines.append("║  🟡 DEADLINE SOON                     ║")
            lines.append(
                f"║    Noch {due_info['days_remaining']} Tag(e): {due_info['due']}             ║"
            )
    except Exception:
        logger.debug('_build_due_banner failed (non-blocking)', exc_info=True)
    return lines


# ─── Coordination Cache ──────────────────────────────────────────────────────
_coord_cache: dict = {}  # {key: (value, timestamp)}
_COORD_CACHE_TTL = 30  # Sekunden
_prev_coord_sig: str = ""  # Vorherige Signatur für Change-Detection


def _get_coord_snapshot() -> dict:
    """Coord-Stand fuer den Banner: {sessions, locks} gecacht, Rest live.

    ``my_sid`` und ``notifs`` sind session-spezifisch und duerfen NICHT in den
    prozessweiten TTL-Cache: sonst sah Session B innerhalb der 30 s A's
    Session-ID und A's Nachrichten (Bughunt 2026-12-02, R13-27).
    """
    global _coord_cache
    now = time.monotonic()

    base = None
    cached = _coord_cache.get("snapshot")
    if cached:
        val, ts = cached
        if now - ts < _COORD_CACHE_TTL:
            base = val
    try:
        from . import coord_state

        if base is None:
            base = {
                "sessions": coord_state.get_sessions(),
                "locks": coord_state.get_locks(),
            }
            _coord_cache["snapshot"] = (base, now)
        sid = plan_core.get_session_id()
        notifs = coord_state.get_notifications(sid, mark_read=False)
    except Exception:
        logger.debug("_get_coord_snapshot failed", exc_info=True)
        return {}
    return {
        "sessions": base.get("sessions", {}),
        "locks": base.get("locks", {}),
        "my_sid": sid,
        "notifs": notifs,
    }


def _coord_signature(data: dict) -> str:
    """Signatur: session_ids+lock_count+notif_count → Change-Detection."""
    sessions = data.get("sessions", {})
    locks = data.get("locks", {})
    notifs = data.get("notifs", [])
    sig = (
        f"{sorted(sessions.keys())}|{len(locks)}|{len(notifs)}"
        f"|{sum(1 for lk in locks.values() if lk.get('session_id') != data.get('my_sid'))}"
    )
    return sig


def _build_coordination_banner() -> list[str]:
    """Build cross-session coordination lines (best-effort, cached, compact-mode).

    Nutzt TTL-Cache (30s) + Change-Detection:
    - Unverändert → kompakter 1-Zeiler: "👥 3 Sessions, 🔒 2 Locks, 📬 1 Nachricht"
    - Geändert → voller Banner mit Details
    """
    global _prev_coord_sig

    data = _get_coord_snapshot()
    if not data:
        return []

    sessions = data.get("sessions", {})
    locks = data.get("locks", {})
    notifs = data.get("notifs", [])
    my_sid = data.get("my_sid")

    # R17-C2: Der Banner-Pfad (pre_llm_call) ist read-only. Stale-Cleanup laeuft
    # im Housekeeping (_do_coordination_housekeeping, heartbeat-gedrosselt).

    new_sig = _coord_signature(data)

    # ─── Compact-Mode: Nichts geändert → nur 1 Zeile ────────────────────────
    if new_sig == _prev_coord_sig:
        parts = []
        if sessions:
            parts.append(f"👥 {len(sessions)} Session(s)")
        if locks:
            parts.append(f"🔒 {len(locks)} Lock(s)")
        if notifs:
            parts.append(f"📬 {len(notifs)} Nachricht(en)")
        if parts:
            return [f"║  {'  '.join(parts)}                ║"]
        return []

    # ─── Full Mode: Etwas hat sich geändert → voller Banner ─────────────────
    _prev_coord_sig = new_sig
    lines = []

    # Session-Liste
    if sessions:
        lines.append(f"║  👥 {len(sessions)} aktive Session(s)                  ║")
        for sid, s in list(sessions.items())[:3]:
            plan_label = s.get("plan_id", "")[:25]
            last_seen = s.get("last_seen", "")[11:19] if s.get("last_seen") else "?"
            lock_count = sum(
                1 for lock in locks.values()
                if lock.get("session_id") == sid
            )
            my_mark = " ← du" if sid == my_sid else ""
            lines.append(
                f"║    • {sid[:16]} {plan_label} [{last_seen}]"
                f"{' 🔒' + str(lock_count) if lock_count else ''}{my_mark}    ║"
            )
        if len(sessions) > 3:
            lines.append(f"║    ... und {len(sessions) - 3} weitere           ║")

    # Eigene Locks
    if my_sid and locks:
        my_locks = [
            p for p, lock in locks.items()
            if lock.get("session_id") == my_sid
        ]
        if my_locks:
            lines.append(f"║  🔒 Eigene Locks ({len(my_locks)})                 ║")
            for lp in my_locks[:2]:
                fname = lp.rstrip("/").rsplit("/", 1)[-1]
                lines.append(f"║    • {fname[:45]}                       ║")
            if len(my_locks) > 2:
                lines.append(f"║    ... und {len(my_locks) - 2} weitere           ║")

    # Stale-Locks (>30 Min)
    if locks:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        stale = []
        for path, lock in locks.items():
            # R17-C8: heartbeat zaehlt, nicht since — ein frisch gehaltener
            # Lock erschien sonst als >30 Min alt.
            since_str = lock.get("heartbeat") or lock.get("since") or ""
            try:
                age = (now - datetime.fromisoformat(since_str)).total_seconds() / 60
                if age > 30:
                    stale.append((path, lock, int(age)))
            except (ValueError, TypeError):
                pass
        if stale:
            stale.sort(key=lambda x: -x[2])
            lines.append(f"║  ⏳ Stale-Locks ({len(stale)} >30 Min)             ║")
            for lpath, lock_info, age_min in stale[:2]:
                fname = lpath.rsplit("/", 1)[-1]
                locker_sid = lock_info.get("session_id", "?")[:16]
                lines.append(f"║    • {fname[:35]} ({locker_sid}, {age_min}m)    ║")

    # Locks von anderen auf unseren Task-Files
    current = plan_core.get_current_task_cached()
    if current and locks:
        task_files = current.get("files", [])
        other_locks = [
            (path, lock) for path, lock in locks.items()
            if any(f in path for f in task_files)
            and lock.get("session_id", "") != my_sid
        ]
        if other_locks:
            lines.append("║  ⚠️  LOCKS von anderen auf Task-Files    ║")
            for lpath, lock_info in other_locks[:2]:
                fname = lpath.rsplit("/", 1)[-1]
                locker_sid = lock_info.get("session_id", "?")[:16]
                lines.append(f"║    • {fname[:40]} (🔒 {locker_sid})    ║")

    # Notifications
    if notifs:
        lines.append(f"║  📬 {len(notifs)} Nachricht(en) von anderen       ║")
        latest = notifs[-1]
        from_msg = latest.get("from", "?")[:16]
        msg_preview = latest.get("message", "")[:35]
        lines.append(f"║    • {from_msg}: {msg_preview}            ║")
        lines.append("║    → plan_notify(action='check')            ║")

    # Repo-Konflikt
    current_plan = _hook_active_plan()
    if current_plan and len(sessions) > 1:
        my_repos = plan_core._get_repos(current_plan)
        if my_repos:
            plans_dir = plan_core.PLANS_DIR
            other_repo_sessions = set()
            for sid, s in sessions.items():
                if sid == my_sid:
                    continue
                other_pid = s.get("plan_id", "")
                if not other_pid:
                    continue
                other_file = plans_dir / f"{other_pid}.json"
                if not other_file.exists():
                    continue
                try:
                    import json
                    other_plan = json.loads(other_file.read_text())
                    other_repos = other_plan.get("repos", other_plan.get("repo", []))
                    if isinstance(other_repos, str):
                        other_repos = [other_repos]
                    overlap = set(other_repos) & set(my_repos)
                    other_repo_sessions.update(overlap)
                except Exception:
                    continue
            if other_repo_sessions:
                lines.append("║  ⚠️  Repo-Konflikt mit anderen Sessions!  ║")
                for r in list(other_repo_sessions)[:2]:
                    short = r.rsplit("/", 1)[-1] if "/" in r else r
                    lines.append(f"║    • {short[:45]}                    ║")
                lines.append("║    Git-Operationen können kollidieren   ║")

    return lines


def _build_tts_banner(session_id: str = "") -> list[str]:
    """TTS-Marker anzeigen — rein lesend.

    Quelle 1: ``tools/tts_queue.py`` (neue Events, seit dem letzten Water mark).
    Quelle 2: ``plan["tts_flags"]`` (Altbestand aus v0.5.32 und davor). Diese
    Flags werden nur noch gelesen und im Prozess als "schon angesagt" gemerkt —
    der Renderpfad schreibt die Plan-Datei nicht mehr.
    """
    global _tts_announced_seq, _tts_pending_watermark

    lines: list[str] = []
    try:
        from .tools import tts_queue

        active_plan = _hook_active_plan()
        if not active_plan:
            return lines
        plan_id = active_plan.get("plan_id", "")

        # ─── Neue Events aus der Queue ────────────────────────────────────
        if plan_id:
            try:
                events = tts_queue.read_events(
                    plan_id, session_id, _tts_announced_seq.get(plan_id, 0)
                )
            except Exception as exc:
                logger.warning("tts_queue nicht lesbar: %s", exc)
                events = []

            for event in events:
                kind = event.get("kind", "")
                if kind == "plan_created":
                    goal = (event.get("message") or active_plan.get("goal", ""))[:42]
                    lines.append(
                        f"║  [TTS:event=plan_created:message=Plan erstellt: {goal}]"
                    )
                elif kind == "task_completed":
                    name = (event.get("name") or event.get("task_id") or "")[:38]
                    lines.append(
                        f"║  [TTS:event=task_completed:message=Aufgabe abgeschlossen: {name}]"
                    )

            if events:
                _tts_announced_seq[plan_id] = max(
                    _tts_announced_seq.get(plan_id, 0),
                    max(int(e.get("seq") or 0) for e in events),
                )
                _tts_pending_watermark[plan_id] = _tts_announced_seq[plan_id]

        # ─── Legacy-Flags im Plan (nur lesen) ─────────────────────────────
        flags = active_plan.get("tts_flags") or {}
        if isinstance(flags, dict):
            # Keys sind plan-scoped: ein planloses "plan_created"/"task_completed:1"
            # unterdrueckte die Meldung fuer jeden weiteren Plan im selben
            # Prozess (Bughunt R16-C5).
            if flags.get("plan_created"):
                legacy_key = f"{plan_id}:plan_created"
                if legacy_key not in _tts_announced_legacy:
                    goal_text = active_plan.get("goal", "Plan created")[:42]
                    task_count = len(active_plan.get("tasks", {}))
                    lines.append(
                        f"║  [TTS:event=plan_created:message=Plan erstellt: {goal_text}]"
                        f" ({task_count} Tasks)"
                    )
                    _tts_announced_legacy.add(legacy_key)

            for completed_id in list(flags.get("task_completed") or []):
                legacy_key = f"{plan_id}:task_completed:{completed_id}"
                if legacy_key in _tts_announced_legacy:
                    continue
                task = active_plan.get("tasks", {}).get(completed_id, {})
                name = (task.get("name") or completed_id)[:38]
                lines.append(
                    f"║  [TTS:event=task_completed:message=Aufgabe abgeschlossen: {name}]"
                )
                _tts_announced_legacy.add(legacy_key)

            # review_failed wird nicht mehr unterstuetzt: es gab nie einen Writer.
    except Exception as exc:  # nie still schlucken
        logger.warning("TTS-Banner fehlgeschlagen: %s", exc)
        lines.append(f"║  ⚠️ Banner-Teil tts fehlgeschlagen: {type(exc).__name__}")
    return lines


def _build_review_banner(current: dict) -> list[str]:
    """Build review status lines (best-effort)."""
    lines = []
    try:
        review_profile = current.get("review_profile", "none")
        if review_profile == "none":
            return lines
        review_state = plan_core.get_task_review_state(current)
        if review_state == "in_review":
            lines.append("║  ⚠️  REVIEW REQUIRED                  ║")
            lines.append(f"║    Profil: {review_profile}                    ║")
            lines.append(f'║    → plan_review("{current["task_id"]}")     ║')
            lines.append("║      vor plan_complete()             ║")
            lines.append("║                                       ║")
            lines.append(f"║  [REVIEW_PENDING:task_id={current['task_id']}  ║")
            lines.append(f"║   :profile={review_profile}]         ║")
        elif review_state == "failed":
            lines.append("║  ❌ REVIEW FAILED                    ║")
            result_issues = current.get("review_result", {}).get("issues", [])
            for issue in result_issues[:2]:
                msg = issue.get("check", "?")[:50]
                lines.append(f"║    • {msg}")
            if len(result_issues) > 2:
                lines.append(f"║    ... and {len(result_issues) - 2} more")
            lines.append("║  → Issues fixen + erneut reviewen    ║")
        elif review_state == "stale":
            # Scope hat sich seit dem Review geaendert: das Gate blockiert
            # (tools/review.py liefert 'stale' seit 0.5.59), der Banner sagte
            # dazu nichts (Bughunt R16-C6).
            lines.append("║  ⚠️  REVIEW VERALTET                 ║")
            lines.append("║    Scope seit dem Review geändert    ║")
            lines.append(f'║    → plan_review("{current["task_id"]}") erneut ║')
        elif review_state == "invalidated":
            # 0.8.8: Verify scheiterte oder Scope geaendert — das alte Ergebnis
            # wurde verworfen, der Grund steht am Task.
            lines.append("║  ⚠️  REVIEW VERWORFEN                ║")
            reason_raw = str((current.get("review_invalidated") or {}).get("reason") or "")
            reason = reason_raw[:24] + ("…" if len(reason_raw) > 24 else "")
            lines.append(f"║    Grund: {reason:<28}║")
            lines.append(f'║    → plan_review("{current["task_id"]}") erneut ║')
        elif review_state == "passed":
            lines.append("║  ✅ REVIEW PASSED                 ║")
            lines.append("║  → plan_complete() möglich           ║")
    except Exception as exc:
        # R17-C12: nie still schlucken — _safe_section saehe den Fehler sonst nie.
        logger.warning("review-banner failed: %s", exc)
        lines.append(f"║  ⚠️ Banner-Teil review fehlgeschlagen: {type(exc).__name__}")
    return lines


def _build_breaker_banner() -> list[str]:
    """Build circuit-breaker warning lines (shown BEFORE health banner)."""
    active = _check_breaker()
    if not active:
        return []
    lines = [
        "║  🚫 CIRCUIT BREAKER ACTIVE                ║",
    ]
    for tool, info in list(active.items())[:3]:
        lines.append(f"║    • {tool}: {info['error'][:50]}")
    if len(active) > 3:
        lines.append(f"║    ... und {len(active) - 3} weitere")
    lines.append("║  → Nur lesende Analyse                 ║")
    lines.append("║  → Johannes entscheiden lassen          ║")
    return lines


def _build_health_banner() -> list[str]:
    """Health-Zustand mit Zeitstempel — DEGRADED erst nach 2 Fehlschlaegen."""
    lines = []
    try:
        from .tools import health as health_mod

        # Kein Cache: der Check ist jetzt billig (keine HTTP-Calls ohne
        # PLAN_FOLLOW_VERBOSE_HEALTH) und muss Fehler sichtbar machen koennen.
        result = health_mod.health_check() or {}
        age = health_mod.health_age_seconds()
        age_txt = f"geprüft vor {int(age)}s" if age is not None else "ungeprüft"

        if result.get("status") == "degraded":
            lines.append(f"║  ⚠️ SYSTEM HEALTH DEGRADED ({age_txt})")
            for issue in (result.get("issues") or [])[:3]:
                lines.append(f"║    • {str(issue)[:55]}")
            lines.append("║  (Arbeit trotzdem möglich)")
        elif result.get("pending"):
            lines.append(f"║  ℹ️ Health: 1 Fehlschlag ({age_txt}) — noch nicht DEGRADED")
    except Exception as exc:
        logger.warning("health-banner failed: %s", exc)
        lines.append(f"║  ⚠️ Banner-Teil health fehlgeschlagen: {type(exc).__name__}")
    return lines


def _build_tool_check_banner() -> list[str]:
    """Tool-Verfuegbarkeit aus dem geladenen Zustand — eine Zeile, keine Imports.

    Fruehere Version importierte ``code_intel``/``scout``/``plan_follow`` live und
    zeigte "❌", weil das Plugin-Verzeichnis nicht in ``sys.path`` liegt. Die
    Tools liefen trotzdem. Ausserdem stand hier eine projektspezifische
    Tool-Hierarchie in einem generischen Plugin.
    """
    lines = []
    try:
        from .tools import health as health_mod

        state = health_mod.loaded_plugins()
        parts = [f"{name} {'✓' if ok else '?'}" for name, ok in state.items()]
        lines.append("║  🛠️  " + " · ".join(parts))
    except Exception as exc:
        logger.debug("tool-check-banner failed", exc_info=True)
        lines.append(f"║  ⚠️ Banner-Teil tools fehlgeschlagen: {type(exc).__name__}")
    return lines


# ─── pre_llm_call Hook ──────────────────────────────────────────────────────

#: Ab wann ein sessions.json-Eintrag als Leiche gilt (Sekunden).
_SESSION_LIVE_SECONDS = 3600


def _session_is_live(last_seen: Any) -> bool:
    """True, wenn ein sessions.json-Eintrag kuerzlich gesehen wurde.

    Unbekannte/fehlende Zeitstempel gelten als NICHT lebend — sonst blockiert
    eine alte Leiche die Recovery der eigenen Session.
    """
    if not last_seen:
        return False
    try:
        from datetime import datetime, timezone

        ts = datetime.fromisoformat(str(last_seen))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts).total_seconds() < _SESSION_LIVE_SECONDS
    except Exception:
        return False


def _try_session_recovery(kwargs: dict) -> None:
    """Adoptiert beim ersten Turn einer Session einen Plan von Disk — mit Besitzpruefung.

    Ohne diese Recovery blieb der Banner nach einem Hermes-Restart stumm, bis
    irgendein plan_-Tool lief. Ohne Besitzpruefung wuerde ein Gateway-Prozess,
    der mehrere Sessions bedient, den Plan von Session A in Session B anzeigen
    (STATE ist prozessglobal) und zusaetzlich fremde Task-Dateien locken.
    """
    # Nicht mehr an ``is_first_turn`` gebunden: nach einem Neustart mit geladener
    # History ist der erste Hook-Aufruf nie "first turn", die Recovery lief dann
    # nie und der Banner blieb dauerhaft stumm (Bughunt R14, P2). Die
    # Einmaligkeit pro Session sichern ``_recovered_sessions`` und der
    # STATE-Check unten; das Set wird erst in on_session_finalize geleert.
    session_id = str(kwargs.get("session_id") or "")
    if not session_id or session_id in _recovered_sessions:
        return
    _recovered_sessions.add(session_id)

    from .tools.state import STATE

    if STATE.active_plan is not None:
        return

    # Wichtig: NICHT _get_active_plan() benutzen — das adoptiert den Plan bereits
    # in STATE, bevor die Besitzpruefung greifen kann. _recover_plan_from_disk()
    # liefert nur die plan_id und laesst STATE unangetastet.
    try:
        from .tools.base import _recover_plan_from_disk

        plan_id = _recover_plan_from_disk()
    except Exception as exc:  # Recovery ist best-effort
        logger.debug("plan_follow: Banner-Recovery fehlgeschlagen: %s", exc)
        return

    if not plan_id:
        return

    # Besitzpruefung (Bughunt 2026-11-22, P1): bis 0.5.40 stand hier nur der
    # eigene Eintrag. War sessions.json leer (Registrierung kaputt), adoptierte
    # eine neue Session jeden Plan von Disk. Jetzt zaehlt auch: gehoert der Plan
    # einer ANDEREN lebenden Session?
    try:
        from . import coord_state

        owner = (coord_state.get_session(session_id) or {}).get("plan_id") or ""
        if owner and owner != plan_id:
            logger.info(
                "plan_follow: Banner-Recovery uebersprungen — Session %s gehoert zu Plan %s (nicht %s)",
                session_id[:8], owner, plan_id,
            )
            return
        for other_sid, other in (coord_state.get_sessions() or {}).items():
            if other_sid == session_id or (other.get("plan_id") or "") != plan_id:
                continue
            if _session_is_live(other.get("last_seen")):
                logger.info(
                    "plan_follow: Banner-Recovery uebersprungen — Plan %s gehoert der lebenden Session %s",
                    plan_id, other_sid[:8],
                )
                return
    except Exception:  # Koordinations-State optional
        logger.debug("plan_follow: Besitzpruefung nicht moeglich", exc_info=True)

    try:
        from .tools.task import set_active_plan

        if not set_active_plan(plan_id):
            return
    except Exception as exc:
        logger.debug("plan_follow: Banner-Recovery (Adoption) fehlgeschlagen: %s", exc)
        return

    # Adoption festschreiben: sonst ist der Plan fuer die naechste Session
    # wieder besitzlos und damit beliebig adoptierbar.
    try:
        from . import coord_state

        coord_state.register_session(session_id, plan_id=plan_id)
    except Exception:
        logger.debug("plan_follow: Registrierung nach Adoption fehlgeschlagen", exc_info=True)

    logger.info(
        "plan_follow: Banner-Recovery fuer Session %s -> Plan %s", session_id[:8], plan_id
    )


_NUDGE_ENABLED = os.environ.get("PLAN_FOLLOW_NUDGE", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
_NUDGE_AFTER_TURNS = 3
_NUDGE_SESSIONS: set = set()
_nudge_turns: dict = {}
# Plattformen, in denen ein "mach einen Plan"-Hinweis nur Rauschen ist
# (unbeaufsichtigte Laeufe erzeugen pro Lauf eine neue Session-ID).
_NUDGE_SKIP_PLATFORMS = {"cron", "webhook", "headless", "kanban", "api", "api_server"}


def _tool_search_active() -> bool:
    """True, wenn Hermes Plugin-Tools hinter die ``tool_call``-Bridge legt.

    Mit ``tools.tool_search.enabled: off`` liegen alle Plugin-Tools eager im Set und
    ``tool_call`` existiert nicht — ein Hinweis darauf waere ein toter Tool-Name.
    Der Import steht im try, weil plan_follow auch ohne Hermes-Kontext (Tests) laedt.
    """
    try:
        from tools.tool_search import load_config_readonly, should_activate

        return bool(should_activate(load_config_readonly(), 1, None))
    except Exception:  # Import/Config defekt: lieber keinen Bridge-Hinweis zeigen
        return False


def _nudge_lines(session_id: str, platform: str = "") -> list:
    """Einmaliger Hinweis, wenn gar keine Planung laeuft (v0.5.34).

    Warum: der Banner schweigt ohne aktiven Plan — genau in dem Moment, in dem
    die Entscheidung fuer plan_follow fallen muesste. Hermes' eigene Messungen
    (tool-search.md, "Why the listing exists") zeigen, dass Modelle deferierte
    Faehigkeiten ignorieren oder fuer nicht vorhanden erklaeren, wenn nichts sie
    benennt. Deshalb nennt der Hinweis den exakten Aufrufweg — Ermahnung allein
    wirkt nicht.

    Wichtig: jede Zeile bleibt unter 90 Zeichen, weil _build_banner Zeilen bei 96
    hart abschneidet (sonst geht genau der Aufrufweg verloren).

    Grenzen: hoechstens einmal pro Session, erst ab dem 3. Turn, abschaltbar via
    PLAN_FOLLOW_NUDGE=0, nie in delegierten Kindern, nie auf unbeaufsichtigten
    Plattformen (cron/webhook/headless).
    """
    if not _NUDGE_ENABLED:
        return []
    if os.environ.get("HERMES_DELEGATED_CHILD_CONTEXT"):
        return []
    if str(platform or "").lower() in _NUDGE_SKIP_PLATFORMS:
        return []
    key = session_id or "unknown"
    if key in _NUDGE_SESSIONS:
        return []
    _nudge_turns[key] = _nudge_turns.get(key, 0) + 1
    if _nudge_turns[key] < _NUDGE_AFTER_TURNS:
        return []
    _NUDGE_SESSIONS.add(key)
    lines = ["ℹ️ Kein aktiver Plan — Aufgabe > 2 Min?"]
    # Der Hinweis nennt genau den Weg, der in diesem Zustand funktioniert: ohne Bridge
    # der direkte Tool-Name, mit Bridge der fertige tool_call-Block. Ein blosses
    # "tool_call(name=...)" ist kein gueltiger Aufruf (der Sanitizer repariert ihn nur
    # manchmal) und ein direkter Name waere hinter der Bridge ein toter Verweis.
    if _tool_search_active():
        lines.append('→ deferred, so geht es in einem Schritt:')
        lines.append('   tool_call({"calls":[{"name":"plan_create",')
        lines.append('   "arguments":{"goal":"...","tasks":[...]}}]})')
    else:
        lines.append("→ plan_create(goal=..., tasks=[...]) direkt aufrufbar.")
    lines.append("Kein Ad-hoc-Markdown-Plan.")
    return lines


def _nudge_line(session_id: str, platform: str = "") -> Optional[str]:
    """Einzeilige Variante (join) fuer Aufrufer, die keinen Banner bauen."""
    lines = _nudge_lines(session_id, platform)
    return " ".join(lines) if lines else None


# ─── Intent-Hinweise (plan_follow-Ops) ────────────────────────────────────────
# code_intel-Vorbild: der konkrete Tool-Aufruf schlaegt die Prosa-Regel. Jede
# Zeile ist kopierfertig in der Form, die in diesem Host funktioniert (Bridge,
# wenn tool_search aktiv und das Tool deferred ist, sonst direkter Aufruf).

_EAGER_PLAN_TOOLS = ("plan_create", "plan_current", "plan_complete")

_PLAN_INTENT_HINTS: list[tuple[re.Pattern, str, dict, str]] = [
    (re.compile(r"(?i)\bfrist\b|\bdeadline\b|\bdue\b|\btermin\b|f(ä|ae)llig|\bbis (morgen|heute|freitag|montag|dienstag|mittwoch|donnerstag|samstag|sonntag)\b"),
     "plan_duedate", {"task_id": "", "due": "+2d"}, "Frist setzen"),
    (re.compile(r"(?i)\bstatus\b|\bfortschritt\b|(ü|ue)berblick|wo stehen wir|wie weit|progress"),
     "plan_status", {}, "Fortschritt/Status"),
    (re.compile(r"(?i)plan suchen|suche .*plan|such .*plan|plan_search"),
     "plan_search", {"query": "<begriff>"}, "Plan suchen"),
    (re.compile(r"(?i)welche pl(ä|ae)ne|pl(ä|ae)ne (auflisten|zeigen|list)|alle pl(ä|ae)ne|plan_list"),
     "plan_list", {}, "Plaene auflisten"),
    (re.compile(r"(?i)plan (wechseln|ausw(ä|ae)hlen|aktivieren)|plan_select"),
     "plan_select", {"plan_id": "<plan_id>"}, "Plan wechseln"),
    (re.compile(r"(?i)konsistenz|plausibilit|plan.*(prüf|pruef)|plan.*validier|analyze"),
     "plan_admin", {"op": "analyze"}, "Plan-Konsistenz pruefen"),
    (re.compile(r"(?i)\bstats?\b|kennzahlen|metriken|zykluszeit"),
     "plan_admin", {"op": "stats"}, "Plan-Statistik"),
    (re.compile(r"(?i)export|markdown.?plan"),
     "plan_admin", {"op": "export"}, "Plan exportieren"),
    (re.compile(r"(?i)plan.?diff|plan.*(ä|ae)nderungen seit"),
     "plan_admin", {"op": "diff"}, "Plan-Diff"),
    (re.compile(r"(?i)simulier|parallel.?grupp|kritischer ?pfad"),
     "plan_simulate", {}, "Parallelisierung simulieren"),
    (re.compile(r"(?i)plan abbrechen|\babort\b"),
     "plan_abort", {}, "Plan abbrechen"),
    (re.compile(r"(?i)archivier|\barchiv\b"),
     "plan_archive", {}, "Plan archivieren"),
    (re.compile(r"(?i)wiederherstell|restaur|restore"),
     "plan_restore", {}, "Plan wiederherstellen"),
    (re.compile(r"(?i)roadmap|meilenstein"), "plan_roadmap", {}, "Roadmap"),
    (re.compile(r"(?i)welche sessions|plan_session|aktive session"),
     "plan_session", {}, "Session-Uebersicht"),
    (re.compile(r"(?i)plan.?lock|\block\b|sperre"), "plan_lock", {}, "Locks"),
    (re.compile(r"(?i)benachrichtig|notify"), "plan_notify", {}, "Session benachrichtigen"),
    (re.compile(r"(?i)plan.?git|git.*plan"), "plan_git", {"op": "status"}, "Plan-Git"),
    (re.compile(r"(?i)review.?profil|welche review.?profile"),
     "plan_review_profiles", {}, "Review-Profile"),
    (re.compile(r"(?i)auto.?review"), "plan_auto_review", {"task_id": ""}, "Auto-Review vorbereiten"),
    (re.compile(r"(?i)l(ö|oe)sch.*plan|plan l(ö|oe)schen|plan_delete"),
     "plan_delete", {"plan_id": "<plan_id>"}, "Plan loeschen"),
    (re.compile(r"(?i)neue[rn]? (aufgabe|task|plan)|mehrere schritte|mach (einen|mir einen) plan|erstell.*plan|plan erstellen"),
     "plan_create", {"goal": "<ziel>", "tasks": ["<task>"]}, "Plan erstellen"),
]

# Stage-Ops (0.8.23): die toten Ops (0/2067 Calls: lesson, handoff, next, cleanup) und
# ihre Geschwister brauchen Trigger. Mehrdeutige Woerter (briefing, lektion, uebergabe,
# naechster schritt) nur bei Stage-Kontext (stage/stufe/gate) — sonst Fehltreffer.
_STAGE_CONTEXT_RE = re.compile(r"(?i)\b(stage|stufe|gate)\b")

_STAGE_INTENT_HINTS: list[tuple[re.Pattern, str, dict, str, bool]] = [
    (re.compile(r"(?i)\b(lektion|lesson|merksatz)\b"), "stage",
     {"op": "lesson", "lesson": "<merksatz>", "task_id": ""}, "Stage-Lektion festhalten", True),
    (re.compile(r"(?i)\b(handoff|(ü|ue)bergabe)\b"), "stage",
     {"op": "handoff", "task_id": ""}, "Stage-Uebergabe", True),
    (re.compile(r"(?i)n(ä|ae)chste[nr]? schritt|was kommt als n(ä|ae)chstes|wie geht('?s| es) weiter"),
     "stage", {"op": "next", "task_id": ""}, "Naechster Stage-Schritt", True),
    (re.compile(r"(?i)\bbriefing\b"), "stage",
     {"op": "brief", "task_id": ""}, "Stage-Briefing", True),
    (re.compile(r"(?i)auf welcher stufe|welche stufe|stage.?stand|stage.?status"), "stage",
     {"op": "status"}, "Stage-Status", False),
    (re.compile(r"(?i)stage.?cleanup|cleanup.*(stage|stufe)"), "stage",
     {"op": "cleanup"}, "Stage-Cleanup", False),
    (re.compile(r"(?i)stage.?review|review.?nonce|gegenreview"), "stage",
     {"op": "review", "task_id": ""}, "Stage-Review", False),
    (re.compile(r"(?i)stage.*restart|restart.*stage|stufe.*neu starten"), "stage",
     {"op": "restart", "task_id": ""}, "Stage-Restart", False),
    (re.compile(r"(?i)(stufe|stage).{0,30}zur(ü|ue)ck|\bback\b.{0,20}stage"), "stage",
     {"op": "back", "task_id": "", "reason": "<grund>"}, "Stufe zurueck", False),
]


def _intent_last_user_text(kwargs: dict) -> Optional[str]:
    """Letzte User-Nachricht aus den Hook-Payload-Formen (user_message/messages/history)."""
    msg = kwargs.get("user_message")
    if isinstance(msg, dict):
        msg = msg.get("content")
    if isinstance(msg, str) and msg.strip():
        return msg
    for key in ("messages", "conversation_history"):
        hist = kwargs.get(key)
        if not isinstance(hist, list):
            continue
        for item in reversed(hist):
            if isinstance(item, dict) and item.get("role") == "user":
                content = item.get("content")
                if isinstance(content, str) and content.strip():
                    return content
    return None


def _intent_call_line(tool: str, args: dict, task_id: str = "") -> str:
    """Kopierfertiger Aufruf: Bridge-Block (deferred) oder direkte Zeile (eager)."""
    filled = dict(args)
    if "task_id" in filled and not filled["task_id"]:
        filled["task_id"] = task_id or "<task_id>"
    deferred = _tool_search_active() and tool not in _EAGER_PLAN_TOOLS
    if deferred:
        payload = {"calls": [{"name": tool, "arguments": filled}]}
        return "tool_call(" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ")"
    kv = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in filled.items())
    return f"{tool}({kv})"


def _plan_intent_hint(kwargs: dict, current: Optional[dict] = None) -> Optional[str]:
    """Passende plan_follow-Tools zur letzten User-Nachricht (max 3, kopierfertig)."""
    if os.environ.get("PLAN_FOLLOW_INTENT_HINTS", "1").strip().lower() in ("0", "off", "false", "no"):
        return None
    # R19-C5: auf unbeaufsichtigten Plattformen (cron/webhook/api/...) ist der Hint nur Rauschen.
    platform = str(kwargs.get("platform") or "").strip().lower()
    if platform in _NUDGE_SKIP_PLATFORMS:
        return None
    msg = _intent_last_user_text(kwargs)
    if not msg:
        return None
    task_id = str((current or {}).get("task_id") or "")
    hits: list[tuple[str, dict, str]] = []
    seen: set = set()
    for pattern, tool, args, label in _PLAN_INTENT_HINTS:
        if not pattern.search(msg):
            continue
        key = (tool, json.dumps(args, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        hits.append((tool, args, label))
        if len(hits) >= 3:
            break
    stage_ctx = bool(_STAGE_CONTEXT_RE.search(msg))
    for pattern, tool, args, label, needs_ctx in _STAGE_INTENT_HINTS:
        if len(hits) >= 3:
            break
        if needs_ctx and not stage_ctx:
            continue
        if not pattern.search(msg):
            continue
        key = (tool, json.dumps(args, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        hits.append((tool, args, label))
    if not hits:
        return None
    lines = ["## plan_follow (passende Tools zur Anfrage)"]
    for tool, args, label in hits:
        lines.append(f"- {label}: {_intent_call_line(tool, args, task_id)}")
    return "\n".join(lines)


def _on_pre_llm_call_impl(**kwargs: Any) -> Optional[str]:
    """Pre-LLM-call hook: inject plan context into user message.

    Registered via PluginContext.register_hook("pre_llm_call", ...).
    Baut Banner mit reduzierter Frequenz (alle N Turns, es sei denn Task wechselt).
    ALWAYS returns None if no active plan (nothing to inject).
    """
    global _banner_turn_counter, _last_task_id, _last_task_key

    try:
        _try_session_recovery(kwargs)

        # Session-Identitaet aus dem Hook-Payload. Sie ist prozessglobal NICHT
        # ableitbar (get_session_id() cached den ersten Wert) — im Gateway wuerde
        # sonst jede Session den Plan der ersten sehen.
        session_id = str(kwargs.get("session_id") or "")
        if session_id:
            # Disk-frisch + Besitzpruefung: der Banner zeigt nur, was diese
            # Session besitzt und was auf der Platte steht.
            current = plan_core.get_current_task_fresh(session_id)
        else:
            current = plan_core.get_current_task_cached()
        hint = _plan_intent_hint(kwargs, current if current else None)
        if not current:
            # Kein aktiver Task: aufraeumen und ggf. den Abschluss einmal melden.
            # Frequenz-Zustand zuruecksetzen, sonst blockiert der beendete Plan
            # den Startbanner des naechsten (R13-28).
            _last_task_key = ()
            _last_task_id = None
            try:
                # R17-C3: Heartbeat-Guard wie im aktiven Zweig — sonst schreibt
                # jede Session ohne Plan in jedem Turn sessions.json. Aufraeumen
                # laeuft sofort, wenn Locks oder eine plan_id zu bereinigen sind.
                if _heartbeat_due(session_id) or _coordination_cleanup_due(session_id):
                    _do_coordination_housekeeping(None, session_id=session_id)
            except Exception:
                logger.debug("housekeeping ohne Task fehlgeschlagen", exc_info=True)

            epilogue = _safe_section("epilogue", _epilogue_lines, session_id)
            if epilogue:
                banner = _build_banner(epilogue, session_id=session_id)
                return f"{banner}\n{hint}" if (banner and hint) else (banner or hint)
            # Kein Plan, kein Epilog: einmaliger Hinweis auf plan_follow.
            nudge = _nudge_lines(session_id, str(kwargs.get("platform") or ""))
            if nudge:
                banner = _build_banner(nudge, session_id=session_id)
                return f"{banner}\n{hint}" if (banner and hint) else (banner or hint)
            return hint

        # ─── Auto-Coordination Housekeeping ─────────────────────────────
        # Session-Heartbeat + Auto-Locks. Der Heartbeat laeuft hoechstens alle
        # 60 s statt bei jedem Modell-Call (Bughunt R16-C3); das 60-Minuten-
        # Fenster aus R15-A4 bleibt offen, weil auch ein langer Turn alle
        # 60 s einen Schreibvorgang sieht.
        try:
            if _heartbeat_due(session_id):
                _do_coordination_housekeeping(current, session_id=session_id)
        except Exception:
            pass  # Best-effort

        # ─── Banner-Frequenz-Check ─────────────────────────────────────────
        # Wechsel von (Session, Plan, Task)? → sofort voller Banner + Counter reset
        task_id = current.get("task_id", "")
        plan_id_current = ""
        try:
            plan_id_current = str(
                (plan_core._get_active_plan(recover=False) or {}).get("plan_id") or ""
            )
        except Exception:  # pragma: no cover - Anzeige darf nie werfen
            logger.debug("plan_id fuer Banner-Frequenz nicht lesbar", exc_info=True)
        if _last_task_id is None:  # Reset von aussen (conftest/Tests)
            _last_task_key = ()
        task_key = (session_id, plan_id_current, task_id)
        if task_key != _last_task_key:
            _last_task_key = task_key
            _last_task_id = task_id
            _banner_turn_counter = 0
        else:
            _banner_turn_counter += 1
            if _banner_turn_counter < _BANNER_FULL_EVERY_N_TURNS:
                # Bei gleichem Task: Banner nur alle _BANNER_FULL_EVERY_N_TURNS Turns
                return hint

        # Counter reset fuer naechste Runde
        _banner_turn_counter = 0

        # Build banner sections — jeder Teil einzeln abgesichert, damit ein
        # defekter Builder sichtbar wird statt den ganzen Banner zu verschlucken.
        # Der Task-Header lief bis 0.5.48 als einziger ungeschuetzt (R13-29).
        lines = _safe_section("task", _build_task_header, current)
        sections = [
            _safe_section("tools", _build_tool_check_banner),
            _safe_section("git", _build_git_banner),
            _safe_section("roadmap", _build_roadmap_banner),
            _safe_section("drift", _build_drift_banner),
            _safe_section("due", _build_due_banner),
            _safe_section("coord", _build_coordination_banner),
            _safe_section("tts", _build_tts_banner, session_id),
            _safe_section("review", _build_review_banner, current),
            _safe_section("health", _build_health_banner),
            _safe_section("breaker", _build_breaker_banner),
        ]
        for produced in sections:
            if produced:
                lines.append(_SEPARATOR)
                lines.extend(produced)

        banner = _build_banner(lines, session_id=session_id)
        if banner and hint:
            return f"{banner}\n{hint}"
        return banner or hint
    except Exception as e:
        logger.warning("Task banner injection failed: %s", e)

    return None  # Nothing to inject


# ─── post_tool_call Hook (Observability) ───────────────────────────────────────

# Arbeitstools, die zusaetzlich in tool-calls.log landen (0.8.23): ohne sie war
# die stage-Nutzung (2067 Calls in state.db) im Session-Log unsichtbar.
_LOG_EXTRA_PREFIXES = (
    "stage", "read_file", "write_file", "search_files", "execute_code", "tool_call",
)


def _append_tool_calls_log(tool_name: str, status: Any, duration: Any) -> None:
    """Eine Zeile in ~/.hermes/plans/.session-logs/tool-calls.log haengen (best effort)."""
    try:
        log_dir = plan_core.PLANS_DIR / ".session-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        iso = (
            __import__("datetime")
            .datetime.now(__import__("zoneinfo").ZoneInfo("UTC"))
            .isoformat()
        )
        with open(log_dir / "tool-calls.log", "a") as f:
            f.write(f"[{iso}] {tool_name} | {status} | {duration}ms\n")
    except Exception as e:  # noqa: BLE001
        logger.warning("Session log write failed: %s", e)


def _on_post_tool_call_impl(**kwargs: Any) -> None:
    """Observe tool calls for metrics and auto-drift-tracking.

    Registered via PluginContext.register_hook("post_tool_call", ...).
    Return value is ignored (observer pattern).

    Records:
    - Per-task tool call counters (category, duration, count)
    - Drift warnings when code_*/patch tools operate outside task.files
    """
    tool_name = kwargs.get("tool_name", "")
    duration = kwargs.get("duration_ms", 0)
    status = kwargs.get("status", "")
    # Hermes sendet seit v0.23.1 error_type/error_message, NICHT 'error'.
    # Vorher las der Hook kwargs['error'] (immer leer) und fiel auf kwargs['result']
    # zurueck -> der Breaker-Banner zeigte rohe Tool-Ausgabe statt der Ursache.
    error_type = kwargs.get("error_type", "") or ""
    error_message = kwargs.get("error_message", "") or kwargs.get("error", "") or ""

    # ─── Circuit Breaker ────────────────────────────────────────────────────
    # Check BEFORE the early-return filter so firecrawl/code_intel failures are caught
    if status == "error" and tool_name.startswith(_BREAKER_CRITICAL_PREFIXES):
        detail = str(error_message).strip() or "(no error message)"
        if error_type:
            detail = f"{error_type}: {detail}"
        _set_breaker(tool_name, detail)

    # ─── TTS-Watermark + Epilog-Merker persistieren ─────────────────────────
    # Der Renderpfad ist rein lesend; hier (Observer) wird der Fortschritt
    # festgeschrieben, damit nach einem Restart nichts doppelt angesagt wird.
    _commit_tts_state()

    # ─── Git-/Drift-Snapshots aktualisieren ─────────────────────────────────
    # Subprozesse gehoeren hierher, nicht in pre_llm_call.
    _refresh_snapshots()

    # Session-Log fuer weitere Arbeitstools (0.8.23): Format wie der bestehende Block
    # weiter unten; Metriken/Locks/Diff-Tracking bleiben fuer diese Tools aussen vor.
    if tool_name.startswith(_LOG_EXTRA_PREFIXES):
        _append_tool_calls_log(tool_name, status, duration)

    # Only track plan_follow and code_* tools to avoid noise
    if not tool_name.startswith(("plan_", "code_", "patch", "terminal")):
        return

    # Record metrics (if a plan is active)
    from .plan_core import (
        get_current_task_cached,
        record_drift_warning,
        record_tool_call,
    )

    record_tool_call(tool_name, duration, status)

    # ─── Cross-Session Warning für Tests/Builds/Git ────────────────────────
    # Wenn terminal() mit pytest/build/git-commit aufgerufen wird und andere
    # Sessions aktiv sind, warnen — unabhängig von Git-Repos.
    if tool_name == "terminal":
        args = kwargs.get("args", {}) or {}
        cmd = (args.get("command", "") if isinstance(args, dict) else "")[:200]
        if cmd and any(
            cmd.startswith(p) or f" {p}" in cmd
            for p in ("pytest", "medusa build", "next build", "npm run build",
                      "yarn build", "git commit", "git push", "git merge", "git rebase")
        ):
            try:
                from . import coord_state

                my_sid = plan_core.get_session_id()
                sessions = coord_state.get_sessions()
                my_roots = _project_roots(_hook_active_plan(), sessions.get(my_sid) or {})
                other_sessions = {}
                if my_roots:
                    # Nur Sessions mit nachweisbar ueberlappendem Projekt warnen.
                    for sid, s in sessions.items():
                        if sid == my_sid:
                            continue
                        other_plan = _load_plan_json(str((s or {}).get("plan_id") or ""))
                        if _projects_overlap(my_roots, _project_roots(other_plan, s)):
                            other_sessions[sid] = s
                if other_sessions:
                    other_names = []
                    for sid, s in list(other_sessions.items())[:3]:
                        label = s.get("plan_id", "")[:25] or sid[:16]
                        other_names.append(label)
                    msg = (
                        f"⚠️ Cross-Session Konflikt: '{cmd[:50]}' ausgeführt, "
                        f"während {len(other_sessions)} andere Session(s) aktiv sind: "
                        f"{', '.join(other_names)}. Ergebnisse können inkonsistent sein!"
                    )
                    record_drift_warning(msg)

                    # Auto-notify the other sessions: opt-in, Default aus (0.8.9).
                    # Die eigene Warnung above bleibt; fremde Postfaecher waren
                    # nie gelesen (1408 unread in 6 Tagen am 22.12.).
                    if _cross_notify_enabled():
                        for sid in other_sessions:
                            if not _cross_notify_allowed(sid, cmd[:60]):
                                continue
                            try:
                                coord_state.send_notification(
                                    from_session=my_sid,
                                    to_session=sid,
                                    message=f"⚠️ Führe '{cmd[:60]}' aus — bin in deinem Projekt aktiv!",
                                    kind="warning",
                                )
                            except Exception:
                                logger.debug(
                                    "cross-session notify to %s failed", sid[:16]
                                )
            except Exception:
                logger.debug(
                    "cross-session terminal check failed", exc_info=True
                )

    # ─── Auto-Drift-Tracking ──────────────────────────────────────────────
    # When code_*/patch writes to files outside the current task's allowed files,
    # record a proactive drift warning.
    if tool_name in (
        "code_refactor",
        "patch",
        "code_replace_body",
        "code_safe_delete",
        "code_insert_before",
        "code_insert_after",
        "code_rename",
    ):
        args = kwargs.get("args", {}) or {}
        file_path = args.get("path", "") if isinstance(args, dict) else ""
        if file_path:
            current = get_current_task_cached()
            if current:
                allowed = current.get("files", [])
                if allowed and not any(f in file_path for f in allowed):
                    record_drift_warning(
                        f"Tool '{tool_name}' operated on '{file_path}', "
                        f"which is outside task.files: {allowed}"
                    )

            # ─── Lock Enforcement + Auto-Lock ─────────────────────────────────
            if file_path:
                try:
                    from . import coord_state

                    my_sid = plan_core.get_session_id()

                    # Check if file is locked by another session
                    lock_info = coord_state.get_lock(file_path)
                    if lock_info:
                        locker_sid = lock_info.get("session_id", "unknown")
                        if locker_sid and my_sid and locker_sid != my_sid:
                            since = lock_info.get("since", "?")
                            record_drift_warning(
                                f"🔒 '{file_path}' ist von Session '{locker_sid[:20]}' "
                                f"gelockt seit {since[:19]}. Konflikt vermeiden!"
                            )
                            # Auto-notify the locking session
                            try:
                                coord_state.send_notification(
                                    my_sid, locker_sid,
                                    f"⚠️ Versuche '{file_path.rsplit('/', 1)[-1]}' zu editieren, "
                                    f"das du seit {since[:19]} gelockt hast.",
                                    kind="warning",
                                )
                            except Exception:
                                logger.debug('on_post_tool_call: auto-notify failed', exc_info=True)

                    # Auto-Lock: Acquire lock on the file being edited
                    if my_sid:
                        lock_result = coord_state.acquire_lock(file_path, my_sid)
                        if lock_result.get("status") == "acquired":
                            logger.debug(
                                "Auto-Lock: '%s' für Session '%s' erworben",
                                file_path, my_sid[:20]
                            )
                except Exception:
                    logger.debug('on_post_tool_call: auto-lock/check failed', exc_info=True)

    # Append to session log file
    try:
        log_dir = plan_core.PLANS_DIR / ".session-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "tool-calls.log"
        iso = (
            __import__("datetime")
            .datetime.now(__import__("zoneinfo").ZoneInfo("UTC"))
            .isoformat()
        )
        entry = f"[{iso}] {tool_name} | {status} | {duration}ms\n"
        with open(log_file, "a") as f:
            f.write(entry)
    except Exception as e:
        logger.warning("Session log write failed: %s", e)


# ─── Session-Hooks ──────────────────────────────────────────────────────────
#
# Hermes feuert ``on_session_end`` am Ende JEDES Turns (agent/turn_finalizer.py,
# mit turn_id/completed/failed; hermes_cli/lifecycle.py: „per-turn and stays
# observer-only"). Der echte Sitzungsrand heisst ``on_session_finalize``.
# Bis 0.5.40 lag hier der komplette Cleanup (Plan-Write, Lock-Freigabe,
# Deregistrierung) — er lief damit pro Turn: ``plan_lock`` war wirkungslos,
# jeder Turn schrieb die Plan-Datei neu (Bughunt 2026-11-22, P1).


def on_session_end(**kwargs: Any) -> None:
    """Per-Turn-Aufraeumen — absichtlich folgenlos fuer Plaene und Locks.

    Hier darf KEIN per-Session-Zustand geloescht werden: der Hook feuert am Ende
    jedes Turns, nicht am Sitzungsrand. ``_nudge_turns`` wurde so jeden Turn
    geleert, der "Kein aktiver Plan"-Nudge feuerte nie (Bughunt R14, P2);
    ``_recovered_sessions`` liess die Banner-Recovery jeden Turn neu laufen.
    Das echte Aufraeumen macht ``on_session_finalize``.
    """
    return


def on_session_finalize(**kwargs: Any) -> None:
    """Echte Session-Grenze: Plan-Stand sichern, Locks frei, Session abmelden.

    Die Identitaet kommt aus dem Hook-Payload; ``plan_core.get_session_id()``
    ist nur der Fallback. Umgekehrt (wie bis 0.5.40) gibt ein Gateway-Prozess
    mit mehreren Sessions die Locks der falschen Session frei.
    """
    try:
        session_id = str(kwargs.get("session_id") or "") or plan_core.get_session_id()
        # R18-B4: welcher Plan gehoert DIESER Session? Der Prozess-Slot (_hook_active_plan)
        # zeigt im Gateway auf den zuletzt geladenen Plan — oft den einer anderen Session.
        own_pid = ""
        if session_id:
            try:
                own_pid = str((coord_state.get_session(session_id) or {}).get("plan_id") or "")
            except Exception:  # noqa: BLE001 — Koordinations-State ist optional
                own_pid = ""
        if session_id:
            _recovered_sessions.discard(session_id)
            _nudge_turns.pop(session_id, None)
            _NUDGE_SESSIONS.discard(session_id)
            # Drift-Dedupe je Session sonst monoton (R15-A5)
            _drift_reported.pop(session_id, None)
            # Session-Maps: bis 0.5.57 blieben Snapshot, TTS-Wasserzeichen,
            # Epilog-Merker und Hook-Cache pro Session im Prozess haengen
            # (Bughunt R15-A10). Plan-scoped Keys nur fuer den EIGENEN Plan
            # (R18-B4): sonst raeumt B die Watermarks von A weg.
            plan_id_drop = own_pid
            # R18-A9: Watermarks VOR dem Drop persistieren — _drop_session_maps
            # loeschte die pending-Maps ungeschrieben, die naechste Session
            # zeigte dieselben TTS-Events erneut.
            try:
                _commit_tts_state()
            except Exception:  # noqa: BLE001 — Finalize darf nie scheitern
                logger.debug("on_session_finalize: tts commit failed", exc_info=True)
            _drop_session_maps(session_id, plan_id_drop)
            # Session-Slot freigeben — ohne das wuchs STATE._slots monoton
            # (Bughunt R14, P3: 120 Sessions ≈ 0,5 MB, nie zurueck).
            try:
                from .tools.state import STATE as _STATE

                _STATE.drop_scope(session_id)
            except Exception:
                logger.debug("on_session_finalize: slot drop failed", exc_info=True)
        # 1. Persist current plan state — best-effort: ein Save-Fehler
        # (PlanConflictError/PlanGoneError/OSError) darf Lock-Freigabe,
        # Unregister und Hygiene NICHT abbrechen (R17-C4).
        try:
            plan = _hook_active_plan()
            if plan and session_id and str(plan.get("plan_id") or "") != own_pid:
                # R18-B4: der geladene Plan gehoert einer anderen Session — deren
                # Datei bekommt kein _last_session_end von dieser Session.
                plan = None
            if plan:
                plan["_last_session_end"] = (
                    __import__("datetime")
                    .datetime.now(__import__("zoneinfo").ZoneInfo("UTC"))
                    .isoformat()
                )
                plan_core._save_plan(plan)
                logger.info("Plan '%s' state persisted at session end", plan.get("plan_id"))
        except Exception:
            logger.warning(
                "on_session_finalize: plan save failed (non-blocking)", exc_info=True
            )

        # 2. Release all locks held by this session
        try:
            if session_id:
                released = coord_state.release_all_locks(session_id)
                if released:
                    logger.info("Released %d lock(s) at session end", released)
        except Exception:
            logger.debug('on_session_finalize: lock release failed', exc_info=True)

        # 3. Unregister session
        try:
            if session_id:
                coord_state.unregister_session(session_id)
                logger.info("Session '%s' unregistered at session end", session_id[:20])
        except Exception:
            logger.debug('on_session_finalize: unregister failed', exc_info=True)

        # 4. Finalize session log
        try:
            log_dir = plan_core.PLANS_DIR / ".session-logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / "tool-calls.log"
            iso = __import__("datetime").datetime.now(
                __import__("zoneinfo").ZoneInfo("UTC")
            ).isoformat()
            with open(log_file, "a") as f:
                f.write(f"[{iso}] SESSION_END\n")
        except Exception:
            logger.debug('on_session_finalize: log finalize failed', exc_info=True)

        # 5. Vergleichsstand fuer plan_diff (0.6.15, best effort — wirft nie)
        try:
            from .tools.mini_ops import write_diff_snapshot

            write_diff_snapshot()
        except Exception:
            logger.debug("on_session_finalize: diff snapshot failed", exc_info=True)

        # 6. Hygiene am echten Sitzungsrand (0.8.11): alte .bak-Waisen (TTL) und
        # tts-Wasserzeichen nicht mehr existierender Plaene aufraeumen. Bewusst
        # hier statt in on_session_end (das feuert pro Turn, siehe oben).
        try:
            from .tools.base import prune_plan_backups

            prune_plan_backups()
        except Exception:
            logger.debug("on_session_finalize: bak prune failed", exc_info=True)
        try:
            from .tools import tts_queue as _tts

            _tts.gc()
        except Exception:
            logger.debug("on_session_finalize: tts gc failed", exc_info=True)

    except Exception as e:
        logger.warning("on_session_finalize failed (non-blocking): %s", e)


# ─── Stage-Gate-Hooks (p2e: in plan_hooks integriert) ──────────────────────────


def _stage_hook(name: str, **kwargs: Any) -> Any:
    """Delegiert an den uebernommenen plan_stage-Hook (nie werfen)."""
    try:
        from .plan_stage import hooks as stage_hooks

        return getattr(stage_hooks, name)(**kwargs)
    except Exception:
        return None


def on_pre_llm_call(**kwargs: Any) -> Optional[str]:
    """plan_follow-Banner und Stage-Banner kombinieren (R19-C4).

    Frueher brach ``if out:`` ab, sobald der planlose Intent-Hint (truthy String)
    zurueckkam — das [STAGE i/n]-Banner manueller States verschwand dann. Jetzt
    werden beide Teile aneinandergehaengt (plan_follow zuerst, Stage danach).
    """
    out = _on_pre_llm_call_impl(**kwargs)
    stage = _stage_hook("on_pre_llm_call", **kwargs)
    parts: list[str] = []
    if isinstance(out, str) and out.strip():
        parts.append(out)
    if isinstance(stage, str) and stage.strip():
        parts.append(stage)
    if not parts:
        return out if isinstance(out, str) else None
    return "\n".join(parts)


def on_post_tool_call(**kwargs: Any) -> None:
    """plan_follow-Observer + Stage-Gate-Stale-Markierung (ein Hook-Handler)."""
    _on_post_tool_call_impl(**kwargs)
    _stage_hook("on_post_tool_call", **kwargs)


def on_pre_verify(**kwargs: Any) -> Any:
    """Stage-Gate-Nudge vor Verify-Laeufen (aus plan_stage/hooks)."""
    return _stage_hook("on_pre_verify", **kwargs)


def on_subagent_stop(**kwargs: Any) -> Any:
    """REVIEW.md aus Subagent-Antwort einsammeln (Nonce-Pfad, aus plan_stage/hooks)."""
    return _stage_hook("on_subagent_stop", **kwargs)
