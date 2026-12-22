"""Doku-Drift-Waechter: README-Tool-Tabelle und SKILL-Description vs. Manifest.

Befund 2026-12-22: README listete 42 Tools (``stage`` fehlte — es steht nicht in
PLAN_TOOLS, sondern wird in register() separat registriert), SKILL-Description
sagte "39 Tools, 4 Hooks" und die Hooks-Sektion "## Hooks (3)" statt 6.
Dieser Test haelt die Doku an plugin.yaml (provides_tools/provides_hooks) und
die echte Template-Liste.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import yaml

PLUGIN_DIR = Path(__file__).resolve().parent.parent
README = (PLUGIN_DIR / "README.md").read_text(encoding="utf-8")
SKILL_MD = (PLUGIN_DIR / "skills" / "SKILL.md").read_text(encoding="utf-8")
MANIFEST = yaml.safe_load((PLUGIN_DIR / "plugin.yaml").read_text(encoding="utf-8")) or {}
TOOLS = set(MANIFEST.get("provides_tools") or [])
HOOKS = set(MANIFEST.get("provides_hooks") or [])


def _readme_tool_rows() -> set[str]:
    """Tool-Namen aus den Kategorie-Tabellen der README (Profile-Tabelle zaehlt nicht)."""
    rows: set[str] = set()
    for _count, block in re.findall(
        r"^### .*?\((\d+) Tools\)\n(.*?)(?=^### |\Z)", README, re.MULTILINE | re.DOTALL
    ):
        rows.update(re.findall(r"^\| `([a-z0-9_]+)` \|", block, re.MULTILINE))
    return rows


def test_readme_tool_tabelle_ist_manifest():
    rows = _readme_tool_rows()
    assert rows == TOOLS, (
        f"README fehlt: {sorted(TOOLS - rows)}, README extra: {sorted(rows - TOOLS)}"
    )


def test_readme_kopf_nennt_die_richtige_toolzahl():
    m = re.search(r"\*\*Tools \((\d+)\):\*\*", README)
    assert m, "README-Kopfzeile '**Tools (N):**' fehlt"
    assert int(m.group(1)) == len(TOOLS), f"README sagt {m.group(1)}, Manifest hat {len(TOOLS)}"


def test_readme_ist_nicht_stale():
    base = Path.home() / ".hermes" / "scripts" / "generate_readme_base.py"
    if not base.exists():
        return  # CI/GitHub ohne lokale Generator-Basis
    proc = subprocess.run(
        [sys.executable, str(PLUGIN_DIR / "scripts" / "generate_readme.py"), "--check"],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, (
        "README ist stale — scripts/generate_readme.py laufen lassen:\n"
        + (proc.stdout + proc.stderr)[-800:]
    )


def test_skill_description_zahlen_stimmen():
    m = re.search(r"(\d+) Tools, (\d+) Hooks, (\d+) Templates", SKILL_MD)
    assert m, "SKILL-Description ohne 'N Tools, N Hooks, N Templates'"
    from plan_follow.plan_templates import BUILTIN_TEMPLATES

    assert int(m.group(1)) == len(TOOLS), f"SKILL-Description sagt {m.group(1)} Tools"
    assert int(m.group(2)) == len(HOOKS), f"SKILL-Description sagt {m.group(2)} Hooks"
    assert int(m.group(3)) == len(BUILTIN_TEMPLATES), (
        f"SKILL-Description sagt {m.group(3)} Templates, echt: {len(BUILTIN_TEMPLATES)}"
    )


def test_skill_hooks_ueberschrift_und_abschnitte():
    m = re.search(r"^## Hooks \((\d+)\)", SKILL_MD, re.MULTILINE)
    assert m, "SKILL.md ohne '## Hooks (N)'"
    assert int(m.group(1)) == len(HOOKS), f"SKILL.md sagt {m.group(1)} Hooks, Manifest hat {len(HOOKS)}"
    sections = set(re.findall(r"^### ([a-z_]+) — ", SKILL_MD, re.MULTILINE))
    missing = HOOKS - sections
    assert not missing, f"SKILL.md ohne '### <hook> —'-Abschnitt fuer: {sorted(missing)}"
