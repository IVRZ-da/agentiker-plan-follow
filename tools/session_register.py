"""session_register.py — welcher Plan gehoert welcher Session, ueber Prozessgrenzen.

Warum es das gibt: ``STATE.active_plan`` ist pro Session getrennt (R15-Welle 3), aber nur
im Prozess. Nach einem Plugin-Reload oder Gateway-Neustart ist der Slot leer, und die
Recovery greift zu ``plans_index.json`` bzw. dem neuesten fts5-Spiegel — beide sind global.
Schreibt eine parallele Session zuletzt, liefert der Spiegel ihren Plan; der Besitz-Check
verwirft ihn, und die eigene Session meldet „No active plan", obwohl ihr Plan offen ist
(gemessen 2026-12-12: die Deploys einer parallelen Session luden das Modul neu, danach sah
diese Session einen fremden Spiegelsatz).

Deshalb merkt sich jede Session ihren Plan in einer eigenen Datei unter
``SHARED_DIR/session_plans/<sha256(session)>.json``. Die Aufloesung ist damit exakt und
braucht weder Index noch Fremdbesitz-Pruefung: die Datei ist per Definition meine.
Der Dateiname ist der Hash — wer in die Datei schreibt, muss die Session im Inhalt
mitfuehren, sonst koennte eine recycelte Session-ID einen fremden Plan liefern.

Kein Session-Kontext (``scope_key() == ""``, z.B. CLI-Skript oder Subprozess) heisst:
kein Register — dort bleibt alles beim alten Verhalten.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .paths import assert_writable
from .session_scope import scope_key

logger = logging.getLogger("plan_follow")

#: Unterordner von SHARED_DIR.
_REGISTER_SUBDIR = "session_plans"

#: Eintraege, die aelter sind, werden beim naechsten Schreiben entfernt. Die Bindung einer
#: Session-ID an einen Plan soll nicht ewig gelten (Session-IDs werden wiederverwendet).
MAX_ALTER_SEKUNDEN = 14 * 24 * 3600

#: Aufraeumen hoechstens einmal pro Prozess und Stunde — ein Schreibvorgang soll nicht jedes
#: Mal das Verzeichnis auflisten.
_PRUENE_NACH_SEKUNDEN = 3600
_letzte_pruenung = 0.0


def _shared_dir() -> Path:
    """SHARED_DIR zur Laufzeit lesen: Tests biegen ``coord_state.SHARED_DIR`` um."""
    from .. import coord_state  # lazy — vermeidet einen Zirkelimport beim Laden

    return Path(coord_state.SHARED_DIR)


def register_dir() -> Path:
    """Verzeichnis der Session-Register."""
    return _shared_dir() / _REGISTER_SUBDIR


def _datei(session: str) -> Optional[Path]:
    """Registerdatei einer Session, oder None ohne Session-Kontext."""
    session = (session or "").strip()
    if not session:
        return None
    kennung = hashlib.sha256(session.encode("utf-8")).hexdigest()[:32]
    return register_dir() / f"{kennung}.json"


def _jetzt() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def remember_plan(plan_id: str, session: Optional[str] = None) -> bool:
    """Plan der Session merken. Best effort — wirft nie, blockiert nie einen Tool-Aufruf."""
    ziel = _datei(session if session is not None else scope_key())
    if ziel is None or not plan_id:
        return False
    try:
        assert_writable(ziel)
        # 0700 nur fuer neue Verzeichnisse; bestehende behalten ihren Mode.
        ziel.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        inhalt = json.dumps(
            {"session": session if session is not None else scope_key(), "plan_id": str(plan_id),
             "updated": _jetzt()},
            ensure_ascii=False,
        )
        # Atomar ersetzen mit EINDEUTIGEM tmp-Namen: ein fester Name
        # (``with_suffix(".tmp")``) liess parallele Schreiber derselben Session
        # zu ~40 % mit Errno 2 scheitern (Bughunt R16-A4). mkstemp legt die
        # Datei mit 0600 an — die Session-ID steht im Klartext, der Rest von
        # SHARED_DIR ist ebenfalls 0600 (Bughunt R16-A6).
        fd, tmp_name = tempfile.mkstemp(
            dir=str(ziel.parent), prefix=f".{ziel.stem}.", suffix=".tmp"
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(inhalt)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, ziel)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        _prune()
        return True
    except Exception as exc:  # noqa: BLE001 — Register ist Komfort, nicht kritisch
        logger.debug("session register write failed (non-fatal): %s", exc)
        return False


def recall_plan(session: Optional[str] = None) -> Optional[str]:
    """Zuletzt gemerkter Plan dieser Session, oder None.

    Der Inhalt muss zur Session passen: der Dateiname ist nur ein Hash, und eine
    wiederverwendete Session-ID (Gateway-DM-Slot) darf keinen fremden Plan liefern.
    """
    sid = (session if session is not None else scope_key() or "").strip()
    ziel = _datei(sid)
    if ziel is None:
        return None
    try:
        daten = json.loads(ziel.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(daten, dict) or daten.get("session") != sid:
        return None
    if _zu_alt(ziel):
        return None
    plan_id = str(daten.get("plan_id") or "").strip()
    return plan_id or None


def forget_plan(session: Optional[str] = None) -> None:
    """Registereintrag dieser Session loeschen (z.B. wenn der Plan abgebrochen wurde)."""
    ziel = _datei(session if session is not None else scope_key())
    if ziel is None:
        return
    try:
        ziel.unlink(missing_ok=True)
    except OSError as exc:
        logger.debug("session register delete failed (non-fatal): %s", exc)


def _zu_alt(ziel: Path) -> bool:
    try:
        return time.time() - ziel.stat().st_mtime > MAX_ALTER_SEKUNDEN
    except OSError:
        return True


def _prune(jetzt: Optional[float] = None) -> int:
    """Alte Registereintraege loeschen. Gibt die Anzahl der geloeschten Dateien zurueck."""
    global _letzte_pruenung
    jetzt = time.time() if jetzt is None else jetzt
    if jetzt - _letzte_pruenung < _PRUENE_NACH_SEKUNDEN:
        return 0
    _letzte_pruenung = jetzt
    entfernt = 0
    try:
        # *.tmp mit aufraeumen: ein abgebrochener Schreibvorgang (alter fester
        # tmp-Name) hinterliess Reste, die kein glob("*.json") erfasst (R16-A4).
        for muster in ("*.json", "*.tmp", ".*.tmp"):
            for eintrag in register_dir().glob(muster):
                try:
                    if jetzt - eintrag.stat().st_mtime > MAX_ALTER_SEKUNDEN:
                        eintrag.unlink(missing_ok=True)
                        entfernt += 1
                except OSError:
                    continue
    except OSError:
        return entfernt
    return entfernt


__all__ = [
    "MAX_ALTER_SEKUNDEN",
    "forget_plan",
    "recall_plan",
    "register_dir",
    "remember_plan",
]
