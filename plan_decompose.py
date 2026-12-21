"""plan_decompose.py — Hierarchical Plan Decomposition (HTN-Style).

Ermöglicht Compound Tasks mit Sub-Tasks. Ein Compound-Task ist ein Task
der mehrere Sub-Tasks enthält. Der Status des Compound-Tasks wird aus
dem Status seiner Sub-Tasks aggregiert.

Usage:
    plan_decompose expand task_id   → Zeigt Sub-Tasks eines Compound-Tasks
    plan_decompose collapse task_id → Kollabiert Sub-Tasks zurück zum Parent
    plan_decompose status task_id   → Zeigt Sub-Task-Status
"""

from __future__ import annotations

from .tools.base import PlanConflictError, _get_active_plan, _save_plan
from .tools.task import mutate_task as _mutate_task


def expand_task(task_id: str) -> dict:
    """Expand a compound task into its sub-tasks.

    Makes sub-tasks visible in the plan's task list by promoting them
    to top-level tasks with proper depends_on.

    Args:
        task_id: The compound task ID to expand.

    Returns:
        Dict with status and promoted subtasks.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    subtasks = task.get("subtasks", [])
    if not subtasks:
        return {"status": "error", "message": f"Task '{task_id}' has no sub-tasks."}

    # Ein abgeschlossener/abgebrochener Compound darf nicht still wieder
    # aufgehen (Bughunt R15-C12).
    if task.get("status") in ("completed", "aborted"):
        return {
            "status": "error",
            "message": (
                f"Task '{task_id}' ist {task.get('status')} — expand wuerde ihn wieder "
                f"oeffnen. Erst plan_update(status='pending') setzen."
            ),
        }

    promoted: list[str] = []
    extra: list = []
    ergebnis: dict = {}

    def _apply(p: dict, t: dict) -> bool:
        nonlocal promoted
        parent_deps = list(t.get("depends_on", []) or [])
        prev_id = None
        for st in t.get("subtasks", []) or []:
            stid = st.get("id", "")
            if not stid:
                continue
            if stid not in p["tasks"]:
                # Ketten-Dependencies statt Parent-Dependency: der Parent bleibt nach
                # dem Expand in_progress und ist damit NIE "completed" — jeder Subtask
                # mit depends_on=[parent] war dauerhaft blockiert, nach dem ersten
                # Abschluss sprang der Cursor aus der Gruppe heraus (Bughunt R15-C1).
                if prev_id is None:
                    deps = parent_deps + list(st.get("depends_on", []) or [])
                else:
                    deps = [prev_id]
                st_entry = {
                    "id": stid,
                    "name": st.get("name", stid),
                    "status": "pending",
                    "files": st.get("files", []),
                    "verify": st.get("verify", ""),
                    "review_profile": st.get("review_profile", t.get("review_profile", "none")),
                    "review_result": None,
                    "depends_on": deps,
                    "_parent_task": task_id,
                }
                p["tasks"][stid] = st_entry
                promoted.append(stid)
            prev_id = stid

        # Promotete Subtasks direkt hinter den Compound haengen: am Listenende
        # standen sie hinter spaeteren Tasks, und _advance_linear (sucht ab dem
        # Listenanfang) sprang nach dem ersten Subtask aus der Gruppe heraus
        # (Bughunt R15-C1).
        if promoted:
            ordered: dict = {}
            for tid, tdef in p["tasks"].items():
                if tid in promoted:
                    continue
                ordered[tid] = tdef
                if tid == task_id:
                    for st_id in promoted:
                        ordered[st_id] = p["tasks"][st_id]
            p["tasks"] = ordered

        t["status"] = "in_progress"
        t["subtasks_expanded"] = True
        if p.get("current_task") == task_id and promoted:
            p["current_task"] = promoted[0]
            p["tasks"][promoted[0]]["status"] = "in_progress"
        # Neue Tasks ebenfalls an die Stage-Bruecke melden (0.6.9, Review p4):
        # sonst bekommen promotete Sub-Tasks nur als current_task einen State.
        extra.clear()
        extra.extend(p["tasks"][stid] for stid in promoted if stid in p["tasks"])
        ergebnis["current_task"] = p.get("current_task")
        return True

    # Ein Mutationspfad (0.6.9): mutate_task uebernimmt Save + Stage-Sync/Review-Pfad.
    if _mutate_task(task_id, apply=_apply, after_tasks=extra) is None:
        return {"status": "error", "message": f"Task '{task_id}' konnte nicht expandiert werden."}
    return {
        "status": "expanded",
        "task_id": task_id,
        "subtasks_promoted": len(promoted),
        "subtasks": subtasks,
        "current_task": ergebnis.get("current_task"),
    }


def collapse_task(task_id: str) -> dict:
    """Collapse sub-tasks back into their parent compound task.

    Removes promoted sub-tasks from the plan's task list and updates
    the compound task's status based on sub-task completion.

    Args:
        task_id: The compound task ID to collapse.

    Returns:
        Dict with status.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    subtasks = task.get("subtasks", [])
    if not subtasks:
        return {"status": "error", "message": f"Task '{task_id}' has no sub-tasks."}

    # Nur Stunden abbauen, die wirklich im Plan stehen. Ohne diese Pruefung
    # blieb all_completed=True, wenn nie expandiert wurde — der Compound wurde
    # als 'completed' gespeichert, ohne dass ein Subtask existierte (R13-04).
    expanded_ids = [st.get("id", "") for st in subtasks if st.get("id", "") in plan["tasks"]]
    if not expanded_ids:
        return {
            "status": "error",
            "message": (
                f"Task '{task_id}' ist nicht expandiert (keine Subtasks im Plan) — "
                f"collapse wuerde ihn faelschlich als erledigt markieren. Erst "
                f"plan_decompose(action='expand') aufrufen."
            ),
        }

    ergebnis: dict = {}

    def _apply(p: dict, t: dict) -> bool:
        # Snapshot aus dem übergebenen Plan: verschiebt sich zwischen Vorprüfung
        # und Mutation etwas, gilt der frische Stand (0.6.9, Review p4).
        expanded = [st.get("id", "") for st in (t.get("subtasks") or [])
                    if st.get("id", "") in p["tasks"]]
        # Calculate aggregate status
        all_completed = True
        any_in_progress = False
        any_aborted = False

        for st in t.get("subtasks", []) or []:
            stid = st.get("id", "")
            if stid not in expanded:
                continue
            st_status = p["tasks"].get(stid, {}).get("status", "pending")
            if st_status != "completed":
                all_completed = False
            if st_status == "in_progress":
                any_in_progress = True
            if st_status == "aborted":
                any_aborted = True
            # Remove promoted sub-task
            p["tasks"].pop(stid, None)

        # depends_on anderer Tasks aufraeumen: sonst zeigen sie auf geloeschte
        # Tasks, _find_next_linear wartet ewig auf deren 'completed' und der Plan
        # haengt still (R13-05).
        for other in p["tasks"].values():
            deps = other.get("depends_on")
            if isinstance(deps, list):
                cleaned = [d for d in deps if d not in expanded]
                if cleaned != deps:
                    other["depends_on"] = cleaned

        # Set compound task status based on sub-tasks
        if all_completed:
            t["status"] = "completed"
        elif any_aborted:
            t["status"] = "aborted"
        elif any_in_progress:
            t["status"] = "in_progress"
        else:
            t["status"] = "pending"

        t["subtasks_expanded"] = False
        # Cursor nur auf einen offenen Compound setzen: vorher zeigte plan_current
        # nach dem Collapse den gerade abgeschlossenen Task (Bughunt R15-C2).
        if t["status"] in ("completed", "aborted"):
            p["current_task"] = None
            try:
                from .tools.auto import _find_next_linear

                nxt = _find_next_linear(p["tasks"], task_id)
            except Exception:  # pragma: no cover - Anzeige darf nie werfen
                nxt = None
            if nxt:
                p["current_task"] = nxt
                p["tasks"][nxt]["status"] = "in_progress"
        else:
            p["current_task"] = task_id
        ergebnis["aggregate_status"] = t["status"]
        ergebnis["current_task"] = p.get("current_task")
        ergebnis["subtasks_collapsed"] = len(expanded)
        return True

    # Ein Mutationspfad (0.6.9): mutate_task uebernimmt Save + Stage-Sync/Review-Pfad.
    if _mutate_task(task_id, apply=_apply) is None:
        return {"status": "error", "message": f"Task '{task_id}' konnte nicht kollabiert werden."}
    return {
        "status": "collapsed",
        "task_id": task_id,
        "aggregate_status": ergebnis.get("aggregate_status"),
        # len(subtasks) meldete auch nicht-promotete Subtasks als entfernt
        # (Bughunt R15-C11).
        "subtasks_collapsed": ergebnis.get("subtasks_collapsed", len(expanded_ids)),
        "current_task": ergebnis.get("current_task"),
    }


def get_subtask_status(task_id: str) -> dict:
    """Get the status of all sub-tasks for a compound task.

    Args:
        task_id: The compound task ID.

    Returns:
        Dict with subtask status breakdown.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    subtasks = task.get("subtasks", [])
    if not subtasks:
        return {"status": "error", "message": f"Task '{task_id}' has no sub-tasks."}

    results = []
    for st in subtasks:
        stid = st.get("id", "")
        if stid in plan["tasks"]:
            st_data = plan["tasks"][stid]
            results.append({
                "id": stid,
                "name": st_data.get("name", ""),
                "status": st_data.get("status", "pending"),
                "files": st_data.get("files", []),
            })
        else:
            results.append({
                "id": stid,
                "name": st.get("name", ""),
                "status": "not_expanded",
            })

    return {
        "status": "ok",
        "task_id": task_id,
        "task_name": task.get("name", ""),
        "subtasks": results,
        "expanded": task.get("subtasks_expanded", False),
        "count": len(subtasks),
        "completed": sum(1 for r in results if r["status"] == "completed"),
    }


def create_compound_task(name: str, subtasks: list[dict], task_id: str = "") -> dict:
    """Create a compound task with sub-tasks in the active plan.

    Args:
        name: Compound task name.
        subtasks: List of sub-task dicts (id, name, files, verify, depends_on required).
        task_id: Optional task ID (auto-generated if empty).

    Returns:
        Dict with created task info.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    if not task_id:
        # ct{len+1} kollidierte, sobald ein anderer Task geloescht wurde
        # (Bughunt R15-C13).
        n = len(plan["tasks"]) + 1
        while f"ct{n}" in plan["tasks"]:
            n += 1
        tid = f"ct{n}"
    else:
        tid = task_id
    if tid in plan["tasks"]:
        return {"status": "error", "message": f"Task '{tid}' already exists."}

    compound_task = {
        "id": tid,
        "name": name,
        "status": "pending",
        "files": [],
        # Leer statt "echo '✅ …'": ein verify, der strukturell nie fehlschlagen
        # kann, ist ein Schein-Gate (Hausregel; Bughunt R16-B13). Leer heisst
        # "Ops-Task ohne pruefbares Artefakt" — plan_complete nennt die Luecke.
        "verify": "",
        "review_profile": "none",
        "review_result": None,
        "depends_on": [],
        "subtasks": subtasks,
        "subtasks_expanded": False,
        "_is_compound": True,
    }
    plan["tasks"][tid] = compound_task

    # First sub-task should depend on this task's dependencies
    if subtasks:
        first_st = subtasks[0]
        first_st["depends_on"] = first_st.get("depends_on", [])
        if plan.get("current_task"):
            first_st["depends_on"].insert(0, plan["current_task"])

    _save_plan(plan)
    return {
        "status": "created",
        "task_id": tid,
        "name": name,
        "subtasks": len(subtasks),
    }


def prepare_delegation(task_id: str) -> dict:
    """Prepare a task for delegation to a subagent.

    Returns a structured prompt that can be used with delegate_task
    to have a subagent execute the task autonomously.

    Args:
        task_id: Task ID to delegate.

    Returns:
        Dict with delegation prompt and task context.
    """
    plan = _get_active_plan()
    if not plan:
        return {"status": "error", "message": "No active plan."}

    task = plan["tasks"].get(task_id)
    if not task:
        return {"status": "error", "message": f"Task '{task_id}' not found."}

    plan_id = plan.get("plan_id", "unknown")
    plan_goal = plan.get("goal", "")
    task_name = task.get("name", task_id)
    task_files = task.get("files", [])
    task_verify = task.get("verify", "")
    task_profile = task.get("review_profile", "none")

    prompt_lines = [
        f"## Delegated Task: {task_name} (ID: {task_id})",
        "",
        f"**Plan:** {plan_goal}",
        f"**Plan ID:** {plan_id}",
        "",
        "### Task Files",
    ]

    if task_files:
        for f in task_files:
            prompt_lines.append(f"- `{f}`")
    else:
        prompt_lines.append("(no specific files declared — check the plan goal)")

    prompt_lines.extend([
        "",
        "### Verify Command",
        "```bash",
        f"{task_verify}",
        "```",
        "",
        "### Review Profile",
        task_profile,
        "",
        "### Instructions",
        "1. Implement the necessary changes",
        "2. Run the verify command to confirm success",
        "3. Report back with a summary of what was done",
    ])

    return {
        "status": "ready",
        "task_id": task_id,
        "task_name": task_name,
        "plan_id": plan_id,
        "delegation_prompt": "\n".join(prompt_lines),
        "toolsets": ["terminal", "file"],
        "suggestion": f"Nutze delegate_task(goal='{task_name}', context=delegation_prompt)",
    }


# ─── Tool Handlers (moved from tools/handlers_misc.py) ──────────────────────

from . import plan_core  # noqa: E402
from ._fmt import fmt_err, fmt_ok  # noqa: E402


def plan_decompose_tool(args: dict, **kwargs) -> str:
    """Manage hierarchical task decomposition (compound tasks with sub-tasks).

    Subcommands:
    - expand task_id=X: Expand compound task into sub-tasks
    - collapse task_id=X: Collapse sub-tasks back to compound
    - status task_id=X: Show sub-task status breakdown
    - create name=X subtasks=Y: Create a compound task

    Parameters:
    - action (str, required): 'expand', 'collapse', 'status', or 'create'
    - task_id (str, optional): Task ID for expand/collapse/status
    - name (str, optional): Compound task name for create
    - subtasks (list, optional): Sub-task definitions for create
    """
    action = args.get("action", "")
    if not action:
        return fmt_err("action is required (expand, collapse, status, create)")

    if action == "expand":
        task_id = args.get("task_id", "")
        if not task_id:
            return fmt_err("task_id is required for expand")
        try:
            result = expand_task(task_id)
        except PlanConflictError as exc:
            return fmt_err(
                f"{exc}\nDer Plan wurde von einem anderen Prozess geaendert. "
                "Erneut plan_current() lesen und den Schritt wiederholen."
            )
        return fmt_ok(result)
    elif action == "collapse":
        task_id = args.get("task_id", "")
        if not task_id:
            return fmt_err("task_id is required for collapse")
        try:
            result = collapse_task(task_id)
        except PlanConflictError as exc:
            return fmt_err(
                f"{exc}\nDer Plan wurde von einem anderen Prozess geaendert. "
                "Erneut plan_current() lesen und den Schritt wiederholen."
            )
        return fmt_ok(result)
    elif action == "status":
        task_id = args.get("task_id", "")
        if not task_id:
            return fmt_err("task_id is required for status")
        result = get_subtask_status(task_id)
        return fmt_ok(result)
    elif action == "create":
        name = args.get("name", "")
        subtasks = args.get("subtasks", [])
        if not name or not subtasks:
            return fmt_err("name and subtasks are required for create")
        task_id = args.get("task_id", "")
        result = create_compound_task(name, subtasks, task_id)
        return fmt_ok(result)
    elif action == "delegate":
        task_id = args.get("task_id", "")
        if not task_id:
            return fmt_err("task_id is required for delegate")
        # Prepare delegation prompt for a task
        plan = plan_core._get_active_plan()
        if not plan:
            return fmt_err("No active plan.")
        task = plan["tasks"].get(task_id)
        if not task:
            return fmt_err(f"Task '{task_id}' not found.")
        result = prepare_delegation(task_id)
        return fmt_ok(result)
    return fmt_err(f"Unknown action '{action}'")
