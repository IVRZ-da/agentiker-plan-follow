"""Tool descriptions for plan_follow plugin — ausgelagert aus __init__.py."""

TOOL_DESCRIPTIONS = {
    "plan_create": (
        "Create the tracked plan for any task >~2 minutes. Default planner — never write an "
        "ad-hoc markdown plan.\n"
        "Supply the tasks either as template=<name> (incl. free for non-code ops) or as "
        "tasks=[...] (tasks wins). Without either the call fails.\n"
        "Every verify command must be able to fail (no echo/true/$? masks).\n"
        "An automatic peer review runs before the plan is persisted: it may repair "
        "verify/files, and a critical finding stops the plan (status=error).\n"
        "Returns status, plan_id, current_task and a compact peer_review summary."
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
        "- auto_verify (bool, optional): Run the task's verify command automatically (default: false)\n"
        "- auto_retry (int, optional): Auto-retry verify up to N times on failure (default: 0)\n"
        "- auto_commit (bool, optional): Git-commit task files after completion (default: false)\n"
        "Before completing, checks review gate, runs auto-verify (if enabled), and checks git diff for drift. "
        "Returns verification results and the next task to work on."
    ),
    "plan_verify": (
        "Check for drift: compare current git changes against the plan's task scope. "
        "Returns list of unplanned files if drift detected. "
        "Call this before plan_complete to catch scope creep."
    ),
    "plan_status": (
        "Show all tasks with their current status (pending/in_progress/completed/blocked). "
        "Returns a progress overview with counts and blocked-by reasons."
    ),
    "plan_todo": (
        "Manage your task list for the active plan. "
        "Replaces the built-in `todo` tool.\n"
        "Read mode (no parameters):\n"
        "- Returns ALL tasks of the active plan as a compact todo list.\n"
        "- Output: {todos: [...], summary: {total, pending, in_progress, completed, cancelled}}\n"
        "Write mode (todos + merge=true):\n"
        "- Set status to 'completed' → completes the task via plan_complete\n"
        "- Other status changes are ignored (plan manages status internally)\n"
    ),
    "plan_update": (
        "Update a task's properties without aborting the plan. task_id (str, optional); "
        "changes: files, globs, verify, depends_on, name, kind, stage, status, review_profile, "
        "parallel_groups; completed nur via plan_complete."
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
    "plan_template": (
        "Manage user-defined plan templates. "
        "Parameters:\n"
        "- action (str, required): 'list', 'detail', 'save', or 'delete'\n"
        "- name (str, optional): Template name (required for detail/save/delete)\n"
        "- tasks (list, optional): List of task dicts (required for save)\n"
        "- description (str, optional): Template description (for save)\n"
        "- review_profile (str, optional): Review profile (for save, default: none)\n"
        "User templates are stored as YAML in ~/.hermes/plans/templates/."
    ),
    "plan_suggest": (
        "Suggest a plan decomposition for a goal by analyzing the project. "
        "Parameters:\n"
        "- goal (str, required): The goal to generate suggestions for.\n"
        "- project_root (str, optional): Project root path.\n"
        "Scans project type, frameworks, and matching patterns to suggest "
        "an appropriate template and task list. Use the output with plan_create()."
    ),
    "plan_time": (
        "Track time spent on tasks. "
        "Parameters:\n"
        "- action (str, required): 'start', 'stop', 'status', or 'history'\n"
        "- task_id (str, optional): Task ID\n"
        "- plan_id (str, optional): Plan ID\n"
        "Use start when beginning a task, stop when completing. "
        "History shows all tracked time entries."
    ),
    "plan_simulate": (
        "Simulate an EXISTING plan to find the critical path and parallelization opportunities. "
        "Parameters:\n"
        "- plan_id (str, optional): Plan ID to simulate (defaults to active plan).\n"
        "Analyzes the dependency graph, finds the critical path (longest chain) and suggests "
        "parallel_groups. Run it after plan_create, before starting tasks with depends_on chains "
        "or before hand-building parallel_groups."
    ),
    "plan_sync": (
        "Sync plans with external systems. "
        "Parameters:\n"
        "- action (str, required): 'github', 'export', or 'import'\n"
        "- plan_id (str, optional): Plan ID (defaults to active plan)\n"
        "- repo (str, optional): GitHub repo (owner/repo, for github action)\n"
        "- markdown (str, optional): Markdown content (for import action)\n"
        "Sync creates GitHub Issues from plan tasks. "
        "Export produces Markdown. Import parses Markdown back to a plan."
    ),
    "plan_decompose": (
        "Manage hierarchical task decomposition (compound tasks with sub-tasks). "
        "Parameters:\n"
        "- action (str, required): 'expand', 'collapse', 'status', 'create', or 'delegate'\n"
        "- task_id (str, optional): Task ID for expand/collapse/status/delegate\n"
        "- name (str, optional): Compound task name for create\n"
        "- subtasks (list, optional): Sub-task definitions for create\n"
        "- delegate: Prepares a task for execution by a subagent via delegate_task.\n"
        "Compound tasks aggregate sub-task status. "
        "Expanded sub-tasks become top-level tasks with '_parent_task' marker."
    ),
    "plan_list": (
        "List all plans (including completed and aborted ones), newest first. "
        "Returns plan_id, goal, progress, and whether each plan is currently active. "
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
    "plan_diff": (
        "Compare the current plans with the snapshot written at the end of the last "
        "session (plan_hooks.on_session_finalize): added/removed plans, added/removed "
        "tasks, status changes and current_task changes. Read-only. "
        "Parameters: plan_id (optional, default all plans). "
        "Returns snapshot 'fehlt' with the snapshot path when none exists yet."
    ),
    "plan_export": (
        "Export a plan (default: the active plan) as Markdown: goal, progress, "
        "every task with status, kind, review_profile, depends_on, files and verify. "
        "Parameters: plan_id (optional), output (optional file path). Without output "
        "the Markdown is returned as the result; with output it is written to the file."
    ),
        }
