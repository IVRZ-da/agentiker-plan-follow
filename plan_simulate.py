"""plan_simulate.py — What-If-Simulation für plan_follow.

Analysiert den Abhängigkeitsgraphen eines Plans: kritischer Pfad,
Parallelisierungspotenzial, geschätzte Laufzeit.

(Bis 0.8.2 lag hier auch ``plan_suggest``; das Tool wurde in 0.8.3 entfernt.)
"""

from __future__ import annotations


def simulate_plan(plan: dict) -> dict:
    """Analyze a plan's dependency graph and suggest optimizations.

    Calculates:
    - Critical path (longest chain of dependent tasks)
    - Parallelization opportunities
    - Estimated wall-clock time

    Args:
        plan: Plan dict with tasks and optional parallel_groups.

    Returns:
        Dict with simulation results.
    """
    tasks = plan.get("tasks", {})
    parallel_groups = plan.get("parallel_groups", {})

    if not tasks:
        return {"status": "error", "message": "Plan hat keine Tasks"}

    # Build dependency graph
    task_ids = list(tasks.keys())
    task_names = {tid: tasks[tid].get("name", tid) for tid in task_ids}

    # Find critical path (longest depends_on chain)
    def _path_length(tid: str, visited: set = None) -> int:
        if visited is None:
            visited = set()
        if tid in visited:
            return 0  # cycle protection
        visited.add(tid)
        deps = tasks[tid].get("depends_on", [])
        # R18-C5: String-depends_on ('t1') wurde zeichenweise iteriert → Abhaengigkeit
        # fiel still weg, Critical Path zu klein.
        if isinstance(deps, str):
            deps = [deps]
        elif not isinstance(deps, (list, tuple)):
            deps = []
        # Nur existierende Dependencies zaehlen: ein leerer Generator warf
        # ValueError, sobald eine Phantom-Dependency im Plan stand (R13-13).
        known = [d for d in deps if d in tasks]
        if not known:
            return 1
        return 1 + max(_path_length(d, set(visited)) for d in known)

    depths = {tid: _path_length(tid) for tid in task_ids}
    max_depth = max(depths.values()) if depths else 0

    # Tasks sorted by depth = topological order
    sorted_tasks = sorted(task_ids, key=lambda t: (depths.get(t, 0), t))

    # Parallel opportunities (same depth = can run in parallel if no depends_on conflict)
    depth_groups = {}
    for tid in sorted_tasks:
        d = depths.get(tid, 0)
        depth_groups.setdefault(d, []).append(task_names.get(tid, tid))

    # Estimate with vs without parallel_groups
    sequential_estimate = len(task_ids)  # 1 unit per task
    parallel_estimate = max_depth  # critical path length

    # Parse parallel_groups suggestions
    suggestion = None
    if parallel_estimate < sequential_estimate and len(task_ids) > 2:
        suggestion = {
            "note": "Parallele Ausführung möglich",
            "estimated_speedup": f"{sequential_estimate - parallel_estimate} task-units saved",
            "parallel_groups": {},
        }
        # Suggest forming groups from same-depth tasks
        for d, tnames in depth_groups.items():
            if len(tnames) > 1:
                gid = f"g{d}"
                # Find actual task IDs for names
                tids_in_group = [tid for tid in task_ids if task_names.get(tid) in tnames]
                suggestion["parallel_groups"][gid] = {"tasks": tids_in_group}

    results = {
        "status": "ok",
        "task_count": len(task_ids),
        "critical_path_length": max_depth,
        "sequential_estimate": f"{sequential_estimate} task-units",
        "parallel_estimate": f"{parallel_estimate} task-units (best case)",
        "parallel_possible": max_depth < sequential_estimate,
        "critical_path_tasks": [task_names.get(tid, tid) for tid in sorted_tasks
                                if depths.get(tid) == max_depth],
        "depth_groups": depth_groups,
        "suggestion": suggestion,
    }

    # Add parallel_groups info if available
    if parallel_groups:
        results["current_parallel_groups"] = dict(parallel_groups)

    return results


# ─── Tool Handlers (imported by plan_tools.py) ─────────────────────────────

from . import plan_core  # noqa: E402
from ._fmt import fmt_err, fmt_ok  # noqa: E402


def plan_simulate_tool(args: dict, **kwargs) -> str:
    """Simulate a plan to find critical path and parallelization opportunities.

    Parameters:
    - plan_id (str, optional): Plan ID to simulate (defaults to active plan).
    """
    plan_id = args.get("plan_id", "")
    plan = None
    if plan_id:
        plan = plan_core._load_plan(plan_id)
        if not plan:
            return fmt_err(f"Plan '{plan_id}' not found.")
    else:
        plan = plan_core._get_active_plan()
        if not plan:
            return fmt_err("No active plan.")
    result = simulate_plan(plan)
    return fmt_ok(result)
