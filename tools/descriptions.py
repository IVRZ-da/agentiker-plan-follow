"""Tool descriptions for plan_follow plugin — ausgelagert aus __init__.py."""

TOOL_DESCRIPTIONS = {
    "plan_create": (
        "Create the tracked plan for any task >~2 minutes. Default planner — never write an "
        "ad-hoc markdown plan.\n"
        "Supply tasks via template=<name> (incl. free for non-code ops) or tasks=[...] "
        "(tasks wins); without either it fails.\n"
        "Every verify command must be able to fail (no echo/true/$? masks).\n"
        "Auto peer review runs before persisting: may repair verify/files; a critical "
        "finding stops the plan (status=error).\n"
        "After creating a plan, call plan_current(); plan_complete(task_id) when done, "
        "then plan_current() shows next."
    ),
    "plan_current": (
        "Show the current task. ONLY ONE task is returned at a time — "
        "you see only what needs to be done now. "
        "Returns task details including allowed files, verification command, and progress."
    ),
    "plan_complete": (
        "Complete the current task, verify it, advance to the next one. "
        "Parameters:\n"
        "- task_id (str, required): The task ID to complete\n"
        "- skip_review (bool, optional): Skip review gate (default: false)\n"
        "- skip_review_reason (str, optional): Grund; landet als review_waived am Task\n"
        "- auto_verify (bool, optional): Run the task's verify command automatically (default: false)\n"
        "- auto_retry (int, optional): Auto-retry verify up to N times on failure (default: 0)\n"
        "- auto_commit (bool, optional): Git-commit task files after completion (default: false)\n"
        "Before completing, checks review gate, runs auto-verify (if enabled), and checks git diff for drift. "
        "Returns verification results and the next task to work on."
    ),
    "plan_status": (
        "Show all tasks with their current status (pending/in_progress/completed/blocked). "
        "Returns a progress overview with counts and blocked-by reasons."
    ),
    "plan_update": (
        "task_id (str, optional); files globs verify depends_on name kind stage status "
        "review_profile parallel_groups acceptance; done via plan_complete."
    ),
    "plan_auto_review": (
        "Prepare a complete review in one call — reads files, measures test coverage, "
        "and builds the delegate_task prompt. "
        "Parameters:\n"
        "- task_id (str, required): The task ID to review\n"
        "- profile (str, optional): Review profile (auto|none|unit-test|api-route|ui-component|security|full). Default: auto\n"
        "- depth (str, optional): Review depth (quick|normal|deep). Default: normal\n"
        "Returns:\n"
        "- status 'ready' → run delegate_task with the 'prompt' field\n"
        "- status 'coverage_failed' → coverage too low, write more tests first\n"
        "- status 'skipped' → no review needed"
    ),
    "plan_review": (
        "Review a task's files using an independent reviewer subagent. "
        "Parameters:\n"
        "- task_id (str, required): The task ID to review\n"
        "- profile (str, optional): Review profile (auto|none|unit-test|api-route|ui-component|security|full). Default: auto\n"
        "- depth (str, optional): Review depth (quick|normal|deep). Default: normal\n"
        "Returns JSON with review status, checks, and result. "
        "The actual review is performed via delegate_task — use build_review_prompt() for the prompt."
    ),
    "plan_review_profiles": (
        "Show all available review profiles with their names, descriptions, and checks. "
        "Use this to see what each profile validates before selecting one for a task."
    ),
    "plan_review_save_result": (
        "Save a review result for a task. "
        "Parameters:\n"
        "- task_id (str, required): The task ID\n"
        "- status (str, optional): 'passed' (default) or 'failed'\n"
        "- issues (list, optional): List of issue dicts\n"
        "- summary (str, optional): Review summary text\n"
        "Persists the result so plan_complete() can pass the review gate. "
        "Call this AFTER running a review via delegate_task."
    ),
    "plan_admin": (
        "Plan-Verwaltung in einem Dispatcher:\n"
        "- op=export: Plan (default: aktiver) als Markdown; optional output=Dateipfad\n"
        "- op=diff: Aenderungen seit Session-Ende (plan_id optional, default: alle)\n"
        "- op=template: User-Templates verwalten; action=list|detail|save|delete, "
        "name, tasks, description, review_profile (Save nach ~/.hermes/plans/templates/).\n"
        "- op=archive_stale: Plaene ohne Aktivitaet seit older_than_days (default 14) "
        "archivieren; dry_run default true, false verschiebt wirklich (Session-Plaene geschont); "
        "Plaene mit in_progress-Tasks werden geschont, solange die mtime juenger als 7 Tage ist "
        "(danach Kandidat), force=true umgeht diesen Schutz; skipped_in_progress im Ergebnis.\n"
        "- op=analyze: read-only Konsistenzbericht (plan_id optional, default aktiver Plan): "
        "Tasks ohne verify/files, verwaiste depends_on, offene Reviews/Waiver/Invalidiert, "
        "alte offene Tasks (>older_than_days), ueberfaellige due, Duplikat-Namen, "
        "feature/bugfix ohne acceptance; max_findings "
        "default 50 (hard cap 50).\n"
        "- op=stats: read-only Kennzahlen (plan_id optional, default aktiver Plan): Tasks "
        "nach Status, Avg-/Median-Zykluszeit abgeschlossener Tasks (created_at->completed_at), "
        "Review-Abdeckung, Waiver-/Invalidiert-Quote, ueberfaellige due, Verify-Auswertung "
        "(runs, failed, failure_rate_pct, tasks_with_evidence aus verify_history/verify_last); "
        "Tasks ohne Zeitstempel werden ausgeschlossen und als missing gezaehlt.\n"
        "Read-only ausser output-Datei, template save/delete und archive_stale mit dry_run=false "
        "(analyze/stats schreiben nie)."
    ),
    "plan_list": (
        "List plans, newest first. Default filter=open (nur aktive offene); filter=finished "
        "oder all=true fuer Historie; include_archived=true nimmt Archiv-Plaene dazu "
        "(sinnvoll mit all=true/filter=finished). "
        "Returns plan_id, goal, progress, finished and whether active. "
        "Use this to see what plans exist before calling plan_select()."
    ),
    "plan_abort": (
        "Abort the active plan or a specific task. "
        "Parameters:\n"
        "- task_id (str, optional): If provided, abort only this task. Otherwise abort the entire plan.\n"
        "Aborted tasks get status 'aborted' and are skipped in progress tracking. "
        "Use plan_create() to start a fresh plan after aborting."
    ),
    "plan_delete": (
        "Permanently delete a plan from disk. "
        "Parameters:\n"
        "- plan_id (str, required): The plan ID to delete.\n"
        "If the deleted plan was active, the active plan is cleared. "
        "This cannot be undone."
    ),
    "plan_select": (
        "Switch to a different saved plan as the active one. "
        "Parameters:\n"
        "- plan_id (str, required): The plan ID to activate.\n"
        "After selecting, call plan_current() to see the current task. "
        "Use plan_list() first to see available plans."
    ),
    "plan_simulate": (
        "Simulate an EXISTING plan to find the critical path and parallelization opportunities. "
        "Parameters:\n"
        "- plan_id (str, optional): Plan ID to simulate (defaults to active plan).\n"
        "Analyzes the dependency graph, finds the critical path (longest chain) and suggests "
        "parallel_groups. Run it after plan_create, before starting tasks with depends_on chains "
        "or before hand-building parallel_groups."
    ),
    "plan_validate": (
        "Validate the integrity of a plan. "
        "Parameters:\n"
        "- plan_id (str, optional): Plan ID to validate. If empty, validates the active plan.\n"
        "Checks: depends_on references exist, no circular dependencies, "
        "verify commands valid, parallel_groups tasks exist, review profiles valid, "
        "no orphan tasks."
    ),
    "plan_duedate": (
        "Set or view a due date for a task. "
        "Parameters:\n"
        "- task_id (str, optional): Task ID. If empty, shows current task's due date.\n"
        "- due (str, optional): ISO-8601 (e.g. '2026-06-25') or relative ('+2d', '+1w', 'morgen', 'tomorrow'). "
        "Omit to view current due date. Pass empty string to clear.\n"
        "Set it as soon as a deadline is named (due is also accepted per task in plan_create). "
        "The pre_llm_call hook then shows a 🟡 DEADLINE SOON or 🔴 DEADLINE OVERDUE warning."
    ),
    "plan_archive": (
        "Move a plan to the archive directory (soft delete). "
        "Parameters:\n"
        "- plan_id (str, required): The plan ID to archive.\n"
        "Archived plans can be listed with plan_list(include_archived=true) "
        "and restored with plan_restore()."
    ),
    "plan_restore": (
        "Restore a plan from the archive back to the plans directory. "
        "Parameters:\n"
        "- plan_id (str, required): The plan ID to restore.\n"
        "Use plan_list(include_archived=true) to find archived plans."
    ),
    "plan_roadmap": (
        "Manage roadmaps — strategic phase overviews. "
        "Parameters:\n"
        "- action (str, required): One of: status, show, to_plan, set, list, create, update, edit-phase, add-phase, remove-phase, delete\n"
        "- name (str, optional): Roadmap name (without .yaml). Auto-selects most recent if omitted.\n"
        "- phase (str, optional): Phase ID for show/to_plan/set/edit-phase/remove-phase commands.\n"
        "- status (str, optional): New status for 'set'/'edit-phase' command (pending|in_progress|completed|blocked).\n"
        "- goal (str, optional): Roadmap-Ziel für 'create'/'update'.\n"
        "- phases (array, optional): Phase list for 'create'.\n"
        "- phase_data (dict, optional): Phase JSON-Objekt für 'add-phase'.\n"
        "- priority (str, optional): Neue Priorität für 'edit-phase' (high|medium|low).\n"
        "- effort (str, optional): Neuer Aufwand für 'edit-phase'.\n"
        "- impact (str, optional): Neuer Impact für 'edit-phase'.\n"
        "- tasks (array, optional): Tasks-Liste für 'edit-phase'.\n"
        "Also accepts cmd= as alias for action= (deprecated).\n"
        "Subcommands:\n"
        "  status      → Show roadmap overview with all phases\n"
        "  show        → Show detail of a single phase (requires phase=)\n"
        "  to_plan     → Convert phase to plan_create tasks (requires phase=)\n"
        "  set         → Update phase status (requires phase= + status=)\n"
        "  list        → List all available roadmaps\n"
        "  create      → Create a new roadmap (requires name= + phases=)\n"
        "  update      → Update roadmap metadata (name=, goal=)\n"
        "  edit-phase  → Update phase properties (phase= + name/priority/effort/impact/tasks/status)\n"
        "  add-phase   → Add a new phase (phase_data= as JSON dict, name= as roadmap name)\n"
        "  remove-phase → Remove a phase (phase=, name= as roadmap name)\n"
        "  delete      → Delete entire roadmap (name=)\n"
        "Example: plan_roadmap(action='status') → zeigt Phasen-Übersicht"
    ),
    "plan_session": (
        "Show active sessions with their plans, locks, and pending notifications. "
        "Parameters:\n"
        "- include_history (bool, optional): Show git-based plan history (default: false)\n"
        "Returns session IDs, plan IDs, goals, lock counts, and notification count. "
        "No Git required for basic session overview."
    ),
    "plan_lock": (
        "Manage resource locks for cross-session coordination. "
        "Parameters:\n"
        "- action (str, required): 'lock', 'unlock', or 'status'\n"
        "- path (str, required): File or directory path to lock/unlock\n"
        "- session_id (str, optional): Session ID (default: auto-detected)\n"
        "Prevents two sessions from editing the same file simultaneously. "
        "File-based, no Git required."
    ),
    "plan_notify": (
        "Send a notification to another session or check own notifications. "
        "Parameters:\n"
        "- action (str, required): 'send' or 'check'\n"
        "- to (str, optional): Target session ID (required for 'send')\n"
        "- message (str, optional): Message text (required for 'send')\n"
        "- kind (str, optional): 'info', 'warning', 'alert' (default: 'info')\n"
        "- session_id (str, optional): Session ID (optional)\n"
        "Notifications appear in the target session's Hook-Banner. "
        "No Git required."
    ),
    "plan_git": (
        "Git operations on the plan store (~/.hermes/plans) and the plan's repos. "
        "Parameters: op (str, required) = init | push | status | sync | stash | branch | tag | pr | history.\n"
        "- init (commit_message): create .git in ~/.hermes/plans once, initial commit\n"
        "- push (remote, branch): git push all configured repos\n"
        "- status: branch, dirty, ahead/behind per repo\n"
        "- sync (remote, branch, push): pull -> add/commit -> push in one step\n"
        "- stash (action push|pop|list, message)\n"
        "- branch (action current|list|create|switch|delete, name, start_point)\n"
        "- tag (action create|list|delete, tag_name, message): annotated on create\n"
        "- pr (title, body, head, base, owner, repo_name): Forgejo PR via API, token from BOT_FORGEJO_TOKEN/FORGEJO_TOKEN\n"
        "- history (plan_id, lines): git log of the plan store\n"
        "Optional: plans work fine without Git; init only needs to be called once."
    ),
    "plan_coord_cleanup": (
        "Clean the shared coordination state: removes stale sessions and file locks. "
        "Run it before touching files that a crashed session still holds.\n"
        "Parameters: session_max_age (min, default 60), lock_max_age (min, default 120), "
        "dry_run (bool, default false — only report, remove nothing)."
    ),
    "plan_search": (
        "Search plans and tasks (case-insensitive) in goal, task_id, name, verify, "
        "files, kind and review_profile. Returns matches with snippet and total. "
        "Parameters: query (str, required), plan_id (optional), "
        "include_archived (bool, default false), limit (default 20, max 100). "
        "Use it to find a plan or task by keyword before plan_list/plan_current."
    ),
}


# ── Trigger-Praefix fuer deferred Tools (0.8.23) ─────────────────────────────
# Hinter tool_search steht je Tool nur eine Katalogzeile; "Use when ..." vorne
# (mit deutschen UND englischen Stichworten) macht die deferred Tools
# auffindbar (code_intel-Muster: Description = Katalogzeile).
_DEFERRED_TRIGGERS = {
    "plan_status": "Use when asked for plan status, progress, Fortschritt, Ueberblick, wo stehen wir (counts, blocked-by).",
    "plan_update": "Use when updating a task:",
    "plan_auto_review": "Use when preparing the review prompt + coverage for a pending review gate (auto review).",
    "plan_review": "Use when a task needs an independent reviewer subagent (review gate, review profile).",
    "plan_review_profiles": "Use when choosing a review profile (welche Profile/Gates: unit-test, security, full, ...).",
    "plan_review_save_result": "Use when saving a subagent review verdict (passed/failed, issues) for plan_complete's gate.",
    "plan_admin": "Use when exporting a plan (markdown), plan diff, templates, analysing or stats (Konsistenz, Export, Kennzahlen).",
    "plan_list": "Use when listing plans: welche Plaene gibt es (open/finished/archived), before plan_select.",
    "plan_abort": "Use when aborting the active plan or one task (Plan abbrechen).",
    "plan_delete": "Use when permanently deleting a plan (Plan loeschen).",
    "plan_select": "Use when switching the active plan to another plan_id (Plan wechseln, auswaehlen).",
    "plan_validate": "Use when validating plan integrity (DAG, files, verify) (Plan validieren).",
    "plan_simulate": "Use when estimating parallel groups and the critical path of a plan (simulieren, parallel_groups).",
    "plan_duedate": "Use when setting or viewing a task due date (Frist, deadline, faellig, Termin).",
    "plan_archive": "Use when archiving finished plans out of the active list (archivieren).",
    "plan_restore": "Use when restoring an archived plan (wiederherstellen).",
    "plan_roadmap": "Use when showing or editing the roadmap / phase overview (Roadmap, Meilensteine, Phasen).",
    "plan_session": "Use when inspecting active sessions, their plans, locks and pending notifications (Session-Uebersicht).",
    "plan_lock": "Use when acquiring or releasing a cross-session resource lock (Lock, Sperre, PLAN_FOLLOW_LOCKS).",
    "plan_notify": "Use when sending or checking notifications to another session (benachrichtigen, notify).",
    "plan_git": "Use when working with plan git state: init/status/sync/push/stash/branch/tag/pr/history (plan_git op=...).",
    "plan_coord_cleanup": "Use when cleaning stale coordination state (dead sessions, stale locks).",
    "plan_search": "Use when searching plans or tasks by keyword (Plan suchen, Task finden).",
}


def _prepend_triggers(descriptions: dict) -> None:
    """Stellt den Trigger-Satz vor die Beschreibung (idempotent)."""
    for name, trigger in _DEFERRED_TRIGGERS.items():
        base = descriptions.get(name)
        if base and not base.startswith("Use when"):
            descriptions[name] = f"{trigger}\n{base}"


_prepend_triggers(TOOL_DESCRIPTIONS)
