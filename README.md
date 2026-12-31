# 📋 plan_follow — Hermes Plugin

> **Structured plan creation, task enforcement, review gates, parallel groups, auto-verify/commit, plan validation, due dates, archive/restore, and session isolation.**

> 27 tools · 6 hooks · 13 templates · 3000 tests · 0.8.27

[![Version](https://img.shields.io/badge/version-0.8.27-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-3000%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

---

## 📋 Table of Contents

- [✨ Why?](#-why)
- [🚀 Quick Start](#-quick-start)
- [🛠 Tools](#-tools)
- [📦 Installation](#-installation)
- [🏗 Architecture](#-architecture)
- [📝 Templates & Review Profiles](#-templates--review-profiles)
- [🧪 Development](#-development)
- [📄 Changelog](#-changelog)
- [🤝 Contributing](#-contributing)
- [📄 License](#-license)

---

## ✨ Why?

Hermes ships with `todo` and basic task tracking. When you need structured multi-step plans — with dependencies, parallel execution, review gates, auto-verification, and git integration — you'd normally juggle manual checklists and external tools.

**plan_follow turns plan management into enforceable agent workflows:**

| Feature | What it does |
|---------|-------------|
| **Task Dependencies** | `depends_on` array for ordered execution |
| **Parallel Groups** | Multiple tasks run in parallel within a group, groups run sequentially |
| **Review Gates** | 6 review profiles with independent reviewer subagent pattern |
| **Auto-Verify** | Automatic verify command execution on `plan_complete` |
| **Auto-Commit** | Git commit on task completion |
| **Drift Detection** | Git diff against task scope on every verify |
| **Archiving** | Soft delete via `plan_archive` / `plan_restore` |
| **Due Dates** | Per-task deadlines with automatic banner warnings (🟡 SOON / 🔴 OVERDUE) |
| **Git Integration** | 9 tools for branch, commit, stash, PR creation |
| **Cross-Session** | Locks, notifications, session overview for parallel workers |
| **12 Templates** | deploy, bugfix, feature, refactoring, research, analysis, fix, and more |

The result: **editor-grade plan management** in the terminal — your plans are always up-to-date, verified, and versioned.

---

## 🚀 Quick Start

### Installation
```bash
cd ~/.hermes/plugins
git clone https://github.com/IVRZ-da/agentiker-plan-follow.git
cd agentiker-plan-follow
pip install -e .
```

### Peer-Review-Profil (`peer-reviewer`) und Dashboard-Konfiguration

Das Plugin bringt die Profil-Distribution `profiles/peer-reviewer/` mit
(SOUL.md, Skill `peer-review`, config.yaml-Vorlage). Beim Laden/Installieren
wird das Profil `peer-reviewer` idempotent angelegt — existiert es schon,
bleibt es unangetastet; manuell/pruefbar mit
`scripts/setup_peer_review_profile.py` (`--json`, `--model`, `--provider`).

Modell und Provider stehen NICHT fest im Plugin, sondern in den Plugin-Settings:
Hermes-Dashboard → **Settings → Plugins → plan_follow** — ein Feld `peer_review`
(JSON `{"model": "", "provider": ""}`; gespeichert unter
`plugins.entries.agentiker-plan-follow.settings.peer_review` in `config.yaml`,
Alt-Bestand `plan_follow` wird weiter gelesen). Leer = Modell und Provider des
Hosts (Default-Profil). Gesetzte Werte im Profil werden nie ueberschrieben:
leere `model.default`/`model.provider` ergaenzt das Plugin beim Laden aus
Settings bzw. Host; eigene Werte bleiben unangetastet (Aenderungen dann direkt
in `~/.hermes/profiles/peer-reviewer/config.yaml` oder Profil loeschen und neu
anlegen). Der Reviewer laeuft in frischem Kontext mit eigenem Profil:

```bash
hermes -p peer-reviewer -z "<Review-Prompt>"
```

Zugangsdaten des Provider-Logins liegen im Profil (`~/.hermes/profiles/peer-reviewer/.env`
bzw. Login); angelegt werden sie wie bei jedem Hermes-Profil vom Installierenden.

### Create and run a plan
```python
# 1. Create a plan (template-based)
plan_create(goal="Fix login validation", template="bugfix",
    params={ "files": ["lib/validation.ts"] })

# 2. Show the current task
plan_current()       # "p1: Write a failing test for validation"

# 3. Complete a task — auto-verify + auto-commit
plan_complete("p1", auto_verify=True, auto_commit=True)

# 4. Review a task before completion
plan_review("p2", profile="unit-test")

# 5. Management — archive, git, PR
plan_list()                          # List all plans
plan_validate()                      # Check plan integrity
plan_archive("2026-06-18-fix-validation")  # Archive completed plan
plan_git_branch(action="create", name="feature/validation")  # Git branch
plan_pr_create(title="Fix validation", body="...")           # Create PR
```

---

<!-- README_AUTO -->

[![Version](https://img.shields.io/badge/version-0.8.27-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-3000%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

**Version:** 0.8.27

**Tests:** 3000 tests

**Tools (27):**

**Profiles:**

| Profile | Tools | Description |
|---------|-------|-------------|
| `none` | — | Kein Review (Default) |
| `unit-test` | — | Tests + Coverage + Edge-Cases |
| `api-route` | — | API-Routen: Validierung + Error-Handling + Security |
| `ui-component` | — | React/UI: A11y + SSR + State + Forms + Mobile |
| `security` | — | Secrets + Injection + XSS + Auth |
| `full` | — | Alle Checks kombiniert |


### Cross-Session — Locks, Notifications (4 Tools)

| Tool | Description |
|------|-------------|
| `plan_coord_cleanup` | Use when cleaning stale coordination state (dead sessions, stale locks).
Clean the shared coordination state: removes stale sessions and file locks... |
| `plan_lock` | Use when acquiring or releasing a cross-session resource lock (Lock, Sperre, PLAN_FOLLOW_LOCKS).
Manage resource locks for cross-session coordination. |
| `plan_notify` | Use when sending or checking notifications to another session (benachrichtigen, notify).
Send a notification to another session or check own notifi... |
| `plan_session` | Use when inspecting active sessions, their plans, locks and pending notifications (Session-Uebersicht).
Show active sessions with their plans, lock... |


### Git Integration — Branch, Commit, PR (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_git` | Use when working with plan git state: init/status/sync/push/stash/branch/tag/pr/history (plan_git op=...).
Git operations on the plan store (~/.her... |


### Plan Lifecycle — Create & Complete (4 Tools)

| Tool | Description |
|------|-------------|
| `plan_abort` | Use when aborting the active plan or one task (Plan abbrechen).
Abort the active plan or a specific task. |
| `plan_complete` | Complete the current task, verify it, advance to the next one. |
| `plan_create` | Create the tracked plan for any task >~2 minutes. Default planner — never write an ad-hoc markdown plan.
Supply tasks via template=<name> (incl. fr... |
| `plan_current` | Show the current task. ONLY ONE task is returned at a time — you see only what needs to be done now. Returns task details including allowed files, ... |


### Plan Management — List, Select, Archive (7 Tools)

| Tool | Description |
|------|-------------|
| `plan_admin` | Use when exporting a plan (markdown), plan diff, templates, analysing or stats (Konsistenz, Export, Kennzahlen).
Plan-Verwaltung in einem Dispatche... |
| `plan_archive` | Use when archiving finished plans out of the active list (archivieren).
Move a plan to the archive directory (soft delete). |
| `plan_delete` | Use when permanently deleting a plan (Plan loeschen).
Permanently delete a plan from disk. |
| `plan_list` | Use when listing plans: welche Plaene gibt es (open/finished/archived), before plan_select.
List plans, newest first. Default filter=open (nur akti... |
| `plan_restore` | Use when restoring an archived plan (wiederherstellen).
Restore a plan from the archive back to the plans directory. |
| `plan_search` | Use when searching plans or tasks by keyword (Plan suchen, Task finden).
Search plans and tasks (case-insensitive) in goal, task_id, name, verify, ... |
| `plan_select` | Use when switching the active plan to another plan_id (Plan wechseln, auswaehlen).
Switch to a different saved plan as the active one. |


### Plan Stage — Stage-Gate (1 Tools)

| Tool | Description |
|------|-------------|
| `stage` | Use when a code task needs the Stage-Gate state machine (Stufe, Gate, Briefing, Evidence; stage op=gate\|advance\|back\|update\|status\|brief\|review\|les... |


### Roadmap — Strategic Phases (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_roadmap` | Use when showing or editing the roadmap / phase overview (Roadmap, Meilensteine, Phasen).
Manage roadmaps — strategic phase overviews. |


### Simulation — Critical Path & Parallel Groups (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_simulate` | Use when estimating parallel groups and the critical path of a plan (simulieren, parallel_groups).
Simulate an EXISTING plan to find the critical p... |


### Status & Review — Track & Verify (6 Tools)

| Tool | Description |
|------|-------------|
| `plan_auto_review` | Use when preparing the review prompt + coverage for a pending review gate (auto review).
Prepare a complete review in one call — reads files, measu... |
| `plan_review` | Use when a task needs an independent reviewer subagent (review gate, review profile).
Review a task's files using an independent reviewer subagent. |
| `plan_review_profiles` | Use when choosing a review profile (welche Profile/Gates: unit-test, security, full, ...).
Show all available review profiles with their names, des... |
| `plan_review_save_result` | Use when saving a subagent review verdict (passed/failed, issues) for plan_complete's gate.
Save a review result for a task. |
| `plan_status` | Use when asked for plan status, progress, Fortschritt, Ueberblick, wo stehen wir (counts, blocked-by).
Show all tasks with their current status (pe... |
| `plan_update` | Use when updating a task:
task_id (str, optional); files globs verify depends_on name kind stage status review_profile parallel_groups acceptance; ... |


### Validation & Deadlines (2 Tools)

| Tool | Description |
|------|-------------|
| `plan_duedate` | Use when setting or viewing a task due date (Frist, deadline, faellig, Termin).
Set or view a due date for a task. |
| `plan_validate` | Use when validating plan integrity (DAG, files, verify) (Plan validieren).
Validate the integrity of a plan. |

### Recent Changelog

## [0.8.27] — 2026-12-31

### Bug-Hunt R19 Welle 1 — Stage-Sync-Integritaet + Guard-Hooks (C2/C1/C3/B1/C4)

- **R19-C2 (`plan_stage.state._invalidate_gates_from_verify`, `apply_update` by="sync"):**
  ein geaendertes `task.verify` verwirft jetzt ALLE Gates ab Stufe `verify` (verify, review,
  release) und setzt eine spaetere Stufe auf `verify` zurueck. Vorher blieben review/release
  gruen und `stage(op=advance)` setzte `done` ohne gueltiges verify-Gate.
- **R19-C1:** `stale`/`stale_reason` werden beim Sync nur noch fuer die Stufe `verify`
  zurueckgesetzt; Datei-Staleness spaeterer Stufen bleibt erhalten (sonst advance(done)
  trotz geaenderter Dateien).
- **R19-C3:** leeres/entferntes `task.verify` wird per Sync geleert und invalidiert; `stage
  op=restart` unterscheidet `_plan_verify_for` None (Plan/Task nicht lesbar -> Fallback
  State) von "" (Task ohne verify -> uebernehmen).
- **R19-B1 (`dashboard/app.js`):** PlanDetail holt die Detail-URL ohne `?scope=archived`
  (Klick auf aktive Plaene aus Overview-Panels bei Listenfilter „Archiviert“ -> 404).
- **R19-C4 (`plan_hooks.on_pre_llm_call`):** Intent-Hint (truthy) und Stage-Banner werden
  kombiniert; das `[STAGE i/n]`-Banner manueller States verschwindet nicht mehr.
- Tests: `tests/test_bughunt_r19_welle1.py` (10 Tests); Findings f3b07fd0/3aaf6045/63cc2cb2/
  b8b0d2a4/b44a758b in Session 6ee51d98-9cb auf fixed.

## [0.8.26] — 2026-12-31

### Fix: Stage-State folgt geaendertem verify aus plan_update

- **`plan_stage.state.apply_update` (`by="sync"`):** uebernimmt eine geaenderte
  `task.verify` jetzt sofort in den Stage-State (vorher `verify (nur setzen wenn leer)`
  — das verify-Gate fuhr bis plan_complete den alten Befehl). Dabei wird ein altes
  `verify`-Gate entfernt und `stale`/`stale_reason`/`gate_fingerprint` zurueckgesetzt;
  History `by=sync`, applied `verify aktualisiert`. `stage op=update` (`by="update"`)
  bleibt monoton (nur setzen wenn leer).
- **`stage op=restart`:** nimmt den aktuellen Plan-Befehl (`_plan_verify_for`) statt des
  archivierten State-Werts; explizites `verify`-Argument gewinnt weiter.
- Tests: neu `tests/test_stage_verify_sync.py` (4 Tests); Bestandstests
  `test_plan_stage_update`, `test_bughunt_r18_welle1`, `test_plan_stage_autoinit` an den
  neuen Sync-Vertrag angepasst.

## [0.8.25] — 2026-12-30

### Dashboard-Tab "Pläne" (read-only)

- **Dashboard-Plugin komplett neu** (`dashboard/manifest.json` im aktuellen Schema: name
  `agentiker-plan-follow`, tab `/plans`, entry `app.js`, api `plugin_api.py`, Version = VERSION);
  altes `dashboard/dist/index.js` (Alt-SDK `registerTab`, von plugin-deploy ausgeschlossen) entfernt.
- **Frontend `dashboard/app.js`:** KPI-Karten (offen/umgesetzt/archiviert/Tasks/überfällig/stale),
  Segmente Offen/Umgesetzt/Archiviert/Alle, Suche, Sortierung, Liste mit Fortschritt/Badges,
  Plan-Detail (Tasks mit Stage/Gates/Review/due/verify/depends_on/acceptance, Parallel-Gruppen,
  Roadmap), Panels Fällig/Überfällig, Läuft gerade (Sessions+Locks), Stage-Brennpunkte,
  Roadmaps, Auto-Refresh 30s, Deep-Link `?plan=<id>`.
- **Backend `dashboard/plugin_api.py`:** Router ohne Prefix (Mount `/api/plugins/agentiker-plan-follow`),
  neue Routen `/overview` und Scope/Suche/Sort/Pagination auf `/plans`; `/plans/{id}` mit
  Archiv-Fallback und Detailfeldern; Klassifikation offen/umgesetzt/archiviert (Altpläne ohne
  `completed_at` zählen als umgesetzt), mtime/size-Cache, Sessions/Locks/Roadmaps, fehlertolerant.
- Tests: `tests/test_dashboard_api.py`, `tests/test_dashboard_manifest.py`.

<!-- END README_AUTO -->

<!-- PLAN_FOLLOW_MCP -->
## MCP-Server (optional, manuell)

Der Plugin enthaelt einen MCP-Server mit 6 Tools (`list_plans`, `get_plan`,
`get_active_plan`, `stage_status`, `create_plan_from_mcp`, `set_plan_status`).
Er wird **nicht** automatisch gestartet und ist in `~/.hermes/config.yaml` unter
`mcp_servers` nicht eingetragen.

```bash
# stdio (Default) — fuer Cursor / Claude Code / eigene MCP-Clients
python3 "$HOME/.hermes/plugins/plan_follow/mcp_server.py" --transport stdio

# HTTP (JSON-RPC, 127.0.0.1:8123)
python3 "$HOME/.hermes/plugins/plan_follow/mcp_server.py" --transport http --host 127.0.0.1 --port 8123
```

**Keine Authentifizierung** — der HTTP-Transport bindet nur an `127.0.0.1` und darf
nie oeffentlich exponiert werden. Die Tool-Flaeche ist bewusst klein (Lesen +
Plan anlegen + Task-Status setzen); Erweiterung erst bei konkretem Client-Bedarf.
<!-- END PLAN_FOLLOW_MCP -->
