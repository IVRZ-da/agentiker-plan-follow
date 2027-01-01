"""State-Layer: Stufen-State-Machine, atomares Schreiben, Lock, Validierung."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .paths import active_pointer, data_dir, state_path

logger = logging.getLogger(__name__)

STATE_VERSION = 1

GRADE_STAGES: dict[str, tuple[str, ...]] = {
    "S": ("implement", "verify"),
    "M": ("understand", "implement", "verify", "review"),
    "L": ("understand", "design", "implement", "verify", "review", "release"),
}
GRADES = tuple(GRADE_STAGES)
STATUSES = ("pending", "active", "done", "aborted")


class StageError(Exception):
    """Fachlicher Fehler (ungueltiger Zustand, fehlende Datei, rotes Gate ...)."""


# ─── State-Versionen + Migrationen (0.6.10) ───────────────────────────────────
# Fehlendes 'version' gilt als 1 (alle Staende vor der Einfuehrung des Feldes).
# Eine Migration ist eine reine Funktion dict -> dict, die die version erhoeht.

MigrationFn = Callable[[dict[str, Any]], dict[str, Any]]


def _migrate_v0_to_v1(state: dict[str, Any]) -> dict[str, Any]:
    """Synthetisch: v0 = vor der Versionierung; v1 stellt nur das Feld ein."""
    state["version"] = 1
    return state


MIGRATIONS: dict[int, MigrationFn] = {0: _migrate_v0_to_v1}


def state_version(state: Any) -> int:
    """Version eines States: fehlend = 1 (vor der Versionierung angelegt)."""
    if not isinstance(state, dict):
        raise StageError("State ist kein JSON-Objekt")
    value = state.get("version", 1)
    if isinstance(value, bool) or not isinstance(value, int):
        raise StageError(f"State ungueltig: version {value!r} ist keine Zahl")
    return value


def migrate_state(state: dict[str, Any]) -> dict[str, Any]:
    """Hebt einen State schrittweise auf ``STATE_VERSION`` (in place, retourniert ihn).

    Unbekannte/zu neue Versionen und fehlende Migrationsschritte sind StageError.
    """
    version = state_version(state)
    if version > STATE_VERSION:
        raise StageError(
            f"State version {version} ist neuer als unterstuetzt ({STATE_VERSION})"
        )
    while version < STATE_VERSION:
        fn = MIGRATIONS.get(version)
        if fn is None:
            raise StageError(f"keine State-Migration fuer version {version} -> {version + 1}")
        state = fn(state)
        new_version = state_version(state)
        if new_version <= version:
            raise StageError(f"Migration von version {version} erhoehte die version nicht")
        if new_version > STATE_VERSION:
            raise StageError(
                f"Migration von version {version} sprang auf {new_version} (max {STATE_VERSION})"
            )
        version = new_version
    return state


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stages_for(grade: str) -> list[str]:
    try:
        return list(GRADE_STAGES[grade])
    except KeyError as exc:
        raise StageError(
            f"Unbekannte Grade {grade!r} (erlaubt: {', '.join(GRADES)})"
        ) from exc


_HISTORY_KEYS = ("at", "by", "from", "to", "reason")


def _norm_history_entry(raw: Any) -> Any:
    if not isinstance(raw, dict):
        return raw
    return {
        "at": raw.get("at"),
        "by": raw.get("by"),
        "from": raw.get("from"),
        "to": raw.get("to") if "to" in raw else raw.get("stage"),
        "reason": raw.get("reason"),
    }


def normalize_history(state: dict) -> None:
    """Bringt History-Eintraege auf ein Schema: at, by, from, to, reason."""
    history = state.get("history")
    if isinstance(history, list):
        state["history"] = [_norm_history_entry(item) for item in history]


def add_history(
    state: dict,
    by: str,
    from_stage: str | None = None,
    to_stage: str | None = None,
    reason: str | None = None,
) -> None:
    state.setdefault("history", []).append({
        "at": now_iso(), "by": by, "from": from_stage, "to": to_stage, "reason": reason,
    })


COUNTER_KEYS = ("gates_pass", "gates_fail", "review_changes")
BACK_LIMIT = 2


def _safe_reason_bucket(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def classify_fail_reason(reason: Any, evidence: Any = None) -> str:
    """Groben Fail-Grund fuer Telemetrie ableiten (stabile kleine Gruppen)."""
    text = str(reason or "").strip().lower()
    if not text:
        return "unknown"
    if isinstance(evidence, dict) and evidence.get("high_count"):
        if "review" in text or "finding" in text or "verdict" in text:
            return "review_findings"
    if "timeout" in text:
        return "timeout"
    if "nicht startbar" in text:
        return "start_failed"
    if "kein verify-command" in text:
        return "verify_missing"
    if "verify" in text and ("exit" in text or "fehlgeschlagen" in text):
        return "verify_failed"
    if "version" in text:
        return "version"
    if "build" in text:
        return "build"
    if "nicht deklariert" in text or "ausserhalb" in text or "deklaration" in text:
        return "scope"
    if "repo" in text:
        return "repo"
    if "fehlt" in text or "nicht gefunden" in text or "existiert" in text:
        return "missing_file"
    if "finding" in text:
        return "review_findings"
    if "verdict" in text or "review" in text:
        return "review_verdict"
    if "stale" in text or "geaendert" in text:
        return "stale"
    return "other"


def record_gate_telemetry(
    state: dict,
    stage: str,
    status: str,
    reason: Any = "",
    duration_s: Any = None,
    evidence: Any = None,
) -> dict:
    """Aggregiert Gate-Lauf (Dauer + Fail-Gruppe) in state['telemetry']['gates'][stage]."""
    telemetry = state.get("telemetry")
    if not isinstance(telemetry, dict):
        telemetry = {}
        state["telemetry"] = telemetry
    gates = telemetry.get("gates")
    if not isinstance(gates, dict):
        gates = {}
        telemetry["gates"] = gates
    bucket = gates.get(stage)
    if not isinstance(bucket, dict):
        bucket = {}
        gates[stage] = bucket
    bucket["runs"] = _safe_counter(bucket.get("runs")) + 1
    if status in ("pass", "fail"):
        bucket[status] = _safe_counter(bucket.get(status)) + 1
    duration = 0.0
    if (
        isinstance(duration_s, (int, float))
        and not isinstance(duration_s, bool)
        and duration_s >= 0
    ):
        duration = float(duration_s)
    total = bucket.get("duration_s")
    total = float(total) if isinstance(total, (int, float)) and not isinstance(total, bool) else 0.0
    bucket["duration_s"] = round(max(total, 0.0) + duration, 3)
    bucket["last_duration_s"] = round(duration, 3)
    previous_max = bucket.get("duration_max_s")
    previous_max = float(previous_max) if isinstance(previous_max, (int, float)) and not isinstance(previous_max, bool) else 0.0
    bucket["duration_max_s"] = round(max(previous_max, duration), 3)
    if status == "fail":
        reasons = bucket.get("fail_reasons")
        if not isinstance(reasons, dict):
            reasons = {}
            bucket["fail_reasons"] = reasons
        group = classify_fail_reason(reason, evidence)
        reasons[group] = _safe_reason_bucket(reasons.get(group)) + 1
    return bucket


def _safe_counter(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _is_forced_gate(entry: Any) -> bool:
    evidence = entry.get("evidence") if isinstance(entry, dict) else None
    return isinstance(evidence, dict) and bool(evidence.get("forced"))


def _seed_counters(state: dict) -> dict:
    """Legacy-Bestand aus gates/review in counters ueberfuehren (vor dem ersten Inkrement)."""
    seed = {key: 0 for key in COUNTER_KEYS}
    for entry in (state.get("gates") or {}).values():
        if _is_forced_gate(entry):
            continue
        gate_status = (entry or {}).get("status") if isinstance(entry, dict) else None
        if gate_status == "pass":
            seed["gates_pass"] += 1
        elif gate_status == "fail":
            seed["gates_fail"] += 1
    review = state.get("review") or {}
    if isinstance(review, dict) and review.get("verdict") == "changes":
        seed["review_changes"] += 1
    return seed


def bump_counter(state: dict, key: str, amount: int = 1) -> None:
    """Kumulativer Zaehler fuer Ereignisse, die spaetere Gates ueberschreiben wuerden."""
    if key not in COUNTER_KEYS:
        raise StageError(f"unbekannter Counter {key!r}")
    raw_counters = state.get("counters")
    data = raw_counters
    if not isinstance(data, dict) or not any(k in data for k in COUNTER_KEYS):
        seeded = _seed_counters(state)
        data = {**raw_counters, **seeded} if isinstance(raw_counters, dict) else seeded
        state["counters"] = data
    data[key] = _safe_counter(data.get(key)) + int(amount)


def validate_ids(plan_id: str | None = None, task_id: str | None = None) -> None:
    """Verhindert Pfad-Ausbruch ueber task_id/plan_id (nur einfache Pfad-Komponenten)."""
    for label, value in (("task_id", task_id), ("plan_id", plan_id)):
        if value is None or value == "":
            continue
        text = str(value)
        if not text.strip() or text in (".", "..") or any(ch in text for ch in ("/", "\\", "\x00")):
            raise StageError(f"ungueltige {label}: {text!r}")


def str_list(value: Any) -> list[str]:
    """String/Iterable -> bereinigte Liste von Strings (Bruecken-Helfer)."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []


def read_state_file(path: Path) -> dict[str, Any] | None:
    """Liest einen State (mit Migration), ohne zu validieren; None wenn keine Datei."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StageError(f"Stage-State nicht lesbar ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise StageError(f"Stage-State ungueltig ({path}): kein JSON-Objekt")
    try:
        return migrate_state(data)
    except StageError as exc:
        raise StageError(f"Stage-State ungueltig ({path}): {exc}") from exc


def mutate_state_file(
    path: Path, mutate, *, guard=None, sync_active: bool = True
) -> dict[str, Any] | None:
    """Locked Read-Mutate-Write eines vorhandenen States; None wenn keine Datei existiert."""
    if guard is not None:
        guard(path)
    if not path.exists():
        return None
    with _locked(path):
        # R17-A9: v0-Dateien zuerst via _persist_migrated mit .bak.v<N> sichern.
        # read_state_file migriert nur in-memory; _write_unlocked unten haette
        # die Altdatei ohne Backup ueberschrieben.
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise StageError(f"Stage-State nicht lesbar ({path}): {exc}") from exc
        if not isinstance(data, dict):
            raise StageError(f"Stage-State ungueltig ({path}): kein JSON-Objekt")
        version_before = state_version(data)
        try:
            state = migrate_state(data)
        except StageError as exc:
            raise StageError(f"Stage-State ungueltig ({path}): {exc}") from exc
        if version_before != STATE_VERSION:
            state, gesichert = _persist_migrated(path, raw, state, version_before)
            if not gesichert:
                # R18-A7: nicht still den unmutierten State liefern — Aufrufer
                # (sync_stage_state) hielt das fuer Erfolg und verlor die Mutation.
                raise StageError(
                    "State-Migration konnte nicht gesichert werden (Backup-/Schreibfehler) "
                    "— Mutation abgebrochen, Altdatei unveraendert"
                )
        if not isinstance(state, dict):
            return state
        candidate = {**state}
        candidate["history"] = list(state.get("history") or [])
        try:
            changed = bool(mutate(candidate))
        except Exception as exc:  # noqa: BLE001 — Lifecycle-Mutation darf den Aufrufer nicht kippen
            logger.warning("stage_bridge: Lifecycle-Mutation %r: %s", path.parent.name, exc)
            return state
        if not changed:
            return state
        candidate["updated_at"] = now_iso()
        try:
            validate_state(candidate)
            _write_unlocked(candidate, path)
        except StageError as exc:
            logger.warning("stage_bridge: Lifecycle-Update verworfen (%s): %s", path.parent.name, exc)
            return state
        if sync_active:
            try:
                _sync_active(candidate)
            except Exception:  # noqa: BLE001 — Pointer ist Komfort, nie blockierend
                logger.debug("stage_bridge: active.json nicht synchronisiert", exc_info=True)
        return candidate


def create_state(
    task_id: str,
    *,
    plan_id: str | None = None,
    grade: str = "M",
    goal: str = "",
    files: list[str] | None = None,
    globs: list[str] | None = None,
    verify: str = "",
    repo: str = "",
    status: str = "active",
    base_head: str | None = None,
) -> dict:
    if not isinstance(task_id, str) or not task_id.strip():
        raise StageError("task_id fehlt")
    validate_ids(plan_id, task_id.strip())
    stages = stages_for(grade)
    ts = now_iso()
    state: dict[str, Any] = {
        "version": STATE_VERSION,
        "task_id": task_id.strip(),
        "plan_id": plan_id or None,
        "grade": grade,
        "stages": stages,
        "stage": stages[0],
        "status": status,
        "goal": goal or "",
        "files": list(files or []),
        "globs": list(globs or []),
        "verify": verify or "",
        "repo": repo or "",
        "base_head": base_head,
        "gates": {},
        "gate_fingerprint": None,
        "stale": False,
        "stale_reason": None,
        "reviews": [],
        "history": [{"at": ts, "by": "start", "from": None, "to": stages[0], "reason": None}],
        "created_at": ts,
        "updated_at": ts,
    }
    validate_state(state)
    return state


def validate_state(state: Any) -> None:
    """Wirft StageError mit klarer Meldung — nie eine rohe KeyError/TypeError."""
    if not isinstance(state, dict):
        raise StageError("State ist kein JSON-Objekt")
    required = (
        "task_id", "grade", "stages", "stage", "status", "files", "globs",
        "gates", "history",
    )
    missing = [key for key in required if key not in state]
    if missing:
        raise StageError(f"State ungueltig: Feld(er) fehlen: {', '.join(missing)}")
    version = state_version(state)
    if version != STATE_VERSION:
        raise StageError(
            f"State ungueltig: version {version} (erwartet {STATE_VERSION})"
        )
    validate_ids(state.get("plan_id") or None, state.get("task_id"))
    # R18-A3: Typ zuerst pruefen — `grade: []` (JSON-Liste) ist unhashbar und warf
    # beim Mengen-Test eine rohe TypeError statt StageError (Docstring oben).
    grade = state.get("grade")
    if not isinstance(grade, str) or grade not in GRADE_STAGES:
        raise StageError(f"State ungueltig: grade {grade!r}")
    status = state.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        raise StageError(f"State ungueltig: status {status!r}")
    if not isinstance(state.get("stage"), str):
        raise StageError(f"State ungueltig: stage {state.get('stage')!r}")
    if not isinstance(state["stages"], list):
        raise StageError("State ungueltig: stages ist keine Liste")
    counters = state.get("counters")
    if counters is not None:
        if not isinstance(counters, dict):
            raise StageError("State ungueltig: counters ist kein Objekt")
        for key in COUNTER_KEYS:
            if key not in counters:
                continue
            value = counters[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise StageError(f"State ungueltig: Counter {key!r} ist keine nichtnegative Zahl")
    telemetry = state.get("telemetry")
    if telemetry is not None:
        if not isinstance(telemetry, dict):
            raise StageError("State ungueltig: telemetry ist kein Objekt")
        tgates = telemetry.get("gates")
        if tgates is not None:
            if not isinstance(tgates, dict):
                raise StageError("State ungueltig: telemetry.gates ist kein Objekt")
            for name, bucket in tgates.items():
                if not isinstance(bucket, dict):
                    raise StageError(f"State ungueltig: telemetry.gates.{name} ist kein Objekt")
    if list(state["stages"]) != stages_for(state["grade"]):
        raise StageError("State ungueltig: stages passt nicht zur grade")
    if state["stage"] not in state["stages"] and state["status"] == "active":
        raise StageError(f"State ungueltig: stage {state['stage']!r} nicht in stages")
    if not isinstance(state["files"], list) or not isinstance(state["globs"], list):
        raise StageError("State ungueltig: files/globs muessen Listen sein")
    if state.get("base_head") is not None and not isinstance(state["base_head"], str):
        raise StageError("State ungueltig: base_head muss String oder null sein")
    if not isinstance(state["gates"], dict):
        raise StageError("State ungueltig: gates ist kein Objekt")
    if not isinstance(state["history"], list):
        raise StageError("State ungueltig: history ist keine Liste")


@contextmanager
def _locked(path: Path):
    """Exklusiver Task-Lock.

    flock haengt an der open-file-description und ist im selben Prozess NICHT
    reentrant: ein verschachtelter _locked-Aufruf (update_state -> load_state ->
    Migrations-Write) wuerde sich selbst blockieren (Review p5, high). Darum haelt
    der aeussere Aufruf den Lock, innere Aufrufe im selben Thread sind no-op.
    """
    held = getattr(_LOCK_STATE, "paths", None)
    if held is None:
        held = set()
        _LOCK_STATE.paths = held
    key = str(path.parent / ".lock")
    if key in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".lock").open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _tmp_suffix() -> str:
    return f"{os.getpid()}.{threading.get_ident()}.{time.monotonic_ns()}"


_LOCK_STATE = threading.local()


def _write_unlocked(state: dict, path: Path | None = None) -> Path:
    """Atomarer Write im bereits gehaltenen Task-Lock."""
    normalize_history(state)
    state["updated_at"] = now_iso()
    if path is None:
        path = state_path(state.get("plan_id"), state["task_id"])
    tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def save_state(state: dict, expect_absent: bool = False) -> Path:
    validate_state(state)
    path = state_path(state.get("plan_id"), state["task_id"])
    with _locked(path):
        # R17-A7: Existenzpruefung unter dem Task-Lock — das check-then-act im
        # Aufrufer (op=start) liess zwei parallele Starts beide durch.
        if expect_absent and path.exists():
            raise StageError(
                f"State existiert bereits fuer {state['task_id']!r} — stage op=status/abort"
            )
        _write_unlocked(state)
    _sync_active(state)
    return path


def update_state(plan_id: str | None, task_id: str, mutate):
    """RMW unter dem Task-Lock: load -> mutate(state) -> validate -> atomar schreiben.

    `mutate(state)` darf den State veraendern und einen Rueckgabewert liefern.
    """
    validate_ids(plan_id, task_id)
    path = state_path(plan_id, task_id)
    with _locked(path):
        state, gesichert = _load_state_internal(plan_id, task_id)
        if not gesichert:
            raise StageError(
                "State-Migration konnte nicht gesichert werden (Backup-/Schreibfehler) "
                "— Update abgebrochen, Altdatei unveraendert"
            )
        result = mutate(state)
        if result is False:          # Sentinel: nichts zu aendern, kein Write
            return result
        validate_state(state)
        _write_unlocked(state)
    _sync_active(state)
    return result


GRADE_ORDER = {"S": 0, "M": 1, "L": 2}


def _clean_update_list(values) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        text = str(raw).strip()
        if text and text not in out:
            out.append(text)
    return out


def _invalidate_gates_from_verify(state: dict) -> bool:
    """R19-C2: Gates ab Stufe 'verify' verwerfen; spaetere Stufe auf 'verify' zuruecksetzen.

    Ein geaendertes verify-Kommando entwertet nicht nur das verify-Gate: alle Gates
    ab 'verify' (verify, review, release) beruhten auf dem alten Befehl. Steht der
    State hinter 'verify', muss er zurueck, sonst setzt advance(done) ohne verify.
    R19-C1: stale wird nur zurueckgesetzt, wenn sie zum verworfenen verify-Gate
    gehoert (State steht auf 'verify'); Datei-Staleness spaeterer Stufen bleibt.
    Liefert True, wenn die Stufe zurueckgesetzt wurde.
    """
    raw_stages = state.get("stages")
    stages = [str(s) for s in raw_stages] if isinstance(raw_stages, list) else []
    v_idx = stages.index("verify") if "verify" in stages else None
    drop = set(stages[v_idx:]) if v_idx is not None else {"verify", "review", "release"}
    drop.add("verify")
    gates = state.get("gates")
    if isinstance(gates, dict):
        for name in list(gates):
            if name in drop:
                gates.pop(name, None)
    state["gate_fingerprint"] = None
    stage = str(state.get("stage") or "")
    rewound = False
    if v_idx is not None and stage in drop and stage != "verify":
        state["stage"] = "verify"
        rewound = True
    if stage == "verify":
        state["stale"] = False
        state["stale_reason"] = None
    return rewound


def apply_update(
    state: dict,
    *,
    files: list | None = None,
    globs: list | None = None,
    verify: str | None = None,
    goal: str | None = None,
    grade: str | None = None,
    opt_out: bool = False,
    by: str = "update",
) -> dict:
    """Monotone State-Erweiterung ("nur hoch") fuer `stage op=update` und plan_update-Sync.

    - files/globs: Union, nur ergaenzen (nie entfernen)
    - verify: leer -> setzen; by="sync" (plan_update) uebernimmt eine geaenderte
      (auch geleerte) task.verify und verwirft alle Gates ab 'verify' (R19-C2/C3),
      setzt eine spaetere Stufe auf 'verify' zurueck und erhaelt Datei-Staleness
      (R19-C1); by="update" bleibt monoton (expliziter Aufruf ueberschreibt keinen
      gesetzten Befehl)
    - grade: nur hochstufen S<M<L; `stages` wird neu gesetzt, `stage` bleibt
    - opt_out: pending/active -> aborted (Stage-Blockade weg); done/aborted unveraendert
    - done/aborted: normale Updates eingefroren
    Mutiert state in place und haengt bei Aenderung einen History-Eintrag an.
    Rueckgabe: {"changed": bool, "applied": [str], "ignored": [str]}.
    """
    applied: list[str] = []
    ignored: list[str] = []
    status = state.get("status")
    if opt_out:
        if status in ("pending", "active"):
            state["status"] = "aborted"
            add_history(
                state, by="opt_out", from_stage=None, to_stage=state.get("stage"),
                reason=f"opt-out ({by}) — Task nicht mehr Stage-pflichtig",
            )
            return {"changed": True, "applied": ["opt_out"], "ignored": ignored}
        return {"changed": False, "applied": applied, "ignored": [f"opt_out (status {status})"]}
    if status in ("done", "aborted"):
        return {
            "changed": False, "applied": applied,
            "ignored": [f"status {status} — State eingefroren"],
        }
    if files is not None:
        merged = _clean_update_list(state.get("files"))
        added = [entry for entry in _clean_update_list(files) if entry not in merged]
        if added:
            state["files"] = [*merged, *added]
            applied.append("files:+" + ",".join(added))
    if globs is not None:
        merged = _clean_update_list(state.get("globs"))
        added = [entry for entry in _clean_update_list(globs) if entry not in merged]
        if added:
            state["globs"] = [*merged, *added]
            applied.append("globs:+" + ",".join(added))
    if verify is not None:
        val = str(verify).strip()
        cur = str(state.get("verify") or "").strip()
        if val and not cur:
            state["verify"] = val
            applied.append("verify gesetzt")
        elif by == "sync" and val != cur:
            # 0.8.26/0.8.27 (R19-C2/C3): plan_update hat task.verify geaendert (auch
            # geleert) — der Stage-State folgt dem Plan; alle Gates ab 'verify' werden
            # verworfen, eine spaetere Stufe zurueckgesetzt. R19-C1: Datei-Staleness
            # spaeterer Stufen bleibt erhalten (sonst advance(done) ohne verify).
            state["verify"] = val
            _invalidate_gates_from_verify(state)
            applied.append("verify aktualisiert")
        elif val and cur and val != cur:
            # `stage op=update` bleibt monoton (ein explizit gesetzter Befehl
            # wird nicht per update ueberschrieben); Plan-Aenderungen laufen
            # ueber by="sync" (plan_update) bzw. _op_restart.
            ignored.append("verify (nur setzen wenn leer)")
    if goal is not None:
        val = str(goal).strip()
        cur = str(state.get("goal") or "").strip()
        if val and not cur:
            state["goal"] = val
            applied.append("goal gesetzt")
        elif val and cur and val != cur:
            ignored.append("goal (nur setzen wenn leer)")
    if grade is not None:
        val = str(grade).strip().upper()
        if val:
            if val not in GRADE_STAGES:
                raise StageError(f"Unbekannte Grade {grade!r} (erlaubt: {', '.join(GRADES)})")
            cur_grade = str(state.get("grade") or "")
            if GRADE_ORDER.get(val, 0) > GRADE_ORDER.get(cur_grade, -1):
                state["grade"] = val
                state["stages"] = stages_for(val)
                applied.append(f"grade {cur_grade}->{val}")
                # pending State: hoehere Grade beginnt bei der neuen ersten Stufe
                # (sonst wuerde der Task spaeter understand/design ueberspringen);
                # aktive States behalten ihre laufende Stufe.
                if state.get("status") == "pending":
                    first = state["stages"][0]
                    if state.get("stage") != first:
                        state["stage"] = first
                        applied.append(f"stage -> {first}")
            elif val != cur_grade:
                ignored.append(f"grade {val} (nur hoch, bleibt {cur_grade})")
    changed = bool(applied)
    if changed:
        add_history(
            state, by=by, from_stage=None, to_stage=state.get("stage"),
            reason="; ".join(applied)[:300],
        )
    return {"changed": changed, "applied": applied, "ignored": ignored}


def load_state(plan_id: str | None, task_id: str) -> dict:
    state, _ = _load_state_internal(plan_id, task_id)
    return state


def _load_state_internal(plan_id: str | None, task_id: str) -> tuple[dict, bool]:
    """Load mit Migration; Rueckgabe (state, gesichert).

    ``gesichert`` ist False nur, wenn eine Migration noetig war, aber nicht
    persistiert werden konnte (Backup-/Schreibfehler). Ein RMW-Pfad (update_state)
    darf dann nicht schreiben — sonst wuerde die Altdatei ohne Backup ersetzt.
    """
    validate_ids(plan_id, task_id)
    path = state_path(plan_id, task_id)
    if not path.exists():
        scope = f" (plan {plan_id})" if plan_id else ""
        raise StageError(f"Kein Stage-State fuer {task_id!r}{scope} — erst stage(op=start)")
    try:
        raw = path.read_text(encoding="utf-8")
        state = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise StageError(f"State nicht lesbar ({path}): {exc}") from exc
    version_before = state_version(state)
    state = migrate_state(state)
    gesichert = True
    if version_before != STATE_VERSION:
        state, gesichert = _persist_migrated(path, raw, state, version_before)
    validate_state(state)
    normalize_history(state)
    return state, gesichert


def _persist_migrated(path: Path, raw: str, state: dict, version_before: int) -> tuple[dict, bool]:
    """Migrierten State mit Backup ``.bak.v<N>`` persistieren.

    Unter dem Lock wird die Datei frisch gelesen und — auch wenn sie noch auf der
    Altversion steht — deren Inhalt migriert und geschrieben (kein Lost Update).
    Hat ein paralleler Aufruf schon migriert, gilt dessen Stand. Schlaegt das
    Backup fehl, wird NICHT geschrieben: Rueckgabe ``(state, False)``. Ist das
    Verzeichnis read-only, bleibt es beim In-Memory-Stand ``(state, False)`` —
    load_state ist auch ein reiner Lesepfad.
    """
    backup = path.with_name(f"{path.name}.bak.v{version_before}")
    try:
        with _locked(path):
            try:
                aktuell_raw = path.read_text(encoding="utf-8")
            except OSError:
                aktuell_raw = raw
            try:
                aktuell = json.loads(aktuell_raw)
            except json.JSONDecodeError:
                aktuell = None
            if isinstance(aktuell, dict) and state_version(aktuell) >= STATE_VERSION:
                validate_state(aktuell)
                return aktuell, True
            if isinstance(aktuell, dict):
                state = migrate_state(aktuell)
                validate_state(state)
            try:
                backup.write_text(aktuell_raw, encoding="utf-8")
            except OSError as exc:
                logger.warning(
                    "state-migration: Backup %s fehlgeschlagen: %s — nichts geschrieben", backup, exc
                )
                return state, False
            _write_unlocked(state, path)
            return state, True
    except OSError as exc:
        logger.warning("state-migration: %s nicht schreibbar: %s — In-Memory-Stand", path, exc)
        return state, False


def list_states(limit: int | None = 50) -> list[dict]:
    base = data_dir()
    if not base.exists():
        return []
    paths = sorted(
        base.glob("*/*/state.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if limit is not None:
        paths = paths[:limit]
    out: list[dict] = []
    for path in paths:
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            state = migrate_state(state)
            validate_state(state)
        except (OSError, json.JSONDecodeError, StageError):
            continue  # kaputter State darf status nicht kippen
        out.append(state)
    return out


def _sync_active(state: dict) -> None:
    """active.json zeigt auf den zuletzt gespeicherten aktiven Task (fuer den Banner)."""
    ptr = active_pointer()
    try:
        with _locked(ptr):
            if state["status"] == "active":
                tmp = ptr.with_name(f"{ptr.name}.tmp.{_tmp_suffix()}")
                tmp.write_text(
                    json.dumps(
                        {"plan_id": state.get("plan_id"), "task_id": state["task_id"]},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                tmp.replace(ptr)
            elif ptr.exists():
                cur = json.loads(ptr.read_text(encoding="utf-8"))
                if cur.get("task_id") == state["task_id"] and cur.get("plan_id") == state.get("plan_id"):
                    ptr.unlink()
    except (OSError, json.JSONDecodeError):
        return


def _bindings_path() -> Path:
    return active_pointer().with_name("sessions.json")


def bind_session(keys: tuple[str | None, ...] | list[str | None], plan_id: str | None, task_id: str) -> None:
    """Konversations-/Session-Schluessel an einen Task binden (active.json bleibt Fallback)."""
    clean = [str(key).strip() for key in keys if key and str(key).strip()]
    if not clean or not task_id:
        return
    path = _bindings_path()
    try:
        with _locked(path):
            raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            data = raw if isinstance(raw, dict) else {}
            for key in clean:
                data[key] = {"plan_id": plan_id, "task_id": task_id, "at": now_iso()}
            tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
    except (OSError, json.JSONDecodeError):
        return


def bind_plan_session(plan_id: str | None, task_id: str, session_id: str | None = None) -> str:
    """Bindet die plan_follow-Session an den Stage-Task (p2e).

    Ohne explizite session_id wird die laufende plan_follow-Session aufgeloest
    (ContextVar des Gateways, tools/base.get_session_id). Rueckgabe: gebundener
    Schluessel, '' wenn keiner ermittelbar war. Nie werfen.
    """
    sid = str(session_id or "").strip()
    if not sid:
        try:
            from ..tools.base import get_session_id

            sid = str(get_session_id() or "").strip()
        except Exception:  # noqa: BLE001 — Bindung ist best-effort
            sid = ""
    if sid:
        bind_session([sid], plan_id, task_id)
    return sid


def _bound_active(key: str) -> tuple[bool, dict | None]:
    """(gebunden?, State). Gebunden aber nicht aktiv -> (True, None), kein Pointer-Fallback."""
    try:
        data = json.loads(_bindings_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(data, dict) or key not in data:
        return False, None
    info = data.get(key)
    if not isinstance(info, dict):
        return True, None
    try:
        state = load_state(info.get("plan_id"), str(info.get("task_id") or ""))
    except (StageError, OSError, ValueError, TypeError):
        # R18-A3: kaputter State (auch Typfehler) ist "gebunden, nicht aktiv".
        return True, None
    return True, state if state.get("status") == "active" else None


def load_active(session_key: str | None = None) -> dict | None:
    """Aktiver Task: gebunden an session_key, sonst Pointer active.json. Nie werfen."""
    key = str(session_key or "").strip()
    if key:
        try:
            bound, state = _bound_active(key)
        except Exception:  # noqa: BLE001 — load_active wirft nie (Docstring)
            return None
        if bound:
            return state
    ptr = active_pointer()
    try:
        info = json.loads(ptr.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(info, dict):
        return None
    try:
        state = load_state(info.get("plan_id"), str(info.get("task_id") or ""))
    except StageError:
        return None
    return state if state.get("status") == "active" else None


def active_states() -> list[dict]:
    """Alle aktiven Tasks (Path-Scoping bei mehreren parallelen Tasks)."""
    base = data_dir()
    if not base.exists():
        return []
    out: list[dict] = []
    for path in base.glob("*/*/state.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            state = migrate_state(state)
            validate_state(state)
        except (OSError, json.JSONDecodeError, StageError):
            continue
        if state.get("status") == "active":
            out.append(state)
    return out


def status_metrics(states: list[dict]) -> dict:
    """Summen fuer op=status: Status-Verteilung, Gates, backs, forced, stale, reviews."""
    metrics = {
        "tasks": len(states), "pending": 0, "active": 0, "done": 0, "aborted": 0,
        "backs": 0, "forced": 0, "stale": 0,
        "gates_pass": 0, "gates_fail": 0, "review_changes": 0,
        "gate_runs": 0, "gate_duration_s": 0.0, "gate_duration_max_s": 0.0,
        "gate_duration_avg_s": 0.0, "fail_reasons": {},
    }
    total_duration = 0.0
    for state in states:
        status = state.get("status")
        if status in ("pending", "active", "done", "aborted"):
            metrics[status] += 1
        metrics["backs"] += int(state.get("backs") or 0)
        if state.get("stale"):
            metrics["stale"] += 1
        counters = state.get("counters")
        if isinstance(counters, dict) and any(key in counters for key in COUNTER_KEYS):
            # Ab 0.4.17: kumulative Ereignisse; ein spaeterer pass ueberschreibt rote Gates nicht mehr.
            for key in COUNTER_KEYS:
                metrics[key] += _safe_counter(counters.get(key))
        else:
            # Legacy-States ohne counters: Endzustand der Gates/Reviews ableiten.
            for entry in (state.get("gates") or {}).values():
                if _is_forced_gate(entry):
                    continue
                gate_status = (entry or {}).get("status") if isinstance(entry, dict) else None
                if gate_status == "pass":
                    metrics["gates_pass"] += 1
                elif gate_status == "fail":
                    metrics["gates_fail"] += 1
            review = state.get("review") or {}
            if isinstance(review, dict) and review.get("verdict") == "changes":
                metrics["review_changes"] += 1
        for item in state.get("history") or []:
            if isinstance(item, dict) and item.get("by") == "force":
                metrics["forced"] += 1
        telemetry = state.get("telemetry")
        tgates = telemetry.get("gates") if isinstance(telemetry, dict) else None
        if isinstance(tgates, dict):
            for bucket in tgates.values():
                if not isinstance(bucket, dict):
                    continue
                runs = _safe_counter(bucket.get("runs"))
                duration = bucket.get("duration_s")
                duration = (
                    float(duration)
                    if isinstance(duration, (int, float))
                    and not isinstance(duration, bool)
                    and duration >= 0
                    else 0.0
                )
                duration_max = bucket.get("duration_max_s")
                duration_max = (
                    float(duration_max)
                    if isinstance(duration_max, (int, float))
                    and not isinstance(duration_max, bool)
                    and duration_max >= 0
                    else 0.0
                )
                metrics["gate_runs"] += runs
                total_duration += duration
                metrics["gate_duration_max_s"] = max(
                    metrics["gate_duration_max_s"], duration_max
                )
                reasons = bucket.get("fail_reasons")
                if isinstance(reasons, dict):
                    for key, value in reasons.items():
                        count = _safe_reason_bucket(value)
                        if count:
                            previous = metrics["fail_reasons"].get(str(key), 0)
                            metrics["fail_reasons"][str(key)] = previous + count
    metrics["gate_duration_s"] = round(total_duration, 3)
    metrics["gate_duration_max_s"] = round(metrics["gate_duration_max_s"], 3)
    metrics["gate_duration_avg_s"] = (
        round(total_duration / metrics["gate_runs"], 3)
        if metrics["gate_runs"]
        else 0.0
    )
    return metrics


def advance(state: dict) -> dict:
    """Naechste Stufe — nur bei gruenem Gate und nicht stale."""
    if state["status"] != "active":
        raise StageError(f"Task ist {state['status']}, kein advance moeglich")
    stage = state["stage"]
    gate = (state.get("gates") or {}).get(stage) or {}
    if gate.get("status") != "pass":
        have = gate.get("status", "offen")
        raise StageError(
            f"Gate {stage!r} ist nicht gruen (status={have}) — erst stage(op=gate) laufen lassen"
        )
    if state.get("stale"):
        raise StageError("Evidence ist stale (Dateien geaendert) — Gate neu laufen lassen")
    stages = state["stages"]
    idx = stages.index(stage)
    if idx + 1 >= len(stages):
        state["status"] = "done"
        to = "done"
    else:
        to = stages[idx + 1]
        state["stage"] = to
    state["history"].append({
        "at": now_iso(), "by": "advance", "from": stage, "to": to, "reason": None,
    })
    state["stale"] = False
    state["stale_reason"] = None
    state["gate_fingerprint"] = None
    return state


def abort(state: dict, reason: str) -> dict:
    if not str(reason or "").strip():
        raise StageError(
            'reason fehlt fuer abort — z. B. stage(op=abort, task_id=…, reason="<Grund>")'
        )
    state["status"] = "aborted"
    add_history(state, "abort", state["stage"], "aborted", reason)
    state["abort_reason"] = reason
    return state
