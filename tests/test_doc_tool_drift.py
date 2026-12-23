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


VERSION = (PLUGIN_DIR / "VERSION").read_text(encoding="utf-8").strip()


def test_readme_kopfzeile_und_badges_sind_aktuell():
    """Zeile 5 + Shields-Badges stehen ausserhalb des AUTO-Blocks und drifteten."""
    head = README.split("<!-- README_AUTO -->", 1)[0]
    m = re.search(
        r"^> (\d+) tools · (\d+) hooks · (\d+) templates · (\d+) tests · (\S+)$", head, re.MULTILINE
    )
    assert m, "Kopfzeile '> N tools · N hooks · N templates · N tests · VERSION' fehlt"
    from plan_follow.plan_templates import BUILTIN_TEMPLATES

    assert int(m.group(1)) == len(TOOLS)
    assert int(m.group(2)) == len(HOOKS)
    assert int(m.group(3)) == len(BUILTIN_TEMPLATES)
    auto_tests = re.search(r"\*\*Tests:\*\* (\d+) tests", README)
    assert auto_tests, "AUTO-Block ohne '**Tests:** N tests'"
    assert int(m.group(4)) == int(auto_tests.group(1))
    assert m.group(5) == VERSION
    assert f"version-{VERSION}-blue.svg" in head
    assert f"tests-{m.group(4)}%20tests-green.svg" in head


def _load_generate_readme():
    import importlib.machinery
    import importlib.util

    if not (Path.home() / ".hermes" / "scripts" / "generate_readme_base.py").exists():
        return None
    path = PLUGIN_DIR / "scripts" / "generate_readme.py"
    loader = importlib.machinery.SourceFileLoader("plan_follow_generate_readme", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_sync_header_aktualisiert_veralteten_kopf(tmp_path):
    mod = _load_generate_readme()
    if mod is None:
        return  # CI ohne lokale generate_readme_base
    (tmp_path / "README.md").write_text(
        "# X\n\n> 1 tools · 2 hooks · 3 templates · 99 tests · 0.0.1\n\n"
        "[![Version](https://img.shields.io/badge/version-0.0.1-blue.svg)]() "
        "[![Tests](https://img.shields.io/badge/tests-99%20tests-green.svg)]()\n\n"
        "<!-- README_AUTO -->\n<!-- END README_AUTO -->\n",
        encoding="utf-8",
    )
    gen = mod.PlanFollowReadmeGenerator(tmp_path)
    gen.get_tools = lambda: [{"name": f"t{i}"} for i in range(43)]
    gen.get_version = lambda: "9.9.9"
    gen.get_test_count = lambda: "1234 tests"
    gen._hook_count = lambda: 6
    gen._template_count = lambda: 13
    assert gen._sync_header() is True
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "> 43 tools · 6 hooks · 13 templates · 1234 tests · 9.9.9" in text
    assert "version-9.9.9-blue.svg" in text
    assert "tests-1234%20tests-green.svg" in text
    assert gen._sync_header() is False


def test_readme_mcp_abschnitt():
    """MCP-Server ist als optional/manuell dokumentiert (stdio/http, 127.0.0.1, keine Auth)."""
    assert "<!-- PLAN_FOLLOW_MCP -->" in README
    assert "## MCP-Server (optional, manuell)" in README
    assert "--transport stdio" in README
    assert "--transport http" in README
    assert "127.0.0.1" in README
    assert "Keine Authentifizierung" in README


def test_readme_auto_block_ist_vollstaendig():
    """AUTO-Block hat END-Marker; MCP-Abschnitt steht dahinter, nicht im Zitat."""
    assert README.count("<!-- README_AUTO -->") == 1
    assert README.count("<!-- END README_AUTO -->") == 1
    auto_start = README.index("<!-- README_AUTO -->")
    auto_end = README.index("<!-- END README_AUTO -->")
    mcp_start = README.index("\n<!-- PLAN_FOLLOW_MCP -->\n")
    assert mcp_start > auto_end
    block = README[auto_start:auto_end]
    assert "## Recent Changelog" in block
    version = (PLUGIN_DIR / "VERSION").read_text(encoding="utf-8").strip()
    assert f"## [{version}]" in block


def test_mcp_abschnitt_ignoriert_inline_zitat_im_changelog(tmp_path):
    """Der Changelog zitiert `<!-- PLAN_FOLLOW_MCP -->` — _ensure_mcp_section darf
    nur die eigenstaendige Marker-Zeile treffen (0.8.7 zerschnitt den AUTO-Block)."""
    mod = _load_generate_readme()
    if mod is None:
        return  # CI ohne lokale generate_readme_base
    gen = mod.PlanFollowReadmeGenerator(tmp_path)
    text = (
        "# X\n\n> 1 tools · 1 hooks · 1 templates · 1 tests · 0.0.1\n\n"
        "<!-- README_AUTO -->\n### Recent Changelog\n"
        "- Generator pflegt den Block ueber `<!-- PLAN_FOLLOW_MCP -->` Marker\n"
        "<!-- END README_AUTO -->\n\n"
        + gen.MCP_SECTION + "\n"
    )
    (tmp_path / "README.md").write_text(text, encoding="utf-8")
    assert gen._ensure_mcp_section() is False
    out = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "`<!-- PLAN_FOLLOW_MCP -->` Marker" in out
    assert out.rstrip("\n").endswith("<!-- END PLAN_FOLLOW_MCP -->")
    assert out.index("<!-- END README_AUTO -->") < out.index("\n<!-- PLAN_FOLLOW_MCP -->\n")


def test_readme_mcp_abschnitt_idempotent(tmp_path):
    mod = _load_generate_readme()
    if mod is None:
        return  # CI ohne lokale generate_readme_base
    gen = mod.PlanFollowReadmeGenerator(tmp_path)
    (tmp_path / "README.md").write_text(
        "> 1 tools · 1 hooks · 1 templates · 1 tests · 0.0.1\n\n"
        "<!-- README_AUTO -->\n<!-- END README_AUTO -->\n",
        encoding="utf-8",
    )
    assert gen._ensure_mcp_section() is True
    assert gen._ensure_mcp_section() is False
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "## MCP-Server (optional, manuell)" in text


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


def test_skill_frontmatter_version_gleich_kopf():
    """Frontmatter `version:` und Header `# Plan-Follow Skill vX` duerfen nicht auseinanderlaufen."""
    m = re.match(r"---\n(.*?)\n---\n", SKILL_MD, re.DOTALL)
    assert m, "SKILL.md ohne YAML-Frontmatter"
    fm = re.search(r"^version:\s*(\S+)\s*$", m.group(1), re.MULTILINE)
    h = re.search(r"^# Plan-Follow Skill v(\S+)\s*$", SKILL_MD, re.MULTILINE)
    assert fm and h, "Skill-Version (frontmatter/Header) fehlt"
    assert fm.group(1) == h.group(1), f"Frontmatter {fm.group(1)} vs Header {h.group(1)}"


def test_skill_nennt_die_echte_plugin_version():
    m = re.search(r"plan_follow plugin, v([0-9][0-9.]*)", SKILL_MD)
    assert m, "SKILL nennt keine Plugin-Version ('plan_follow plugin, vX')"
    assert m.group(1) == VERSION, f"SKILL sagt v{m.group(1)}, VERSION ist {VERSION}"


def test_skill_architektur_zahlen_stimmen():
    """Architektur-Referenz nennt PER_TOOL_SCHEMAS/Tool-Handler/Built-in korrekt."""
    from plan_follow.plan_templates import BUILTIN_TEMPLATES
    from plan_follow.tools.schemas import PER_TOOL_SCHEMAS

    arch = (PLUGIN_DIR / "skills" / "references" / "architecture.md").read_text(encoding="utf-8")
    erwartet = {
        "PER_TOOL_SCHEMAS": len(PER_TOOL_SCHEMAS),
        "Tool-Handler": len(PER_TOOL_SCHEMAS),
        "Built-in": len(BUILTIN_TEMPLATES),
    }
    for label, actual in erwartet.items():
        m = re.search(rf"(\d+) {label}", arch)
        assert m, f"architecture.md ohne '{label}'"
        assert int(m.group(1)) == actual, f"architecture.md sagt {m.group(1)} {label}, echt {actual}"


def test_skill_hooks_ueberschrift_und_abschnitte():
    m = re.search(r"^## Hooks \((\d+)\)", SKILL_MD, re.MULTILINE)
    assert m, "SKILL.md ohne '## Hooks (N)'"
    assert int(m.group(1)) == len(HOOKS), f"SKILL.md sagt {m.group(1)} Hooks, Manifest hat {len(HOOKS)}"
    sections = set(re.findall(r"^### ([a-z_]+) — ", SKILL_MD, re.MULTILINE))
    missing = HOOKS - sections
    assert not missing, f"SKILL.md ohne '### <hook> —'-Abschnitt fuer: {sorted(missing)}"
