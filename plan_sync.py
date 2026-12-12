"""plan_sync.py — Externe Plan-Synchronisation.

Unterstützt:
- GitHub Issues Sync (via gh CLI oder REST API)
- Linear Sync (via Linear MCP)
- Markdown Export/Import
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("plan_follow")

_GH_AVAILABLE = None

# Marker im Issue-Body -> idempotenter Sync (Bughunt R15-C14).
_PLAN_KEY_RE = re.compile(r"<!--\s*plan-follow-key:([^\s>]+)\s*-->")


def _check_gh() -> bool:
    """Check if GitHub CLI is available."""
    global _GH_AVAILABLE
    if _GH_AVAILABLE is None:
        try:
            subprocess.run(["gh", "--version"], capture_output=True, timeout=5)
            _GH_AVAILABLE = True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            _GH_AVAILABLE = False
    return _GH_AVAILABLE


def _run_gh(args: list[str], timeout: int = 30) -> dict:
    """Run a GitHub CLI command and return parsed JSON result."""
    try:
        result = subprocess.run(
            ["gh"] + args,
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode != 0:
            return {"success": False, "error": result.stderr.strip()}
        if result.stdout.strip():
            return {"success": True, "data": json.loads(result.stdout)}
        return {"success": True, "data": None}
    except FileNotFoundError:
        return {"success": False, "error": "GitHub CLI (gh) not found. Install with: sudo apt install gh"}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"GitHub CLI timed out after {timeout}s"}
    except json.JSONDecodeError as e:
        return {"success": False, "error": f"JSON parse error: {e}"}


# ─── GitHub Issues Sync ────────────────────────────────────────────────────────


def sync_to_github(plan: dict, repo: str = "", prefix: str = "[Plan] ") -> dict:
    """Sync plan tasks to GitHub Issues.

    Creates or updates GitHub Issues for each task in the plan.

    Args:
        plan: Plan dict.
        repo: GitHub repo (owner/repo). Auto-detected if empty.
        prefix: Issue title prefix.

    Returns:
        Dict with sync results.
    """
    if not _check_gh():
        return {"success": False, "error": "GitHub CLI not available"}

    # Auto-detect repo from current git remote
    if not repo:
        try:
            r = subprocess.run(
                ["git", "remote", "get-url", "origin"],
                capture_output=True, text=True, timeout=5,
            )
            remote = r.stdout.strip()
            if "github.com" in remote:
                # Parse owner/repo from URL
                parts = remote.replace("https://github.com/", "").replace("git@github.com:", "").split("/")
                if len(parts) >= 2:
                    repo = f"{parts[0]}/{parts[1].replace('.git', '')}"
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return {"success": False, "error": "Could not detect GitHub repo"}

    if not repo:
        return {"success": False, "error": "repo is required (owner/repo)"}

    plan_id = plan.get("plan_id", "unknown")
    goal = plan.get("goal", "")
    tasks = plan.get("tasks", {})
    results = []

    # Bestehende Issues EINMAL laden und per Marker indexieren: vorher rief der
    # Sync fuer jeden Task unbedingt `issue create`, jeder zweite Lauf erzeugte
    # also ein komplettes Duplikat-Set (Bughunt R15-C14).
    existing = _fetch_plan_issues(repo) if tasks else {}

    for tid, task in tasks.items():
        title = f"{prefix}{task.get('name', tid)} ({plan_id})"
        key = f"{plan_id}:{tid}"
        marker = f"<!-- plan-follow-key:{key} -->"
        body = (
            f"## Plan: {goal}\n"
            f"**Task ID:** {tid}\n"
            f"**Status:** {task.get('status', 'pending')}\n"
            f"**Files:** {', '.join(task.get('files', []))}\n\n"
            f"**Verify:** `{task.get('verify', '')}`\n\n"
            f"{marker}\n"
            f"---\n"
            f"*Synced from plan_follow*"
        )
        known = existing.get(key)
        if known:
            gh_result = _run_gh([
                "issue", "edit", str(known["number"]),
                "--repo", repo,
                "--title", title,
                "--body", body,
            ])
            outcome = "updated"
        else:
            gh_result = _run_gh([
                "issue", "create",
                "--repo", repo,
                "--title", title,
                "--body", body,
                "--label", "plan-follow",
            ])
            outcome = "created"

        if gh_result["success"]:
            # _run_gh liefert data=None, wenn stdout leer ist; ein .get() auf
            # None brach den Sync mitten in der Task-Liste ab (R13-17).
            data = gh_result.get("data") or {}
            results.append({
                "task_id": tid,
                "status": outcome,
                "url": known["url"] if known else (
                    data.get("url", "") if isinstance(data, dict) else str(data)
                ),
            })
        else:
            results.append({
                "task_id": tid,
                "status": "error",
                "error": gh_result.get("error", "Unknown"),
            })

    return {
        "success": True,
        "repo": repo,
        "plan_id": plan_id,
        "results": results,
        "created": sum(1 for r in results if r["status"] == "created"),
        "updated": sum(1 for r in results if r["status"] == "updated"),
        "failed": sum(1 for r in results if r["status"] == "error"),
    }


def _fetch_plan_issues(repo: str) -> dict[str, dict]:
    """Indexiert vorhandene Sync-Issues nach `plan_id:task_id` (Marker im Body).

    Ein Fehler beim Listing ist kein Abbruch: dann gilt alles als neu, und der
    Sync verhaelt sich wie vor dem Fix (nur ohne Idempotenz).
    """
    listing = _run_gh([
        "issue", "list", "--repo", repo,
        "--label", "plan-follow", "--state", "all",
        "--limit", "500", "--json", "number,body,url",
    ])
    index: dict[str, dict] = {}
    data = listing.get("data")
    if not listing.get("success") or not isinstance(data, list):
        return index
    for issue in data:
        if not isinstance(issue, dict):
            continue
        found = _PLAN_KEY_RE.search(issue.get("body") or "")
        if found:
            index[found.group(1)] = {
                "number": issue.get("number"),
                "url": issue.get("url", ""),
            }
    return index


# ─── Markdown Export ────────────────────────────────────────────────────────────


def _md_escape(value: object) -> str:
    """Tabellenzelle entschaerfen: '|' bricht sonst die Spalten (R13-09)."""
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _split_md_row(line: str) -> list[str]:
    """Tabellenzeile in Zellen zerlegen, ``\\|`` bleibt ein Literal."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text) and text[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _md_list(value: str) -> list[str]:
    return [part.strip().strip("`") for part in (value or "").split(",") if part.strip().strip("`")]


def _cell(cells: list[str], idx: int, fallback: str = "") -> str:
    """Zelle an Position idx, sonst fallback (idx < 0 = Spalte fehlt)."""
    if 0 <= idx < len(cells):
        return cells[idx].strip()
    return fallback


def export_to_markdown(plan: dict) -> str:
    """Export a plan as Markdown.

    Args:
        plan: Plan dict.

    Returns:
        Markdown string.
    """
    plan_id = plan.get("plan_id", "unknown")
    goal = plan.get("goal", "Untitled Plan")
    created = plan.get("created", "")
    tasks = plan.get("tasks", {})
    current_task = plan.get("current_task", "")
    parallel_groups = plan.get("parallel_groups", {})

    lines = [
        f"# {goal}",
        "",
        f"**Plan ID:** `{plan_id}`",
        f"**Created:** {created}",
        f"**Tasks:** {len(tasks)}",
        "",
        "## Status",
        "",
    ]

    # Status summary
    status_counts = {}
    for t in tasks.values():
        s = t.get("status", "unknown")
        status_counts[s] = status_counts.get(s, 0) + 1

    for s, c in status_counts.items():
        icon = {"completed": "✅", "in_progress": "▶️", "pending": "⏳", "aborted": "⛔", "blocked": "🚫"}.get(s, "❓")
        lines.append(f"- {icon} **{s}**: {c}")
    lines.append("")

    # Current task
    if current_task and current_task in tasks:
        ct = tasks[current_task]
        lines.append(f"## Current Task: {ct.get('name', current_task)}")
        lines.append("")
        if ct.get("files"):
            lines.append(f"**Files:** `{'`, `'.join(ct['files'])}`")
        if ct.get("verify"):
            lines.append(f"**Verify:** `{ct['verify']}`")
        lines.append("")

    # All tasks
    lines.append("## Tasks")
    lines.append("")
    lines.append("| ID | Name | Status | Files | Verify | Depends on | Review |")
    lines.append("|----|------|--------|-------|--------|------------|--------|")

    for tid in sorted(tasks.keys()):
        t = tasks[tid]
        icon = {"completed": "✅", "in_progress": "▶️", "pending": "⏳", "aborted": "⛔", "blocked": "🚫"}.get(t.get("status", ""), "❓")
        files = _md_escape(", ".join(t.get("files", []) or []))
        verify = _md_escape(t.get("verify") or "")
        depends = _md_escape(", ".join(t.get("depends_on", []) or []))
        review = _md_escape(t.get("review_profile", "none") or "none")
        lines.append(
            f"| {_md_escape(tid)} | {_md_escape(t.get('name', ''))} | "
            f"{icon} {_md_escape(t.get('status', ''))} | {files} | {verify} | {depends} | {review} |"
        )

    lines.append("")

    # Parallel groups
    if parallel_groups:
        lines.append("## Parallel Groups")
        lines.append("")
        for gid, g in parallel_groups.items():
            tasks_in_group = g.get("tasks", [])
            task_names = [f"`{tid}`" for tid in tasks_in_group]
            lines.append(f"- **{gid}**: {', '.join(task_names)} ({g.get('status', 'pending')})")
        lines.append("")

    return "\n".join(lines)


def import_from_markdown(markdown: str) -> Optional[dict]:
    """Import a plan from Markdown format.

    Tries to parse a plan from a structured Markdown file.
    This is a best-effort parser — for precise plans, use plan_create().

    Args:
        markdown: Markdown content.

    Returns:
        Plan dict if parsing succeeds, None otherwise.
    """
    import re

    lines = markdown.split("\n")
    goal = ""
    tasks = {}

    # Spalten ueber die Kopfzeile bestimmen (statt fester Positionen): alte
    # Exporte haben keine Verify/Depends-Spalte, fremde Tabellen gar keine
    # Kopfzeile. Bis 0.5.48 verschluckte die feste Regex ausserdem jeden
    # blocked-Task ('🚫❓' als ein Token) und ignorierte die Files-Spalte
    # (Bughunt 2026-12-02, R13-09).
    header: list[str] = []
    for line in lines:
        if not line.lstrip().startswith("|"):
            continue
        cells = _split_md_row(line)
        lowered = [c.lower() for c in cells]
        if "id" in lowered and "status" in lowered and "name" in lowered:
            header = lowered
            break

    def _col(name: str) -> int:
        return header.index(name) if name in header else -1

    i_id, i_name, i_status = _col("id"), _col("name"), _col("status")
    i_files, i_verify = _col("files"), _col("verify")
    i_dep, i_review = _col("depends on"), _col("review")

    status_map = {
        "done": "completed", "completed": "completed",
        "active": "in_progress", "in_progress": "in_progress",
        "pending": "pending", "aborted": "aborted", "blocked": "blocked",
    }

    for line in lines:
        m = re.match(r"^#\s+(.+)$", line)
        if m:
            goal = m.group(1).strip()
        if not line.lstrip().startswith("|"):
            continue
        cells = _split_md_row(line)
        if len(cells) < 3:
            continue
        lowered = [c.lower() for c in cells]
        if "id" in lowered and "status" in lowered and "name" in lowered:
            continue  # Kopfzeile

        tid = _cell(cells, i_id if i_id >= 0 else 0)
        name = _cell(cells, i_name if i_name >= 0 else 1)
        status_cell = _cell(cells, i_status if i_status >= 0 else 2)
        m = re.match(r"^(?:✅|▶️|⏳|⛔|🚫|❓)\s*(.+)$", status_cell.strip())
        if not m or not tid:
            continue
        status = status_map.get(m.group(1).strip().lower(), "pending")

        files = _md_list(_cell(cells, i_files if i_files >= 0 else 3))
        verify = _cell(cells, i_verify)
        depends = _md_list(_cell(cells, i_dep))
        review = (_cell(cells, i_review if i_review >= 0 else 4) or "none").strip() or "none"

        tasks[tid] = {
            "id": tid,
            "name": name,
            "status": status,
            "files": files,
            "verify": verify,
            "review_profile": review,
            "review_result": None,
            "depends_on": depends,
        }

    if not tasks:
        return None

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    plan_id = plan_id_from_goal(now[:10], goal) if goal else f"{now[:10]}-imported"

    return {
        "plan_id": plan_id,
        "goal": goal or "Imported Plan",
        "created": now,
        "current_task": None,
        "tasks": tasks,
    }


# ─── Tool Handlers (moved from tools/handlers_misc.py) ──────────────────────

from . import plan_core  # noqa: E402
from ._fmt import fmt_err, fmt_ok  # noqa: E402
from .tools.naming import plan_id_from_goal  # noqa: E402


def plan_sync_tool(args: dict, **kwargs) -> str:
    """Sync plans with external systems.

    Subcommands:
    - github: Sync plan tasks to GitHub Issues
    - export: Export plan as Markdown
    - import: Import plan from Markdown

    Parameters:
    - action (str, required): 'github', 'export', or 'import'
    - plan_id (str, optional): Plan ID (defaults to active plan)
    - repo (str, optional): GitHub repo (owner/repo, for github action)
    - markdown (str, optional): Markdown content (for import action)
    """
    action = args.get("action", "")
    if not action:
        return fmt_err("action is required (github, export, import)")

    # Load plan
    plan_id = args.get("plan_id", "")
    plan = None
    if plan_id:
        plan = plan_core._load_plan(plan_id)
        if not plan:
            return fmt_err(f"Plan '{plan_id}' not found.")
    else:
        plan = plan_core._get_active_plan()

    if action == "github":
        if not plan:
            return fmt_err("No plan to sync (specify plan_id or have an active plan)")
        repo = args.get("repo", "")
        result = sync_to_github(plan, repo)
        return fmt_ok(result)

    elif action == "export":
        if not plan:
            return fmt_err("No plan to export")
        markdown = export_to_markdown(plan)
        return fmt_ok({"format": "markdown", "plan_id": plan.get("plan_id"), "content": markdown,
                       "lines": len(markdown.split("\n"))})

    elif action == "import":
        markdown = args.get("markdown", "")
        if not markdown:
            return fmt_err("markdown content is required for import")
        result = import_from_markdown(markdown)
        if not result:
            return fmt_err("Could not parse plan from markdown")
        result.setdefault("plan_version", "1")
        # Bis 0.5.50 meldete der Handler "parsed" mit plan_id, ohne irgendetwas
        # zu schreiben — der Import war ein stiller No-Op (Bughunt R14, P2).
        # Kollision nicht ueberschreiben, sondern nicht-destruktiv importieren.
        base_id = str(result["plan_id"])
        plan_id = base_id
        n = 2
        while (plan_core.PLANS_DIR / f"{plan_id}.json").exists():
            plan_id = f"{base_id}-{n}"
            n += 1
        result["plan_id"] = plan_id
        target = plan_core.PLANS_DIR / f"{plan_id}.json"
        try:
            plan_core._save_plan(result)
        except Exception as e:  # noqa: BLE001 — Fehler gehoert in die Ausgabe
            return fmt_err(f"Plan konnte nicht gespeichert werden: {e}")
        if not target.exists():
            return fmt_err(f"Plan-Datei {target} fehlt nach dem Speichern")
        return fmt_ok({"status": "imported", "plan_id": result.get("plan_id"),
                       "goal": result.get("goal"), "task_count": len(result.get("tasks", {})),
                       "path": str(target)})

    return fmt_err(f"Unknown action '{action}'")
