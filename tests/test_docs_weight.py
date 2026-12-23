"""Doku-Gewicht (0.6.13): Skill-Kern <= 20 KB, Archiv, Links, Schema-Budget."""

from __future__ import annotations

import json
import re
from pathlib import Path

from plan_follow.tools.schemas import PER_TOOL_SCHEMAS

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "SKILL.md"
SKILL_REF = ROOT / "skills" / "references"
ARCHIVE = ROOT / "docs" / "archive"

ARCHIVIERT = [
    "bughunt-2026-11-22.md",
    "bughunt-2026-11-22-gates.md",
    "bughunt-2026-11-22-hooks.md",
    "bughunt-2026-11-22-kern.md",
    "bughunt-2026-11-22-state.md",
    "bughunt-2026-12-02.md",
    "bughunt-2026-12-02-report.md",
    "bughunt-2026-12-13-bestand.md",
]

AUSGELAGERT = [
    "ops-infra-plaene-ohne-code.md",
    "review-workflow.md",
    "peer-review.md",
    "plan_stage.md",
    "architecture.md",
]


def test_skill_kern_unter_20_kb():
    assert SKILL.stat().st_size <= 20 * 1024, SKILL.stat().st_size


def test_skill_verweist_auf_ausgelagerte_referenzen():
    text = SKILL.read_text(encoding="utf-8")
    for name in AUSGELAGERT:
        assert f"references/{name}" in text, name
        datei = SKILL_REF / name
        assert datei.is_file() and datei.stat().st_size > 500, name


def test_skill_links_existieren():
    text = SKILL.read_text(encoding="utf-8")
    for name in sorted(set(re.findall(r"references/[A-Za-z0-9_.\-]+\.md", text))):
        assert (ROOT / name).is_file() or (SKILL_REF / Path(name).name).is_file(), name


def test_archiv_enthaelt_die_acht_reports():
    for name in ARCHIVIERT:
        assert (ARCHIVE / name).is_file(), name
        assert not (ROOT / "references" / name).exists(), f"noch in references/: {name}"


def test_neuester_report_bleibt_in_references():
    assert (ROOT / "references" / "bughunt-2026-12-13-report.md").is_file()


def test_archiv_readme_listet_alle_reports():
    readme = (ARCHIVE / "README.md").read_text(encoding="utf-8")
    for datei in sorted(ARCHIVE.glob("*.md")):
        if datei.name == "README.md":
            continue
        assert datei.name in readme, datei.name


def test_keine_toten_doku_links():
    muster = re.compile(r"(?:references|docs/archive)/[A-Za-z0-9_.\-]+\.md")
    for datei in [ROOT / "CHANGELOG.md", *ROOT.glob("docs/**/*.md"), *ROOT.glob("references/*.md")]:
        for treffer in muster.findall(datei.read_text(encoding="utf-8")):
            ziel = ROOT / treffer
            # Skill-Referenzen leben unter skills/references/ (seit 0.8.11);
            # docs/-Links muessen aber zwingend im Root-Doku-Pfad existieren.
            ok = ziel.is_file() or (
                not treffer.startswith("docs/") and (SKILL_REF / Path(treffer).name).is_file()
            )
            assert ok, f"{datei.name}: toter Link {treffer}"


def test_plan_roadmap_schema_budget():
    groesse = len(json.dumps(PER_TOOL_SCHEMAS["plan_roadmap"], ensure_ascii=False))
    assert groesse <= 2500, groesse


def test_skill_frontmatter_name():
    assert SKILL.read_text(encoding="utf-8").splitlines()[1].strip() == "name: plan-follow"
