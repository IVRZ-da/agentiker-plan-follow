"""tts_queue.py — TTS-Events ausserhalb der Plan-Datei.

Bis v0.5.32 lagen die TTS-Marker als ``plan["tts_flags"]`` in der Plan-Datei.
Der Banner hat sie beim Anzeigen entfernt und die Datei zurueckgeschrieben
(``_build_tts_banner`` → ``_save_plan``). Damit war ein Anzeige-Pfad ein
Schreibpfad: ein veralteter In-Memory-Stand konnte den neueren Disk-Stand
ueberschreiben.

v0.5.33 trennt Produzent und Konsument:

* Produzent (``enqueue``) laeuft in ``create_plan``/``complete_task`` und schreibt
  append-only in ``~/.hermes/shared/tts_queue.json`` (eigene Datei, eigener Lock,
  atomar via tempfile + os.replace).
* Konsument (``read_events``) ist **rein lesend**. Der Renderpfad darf nichts
  schreiben; den water mark setzt der Observer-Hook ``post_tool_call``
  (``commit_watermark``).

Struktur der Datei::

    {
      "seq": 7,                         # letzte vergebene Sequenz
      "events": [{"seq": 7, "kind": "task_completed", ...}],
      "last_seq": 7,                    # bis hierher wurde angesagt
      "emitted": {"epilogue:p1:s1": true}
    }
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from .paths import assert_writable

try:  # pragma: no cover - nur auf POSIX
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

QUEUE_FILENAME = "tts_queue.json"
LOCK_FILENAME = "tts_queue.lock"
MAX_EVENTS = 200


def _shared_dir() -> Path:
    # Lazy import: coord_state haelt SHARED_DIR mutierbar (Tests set_shared_dir)
    from .. import coord_state

    return Path(coord_state.SHARED_DIR)


def queue_path() -> Path:
    return _shared_dir() / QUEUE_FILENAME


def lock_path() -> Path:
    return _shared_dir() / LOCK_FILENAME


@contextmanager
def _locked():
    """Sidecar-Lock: die Lock-Datei wird nie ersetzt (kein os.replace)."""
    shared = _shared_dir()
    shared.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path(), "a+")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _empty_state() -> dict:
    return {"seq": 0, "events": [], "last_seq": {}, "emitted": {}}


def _normalize_watermarks(value) -> dict:
    """``last_seq`` als Pro-Plan-Map.

    Altformat war eine einzelne Zahl — ein Watermark fuer ALLE Plaene. Sie wird
    bewusst NICHT uebernommen: sie sagt nur „irgendwann wurde bis seq N
    angesagt" und wuerde nach dem Upgrade jedem neuen Plan die Ansage
    blockieren. Folge: die in der Datei stehenden Events (max. 200, real 0-2)
    werden einmalig erneut angesagt (Bughunt 2026-11-22, P2/F8).
    """
    if isinstance(value, dict):
        out: dict[str, int] = {}
        for k, v in value.items():
            try:
                out[str(k)] = int(v or 0)
            except (TypeError, ValueError):
                continue
        return out
    return {}


def _watermark_for(state: dict, plan_id: str) -> int:
    marks = state.get("last_seq") or {}
    if not isinstance(marks, dict):
        marks = _normalize_watermarks(marks)
    try:
        return int(marks.get(plan_id, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _read_unlocked() -> dict:
    """Queue lesen. Kaputte/fehlende Datei = leere Queue (nie werfen)."""
    path = queue_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return _empty_state()
    except OSError:
        return _empty_state()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return _empty_state()
    if not isinstance(data, dict):
        return _empty_state()
    state = _empty_state()
    # Feld-Coercion einzeln absichern: der Docstring verspricht "nie werfen",
    # aber {"seq": "abc"} oder {"emitted": ["a"]} liessen read_state/enqueue mit
    # ValueError platzen — und weil der Schreibpfad die Datei nur via os.replace
    # ersetzt, heilte sich der Zustand nicht (Bughunt 2026-12-02, R13-30).
    try:
        seq = int(data.get("seq") or 0)
    except (TypeError, ValueError):
        seq = 0
    emitted_raw = data.get("emitted")
    events_raw = data.get("events")
    state.update(
        seq=seq,
        last_seq=_normalize_watermarks(data.get("last_seq")),
        events=[e for e in events_raw if isinstance(e, dict)] if isinstance(events_raw, list) else [],
        emitted={str(k): bool(v) for k, v in emitted_raw.items()} if isinstance(emitted_raw, dict) else {},
    )
    return state


def _write_unlocked(state: dict) -> None:
    path = queue_path()
    assert_writable(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tts_queue.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def enqueue(
    kind: str,
    plan_id: str,
    task_id: str = "",
    name: str = "",
    message: str = "",
    session_id: str = "",
) -> int:
    """Event anhaengen. Returns die vergebene Sequenznummer."""
    with _locked():
        state = _read_unlocked()
        state["seq"] += 1
        seq = state["seq"]
        state["events"].append(
            {
                "seq": seq,
                "kind": kind,
                "plan_id": plan_id,
                "task_id": task_id,
                "name": name,
                "message": message,
                "session_id": session_id,
                "ts": time.time(),
            }
        )
        if len(state["events"]) > MAX_EVENTS:
            state["events"] = state["events"][-MAX_EVENTS:]
        _write_unlocked(state)
    return seq


def read_state() -> dict:
    """Rein lesender Snapshot (kein Write, kein Lock noetig)."""
    return _read_unlocked()


def _coerce_seq(value) -> int:
    """seq robust lesen — Altdateien speichern Strings, int() darf nicht werfen."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def read_events(plan_id: str, session_id: str = "", since_seq: int = 0) -> list[dict]:
    """Events fuer diesen Plan seit ``since_seq`` — rein lesend."""
    state = _read_unlocked()
    floor = max(since_seq, _watermark_for(state, plan_id))
    result = []
    for event in state["events"]:
        # seq ist in alten Queue-Dateien ein String — int() darf hier nicht
        # werfen, sonst verschwinden alle folgenden TTS-Events still (R14, P3).
        try:
            seq_val = int(event.get("seq") or 0)
        except (TypeError, ValueError):
            seq_val = 0
        if seq_val <= floor:
            continue
        if event.get("plan_id") != plan_id:
            continue
        owner = event.get("session_id") or ""
        if owner and session_id and owner != session_id:
            continue
        result.append(event)
    return result


def commit_watermark(seq: int, plan_id: str = "") -> None:
    """Water mark setzen — ausschliesslich aus Observer-Hooks aufrufen.

    Der Watermark gilt PRO PLAN (Bughunt 2026-11-22, P2/F8): bis 0.5.42 war er
    global, und ``commit_watermark(3)`` loeschte die Events von Plan B mit, die
    eine andere Session noch nicht gehoert hatte. Ohne ``plan_id`` wird der
    globale Altbestands-Schluessel ``*`` gesetzt (Kompatibilitaet).
    """
    if seq <= 0:
        return
    key = plan_id or "*"
    with _locked():
        state = _read_unlocked()
        marks = state["last_seq"]
        if seq > _coerce_seq(marks.get(key, 0)):
            marks[key] = seq
            state["last_seq"] = marks
            # Angesagte Events duerfen weg (die Datei bleibt klein) — aber nur
            # die des eigenen Plans. Ein Watermark ohne plan_id (`*`) laesst
            # fremde Events stehen.
            state["events"] = [
                e for e in state["events"]
                if not (_coerce_seq(e.get("seq")) <= seq and e.get("plan_id") == plan_id)
            ]
            _write_unlocked(state)


def epilogue_key(plan_id: str, session_id: str) -> str:
    return f"epilogue:{plan_id}:{session_id or '-'}"


def is_emitted(key: str) -> bool:
    return bool(_read_unlocked()["emitted"].get(key))


def mark_emitted(key: str) -> None:
    with _locked():
        state = _read_unlocked()
        state["emitted"][key] = True
        # Nur die letzten 200 Merker behalten
        if len(state["emitted"]) > 200:
            keep = list(state["emitted"])[-200:]
            state["emitted"] = {k: state["emitted"][k] for k in keep}
        _write_unlocked(state)


def reset() -> None:
    """Queue leeren (Tests/Wartung)."""
    with _locked():
        _write_unlocked(_empty_state())


EVENT_TTL_DAYS = 14


def gc(
    max_age_days: int = EVENT_TTL_DAYS,
    plans_dir=None,
    now: Optional[float] = None,
) -> dict:
    """Aufraeumen: Watermarks/Merker fuer nicht mehr existierende Plaene + Event-TTL.

    Befund 23.12.: 200 Events, 182 last_seq-Keys, 200 emitted-Keys / 123 KB; Keys
    wuchsen mit jedem Plan, ohne dass je etwas entfernt wurde. Plaene gelten als
    existent, wenn ``<plan_id>.json`` im Plaene-Verzeichnis oder in ``archived/``
    liegt (Plan-Datei bleibt Wahrheit, siehe Modul-Docstring).
    """
    from .base import resolve_plans_dir
    from .resolver import resolve_archive_dir

    gelesen_dir = Path(plans_dir) if plans_dir is not None else None
    base = gelesen_dir if gelesen_dir is not None else Path(resolve_plans_dir())
    archive = (gelesen_dir / "archived") if gelesen_dir is not None else Path(resolve_archive_dir())

    def _plan_exists(pid: str) -> bool:
        if not pid or pid == "*":
            return True
        for cand in (base / f"{pid}.json", archive / f"{pid}.json"):
            try:
                if cand.is_file():
                    return True
            except OSError:
                return True
        return False

    now_ts = time.time() if now is None else now
    cutoff = now_ts - max_age_days * 86400
    with _locked():
        state = _read_unlocked()
        marks = state.get("last_seq") or {}
        new_marks = {k: v for k, v in marks.items() if _plan_exists(str(k))}
        emitted = state.get("emitted") or {}
        new_emitted: dict = {}
        for key, value in emitted.items():
            text = str(key)
            # Plan-IDs koennen ':' enthalten (Altbestand): nur das bekannte
            # "epilogue:"-Praefix abtrennen und den Session-Teil per rsplit
            # entfernen — split(':')[1] wuerde 'foo:bar' zu 'foo' verkuerzen
            # und den Merker eines existierenden Plans faelschlich loeschen.
            if text.startswith("epilogue:"):
                rest = text[len("epilogue:"):]
                pid = rest.rsplit(":", 1)[0] if ":" in rest else rest
            else:
                pid = text
            if _plan_exists(pid):
                new_emitted[key] = value
        events = []
        for event in state.get("events") or []:
            try:
                ts = float(event.get("ts") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            if ts and ts < cutoff:
                continue
            events.append(event)
        removed = {
            "watermarks": len(marks) - len(new_marks),
            "emitted": len(emitted) - len(new_emitted),
            "events": len(state.get("events") or []) - len(events),
        }
        if any(removed.values()):
            state["last_seq"] = new_marks
            state["emitted"] = new_emitted
            state["events"] = events[-MAX_EVENTS:]
            _write_unlocked(state)
        return {"status": "ok", "removed": removed}


def describe() -> Optional[str]:
    """Kurzbeschreibung fuer Diagnose (read-only)."""
    state = _read_unlocked()
    return (
        f"tts_queue: {len(state['events'])} offen, seq={state['seq']}, "
        f"last_seq={state['last_seq']}, emitted={len(state['emitted'])}"
    )
