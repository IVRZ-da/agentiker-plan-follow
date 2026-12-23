# Architektur (plan_follow, Stand 0.8.12)

Module und Verantwortlichkeiten. Seit v1.4.2 ist `plan_core.py` eine
Re-Export-Fassade (Rueckwaertskompatibilitaet); die Logik liegt im
`tools/`-Subpackage. 27 Tools = 26 `plan_*`-Tools + `stage` (ueber
`plan_stage_bridge`), 6 Hooks. `plan_verify` ist seit 0.8.12 entfernt
(Drift prueft `plan_complete`).

```
plan_follow/
├── __init__.py          — Plugin-Entry, 26 PER_TOOL_SCHEMAS, Steering Hints
├── plan_core.py         — Re-Export-Fassade fuer tools/* (Rueckwaertskompatibilitaet)
├── plan_admin.py        — Dispatcher export/diff/template/archive_stale (seit 0.8.5/0.8.10)
├── plan_tools.py        — Re-Export der 26 Tool-Handler (+ stage ueber plan_stage_bridge)
├── plan_hooks.py        — pre_llm_call + post_tool_call
├── plan_peer_review.py  — Auto Peer Review (8-Punkt-Checkliste + apply_findings)
├── plan_review.py       — Review-Dispatch, Prompt-Builder, Coverage-Check, auto_review()
├── plan_roadmap.py      — Roadmap YAML (11 Subcommands)
├── plan_templates.py    — Template-Engine (13 Built-in + User-Templates + YAML-Parser)
├── plan_coverage.py     — pytest-cov Wrapper + Mutation Testing (mutmut)
├── coord_state.py       — Cross-Session-Koordination (Sessions, Locks, Notifications, atomares JSON)
├── review_profiles.py   — 6 Review-Profil-Definitionen
├── _fmt.py              — Rich-Formatierung (fmt_ok/err/warn/table/banner/code/json)
├── plan_stage_bridge.py — duenner Adapter auf plan_stage/*
├── plan_stage/          — Stage-Gate (state.py, gates.py, tool.py, hooks.py, brief.py, paths.py)
├── tools/               — plan_core-Subpackage
│   ├── base.py          — Module-State, Persistenz, Session-ID
│   ├── coordination.py  — fts5-Memory-Spiegel, Git, Lock-Integration
│   ├── task.py          — Task CRUD (create, complete, update, set_active)
│   ├── status.py        — Status, Liste, Progress-Formatierung
│   ├── plan_mgmt.py     — Abort, Delete, Due-Dates, Archive
│   ├── auto.py          — Auto-Verify, Auto-Commit, Drift
│   ├── review.py        — Review-Helper
│   ├── health.py        — Health-Check
│   ├── validation.py    — Plan-Validierung (DAG, orphan, profiles)
│   ├── roadmap_data.py  — Roadmap-Datenfunktionen
│   ├── state.py         — Shared mutable STATE (Singleton)
│   ├── naming.py        — Plan-ID aus dem `goal` (nur `[a-z0-9-]`, kein Pfad)
│   └── resolver.py      — Monkeypatch-safe Config-Resolution (einzige Pfadquelle)
├── references/          — Entwickler-Referenzen (nicht Skill-geladen)
└── skills/              — Companion-Skill: SKILL.md + references/ (lazy geladen)
```

Der Companion-Skill (`skills/`) und seine `references/` werden von Hermes als
Skill `plan-follow` registriert; `skill_view(name="plan-follow", file_path=...)`
loest Pfade relativ zu `skills/` auf.
