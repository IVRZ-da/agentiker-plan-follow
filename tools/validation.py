"""validation.py — Plan validation for plan_follow tools/ subpackage."""


from .. import plan_core
from .._fmt import fmt_ok
from ..review_profiles import PROFILE_NAMES
from .base import (
    _get_active_plan,
    _load_plan,
    logger,
)

# ─── Plan Validation ──────────────────────────────────────────────────────────


def validate_plan(plan_id: str = "") -> dict:
    """Validate the integrity of a plan.

    Checks:
    - All depends_on references exist (no orphan deps)
    - No circular dependencies (DAG check via topological sort)
    - All verify commands are non-empty (or at least syntactically valid)
    - parallel_groups tasks all exist in tasks
    - Review profiles are valid
    - No orphan tasks (not reachable from root tasks)

    Args:
        plan_id: Plan ID to validate. If empty, validates the active plan.

    Returns:
        Dict with status, plan_id, and list of issues/errors.
    """
    # 1. Load plan
    if plan_id:
        plan = _load_plan(plan_id)
        if not plan:
            return {"status": "error", "plan_id": plan_id, "errors": [f"Plan '{plan_id}' not found."]}
    else:
        plan = _get_active_plan()
        if not plan:
            return {"status": "error", "plan_id": "", "errors": ["No active plan."]}
        plan_id = plan["plan_id"]

    errors = []
    warnings = []

    tasks = plan.get("tasks", {})
    all_task_ids = set(tasks.keys())
    groups = plan.get("parallel_groups", {})
    valid_profiles = set(PROFILE_NAMES)

    # 2. Check each task
    for tid, tdef in tasks.items():
        # depends_on checks
        for dep in tdef.get("depends_on", []):
            if dep not in all_task_ids:
                errors.append(f"Task '{tid}': depends_on '{dep}' does not exist.")

        # verify command check
        verify = tdef.get("verify", "")
        if not str(verify or "").strip():
            # Bughunt 2026-11-22 (P2/B-10): ein Task ohne verify wird von
            # auto_verify stillschweigend durchgewunken. Der Plan nennt die Luecke.
            if tdef.get("kind") != "review":
                warnings.append(
                    f"Task '{tid}': kein verify-Command — Abschluss erfolgt ohne Prüfung."
                )
        elif len(verify) < 3:
            warnings.append(f"Task '{tid}': verify-Command '${verify}' seems too short.")

        # review profile check
        profile = tdef.get("review_profile", "none")
        if profile not in valid_profiles and profile is not None:
            warnings.append(f"Task '{tid}': review_profile '{profile}' is not a valid profile.")

        # status check
        valid_statuses = {"pending", "in_progress", "completed", "blocked", "aborted"}
        status = tdef.get("status", "pending")
        if status not in valid_statuses:
            errors.append(f"Task '{tid}': invalid status '{status}'.")

    # 3. Circular dependency check (DAG via topological sort)
    in_degree = {tid: 0 for tid in all_task_ids}
    adj = {tid: [] for tid in all_task_ids}

    for tid, tdef in tasks.items():
        for dep in tdef.get("depends_on", []):
            if dep in all_task_ids:
                adj[dep].append(tid)
                in_degree[tid] = in_degree.get(tid, 0) + 1

    # Wurzeln VOR dem Kahn-Lauf festhalten: Kahn setzt jeden verarbeiteten
    # Knoten auf in_degree 0, danach ist die Wurzelmenge nicht mehr ablesbar.
    initial_in_degree = dict(in_degree)

    # Kahn's algorithm
    queue = [tid for tid, deg in in_degree.items() if deg == 0]
    visited = 0
    while queue:
        node = queue.pop(0)
        visited += 1
        for neighbor in adj.get(node, []):
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    if visited != len(all_task_ids):
        cycle_tasks = [tid for tid, deg in in_degree.items() if deg > 0]
        errors.append(f"Circular dependencies detected between: {', '.join(cycle_tasks)}")

    # 4. Orphan tasks (nicht von einer Wurzel erreichbar)
    if len(all_task_ids) > 1:
        # ACHTUNG: in_degree ist nach dem Kahn-Lauf oben mutiert (alle
        # verarbeiteten Knoten stehen auf 0). Wer daraus die Wurzeln ableitet,
        # bekommt ALLE Knoten — der Orphan-Check war dadurch immer leer
        # (Bughunt 2026-11-22, P2/B-13). Deshalb die Kopie von vorher.
        reachable = set()
        root_tasks = [tid for tid, deg in initial_in_degree.items() if deg == 0]
        # BFS from roots
        stack = list(root_tasks)
        while stack:
            node = stack.pop()
            if node in reachable:
                continue
            reachable.add(node)
            for neighbor in adj.get(node, []):
                stack.append(neighbor)
        orphaned = all_task_ids - reachable
        if orphaned and len(orphaned) < len(all_task_ids):
            # Only show as warning if not ALL tasks are orphaned (single-task plan)
            orphans_str = ", ".join(sorted(orphaned)[:5])
            if len(orphaned) > 5:
                orphans_str += f" ... and {len(orphaned)-5} more"
            warnings.append(f"Orphaned tasks (no connection to root): {orphans_str}")

    # 5. parallel_groups consistency
    if groups:
        all_group_task_ids = set()
        for gid, group in groups.items():
            for group_tid in group.get("tasks", []):
                if group_tid not in all_task_ids:
                    errors.append(f"parallel_group '{gid}': Task '{group_tid}' does not exist in tasks.")
                all_group_task_ids.add(group_tid)

    result = {
        "status": "valid" if not errors else "invalid",
        "plan_id": plan_id,
        "goal": plan.get("goal", "")[:60],
    }
    # 6. Branch naming convention check (optional, warning only)
    try:
        import os as _os
        import subprocess
        repos_to_check = []
        single_repo = plan.get("repo", "")
        multi_repos = plan.get("repos", [])
        if multi_repos:
            repos_to_check = list(multi_repos)
        elif single_repo:
            repos_to_check = [single_repo]

        for repo in repos_to_check:
            # .git kann eine DATEI sein (Worktree/Submodul); isdir uebersprang
            # die Branch-Pruefung dort still (Bughunt R15-C9).
            if not _os.path.exists(_os.path.join(repo, ".git")):
                continue
            br = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=repo, capture_output=True, text=True, timeout=5,
            )
            branch = br.stdout.strip() if br.returncode == 0 else ""
            if branch and branch not in ("main", "master"):
                valid_prefixes = \
                    ["feat/", "fix/", "refactor/", "chore/", "docs/", "test/", "release/"]
                if not any(branch.startswith(p) for p in valid_prefixes):
                    warnings.append(
                        f"Branch '{branch}' in repo '{_os.path.basename(repo)}' "
                        f"doesn't follow convention. Expected prefix: "
                        f"{', '.join(valid_prefixes)}"
                    )
    except Exception:
        logger.debug("Validation Git check failed (non-blocking)")
        pass  # Non-blocking: Git-Fehler blockieren nicht die Validierung

    if errors:
        result["errors"] = errors
    if warnings:
        result["warnings"] = warnings
    if not errors and not warnings:
        result["summary"] = "Plan ist konsistent und vollständig."
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════


def plan_validate_tool(args: dict, **kwargs) -> str:
    """Validate the integrity of a plan (deps, cycles, profiles, orphan tasks)."""
    plan_id = args.get("plan_id", "")
    result = plan_core.validate_plan(plan_id)
    return fmt_ok(result)
