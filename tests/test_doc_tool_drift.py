"""Doku-Drift-Waechter: README-Tool-Tabelle und SKILL-Description vs. Manifest.

Befund 2026-12-22: README listete 42 Tools (``stage`` fehlte — es steht nicht in
PLAN_TOOLS, sondern wird in register() separat registriert), SKILL-Description
sagte "39 Tools, 4 Hooks" und die Hooks-Sektion "## Hooks (3)" statt 6.
Dieser Test haelt die Doku an plugin.yaml (provides_tools/provides_hooks) und
die echte Template-Liste.
"""

from __future__ import annotations

import re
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


# Kein "generate_readme.py --check"-Test: der --check vergleicht auch die gezaehlte
# Testzahl im Badge/Kopf. Damit wuerde jede neue Testfunktion die Suite rot machen,
# bis jemand die README neu generiert. Die Tool-Tabelle (oben) ist der Vertrag, der
# driftet; die Testzahl wird beim Release (t6) ohnehin regeneriert.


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
