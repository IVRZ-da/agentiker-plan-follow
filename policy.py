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
import shlex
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
        if isinstance(val, (int, float)):
            return bool(val)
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
        rel = resolved.relative_to(_plans_dir())
        if rel.parts and rel.parts[0] == "templates":
            return None  # R19-A10: templates sind exempt wie in classify_path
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


# ─── Shell-Parsing (R19-A1/A7) ─────────────────────────────────────────────────

_SHELL_SEP_CHARS = set(";&|()")
_SHELL_REDIRECT_OPS = frozenset(
    {">", ">>", ">|", "&>", "&>>", "<", "<<", "<<<", "<>", ">&", "<&"}
)
_SHELL_WRITE_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", ">&"})
_SHELL_WRAPPERS = frozenset(
    {"sudo", "env", "nohup", "command", "time", "exec", "nice", "ionice", "stdbuf", "timeout"}
)
_SHELL_INTERPRETERS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_DEV_TARGETS = ("/dev/null", "/dev/stdout", "/dev/stderr")
_READ_PROGS = frozenset(
    {"grep", "egrep", "fgrep", "rg", "sed", "cat", "head", "tail", "awk", "nl", "less", "more",
     "jq", "python", "python3", "perl"}
)


def _shell_tokenize(command: Any) -> list[str]:
    """Shell-Zeile tokenisieren (shlex; Quotes werden zu echten Werten)."""
    if not isinstance(command, str) or not command.strip():
        return []
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except Exception:  # noqa: BLE001 — kaputte Quotes: grobe Wortliste
        return command.split()


def _shell_commands(tokens: list[str]) -> list[list[str]]:
    """Tokens an Kontrolloperatoren (; && || | & ( )) in einfache Kommandos trennen."""
    out: list[list[str]] = []
    cur: list[str] = []
    for tok in tokens:
        if tok and all(ch in _SHELL_SEP_CHARS for ch in tok):
            if cur:
                out.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    return out


def _split_command(words: list[str]) -> tuple[list[str], list[str]]:
    """(Kommandoworte ohne Redirects, Schreibziele aus Redirects)."""
    cmd: list[str] = []
    targets: list[str] = []
    i = 0
    n = len(words)
    while i < n:
        tok = words[i]
        if tok in ("<<", "<<<"):
            # Heredoc/Here-String: Delimiter und Rumpf bis zum Delimiter ueberspringen
            delim = words[i + 1] if i + 1 < n else ""
            i += 2
            while delim and i < n and words[i] != delim:
                i += 1
            i += 1
            continue
        if tok.isdigit() and i + 1 < n and words[i + 1] in _SHELL_REDIRECT_OPS:
            i += 1  # fd-Praefix: Operator folgt als naechstes Token
            continue
        if tok in _SHELL_REDIRECT_OPS:
            tgt = words[i + 1] if i + 1 < n else ""
            if tok in _SHELL_WRITE_REDIRECTS and tgt:
                if tgt not in _DEV_TARGETS and not tgt.isdigit() and "&" not in tgt:
                    targets.append(tgt)
            i += 2 if i + 1 < n else 1
            continue
        cmd.append(tok)
        i += 1
    return cmd, targets


def _command_program(cmd: list[str]) -> tuple[str, list[str]]:
    """Erstes echtes Programm (Wrappers/VAR=val ueberspringen) + seine Argumente."""
    words = list(cmd)
    while words:
        w = words[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            words.pop(0)
            continue
        base = os.path.basename(w)
        if base in _SHELL_WRAPPERS:
            words.pop(0)
            while words and words[0].startswith("-"):
                flag = words.pop(0)
                if flag in ("-u", "-g", "-n", "-C") and words and not words[0].startswith("-"):
                    words.pop(0)
            continue
        return base, words[1:]
    return "", []


def _terminal_is_plan_read(command: Any) -> bool:
    """True nur wenn ein echtes Lese-Kommando ein Plan-JSON als Argument liest (R19-A7)."""
    if not isinstance(command, str) or not command.strip():
        return False
    plans_dir = _plans_dir()
    for words in _shell_commands(_shell_tokenize(command)):
        cmd, _redir = _split_command(words)
        prog, args = _command_program(cmd)
        if prog not in _READ_PROGS:
            continue
        if prog in ("python", "python3", "perl") and "-c" in args:
            idx = args.index("-c")
            inner = args[idx + 1] if idx + 1 < len(args) else ""
            if not inner or not re.search(r"json|open\(", inner):
                continue
            for lit in re.findall(r"['\"]([^'\"]+\.json)['\"]", inner):
                try:
                    resolved = Path(os.path.expandvars(lit)).expanduser().resolve()
                    resolved.relative_to(plans_dir)
                    return True
                except Exception:  # noqa: BLE001
                    continue
            continue
        for arg in args:
            if not isinstance(arg, str) or ".json" not in arg:
                continue
            try:
                resolved = Path(os.path.expandvars(arg)).expanduser().resolve()
                resolved.relative_to(plans_dir)
            except Exception:  # noqa: BLE001
                continue
            return True
    return False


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
    """R19-A4: offener Plan mit mindestens einem offenen Task; completed/aborted zaehlt nicht.

    Der STATE-Cache (_get_active_plan) liefert nach plan_complete noch den letzten Plan
    (status completed) — der Edit-Guard darf dann nicht ausbleiben.
    """
    try:
        from . import plan_core

        plan = plan_core._get_active_plan(recover=False)
        if not isinstance(plan, dict) or not plan.get("plan_id"):
            return False
        status = str(plan.get("status") or "active").strip().lower()
        if status in ("completed", "aborted", "archived", "finished", "cancelled", "deleted"):
            return False
        tasks = plan.get("tasks")
        if isinstance(tasks, dict):
            open_statuses = ("pending", "in_progress", "blocked", "open")
            for task in tasks.values():
                if not isinstance(task, dict):
                    return True
                if str(task.get("status") or "pending").strip().lower() in open_statuses:
                    return True
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


_V4A_HEADER_RE = re.compile(
    r"(?m)^\*\*\* (?:Add File|Update File|Delete File):\s*(.+?)\s*$"
    r"|^\*\*\* Move to:\s*(.+?)\s*$"
)


def _v4a_patch_paths(args: Any) -> list[str]:
    """R19-A5: Zielpfade aus einem V4A-Patch (Hermes patch mode="patch")."""
    if not isinstance(args, dict):
        return []
    if str(args.get("mode") or "").lower() != "patch":
        return []
    text = args.get("patch")
    if not isinstance(text, str):
        return []
    out: list[str] = []
    for m in _V4A_HEADER_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").strip().strip('"')
        if raw and raw not in out:
            out.append(raw)
    return out


def _markdown_plan_replacement(tool_name: str, args: Any) -> Optional[str]:
    """write_file/patch (auch V4A) mit Plan-Checkliste ohne aktiven Plan -> Block + plan_create."""
    if not isinstance(args, dict):
        return None
    paths = [str(args.get("path") or "")] + _v4a_patch_paths(args)
    md_paths = [p for p in paths if p]
    try:
        if not any(Path(p).suffix.lower() in _MD_PLAN_EXT for p in md_paths):
            return None
    except Exception:  # noqa: BLE001
        return None
    is_v4a = str(args.get("mode") or "").lower() == "patch"
    if tool_name == "write_file":
        text = args.get("content")
    elif is_v4a:
        # V4A: neue Zeilen tragen '+' — fuer die Checkbox-/Header-Heuristik entfernen
        raw_text = args.get("patch")
        text = "\n".join(
            line[1:] if line.startswith("+") and not line.startswith("+++") else line
            for line in str(raw_text or "").splitlines()
        )
    else:
        text = args.get("new_string")
    if not _looks_like_markdown_plan(text):
        return None
    if _active_plan_exists():
        return None
    raw_path = md_paths[0]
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


_FLAT_CODE_WRITE_TOOLS = frozenset({
    "code_replace_body", "code_rename", "code_refactor", "code_batch_refactor", "code_move",
    "code_safe_delete", "code_insert_before", "code_insert_after", "code_migration", "code_format",
})
_EDIT_TOOLS = frozenset({"write_file", "patch", "code_edit"}) | _FLAT_CODE_WRITE_TOOLS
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
    elif tool_name in _FLAT_CODE_WRITE_TOOLS:
        # R19-A3: Flat-Mode code_*-Einzeltools (Default-Toolflaeche). dry_run-Default
        # ist True (Vorschau); erst ein falsy dry_run (False/0/None) schreibt.
        if bool(args.get("dry_run", True)):
            return None
    raw_path = args.get("path")
    paths = [raw_path] if isinstance(raw_path, str) and raw_path.strip() else []
    paths += _v4a_patch_paths(args)
    if paths and all(_edit_path_exempt(p) for p in paths):
        return None
    if _active_plan_exists():
        return None
    shown = paths[0] if paths else "<pfad>"
    return (
        f"[plan_follow Policy] Kein aktiver plan_follow-Plan — {tool_name}({shown!r}) "
        "blockiert, Datei NICHT geaendert. Erst plan_create: "
        'plan_create(goal="<Ziel>", tasks=[{"id": "t1", "name": "<Task>"}]); '
        "dann plan_current().\nAbschalten: PLAN_FOLLOW_EDIT_GUARD=0 oder policy_enforce=false"
    )


_WRITE_PROGRAMS = frozenset(
    {"tee", "truncate", "rm", "mv", "cp", "touch", "dd", "install", "patch", "chmod", "chown",
     "ln", "unlink", "shred", "rsync"}
)
_OPT_WITH_VALUE = frozenset(
    {"-t", "--target-directory", "-S", "--suffix", "-m", "--mode", "-o", "--owner", "-g",
     "--group"}
)
_PY_WRITE_RE = re.compile(
    r"\bwrite_text\b|\bwrite_bytes\b|\bshutil\.(?:copy|copyfile|copy2|move|rmtree)\b|"
    r"\bos\.(?:remove|unlink|rename|replace|makedirs|mkdir|rmdir)\b|\bsubprocess\b|"
    r"open\([^)]*['\"][rwaxbt+]{1,4}['\"]"
)


def _path_args(args: list[str], *, skip_first: bool = False) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            out.extend(args[i + 1:])
            break
        if arg.startswith("-") and arg != "-":
            if arg in _OPT_WITH_VALUE:
                if i + 1 < len(args):
                    out.append(args[i + 1])
                i += 2
                continue
            i += 1
            continue
        out.append(arg)
        i += 1
    if skip_first and out:
        out = out[1:]
    return out


def _inplace_flag(args: list[str]) -> bool:
    return any(
        a == "--in-place" or a.startswith("--in-place=")
        or (a.startswith("-") and not a.startswith("--") and "i" in a[1:])
        for a in args
    )


def _git_write_targets(args: list[str]) -> Optional[list[str]]:
    """None = kein git-Schreibbefehl; Liste (ggf. ['']=unbekanntes Ziel) sonst."""
    i = 0
    words: list[str] = []
    while i < len(args):
        arg = args[i]
        if arg in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        words = args[i:]
        break
    if not words:
        return None
    sub, rest = words[0], words[1:]
    if sub == "apply":
        return [""]  # Zielpfade stehen im Patch-Text -> fail-closed
    if sub == "reset":
        return _path_args(rest) or [""] if "--hard" in rest else None
    if sub == "clean":
        return _path_args(rest) or [""] if any(x.startswith("-") and "f" in x for x in rest) else None
    if sub in ("checkout", "restore", "rm", "mv", "switch"):
        return _path_args(rest) or [""]
    return None


def _write_targets_from_command(cmd: list[str], depth: int = 0) -> list[str]:
    """Schreibziele eines einfachen Kommandos; [] = kein Schreibbefehl."""
    prog, args = _command_program(cmd)
    if not prog:
        return []
    if prog in ("sed", "perl"):
        if not _inplace_flag(args):
            return []
        has_script_opt = any(
            a in ("-e", "-f") or a.startswith("--expression") or a.startswith("--file")
            for a in args
        )
        return _path_args(args, skip_first=not has_script_opt)
    if prog in _WRITE_PROGRAMS:
        if prog == "dd":
            return [a[3:] for a in args if a.startswith("of=") and a[3:] and a[3:] not in _DEV_TARGETS]
        if prog == "tee" and not _path_args(args):
            return []  # tee ohne Datei schreibt nur stdout
        return _path_args(args) or [""]  # z. B. patch -p1 < fix.diff: Ziel unbekannt
    if prog == "find":
        if any(a in ("-delete", "-fls") for a in args) or "-exec" in args:
            roots: list[str] = []
            for a in args:
                if a.startswith("-") or a in ("(", ")"):
                    break
                roots.append(a)
            return roots or ["."]
        return []
    if prog in _SHELL_INTERPRETERS:
        flag_idx = next(
            (i for i, a in enumerate(args)
             if a == "-c" or (a.startswith("-") and not a.startswith("--") and "c" in a[1:])),
            None,
        )
        if flag_idx is not None and flag_idx + 1 < len(args) and depth < 3:
            return _terminal_write_targets_v2(args[flag_idx + 1], depth + 1)
        return []
    if prog in ("python", "python3") and "-c" in args:
        idx = args.index("-c")
        inner = args[idx + 1] if idx + 1 < len(args) else ""
        if not inner or not _PY_WRITE_RE.search(inner):
            return []
        cands = [m for m in re.findall(r"['\"]([^'\"]+)['\"]", inner)
                 if ("/" in m or "." in m) and len(m) < 200 and " " not in m
                 and not re.fullmatch(r"[rwaxb+]{1,3}", m)]
        return cands or [""]
    if prog == "xargs":
        idx = 0
        while idx < len(args) and args[idx].startswith("-"):
            flag = args[idx]
            idx += 1
            if flag in ("-I", "-n", "-P", "-L", "-d", "-s") and idx < len(args):
                idx += 1
        sub = args[idx:]
        if not sub or depth >= 3:
            return []
        if not _command_is_writer(sub):
            return []
        return _write_targets_from_command(sub, depth + 1) or [""]
    if prog == "git":
        return _git_write_targets(args) or []
    return []


def _command_is_writer(cmd: list[str]) -> bool:
    prog, args = _command_program(cmd)
    if not prog:
        return False
    if prog in ("sed", "perl"):
        return _inplace_flag(args)
    if prog in _WRITE_PROGRAMS:
        return True
    if prog == "find":
        return any(a in ("-delete", "-fls") for a in args) or "-exec" in args
    if prog == "git":
        return _git_write_targets(args) is not None
    if prog == "xargs":
        idx = 0
        while idx < len(args) and args[idx].startswith("-"):
            flag = args[idx]
            idx += 1
            if flag in ("-I", "-n", "-P", "-L", "-d", "-s") and idx < len(args):
                idx += 1
        return _command_is_writer(args[idx:])
    if prog in _SHELL_INTERPRETERS or prog in ("python", "python3"):
        return bool(_write_targets_from_command(cmd))
    return False


def _terminal_write_targets_v2(command: str, depth: int = 0) -> list[str]:
    """Alle Schreibziele (Redirects + Schreibbefehle) eines Shell-Kommandos."""
    targets: list[str] = []
    for words in _shell_commands(_shell_tokenize(command)):
        cmd, redir = _split_command(words)
        targets.extend(redir)
        targets.extend(_write_targets_from_command(cmd, depth))
    return targets


def _terminal_edit_guard_replacement(command: Any) -> Optional[str]:
    """Ohne aktiven Plan: terminal-Schreibbefehl -> Block + direkter plan_create."""
    if not isinstance(command, str) or not command.strip():
        return None
    targets = _terminal_write_targets_v2(command)
    if not any(t == "" or not _edit_path_exempt(t) for t in targets):
        return None
    if _active_plan_exists():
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
        for cand in _v4a_patch_paths(args):
            cls = classify_stage_path(cand)
            if cls is not None:
                raw_path = cand
                break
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
    """terminal-Lesezugriff auf Stage-State (.json) -> stage(op=status)-Ersatz (R19-A8).

    Strukturell: nur echte Pfadargumente, die (expandiert) im Stage-Store liegen und
    auf .json enden — Textnemungen oder andere .json-Dateien loesen keinen Ersatz aus.
    """
    if not isinstance(command, str) or not command.strip():
        return None
    stage_dir = _stage_dir()
    hit = False
    for words in _shell_commands(_shell_tokenize(command)):
        cmd, _redir = _split_command(words)
        _prog, args = _command_program(cmd)
        for arg in args:
            if not isinstance(arg, str) or ".json" not in arg:
                continue
            try:
                resolved = Path(os.path.expandvars(arg)).expanduser().resolve()
                resolved.relative_to(stage_dir)
            except Exception:  # noqa: BLE001
                continue
            hit = True
            break
        if hit:
            break
    if not hit:
        return None
    payload = _stage_list() or ""
    return (
        "[plan_follow Policy] terminal-Zugriff auf den Stage-Store (.json) wird durch das "
        "stage-Tool ersetzt.\nDirekt: "
        f"{_bridge_call('stage', {'op': 'status', 'status': 'active'})}\n{payload}"
    )


_PLAN_WRITE_HINT = (
    'tool_call({"calls":[{"name":"plan_update","arguments":{"plan_id":"<id>",'
    '"changes":{"name":"<neu>"}}}]}) oder plan_admin/plan_create'
)


def _plan_store_write_replacement(tool_name: str, args: Any) -> Optional[str]:
    """R19-A9: Schreibzugriff auf Plan-Store-JSON ist IMMER tabu (auch mit aktivem Plan)."""
    if not isinstance(args, dict):
        return None
    paths: list[Any] = [args.get("path")]
    paths += _v4a_patch_paths(args)
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            continue
        if classify_path(raw) is None:
            continue
        return (
            f"[plan_follow Policy] 🚫 {tool_name}({raw!r}) — Plan-Store-Daten werden nur ueber "
            "plan_follow-Tools geaendert. Datei NICHT geschrieben.\n"
            f"Direkt: {_PLAN_WRITE_HINT}\nAbschalten: PLAN_FOLLOW_POLICY=0"
        )
    return None


def _terminal_plan_store_write_replacement(command: Any) -> Optional[str]:
    """R19-A9: terminal-Schreibziel im Plan-Store wird immer blockiert."""
    if not isinstance(command, str) or not command.strip():
        return None
    for target in _terminal_write_targets_v2(command):
        if not target:
            continue
        if classify_path(target) is None:
            continue
        return (
            f"[plan_follow Policy] 🚫 terminal-Schreibziel {target!r} liegt im Plan-Store — "
            "Plan-Daten werden nur ueber plan_follow-Tools geaendert (Datei NICHT geschrieben).\n"
            f"Direkt: {_PLAN_WRITE_HINT}\nAbschalten: PLAN_FOLLOW_POLICY=0"
        )
    return None


_EXEC_WRITE_RE = re.compile(r"\b(?:write_file|patch|write_text|write_bytes|open)\s*\(")


def _execute_code_write_replacement(args: Any) -> Optional[str]:
    """R19-A11: execute_code mit hermes_tools-Schreibaufruf ohne aktiven Plan blocken."""
    if not isinstance(args, dict):
        return None
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return None
    if "hermes_tools" not in code and "write_file" not in code and "patch(" not in code:
        return None
    if not _EXEC_WRITE_RE.search(code):
        return None
    lits = re.findall(r"['\"]([^'\"]+)['\"]", code)
    cands = [
        p for p in lits
        if ("/" in p or "." in p) and len(p) < 200 and " " not in p
        and not re.fullmatch(r"[rwaxb+]{1,3}", p)
    ]
    if cands and all(_edit_path_exempt(p) for p in cands):
        return None
    if _active_plan_exists():
        return None
    return (
        "[plan_follow Policy] Kein aktiver plan_follow-Plan — execute_code mit Schreibaufruf "
        "(hermes_tools.write_file/patch) blockiert, nichts geaendert. Erst plan_create:\n"
        'plan_create(goal="<Ziel>", tasks=[{"id": "t1", "name": "<Task>"}])\n'
        "Abschalten: PLAN_FOLLOW_EDIT_GUARD=0 oder policy_enforce=false"
    )


_SKILL_WRITE_ACTIONS = frozenset({"create", "patch", "write_file", "remove_file", "delete"})


def _skill_manage_write_replacement(args: Any) -> Optional[str]:
    """R19-A11: skill_manage-Schreiboperationen ohne aktiven Plan blocken."""
    if not isinstance(args, dict):
        return None
    ops = args.get("operations")
    actions: set[str] = set()
    if isinstance(ops, list):
        actions = {
            str(op.get("action") or "").strip().lower()
            for op in ops if isinstance(op, dict)
        }
    action = str(args.get("action") or "").strip().lower()
    if action:
        actions.add(action)
    if not (actions & _SKILL_WRITE_ACTIONS):
        return None
    if _active_plan_exists():
        return None
    return (
        "[plan_follow Policy] Kein aktiver plan_follow-Plan — skill_manage-Schreiboperation "
        "blockiert, Skill unveraendert. Erst plan_create:\n"
        'plan_create(goal="<Ziel>", tasks=[{"id": "t1", "name": "<Task>"}])\n'
        "Abschalten: PLAN_FOLLOW_EDIT_GUARD=0 oder policy_enforce=false"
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
                    or _terminal_plan_store_write_replacement(cmd)
                    or _stage_terminal_replacement(str(cmd or ""))
                    or (
                        _terminal_edit_guard_replacement(cmd)
                        if edit_guard_enabled()
                        else None
                    )
                )
            elif tool_name in ("write_file", "patch"):
                replacement = (
                    _plan_store_write_replacement(tool_name, args)
                    or _markdown_plan_replacement(tool_name, args)
                    or _stage_write_replacement(tool_name, args)
                )
                if replacement is None and edit_guard_enabled():
                    replacement = _edit_guard_replacement(tool_name, args)
            elif tool_name == "code_edit" or tool_name in _FLAT_CODE_WRITE_TOOLS:
                replacement = _plan_store_write_replacement(tool_name, args)
                if replacement is None and edit_guard_enabled():
                    replacement = _edit_guard_replacement(tool_name, args)
            elif tool_name == "execute_code":
                if edit_guard_enabled():
                    replacement = _execute_code_write_replacement(args)
            elif tool_name == "skill_manage":
                if edit_guard_enabled():
                    replacement = _skill_manage_write_replacement(args)
        except Exception:  # noqa: BLE001 — Policy darf nie werfen
            replacement = None
    if replacement is not None:
        logger.debug("plan_follow policy: %s auf Plan-Store ersetzt", tool_name)
        return replacement
    return next_call(args)
