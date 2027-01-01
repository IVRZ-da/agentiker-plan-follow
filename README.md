# 📋 plan_follow — Hermes Plugin

> **Structured plan creation, task enforcement, review gates, parallel groups, auto-verify/commit, plan validation, due dates, archive/restore, and session isolation.**

> 27 tools · 6 hooks · 13 templates · 3148 tests · 0.8.34

[![Version](https://img.shields.io/badge/version-0.8.34-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-3148%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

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

[![Version](https://img.shields.io/badge/version-0.8.34-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-3148%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

**Version:** 0.8.34

**Tests:** 3148 tests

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
| `stage` | Use when a code task needs the Stage-Gate state machine (Stufe, Gate, Briefing, Evidence; stage op=gate\|advance\|back\|update\|status\|brief\|review): S... |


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

## [0.8.34] — 2027-01-01

### Welle C — Aufraeumen (Analyse references/stage-analyse-2027-01.md)

- **C1:** tote Ops `next`/`lesson`/`handoff` entfernt (0/2067 Calls in 12 Tagen) — 12 Ops
  bleiben; Schema, Intent-Hints, Doku und Tests bereinigt; Fehlerhinweise loesen die plan_id
  ueber die Bindung auf (`_error_call_context`, C5).
- **C2:** `plan_admin(op=stage_stats)` — read-only Stage-Aggregat: Gate-Raten je Stufe,
  Top-10-Fail-Reasons, Verify-Dauern (mean/max), Review-Waived-Quote aus den Plaenen,
  offene States (Deckel 20).
- **C3:** `stage(op=cleanup, dry_run=true)` und Orphan-Erkennung (Plan fehlt oder Task nicht
  mehr im Plan -> `orphan=true`, State-Ordner wird entfernt); `pending` erlaubt, `active`
  verweigert weiterhin.
- **C4:** `scripts/release_preflight.sh` (Version, README aktuell, volle Suite) als Verify
  VOR Tag/Push; Releases laufen durchs Stage-Gate (kein pauschales `stage: false`; Doku in
  `skills/references/plan_stage.md`).
- Tests: `tests/test_stage_welle_c.py` (16 Faelle), Anpassungen fuer entfernte Ops
  (intent_hints, tool, p4, skill-Doku).

## [0.8.33] — 2027-01-01

### Welle B — Review-Kette ehrlich (Analyse references/stage-analyse-2027-01.md)

- **B1a:** `plan_complete(skip_review=true)` auf review-pflichtigem Task ohne bestandenen Review
  verlangt `skip_review_reason` (war 1.741x leer); sonst `⛔ Review-Begruendung fehlt`.
- **B1b:** Plan-Ende (letzter offener Task): wenn Tasks `review_waived` sind oder ein
  `review_invalidated` ohne Ersatz besteht, verlangt `plan_complete` `final_review="<Gesamt-Diff-Ergebnis>"`
  und schreibt `plan.final_review {at, by, note}` — sonst `⛔ Gesamt-Review fehlt (Plan-Ende)`.
- **B2:** Stage-Review substanzieller: Grade M verlangt eine Selbstcheck-/Findings-Sektion in
  `REVIEW.md` (`Verdict: pass` allein ist rot; Subagent-Reviews ausgenommen); Grade L verlangt eine
  frische Quelle (`plan_follow review_result` oder `subagent_stop`) — `REVIEW.md` allein reicht nicht.
- `op=review`-Antwort nennt den Nonce-Fallback (REVIEW.md selbst oder op=review wiederholen).
- Schema `plan_complete`: `skip_review_reason` (Pflicht-Hinweis), `final_review` neu.
- Tests: `tests/test_stage_welle_b.py` (7), `test_review_audit.py` auf den neuen Vertrag;
  REVIEW.md-Fixtures der plan_stage-Suite mit Selbstcheck-Zeile.

## [0.8.32] — 2027-01-01

### Welle A — Stage-Alltagsreibung (Analyse references/stage-analyse-2027-01.md)

- **A1 Auto-Advance Grade M:** Gruenes Gate wechselt bei Grade M die Stufe automatisch
  (Default; `.stage.json` `"auto_advance": "SM"`; `"S"` nur S, `"SML"`/`true` alle,
  `""`/`false` aus). `stage(op=gate, advance=true|false)` uebersteuert pro Aufruf;
  Grade L bleibt manuell. (`plan_stage/tool.py`, `plan_stage/gates.py`, Schema-Property `advance`.)
- **A2 Scope-Fail-Payload:** rotes implement-Gate liefert `suggested` = fertiger
  `stage(op=update, files=[bisherige+Offender])`-Aufruf und `next` nennt ihn.
- **A3 Opt-out-Auskunft:** `gate`/`current` auf bewusst stagelose Tasks (`kind` in OFF_KINDS
  oder `stage=false`) antworten `ok:true, opted_out:true, status:"no_stage"` statt
  „Kein Stage-State“ — Code-Task ohne State bleibt Fehler.
- **A4 Fehlertexte:** `back`/`abort` ohne `reason` nennen ein Beispiel; `restart` auf aktivem
  Task nennt die zulaessigen Wege; `start` auf bestehendem State nennt `status`/`abort`/`restart`.
- **A5 Kompakt-Vertraege:** `op=status` Default neueste 25 States (`count`/`shown`/`truncated`,
  `verbose=true` alle); `op=review` Default `prompt`-Pfad + `nonce` + `delegate_args`,
  `verbose=true` liefert den `delegate_block` (Diff-Volltext).
- Tests: `tests/test_stage_welle_a.py` (27 Faelle), plan_stage-Suite an den neuen
  M-Auto-Vertrag angepasst (`advance=False` wo der manuelle Pfad gemeint ist).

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
