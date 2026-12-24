"""Git tool handlers for plan_follow plugin."""
from __future__ import annotations

import logging

from .. import plan_core
from .._fmt import fmt_err, fmt_info, fmt_ok
from .auto import _is_git_repo
from .paths import assert_writable

logger = logging.getLogger("plan_follow")


def plan_history_tool(args: dict, **kwargs) -> str:
    """Show git-based plan history or hint to activate Git.

    Parameters:
    - plan_id (str, optional): Plan ID. If empty, shows current plan's history.
    - lines (int, optional): Number of log lines to show (default: 10)
    """

    plan_id = args.get("plan_id", "")
    lines = args.get("lines", 10)

    # Get plan_id from active plan if not specified
    if not plan_id:
        current = plan_core.get_current_task()
        if not current:
            return fmt_err("No active plan and no plan_id provided.")
        plan_id = current["plan_id"]

    git_dir = plan_core.PLANS_DIR / ".git"
    if not git_dir.exists():
        return fmt_info(
            "Keine Git-Versionierung aktiv.\n"
            "  Verwende plan_git(op='init') um Git zu aktivieren.\n"
            "  Oder: cd ~/.hermes/plans && git init && git add . && git commit -m 'initial'\n"
            "  Aktuell ist nur der letzte Plan-Stand gespeichert."
        )

    import subprocess
    try:
        # Get git log for this plan
        result = subprocess.run(
            ["git", "log", "--oneline", f"-{lines}", "--", f"{plan_id}.json"],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )
        if not result.stdout.strip():
            return fmt_info(f"Keine Git-History für Plan '{plan_id[:50]}'.")

        # Add stats per commit
        detailed = subprocess.run(
            ["git", "log", "--oneline", f"-{lines}", "--stat", "--", f"{plan_id}.json"],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )

        return fmt_ok({
            "status": "active",
            "plan_id": plan_id,
            "history": result.stdout.strip(),
            "details": detailed.stdout.strip(),
        })
    except Exception as e:
        return fmt_err(f"Git history failed: {e}")


def plan_git_init_tool(args: dict, **kwargs) -> str:
    """Initialize a Git repo in ~/.hermes/plans/ for plan versioning.

    Also creates an initial commit with all existing plans.
    This is optional — plans work fine without Git.

    Parameters:
    - commit_message (str, optional): Initial commit message (default: 'plan: initial')
    """

    git_dir = plan_core.PLANS_DIR / ".git"
    if git_dir.exists():
        return fmt_info("Git-Versionierung bereits aktiv in ~/.hermes/plans/")

    assert_writable(git_dir)

    commit_msg = args.get("commit_message", "plan: initial commit")

    import subprocess
    try:
        # git init
        init = subprocess.run(
            ["git", "init"],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )
        if init.returncode != 0:
            return fmt_err(f"git init failed: {init.stderr[:200]}")

        # .gitignore for temp files
        gitignore = plan_core.PLANS_DIR / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text("*.tmp\n.session-logs/\n", encoding="utf-8")

        # git add + initial commit
        add = subprocess.run(
            ["git", "add", "--", "."],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )
        if add.returncode != 0:
            return fmt_err(f"git add failed: {(add.stderr or add.stdout)[:200]}")
        commit = subprocess.run(
            # Identitaet explizit: ohne globale git-Config (Server, CI, Tests)
            # scheiterte der Commit und der Plan blieb unversioniert.
            ["git", "-c", "user.name=plan-follow", "-c", "user.email=plan-follow@localhost",
             "commit", "-m", commit_msg],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=30,
        )
        # Ein fehlgeschlagener Commit darf nicht als "1 initial commit" gemeldet
        # werden (Bughunt R14, P2). Maßgeblich ist, ob HEAD existiert — "nothing
        # to commit" ist bei vorhandener History kein Fehler.
        head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )
        if head.returncode != 0:
            return fmt_err(
                f"git commit failed (kein HEAD): {(commit.stderr or commit.stdout)[:300]}"
            )
        count = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=plan_core.PLANS_DIR, capture_output=True, text=True, timeout=10,
        )
        commits = count.stdout.strip() if count.returncode == 0 else "1"

        return fmt_ok({
            "status": "initialized",
            "path": str(plan_core.PLANS_DIR),
            "commits": f"{commits} commit(s) with all existing plans",
            "message": "Git-Versionierung aktiviert. Pläne werden jetzt automatisch versioniert.",
        })
    except Exception as e:
        return fmt_err(f"Git init failed: {e}")


_BAD_GIT_STATUS = {"failed", "error", "cancelled", "blocked"}
# Repos ohne .git werden uebersprungen; plan_core liefert sie als "skipped"
# oder "no_git". Ein einzelnes solches Repo ist kein Fehler, ein Lauf, in dem
# NUR solche Repos stehen, sehr wohl (Tippfehler im Plan-Repo) — bis 0.5.54
# meldete der Lauf dann gruen "Success" (Bughunt R15, P2).
_SKIP_GIT_STATUS = {"skipped", "no_git"}


def _git_aggregate_status(rows: list) -> str:
    """Gesamtstatus fuer ein Git-Panel: ok nur, wenn wirklich etwas passierte."""
    if not rows:
        return "error"
    bad = [r for r in rows if isinstance(r, dict) and r.get("status") in _BAD_GIT_STATUS]
    skipped = [r for r in rows if isinstance(r, dict) and r.get("status") in _SKIP_GIT_STATUS]
    if bad:
        return "error" if len(bad) == len(rows) else "partial"
    if len(skipped) == len(rows):
        return "error"
    return "ok"


def _git_skip_hint(rows: list) -> dict:
    """Ergaenzt einen Klartext, wenn alle Repos ohne .git waren."""
    skipped = [r for r in rows if isinstance(r, dict) and r.get("status") in _SKIP_GIT_STATUS]
    if rows and len(skipped) == len(rows):
        return {"message": "Kein Repo mit .git gefunden — repo=<pfad> pruefen."}
    return {}


def plan_git_push_tool(args: dict, **kwargs) -> str:
    """Git-push to remote for the task's repos.

    Parameters:
    - remote (str, optional): Remote name (default: origin)
    - branch (str, optional): Branch to push (default: current branch)
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    remote = args.get("remote", "origin")
    branch = args.get("branch", None)

    result = plan_core.auto_push(repos, remote, branch)
    rows = (result or {}).get("results")
    if not isinstance(rows, list):
        # Alte/andere Rueckgabeform ({"pushed": True, ...}) unveraendert
        # durchreichen — nur ein explizites False wird zum Fehler-Panel.
        if isinstance(result, dict) and result.get("pushed") is False:
            return fmt_ok({**result, "status": "error"})
        return fmt_ok(result if isinstance(result, dict) else {"status": "ok"})
    bad = [r for r in rows if isinstance(r, dict)
           and r.get("status") in _BAD_GIT_STATUS]
    if bad:
        # fmt_ok rendert status=error/partial selbst als Fehler-Panel (R14).
        return fmt_ok({"status": "error" if len(bad) == len(rows) else "partial",
                       "results": rows})
    status = _git_aggregate_status(rows)
    return fmt_ok({"status": status, "results": rows, **_git_skip_hint(rows)})


def plan_git_status_tool(args: dict, **kwargs) -> str:
    """Show git status for all configured repos.

    Returns branch, dirty flag, ahead/behind, last commit per repo.
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    results = []
    for repo in repos:
        results.append(plan_core.get_git_status(repo))

    # Status aus den Repo-Ergebnissen ableiten, nicht "ok" hartkodieren: ein
    # `fatal: not a git repository` rendert sonst ein gruenes Success-Panel,
    # waehrend plan_git_push dieselben Daten rot zeigt (Bughunt R16-C2).
    bad = [r for r in results if isinstance(r, dict) and r.get("status") in _BAD_GIT_STATUS]
    if bad:
        return fmt_ok({"status": "error" if len(bad) == len(results) else "partial",
                       "repos": results})
    return fmt_ok({"status": _git_aggregate_status(results), "repos": results,
                   **_git_skip_hint(results)})


def plan_git_sync_tool(args: dict, **kwargs) -> str:
    """Pull → add → commit → push in one step for all configured repos.

    Parameters:
    - remote (str, optional): Remote name (default: origin)
    - branch (str, optional): Branch to push (default: current branch)
    - push (bool, optional): Whether to push after commit (default: true)
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    task_id = plan.get("current_task", "unknown")
    task = plan.get("tasks", {}).get(task_id, {})
    files = task.get("files", []) if task else []

    remote = args.get("remote", "origin")
    branch = args.get("branch", None)
    # push="false" (String) ist truthy und hätte gepusht (Bughunt R16-B1, gleiche
    # Klasse wie skip_review).
    from ..plan_templates import _as_bool as _flag

    push = _flag(args.get("push"), default=True)

    results = []
    for repo in repos:
        results.append(plan_core.git_sync(repo, task_id, files, remote, branch, push))

    bad = [r for r in results if isinstance(r, dict)
           and r.get("status") in _BAD_GIT_STATUS]
    if bad:
        return fmt_ok({"status": "error" if len(bad) == len(results) else "partial",
                       "results": results})
    status = _git_aggregate_status(results)
    return fmt_ok({"status": status, "results": results, **_git_skip_hint(results)})


def plan_git_stash_tool(args: dict, **kwargs) -> str:
    """Stash or unstash changes in configured repos.

    Parameters:
    - action (str, required): 'push' (stash), 'pop' (restore), 'list' (show)
    - message (str, optional): Stash message (push only)
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    action = args.get("action", "push")
    message = args.get("message", "")

    results = []
    for repo in repos:
        results.append(plan_core.git_stash(repo, action, message))
    return fmt_ok({"status": _git_aggregate_status(results), "results": results,
                   **_git_skip_hint(results)})


def plan_git_branch_tool(args: dict, **kwargs) -> str:
    """Manage branches in configured repos.

    Parameters:
    - action (str, required): 'current', 'list', 'create', 'switch', 'delete'
    - name (str, optional): Branch name (for create/switch/delete)
    - start_point (str, optional): Start point for branch creation
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    action = args.get("action", "current")
    name = args.get("name", "")
    start_point = args.get("start_point", "")

    results = []
    for repo in repos:
        results.append(plan_core.git_branch(repo, action, name, start_point))
    return fmt_ok({"status": _git_aggregate_status(results), "results": results,
                   **_git_skip_hint(results)})


def plan_git_tag_tool(args: dict, **kwargs) -> str:
    """Create or manage git tags in configured repos.

    Parameters:
    - action (str, required): 'create', 'list', 'delete'
    - tag_name (str, optional): Tag name (required for create/delete)
    - message (str, optional): Tag annotation message (create only)
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    action = args.get("action", "create")
    tag_name = args.get("tag_name", "")
    message = args.get("message", "")

    results = []
    for repo in repos:
        results.append(plan_core.git_tag(repo, tag_name, message, action))
    return fmt_ok({"status": _git_aggregate_status(results), "results": results,
                   **_git_skip_hint(results)})


def plan_pr_create_tool(args: dict, **kwargs) -> str:
    """Create a Pull Request via Forgejo API for all configured repos.

    Parameters:
    - title (str, required): PR title
    - body (str, optional): PR description
    - head (str, optional): Source branch (default: current branch)
    - base (str, optional): Target branch (default: main)
    - owner (str, optional): Repo owner (default: from git remote)
    - repo_name (str, optional): Repo name (default: from git remote)
    """

    plan = plan_core._get_active_plan()
    if not plan:
        return fmt_err("No active plan.")

    repo_arg = args.get("repo")
    repos = plan_core._get_repos(plan, fallback_repo=repo_arg)
    if not repos:
        return fmt_err("No repos configured in plan. Use repo=<path> or add repo to plan.")

    title = args.get("title", "")
    if not title:
        return fmt_err("title is required for PR creation.")
    body = args.get("body", "")
    head = args.get("head", None)
    base = args.get("base", "main")

    import os as _os
    token = None
    for env_var in ["BOT_FORGEJO_TOKEN", "FORGEJO_TOKEN", "GITEA_TOKEN"]:
        val = _os.environ.get(env_var)
        if val:
            token = val
            break
    if not token:
        return fmt_err(
            "No Forgejo token found. Set BOT_FORGEJO_TOKEN, FORGEJO_TOKEN, "
            "or GITEA_TOKEN environment variable."
        )

    import json as _json
    import re
    import subprocess
    import urllib.request as _ur
    results = []
    for repo in repos:
        if not _is_git_repo(repo):
            results.append({"status": "skipped", "repo": repo,
                            "message": "No .git in repo."})
            continue

        try:
            remote_url = subprocess.run(
                ["git", "remote", "get-url", "origin"],
                cwd=repo, capture_output=True, text=True, timeout=10,
            ).stdout.strip()

            owner = args.get("owner", "")
            repo_name = args.get("repo_name", "")
            if not owner or not repo_name:
                m = re.search(r'[:/]([^/]+)/([^/]+?)(?:\.git)?$', remote_url)
                if m:
                    owner = owner or m.group(1)
                    repo_name = repo_name or m.group(2).replace(".git", "")

            if not owner or not repo_name:
                results.append({"status": "failed", "repo": repo,
                                "message": "Could not detect owner/repo."})
                continue

            # Head PRO REPO ermitteln: die Zuweisung an die Funktionsvariable
            # `head` liess Repo 2..n den Branch von Repo 1 als Quellbranch
            # verwenden (Bughunt 2026-12-02, R13-26).
            repo_head = head
            if not repo_head:
                br = subprocess.run(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                    cwd=repo, capture_output=True, text=True, timeout=10,
                )
                repo_head = br.stdout.strip()

            api_url = f"https://git.agentiker.de/api/v1/repos/{owner}/{repo_name}/pulls"
            if "git.ivory.green" in remote_url:
                api_url = f"https://git.ivory.green/api/v1/repos/{owner}/{repo_name}/pulls"

            payload = _json.dumps({
                "title": title,
                "body": body or "",
                "head": repo_head,
                "base": base,
            }).encode()

            req = _ur.Request(
                api_url, data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"token {token}",
                },
            )
            resp = _ur.urlopen(req, timeout=30)
            response_data = _json.loads(resp.read())

            results.append({
                "status": "created",
                "repo": repo,
                "pr_url": response_data.get("html_url", ""),
                "pr_number": response_data.get("number", ""),
            })
        except Exception as e:
            # Nur non-sensitive Fehlerinformation weitergeben
            msg = str(e)[:200]
            # HttpError enthält evtl. sensitive Daten im Response-Body
            if hasattr(e, "code"):
                msg = f"HTTP {e.code}: {e.reason[:100] if hasattr(e, 'reason') else 'API error'}"
            elif hasattr(e, "status"):
                msg = f"HTTP {e.status}: {str(e)[:100]}"
            results.append({"status": "error", "repo": repo,
                            "message": msg})

    return fmt_ok({"results": results})


# ── Dispatcher (0.7.0): die 9 Git-Tools sind EIN Tool plan_git(op=...) ─────────

GIT_HANDLERS = {
    "init": plan_git_init_tool,
    "push": plan_git_push_tool,
    "status": plan_git_status_tool,
    "sync": plan_git_sync_tool,
    "stash": plan_git_stash_tool,
    "branch": plan_git_branch_tool,
    "tag": plan_git_tag_tool,
    "pr": plan_pr_create_tool,
    "history": plan_history_tool,
}


def plan_git_tool(args: dict, **kwargs) -> str:
    """Git-Dispatcher: op=init|push|status|sync|stash|branch|tag|pr|history.

    Die Sub-Handler bleiben unveraendert; ``args`` ohne ``op`` wird durchgereicht.
    """
    args = args if isinstance(args, dict) else {}
    # R17-B5: op kann list/dict sein (TypeError bei dict.get) und soll tolerant
    # normalisiert werden wie in plan_admin (strip/lower).
    op = str(args.get("op") or "").strip().lower()
    handler = GIT_HANDLERS.get(op)
    if handler is None:
        erlaubt = ", ".join(GIT_HANDLERS)
        return fmt_err(f"plan_git: unbekannter op {op!r}. Erlaubt: {erlaubt}")
    return handler({k: v for k, v in args.items() if k != "op"}, **kwargs)
