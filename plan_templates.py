"""plan_templates.py — Reusable plan templates for plan_follow plugin.

Each template defines a sequence of tasks with names, verify commands,
files patterns, and review profiles. Templates can be:

1. Built-in (Python dicts below)
2. User-defined (YAML files in ~/.hermes/plans/templates/*.yaml)

Tasks support {{param}} placeholders for parameterization:
  plan_create(template="deploy", params={"env": "staging", "url": "..."})
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
from typing import Any, Optional

try:  # PyYAML ist optional — User-Templates werden sonst uebersprungen
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

from ._fmt import fmt_err, fmt_ok, fmt_table
from .tools.paths import assert_writable
from .tools.resolver import resolve_templates_dir

logger = logging.getLogger("plan_follow")

# Pfad kommt aus dem Resolver (PLAN_FOLLOW_TEMPLATES_DIR → plan_core.TEMPLATES_DIR
# → PLANS_DIR/templates), nicht aus einer eigenen ENV-Auswertung.
TEMPLATES_DIR = resolve_templates_dir()

# ─── Built-in Templates ───────────────────────────────────────────────────────

# Default parameter values per template (users can override via params={})
TEMPLATE_DEFAULTS: dict[str, dict[str, str]] = {
    "deploy": {
        # Leer statt echo: ein Platzhalter-echo ist eine Scheinpruefung und
        # blockiert den Plan (v0.5.34 behandelt echo als CRITICAL). Leer = Hinweis.
        "build_command": "",
        "test_command": "python3 -m pytest",
        "service": "app-service",
        "verify_url": "http://localhost:8080/health",
    },
    "bugfix": {
        "test_command": "python3 -m pytest",
        "lint_command": "ruff check",
    },
    "feature": {
        "typecheck_command": "",
        "test_command": "python3 -m pytest",
        "lint_command": "ruff check",
    },
    "refactoring": {
        "test_coverage_command": "python3 -m pytest --cov",
        "typecheck_command": "",
        "lint_command": "ruff check",
    },
    "docs": {
        "test_command": "",
    },
    "infrastructure": {
        # i3 nutzt {{test_command}}, i4 {{service}}/{{verify_url}}. Fehlte ein
        # Default, blieb der Platzhalter LITERAL im verify (auto-verify nie
        # gruen) bzw. wurde zu '' (gar kein verify) — Bughunt R14, P2.
        "test_command": "test -d /etc",
        "service": "app-service",
        "verify_url": "http://localhost:8080/health",
    },
    "go-setup": {
        "test_command": "go test ./...",
        "lint_command": "go vet ./...",
        "build_command": "go build ./...",
    },
    "security": {
        "scan_command": "echo 'security scan: nicht konfiguriert'",
    },
}


PROJECT_MARKERS = (
    "package.json", "go.mod", "Cargo.toml", "pyproject.toml", "setup.py", "composer.json",
    "requirements.txt", "tox.ini", "pytest.ini", "Makefile", "Gemfile", "pom.xml",
    "build.gradle", "build.gradle.kts", "deno.json", "uv.lock",
)
PROJECT_MARKER_GLOBS = ("*.csproj", "*.sln")


def detect_project_markers(base: str = "", *, fallback_cwd: bool = False, depth: int = 1) -> bool:
    """True, wenn im Verzeichnis (oder einer Ebene darunter) ein Projekt-Marker liegt.

    Templates duerfen einen Python-Default annehmen (der User hat das Template
    explizit gewaehlt). Fuer Pruefungen (Peer-Review) ist das nicht zulaessig:
    dort darf kein Testbefehl erfunden werden, wenn kein Code-Projekt vorliegt.

    ``fallback_cwd=False`` (Peer-Review) bedeutet: ohne repo-Pfad gibt es keinen
    Treffer. Sonst erbte ein Ops-Plan den Testbefehl des Agenten-Arbeitsverzeichnisses.
    ``depth`` prueft zusaetzlich direkte Unterordner (Monorepo ``backend/pyproject.toml``).
    """
    import glob

    if not base:
        if not fallback_cwd:
            return False
        base = os.getcwd()
    base = os.path.expanduser(str(base))
    if not os.path.isdir(base):
        return False

    def _has_marker(directory: str) -> bool:
        for marker in PROJECT_MARKERS:
            if os.path.exists(os.path.join(directory, marker)):
                return True
        for pattern in PROJECT_MARKER_GLOBS:
            if glob.glob(os.path.join(directory, pattern)):
                return True
        return False

    if _has_marker(base):
        return True
    if depth <= 0:
        return False
    try:
        children = [os.path.join(base, entry) for entry in sorted(os.listdir(base))[:50]]
    except OSError:
        return False
    return any(os.path.isdir(child) and _has_marker(child) for child in children)



def _auto_detect_project_defaults(repo: str = "") -> dict[str, str]:
    """Auto-detect project type and return appropriate default commands.

    Checks for project marker files in the repo directory (or CWD).
    Returns a dict with test_command, lint_command, build_command, etc.
    """

    base = os.path.expanduser(repo) if repo else os.getcwd()

    # Check for project markers
    markers = {
        "package.json": {
            "test_command": "npm test",
            "lint_command": "npx tsc --noEmit",
            "typecheck_command": "npx tsc --noEmit",
            "build_command": "npm run build",
        },
        "go.mod": {
            "test_command": "go test ./...",
            "lint_command": "go vet ./...",
            "typecheck_command": "go vet ./...",
            "build_command": "go build ./...",
        },
        "Cargo.toml": {
            "test_command": "cargo test",
            "lint_command": "cargo clippy",
            "typecheck_command": "cargo check",
            "build_command": "cargo build",
        },
        "pyproject.toml": {
            "test_command": "python3 -m pytest",
            "lint_command": "ruff check",
            "typecheck_command": "python3 -m pyright",
            "build_command": "python3 -m build",
        },
        "setup.py": {
            "test_command": "python3 -m pytest",
            "lint_command": "ruff check",
            "typecheck_command": "",
            "build_command": "python3 -m build",
        },
        "composer.json": {
            "test_command": "vendor/bin/phpunit",
            "lint_command": "vendor/bin/phpcs",
            "build_command": "composer install --no-dev",
        },
    }

    for marker, defaults in markers.items():
        marker_path = os.path.join(base, marker)
        if os.path.exists(marker_path):
            logger.info("Projekt-Auto-Detect: %s gefunden → %s Defaults", marker, defaults.get("test_command"))
            return defaults

    logger.debug("Projekt-Auto-Detect: Kein Marker gefunden in %s — Python-Defaults", base)
    return {
        "test_command": "python3 -m pytest",
        "lint_command": "ruff check",
        "typecheck_command": "",
        "build_command": "echo 'build: nicht konfiguriert'",
    }

BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "deploy": {
        "description": "Deployment: Build → Test → Deploy → Verify",
        "tasks": [
            {"id": "d1", "name": "Build check", "files": [], "verify": "{{build_command}}", "depends_on": []},
            {"id": "d2", "name": "Tests ausführen", "files": [], "verify": "{{test_command}}", "depends_on": ["d1"]},
            {"id": "d3", "name": "Deploy to {{env}}", "files": [],
             "verify": "systemctl --user restart {{service}}", "depends_on": ["d2"]},
            {"id": "d4", "name": "Health-Check verify", "files": [],
             "verify": "curl -f {{verify_url}}", "depends_on": ["d3"]},
        ],
        "repo_hint": "BENÖTIGT: repo-Parameter mit Git-Pfad",
        "review_profile": "api-route",
    },
    "bugfix": {
        "description": "Bug-Fix mit TDD: RED → GREEN → REFACTOR",
        "tasks": [
            {"id": "b1", "name": "RED: Failenden Test schreiben", "files": ["*_test.go", "*spec.ts", "*test.py", "*_test.py"],
             "verify": "bash -c 'if {{test_command}} 2>/dev/null; then echo \"❌ RED FAILED — Tests passed unexpectedly. RED test should reproduce the bug.\"; exit 1; else echo \"✅ RED: Test failed as expected — bug reproduced\"; exit 0; fi'", "depends_on": [],
             "acceptance": ["Test reproduziert den Bug (rot)"]},
            {"id": "b2", "name": "GREEN: Fix implementieren", "files": ["src/"],
             "verify": "{{test_command}}", "depends_on": ["b1"],
             "acceptance": ["Fix implementiert, reproduzierender Test gruen"]},
            {"id": "b3", "name": "REFACTOR: Code aufräumen", "files": ["src/"],
             "verify": "{{lint_command}}", "depends_on": ["b2"],
             "acceptance": ["Refactor ohne Verhaltensaenderung, Lint gruen"]},
        ],
        "review_profile": "unit-test",
    },
    "feature": {
        "description": "Neues Feature: Spec → Implementierung → Tests → Docs",
        "tasks": [
            {"id": "f1", "name": "Spec schreiben / Types definieren", "files": ["src/"],
             "verify": "{{typecheck_command}}", "depends_on": [],
             "acceptance": ["Spec/API-Vertrag dokumentiert"]},
            {"id": "f2", "name": "RED: Tests schreiben", "files": ["*_test.go", "*spec.ts", "*test.py", "*_test.py"],
             "verify": "bash -c 'if {{test_command}} 2>/dev/null; then echo \"❌ RED FAILED — Tests passed unexpectedly. RED test should reproduce the bug.\"; exit 1; else echo \"✅ RED: Test failed as expected — bug reproduced\"; exit 0; fi'", "depends_on": ["f1"],
             "acceptance": ["Tests schreiben den erwarteten Vertrag (rot)"]},
            {"id": "f3", "name": "GREEN: Implementierung", "files": ["src/"],
             "verify": "{{test_command}}", "depends_on": ["f2"],
             "acceptance": ["Implementierung erfuellt Spec, Tests gruen"]},
            {"id": "f4", "name": "Dokumentation", "files": ["README.md", "docs/"],
             "verify": "{{lint_command}}", "depends_on": ["f3"],
             "acceptance": ["Doku aktualisiert, Lint gruen"]},
        ],
        "review_profile": "unit-test",
    },
    "refactoring": {
        "description": "Refactoring: Coverage → Refactor → Verify → Docs",
        "tasks": [
            {"id": "r1", "name": "Coverage-Check vor Refactoring", "files": [],
             "verify": "{{test_coverage_command}}", "depends_on": []},
            {"id": "r2", "name": "Refactoring durchführen", "files": ["src/"],
             "verify": "{{typecheck_command}}", "depends_on": ["r1"]},
            {"id": "r3", "name": "Tests + Coverage nach Refactoring", "files": ["*spec.ts"],
             "verify": "{{test_coverage_command}}", "depends_on": ["r2"]},
            {"id": "r4", "name": "Dokumentation aktualisieren", "files": ["README.md", "docs/"],
             "verify": "{{lint_command}}", "depends_on": ["r3"]},
        ],
        "review_profile": "full",
    },
    "research": {
        "description": "Recherche: Web-Suche → Analyse → Zusammenfassung",
        "tasks": [
            {"id": "rs1", "name": "Web-Recherche durchführen (Ergebnisse in research/raw.md)", "files": ["research/"], "verify": "test -s research/raw.md", "depends_on": []},
            {"id": "rs2", "name": "Ergebnisse analysieren", "files": ["research/"], "verify": "test -s research/analysis.md -o -s research/findings.md", "depends_on": ["rs1"]},
            {"id": "rs3", "name": "Zusammenfassung schreiben", "files": ["research/"], "verify": "test -s research/summary.md -o -s research/final.md", "depends_on": ["rs2"]},
        ],
        "review_profile": "none",
    },
    "analysis": {
        "description": "Code-Analyse: Code scannen → Ergebnisse analysieren → Report schreiben → Review",
        "tasks": [
            {"id": "a1", "name": "Code scannen und Daten sammeln (Rohergebnis in analysis/raw.json)", "files": ["analysis/"], "verify": "test -s analysis/raw.json", "depends_on": []},
            {"id": "a2", "name": "Ergebnisse analysieren und Muster erkennen", "files": ["analysis/"], "verify": "test -s analysis/findings.json -o -s analysis/patterns.md", "depends_on": ["a1"]},
            {"id": "a3", "name": "Analyse-Report schreiben", "files": ["analysis/"], "verify": "test -s analysis/report.md", "depends_on": ["a2"]},
            {"id": "a4", "name": "Review: Report auf Vollständigkeit prüfen", "files": ["analysis/"], "kind": "review", "verify": "test -s analysis/report.md", "depends_on": ["a3"], "review_profile": "unit-test"},
        ],
        "review_profile": "unit-test",
    },
    "fix": {
        "description": "Schneller Bug-Fix mit TDD: RED → GREEN",
        "tasks": [
            {"id": "f1", "name": "RED: Test schreiben der den Bug zeigt", "files": ["*_test.go", "*spec.ts", "*test.py", "*_test.py"],
             "verify": "bash -c 'if {{test_command}} 2>/dev/null; then echo \"❌ RED FAILED — Tests passes unexpectedly\"; exit 1; else echo \"✅ RED: Test failed as expected\"; exit 0; fi'", "depends_on": []},
            {"id": "f2", "name": "GREEN: Bug fixen bis Test grün", "files": ["src/"],
             "verify": "{{test_command}} || exit 1", "depends_on": ["f1"]},
        ],
        "review_profile": "unit-test",
    },
    "docs": {
        "description": "Dokumentation: Research → Outline → Write → Review",
        "tasks": [
            {"id": "dc1", "name": "Research: Quellen und Informationen sammeln (docs/sources.md)", "files": ["docs/sources.md"], "verify": "test -s docs/sources.md", "depends_on": []},
            {"id": "dc2", "name": "Outline: Struktur und Gliederung erstellen", "files": ["docs/"], "verify": "test -s docs/outline.md", "depends_on": ["dc1"]},
            {"id": "dc3", "name": "Write: Inhalt schreiben", "files": ["docs/"], "verify": "test -s docs/content.md -o -s README.md", "depends_on": ["dc2"]},
            {"id": "dc4", "name": "Review: Inhalt gegen Checkliste prüfen", "files": ["docs/"], "kind": "review", "verify": "test -s docs/content.md -o -s README.md", "depends_on": ["dc3"]},
        ],
        "review_profile": "none",
    },
    "infrastructure": {
        "description": "Infrastruktur: Plan → Umsetzung → Test → Apply",
        "tasks": [
            {"id": "i1", "name": "Plan: Änderungen dokumentieren (docs/changes.md)", "files": ["docs/changes.md"], "verify": "test -s docs/changes.md", "depends_on": []},
            {"id": "i2", "name": "Umsetzung: Konfiguration anpassen", "files": ["/etc/", "nginx/", "docker/", "*.yaml", "*.toml", "*.conf"], "verify": "test -n \"$(git status --porcelain)\"", "depends_on": ["i1"]},
            {"id": "i3", "name": "Test: Konfiguration prüfen + Dry-Run", "files": [], "verify": "{{test_command}}", "depends_on": ["i2"]},
            {"id": "i4", "name": "Apply + Health-Check", "files": [], "verify": "systemctl is-active --quiet {{service}} && curl -sf {{verify_url}}", "depends_on": ["i3"]},
        ],
        "review_profile": "api-route",
    },
    "go-setup": {
        "description": "Go-Entwicklung: Build → Test → Vet → Docs",
        "tasks": [
            {"id": "g1", "name": "Build: go build ./...", "files": ["*.go", "go.mod", "go.sum"], "verify": "{{build_command}}", "depends_on": []},
            {"id": "g2", "name": "Test: go test ./...", "files": ["*_test.go"], "verify": "{{test_command}}", "depends_on": ["g1"]},
            {"id": "g3", "name": "Vet: go vet ./...", "files": ["*.go"], "verify": "{{lint_command}}", "depends_on": ["g2"]},
        ],
        "review_profile": "unit-test",
    },
    "security": {
        "description": "Security-Audit: Scan → Findings → Fix → Re-Scan",
        "tasks": [
            {"id": "s1", "name": "Scan: Sicherheitslücken identifizieren (Rohdaten in security/raw.txt)", "files": ["security/"], "verify": "test -s security/raw.txt", "depends_on": []},
            {"id": "s2", "name": "Analyse: Findings priorisieren", "files": ["security/"], "verify": "test -s security/findings.md", "depends_on": ["s1"]},
            {"id": "s3", "name": "Fix: Schwachstellen beheben", "files": ["src/"], "verify": "test -n \"$(git status --porcelain)\"", "depends_on": ["s2"]},
            {"id": "s4", "name": "Re-Scan: Nachkontrolle", "files": ["security/"], "kind": "review", "verify": "test -s security/findings.md", "depends_on": ["s3"]},
        ],
        "review_profile": "security",
    },
    "multi": {
        "description": "Multi-Step Plan mit benutzerdefinierten Tasks. Tasks werden via params.tasks definiert.",
        "tasks": [],
        "review_profile": "unit-test",
        "_multi": True,
    },
    "free": {
        "description": "Freies Template ohne TDD-Zwang — direkt Tasks übergeben via tasks oder params.tasks.",
        "tasks": [],
        "review_profile": "none",
        "_multi": True,
    },
}


# ─── User Templates (YAML) ────────────────────────────────────────────────────

def _load_user_templates() -> dict[str, dict[str, Any]]:
    """Load user-defined templates from TEMPLATES_DIR/*.yaml using PyYAML."""
    templates = {}
    if not TEMPLATES_DIR.exists():
        return templates
    if yaml is None:
        logger.warning(
            "User-Templates uebersprungen: PyYAML ist nicht installiert "
            "(pip install PyYAML oder 'hermes plugins repair')"
        )
        return templates

    for yaml_file in sorted(TEMPLATES_DIR.glob("*.yaml")):
        try:
            content = yaml_file.read_text(encoding="utf-8")
            parsed = yaml.safe_load(content)
            if not parsed or not isinstance(parsed, dict):
                logger.warning("Template %s: could not be parsed", yaml_file.name)
                continue
            name = parsed.get("name", yaml_file.stem)
            # R17-B9: tasks muss eine Liste sein — dict/str liess expand_template
            # mit AttributeError ('...' object has no attribute 'insert') abstuerzen.
            # R18-C2: auch jedes Element muss ein Objekt sein — "kaputt" in tasks
            # crashte expand_template/p0-Insert mit AttributeError.
            tasks_raw = parsed.get("tasks", [])
            if not isinstance(tasks_raw, list):
                logger.warning(
                    "Template %s: tasks ist keine Liste — uebersprungen", yaml_file.name
                )
                continue
            if any(not isinstance(t, dict) for t in tasks_raw):
                logger.warning(
                    "Template %s: tasks enthaelt Nicht-Objekte — uebersprungen", yaml_file.name
                )
                continue
            templates[name] = {
                "description": parsed.get("description", f"User template: {name}"),
                "tasks": tasks_raw,
                "review_profile": parsed.get("review_profile", "none"),
                "repo_hint": parsed.get("repo_hint", ""),
                "_source": yaml_file.name,
            }
            logger.info("User-Template '%s' geladen aus %s", name, yaml_file.name)
        except Exception as e:
            logger.warning("Template %s: Fehler beim Laden: %s", yaml_file.name, e)

    return templates


def _parse_yaml_simple(content: str) -> Optional[dict]:
    """Parse YAML content via PyYAML (optional).

    Ohne PyYAML wird ``None`` zurueckgegeben; Aufrufer behandeln das als
    "nicht parsebar".
    """
    if yaml is None:
        logger.warning("_parse_yaml_simple: PyYAML nicht installiert")
        return None
    return yaml.safe_load(content)


# ─── Template Merging ─────────────────────────────────────────────────────────

def _get_all_templates() -> dict[str, dict[str, Any]]:
    """Merge built-in and user-defined templates. User templates override built-ins."""
    templates = dict(BUILTIN_TEMPLATES)
    user_templates = _load_user_templates()
    for name, tpl in user_templates.items():
        templates[name] = tpl
    return templates


def get_template_names() -> list[str]:
    """Return all available template names (built-in + user)."""
    return sorted(_get_all_templates().keys())


def get_template_detail(name: str) -> Optional[dict]:
    """Get details for a specific template (built-in or user)."""
    # R18-C8: unhashbare/falsche Typen (list/dict) nicht als Dict-Key verwenden.
    if not isinstance(name, str):
        return None
    templates = _get_all_templates()
    tpl = templates.get(name)
    if not tpl:
        return None
    return {
        "name": name,
        "description": tpl.get("description", ""),
        "task_count": len(tpl.get("tasks", [])),
        "review_profile": tpl.get("review_profile", "none"),
        "is_user": name in _load_user_templates(),
        "source": tpl.get("_source", "built-in"),
    }


# Template-Namen landen als Dateiname in TEMPLATES_DIR. Ohne Whitelist fuehrt
# "../../x" aus dem Verzeichnis heraus (Bughunt 2026-12-02, R13-01).
_SAFE_TEMPLATE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _template_name_error(name: str) -> str:
    return (
        f"Ungueltiger Template-Name {name!r}: erlaubt sind 1-64 Zeichen aus "
        f"A-Z a-z 0-9 . _ - (Beginn alphanumerisch, kein '..')."
    )


def _as_bool(value: Any, default: bool = False) -> bool:
    """Template-Parameter robust als Boolean lesen.

    Modelle senden ``"false"``/``"0"``/``"no"`` als String; Truthiness haette
    jeden Opt-out still ignoriert (Bughunt 2026-12-02, R13-15).
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "ja")
    return bool(value)


def save_user_template(name: str, tasks: list[dict],
                       description: str = "", review_profile: str = "none") -> dict:
    """Save a user-defined template to TEMPLATES_DIR/{name}.yaml.

    Args:
        name: Template name (alphanumeric + hyphens only).
        tasks: List of task dicts with id, name, files, verify, depends_on.
        description: Optional description.
        review_profile: Optional review profile.

    Returns:
        Dict with status and path.
    """
    if not isinstance(name, str):
        name = "" if name is None else str(name)
    if not _SAFE_TEMPLATE_NAME.match(name or "") or ".." in (name or ""):
        return {"status": "error", "message": _template_name_error(name)}
    if yaml is None:
        return {
            "status": "error",
            "message": "PyYAML ist nicht installiert — User-Templates koennen weder "
                       "geschrieben noch gelesen werden (pip install pyyaml).",
        }

    if not TEMPLATES_DIR.exists():
        assert_writable(TEMPLATES_DIR)
        TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

    # Typen validieren, BEVOR geschrieben wird: tasks als JSON-String wurde
    # zeichenweise iteriert und files="a.py" landete als 4 Phantom-Dateien,
    # waehrend der Save "saved" meldete (Bughunt R14, P2).
    if isinstance(tasks, str):
        try:
            tasks = json.loads(tasks)
        except json.JSONDecodeError:
            return {"status": "error", "message": "tasks muss eine Liste von Objekten sein."}
    if not isinstance(tasks, list) or not tasks:
        return {"status": "error", "message": "tasks muss eine nicht-leere Liste sein."}

    cleaned: list[dict] = []
    for idx, t in enumerate(tasks):
        if not isinstance(t, dict):
            return {"status": "error", "message": f"tasks[{idx}] ist kein Objekt."}
        files = t.get("files") or []
        if isinstance(files, str):
            files = [files]
        deps = t.get("depends_on") or []
        if isinstance(deps, str):
            deps = [deps]
        entry = {
            "id": str(t.get("id", "")),
            "name": str(t.get("name", "")),
            "files": [str(f) for f in files],
            "verify": str(t.get("verify", "")),
            "depends_on": [str(d) for d in deps],
        }
        # R17-B4: D3-Felder (acceptance seit 0.8.13, globs, kind, stage,
        # review_profile) nicht mehr still verwerfen.
        for key in ("acceptance", "globs"):
            val = t.get(key)
            if isinstance(val, str):
                val = [val]
            if isinstance(val, (list, tuple)):
                items = [str(v) for v in val if str(v).strip()]
                if items:
                    entry[key] = items
        for key in ("kind", "review_profile"):
            val = t.get(key)
            if isinstance(val, str) and val:
                entry[key] = val
        # R18-C3: stage-Opt-out auch als String ("false") auswerten — plan_create
        # akzeptiert das, ueber save_user_template ging die Absicht verloren.
        if "stage" in t and t.get("stage") is not None:
            raw_stage = t.get("stage")
            if isinstance(raw_stage, bool):
                entry["stage"] = raw_stage
            elif isinstance(raw_stage, str):
                low = raw_stage.strip().lower()
                if low in ("1", "true", "yes", "on", "ja"):
                    entry["stage"] = True
                elif low in ("0", "false", "no", "off", "nein"):
                    entry["stage"] = False
        cleaned.append(entry)

    # YAML ueber safe_dump statt f-Strings: ein ':' in description oder ein "'"
    # in verify machte die Datei unlesbar, waehrend der Save 'saved' meldete
    # (Bughunt 2026-12-02, R13-03).
    payload: dict[str, Any] = {"name": name}
    if description:
        payload["description"] = description
    payload["review_profile"] = review_profile
    payload["tasks"] = cleaned
    content = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)

    filepath = TEMPLATES_DIR / f"{name}.yaml"
    if filepath.resolve().parent != TEMPLATES_DIR.resolve():
        return {"status": "error", "message": _template_name_error(name)}
    assert_writable(filepath)
    filepath.write_text(content, encoding="utf-8")
    logger.info("User-Template '%s' gespeichert als %s", name, filepath)
    return {"status": "saved", "name": name, "path": str(filepath), "task_count": len(cleaned)}


def delete_user_template(name: str) -> dict:
    """Delete a user-defined template file.

    Args:
        name: Template name (must be a user template, not built-in).

    Returns:
        Dict with status.
    """
    if not isinstance(name, str):
        name = "" if name is None else str(name)
    if not _SAFE_TEMPLATE_NAME.match(name or "") or ".." in (name or ""):
        return {"status": "error", "message": _template_name_error(name)}
    if name in BUILTIN_TEMPLATES:
        return {"status": "error", "message": f"'{name}' is a built-in template and cannot be deleted."}
    filepath = TEMPLATES_DIR / f"{name}.yaml"
    if not filepath.exists():
        return {"status": "error", "message": f"User template '{name}' not found at {filepath}."}
    assert_writable(filepath)
    filepath.unlink()
    logger.info("User-Template '%s' gelöscht", name)
    return {"status": "deleted", "name": name}


# ─── Parameter Substitution ───────────────────────────────────────────────────

def _substitute_params(value: Any, params: dict[str, str]) -> Any:
    """Replace {{param}} placeholders in a value with params dict.

    Handles strings, lists (recursive), and nested dicts.
    Unknown placeholders are left as-is (silent skip).
    """
    if isinstance(value, str):
        for key, val in params.items():
            placeholder = "{{" + key + "}}"
            if placeholder in value:
                value = value.replace(placeholder, str(val))
        return value
    elif isinstance(value, list):
        return [_substitute_params(item, params) for item in value]
    elif isinstance(value, dict):
        return {k: _substitute_params(v, params) for k, v in value.items()}
    return value


# ─── Public API ───────────────────────────────────────────────────────────────

TEMPLATE_NAMES = ["deploy", "fix", "bugfix", "feature", "refactoring", "research", "analysis", "docs", "infrastructure", "go-setup", "security", "multi", "free"]


def expand_template(name: str, goal: str = "", params: Optional[dict] = None) -> dict:
    """Expand a named template into a tasks list, with optional parameter substitution.

    Args:
        name: Template name (deploy, bugfix, feature, refactoring, research, analysis, or user-defined).
        goal: Optional plan goal.
        params: Optional dict of {{param}} → value substitutions for template placeholders.

    Returns:
        Dict with 'tasks' list and optionally 'review_profile'.
        Returns {'error': '...'} if template not found.
    """
    templates = _get_all_templates()
    params = params or {}
    template = templates.get(name)
    if not template:
        available = sorted(templates.keys())
        return {"error": f"Template '{name}' not found. Available: {', '.join(available) if available else '(keine)'}"}

    # Deep-copy and substitute params
    result = {
        "tasks": copy.deepcopy(template["tasks"]),
        "review_profile": template.get("review_profile", "none"),
        "description": template.get("description", ""),
    }
    # R17-B9: defensive Absicherung — kaputte Templates nicht bis insert(0) tragen.
    if not isinstance(result.get("tasks"), list):
        return {"error": f"Template '{name}': tasks ist keine Liste"}
    # R18-C2: Nicht-Objekte in tasks (z.B. "kaputt") crashten p0-Insert/skip_refactor.
    if any(not isinstance(t, dict) for t in result["tasks"]):
        return {"error": f"Template '{name}': tasks enthaelt Nicht-Objekte"}

    # ─── Multi-Template: Tasks aus params.tasks übernehmen ────────────────
    # Das multi-Template erlaubt beliebig viele Tasks via params={"tasks": [...]}.
    # Jeder Task braucht id, name, files, verify, depends_on, review_profile.
    if template.get("_multi") and params and "tasks" in params:
        if isinstance(params["tasks"], list) and len(params["tasks"]) > 0:
            result["tasks"] = copy.deepcopy(params["tasks"])
            merged_params = dict(TEMPLATE_DEFAULTS.get(name, {}))
            if params:
                merged_params.update({k: v for k, v in params.items() if k != "tasks"})
            # Substitute placeholders in multi-tasks too
            if merged_params:
                for i, task in enumerate(result["tasks"]):
                    for field in ("id", "name", "verify", "files", "depends_on", "review_profile",
                          "acceptance", "globs", "kind"):
                        if field in task:
                            result["tasks"][i][field] = _substitute_params(task[field], merged_params)
            # Continue to p0 insertion below
        else:
            return {"error": "multi-Template erfordert params.tasks als Liste mit mindestens einem Task"}

    # ─── Auto p0: Peer-Review-Task vor alle anderen Tasks ────────────────
    # JEDER Plan aus einem Template bekommt einen p0-review Task als Task 0.
    # Der Review prueft den Plan gegen die 8-Punkte-Checkliste (depends_on,
    # verify, files, etc.) und wendet Korrekturen an.
    # Opt-out: p0_review=false (Template-Parameter bzw. plan_create-Argument).
    # Hinweis: der Direkt-Tasks-Zweig (ohne Template) erzeugt kein p0.
    # _as_bool: Modelle senden "false" als String — Truthiness haette den
    # Opt-out still ignoriert (Bughunt 2026-12-02, R13-15).
    if not _as_bool(params.get("p0_review"), default=True):
        if template.get("repo_hint"):
            result["repo_hint"] = template["repo_hint"]
    else:
        p0_task = {
            "id": "p0",
            "name": "Peer Review: Plan prüfen + Korrekturen einarbeiten",
            "files": [],
            # Bewusst KEIN verify: der Task produziert kein pruefbares Artefakt,
            # 'echo' waere ein Schein-Check (Bughunt 2026-11-22, P2/B-1).
            "kind": "review",
            "verify": "",
            "depends_on": [],
        }
        result["tasks"].insert(0, p0_task)
        # Adjust depends_on: erster Template-Task hängt von p0 ab
        if len(result["tasks"]) > 1 and result["tasks"][1].get("depends_on"):
            if p0_task["id"] not in result["tasks"][1]["depends_on"]:
                result["tasks"][1]["depends_on"] = [p0_task["id"]] + result["tasks"][1]["depends_on"]
        elif len(result["tasks"]) > 1:
            result["tasks"][1]["depends_on"] = [p0_task["id"]]
        if template.get("repo_hint"):
            result["repo_hint"] = template["repo_hint"]

    # ─── skip_refactor für bugfix ─────────────────────────────────────
    # Wenn params.skip_refactor=true, REFACTOR-Schritt überspringen
    # (ermöglicht 2-Task-Bugfix wie das frühere fix-Template)
    if name == "bugfix" and params and _as_bool(params.get("skip_refactor")):
        result["tasks"] = [t for t in result["tasks"] if t.get("id") != "b3"]
        # depends_on von b2 leeren (b2 war von b3 abhängig, jetzt ist b2 letzter
        # Task). p0 nur eintragen, wenn er wirklich im Plan ist — sonst blieb
        # eine Phantom-Dependency stehen und der Plan wurde blockiert (R13-15).
        p0_present = any(t.get("id") == "p0" for t in result["tasks"])
        for t in result["tasks"]:
            if t.get("id") == "b2":
                t["depends_on"] = ["p0"] if p0_present else []

    # ─── review_profile auf Tasks propagieren ──────────────────────────
    # Setze das template-eigene review_profile auf alle Tasks die keins haben.
    # p0 wird ausgeschlossen (ist Admin-Task, kein Code-Task).
    tpl_review = result.get("review_profile", "none")
    if tpl_review and tpl_review != "none":
        for i, task in enumerate(result["tasks"]):
            if task.get("id") == "p0":
                continue  # p0 ist Admin-Task, kein review nötig
            if not task.get("review_profile") or task["review_profile"] == "none":
                result["tasks"][i]["review_profile"] = tpl_review

    # Merge default params + auto-detect + user-provided params (user wins)
    merged_params = dict(TEMPLATE_DEFAULTS.get(name, {}))
    # Auto-detect project type (checked via CWD, wird durch params überschrieben)
    auto_defaults = _auto_detect_project_defaults()
    for k, v in auto_defaults.items():
        if k not in merged_params:
            merged_params[k] = v
    if params:
        merged_params.update(params)

    # Substitute {{param}} placeholders in task fields
    if merged_params:
        for i, task in enumerate(result["tasks"]):
            for field in ("id", "name", "verify", "files", "depends_on", "review_profile",
                          "acceptance", "globs", "kind"):
                if field in task:
                    result["tasks"][i][field] = _substitute_params(task[field], merged_params)

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# CRUD Handler Functions (moved from handlers_crud.py)
# ═══════════════════════════════════════════════════════════════════════════════


def plan_template_tool(args: dict, **kwargs) -> str:
    """Manage user-defined templates.

    Subcommands:
    - list: List all templates (built-in + user)
    - detail name=X: Show template details
    - save name=X tasks=Y: Save a user template
    - delete name=X: Delete a user template
    """
    cmd = args.get("action", "list")

    if cmd == "list":
        names = get_template_names()
        if not names:
            return fmt_ok({"templates": [], "message": "Keine Templates verfügbar."})
        details = []
        for n in names:
            d = get_template_detail(n)
            if d:
                details.append(d)
        return fmt_table(details, title="Verfügbare Templates")

    elif cmd == "detail":
        # R18-C8: name kann list/dict/int sein — nie als Dict-Key/match-Argument
        raw_name = args.get("name", "")
        name = raw_name if isinstance(raw_name, str) else (
            "" if raw_name is None else str(raw_name))
        if not name:
            return fmt_err("name is required for detail action")
        d = get_template_detail(name)
        if not d:
            return fmt_err(f"Template '{name}' not found.")
        return fmt_ok(d)

    elif cmd == "save":
        raw_name = args.get("name", "")
        name = raw_name if isinstance(raw_name, str) else (
            "" if raw_name is None else str(raw_name))
        tasks = args.get("tasks", [])
        if not name or not tasks:
            return fmt_err("name and tasks are required for save action")
        description = args.get("description", "")
        review_profile = args.get("review_profile", "none")
        result = save_user_template(name, tasks, description, review_profile)
        if result.get("status") == "saved":
            return fmt_ok(result)
        return fmt_err(result.get("message", "Save failed"))

    elif cmd == "delete":
        raw_name = args.get("name", "")
        name = raw_name if isinstance(raw_name, str) else (
            "" if raw_name is None else str(raw_name))
        if not name:
            return fmt_err("name is required for delete action")
        result = delete_user_template(name)
        if result.get("status") == "deleted":
            return fmt_ok(result)
        return fmt_err(result.get("message", "Delete failed"))

    return fmt_err(f"Unknown action '{cmd}'. Supported: list, detail, save, delete")
