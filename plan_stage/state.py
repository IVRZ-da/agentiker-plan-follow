"""State-Layer: Stufen-State-Machine, atomares Schreiben, Lock, Validierung."""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import active_pointer, data_dir, state_path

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
        "status": "active",
        "goal": goal or "",
        "files": list(files or []),
        "globs": list(globs or []),
        "verify": verify or "",
        "repo": repo or "",
        "base_head": None,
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
    validate_ids(state.get("plan_id") or None, state.get("task_id"))
    if state["grade"] not in GRADE_STAGES:
        raise StageError(f"State ungueltig: grade {state['grade']!r}")
    if state["status"] not in STATUSES:
        raise StageError(f"State ungueltig: status {state['status']!r}")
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
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".lock").open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _tmp_suffix() -> str:
    return f"{os.getpid()}.{threading.get_ident()}.{time.monotonic_ns()}"


def _write_unlocked(state: dict) -> Path:
    """Atomarer Write im bereits gehaltenen Task-Lock."""
    normalize_history(state)
    state["updated_at"] = now_iso()
    path = state_path(state.get("plan_id"), state["task_id"])
    tmp = path.with_name(f"{path.name}.tmp.{_tmp_suffix()}")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def save_state(state: dict) -> Path:
    validate_state(state)
    path = state_path(state.get("plan_id"), state["task_id"])
    with _locked(path):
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
        state = load_state(plan_id, task_id)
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
    - verify/goal: nur setzen, wenn im State leer; abweichender Wert wird ignoriert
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
        elif val and cur and val != cur:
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
    validate_ids(plan_id, task_id)
    path = state_path(plan_id, task_id)
    if not path.exists():
        scope = f" (plan {plan_id})" if plan_id else ""
        raise StageError(f"Kein Stage-State fuer {task_id!r}{scope} — erst stage(op=start)")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StageError(f"State nicht lesbar ({path}): {exc}") from exc
    validate_state(state)
    normalize_history(state)
    return state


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
    except StageError:
        return True, None
    return True, state if state.get("status") == "active" else None


def load_active(session_key: str | None = None) -> dict | None:
    """Aktiver Task: gebunden an session_key, sonst Pointer active.json. Nie werfen."""
    key = str(session_key or "").strip()
    if key:
        bound, state = _bound_active(key)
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
    if not (reason or "").strip():
        raise StageError("reason fehlt fuer abort")
    state["status"] = "aborted"
    add_history(state, "abort", state["stage"], "aborted", reason)
    state["abort_reason"] = reason
    return state
