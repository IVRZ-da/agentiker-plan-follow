"""Tool schemas for plan_follow plugin — ausgelagert aus __init__.py."""

from __future__ import annotations

from .. import VALID_REVIEW_PROFILES, VALID_REVIEW_PROFILES_WITH_AUTO

PER_TOOL_SCHEMAS = {
    "plan_create": {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "Ziel des Plans (erforderlich)"},
            "tasks": {
                # Bewusst tolerant: normalize_tasks() repariert Dicts, Listen,
                # JSON-Strings und Tasks ohne id/name. Die Feldstruktur steht in der
                # Beschreibung statt als items-Schema: der Block kostete ~1.100 Zeichen
                # Schema-Budget pro Turn, validiert wird er dort ohnehin nicht.
                "type": ["array", "object", "string"],
                "description": (
                    "Tasks [{id, name, files[], globs[], verify, review_profile, acceptance[], "
                    "depends_on[], kind, stage, due}] (Dict/JSON-String). name Pflicht "
                    "(title gilt als name), id optional. review_profile: none|unit-test|api-route|ui-component|security|full. "
                    "stage=false = kein Stage-Gate. due: ISO oder relativ (+2d, +1w, morgen). "
                    "Gewinnt vs. template."
                ),
            },
            "template": {
                "type": "string",
                "enum": ["deploy", "bugfix", "feature", "refactoring", "research", "analysis", "docs", "fix", "go-setup", "infrastructure", "security", "multi", "free"],
                "description": "Vorlage erzeugt die Task-Liste; multi/free brauchen params.tasks.",
            },
            "params": {"type": "object", "description": "Platzhalter {{var}}; multi/free: {'tasks': [...]}"},
            "plan_id": {"type": "string", "description": "Eigene Plan-ID statt Auto-ID aus goal"},
            "repo": {"type": "string", "description": "Git-Repo fuer Drift-Erkennung"},
            "p0_review": {
                "type": "boolean",
                "description": "Peer-Review-Task voranstellen (default true, Template-Zweig)",
            },
            "parallel_groups": {
                "type": "object",
                "description": "Parallel-Gruppen: {'g1': {'tasks': [id, ...]}}",
            },
        },
        "required": ["goal"],
    },
    "plan_current": {
        "type": "object",
        "properties": {},
    },
    "plan_complete": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "ID des abzuschliessenden Tasks"},
            "skip_review": {"type": "boolean", "description": "Review-Gate überspringen (default: false; review-pflichtige Tasks nur mit skip_review_reason)"},
            "skip_review_reason": {"type": "string", "description": "Grund für Review-Verzicht (Pflicht bei review_profile != none); landet als review_waived am Task"},
            "final_review": {"type": "string", "description": "Plan-Ende: Ergebnis des Gesamt-Reviews ueber den Plan-Diff (Pflicht, wenn Tasks review-waived/invalidiert sind); landet als final_review am Plan"},
            "auto_verify": {"type": "boolean", "description": "verify-Command automatisch ausführen (default: false)"},
            "auto_commit": {"type": "boolean", "description": "Git-Commit nach Abschluss (default: false)"},
            "auto_retry": {
                "type": "integer",
                "description": "Auto-Verify bei Fehlschlag bis zu N-mal wiederholen (default: 0)",
                "default": 0,
            },
        },
        "required": ["task_id"],
    },
    "plan_status": {
        "type": "object",
        "properties": {},
    },
    "plan_update": {
        # Budget 1.500 Zeichen (0.6.18): der Payload zaehlt die Description
        # doppelt (Tool-Schema + description-Feld), daher kurze Description
        # in tools/descriptions.py und minimale Texte hier; die properties
        # bleiben (Vertrag 0.6.7, tests/test_update_schema_contract.py).
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "Task-ID; fehlt bei planweiten changes",
            },
            "plan_id": {"type": "string", "description": "default: aktiver Plan"},
            "changes": {
                "type": "object",
                "description": (
                    "stage=false beendet das Stage-Gate; "
                    "parallel_groups gilt fuer den ganzen Plan."
                ),
                "properties": {
                    "files": {"type": "array", "items": {"type": "string"}},
                    "globs": {"type": "array", "items": {"type": "string"}},
                    "acceptance": {"type": "array", "items": {"type": "string"}},
                    "verify": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "name": {"type": "string"},
                    "kind": {"type": "string"},
                    "stage": {"type": "boolean"},
                    "status": {
                        "type": "string",
                        "enum": ["pending", "in_progress", "aborted", "blocked"],
                    },
                    "review_profile": {"type": "string", "enum": VALID_REVIEW_PROFILES},
                    "parallel_groups": {"type": "object", "additionalProperties": True},
                },
                "additionalProperties": False,
            },
        },
        "required": ["changes"],
    },
    "plan_auto_review": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Task ID zum Reviewen"},
            "profile": {
                "type": "string",
                "enum": VALID_REVIEW_PROFILES_WITH_AUTO,
                "description": "Review-Profil (auto = aus Task, sonst override)",
                "default": "auto",
            },
            "depth": {
                "type": "string",
                "enum": ["quick", "normal", "deep"],
                "description": "Review-Tiefe (default: normal)",
                "default": "normal",
            },
        },
        "required": ["task_id"],
    },
    "plan_review": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Task ID zum Reviewen"},
            "profile": {
                "type": "string",
                "enum": VALID_REVIEW_PROFILES_WITH_AUTO,
                "description": "Review-Profil (auto = aus Task, sonst override)",
                "default": "auto",
            },
            "depth": {
                "type": "string",
                "enum": ["quick", "normal", "deep"],
                "description": "Review-Tiefe (default: normal)",
                "default": "normal",
            },
        },
        "required": ["task_id"],
    },
    "plan_review_profiles": {
        "type": "object",
        "properties": {},
    },
    "plan_review_save_result": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Task ID"},
            "status": {"type": "string", "description": "'passed' or 'failed'", "default": "passed"},
            "issues": {"type": "array", "items": {"type": "object"}, "description": "List of issue dicts"},
            "summary": {"type": "string", "description": "Review summary text"},
        },
        "required": ["task_id"],
    },
    "plan_admin": {
        "type": "object",
        "properties": {
            "op": {
                "type": "string",
                "enum": ["export", "diff", "template", "archive_stale", "analyze", "stats", "stage_stats"],
                "description": "export=Markdown, diff=Aenderungen seit Session-Ende, template=User-Templates, archive_stale=alte Plaene archivieren, analyze=read-only Konsistenzbericht (Cap 50 Findings), stats=read-only Kennzahlen (Status/Zykluszeit/Review/faellig), stage_stats=read-only Stage-Aggregat (Gate-Raten, Fail-Reasons, Dauern, waived-Quote, offene States)",
            },
            "plan_id": {"type": "string", "description": "export/diff: Plan-ID (default: aktiver Plan / alle)"},
            "output": {
                "type": "string",
                "description": "export: optionaler Dateipfad; ohne Pfad kommt das Markdown als Ergebnis",
            },
            "action": {"type": "string", "description": "template: list, detail, save oder delete"},
            "name": {"type": "string", "description": "template: Name (detail/save/delete)"},
            "tasks": {"type": "array", "description": "template save: Task-Dicts"},
            "description": {"type": "string", "description": "template save: Template-Beschreibung"},
            "review_profile": {"type": "string", "description": "template save: Review-Profil"},
            "older_than_days": {"type": "integer", "description": "archive_stale/analyze: Mindestalter in Tagen (default 14)"},
            "dry_run": {"type": "boolean", "description": "archive_stale: nur melden, nicht verschieben (default true)"},
            "force": {"type": "boolean", "description": "archive_stale: 7-Tage-Schutz fuer Plaene mit in_progress-Tasks umgehen (default false)"},
            "max_findings": {"type": "integer", "description": "analyze: Cap der Findings (default 50, max 50)"},
        },
        "required": ["op"],
    },
    "plan_list": {
        "type": "object",
        "properties": {
            "filter": {"type": "string", "enum": ["open", "finished", "all"], "description": "open=offene Plaene (Default), finished=abgeschlossen, all=Historie"},
            "all": {"type": "boolean", "description": "Kurzform fuer filter=all (Historie)"},
            "include_archived": {"type": "boolean", "description": "auch archivierte Plaene zeigen (default: false)"},
            "limit": {"type": "integer", "description": "max. Eintraege (default 20, 0 = alle)"},
        },
    },
    "plan_abort": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Task ID to abort (optional — aborts whole plan if omitted)"},
        },
    },
    "plan_delete": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "ID des zu löschenden Plans"},
        },
        "required": ["plan_id"],
    },
    "plan_select": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "ID des zu aktivierenden Plans"},
        },
        "required": ["plan_id"],
    },
    "plan_simulate": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "Plan ID (optional — defaults to active plan)"},
        },
    },
    "plan_validate": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "Plan-ID zum Validieren (optional — ohne wird der aktive Plan validiert)"},
        },
    },
    "plan_duedate": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "Task-ID (optional — ohne wird der aktuelle Task verwendet)"},
            "due": {"type": "string", "description": "ISO-8601 Datum (z.B. '2026-06-25') zum Setzen. Ohne: View-Mode. Leerstring: Löschen."},
        },
    },
    "plan_archive": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "ID des zu archivierenden Plans"},
        },
        "required": ["plan_id"],
    },
    "plan_restore": {
        "type": "object",
        "properties": {
            "plan_id": {"type": "string", "description": "ID des wiederherzustellenden Plans"},
        },
        "required": ["plan_id"],
    },
    "plan_roadmap": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["status", "show", "to_plan", "set", "list", "create", "update", "edit-phase", "add-phase", "remove-phase", "delete"],
                "description": "Aktion: status, show, to_plan, set, list, create, update, edit-phase, add-phase, remove-phase, delete",
            },
            "cmd": {
                "type": "string",
                "enum": ["status", "show", "to_plan", "set", "list", "create", "update", "edit-phase", "add-phase", "remove-phase", "delete"],
                "description": "Alias für 'action' (deprecated, nutze action= für Konsistenz mit plan_lock/plan_notify)",
            },
            "name": {"type": "string", "description": "Roadmap-Name (ohne .yaml). Auto-select bei Weglassung."},
            "phase": {"type": "string", "description": "Phase-ID für show/to_plan/set/edit-phase/remove-phase"},
            "status": {
                "type": "string",
                "enum": ["pending", "in_progress", "completed", "blocked"],
                "description": "Neuer Status für 'set'/'edit-phase'",
            },
            "goal": {"type": "string", "description": "Roadmap-Ziel für 'create'/'update'"},
            "phases": {
                "type": "array",
                "description": "Phasen-Liste für 'create'",
                "items": {"type": "object"},
            },
            "phase_data": {
                "type": "object",
                "description": "Phase als JSON-Objekt für 'add-phase'",
            },
            "priority": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "Neue Priorität für 'edit-phase'",
            },
            "effort": {"type": "string", "description": "Neuer Aufwand für 'edit-phase'"},
            "impact": {"type": "string", "description": "Neuer Impact für 'edit-phase'"},
            "tasks": {
                "type": "array",
                "description": "Tasks-Liste für 'edit-phase'",
                "items": {"type": "string"},
            },
        },
        "required": [],
    },
    "plan_session": {
        "type": "object",
        "properties": {
            "include_history": {
                "type": "boolean",
                "description": "Git-basierte Plan-History anzeigen (default: false)",
                "default": False,
            },
        },
    },
    "plan_lock": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["lock", "unlock", "status"],
                "description": "Aktion: lock (sperren), unlock (freigeben), status (prüfen)",
            },
            "path": {"type": "string", "description": "Datei- oder Verzeichnispfad"},
            "session_id": {"type": "string", "description": "Session-ID (optional, auto-detect)"},
        },
        "required": ["action", "path"],
    },
    "plan_notify": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["send", "check"],
                "description": "Aktion: send (Nachricht senden), check (eigene Nachrichten prüfen)",
            },
            "to": {"type": "string", "description": "Ziel-Session-ID (erforderlich für send)"},
            "message": {"type": "string", "description": "Nachrichtentext (erforderlich für send)"},
            "kind": {
                "type": "string",
                "enum": ["info", "warning", "alert"],
                "description": "Nachrichtentyp (default: info)",
                "default": "info",
            },
            "session_id": {"type": "string", "description": "Session-ID (optional)"},
        },
        "required": ["action"],
    },
    "plan_git": {
        "type": "object",
        "properties": {
            "op": {
                "type": "string",
                "enum": ["init", "push", "status", "sync", "stash", "branch", "tag", "pr", "history"],
                "description": (
                    "init: Repo in ~/.hermes/plans anlegen (commit_message); "
                    "push: alle Plan-Repos pushen (remote, branch); "
                    "status: Stand je Repo; "
                    "sync: pull->commit->push (remote, branch, push); "
                    "stash: action push|pop|list (message); "
                    "branch: action current|list|create|switch|delete (name, start_point); "
                    "tag: action create|list|delete (tag_name, message); "
                    "pr: Forgejo-PR (title, body, head, base, owner, repo_name); "
                    "history: git log des Plan-Stores (plan_id, lines)"
                ),
            },
            "remote": {"type": "string", "description": "Remote-Name (default: origin)"},
            "branch": {"type": "string", "description": "Branch (default: aktueller)"},
            "push": {"type": "boolean", "description": "sync: nach Commit pushen (default: true)"},
            "action": {"type": "string", "description": "stash: push|pop|list; branch: current|list|create|switch|delete; tag: create|list|delete"},
            "name": {"type": "string", "description": "branch: Branch-Name (create/switch/delete)"},
            "start_point": {"type": "string", "description": "branch create: Startpunkt"},
            "tag_name": {"type": "string", "description": "tag: Tag-Name (create/delete)"},
            "message": {"type": "string", "description": "stash/tag: Beschreibung"},
            "commit_message": {"type": "string", "description": "init: initiale Commit-Nachricht"},
            "title": {"type": "string", "description": "pr: PR-Titel (erforderlich)"},
            "body": {"type": "string", "description": "pr: PR-Beschreibung"},
            "head": {"type": "string", "description": "pr: Quell-Branch (default: aktueller)"},
            "base": {"type": "string", "description": "pr: Ziel-Branch (default: main)"},
            "owner": {"type": "string", "description": "pr: Repo-Owner (default aus Remote)"},
            "repo_name": {"type": "string", "description": "pr: Repo-Name (default aus Remote)"},
            "plan_id": {"type": "string", "description": "history: Plan-ID (default: aktueller Plan)"},
            "lines": {"type": "integer", "description": "history: Anzahl Log-Eintraege (default: 10)"},
        },
        "required": ["op"],
    },
    "plan_coord_cleanup": {
        "type": "object",
        "properties": {
            "session_max_age": {"type": "integer", "description": "Session-Max-Alter in Minuten (default: 60)"},
            "lock_max_age": {"type": "integer", "description": "Lock-Max-Alter in Minuten (default: 120)"},
            "dry_run": {"type": "boolean", "description": "Nur Report, keine Löschung (default: false)"},
        },
    },
    "plan_search": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Suchbegriff (case-insensitiv) in goal, task_id, name, verify, files, kind, review_profile",
            },
            "plan_id": {"type": "string", "description": "Nur diesen Plan durchsuchen"},
            "include_archived": {
                "type": "boolean",
                "description": "Archivierte Plaene mit einbeziehen (default: false)",
            },
            "limit": {
                "type": "integer",
                "description": "Max. Treffer (default: 20, max 100)",
            },
        },
        "required": ["query"],
    },
}
