"""task_create.py — Plan-Anlage, Normalisierung, Stage-Bridge-Init (aus task.py, 0.8.13)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Optional

from .. import plan_core, plan_peer_review
from .._fmt import fmt_err, fmt_ok
from .base import (
    _safe_plan_id,
    get_session_id,
    invalid_plan_id_message,
    logger,
    reset_tool_metrics,
)
from .coordination import (
    _save_plan_state_to_memory,
)
from .naming import plan_id_from_goal


def _natural_group_key(gid) -> list:
    """Sortierschluessel, der g10 nach g2 einsortiert statt davor (R16-B12)."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(gid))]


def _default_review_profile() -> str:
    """Review-Profil fuer Tasks ohne explizite Angabe.

    Default ``none``: ein global erzwungenes Review wuerde jeden
    ``plan_complete`` blockieren. Opt-in per ``PLAN_FOLLOW_DEFAULT_REVIEW``
    (z. B. ``unit-test``) — der Default gehoert hierhin, nicht in
    ``is_review_passed`` (dort war er unerreichbar, Bughunt 2026-11-22, P1).
    """
    return os.environ.get("PLAN_FOLLOW_DEFAULT_REVIEW", "none").strip().lower() or "none"


def _utc_now_iso() -> str:
    """ISO-8601 UTC (Sekunden) fuer Task-Zeitstempel (A1, 0.8.11)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_plan(goal: str, tasks: list, repo: str = "", parallel_groups: Optional[dict] = None,
                repos: Optional[list[str]] = None, plan_id_override: str = "") -> Optional[str]:
    """Create a new plan and persist it. Returns plan_id (None bei leeren Tasks).

    Args:
        goal: The plan goal.
        tasks: List of task dicts with id, name, files, verify, depends_on.
        repo: Optional single git repo path (legacy, use repos instead).
        parallel_groups: Optional dict of groups.
        repos: Optional list of git repo paths for drift detection across
            multiple repositories.
        plan_id_override: Optional custom plan_id. If provided, used instead
            of auto-generated from goal.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    # Ein Plan ohne Tasks ist wertlos und war historisch der Ausloeser fuer
    # 2-Byte-"{}"-Dateien. _save_plan verweigert das mit ValueError (v0.5.32);
    # hier sauber und ohne Exception abfangen, damit Aufrufer (Tools, Tests)
    # ein definiertes None bekommen.
    if not tasks:
        logger.warning("create_plan: keine Tasks angegeben — Plan wird nicht erstellt (goal=%r)", goal)
        return None

    # Doppelte IDs wuerden sich beim Bau des tasks-dicts gegenseitig
    # ueberschreiben — ein Task verschwindet still. normalize_tasks macht sie
    # eindeutig; dieser Guard faengt alle Aufrufer, die es umgehen (MCP, direkt).
    # Bughunt 2026-11-22, P1-11.
    _ids = [str(t.get("id", "")) for t in tasks if isinstance(t, dict)]
    if len(_ids) != len(set(_ids)):
        dupes = sorted({i for i in _ids if _ids.count(i) > 1})
        raise ValueError(
            f"create_plan: doppelte Task-IDs {dupes} — ohne eindeutige IDs geht ein "
            f"Task verloren. IDs korrigieren (normalize_tasks vergibt '-2'-Suffixe)."
        )

    # Abhaengigkeitszyklus = unvollendbarer Plan. Bis 0.5.41 wurde er
    # persistiert und der Agent lief in eine Sackgasse (Bughunt P2/B-19).
    _id_set = set(_ids)

    def _dep_ids(t: dict) -> list[str]:
        # R17-B10: String-depends_on ist EINE Abhaengigkeit, nicht Zeichen.
        # R18-C4: int/True/dict sind keine Iterables — vor der Schleife normalisieren.
        deps = t.get("depends_on")
        if isinstance(deps, str):
            deps = [deps]
        elif isinstance(deps, (list, tuple)):
            deps = list(deps)
        elif deps is None:
            deps = []
        else:
            deps = [deps]
        return [str(d) for d in deps if str(d) in _id_set]

    _deps = {
        str(t.get("id", "")): _dep_ids(t)
        for t in tasks if isinstance(t, dict)
    }
    _degree = {tid: len(deps) for tid, deps in _deps.items()}
    _queue = [tid for tid, deg in _degree.items() if deg == 0]
    _seen = 0
    while _queue:
        node = _queue.pop()
        _seen += 1
        for tid, deps in _deps.items():
            if node in deps:
                _degree[tid] -= 1
                if _degree[tid] == 0:
                    _queue.append(tid)
    if _seen != len(_deps):
        cycle = sorted(tid for tid, deg in _degree.items() if deg > 0)
        raise ValueError(
            f"create_plan: Abhaengigkeitszyklus zwischen {cycle} — dieser Plan kann nie "
            f"fertig werden. depends_on aufloesen und erneut anlegen."
        )
    # Zeitstempel immer UTC-aware speichern (v0.5.32): vorher war 'created' naiv
    # (lokal interpretierbar), waehrend plans_index['last_updated'] UTC-aware war
    # -> Vergleiche/Sortierung lagen 1-2h daneben bzw. warfen TypeError.
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if plan_id_override:
        # Bughunt 2026-12-02 (R13-20): ein Override mit Pfadanteil landete im
        # mkstemp-Prefix und liess eine rohe FileNotFoundError aus dem Tool fliegen.
        if not _safe_plan_id(plan_id_override):
            raise ValueError(invalid_plan_id_message(plan_id_override))
        plan_id = plan_id_override
    else:
        plan_id = plan_id_from_goal(now[:10], goal)
        # Gleicher Tag + gleiches Ziel ergab denselben plan_id und ueberschrieb
        # den laufenden Plan still — Tasks sprangen auf in_progress zurueck
        # (Bughunt R14, P2). Nicht-destruktiv: Suffix -2, -3, ...
        if _load_plan(plan_id) is not None:
            base = plan_id
            n = 2
            while _load_plan(plan_id) is not None:
                plan_id = f"{base}-{n}"
                n += 1

    tasks_dict = {}
    for t in tasks:
        # files/verify verbatim zu speichern war die Ursache von R16-B2: ein
        # String-files wurde spaeter zeichenweise an `git add` gegeben und das
        # "." in "src/a.py" staged den ganzen Worktree (inkl. .env). Dieselbe
        # Normalisierung wie update_task (_as_str_list), plus subtasks.
        files_val = _as_str_list(t.get("files", []))
        globs_val = _as_str_list(t.get("globs", []))
        verify_val = t.get("verify", "")
        if not isinstance(verify_val, str):
            verify_val = "" if verify_val is None else str(verify_val)
        # R17-B10: depends_on normalisieren (String wurde sonst zeichenweise
        # von analyze iteriert). R18-C4: int/True/dict werden wie bei acceptance
        # abgelehnt statt roh gespeichert (analyze/create crasten daran).
        deps_raw = t.get("depends_on", [])
        deps_val = _as_str_list(deps_raw)
        if deps_val is None:
            if deps_raw is None:
                deps_val = []
            else:
                raise ValueError(
                    f"Task {t['id']}: ungueltiges depends_on {deps_raw!r} — "
                    "erwartet Liste von Strings oder String"
                )
        entry = {
            "id": t["id"],  # preserve for peer review identification
            "status": "pending",
            "name": t.get("name", ""),
            "files": files_val if files_val is not None else [],
            "globs": globs_val if globs_val is not None else [],
            "verify": verify_val,
            "review_profile": t.get("review_profile") or _default_review_profile(),
            "review_result": None,
            "depends_on": deps_val,
            # kind: review muss auf die Platte, sonst greift die Review-Ausnahme
            # nach einem Reload nicht mehr (is_review_task liest das Feld).
            "kind": t.get("kind", ""),
            # A1 (0.8.11): optionale Zeitstempel; Altdaten ohne Felder bleiben gueltig.
            "created_at": created,
        }
        # D3 (0.8.13): optionale Akzeptanzkriterien (Liste von Strings).
        # R17-B6: ungueltiger Typ (z.B. int) wird abgelehnt wie in plan_update,
        # nicht still verworfen.
        if "acceptance" in t:
            acc_val = _as_str_list(t.get("acceptance"))
            if acc_val is not None:
                entry["acceptance"] = acc_val
            elif t.get("acceptance") is not None:
                raise ValueError(
                    f"Task {t['id']}: ungueltiges acceptance {t.get('acceptance')!r} — "
                    "erwartet Liste von Strings oder String"
                )
        # Stage-Opt-out per Flag (docs/STAGE_BRIDGE.md): explizite Verneinung
        # (bool oder String wie "false", R17-A10) wird persistiert; fehlt das
        # Feld, ist Stage fuer Code-Tasks an.
        from ..plan_templates import _as_bool

        if "stage" in t and not _as_bool(t.get("stage"), default=True):
            entry["stage"] = False
        # Frist direkt bei plan_create (0.7.1): "due" wurde hier bisher still
        # verworfen; normalize_due_date loest relative Angaben auf und prueft ISO.
        due_raw = t.get("due")
        if due_raw:
            from .plan_mgmt import normalize_due_date

            due_norm = normalize_due_date(str(due_raw))
            if due_norm is None:
                raise ValueError(
                    f"Task {t['id']}: ungueltiges due {due_raw!r} — erwartet ISO-8601 "
                    "(2026-06-25) oder relativ (+2d, +1w, morgen)."
                )
            entry["due"] = due_norm
        # subtasks wurden hier bis 0.5.48 stillschweigend verworfen: der Task war
        # danach kein Compound mehr und expand_task scheiterte am fehlenden
        # Flag (Bughunt 2026-12-02, R13-06).
        if t.get("subtasks"):
            subs = []
            for st in t["subtasks"]:
                if not isinstance(st, dict):
                    continue
                st = dict(st)
                # Nur normalisieren, wenn der Subtask files ueberhaupt nennt —
                # sonst wuerde jeder Subtask ein neues Feld bekommen (R13-Welle5-
                # Vertrag: uebergebene Dicts bleiben strukturgleich).
                if "files" in st:
                    sub_files = _as_str_list(st.get("files", []))
                    st["files"] = sub_files if sub_files is not None else []
                subs.append(st)
            entry["subtasks"] = subs
            entry["subtasks_expanded"] = False
        tasks_dict[t["id"]] = entry

    plan = {
        "plan_id": plan_id,
        "goal": goal,
        "created": created,
        "plan_version": "1",
        "repo": repo,
        "current_task": None,
        "tasks": tasks_dict,
    }

    if repos:
        plan["repos"] = repos

    # Parallel groups
    if parallel_groups:
        # Auto-create missing tasks referenced in parallel_groups
        all_group_ids: set[str] = set()
        for g in parallel_groups.values():
            all_group_ids.update(g.get("tasks", []))
        for tid in all_group_ids:
            if tid not in tasks_dict:
                tasks_dict[tid] = {
                    "id": tid,
                    "status": "pending",
                    "name": tid,
                    "files": [],
                    "verify": "",
                    "review_profile": _default_review_profile(),
                    "review_result": None,
                    "depends_on": [],
                    "created_at": created,
                }

        plan["parallel_groups"] = {}
        # Natuerliche Sortierung: alphabetisch stand g10 vor g2 und die
        # Ausfuehrungsreihenfolge aenderte sich still (Bughunt R16-B12).
        ordered = sorted(parallel_groups.keys(), key=_natural_group_key)
        for gid in ordered:
            g = parallel_groups[gid]
            plan["parallel_groups"][gid] = {
                "tasks": g.get("tasks", []),
                # Aktivierung uebernimmt _advance_parallel_group direkt darunter.
                # Setzte die erste Gruppe hier schon "in_progress", uebersprang
                # die Aktivierung das Setzen der Task-Status — die Tasks der
                # ersten Gruppe galten nie als laufend (R16-B3/B4).
                "status": "pending",
            }
        # Erste Gruppe mit offener Arbeit aktivieren. Eine leere erste Gruppe
        # liess den Plan bis 0.5.62 ohne current_task zurueck, und kein Tool
        # setzte ihn wieder (Bughunt R16-B3) — dieselbe Routine wie nach einem
        # Task-Abschluss ueberspringt leere Gruppen.
        plan["current_task"] = None
        _advance_parallel_group(plan, "", plan["parallel_groups"])
    else:
        # Linear mode: first task without dependencies becomes current
        for tid, tdef in tasks_dict.items():
            if not tdef["depends_on"]:
                plan["current_task"] = tid
                tdef["status"] = "in_progress"
                tdef["started_at"] = created
                tdef["updated_at"] = created
                break

    reset_tool_metrics()
    _save_plan(plan)

    # Session-Register: der haeufigste Entstehungsweg eines Plans muss ihn fuer
    # die Reload-Recovery merken. Bis 0.5.61 schrieben nur set_active_plan und
    # plan_for_write — ein frisch angelegter Plan war nach einem Reload weg,
    # sobald eine parallele Session den Index-Anker hielt (Bughunt R16-A2).
    try:
        from .session_register import remember_plan

        remember_plan(plan_id)
    except Exception:  # noqa: BLE001 — Register darf plan_create nie verhindern
        logger.debug("session register (create_plan) fehlgeschlagen", exc_info=True)

    # Cross-Session: Session registrieren
    try:
        from ..coord_state import register_session  # noqa: F811 — tools/ liegt eine Ebene tiefer

        register_session(
            get_session_id(),
            plan_id=plan_id,
            goal=goal[:80],
            cwd=os.getcwd(),
        )
    except Exception as exc:
        # Nicht still verschlucken: ohne Registrierung ist die Besitzpruefung der
        # Banner-Recovery wirkungslos (Bughunt 2026-11-22, P1).
        logger.warning("Session-Registrierung fehlgeschlagen: %s", exc)

    # fts5-Memory: Plan-Zustand fuer sessionuebergreifende Recovery spiegeln
    _save_plan_state_to_memory(plan_id, "active", "active")

    return plan_id


def _as_str_list(value) -> list[str] | None:
    """Normalisiert ein Datei-/Dependency-Feld auf eine Liste von Strings.

    ``"src/main.py"`` → ``["src/main.py"]`` (nicht die Zeichen).
    Unbekannte Typen ergeben ``None`` — der Aufrufer laesst das Feld dann
    unangetastet, statt eine kaputte Struktur zu schreiben (Bughunt R15-B8).
    """
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return None


SINGLE_TASK_KEYS = ("id", "name", "title", "task", "summary", "description", "verify", "files")


def normalize_tasks(raw) -> tuple[list, list]:
    """Normalisiert Task-Eingaben zu einer Liste von Task-Dicts.

    Akzeptiert: Liste von Dicts, einen einzelnen Task-Dict, Dict {task_id: {...}},
    JSON-String, Liste von Strings. Ergänzt fehlende ``id`` (laufende Nummer),
    erzwingt ``id`` als String (sonst ist der Task nach dem Reload nicht
    auflösbar), macht doppelte IDs eindeutig und ergänzt fehlendes ``name``
    (aus ``title``/``task``/``summary``/``description``). Gibt
    ``(tasks, notes)`` zurück — ``notes`` beschreibt jede Korrektur, damit der
    Aufrufer sie transparent ausweisen kann (kein stilles Durchwinken).
    """
    notes: list[str] = []
    if raw is None or raw == "":
        return [], notes

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
            notes.append("tasks als JSON-String geparst")
        except (json.JSONDecodeError, ValueError):
            return [], ["tasks-String ist kein gueltiges JSON"]

    if not isinstance(raw, list) and not isinstance(raw, dict):
        return [], [f"tasks hat ungueltigen Typ {type(raw).__name__}"]

    if isinstance(raw, dict) and not raw:
        return [], notes

    if isinstance(raw, dict):
        if any(key in raw for key in SINGLE_TASK_KEYS):
            # Ein einzelner Task wurde direkt uebergeben ({id, name, ...}).
            raw = [raw]
            notes.append("Einzel-Task als Liste interpretiert")
        else:
            if isinstance(raw.get("tasks"), (list, dict)):
                raw = raw["tasks"]
                notes.append("dict['tasks'] entpackt")
            if isinstance(raw, dict):
                # Task-Map: {task_id: {...}} oder {task_id: "Name"}
                items = []
                for key, value in raw.items():
                    if isinstance(value, dict):
                        item = dict(value)
                        item.setdefault("id", str(key))
                        items.append(item)
                    elif isinstance(value, str):
                        items.append({"id": str(key), "name": value})
                notes.append("task-dict (key=id) in Liste umgewandelt")
                raw = items

    # Ab hier ist raw garantiert eine Liste (dict-Zweig oben erzeugt immer eine).
    tasks: list = []
    alias_keys = ("title", "task", "summary", "description")
    seen_ids: dict[str, int] = {}

    # Alle explizit vergebenen IDs vorab einsammeln: eine generierte ID wie
    # 'a-2' darf nicht mit einer echten Task-ID 'a-2' kollidieren, sonst
    # ueberschreibt der spaetere Task den umbenannten im tasks-dict
    # (Bughunt 2026-11-22, P1-11: ['a','a','a-2'] verlor den zweiten 'a').
    reserved: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            rid = item.get("id")
            if rid is not None and str(rid).strip():
                reserved.add(str(rid).strip())

    for index, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            notes.append(f"Task #{index} uebersprungen (kein Objekt)")
            continue
        task: dict = dict(item)

        raw_id = task.get("id")
        if raw_id is None or str(raw_id).strip() == "":
            tid = str(index)
            notes.append(f"Task #{index}: id automatisch vergeben ('{tid}')")
        else:
            tid = str(raw_id).strip()
            if not isinstance(raw_id, str):
                notes.append(f"Task #{index}: id {raw_id!r} als String uebernommen")

        # Doppelte IDs wuerden sich im tasks-dict von create_plan still
        # gegenseitig ueberschreiben (Datenverlust) — eindeutig machen.
        if tid in seen_ids:
            counter = seen_ids[tid] + 1
            unique_id = f"{tid}-{counter}"
            while unique_id in seen_ids or unique_id in reserved:
                counter += 1
                unique_id = f"{tid}-{counter}"
            seen_ids[tid] = counter
            notes.append(f"Task #{index}: doppelte id '{tid}' -> '{unique_id}'")
            tid = unique_id
            seen_ids.setdefault(tid, 1)
        else:
            seen_ids[tid] = 1
        task["id"] = tid

        if not task.get("name"):
            for alias in alias_keys:
                if task.get(alias):
                    task["name"] = str(task[alias])
                    notes.append(f"Task '{tid}': {alias} als name uebernommen")
                    break
        if not task.get("name"):
            task["name"] = f"Task {tid}"
            notes.append(f"Task '{tid}': name fehlte, Platzhalter gesetzt")

        # depends_on ebenfalls stringifizieren: numerische IDs wuerden nach dem
        # Reload nicht mehr aufloesen, die Abhaengigkeit faellt dann still weg.
        deps = task.get("depends_on")
        if isinstance(deps, str):
            task["depends_on"] = _as_str_list(deps) or []
            notes.append(f"Task '{tid}': depends_on-String als Liste uebernommen")
        elif isinstance(deps, (list, tuple)):
            fixed = []
            for dep in deps:
                if isinstance(dep, str):
                    fixed.append(dep)
                elif dep is None:
                    continue
                else:
                    fixed.append(str(dep))
                    notes.append(f"Task '{tid}': depends_on {dep!r} als String uebernommen")
            task["depends_on"] = fixed
        elif deps is None:
            task["depends_on"] = []
        # files ebenfalls normalisieren (R16-B2): ein String-files ueberlebt sonst
        # bis zum git add, wo es zeichenweise iteriert wird.
        files_val = _as_str_list(task.get("files", []))
        if files_val is not None and files_val != task.get("files"):
            if isinstance(task.get("files"), str):
                notes.append(f"Task '{tid}': files-String als Liste uebernommen")
            task["files"] = files_val
        # D3 (0.8.13): acceptance ist Liste von Strings (optional; nur wenn gesetzt).
        if "acceptance" in task:
            acc_val = _as_str_list(task.get("acceptance"))
            if acc_val is not None and acc_val != task.get("acceptance"):
                if isinstance(task.get("acceptance"), str):
                    notes.append(f"Task '{tid}': acceptance-String als Liste uebernommen")
                task["acceptance"] = acc_val
        tasks.append(task)
    return tasks, notes


def _stage_bind_for_plan(plan_id: str) -> bool:
    """Session-Bindung nur fuer den aktiven Plan (oder ohne bestimmbaren aktiven Plan).

    plan_update mit explizitem fremdem plan_id darf sessions.json/state.session_id
    nicht auf einen anderen Plan umbiegen (0.6.2).
    """
    if not str(plan_id or "").strip():
        return True
    try:
        # recover=False: die Bindung ist ein reiner Lese-Check und darf keinen fremden
        # Plan adoptieren (STATE.active_plan_sig wuerde sonst auf den falschen Plan zeigen).
        active_id = str((plan_core._get_active_plan(recover=False) or {}).get("plan_id") or "")
    except Exception:  # noqa: BLE001
        active_id = ""
    return bool(active_id) and active_id == str(plan_id)


def _stage_bridge_init(plan_id, tasks, repo: str = "", bind: bool = True) -> list[str]:
    """Legt Stage-States fuer Code-Tasks an (pending, ausser der Task laeuft) und
    aktiviert/bindet den aktuellen Plan-Task (0.6.2 Task-Lebenszyklus).

    Der Plan ist zu diesem Zeitpunkt bereits persistiert: Bridge-Fehler duerfen
    ihn nicht kippen, sondern kommen als Warnliste in die Tool-Antwort.
    bind=False (plan_update auf einen fremden, nicht aktiven Plan) unterlaesst
    das Umbiegen von sessions.json/state.session_id.
    Rueckgabe: Warnungen (leer, wenn alles ok oder kein Code-Task).
    """
    from .. import plan_stage_bridge as stage_bridge

    warnings: list[str] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        try:
            stage_bridge.ensure_stage_state(plan_id, task, repo=repo)
            stage_bridge.sync_stage_state(plan_id, task, repo=repo, sync_active=bind)
        except Exception as exc:  # Bridge-Fehler blockieren Plan/Task nicht
            logger.warning("stage_bridge: Task %r: %s", task.get("id"), exc)
            warnings.append(f"stage: Task {task.get('id')!r}: {type(exc).__name__}: {exc}")
    warnings.extend(_stage_activate_and_bind(plan_id, repo, bind=bind))
    return warnings


def _stage_activate_and_bind(plan_id, repo: str = "", bind: bool = True) -> list[str]:
    """Aktiviert Stage-States gemaess Plan-Lebenszyklus und bindet die Session an current_task.

    - activate_plan: pending<->active, base_head beim Task-Start, Geschwister demoten
    - bind=True: sessions.json + state.session_id zeigen auf den aktuellen Task
      (nicht den zuletzt angelegten); bind=False fuer fremde Plaene (plan_update plan_id=...)
    Best-effort: Fehler werden geloggt/als Warnung zurueckgegeben, nie geworfen.
    """
    warnings: list[str] = []
    if not plan_id:
        return warnings
    from .. import plan_stage_bridge as stage_bridge

    try:
        stage_bridge.activate_plan(plan_id, repo=repo, sync_active=bind)
    except Exception as exc:  # noqa: BLE001 — Lifecycle darf Tool-Antwort nicht kippen
        logger.warning("stage_bridge: activate_plan %s: %s", plan_id, exc)
        warnings.append(f"stage: activate_plan: {type(exc).__name__}: {exc}")
    if not bind:
        return warnings
    try:
        plan = plan_core._load_plan(plan_id) or {}
    except Exception:  # noqa: BLE001
        plan = {}
    current_id = str((plan or {}).get("current_task") or "").strip()
    if not current_id:
        return warnings
    try:
        from ..plan_stage.state import bind_plan_session, update_state

        sid = bind_plan_session(plan_id, current_id, None)
        if sid:
            def mark(st: dict) -> bool:
                if st.get("status") != "active" or st.get("session_id") == sid:
                    return False
                st["session_id"] = sid
                return True

            try:
                update_state(plan_id, current_id, mark)
            except Exception:  # noqa: BLE001 — kein Stage-State (z. B. Docs-Task) ist ok
                pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("stage_bridge: Session-Bindung %r: %s", current_id, exc)
        warnings.append(f"stage: Session-Bindung {current_id!r}: {type(exc).__name__}: {exc}")
    return warnings


def plan_create_tool(args: dict, **kwargs) -> str:
    """Create a new structured plan with enforceable tasks."""
    goal = args.get("goal", "")
    repo = args.get("repo", "")
    plan_id_override = args.get("plan_id", "")
    template_name = args.get("template", "")
    template_params = dict(args.get("params", {}) or {})
    parallel_groups = args.get("parallel_groups")
    # p0-Peer-Review-Task voranstellen? (Default: ja — bisheriges Verhalten)
    # bool("false") ist True: ein String-Opt-out wurde bisher still ignoriert
    # und der p0-Review-Task trotzdem angelegt (Bughunt R15-B13).
    from ..plan_templates import _as_bool as _as_bool_param

    template_params.setdefault("p0_review", _as_bool_param(args.get("p0_review"), default=True))

    normalized_notes: list = []
    tasks_raw = args.get("tasks")

    if template_name:
        # Template expansion
        from ..plan_templates import expand_template

        # Merge top-level tasks into params — erlaubt tasks auch mit template
        if tasks_raw:
            merged_params = dict(template_params)
            merged_params["tasks"] = tasks_raw
            template_params = merged_params

        # params.tasks (free/multi-Zweig) genauso normalisieren wie top-level tasks
        if template_params.get("tasks"):
            norm_params_tasks, param_notes = normalize_tasks(template_params["tasks"])
            normalized_notes.extend(param_notes)
            if norm_params_tasks:
                template_params = dict(template_params)
                template_params["tasks"] = norm_params_tasks
            else:
                detail = "; ".join(param_notes) or "unbekannter Fehler"
                return fmt_err(f"params.tasks konnte nicht gelesen werden: {detail}")

        expanded = expand_template(template_name, goal, template_params)
        if "error" in expanded:
            return fmt_err(str(expanded["error"]), title="❌ Template-Fehler")
        # Ein Plan, der nur aus dem Review-Task besteht, ist kein Plan. free/multi
        # ohne params.tasks erzeugten bisher genau das (und der p0 ist von allen
        # Pruefungen ausgenommen, also meldete auch der Review nichts).
        from ..plan_peer_review import is_review_task as _is_review_task

        if not any(not _is_review_task(t) for t in expanded["tasks"]):
            return fmt_err(
                f"Template '{template_name}' ohne echte Tasks — es blieb nur der "
                "Review-Task uebrig. Uebergib params={'tasks': [...]} bzw. tasks=[...] "
                "mit mindestens einem Arbeits-Task.",
                title="❌ Leerer Plan",
            )
        # Template-Tasks normalisieren: expand_template kann mit params.tasks
        # kollidieren (z.B. eine User-id 'p0' verdrängt den Review-Task im
        # tasks-dict von create_plan). normalize_tasks dedupliziert und
        # stringifiziert die IDs.
        expanded_tasks, expanded_notes = normalize_tasks(expanded["tasks"])
        if expanded_notes:
            normalized_notes.extend(expanded_notes)
        tasks = expanded_tasks or expanded["tasks"]
        # Use goal from template description if no goal provided
        if not goal and expanded.get("description"):
            goal = expanded["description"]
    else:
        # Direct tasks (tasks wins over template; template is only one way to supply tasks)
        tasks, notes = normalize_tasks(tasks_raw)
        normalized_notes.extend(notes)
        if not tasks:
            from ..plan_templates import get_template_names
            names = ", ".join(get_template_names())
            # Wenn tasks angegeben war, aber unlesbar ist, ist das die Diagnose
            # (sonst raet das Modell wieder, statt den Input zu korrigieren).
            if normalized_notes:
                return fmt_err(
                    "tasks konnte nicht gelesen werden: " + "; ".join(normalized_notes[:5])
                )
            return fmt_err(
                "Keine Tasks: gib entweder 'tasks' ODER 'template' an "
                "(sind beide gesetzt, gewinnt 'tasks').\n"
                "Beispiel:\n"
                "  plan_create(goal=\"...\", tasks=[{\"id\": \"T1\", \"name\": \"Erster Schritt\", "
                "\"files\": [\"a.txt\"], \"verify\": \"test -f a.txt\"}])\n"
                f"Verfuegbare Templates: {names}"
            )

    if not goal:
        return fmt_err("goal is required")
    if not tasks:
        return fmt_err("tasks is required (at least 1 task)")

    for t in tasks:
        if "id" not in t or "name" not in t:
            return fmt_err(
                "Each task needs 'id' and 'name' — Beispiel: "
                "[{\"id\": \"T1\", \"name\": \"Erster Schritt\", \"verify\": \"test -f a.txt\"}]"
            )

    # ─── Auto Peer Review VOR dem Persistieren (v0.5.34) ──────────────────
    # Frueher wurde erst create_plan() aufgerufen und danach reviewt. Ein
    # blockierter Plan hinterliess damit eine halbe Datei auf der Platte,
    # obwohl die Antwort "nicht erstellt" sagte. Jetzt wird auf einem Draft
    # geprueft; persistiert wird nur, was den Review ueberlebt.
    peer_review_findings = []
    applied_fixes = 0
    peer_review_error = None
    draft = {
        "plan_id": plan_id_override or "draft",
        "goal": goal,
        "repo": repo,
        "tasks": {t["id"]: t for t in tasks},
        "parallel_groups": parallel_groups or {},
    }
    try:
        findings = plan_peer_review.run_peer_review(draft)
        if findings:
            peer_review_findings = findings
            updated = plan_peer_review.apply_findings(draft, findings)
            remaining = plan_peer_review.run_peer_review(updated)
            remaining_critical = [f for f in remaining if f.get("severity") == "critical"]
            if remaining_critical:
                logger.warning(
                    "Plan draft blocked: %d critical findings survived auto-fix.",
                    len(remaining_critical),
                )
                return fmt_err(
                    "Plan NICHT erstellt — critical findings ueberleben den Auto-Fix:\n"
                    + "\n".join(
                        f"- [{f.get('severity')}] {f.get('check')}: {f.get('description')}"
                        for f in remaining_critical[:3]
                    )
                    + "\nBehebe die genannten Findings und rufe plan_create erneut auf.",
                    title="❌ Blocked",
                )
            # Auto-Fixes uebernehmen: die korrigierten Tasks werden persistiert.
            tasks = list(updated.get("tasks", {}).values()) or tasks
            # Zaehlen, wie viele Findings wirklich einen anwendbaren Fix hatten —
            # und ob der Fix den Task tatsaechlich VERAENDERT hat. Ein Fix wie
            # {"depends_on": []} auf einen Task, der schon [] hat, ist keine
            # Anwendung; bis 0.5.42 zaehlte er trotzdem mit und die Response
            # behauptete "N auto-fixes angewendet" (Bughunt 2026-11-22, P3-18).
            applied_fixes = 0
            for f in findings:
                tid = f.get("task_id")
                fix = f.get("fix") or {}
                keys = [k for k in fix if k in plan_peer_review.APPLYABLE_FIX_KEYS]
                if not tid or not keys:
                    continue
                before = draft["tasks"].get(tid) or {}
                after = updated.get("tasks", {}).get(tid) or {}
                if any(before.get(k) != after.get(k) for k in keys):
                    applied_fixes += 1
    except Exception as e:
        # Sichtbar machen statt verschlucken (Bughunt 2026-11-22, P2/B-5): der
        # Plan wurde erstellt, aber ohne Peer-Review. Bis 0.5.41 sah die Antwort
        # aus wie "0 Findings" — gruene Box, kein peer_review-Feld.
        peer_review_error = f"{type(e).__name__}: {e}"
        logger.warning("Auto peer review failed (non-blocking): %s", e)

    try:
        plan_id = plan_core.create_plan(goal, tasks, repo, parallel_groups, plan_id_override=plan_id_override)
    except ValueError as exc:
        # Nur erwartbare Eingabefehler (plan_id mit Pfadanteil, Zyklus) werden zur
        # Antwort; alles andere bleibt ein echter Fehler mit Traceback.
        return fmt_err(str(exc), title="❌ Ungueltiger Plan")
    if not plan_id:
        return fmt_err("Plan konnte nicht gespeichert werden (create_plan lieferte keine plan_id).")
    status = plan_core.get_plan_status()

    # ─── Stage-Bruecke (Phase 1, docs/STAGE_BRIDGE.md): Code-Tasks bekommen
    # automatisch ihren Stage-State. Fehler blockieren den Plan nicht.
    persisted_tasks = list(((_load_plan(plan_id) or {}).get("tasks") or {}).values())
    stage_warnings = _stage_bridge_init(plan_id, persisted_tasks, repo)

    # ─── TTS: Plan erstellt — eigene Queue, NICHT die Plan-Datei ─────────
    try:
        from . import tts_queue

        tts_queue.enqueue(
            "plan_created",
            plan_id,
            message=goal[:60],
            name=str(len(tasks)),
        )
    except Exception as e:
        logger.warning("TTS event (plan_created) failed (non-blocking): %s", e)

    response = {
        "status": "created",
        "plan_id": plan_id,
        "current_task": status["current_task"] if status else None,
    }
    if peer_review_error:
        response["status"] = "warning"
        response["peer_review"] = {"status": "error", "error": peer_review_error}
        response["peer_review_summary"] = (
            "Peer-Review nicht gelaufen — Plan ist UNGEPRUEFT gespeichert. "
            f"Fehler: {peer_review_error}. Prüfe die Task-Liste von Hand oder "
            "wiederhole plan_create."
        )
    if peer_review_findings:
        critical = [f for f in peer_review_findings if f.get("severity") == "critical"]
        important = [f for f in peer_review_findings if f.get("severity") == "important"]
        cosmetic = [f for f in peer_review_findings if f.get("severity") == "cosmetic"]
        # warning nur, wenn wirklich etwas offen blieb — "1 auto-fix, 0 offen"
        # ist ein Erfolg und darf nicht wie ein Problem aussehen.
        if len(critical) > applied_fixes:
            response["status"] = "warning"
        # Kompakt halten UND nach Severity priorisieren: die sichtbaren 3 muessen
        # die wichtigsten sein, nicht die ersten in Check-Reihenfolge.
        severity_rank = {"critical": 0, "important": 1, "cosmetic": 2}
        ordered = sorted(
            peer_review_findings,
            key=lambda f: severity_rank.get(str(f.get("severity") or ""), 3),
        )
        response["peer_review"] = ordered[:3]
        remaining = len(peer_review_findings) - len(ordered[:3])
        open_findings = len(peer_review_findings) - applied_fixes
        response["peer_review_summary"] = (
            f"{len(peer_review_findings)} finding(s): {len(critical)} critical, "
            f"{len(important)} important, {len(cosmetic)} cosmetic — "
            + (
                f"{applied_fixes} auto-fixes angewendet, {open_findings} offen"
                if applied_fixes
                else f"keine Auto-Fixes moeglich, {open_findings} offen"
            )
        )
        if remaining > 0:
            response["peer_review_more"] = remaining
    if template_name:
        response["template"] = template_name
    if normalized_notes:
        # Transparenz: Normalisierungen werden ausgewiesen, nicht still durchgewunken.
        # Kappung sichtbar machen, sonst wirkt die Liste vollstaendig.
        shown = normalized_notes[:5]
        if len(normalized_notes) > 5:
            shown = shown + [f"… +{len(normalized_notes) - 5} weitere Korrekturen"]
        response["normalized"] = shown
    if stage_warnings:
        response["stage_bridge_warnings"] = stage_warnings
    return fmt_ok(response)

# ─── Lazy-Bruecken (Zyklen) + Monkeypatch-Fassade ────────────────────────────

def _save_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._save_plan(*args, **kwargs)


def _load_plan(*args, **kwargs):
    from . import task as _facade
    return _facade._load_plan(*args, **kwargs)


def _advance_parallel_group(*args, **kwargs):
    # R17-B7: ueber die Monkeypatch-Fassade (tools.task) wie _save_plan/_load_plan.
    from . import task as _facade

    return _facade._advance_parallel_group(*args, **kwargs)
