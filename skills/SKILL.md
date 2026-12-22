---
name: plan-follow
description: "Default für jede mehrschrittige Aufgabe (>2 Min): plan_create statt Ad-hoc-Markdown. 28 Tools, 6 Hooks, 13 Templates, Review-Gates, ehrlicher Disk-Banner."
version: 1.11.5
author: Hermes Agent
tags: [planning, enforcement, review, tasks, workflow, execution, templates, parallel, peer-review, tts, roadmap, cross-session]
related_skills: [requesting-code-review, code-intel-code-review, plan-peer-review]
---

# Plan-Follow Skill v1.11.5

**Plugin-provided skill (plan_follow plugin, v0.8.6).** Nutze `plan_create` → `plan_current` → `plan_complete` für strukturierte Task-Abarbeitung mit optionalem Review-Gate, Auto-Verify, Auto-Commit, parallelen Gruppen, automatischem Peer Review und TTS-Event-Markern.

Seit v1.4.2 Module-Split: `plan_core.py` ist Re-Export-Facade, die Logik liegt im `tools/`-Subpackage.

## Tools (28)

| Tool | Funktion |
|------|----------|
| `plan_create(goal, repo, template, tasks, parallel_groups)` | Plan anlegen — entweder template (Vorlage) ODER tasks (eigene Tasks) angeben. **inkl. p0 (Peer Review) + TDD + Auto Peer Review + TTS** |
| `plan_current()` | Zeigt den/die aktiven Task(s) |
| `plan_complete(task_id, skip_review, auto_verify, auto_commit)` | Task abschliessen + Review-Gate + auto-verify + auto-commit + **TTS-Marker** |
| `plan_verify()` | Drift-Check: ungeplante Änderungen? |
| `plan_status()` | Alle Tasks als Übersicht |
| `plan_update(task_id?, changes)` | Task-Eigenschaften ändern; `task_id` darf fehlen, wenn `changes` nur `parallel_groups` enthält |
| `plan_review(task_id, profile, depth)` | Review für aktuellen Task starten |
| `plan_review_save_result(task_id, status, summary, issues)` | Review-Ergebnis setzen — **deferred**, Aufruf über `tool_call` |
| `plan_auto_review(task_id, profile, depth)` | Automatischer Review mit Coverage + Prompt-Builder |
| `plan_review_profiles()` | Verfügbare Review-Profile anzeigen |
| `plan_list(include_archived)` | Alle Pläne anzeigen (auch archivierte) |
| `plan_search(query, plan_id, include_archived, limit)` | Pläne/Tasks durchsuchen (goal, Task-ID, Name, verify, files, kind, review_profile) — Treffer mit Snippet |
| `plan_admin(op, plan_id, output, action, name, tasks, description, review_profile)` | **Ein Dispatcher für Verwaltung (seit 0.8.5):** `op=export` (Plan als Markdown, optional `output`), `op=diff` (Änderungen seit Session-Ende), `op=template` (User-Templates: `action=list|detail|save|delete`) |
| `plan_abort(task_id?)` | Task oder ganzen Plan abbrechen |
| `plan_delete(plan_id)` | Plan von Disk löschen |
| `plan_select(plan_id)` | Zwischen Plänen wechseln |
| `plan_validate(plan_id)` | Plan-Struktur validieren (depends_on, Zyklen, orphan tasks, **Branch-Naming-Convention**) |
| `plan_simulate(plan_id?)` | Kritischer Pfad + parallele Gruppen eines **existierenden** Plans — **Trigger:** nach `plan_create` bei `depends_on`-Ketten oder bevor du `parallel_groups` von Hand bildest |
| `plan_duedate(task_id, due)` | Fälligkeit setzen/anzeigen — **Trigger:** Nutzer nennt eine Frist („bis Freitag", „morgen", „+2d") → sofort setzen; Banner warnt dann DEADLINE SOON/OVERDUE. Alternativ `due` direkt am Task in `plan_create` |
| `plan_archive(plan_id)` | Plan archivieren |
| `plan_restore(plan_id)` | Archivierten Plan wiederherstellen |
| `plan_roadmap(cmd, action, name, phase, status, goal, phases, phase_data, priority, effort, impact, tasks)` | Roadmap YAML-Management (11 Subcommands) |
| `plan_session()` | Cross-Session Status + History anzeigen |
| `plan_lock(action, path, session_id)` | File-Lock-Management (acquire/release/list/check) |
| `plan_notify(action, to, message)` | Notifications senden/empfangen/listen |
| `plan_coord_cleanup(session_max_age, lock_max_age, dry_run)` | Stale Sessions + File-Locks der Cross-Session-Koordination aufräumen (dry_run = nur Bericht) |
| `plan_git(op, ...)` | **Ein Dispatcher für alle Git-Ops (seit 0.7.0):** `init` (commit_message), `push` (remote, branch), `status`, `sync` (remote, branch, push), `stash` (action push/pop/list, message), `branch` (action current/list/create/switch/delete, name, start_point), `tag` (action create/list/delete, tag_name, message), `pr` (title, body, head, base, owner, repo_name — Forgejo-API), `history` (plan_id, lines) |
| `stage(op, task_id, plan_id, grade, goal, files, globs, verify, repo, reason, target, worktree, force_reason, status)` | Stage-Gate (deferred, 14 Ops; seit 0.6.0 eingebaut) — Stufen-State, Gates, Briefing; `start`, `current`, `next`, `brief`, `gate`, `advance`, `back`, `review`, `lesson`, `status`, `abort`, `handoff`, `cleanup`, `restart` |

## Stage-Gate (seit 0.6.0)

Code-Tasks bekommen automatisch einen Stage-State (Grade S/M/L aus kind/review_profile);
`plan_complete` blockiert bis zum gruenen Gate der letzten Stufe. Opt-out: `kind` in
docs/documentation/research/analysis/spec/ops oder Task-Flag `stage: false`.
`kind` ist optional: leer + `verify` = Code-Task mit Grade S; `review_profile`
oder release-Kinds heben auf M/L.
Grade S advance't bei gruenem Gate automatisch, M/L bleiben manuell. Verify und Review sind
dedupliziert (ein verify-Lauf ueber das Gate; `review_result=pass` gilt fuers Review-Gate).
Vollstaendige Regeln, Gates und Fallen: `references/plan_stage.md`.

## Templates (13)

| Template | Tasks | Review | Beschreibung |
|----------|-------|--------|-------------|
| `deploy` | 4 | api-route | Build → Test → Deploy → Verify |
| `bugfix` | 3 | unit-test | RED → GREEN → REFACTOR (TDD) |
| `feature` | 4 | unit-test | RED → GREEN → REFACTOR → Docs (TDD) |
| `refactoring` | 4 | full | Coverage → Refactor → Verify |
| `research` | 3 | none | Search → Analyze → Summarize |
| `analysis` | 4 | unit-test | Code-Scan → Analyze → Report → Review |
| `fix` | 2 | none | RED → GREEN (TDD, schnelle Bug-Fixes) |
| `docs` | 4 | none | Research → Outline → Write → Review |
| `infrastructure` | 4 | api-route | Plan → Umsetzung → Test → Apply |
| `go-setup` | 3 | unit-test | Build → Test → Vet |
| `security` | 4 | security | Scan → Findings → Fix → Re-Scan |
| `multi` | 0 | unit-test | Benutzerdefinierte Tasks via `params.tasks` |
| `free` | 0 | none | Freies Template ohne TDD — eigene Tasks via `tasks` oder `params.tasks` |

## Review-Profile (6)

| Profil | Beschreibung |
|--------|-------------|
| `none` (default) | Kein Review |
| `unit-test` | Tests + Coverage + Edge-Cases |
| `api-route` | API-Routen: Validierung + Error-Handling + Security |
| `ui-component` | React/UI: A11y + SSR + State + Forms + Mobile |
| `security` | Secrets + Injection + XSS + Auth |
| `full` | Alle Checks kombiniert |

## Roadmap Subcommands (11)

`plan_roadmap(action=..., ...)` — strategic phase overviews.

| Aktion | Parameter | Funktion |
|--------|-----------|----------|
| `status` | — | Übersicht mit allen Phasen + Fortschritt |
| `show` | `phase` | Detail einer Phase anzeigen |
| `to_plan` | `phase` | Phase in plan_create-Tasks konvertieren |
| `set` | `phase`, `status` | Phase-Status ändern (pending/in_progress/completed/blocked) |
| `list` | — | Alle Roadmaps auflisten |
| `create` | `name`, `goal`, `phases` | Neue Roadmap erstellen |
| `update` | `name`, `goal` | Roadmap-Ziel aktualisieren |
| `edit-phase` | `phase`, `name`, `priority`, `effort`, `impact`, `tasks`, `status` | Phase-Eigenschaften ändern |
| `add-phase` | `phase_data` (dict) | Neue Phase anhängen |
| `remove-phase` | `phase` | Phase entfernen |
| `delete` | `name` | Ganze Roadmap löschen |

## Hooks (6)

### pre_llm_call — Task-Banner
Injiziert einen Banner (alle 4 Turns bzw. sofort bei Task-Wechsel oder geänderter Zustands-Signatur) mit:
- **CURRENT TASK** — aus dem DISK-Stand dieser Session (`get_current_task_fresh`)
- **Provenienz-Zeile** — Stand, Quelle (Disk + mtime), Tasks n/m, Cache-Status
- **Drift-Warnung** — aus dem Observer-Snapshot, einmal pro Änderung
- **Review-State** — pending/passed/failed mit Issue-Count
- **Due-Info** — Fälligkeits-Status + Überfälligkeit
- **Coordination** — andere Sessions, Locks (nur mit `PLAN_FOLLOW_LOCKS=1`), Notifications
- **TTS-Marker** — plan_created / task_completed aus `~/.hermes/shared/tts_queue.json`
- **Health** — geladener Zustand + „geprüft vor Ns“, DEGRADED erst nach 2 Fehlschlägen

#### Was der Banner NIE tut
- **Nicht schreiben.** Kein `_save_plan`, kein Git, kein Subprozess im Renderpfad. Angezeigte TTS-Events werden im Prozess gemerkt; den persistenten Water mark setzt `post_tool_call`.
- **Nicht adoptieren.** Ein Lesezugriff übernimmt keinen fremden Plan (`_get_active_plan(recover=False)`); Adoption nur in `_try_session_recovery` mit Besitzprüfung.
- **Nicht raten.** Abschluss wird aus den Tasks berechnet (alle completed → „abgeschlossen“, mit aborted → „abgebrochen“); plan-level `status` existiert im Datenmodell nicht.
- **Nicht schlucken.** Jeder Teil hat einen Guard und rendert `⚠️ Banner-Teil <name> fehlgeschlagen: <Typ>`.

#### Abschluss-Epilog
Bei erledigtem Plan ist der Banner stumm, bis auf zwei Zeilen, genau einmal pro (plan_id, session_id): „✅ Plan abgeschlossen: <id> (n/n)“ plus berechnete Offen-Liste (nicht archiviert / Index zeigt noch darauf / offene Locks). Kein Dauer-Banner, kein Replay nach Restart.

### post_tool_call — Tool-Tracking
- Tool-Call-Tracking (duration, status, Kategorie)
- Lock-Check bei schreibenden Zugriffen (andere Sessions blocken)
- File-Logging in `.session-logs/` Verzeichnis

### on_session_end — folgenlos
Feuert am Ende jedes Turns (nicht am Session-Rand): räumt bewusst nichts auf.

### on_session_finalize — Session-Grenze
Plan sichern, Locks frei, Session abmelden, Diff-Snapshot, State-Slot frei.

### pre_verify — Stage-Gate-Nudge
`plan_stage.hooks`: meldet offene/rote Gates nach Edits (implement/verify).

### subagent_stop — Review-Antwort
`plan_stage.hooks`: Subagent-Review (JSON verdict+Nonce) → REVIEW.md + review-Gate.

## Verhalten

- **Flexibles Plan-Erstellen:** `plan_create()` akzeptiert entweder ein `template` (Vorlage, z.B. fix/deploy/bugfix) ODER eine `tasks`-Liste mit eigenen Task-Definitionen. Ohne beides: Fehler.
- **p0 Auto-Peer-Review:** `expand_template()` stellt automatisch einen p0-Task (Peer Review) vor alle Template-Tasks. Der erste Code-Task hängt von p0 ab. Abschaltbar mit `p0_review=false` (Template-Parameter oder `plan_create`-Argument). Der Direkt-Tasks-Zweig (ohne Template) erzeugt kein p0.
- **Write-Guard (v0.5.32):** `tools/paths.py` blockt Schreibzugriffe auf `~/.hermes/plans|roadmaps|shared`, wenn `PLAN_FOLLOW_TEST_GUARD=1` gesetzt ist. `_save_plan` verweigert Pläne ohne `plan_id`/`tasks` und legt vor dem Überschreiben ein `.json.bak` an. Env-Overrides: `PLAN_FOLLOW_PLANS_DIR`, `PLAN_FOLLOW_ROADMAPS_DIR`, `PLAN_FOLLOW_SHARED_DIR`.
- **TDD in Code-Templates:** `fix`, `bugfix`, `feature` haben RED→GREEN (→REFACTOR). Tests werden VOR Implementation geschrieben.
- **pre_llm_call Hook** injiziert den Task-Banner alle 4 Turns bzw. sofort bei Task-Wechsel oder geänderter Zustands-Signatur. Beim ersten Turn einer Session wird der Plan einmalig von Disk adoptiert — nur wenn die Session ihn besitzt (kein Cross-Session-Leak). Danach gewinnt immer der Disk-Stand (Signatur-Check).
- **Schreibpfad geschützt (v0.5.33):** `_save_plan` prüft die Disk-Signatur (`PlanConflictError` + Konfliktkopie), schreibt atomar (`mkstemp` + `os.replace`) und verweigert archivierte Pläne (`PlanGoneError`). Mutierende Tools laden über `plan_for_write()` frisch von der Platte.
- **Locks sind opt-in:** `PLAN_FOLLOW_LOCKS=1` aktiviert Auto-Lock/Release; Default aus. Freigabe nur, wenn die Besitzer-Session fehlt oder selbst stale ist.
- **Disk-Recovery:** via `plans_index.json`/neuester Plan-Datei — im Hook beim ersten Turn der Session, sonst beim ersten `plan_`-Tool-Aufruf. Der Honcho-Fallback wurde in v0.5.32 entfernt (HTTP 422, speicherte nur die plan_id). **Seit v0.5.47** übernimmt ein lokaler fts5-Memory-Spiegel diese Rolle (origin `plan_follow/<plan_id>`; `PLAN_FOLLOW_MEMORY_SYNC=0` schaltet ab, `PLAN_FOLLOW_MEMORY_DB` zeigt auf eine andere DB): dritter Recovery-Schritt, aber nur bei Status `active`/`in_progress`, existierender Plan-Datei **und** offenem `current_task`. Die Plan-Datei bleibt die einzige Wahrheit; ein Fehler im Spiegel blockiert weder `plan_create` noch `plan_complete`.
- **Parallele Gruppen:** `plan_create(parallel_groups={"g1": {"tasks": ["a","b"]}})`
- **Auto-Verify:** `plan_complete(task_id, auto_verify=true)` führt verify-Command aus
- **Auto-Commit:** `plan_complete(task_id, auto_commit=true)` committed Task-Files via Git
- **Auto Peer Review:** VOR dem Persistieren auf einem Draft — `run_peer_review()` (8-Punkte-Checkliste) + `apply_findings()`; auto-fixbare Findings werden übernommen, verbleibende critical Findings verhindern das Speichern (`status=error`, keine Plan-Datei). Review-Tasks (`kind: review`, p0) sind von verify/files/profile ausgenommen.
  - **Findings tragen `severity`, `fix` und `suggestion`.** Geschrieben wird nur `fix`
    (über `APPLYABLE_FIX_KEYS`); ein Hinweis ohne Gewissheit gehört in `suggestion` — sonst
    schreibt der Auto-Fix in fremde Befehle, ohne etwas zu ändern. `applied_fixes` zählt nur
    echte Vorher/Nachher-Differenzen eines Tasks, nicht die Zahl der Schreibversuche.
  - **Namensheuristiken brauchen `\b`-Wortgrenzen und einen Beleg.** `word in task_name`
    erfasst „Ände**run**gen", „because" (`use`) und „Runner" (`run`) — fast jeder Code-Task
    bekam einen Befund. Ohne nachweisbaren Kandidaten (früherer Task mit Vorarbeits-Namen im
    selben Dateibereich) gibt es keine Meldung, und eine Empfehlung ist `cosmetic` statt
    `important`: sie soll nie blockieren.
  - **Ein `grep -q …` als verify ist korrekt.** Exit 1 bei fehlendem Treffer ist genau das
    gewünschte Gate; nur wenn Fehlen grün sein soll, gehört `! grep -q …` hin. Ein Auto-Fix,
    der `&& echo '✅ found'` anhängt, ändert die Semantik nicht und schreibt in fremde Befehle.
- **TTS Marker:** `[TTS:event=plan_created]` bei create, `[TTS:event=task_completed]` bei complete
- **Cross-Session Koordination:** Sessions, Locks, Notifications via `coord_state.py` (atomic JSON)
- **Roadmap-Management:** YAML-basierte Phasen mit Abhängigkeiten und Prioritäten
- **Kein Eingriff in Builtin-Tools:** das Builtin heisst `todo_list` (Toolset `todo`); ein Tool
  `todo` gibt es nicht, ein Deregister waere ein No-op. `plan_todo` wurde in 0.8.4 entfernt.
- **Coverage Enforcement:** `plan_coverage.py` misst pytest-cov Coverage + Mutation Testing (mutmut),
  Schwellwert 90 %. Ohne belegbaren Projektpfad (kein `repo` am Plan, kein `coverage_path` am Task,
  keine existierende Task-Datei) wird **nicht** im CWD gemessen — `plan_auto_review` antwortet
  `status=coverage_unmeasured`, statt die Zahl eines fremden Projekts zu verbuchen.
- **Gate-Status, die wie eine Störung aussehen, aber Entscheidungen sind:** `coverage_failed`
  (Messung gescheitert oder Suite rot), `coverage_unmeasured` (kein Messort), `review_files_missing`
  (alle Task-Dateien leer/fehlend), `status=warning` bei `plan_create` (das Peer-Review warf eine
  Ausnahme — der Plan existiert, ist aber ungeprüft; Feld `peer_review.error`). `plan_create`
  bricht mit `ValueError` ab bei doppelten Task-IDs und bei Abhängigkeitszyklen — gewollt, kein
  Tool-Defekt. Ein fehlgeschlagener `auto_verify` verwirft das gespeicherte Review-Ergebnis
  (`review_invalidated`).
- **Git-Integration:** Auto-Commit in PLANS_DIR `.git`, plan_history zeigt Git-Log

## Architektur (seit v1.4.2)

```
plan_follow/
├── __init__.py          — Plugin-Entry, 27 PER_TOOL_SCHEMAS, Steering Hints
├── plan_core.py         — Re-Export Facade für tools/* (Rückwärtskompatibilität)
├── plan_admin.py        — Dispatcher export/diff/template (seit 0.8.5)
├── plan_tools.py        — Re-Export der 27 Tool-Handler (+ stage über plan_stage_bridge)
├── plan_hooks.py        — pre_llm_call + post_tool_call
├── plan_peer_review.py  — Auto Peer Review (8-Punkt-Checkliste + apply_findings)
├── plan_review.py       — Review-Dispatch, Prompt-Builder, Coverage-Check, auto_review()
├── plan_roadmap.py      — Roadmap YAML-CLI (11 Subcommands: status/show/to_plan/set/list/create/update/edit-phase/add-phase/remove-phase/delete)
├── plan_templates.py    — Template-Engine (13 Built-in + User-Templates + YAML-Parser)
├── plan_coverage.py     — pytest-cov Wrapper + Mutation Testing (mutmut)
├── coord_state.py       — Cross-Session Koordination (Sessions, Locks, Notifications, atomic JSON)
├── review_profiles.py   — 6 Review-Profil Definitionen
├── _fmt.py              — Rich-Formatierung (fmt_ok/err/warn/table/banner/code/json)
├── tools/               — plan_core Subpackage (10 + 3 Hilfsmodule)
│   ├── base.py          — Module-State, Persistenz, Session-ID
│   ├── coordination.py  — fts5-Memory-Spiegel, Git, Lock-Integration
│   ├── task.py          — Task CRUD (create, complete, set_active)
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
└── skills/
    └── plan-follow.md   — Dieser Companion-Skill
```

## MCP-Server

`mcp_server.py` spricht die Spec-Namen `tools/list` / `tools/call` (die alten
`list_tools` / `call_tool` funktionieren als Alias), jede Antwort trägt
`"jsonrpc": "2.0"`, und stdio wie HTTP nutzen **dieselbe** `tool_definitions()`
und **denselben** `handle_request()`. `set_plan_status(task_id, status, plan_id=X)`
arbeitet in X — der genannte Plan wird dafür aktiviert, sonst vollendete der
Aufruf den aktiven Plan. `serverInfo.version` kommt aus `VERSION`.

## Prozess- und Wasserzeichen-Semantik

- `auto_verify_task` startet `bash` in einer **eigenen Prozessgruppe**
  (`start_new_session=True`) und tötet bei Timeout die Gruppe (`killpg`), nicht
  nur den direkten Prozess — sonst laufen pytest/npm/sleep weiter.
- TTS-Watermarks gelten **pro Plan** (`commit_watermark(seq, plan_id)`); ein
  Quittieren in Plan A löscht keine Events von Plan B. Das Altformat (eine Zahl)
  wird ignoriert, damit ein Upgrade keine Ansage verschluckt.
- `drift_warnings` sind an `(Session, Task)` gebunden — der Banner einer Session
  zeigt keine Drift-Meldungen einer fremden.

## Ops-/Infra-Pläne ohne Code

Fuer Ops-/Infra-Plaene (kein Code-Task): Aufrufweg, `tasks` statt Template,
ehrliches `verify` und die `kind`-Wahl stehen in
`references/ops-infra-plaene-ohne-code.md` (lazy laden mit
`skill_view(name="plan-follow", file_path="references/ops-infra-plaene-ohne-code.md")`).

## Review-Workflow

Fuenf Schritte: Task mit `review_profile` anlegen, bearbeiten, `plan_review(task_id)`,
`delegate_task` mit `build_review_prompt()`, `plan_review_save_result` (deferred!).
Details und Fallen (`status: "passed"` oeffnet das Gate nicht, Issues zaehlen):
`references/review-workflow.md`.

## Externer Peer Review (Standard bei jedem Nicht-Trivial-Plan)

Vor jeder EXECUTE-Freigabe: Peer Review ueber das mitgelieferte Profil
`peer-reviewer` (`hermes -p peer-reviewer -z "<prompt>"`; eigenes Profil mit
SOUL.md und Skill `peer-review`, Modell/Provider ueber das Dashboard-Feld
`peer_review` (JSON `{"model","provider"}`, Settings -> Plugins -> plan_follow;
gespeichert als `plugins.entries.agentiker-plan-follow.settings.peer_review.*`;
leer = Host-Standard; gesetzte Werte im Profil werden nie ueberschrieben, leere
Modell-/Provider-Felder ergaenzt das Plugin beim Laden). Fakten ins `--context`-File bzw. in den Prompt. Aufrufbeispiele,
Ablauf und "mehrere Artefakte auf einmal" in `references/peer-review.md`.
