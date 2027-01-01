"""Ausfuehrbare Gates: verify, Pfad-Ownership, stale-Fingerprint, Deliverables."""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from .paths import task_dir
from .state import StageError, now_iso, str_list

GATE_TIMEOUT_S = float(os.environ.get("STAGE_GATE_VERIFY_TIMEOUT", "300"))

REVIEW_PASS_RE = re.compile(r"verdict\s*[:=]?\s*\**\s*(pass|ok|approved)\b", re.IGNORECASE)
REVIEW_CHANGES_RE = re.compile(r"verdict\s*[:=]?\s*\**\s*(changes|fail|failed|reject)\b", re.IGNORECASE)
# Tolerant: erste Zeile mit einem verdict-Token gewinnt, auch "Verdict (Runde 2): PASS".
_VERDICT_LINE_RE = re.compile(
    r"verdict[^\n]{0,40}?\b(pass|ok|approved|changes|fail|failed|reject)\b", re.IGNORECASE
)
_PASS_TOKENS = frozenset({"pass", "ok", "approved"})


_HIGH_SEVERITIES = frozenset({"critical", "blocker", "high", "error", "important"})
_HIGH_WORD = r"(?:critical|blocker|high|error|important)"


def _is_slash_path(tok: str) -> bool:
    """/-Token nur als Pfad, wenn es kein Zahlen-/Version-/Kuerzelverbund ist."""
    if "/" not in tok or "%" in tok:
        return False
    segs = [seg for seg in tok.split("/") if seg]
    if len(segs) < 2:
        return False
    if all(re.fullmatch(r"\d+", seg) for seg in segs):
        return False  # Datum 2026/12/21
    if all(re.fullmatch(r"v?\d+(?:\.\d+)+", seg) for seg in segs):
        return False  # 0.5/v0.6.4
    if all(len(seg) == 1 for seg in segs):
        return False  # S/M/L, n/a
    if all(re.fullmatch(r"[A-Z]{1,2}", seg) for seg in segs):
        return False  # CI/CD
    return True


def _is_pathish_token(token: str) -> bool:
    """Pfad/Ort: Slash-Pfad, Dateiendung (Buchstabe nach Punkt) oder :zeile/:?.

    Abkuerzungen (z.B., d.h., e.g., i.e.), Dezimalzahlen (0.5%), Versionen (v0.6.4)
    und Kuerzel-/Zahlenketten mit Slash (S/M/L, CI/CD, n/a, 2026/12/21) sind keine Pfade.
    """
    tok = token.strip("|,;()[]{}\"'`<>")
    if not tok:
        return False
    if "/" in tok:
        return _is_slash_path(tok)
    if re.search(r":(?:\d+|\?)$", tok):
        return True
    if re.fullmatch(r"[A-Za-z]\.[A-Za-z](?:\.[A-Za-z])*\.?", tok):
        return False
    core = tok.rstrip(".")
    return bool(re.search(r"\w\.[A-Za-z_][A-Za-z0-9_]{0,9}$", core))


def _has_pathish(text: str) -> bool:
    return any(_is_pathish_token(raw) for raw in text.split())


_HIGH_SEV_MARK_RE = re.compile(
    rf"(?:\[\s*{_HIGH_WORD}\s*\]|\bseverity\s*[:=]\s*\[?{_HIGH_WORD}\b)",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_EXPLICIT_HIGH_FIRST_RE = re.compile(
    rf"^(?:(?:\*\*|__)?\[\s*{_HIGH_WORD}\s*\](?:\*\*|__)?|(?:\*\*|__){_HIGH_WORD}(?:\*\*|__))"
    rf"(?:\s*[:\-–—]\s*|\s+)",
    re.IGNORECASE,
)
_BARE_HIGH_FIRST_RE = re.compile(rf"^{_HIGH_WORD}\s+(\S+)", re.IGNORECASE)
_TABLE_HIGH_RE = re.compile(rf"\|\s*(?:\*\*)?{_HIGH_WORD}(?:\*\*)?\s*\|", re.IGNORECASE)
_PROSE_HIGH_FINDING_RE = re.compile(
    rf"^\s*(?:[-*+]\s+)?(?:finding|befund)(?:"
    rf"\s*[:#-]?\s*(?:severity\s*[:=]\s*)?\[\s*{_HIGH_WORD}\s*\]"
    rf"|\s*(?:severity\s*[:=]\s*)?(?:\*\*|__)?{_HIGH_WORD}(?:\*\*|__)?\s*:"
    rf")",
    re.IGNORECASE,
)


def _line_is_high_finding(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    bullet = _BULLET_RE.match(s)
    if bullet:
        body = bullet.group(1).strip()
        # Pfad-first: erster Token Pfad/Ort, im Rest Severity-Marker/severity-Feld.
        first, _, rest = body.partition(" ")
        if first and _is_pathish_token(first) and _HIGH_SEV_MARK_RE.search(rest):
            return True
        if _EXPLICIT_HIGH_FIRST_RE.match(body):
            # expliziter Marker ([high]/**high**) zaehlt nur mit Pfad/Ort in der Zeile
            return _has_pathish(body)
        bare = _BARE_HIGH_FIRST_RE.match(body)
        if bare and _is_pathish_token(bare.group(1)):
            # nacktes Severity-Wort zaehlt nur direkt vor Pfad/Ort ("- high a.py:1 ...")
            return True
    # Tabellenzeile mit Pfad und Severity-Zelle ("| 1 | tools/auto.py:247 | high | ... |").
    if s.startswith("|") and _TABLE_HIGH_RE.search(s) and _has_pathish(s):
        return True
    # Prosa-Finding ("Finding high: ...", "Befund: [high] ...").
    if _PROSE_HIGH_FINDING_RE.search(s):
        return True
    return False


def _collect_high_from_json(obj: object, out: list[str]) -> None:
    if isinstance(obj, dict):
        severity = str(obj.get("severity") or "").strip().lower()
        if severity in _HIGH_SEVERITIES:
            label = obj.get("text") or obj.get("message") or obj.get("check") or "finding"
            out.append(str(label)[:200])
        for value in obj.values():
            _collect_high_from_json(value, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_high_from_json(item, out)


def _json_high_findings(text: str) -> list[str]:
    decoder = json.JSONDecoder()
    out: list[str] = []
    idx = 0
    while True:
        start = text.find("{", idx)
        if start == -1:
            break
        try:
            data, end = decoder.raw_decode(text, start)
        except ValueError:
            idx = start + 1
            continue
        _collect_high_from_json(data, out)
        idx = end
    return out


def high_findings(text: str) -> list[str]:
    """Findings mit Schwere >= high: Finding-Zeilen (Bullet+Ort) und JSON-Findings."""
    out = [
        line.strip()[:200]
        for line in text.splitlines()
        if _line_is_high_finding(line)
    ]
    out.extend(_json_high_findings(text))
    return out


_REVIEW_CONTENT_RE = re.compile(
    r"(selbstcheck|self[- ]?check|findings|befunde|gepr(?:ue|ü)ft|pr(?:ue|ü)fung|reviewergebnis)",
    re.IGNORECASE,
)


def parse_verdict(text: str) -> tuple[str | None, str | None]:
    """(kind, token) aus REVIEW.md — kind ist 'pass', 'changes' oder None."""
    for line in text.splitlines():
        match = _VERDICT_LINE_RE.search(line)
        if match:
            token = match.group(1).lower()
            return ("pass" if token in _PASS_TOKENS else "changes"), token
    match = REVIEW_PASS_RE.search(text)
    if match:
        return "pass", match.group(1).lower()
    match = REVIEW_CHANGES_RE.search(text)
    if match:
        return "changes", match.group(1).lower()
    return None, None


_RELEASE_DEFAULTS = {
    "require_files": ["CHANGELOG.md"],
    "build_command": "",
    "build_timeout_s": 0,
}
_AUTO_ADVANCE_DEFAULT = "SM"
_CONFIG_DEFAULTS = {
    "strictness": "warn", "grade": "", "verify": "", "skip_paths": [],
    "auto_advance": _AUTO_ADVANCE_DEFAULT,
    "release": _RELEASE_DEFAULTS,
}


def _normalize_auto_advance(value) -> str:
    """`.stage.json` auto_advance: bool/str -> Teilmenge von 'SML' in fester Reihenfolge.

    Default "SM" (Grade S und M advance'n bei gruenem Gate automatisch, Grade L manuell).
    "" (auch false/"none"/"off") schaltet ab; true/"all" = "SML"; ungueltig -> Default.
    """
    if isinstance(value, bool):
        return "SML" if value else ""
    if not isinstance(value, str):
        return _AUTO_ADVANCE_DEFAULT
    text = value.strip().upper()
    if text in ("", "NONE", "OFF", "FALSE", "0"):
        return ""
    if text in ("TRUE", "1", "ALL"):
        return "SML"
    if text and set(text) <= {"S", "M", "L"}:
        return "".join(grade for grade in "SML" if grade in text)
    return _AUTO_ADVANCE_DEFAULT


DEFAULT_SKIP_PATHS = (
    "__pycache__/**",
    "**/__pycache__/**",
    "*.pyc",
    ".pytest_cache/**",
    "**/.pytest_cache/**",
    ".ruff_cache/**",
    "**/.ruff_cache/**",
    ".mypy_cache/**",
    "**/.mypy_cache/**",
)


def load_config(repo: str | None) -> dict:
    """Repo-Config `<repo>/.stage.json` (optional): strictness, grade, verify, skip_paths.

    `skip_paths` erweitert die eingebauten DEFAULT_SKIP_PATHS (Python-Caches), ersetzt sie nicht.
    """
    defaults = dict(_CONFIG_DEFAULTS)
    defaults["skip_paths"] = list(DEFAULT_SKIP_PATHS)
    defaults["release"] = {
        **_RELEASE_DEFAULTS,
        "require_files": list(_RELEASE_DEFAULTS["require_files"]),
    }
    if not repo or not Path(repo).is_dir():
        return defaults
    path = Path(repo) / ".stage.json"
    try:
        if not path.is_file():
            return defaults
        loaded = json.loads(path.read_text(encoding="utf-8"))
        data = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return defaults
    cfg = dict(defaults)
    cfg.update({k: v for k, v in data.items() if k in _CONFIG_DEFAULTS})
    if cfg["strictness"] not in ("off", "warn", "enforce"):
        cfg["strictness"] = "warn"
    cfg["auto_advance"] = _normalize_auto_advance(cfg.get("auto_advance"))
    release = dict(defaults["release"])
    raw_release = data.get("release")
    if isinstance(raw_release, dict):
        if isinstance(raw_release.get("require_files"), list):
            release["require_files"] = [
                str(item).strip() for item in raw_release["require_files"]
                if str(item).strip()
            ]
        if isinstance(raw_release.get("build_command"), str):
            release["build_command"] = raw_release["build_command"].strip()
        raw_timeout = raw_release.get("build_timeout_s")
        if (
            isinstance(raw_timeout, (int, float))
            and not isinstance(raw_timeout, bool)
            and raw_timeout > 0
        ):
            release["build_timeout_s"] = float(raw_timeout)
    cfg["release"] = release
    extra = cfg["skip_paths"] if isinstance(cfg["skip_paths"], list) else []
    merged: list[str] = []
    for pattern in [*DEFAULT_SKIP_PATHS, *extra]:
        text = str(pattern)
        if text and text not in merged:
            merged.append(text)
    cfg["skip_paths"] = merged
    return cfg


def filter_skipped(paths: list[str], repo: str | None) -> list[str]:
    """Filtert Pfade gegen `skip_paths` der Repo-Config (inkl. DEFAULT_SKIP_PATHS)."""
    skip = [str(p) for p in load_config(repo).get("skip_paths") or []]
    if not skip:
        return list(paths)
    return [p for p in paths if not any(fnmatch.fnmatch(p, pat) for pat in skip)]


def _git(repo: str, args: list[str], timeout: float = 20.0) -> tuple[int, str]:
    from ..tools.auto import _verify_env

    try:
        proc = subprocess.run(
            ["git", "-C", repo, *args],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            env=_verify_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return proc.returncode, proc.stdout or ""


def git_head(repo: str | None) -> str | None:
    """Aktueller HEAD-SHA (fuer base_head beim Task-Start), None wenn kein Repo/Commit."""
    if not repo or not Path(repo).is_dir():
        return None
    rc, out = _git(repo, ["rev-parse", "HEAD"])
    head = out.strip()
    return head if rc == 0 and head else None


def committed_paths(repo: str | None, base_head: str | None) -> list[str]:
    """Pfade, die seit base_head committet wurden (base_head..HEAD, repo-relativ)."""
    if not repo or not base_head or not Path(repo).is_dir():
        return []
    rc, out = _git(repo, ["diff", "--name-only", f"{base_head}..HEAD"])
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def changed_paths(repo: str | None, base_head: str | None = None) -> list[str]:
    """Geaenderte Pfade: Working Tree (status --porcelain) + Commits seit base_head."""
    if not repo or not Path(repo).is_dir():
        return []
    # -uall: untracked Dateien einzeln listen (sonst kollabiert git z.B. "docs/"
    # und Pfadpruefung/require_files sehen die Datei nicht).
    rc, out = _git(repo, ["status", "--porcelain", "-uall"])
    if rc != 0:
        return []
    paths: list[str] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        rest = line[3:].strip()
        if " -> " in rest:
            rest = rest.split(" -> ", 1)[1]
        rest = rest.strip('"')
        if rest:
            paths.append(rest)
    paths.extend(committed_paths(repo, base_head))
    return sorted(set(paths))


def untracked_paths(repo: str | None) -> list[str]:
    """Untracked Dateien (nicht ignoriert), repo-relativ."""
    if not repo or not Path(repo).is_dir():
        return []
    rc, out = _git(repo, ["ls-files", "--others", "--exclude-standard"])
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def collect_diff(repo: str, base_head: str | None, max_chars: int = 4000) -> dict:
    """Unified Diff base_head..Working Tree (sonst HEAD..WT) inkl. untracked Dateien fuer Review-Payloads."""
    if not repo or not Path(repo).is_dir():
        return {"files": [], "diff": "", "truncated": False, "bytes": 0}
    ref = base_head or "HEAD"
    rc, out = _git(repo, ["diff", ref], timeout=30.0)
    if rc != 0:
        out = ""
    untracked = filter_skipped(untracked_paths(repo), repo)
    if untracked:
        parts = [out] if out else []
        for rel in untracked[:50]:
            _, extra = _git(repo, ["diff", "--no-index", "--", os.devnull, rel], timeout=15.0)
            if extra:
                parts.append(extra)
        if len(untracked) > 50:
            parts.append(f"\n... ({len(untracked) - 50} weitere untracked Dateien nicht im Diff)\n")
        out = "".join(parts)
    truncated = len(out) > max_chars
    diff = out[:max_chars] + ("\n... (gekuerzt)\n" if truncated else "")
    return {"files": filter_skipped(changed_paths(repo, base_head), repo), "diff": diff,
            "truncated": truncated, "bytes": len(out)}


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()[:12]
    except OSError:
        return "missing"


def tree_fingerprint(
    repo: str | None,
    files: list[str],
    globs: list[str],
    base_head: str | None = None,
) -> str:
    """Inhalts-Fingerprint der deklarierten + geaenderten Dateien.

    Bewusst ohne HEAD-SHA: ein Commit darf die Evidence nicht stale machen.
    """
    files = normalize_files(files, repo)
    tree_skip = {
        ".git", "node_modules", ".venv", "venv", "__pycache__",
        ".pytest_cache", ".ruff_cache", ".mypy_cache",
    }
    repo_dir = Path(repo) if repo else None
    candidates: set[str] = set()
    name_only: set[str] = set()
    if repo_dir is not None and repo_dir.is_dir():
        candidates.update(filter_skipped(changed_paths(str(repo_dir), base_head), str(repo_dir)))
        patterns = [str(glob) for glob in (globs or []) if str(glob)]
        if patterns:
            # os.walk mit Skip-Dir-Pruning: .git/node_modules/venvs werden nie
            # betreten (rglob traversierte sie und filterte erst danach).
            for root, dirs, names in os.walk(repo_dir):
                dirs[:] = sorted(d for d in dirs if d not in tree_skip)
                rel_root = Path(root).relative_to(repo_dir)
                for name in names:
                    rel = (rel_root / name).as_posix() if str(rel_root) != "." else name
                    if any(fnmatch.fnmatch(rel, pattern) for pattern in patterns):
                        candidates.add(rel)
        for rel in files:
            if (repo_dir / rel).exists():
                candidates.add(rel)
        candidates = set(filter_skipped(sorted(candidates), str(repo_dir)))
    else:
        # R17-A6: ohne Repo sind die deklarierten Pfade der einzige Inhalt, der
        # sich aendern kann. Ohne sie blieb der Fingerprint konstant (sha1("")),
        # die stale-Erkennung war tot. Globs bleiben aussen vor (kein os.walk
        # auf cwd/HOME).
        # R18-A8: relative Pfade OHNE Repo wurden gegen den Prozess-CWD gelesen —
        # derselbe State in einem anderen cwd ergab einen anderen Fingerprint
        # (cached verify pass weg / stale). Ohne Repo gibt es keine stabile Basis:
        # nur absolute Pfade tragen Inhalt bei, relative nur ihren Namen.
        for rel in files:
            if Path(rel).is_absolute():
                candidates.add(rel)
            else:
                name_only.add(rel)
    digest = hashlib.sha1(usedforsecurity=False)
    base_dir = repo_dir if (repo_dir is not None and repo_dir.is_dir()) else None
    for rel in sorted(candidates):
        target = (base_dir / rel) if base_dir is not None else Path(rel)
        digest.update(rel.encode("utf-8"))
        digest.update(b":")
        digest.update(_file_digest(target).encode("utf-8"))
        digest.update(b"\n")
    for rel in sorted(name_only):
        digest.update(rel.encode("utf-8"))
        digest.update(b":\n")
    return digest.hexdigest()[:12]


def normalize_files(files: list[str] | None, repo: str | None) -> list[str]:
    """Deklarierte Pfade: absolute Pfade innerhalb von repo -> repo-relativ (POSIX).

    Relative Pfade bleiben unveraendert (nur fuehrendes "./" faellt weg), absolute
    Pfade ausserhalb des Repos bleiben absolut (der Aufrufer sieht sie im Feedback).
    """
    out: list[str] = []
    seen: set[str] = set()
    try:
        repo_root: Path | None = None
        if repo and Path(repo).is_dir():
            repo_root = Path(repo).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        repo_root = None
    for raw in files or []:
        text = str(raw).strip()
        if not text:
            continue
        value = text
        try:
            path = Path(text).expanduser()
        except (RuntimeError, OSError, ValueError):
            path = None
        if path is not None and path.is_absolute():
            if repo_root is not None:
                try:
                    rel = path.resolve(strict=False).relative_to(repo_root)
                except (OSError, ValueError):
                    rel = None
                if rel is not None and str(rel) not in ("", "."):
                    value = rel.as_posix()
        else:
            while value.startswith("./"):
                value = value[2:]
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def allowed(rel: str, files: list[str], globs: list[str]) -> bool:
    if rel in files:
        return True
    return any(fnmatch.fnmatch(rel, pattern) for pattern in globs)


def refresh_stale(state: dict) -> bool:
    """Setzt stale, wenn sich die deklarierten/geaenderten Dateien seit dem Gate geaendert haben.

    Mutiert state (stale/stale_reason) — der Aufrufer speichert.
    """
    if state.get("stale"):
        return True
    fingerprint = state.get("gate_fingerprint")
    if not fingerprint:
        return False
    current = tree_fingerprint(
        state.get("repo") or "",
        state.get("files") or [],
        state.get("globs") or [],
        state.get("base_head"),
    )
    if current != fingerprint:
        state["stale"] = True
        state["stale_reason"] = f"Dateien seit Gate geaendert (fingerprint {fingerprint} -> {current})"
        return True
    return False


def _file_gate(state: dict, name: str) -> tuple[str, str, dict]:
    path = task_dir(state) / name
    if not path.exists():
        return "fail", f"{name} fehlt ({path})", {}
    size = path.stat().st_size
    if size == 0:
        return "fail", f"{name} ist leer", {}
    return "pass", f"{name} vorhanden", {"bytes": size}


def _implement_gate(state: dict) -> tuple[str, str, dict]:
    repo = state.get("repo") or ""
    if not repo or not Path(repo).is_dir():
        return "fail", "repo fehlt oder ungueltig (stage op=start repo=...)", {}
    files = normalize_files(state.get("files") or [], repo)
    globs = state.get("globs") or []
    changed = filter_skipped(changed_paths(repo, state.get("base_head")), repo)
    if not files and not globs:
        if changed:
            return "pass", "keine Pfad-Beschraenkung deklariert", {"changed": changed[:20]}
        return "fail", "keine Aenderung im Repo", {}
    offenders = [p for p in changed if not allowed(p, files, globs)]
    if offenders:
        return (
            "fail",
            "Pfade ausserhalb der Deklaration geaendert: " + ", ".join(offenders[:10]),
            {"offenders": offenders[:20]},
        )
    if not changed:
        return "fail", "keine Aenderung im Repo", {}
    return "pass", f"{len(changed)} geaenderte Datei(en), alle deklariert", {"changed": changed[:20]}


def _verify_timeout() -> float:
    """Timeout pro Aufruf aus STAGE_GATE_VERIFY_TIMEOUT, sonst Modul-Default."""
    raw = os.environ.get("STAGE_GATE_VERIFY_TIMEOUT")
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return GATE_TIMEOUT_S


def _verify_gate(state: dict) -> tuple[str, str, dict]:
    cmd = (state.get("verify") or "").strip()
    if not cmd:
        return "fail", "kein verify-Command gesetzt (stage op=start verify=...)", {}
    repo = state.get("repo") or ""
    if repo and not Path(repo).is_dir():
        return "fail", f"repo nicht gefunden: {repo}", {}
    timeout = _verify_timeout()
    log_path = task_dir(state) / "VERIFY.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    rc: int | None = None
    # Funktionslokaler Import: plan_follow.tools.auto importiert plan_core/tools.base,
    # ein Top-Level-Import aus plan_stage waere zirkulaer. Der verify-Befehl braucht die
    # gleiche sanitisierte Env wie der Auto-Verify (0.6.6): der Gateway-PYTHONPATH
    # (Runtime-venv Python 3.14) darf nicht in einen fremden Interpreter lecken.
    from ..tools.auto import _verify_env

    with log_path.open("w", encoding="utf-8", errors="replace") as fh:
        fh.write(f"$ {cmd}\n")
        fh.flush()
        try:
            proc = subprocess.Popen(
                ["bash", "-o", "pipefail", "-c", cmd],
                cwd=repo or None, stdout=fh, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                start_new_session=True,
                env=_verify_env(),
            )
        except OSError as exc:
            duration = round(time.monotonic() - started, 3)
            return "fail", f"verify nicht startbar: {exc}", {
                "cmd": cmd, "exit": None, "duration_s": duration,
                "log": str(log_path), "at": now_iso(),
            }
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
    duration = round(time.monotonic() - started, 3)
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    evidence = {
        "cmd": cmd, "exit": None if timed_out else rc,
        "stdout_tail": text[-400:], "stderr_tail": "",
        "duration_s": duration, "log": str(log_path), "at": now_iso(),
    }
    if timed_out:
        return "fail", f"verify timeout ({timeout:g}s)", evidence
    if rc == 0:
        return "pass", "verify exit 0", evidence
    return "fail", f"verify exit {rc}", evidence


def _plan_review_gate(state: dict) -> tuple[str, str, dict] | None:
    """Review-Gate ueber das plan_follow-review_result (p2d, Review-Dedupe).

    Liefert (status, reason, evidence), wenn der Task zu einem Plan gehoert und
    dort ein ``review_result`` gespeichert ist (plan_review_save_result).
    None = kein plan_follow-Review vorhanden — dann bleibt der bisherige
    REVIEW.md-/Nonce-Pfad zustaendig (z. B. manuelle Stage-States).
    """
    plan_id = str(state.get("plan_id") or "").strip()
    if not plan_id:
        return None
    try:
        from .. import plan_core

        plan = plan_core._load_plan(plan_id)
        task = (plan or {}).get("tasks", {}).get(str(state.get("task_id") or ""))
    except Exception:  # noqa: BLE001 — Lesefehler = kein plan_follow-Review
        return None
    if not isinstance(task, dict):
        return None
    result = task.get("review_result")
    if not isinstance(result, dict) or not result:
        return None
    from ..tools.review import _scope_fingerprint

    status = str(result.get("status") or "").lower()
    stored_scope = result.get("scope")
    scope_ok = (not stored_scope) or stored_scope == _scope_fingerprint(task)
    evidence = {
        "source": "plan_follow",
        "status": status,
        "scope": stored_scope,
        "timestamp": result.get("timestamp"),
    }
    raw_issues = result.get("issues")
    issues = raw_issues if isinstance(raw_issues, list) else []
    high = [
        issue for issue in issues
        if isinstance(issue, dict)
        and str(issue.get("severity") or "").strip().lower() in _HIGH_SEVERITIES
    ]
    if high:
        evidence["high_count"] = len(high)
        evidence["high_findings"] = [
            str(issue.get("message") or issue.get("check") or "")[:160] for issue in high[:5]
        ]
    if status == "passed" and scope_ok and high:
        return (
            "fail",
            f"plan_follow review_result=pass, aber {len(high)} Finding(s) >= high",
            evidence,
        )
    if status == "passed" and scope_ok:
        return "pass", "plan_follow review_result=pass", evidence
    if status == "passed":
        return "fail", "plan_follow review_result veraltet (Scope geaendert)", evidence
    return "fail", f"plan_follow review_result={status or 'unknown'}", evidence


def _review_gate(state: dict) -> tuple[str, str, dict]:
    # p2d: plan_follow-review_result hat Vorrang; der Nonce-/REVIEW.md-Pfad
    # gilt nur fuer Tasks ohne gespeichertes plan_follow-Review.
    plan_gate = _plan_review_gate(state)
    if plan_gate is not None:
        return plan_gate
    grade = str(state.get("grade") or "")
    source = str((state.get("review") or {}).get("source") or "")
    # B2 (2027-01-01): Grade L verlangt eine frische Review-Quelle
    # (plan_follow review_result wurde oben behandelt, sonst subagent_stop-Hook).
    if grade == "L" and source != "subagent_stop":
        return (
            "fail",
            "Grade L verlangt frisches Review: plan_follow review_result=pass oder "
            "stage(op=review) + Subagent (subagent_stop) — REVIEW.md allein reicht fuer L nicht",
            {"source": "gate"},
        )
    path = task_dir(state) / "REVIEW.md"
    if not path.exists():
        return "fail", "REVIEW.md fehlt (Clean-Context-Review, Verdict pass)", {}
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return "fail", "REVIEW.md ist leer", {}
    kind, token = parse_verdict(text)
    high = high_findings(text)
    evidence: dict = {"bytes": len(text)}
    if high:
        evidence["high_count"] = len(high)
        evidence["high_findings"] = high[:5]
    if kind == "pass" and high:
        return (
            "fail",
            f"REVIEW verdict {token}, aber {len(high)} Finding(s) >= high",
            evidence,
        )
    if kind == "pass":
        # B2 (2027-01-01): Verdict allein ist Selbstauskunft ohne Inhalt —
        # Grade M braucht eine Selbstcheck-/Findings-Sektion (Subagent-Reviews
        # ausgenommen).
        if grade == "M" and source != "subagent_stop" and not _REVIEW_CONTENT_RE.search(text):
            return (
                "fail",
                "REVIEW.md ohne Selbstcheck-/Findings-Sektion — 'Verdict: pass' allein zaehlt "
                "bei Grade M nicht (Selbstcheck, Findings, Geprueft o.ae. ergaenzen)",
                evidence,
            )
        return "pass", f"REVIEW verdict {token}", evidence
    if kind == "changes":
        return "fail", f"REVIEW verdict {token}", evidence
    return "fail", "REVIEW.md ohne verdict", evidence


def _release_build(state: dict, cmd: str, timeout: float) -> tuple[bool, str, dict]:
    """Fuehrt das optionale Release-Build-Kommando aus, Log in BUILD.log."""
    repo = state.get("repo") or ""
    log_path = task_dir(state) / "BUILD.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    rc: int | None = None
    from ..tools.auto import _verify_env

    with log_path.open("w", encoding="utf-8", errors="replace") as fh:
        fh.write(f"$ {cmd}\n")
        fh.flush()
        try:
            proc = subprocess.Popen(
                ["bash", "-o", "pipefail", "-c", cmd],
                cwd=repo or None, stdout=fh, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                start_new_session=True,
                env=_verify_env(),
            )
        except OSError as exc:
            duration = round(time.monotonic() - started, 3)
            return False, f"build nicht startbar: {exc}", {
                "cmd": cmd, "exit": None, "duration_s": duration,
                "log": str(log_path), "at": now_iso(),
            }
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
    duration = round(time.monotonic() - started, 3)
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    evidence = {
        "cmd": cmd, "exit": None if timed_out else rc,
        "stdout_tail": text[-400:], "duration_s": duration,
        "log": str(log_path), "at": now_iso(),
    }
    if timed_out:
        return False, f"build timeout ({timeout:g}s)", evidence
    if rc == 0:
        return True, "build exit 0", evidence
    return False, f"build exit {rc}", evidence


def _release_gate(state: dict) -> tuple[str, str, dict]:
    repo = state.get("repo") or ""
    entry = (state.get("gates") or {}).get("verify") or {}
    if entry.get("status") != "pass":
        return "fail", "verify-Gate nicht gruen", {}
    expected = entry.get("fingerprint")
    if not expected:
        return "fail", "verify-Evidence ohne Fingerprint — verify-Gate neu laufen lassen", {}
    current = tree_fingerprint(
        repo, state.get("files") or [], state.get("globs") or [], state.get("base_head")
    )
    if current != expected:
        return "fail", "verify-Evidence veraltet (Dateien seit verify geaendert) — verify-Gate neu", {
            "verify_fingerprint": expected, "current": current,
        }
    changed = filter_skipped(changed_paths(repo, state.get("base_head")), repo)
    repo_path = Path(repo) if repo else None

    def _changed(path: str) -> bool:
        norm = path
        while norm.startswith("./"):
            norm = norm[2:]
        return norm in changed

    cfg = load_config(repo).get("release") or {}
    require = [str(item) for item in (cfg.get("require_files") or [])]
    missing: list[str] = []
    absent: list[str] = []
    for req in require:
        if repo_path is not None and not (repo_path / req).is_file():
            absent.append(req)
        elif not _changed(req):
            missing.append(req)
    evidence: dict = {"changed": changed[:20], "required": require}
    if absent:
        return (
            "fail",
            "Release-Datei fehlt oder geloescht: " + ", ".join(absent),
            {**evidence, "absent": absent},
        )
    if missing:
        return (
            "fail",
            "Release-Dateien nicht geaendert: " + ", ".join(missing),
            {**evidence, "missing": missing},
        )
    version_path = (repo_path / "VERSION") if repo_path is not None else None
    if version_path is not None and "VERSION" in changed and not version_path.is_file():
        return (
            "fail",
            "VERSION geloescht (Release braucht Versionsbump)",
            {**evidence, "version_deleted": True},
        )
    version_exists = bool(version_path is not None and version_path.is_file())
    if version_exists and not _changed("VERSION"):
        return (
            "fail",
            "VERSION nicht geaendert (Release verlangt Versionsbump)",
            {**evidence, "version_required": True},
        )
    reason_parts = ["verify frisch", *require]
    if version_exists:
        reason_parts.append("VERSION")
    build_cmd = str(cfg.get("build_command") or "").strip()
    if build_cmd:
        raw_timeout = cfg.get("build_timeout_s") or 0
        timeout = _verify_timeout() if not raw_timeout else float(raw_timeout)
        ok, build_reason, build_ev = _release_build(state, build_cmd, timeout)
        evidence["build"] = build_ev
        if not ok:
            return "fail", build_reason, evidence
        reason_parts.append("Build exit 0")
    return (
        "pass",
        "Release-Belege vorhanden (" + ", ".join(reason_parts) + ")",
        evidence,
    )


def _token_in_text(token: str, text: str) -> bool:
    """Token mit Grenzen matchen: a.py passt nicht in data.py (Review-Fund 0.6.4).

    Satzendpunkt nach dem Token ("... a.py.") bleibt erlaubt; ".bak"-Fortsetzung nicht.
    """
    pattern = r"(?<![\w./-])" + re.escape(token) + r"(?![\w/-])(?!\.\w)"
    return re.search(pattern, text) is not None


def _enforce_content_gate(
    state: dict, filename: str, tokens: list[str], label: str
) -> tuple[str, str, dict] | None:
    """Inhaltscheck fuer understand/design nur bei strictness=enforce."""
    if load_config(state.get("repo")).get("strictness") != "enforce":
        return None
    if not tokens:
        return None
    try:
        text = (task_dir(state) / filename).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if any(_token_in_text(token, text) for token in tokens):
        return None
    return (
        "fail",
        f"{filename} nennt keinen {label}",
        {"bytes": len(text), "expected_refs": tokens[:10]},
    )


def check_gate(state: dict, stage: str) -> tuple[str, str, dict]:
    if stage == "understand":
        result = _file_gate(state, "NOTES.md")
        if result[0] != "pass":
            return result
        repo = state.get("repo") or ""
        files = normalize_files(state.get("files") or [], repo)
        globs = [str(item) for item in (state.get("globs") or [])]
        extra = _enforce_content_gate(
            state, "NOTES.md", [*files, *globs], "deklarierten Pfad"
        )
        return extra or result
    if stage == "design":
        result = _file_gate(state, "DESIGN.md")
        if result[0] != "pass":
            return result
        repo = state.get("repo") or ""
        files = normalize_files(state.get("files") or [], repo)
        globs = [str(item) for item in (state.get("globs") or [])]
        verify = str(state.get("verify") or "").strip()
        tokens = [*files, *globs, *([verify] if verify else [])]
        extra = _enforce_content_gate(
            state, "DESIGN.md", tokens, "deklarierten Pfad oder verify"
        )
        return extra or result
    if stage == "implement":
        return _implement_gate(state)
    if stage == "verify":
        return _verify_gate(state)
    if stage == "review":
        return _review_gate(state)
    if stage == "release":
        return _release_gate(state)
    raise StageError(f"Unbekannte Stufe {stage!r}")


def run_gate(state: dict, fingerprint: str | None = None) -> dict:
    """Fuehrt das Gate der aktuellen Stufe aus, schreibt gates[stage] + gate_fingerprint."""
    stage = state["stage"]
    started = time.monotonic()
    status, reason, evidence = check_gate(state, stage)
    entry = {
        "status": status, "reason": reason, "evidence": evidence, "at": now_iso(),
        "duration_s": round(time.monotonic() - started, 3),
    }
    state.setdefault("gates", {})[stage] = entry
    if status == "pass":
        cached = fingerprint if fingerprint is not None else tree_fingerprint(
            state.get("repo") or "",
            state.get("files") or [],
            state.get("globs") or [],
            state.get("base_head"),
        )
        state["gate_fingerprint"] = cached
        entry["fingerprint"] = cached
        state["stale"] = False
        state["stale_reason"] = None
    return entry


# ─── Verify-Dedupe (p2c) ──────────────────────────────────────────────────────


def cached_verify_pass(state: dict) -> dict | None:
    """Gruener verify-Gate-Eintrag, solange der Datei-Fingerprint aktuell ist.

    Quelle fuer die Verify-Dedupe in plan_complete (p2c): plan_follow nimmt den
    Gate-Eintrag statt den verify-Befehl ein zweites Mal zu starten. None heisst
    'nicht verfuegbar' — dann laeuft plan_core.auto_verify_task wie bisher.
    """
    entry = (state.get("gates") or {}).get("verify") or {}
    if entry.get("status") != "pass":
        return None
    expected = entry.get("fingerprint")
    if not expected:
        return None
    # R17-A1: Der Eintrag gilt nur fuer den Befehl, der ihn erzeugt hat. Ohne
    # diesen Vergleich friert ein geaenderter (oder geleerter) verify-Command
    # die alte gruene Antwort ein — plan_complete schliesst dann ohne Lauf ab.
    ran_cmd = str(((entry.get("evidence") or {}).get("cmd")) or "").strip()
    if not ran_cmd or ran_cmd != str(state.get("verify") or "").strip():
        return None
    current = tree_fingerprint(
        state.get("repo") or "",
        state.get("files") or [],
        state.get("globs") or [],
        state.get("base_head"),
    )
    if current != expected:
        return None
    return entry


def verify_result_from_gate(entry: dict) -> dict:
    """Stage-Gate-Eintrag (verify) -> verify_result-Format von auto_verify_task."""
    evidence = entry.get("evidence") or {}
    exit_code = evidence.get("exit")
    status = "passed" if entry.get("status") == "pass" else "failed"
    return {
        "status": status,
        "exit_code": exit_code,
        "stdout": str(evidence.get("stdout_tail") or ""),
        "stderr": "",
        "source": "stage_gate",
        "deduped": True,
        "reason": str(entry.get("reason") or ""),
    }


# ─── Repo-Aufloesung (Bruecken-Helfer, auch vom Stage-Runner nutzbar) ────────

_VERIFY_CD_RE = re.compile(
    r"""(?:^|[;&|(\n]|\$\()\s*cd\s+(?:"([^"]+)"|'([^']+)'|([^\s&;|)]+))"""
)


def _expand(path: str | Path) -> Path | None:
    """Path.expanduser ohne RuntimeError bei unbekanntem ~user."""
    try:
        return Path(path).expanduser()
    except (RuntimeError, OSError, ValueError):
        return None


def _git_toplevel(path: Path) -> str:
    """Repo-Wurzel (Verzeichnis mit .git) oberhalb von path; '' wenn keine."""
    candidate = _expand(path)
    if candidate is None:
        return ""
    try:
        dirs = [candidate] if candidate.is_dir() else []
        dirs.extend(candidate.parents)
    except OSError:
        return ""
    for directory in dirs:
        try:
            if directory.is_dir() and (directory / ".git").exists():
                return str(directory.resolve())
        except OSError:
            continue
    return ""


def resolve_repo(repo: str | None, task: dict[str, Any] | None = None) -> str:
    """Repo fuer einen Task: Argument > task.repo > git-Toplevel der files > `cd` in verify.

    Ein expliziter Pfad wird expandiert, relative Pfade werden gegen cwd absolut
    gemacht; existiert das Verzeichnis nicht, wird aus den Task-Daten weitergesucht.
    """
    task = task or {}
    for raw in (repo, task.get("repo")):
        explicit_raw = str(raw or "").strip()
        if not explicit_raw:
            continue
        explicit = _expand(explicit_raw)
        if explicit is None:
            continue
        if not explicit.is_absolute():
            explicit = Path.cwd() / explicit
        if explicit.is_dir():
            return str(explicit.resolve())
    for raw in str_list(task.get("files")):
        path = _expand(str(raw))
        if path is not None and path.is_absolute():
            top = _git_toplevel(path)
            if top:
                return top
    for match in _VERIFY_CD_RE.finditer(str(task.get("verify") or "")):
        raw = next((g for g in match.groups() if g), "")
        path = _expand(raw)
        if path is None or not path.is_absolute():
            continue
        top = _git_toplevel(path)
        if top:
            return top
    return ""


def repair_existing_state(
    state: dict[str, Any], repo: str = "", task: dict[str, Any] | None = None,
    *, git_head_fn=None,
) -> dict[str, Any] | None:
    """Legacy-State (repo leer, files absolut) reparieren; Rueckgabe: neuer State oder None.

    Erlaubt, solange kein repo-abhaengiges Gate (implement/verify/review/release)
    gruen ist. Datei-Gates (understand/design) bleiben gueltig; ein vorhandener
    gate_fingerprint wird neu berechnet.
    """
    if state.get("status") != "active":
        return None
    gates = state.get("gates") or {}
    passed = {
        str(name) for name, entry in gates.items()
        if isinstance(entry, dict) and entry.get("status") == "pass"
    }
    if not passed <= {"understand", "design"}:
        return None
    head_fn = git_head_fn or git_head
    task = task if isinstance(task, dict) else {}
    candidate = {**state}
    candidate["history"] = list(state.get("history") or [])
    candidate["gates"] = {
        str(name): (dict(entry) if isinstance(entry, dict) else entry)
        for name, entry in gates.items()
    }
    repo_now = str(candidate.get("repo") or "").strip()
    files_now = str_list(candidate.get("files"))
    merged = {
        "repo": str(task.get("repo") or "") or repo_now,
        "files": [*files_now, *str_list(task.get("files"))],
        "verify": str(candidate.get("verify") or task.get("verify") or ""),
    }
    new_repo = resolve_repo(str(repo or ""), merged)
    if not new_repo:
        return None
    new_files = normalize_files(files_now, new_repo)
    new_base = candidate.get("base_head")
    base_backfilled = False
    if new_base is None:
        new_base = head_fn(new_repo)
        base_backfilled = new_base is not None
    if new_repo == repo_now and new_files == files_now and not base_backfilled:
        return None
    candidate["repo"] = new_repo
    candidate["files"] = new_files
    if base_backfilled:
        candidate["base_head"] = new_base
    if passed and candidate.get("gate_fingerprint"):
        fingerprint = tree_fingerprint(
            new_repo, new_files, list(candidate.get("globs") or []), candidate.get("base_head")
        )
        candidate["gate_fingerprint"] = fingerprint
        for name in passed:
            entry = candidate["gates"].get(name)
            if isinstance(entry, dict) and "fingerprint" in entry:
                entry["fingerprint"] = fingerprint
    candidate["history"].append({
        "at": now_iso(), "by": "repair", "from": None, "to": candidate.get("stage"),
        "reason": "repo/files normalisiert",
    })
    candidate["updated_at"] = now_iso()
    return candidate
