"""Plan-Store-Guard: Plan-Daten nur ueber plan_follow-Tools (Middleware tool_execution).

Nach dem code_intel-Vorbild (policy.py): der falsche Zugriff wird nicht blockiert,
sondern durch das Ergebnis des richtigen Tools ERSETZT (Erfolg, kein Fehlerturn):

- read_file auf ~/.hermes/plans/<id>.json      -> plan_admin(op="stats", plan_id=<id>)
- read_file auf plans_index.json/sessions.json -> plan_list(all=true)
- search_files(target=content) im Plan-Store   -> plan_search(query=<pattern>)
- terminal-Lesezugriff auf Plan-JSON          -> plan_list + Hinweis

Alles andere bleibt unberuehrt (templates/, target=files, Nicht-Plan-Pfade).
Schalter: Env PLAN_FOLLOW_POLICY=0 oder Setting policy_enforce=false.
Fail-open: jede Exception -> Original-Aufruf.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("plan_follow.policy")

_CTX: Any = None
_INDEX_STEMS = frozenset({"plans_index", "sessions"})
_FALSY = ("0", "off", "false", "no")


def set_context(ctx: Any) -> None:
    """ctx fuer get_config merken (register-Zeit)."""
    global _CTX
    _CTX = ctx


def _bool_setting(env_name: str, config_key: str) -> bool:
    """Env > ctx.get_config(key) > an (default true)."""
    raw = os.environ.get(env_name)
    if raw is not None and str(raw).strip() != "":
        return str(raw).strip().lower() not in _FALSY
    if _CTX is not None:
        try:
            val = _CTX.get_config(config_key, default=True)
        except Exception:  # noqa: BLE001 — aelterer ctx
            return True
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() not in ("",) + _FALSY
    return True


def policy_enabled() -> bool:
    """Env PLAN_FOLLOW_POLICY > ctx.get_config('policy_enforce') > an."""
    return _bool_setting("PLAN_FOLLOW_POLICY", "policy_enforce")


def edit_guard_enabled() -> bool:
    """Env PLAN_FOLLOW_EDIT_GUARD > ctx.get_config('edit_guard') > an."""
    return _bool_setting("PLAN_FOLLOW_EDIT_GUARD", "edit_guard")


def _plans_dir() -> Path:
    from . import plan_core

    try:
        return Path(plan_core.PLANS_DIR).resolve()
    except Exception:  # noqa: BLE001
        return (Path.home() / ".hermes" / "plans").resolve()


def classify_path(raw_path: Any) -> Optional[tuple[str, Optional[str]]]:
    """("plan", plan_id) | ("index", None) | None (kein Plan-Store-Zugriff)."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    try:
        path = Path(os.path.expanduser(raw_path)).resolve()
    except Exception:  # noqa: BLE001
        return None
    if path.suffix.lower() != ".json":
        return None
    try:
        rel = path.relative_to(_plans_dir())
    except Exception:  # noqa: BLE001
        return None
    if rel.parts and rel.parts[0] == "templates":
        return None
    stem = path.stem
    if stem in _INDEX_STEMS:
        return ("index", None)
    if len(rel.parts) == 1:
        return ("plan", stem)
    if len(rel.parts) == 2 and rel.parts[0] == "archived":
        return ("plan", stem)
    return None


def _bridge_call(tool: str, args: dict) -> str:
    payload = {"calls": [{"name": tool, "arguments": args}]}
    return "tool_call(" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ")"


def _stats_for_plan(plan_id: str) -> Optional[str]:
    try:
        from . import plan_tools

        out = plan_tools.plan_admin_tool({"op": "stats", "plan_id": plan_id})
        return out if isinstance(out, str) and out.strip() else None
    except Exception:  # noqa: BLE001
        return None


def _list_plans() -> Optional[str]:
    try:
        from . import plan_tools

        out = plan_tools.plan_list_tool({"all": True})
        return out if isinstance(out, str) and out.strip() else None
    except Exception:  # noqa: BLE001
        return None


def _search_plans(query: str) -> Optional[str]:
    try:
        from . import plan_tools

        out = plan_tools.plan_search_tool({"query": query})
        return out if isinstance(out, str) and out.strip() else None
    except Exception:  # noqa: BLE001
        return None


def _read_file_replacement(args: Any) -> Optional[str]:
    """read_file auf den Plan-Store -> Tool-Ausgabe statt Dateitext."""
    if not isinstance(args, dict):
        return None
    raw_path = args.get("path")
    cls = classify_path(raw_path)
    if cls is None:
        return None
    kind, plan_id = cls
    if kind == "plan":
        payload = _stats_for_plan(plan_id or "")
        call = _bridge_call("plan_admin", {"op": "stats", "plan_id": plan_id})
    else:
        payload = _list_plans()
        call = _bridge_call("plan_list", {"all": True})
    if not payload:
        return None
    return (
        f"[plan_follow Policy] read_file({raw_path!r}) — Plan-Daten laufen ueber plan_follow-Tools "
        f"(kein Dateitext).\nDirekt: {call}\n{payload}"
    )


def _search_files_replacement(args: Any) -> Optional[str]:
    """search_files(target=content) im Plan-Store -> plan_search-Treffer."""
    if not isinstance(args, dict):
        return None
    target = str(args.get("target") or "content").strip().lower()
    if target != "content":
        return None
    pattern = str(args.get("pattern") or "").strip()
    if not pattern:
        return None
    raw_path = str(args.get("path") or ".")
    try:
        resolved = Path(os.path.expanduser(raw_path)).resolve()
    except Exception:  # noqa: BLE001
        return None
    in_store = False
    try:
        resolved.relative_to(_plans_dir())
        in_store = True
    except Exception:  # noqa: BLE001
        in_store = classify_path(raw_path) is not None
    if not in_store:
        return None
    payload = _search_plans(pattern)
    if not payload:
        return None
    return (
        f"[plan_follow Policy] search_files({pattern!r}, {raw_path!r}) im Plan-Store -> plan_search.\n"
        f"Direkt: {_bridge_call('plan_search', {'query': pattern})}\n{payload}"
    )


_READ_CMD = re.compile(
    r"\b(?:grep|egrep|fgrep|rg|sed|cat|head|tail|awk|nl|less|more|jq|python3?|perl)\b", re.I
)


def _terminal_is_plan_read(command: Any) -> bool:
    """True, wenn ein terminal-Kommando Plan-JSON liest (Pfad + .json + Lesekommandos)."""
    if not isinstance(command, str) or not command.strip():
        return False
    plans = str(_plans_dir())
    candidates = {plans, "~/.hermes/plans", "$HOME/.hermes/plans", f"{Path.home()}/.hermes/plans"}
    if not any(c and c in command for c in candidates):
        return False
    if ".json" not in command:
        return False
    return bool(_READ_CMD.search(command))


def _terminal_replacement(command: str) -> Optional[str]:
    if not _terminal_is_plan_read(command):
        return None
    payload = _list_plans() or ""
    return (
        "[plan_follow Policy] terminal-Lesezugriff auf Plan-JSON wird durch plan_follow-Tools ersetzt.\n"
        f"Direkt: {_bridge_call('plan_list', {'all': True})} oder "
        f"{_bridge_call('plan_search', {'query': '<begriff>'})} / "
        f"{_bridge_call('plan_admin', {'op': 'stats', 'plan_id': '<plan_id>'})}\n{payload}"
    )


_MD_PLAN_EXT = frozenset({".md", ".markdown", ".txt"})
_CHECKBOX_RE = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s+\S", re.M)
_PLAN_HEADER_RE = re.compile(
    r"(?im)^#{1,3}\s*(?:tasks?|todos?|aufgaben|plan|schritte|roadmap|checkliste)\b"
)


def _looks_like_markdown_plan(text: Any) -> bool:
    """Heuristik: Markdown mit >=2 Checkboxen und Plan-Header oder >=3 Checkboxen."""
    if not isinstance(text, str) or len(text) < 20:
        return False
    boxes = len(_CHECKBOX_RE.findall(text))
    if boxes < 2:
        return False
    return boxes >= 3 or bool(_PLAN_HEADER_RE.search(text))


def _extract_markdown_plan_tasks(text: str) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"^\s*[-*]\s*\[[ xX]\]\s+(.+?)\s*$", text or "", re.M):
        name = m.group(1).strip()
        if name:
            out.append(name)
    return out[:25]


def _active_plan_exists() -> bool:
    try:
        from . import plan_core

        plan = plan_core._get_active_plan(recover=False)
        return isinstance(plan, dict) and bool(plan.get("plan_id"))
    except Exception:  # noqa: BLE001
        return False


def _markdown_plan_replacement(tool_name: str, args: Any) -> Optional[str]:
    """write_file/patch mit Plan-Checkliste ohne aktiven Plan -> Block + plan_create-Payload."""
    if not isinstance(args, dict):
        return None
    raw_path = str(args.get("path") or "")
    try:
        if Path(raw_path).suffix.lower() not in _MD_PLAN_EXT:
            return None
    except Exception:  # noqa: BLE001
        return None
    text = args.get("content") if tool_name == "write_file" else args.get("new_string")
    if not _looks_like_markdown_plan(text):
        return None
    if _active_plan_exists():
        return None
    names = _extract_markdown_plan_tasks(str(text))
    tasks = [{"id": f"t{i + 1}", "name": nm} for i, nm in enumerate(names)]
    if not tasks:
        tasks = [{"id": "t1", "name": "<task>"}]
    call = _bridge_call("plan_create", {"goal": "<Ziel>", "tasks": tasks})
    return (
        f"[plan_follow Policy] 🚫 Ad-hoc-Markdown-Plan erkannt ({raw_path}) — kein aktiver "
        f"plan_follow-Plan. Datei wurde NICHT geschrieben. Nutze plan_create:\n{call}\n"
        "Abschalten: PLAN_FOLLOW_POLICY=0"
    )


_EDIT_TOOLS = frozenset({"write_file", "patch", "code_edit"})
_CODE_EDIT_READONLY_OPS = frozenset({"help"})
_TMP_DIRS = ("/tmp", "/var/tmp")


def _edit_path_exempt(raw_path: Any) -> bool:
    """Temp-/Scratch-Ziele sind vom Edit-Guard ausgenommen."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False
    bases: list[Path] = [Path(p) for p in _TMP_DIRS]
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        bases.append(Path(tmpdir))
    bases.append(Path.home() / ".hermes" / "cache" / "scratch")
    try:
        path = Path(os.path.expanduser(raw_path)).resolve()
    except Exception:  # noqa: BLE001
        return False
    for base in bases:
        try:
            resolved = base.resolve()
            if path == resolved or path.is_relative_to(resolved):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _edit_guard_replacement(tool_name: str, args: Any) -> Optional[str]:
    """Ohne aktiven Plan: write_file/patch/code_edit -> Block + direkter plan_create."""
    if tool_name not in _EDIT_TOOLS or not isinstance(args, dict):
        return None
    if tool_name == "code_edit":
        if args.get("dry_run") is not False:
            return None
        if str(args.get("op") or "") in _CODE_EDIT_READONLY_OPS:
            return None
    raw_path = args.get("path")
    if _edit_path_exempt(raw_path):
        return None
    if _active_plan_exists():
        return None
    shown = raw_path if isinstance(raw_path, str) else "<pfad>"
    return (
        f"[plan_follow Policy] Kein aktiver plan_follow-Plan — {tool_name}({shown!r}) "
        "blockiert, Datei NICHT geaendert. Erst plan_create: "
        'plan_create(goal="<Ziel>", tasks=[{"id": "t1", "name": "<Task>"}]); '
        "dann plan_current().\nAbschalten: PLAN_FOLLOW_EDIT_GUARD=0 oder policy_enforce=false"
    )


_WRITE_CMD_RE = re.compile(
    r"(?:^|[;&|(]\s*)(?:sudo\s+)?"
    r"(?:sed\s+-i|perl\s+-\S*i\b|tee\b|truncate\b|rm\b|mv\b|cp\b|touch\b|dd\b|install\b|patch\b|chmod\b)",
    re.IGNORECASE,
)
_QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
_REDIRECT_RE = re.compile(r"(?<![<>0-9&-])>>?\s*([^\s;|&<>()]+)")
_DEV_TARGETS = ("/dev/null", "/dev/stdout", "/dev/stderr")


def _terminal_write_targets(scan: str) -> list[str]:
    out: list[str] = []
    for target in _REDIRECT_RE.findall(scan):
        cleaned = target.strip("'\"")
        if not cleaned or cleaned in _DEV_TARGETS or cleaned.startswith("&"):
            continue
        out.append(cleaned)
    return out


def _terminal_edit_guard_replacement(command: Any) -> Optional[str]:
    """Ohne aktiven Plan: terminal-Schreibbefehl -> Block + direkter plan_create."""
    if not isinstance(command, str) or not command.strip():
        return None
    scan = _QUOTED_RE.sub(" ", command)
    has_cmd = bool(_WRITE_CMD_RE.search(scan))
    targets = _terminal_write_targets(scan)
    if not has_cmd and not targets:
        return None
    if _active_plan_exists():
        return None
    path_tokens = [t.strip("'\"") for t in scan.split() if "/" in t]
    exempt_paths = targets + path_tokens
    if exempt_paths and all(_edit_path_exempt(p) for p in exempt_paths):
        return None
    shown = " ".join(command.split())
    if len(shown) > 120:
        shown = shown[:117] + "..."
    return (
        "[plan_follow Policy] Kein aktiver plan_follow-Plan — terminal-Schreibbefehl blockiert: "
        f"{shown!r} (Dateien NICHT geaendert). Erst plan_create: "
        'plan_create(goal="<Ziel>", tasks=[{"id": "t1", "name": "<Task>"}]); dann plan_current().\n'
        "Abschalten: PLAN_FOLLOW_EDIT_GUARD=0 oder policy_enforce=false"
    )


def _stage_dir() -> Path:
    try:
        from .plan_stage import paths as stage_paths

        return Path(stage_paths.data_dir()).resolve()
    except Exception:  # noqa: BLE001
        return (Path.home() / ".hermes" / "plugin-data" / "agentiker-stage").resolve()


def classify_stage_path(raw_path: Any) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    """("state", plan_id|None, task_id) | ("index", None, None) | None."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    try:
        path = Path(os.path.expanduser(raw_path)).resolve()
        rel = path.relative_to(_stage_dir())
    except Exception:  # noqa: BLE001
        return None
    if path.suffix.lower() != ".json":
        return None
    if rel.parts in (("active.json",), ("sessions.json",)):
        return ("index", None, None)
    if len(rel.parts) == 3 and rel.parts[2] == "state.json":
        scope, task_id = rel.parts[0], rel.parts[1]
        plan_id = None if scope == "manual" else scope
        return ("state", plan_id, task_id)
    return None


def _stage_current(plan_id: Optional[str], task_id: Optional[str]) -> Optional[str]:
    try:
        from .plan_stage.tool import stage_tool

        args: dict = {"op": "current", "task_id": task_id}
        if plan_id:
            args["plan_id"] = plan_id
        out = stage_tool(args)
        if isinstance(out, str) and out.strip() and '"ok": false' not in out:
            return out
    except Exception:  # noqa: BLE001
        pass
    return None


def _stage_list() -> Optional[str]:
    try:
        from .plan_stage.tool import stage_tool

        out = stage_tool({"op": "status", "status": "active"})
        return out if isinstance(out, str) and out.strip() else None
    except Exception:  # noqa: BLE001
        return None


def _stage_read_replacement(args: Any) -> Optional[str]:
    """read_file auf Stage-State -> stage(op=current|status)-Ausgabe statt Dateitext."""
    if not isinstance(args, dict):
        return None
    raw_path = args.get("path")
    cls = classify_stage_path(raw_path)
    if cls is None:
        return None
    kind, plan_id, task_id = cls
    if kind == "state":
        payload = _stage_current(plan_id, task_id)
        call_args: dict = {"op": "current", "task_id": task_id}
        if plan_id:
            call_args = {"op": "current", "plan_id": plan_id, "task_id": task_id}
        call = _bridge_call("stage", call_args)
    else:
        payload = _stage_list()
        call = _bridge_call("stage", {"op": "status", "status": "active"})
    if not payload:
        return None
    return (
        f"[plan_follow Policy] read_file({raw_path!r}) — Stage-State laeuft ueber das stage-Tool "
        f"(kein Dateitext).\nDirekt: {call}\n{payload}"
    )


def _stage_write_replacement(tool_name: str, args: Any) -> Optional[str]:
    """write_file/patch auf Stage-State -> Block + stage(op=update)-Hinweis."""
    if not isinstance(args, dict):
        return None
    raw_path = args.get("path")
    cls = classify_stage_path(raw_path)
    if cls is None:
        return None
    kind, _plan_id, task_id = cls
    call = _bridge_call("stage", {"op": "update", "task_id": task_id or "<task_id>"})
    return (
        f"[plan_follow Policy] 🚫 {tool_name}({raw_path!r}) — Stage-State-Dateien werden nur ueber "
        f"das stage-Tool geaendert. Datei NICHT geschrieben.\nDirekt: {call} / "
        "stage(op=gate|advance|back|review) · Abschalten: PLAN_FOLLOW_POLICY=0"
    )


def _stage_terminal_replacement(command: str) -> Optional[str]:
    if not isinstance(command, str) or not command.strip():
        return None
    stage = str(_stage_dir())
    markers = {
        stage,
        "~/.hermes/plugin-data/agentiker-stage",
        "$HOME/.hermes/plugin-data/agentiker-stage",
        f"{Path.home()}/.hermes/plugin-data/agentiker-stage",
    }
    if not any(m and m in command for m in markers):
        return None
    if ".json" not in command:
        return None
    payload = _stage_list() or ""
    return (
        "[plan_follow Policy] terminal-Zugriff auf den Stage-Store (.json) wird durch das "
        "stage-Tool ersetzt.\nDirekt: "
        f"{_bridge_call('stage', {'op': 'status', 'status': 'active'})}\n{payload}"
    )


def on_tool_execution(
    tool_name: str,
    args: Any,
    next_call: Callable[[Any], Any],
    session_id: str = "",
    **kwargs: Any,
) -> Any:
    """tool_execution-Middleware: Plan-Store-Zugriff -> plan_follow-Ersatz (Erfolg).

    Host-Vertrag: next_call(args) genau einmal ODER weglassen und Ergebnis liefern.
    Eine Exception NACH next_call wird re-raised — next_call steht nie in einem try.
    """
    try:
        enabled = policy_enabled()
    except Exception:  # noqa: BLE001
        enabled = False
    replacement: Optional[str] = None
    if enabled:
        try:
            if tool_name == "read_file":
                replacement = _read_file_replacement(args) or _stage_read_replacement(args)
            elif tool_name == "search_files":
                replacement = _search_files_replacement(args)
            elif tool_name == "terminal":
                cmd = args.get("command") if isinstance(args, dict) else None
                replacement = (
                    _terminal_replacement(str(cmd or ""))
                    or _stage_terminal_replacement(str(cmd or ""))
                    or (
                        _terminal_edit_guard_replacement(cmd)
                        if edit_guard_enabled()
                        else None
                    )
                )
            elif tool_name in ("write_file", "patch"):
                replacement = (
                    _markdown_plan_replacement(tool_name, args)
                    or _stage_write_replacement(tool_name, args)
                )
                if replacement is None and edit_guard_enabled():
                    replacement = _edit_guard_replacement(tool_name, args)
            elif tool_name == "code_edit":
                if edit_guard_enabled():
                    replacement = _edit_guard_replacement(tool_name, args)
        except Exception:  # noqa: BLE001 — Policy darf nie werfen
            replacement = None
    if replacement is not None:
        logger.debug("plan_follow policy: %s auf Plan-Store ersetzt", tool_name)
        return replacement
    return next_call(args)
