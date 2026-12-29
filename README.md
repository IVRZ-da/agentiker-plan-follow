# 📋 plan_follow — Hermes Plugin

> **Structured plan creation, task enforcement, review gates, parallel groups, auto-verify/commit, plan validation, due dates, archive/restore, and session isolation.**

> 27 tools · 6 hooks · 13 templates · 2798 tests · 0.8.22

[![Version](https://img.shields.io/badge/version-0.8.22-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-2798%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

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

[![Version](https://img.shields.io/badge/version-0.8.22-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-2798%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

**Version:** 0.8.22

**Tests:** 2798 tests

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
| `plan_coord_cleanup` | Clean the shared coordination state: removes stale sessions and file locks. Run it before touching files that a crashed session still holds. |
| `plan_lock` | Manage resource locks for cross-session coordination. |
| `plan_notify` | Send a notification to another session or check own notifications. |
| `plan_session` | Show active sessions with their plans, locks, and pending notifications. |


### Git Integration — Branch, Commit, PR (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_git` | Git operations on the plan store (~/.hermes/plans) and the plan's repos. |


### Plan Lifecycle — Create & Complete (4 Tools)

| Tool | Description |
|------|-------------|
| `plan_abort` | Abort the active plan or a specific task. |
| `plan_complete` | Complete the current task, verify it, advance to the next one. |
| `plan_create` | Create the tracked plan for any task >~2 minutes. Default planner — never write an ad-hoc markdown plan.
Supply tasks via template=<name> (incl. fr... |
| `plan_current` | Show the current task. ONLY ONE task is returned at a time — you see only what needs to be done now. Returns task details including allowed files, ... |


### Plan Management — List, Select, Archive (7 Tools)

| Tool | Description |
|------|-------------|
| `plan_admin` | Plan-Verwaltung in einem Dispatcher:
- op=export: Plan (default: aktiver) als Markdown; optional output=Dateipfad
- op=diff: Aenderungen seit Sessi... |
| `plan_archive` | Move a plan to the archive directory (soft delete). |
| `plan_delete` | Permanently delete a plan from disk. |
| `plan_list` | List plans, newest first. Default filter=open (nur aktive offene); filter=finished oder all=true fuer Historie; include_archived=true nimmt Archiv-... |
| `plan_restore` | Restore a plan from the archive back to the plans directory. |
| `plan_search` | Search plans and tasks (case-insensitive) in goal, task_id, name, verify, files, kind and review_profile. Returns matches with snippet and total. |
| `plan_select` | Switch to a different saved plan as the active one. |


### Plan Stage — Stage-Gate (1 Tools)

| Tool | Description |
|------|-------------|
| `stage` | Stage-Gate fuer Code-Aufgaben: Stufen-State-Machine mit ausfuehrbaren Gates (verify, Pfad-Ownership, stale) und Briefing. Ops: start/current/next/b... |


### Roadmap — Strategic Phases (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_roadmap` | Manage roadmaps — strategic phase overviews. |


### Simulation — Critical Path & Parallel Groups (1 Tools)

| Tool | Description |
|------|-------------|
| `plan_simulate` | Simulate an EXISTING plan to find the critical path and parallelization opportunities. |


### Status & Review — Track & Verify (6 Tools)

| Tool | Description |
|------|-------------|
| `plan_auto_review` | Prepare a complete review in one call — reads files, measures test coverage, and builds the delegate_task prompt. |
| `plan_review` | Review a task's files using an independent reviewer subagent. |
| `plan_review_profiles` | Show all available review profiles with their names, descriptions, and checks. Use this to see what each profile validates before selecting one for... |
| `plan_review_save_result` | Save a review result for a task. |
| `plan_status` | Show all tasks with their current status (pending/in_progress/completed/blocked). Returns a progress overview with counts and blocked-by reasons. |
| `plan_update` | Update task; task_id (str, optional); changes: files, globs, verify, depends_on, name, kind, stage, status, review_profile, parallel_groups, accept... |


### Validation & Deadlines (2 Tools)

| Tool | Description |
|------|-------------|
| `plan_duedate` | Set or view a due date for a task. |
| `plan_validate` | Validate the integrity of a plan. |

### Recent Changelog

## [0.8.22] — 2026-12-29

### Bug-Hunt Runde 18, Welle 4 — P3 (8 Befunde, R18 damit komplett)


## [0.8.21] — 2026-12-29

### Bug-Hunt Runde 18, Welle 3 — P3 (8 Befunde)


## [0.8.20] — 2026-12-29

### Bug-Hunt Runde 18, Welle 2 — P2 (5 Befunde)

- **R18-A5 `stage op=back`:** `invalidate_review_result_for` ist jetzt gekapselt —
  ein Fehler nach dem Committen des Backs meldete vorher `ok:false` (Retry = zweiter
  Back). Antwort bleibt `ok:true` mit `review_invalidation_error`.
- **R18-B1 Hook-Housekeeping:** `_coordination_cleanup_due` zaehlt nur noch Locks oder
  eine aufloesbare, beendete `plan_id` (`_plan_done_by_id`); aufloesbare beendete Plaene
  werden im not-current-Zweig auch bei Reload geleert. Eine nicht aufloesbare `plan_id`
  bleibt Besitz-Marker (R15-A2) und loest keinen Write je Turn mehr aus (vorher 4/4 Turns).
- **R18-B2 Session-Bindung:** Housekeeping nimmt `plan_id`/`goal` aus dem Session-Task
  (`current`); im not-current-Zweig nur, wenn der Session-Eintrag den Plan schon traegt.
  Fremde Plaene aus dem Prozess-Slot landen nicht mehr im Eintrag (falscher Banner).
- **R18-B3 MCP `set_plan_status`:** Statuswechsel in einem fremden Plan (`plan_id`)
  lassen `STATE.active_plan` und den `plans_index`-Anker stehen (Update, kein `plan_select`).
- **R18-B4 `on_session_finalize`:** TTS-Maps und `_last_session_end` nur fuer den Plan der
  Session (aus `coord_state`), nicht fuer den Slot-Plan einer anderen Session; lokale
  `coord_state`-Importe in der Funktion entfernt (UnboundLocal-Risiko).
- Tests `tests/test_bughunt_r18_welle2.py` (9); volle Suite 2779 gruen.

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
