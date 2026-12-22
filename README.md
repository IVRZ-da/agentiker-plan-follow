# 📋 plan_follow — Hermes Plugin

> **Structured plan creation, task enforcement, review gates, parallel groups, auto-verify/commit, plan validation, due dates, archive/restore, and session isolation.**

> 43 tools · 6 hooks · 13 templates · 2718 tests · 0.6.19

[![Version](https://img.shields.io/badge/version-0.6.19-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-2718%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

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

[![Version](https://img.shields.io/badge/version-0.6.19-blue.svg)]() [![Tests](https://img.shields.io/badge/tests-2718%20tests-green.svg)]() [![License](https://img.shields.io/badge/license-MIT-green.svg)]()

**Version:** 0.6.19

**Tests:** 2718 tests

**Tools (43):**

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


### Git Integration — Branch, Commit, PR (9 Tools)

| Tool | Description |
|------|-------------|
| `plan_git_branch` | Manage git branches in configured repos. |
| `plan_git_init` | Initialize a Git repository in ~/.hermes/plans/ for plan versioning. |
| `plan_git_push` | Push committed changes to remote for all configured repos. |
| `plan_git_stash` | Stash or unstash uncommitted changes in configured repos. |
| `plan_git_status` | Show comprehensive git status for all configured repos. Returns branch name, dirty flag, ahead/behind count, and last commit message for each repo. |
| `plan_git_sync` | Pull to add to commit to push in one step for all configured repos. |
| `plan_git_tag` | Create, list, or delete git tags in configured repos. |
| `plan_history` | Show git-based plan version history. |
| `plan_pr_create` | Create a Pull Request via Forgejo API for all configured repos. |


### Plan Lifecycle — Create & Complete (5 Tools)

| Tool | Description |
|------|-------------|
| `plan_abort` | Abort the active plan or a specific task. |
| `plan_complete` | Complete the current task, verify it, advance to the next one. |
| `plan_create` | Create the tracked plan for any task >~2 minutes. Default planner — never write an ad-hoc markdown plan.
Supply the tasks either as template=<name>... |
| `plan_current` | Show the current task. ONLY ONE task is returned at a time — you see only what needs to be done now. Returns task details including allowed files, ... |
| `plan_todo` | Manage your task list for the active plan. |


### Plan Management — List, Select, Archive (9 Tools)

| Tool | Description |
|------|-------------|
| `plan_archive` | Move a plan to the archive directory (soft delete). |
| `plan_delete` | Permanently delete a plan from disk. |
| `plan_export` | Export a plan (default: the active plan) as Markdown: goal, progress, every task with status, kind, review_profile, depends_on, files and verify. |
| `plan_list` | List all plans (including completed and aborted ones), newest first. Returns plan_id, goal, progress, and whether each plan is currently active. Us... |
| `plan_restore` | Restore a plan from the archive back to the plans directory. |
| `plan_search` | Search plans and tasks (case-insensitive) in goal, task_id, name, verify, files, kind and review_profile. Returns matches with snippet and total. |
| `plan_select` | Switch to a different saved plan as the active one. |
| `plan_suggest` | Suggest a plan decomposition for a goal by analyzing the project. |
| `plan_template` | Manage user-defined plan templates. |


### Plan Stage — Stage-Gate (1 Tools)

| Tool | Description |
|------|-------------|
| `stage` | Stage-Gate fuer Code-Aufgaben: Stufen-State-Machine mit ausfuehrbaren Gates (verify, Pfad-Ownership, stale) und Briefing. Ops: start/current/next/b... |


### Roadmap & Decomposition (3 Tools)

| Tool | Description |
|------|-------------|
| `plan_decompose` | Manage hierarchical task decomposition (compound tasks with sub-tasks). |
| `plan_roadmap` | Manage roadmaps — strategic phase overviews. |
| `plan_sync` | Sync plans with external systems. |


### Status & Review — Track & Verify (8 Tools)

| Tool | Description |
|------|-------------|
| `plan_auto_review` | Prepare a complete review in one call — reads files, measures test coverage, and builds the delegate_task prompt. |
| `plan_diff` | Compare the current plans with the snapshot written at the end of the last session (plan_hooks.on_session_finalize): added/removed plans, added/rem... |
| `plan_review` | Review a task's files using an independent reviewer subagent. |
| `plan_review_profiles` | Show all available review profiles with their names, descriptions, and checks. Use this to see what each profile validates before selecting one for... |
| `plan_review_save_result` | Save a review result for a task. |
| `plan_status` | Show all tasks with their current status (pending/in_progress/completed/blocked). Returns a progress overview with counts and blocked-by reasons. |
| `plan_update` | Update a task's properties without aborting the plan. task_id (str, optional); changes: files, globs, verify, depends_on, name, kind, stage, status... |
| `plan_verify` | Check for drift: compare current git changes against the plan's task scope. Returns list of unplanned files if drift detected. Call this before pla... |


### Time Tracking & Simulation (2 Tools)

| Tool | Description |
|------|-------------|
| `plan_simulate` | Simulate a plan to find critical path and parallelization opportunities. |
| `plan_time` | Track time spent on tasks. |


### Validation & Deadlines (2 Tools)

| Tool | Description |
|------|-------------|
| `plan_duedate` | Set or view a due date for a task. |
| `plan_validate` | Validate the integrity of a plan. |

### Recent Changelog

## [0.6.19] — 2026-12-22

### pre-commit-hook: Coverage-Meldung unterscheidet Testfehler von Coverage-Mangel

- `check_coverage()` meldete bei jedem pytest-Exit != 0 "unter der Schwelle 90%" — auch
  bei 91.59 %, wo die Ursache Testfehler waren (so beim Release 0.6.18 geschehen).
  pytest endet naemlich auch bei roten Tests mit != 0.
- Neue reine Funktion `_coverage_failure_message(cov_line, threshold)`: TOTAL-Prozent >=
  Schwelle → "pytest rot: Tests fehlgeschlagen — Coverage X% liegt über der Schwelle";
  darunter → "unter der Schwelle"; ohne TOTAL-Zeile → alte Meldung "Coverage <90%".
- `tests/test_precommit_hook.py` (5 Tests): laedt scripts/pre-commit-hook per
  SourceFileLoader; die drei Meldungsfaelle plus check_coverage mit gefaktem run_cmd.

### README-Kopfzeile + Badges pflegt der Generator


## [0.6.18] — 2026-12-22

### notifications.json: Lese-Cache, TTL fuer ungelesene, Waisen-Pruning

- Befund: ~/.hermes/shared/notifications.json 14 MB / 31.363 Eintraege / ~500 Waisen,
  alle `read=False`. `get_notifications(mark_read=False)` (jeder `pre_llm_call` ueber
  `plan_hooks._get_coord_snapshot`) parste die Datei pro Turn neu: **122 ms/Turn**.
- `coord_state._read_notifications_cached()`: stat-Cache (Pfad, Inode, Groesse,
  mtime_ns); `_atomic_write` ersetzt per `os.replace` → neue Inode, Invalidierung sicher.
  `get_notifications(mark_read=False)` liefert eine `list()`-Kopie.
- `_prune_notifications_locked`: TTL (7 Tage) gilt fuer ALLE Eintraege, auch ungelesene
  (der Banner setzt nie `read=True`, der read-Filter liess sie unbegrenzt wachsen).
  `_cleanup_stale_sessions_locked` ruft den Prune immer, nicht nur wenn in diesem Lauf
  eine Session stale wurde.
- Tests: `TestNotificationCacheAndPrune` (5) in `tests/test_coord_state.py`;
  `test_banner_liest_grosse_notifications_datei_nur_einmal` (2000 Sessions / 20k
  Eintraege, warm avg <= 25 ms) in `tests/test_hook_latency.py`.

### Hook-Manifest + toter Waechter-Test


## [0.6.17] — 2026-12-21

### Peer-Review-Profil `peer-reviewer` + Dashboard-Konfiguration


<!-- END README_AUTO -->

---

## ⚠️ Limitations

| Area | Limitation | Workaround |
|------|-----------|------------|
| **Session Isolation** | Plans not automatically shared across Hermes sessions | Use `plan_select()` to load a plan from disk in a new session |
| **Review Profiles** | Only 6 built-in profiles available | Custom profiles require plugin modification |
| **Git Branching** | Auto-commit only supports `plan_complete` context | Manual git operations for complex workflows |
| **Due Dates** | Soft enforcement (banner warnings only) | Agent must self-enforce via `plan_verify` |
| **Drift Detection** | Only compares git state against task scope | Not a full audit trail |
| **Templates** | Free-form plans not supported | Task structure must match template format (by design) |

## 🔍 Tools under `tool_search` (deferral)

When Hermes' Tool Search is active (`tools.tool_search.enabled` is not `off`), plugin
tools are not in the prompt. Only `tool_search`, `tool_describe` and `tool_call` are
visible, and every `plan_*` tool sits behind that bridge — except the three hot-path
controls (`plan_create`, `plan_current`, `plan_complete`), which this plugin keeps eager
through its core-toolset rebind. Calling a deferred one directly fails with
"not a directly-listed tool".

The bridge takes a **`calls` array**, not named arguments:

```json
tool_call({"calls":[{"name":"plan_create",
  "arguments":{"goal":"...","tasks":[...]}}]})
```

Batch related controls in one call — `plan_current` before `plan_complete`, for example —
so the extra round trip is paid once instead of per tool:

```json
tool_call({"calls":[{"name":"plan_current","arguments":{}},
                    {"name":"plan_complete","arguments":{"task_id":"n1"}}]})
```

The `pre_llm_call` nudge names the correct form for the current state: the direct tool
name when no bridge is active, the copyable `calls` block when there is one.

**Cost of turning it off.** `hermes config set tools.tool_search.enabled off` puts all 39
schemas into every prompt (~11k tokens). If you only need the control path, keep the
bridge: `plan_create`, `plan_current` and `plan_complete` are the three tools a plan loop
actually calls, and they cost ~4.8k characters (~1.2k tokens) without the bridge.

**Catalog note.** `hermes plugins validate` reports `no core override` for this plugin
because it marks those three tools eager by way of `toolsets._HERMES_CORE_TOOLS`, which
catalog rule 9 forbids. That rebind is the local-only path until Hermes offers a public
eager seam.

## 🤖 Subagent-Integration

| Feature | Description |
|---------|-------------|
| **Review Subagent** | `plan_review` spawns an independent reviewer subagent via `delegate_task`, passing files, review profile, and scope |
| **Auto-Review** | `plan_auto_review` prepares a complete review prompt — reads files, measures test coverage, and builds the `delegate_task` payload |
| **Review Profiles** | 6 profile templates (none, unit-test, api-route, ui-component, security, full) that configure the reviewer's focus and depth |
| **auto_peer_review** | Optional post-create review: `plan_create` auto-launches a peer review subagent when enabled |
| **Session Isolation** | `pre_llm_call` hook uses in-memory cache only — no plan leakage across subagent task delegations |
| **Plugin Hooks** | `pre_llm_call` + `post_tool_call` hooks integrate with the Hermes agent lifecycle for drift tracking, health checks, and coordination |
| **Plan Validation** | `plan_validate` checks consistency across dependencies, cycles, profiles, and orphan tasks — useful for subagent workflow validation |
| **Auto-Verify/Commit** | `plan_complete(task_id, auto_verify=True, auto_commit=True)` chains verification and git commit as a single subagent action |

## Test Suite

```bash
cd ~/.hermes/plugins/plan_follow

# Run tests
python3 -m pytest tests/ -q --tb=short

# With coverage
python3 -m pytest tests/ --cov=. -q --tb=short

# Ruff Lint
python3 -m ruff check . --select F,E,T,W,I

# README auto-generieren
python3 scripts/generate_readme.py          # Update
python3 scripts/generate_readme.py --check  # Verify (exit 1 if stale)

# Pre-Commit Hook aktivieren
git config core.hooksPath .githooks
```

Currently: **1556 tests**, coverage enforced via pre-commit hook.

---

## 📄 Changelog

See [`CHANGELOG.md`](CHANGELOG.md) for full release history.

---

## 🤝 Contributing

1. Fork the repo
2. Create a feature branch
3. Add tests for your changes (Coverage ≥ 90%)
4. Run `python3 -m pytest tests/ -q` — all tests must pass
5. Open a PR

See `CONTRIBUTING.md` for details.

---

## 📄 License

[MIT](LICENSE)
