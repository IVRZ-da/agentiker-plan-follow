"""Bug-Hunt R19 Welle 1 — Regressionstests fuer Stage-Sync/Gates/Guard-Hooks.

R19-C2: apply_update(by="sync") verwirft nur gates["verify"], spaetere Gates
    (review/release) blieben gruen -> advance setzte done ohne gueltiges verify.
    Jetzt: alle Gates ab 'verify' weg + Stufe auf 'verify' zurueck.
R19-C1: sync wischt stale/gate_fingerprint auch bei Datei-Staleness spaeterer
    Stufen -> advance(done) trotz geaenderter Dateien. Jetzt nur bei Stufe verify.
"""

from __future__ import annotations

import pytest
from plan_follow.plan_stage.state import StageError, advance, apply_update, create_state


def _state(stage: str = "review", grade: str = "M", stale: bool = False) -> dict:
    st = create_state(
        "t1", plan_id="p", grade=grade, goal="g", files=["a.py"], globs=[],
        verify="pytest alt", repo="/repo", status="active",
    )
    st["stage"] = stage
    st["gates"] = {
        "understand": {"status": "pass", "reason": "ok", "evidence": {}},
        "implement": {"status": "pass", "reason": "ok", "evidence": {}},
        "verify": {"status": "pass", "reason": "verify exit 0",
                   "evidence": {"cmd": "pytest alt"}},
        "review": {"status": "pass", "reason": "Verdict: pass", "evidence": {}},
    }
    st["gate_fingerprint"] = "fp-alt"
    st["stale"] = stale
    st["stale_reason"] = "Datei-Edit via patch nach dem verify-Gate" if stale else None
    return st


def test_r19_c2_sync_verwirft_alle_gates_ab_verify_und_rewindet():
    st = _state("review")
    res = apply_update(st, verify="pytest neu", by="sync")
    assert res["changed"] is True
    assert "verify aktualisiert" in res["applied"]
    assert st["verify"] == "pytest neu"
    assert set(st["gates"]) == {"understand", "implement"}
    assert st["stage"] == "verify"
    assert st["gate_fingerprint"] is None
    assert st["history"][-1]["by"] == "sync"


def test_r19_c2_advance_blockiert_nach_sync_ohne_neues_verify_gate():
    st = _state("review")
    apply_update(st, verify="pytest neu", by="sync")
    with pytest.raises(StageError):
        advance(st)
    assert st["status"] == "active"
    assert st["stage"] == "verify"


def test_r19_c1_sync_erhaelt_datei_staleness():
    st = _state("review", stale=True)
    apply_update(st, verify="pytest neu", by="sync")
    assert st["stale"] is True
    assert st["stale_reason"]
    assert st["stage"] == "verify"
    with pytest.raises(StageError):
        advance(st)


def test_r19_c2_grades_stages_bleiben_unberuehrt():
    # Grade S kennt kein review; verify-Gate faellt weg, implement bleibt.
    st = _state("verify", grade="S")
    st["stages"] = ["implement", "verify"]
    st["gates"] = {"implement": {"status": "pass", "reason": "ok", "evidence": {}},
                   "verify": {"status": "pass", "reason": "verify exit 0",
                              "evidence": {"cmd": "pytest alt"}}}
    apply_update(st, verify="pytest neu", by="sync")
    assert st["stage"] == "verify"
    assert set(st["gates"]) == {"implement"}
    assert st["stale"] is False
