"""Doku-Test (p1, 0.6.14): docs/STAGE_BRIDGE.md beschreibt den 0.6.12-Adapter-Stand.

Der Adapter-Umbau (plan_stage_bridge 955 -> 316 Zeilen, Logik in
plan_stage/{state,gates,tool}.py) hat die Doku an mehreren Stellen veralten
lassen. Diese Tests verankern die neuen Aussagen und schliessen die alten aus.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "STAGE_BRIDGE.md"
BRIDGE = ROOT / "plan_stage_bridge.py"
REFERENZ = ROOT / "skills" / "references" / "plan_stage.md"


def _doc() -> str:
    return DOC.read_text(encoding="utf-8")


def test_doku_beschreibt_den_duennen_adapter():
    text = _doc()
    assert "duenner Kompatibilitaets-Adapter" in text
    for teil in ("plan_stage/state.py", "plan_stage/gates.py", "plan_stage/tool.py"):
        assert teil in text, f"STAGE_BRIDGE.md nennt {teil} nicht"


def test_doku_nennt_die_charakterisierungstests():
    assert "tests/test_bridge_characterization.py" in _doc()


def test_zeilenangabe_stimmt_mit_der_bridge_ueberein():
    ist = len(BRIDGE.read_text(encoding="utf-8").splitlines())
    angaben = [int(n) for n in re.findall(r"\((\d+) Zeilen\)", _doc())]
    assert angaben, "keine Zeilenangabe in STAGE_BRIDGE.md"
    assert all(n == ist for n in angaben), f"STAGE_BRIDGE.md nennt {angaben}, Datei hat {ist} Zeilen"


def test_keine_veralteten_aussagen():
    text = _doc()
    for alt in (
        "teilt sich seit 0.6.5 Konstanten",
        "bleibt als Kompatibilitaetsschicht fuer",
        "setzt danach `status`/`base_head`",
        "importiert `GRADE_STAGES/GRADES/STATUSES/",
    ):
        assert alt not in text, f"veraltete Aussage noch drin: {alt!r}"


def test_api_tabelle_nennt_nur_echte_bridge_attribute():
    from plan_follow import plan_stage_bridge as bridge

    text = _doc()
    abschnitt = text.split("## API (plan_stage_bridge)", 1)[1].split("\n## ", 1)[0]
    namen = set()
    for zeile in abschnitt.splitlines():
        treffer = re.match(r"\|\s*`([A-Za-z_][A-Za-z0-9_]*)", zeile)
        if treffer:
            namen.add(treffer.group(1))
    assert len(namen) >= 10, f"API-Tabelle nicht geparst ({sorted(namen)})"
    fehlend = sorted(name for name in namen if not hasattr(bridge, name))
    assert not fehlend, f"API-Tabelle nennt unbekannte Bridge-Namen: {fehlend}"


def test_bridge_ist_duenn_und_delegiert_an_plan_stage():
    src = BRIDGE.read_text(encoding="utf-8")
    for import_zeile in (
        "from .plan_stage.state import",
        "from .plan_stage.gates import",
        "from .plan_stage.tool import",
    ):
        assert import_zeile in src, f"Bridge importiert nicht aus plan_stage: {import_zeile}"
    for eigen in ("def is_code_task(", "def grade_for_task(", "def resolve_repo(", "def stage_summary("):
        assert eigen not in src, f"Logik wieder in der Bridge dupliziert: {eigen}"


def test_referenz_beschreibt_die_bridge_nicht_mehr_veraltet():
    text = REFERENZ.read_text(encoding="utf-8")
    assert "plan_stage_bridge.py" in text
    assert "duenner Adapter" in text
    assert "nutzt Konstanten/Pfade/Lock/`create_state`" not in text
