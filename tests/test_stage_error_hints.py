"""Stage-Fehlertexte mit Korrektur-Aufruf (Task stage_errors, 0.8.23)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))


def test_enrich_kein_state_ueber_stage_tool():
    from plan_follow.plan_stage.tool import stage_tool

    out = json.loads(stage_tool({"op": "current", "task_id": "gibt-es-nicht", "plan_id": "plan-x"}))
    assert out["ok"] is False
    err = out["error"]
    assert "Kein Stage-State" in err
    assert "Hinweis:" in err
    assert "plan_update" in err
    assert "stage(op=start" in err
    assert "task_id=gibt-es-nicht" in err


def test_enrich_known_errors():
    from plan_follow.plan_stage.tool import _enrich_stage_error

    work = {"task_id": "t1", "plan_id": "p1"}
    stale = _enrich_stage_error("Evidence ist stale (Dateien geaendert) — Gate neu laufen lassen", work)
    assert "stage(op=gate" in stale and "task_id=t1" in stale

    restart = _enrich_stage_error("Task ist noch aktiv — kein restart (erst abort oder abschliessen)", work)
    assert "stage(op=abort" in restart and "stage(op=restart" in restart

    exists = _enrich_stage_error("State existiert bereits fuer 't1' — stage op=status/abort", work)
    assert "stage(op=status" in exists

    reason = _enrich_stage_error("reason fehlt fuer back", work)
    assert "stage(op=back" in reason

    upd = _enrich_stage_error("op=update: mindestens eines von files/globs/verify/goal/grade/opt_out", work)
    assert "stage(op=update" in upd

    unbekannt = _enrich_stage_error("irgendein anderer Fehler", work)
    assert unbekannt == "irgendein anderer Fehler"


def test_enrich_idempotent():
    from plan_follow.plan_stage.tool import _enrich_stage_error

    work = {"task_id": "t1"}
    once = _enrich_stage_error("reason fehlt fuer back", work)
    twice = _enrich_stage_error(once, work)
    assert once == twice


def test_stage_block_reason_rotes_gate_nennt_back():
    from plan_follow.plan_stage.tool import stage_block_reason

    state = {
        "task_id": "t1",
        "plan_id": "p1",
        "grade": "M",
        "stages": ["understand", "implement", "verify", "review"],
        "stage": "implement",
        "status": "active",
        "stale": False,
        "gates": {"implement": {"status": "fail", "reason": "x"}},
    }
    text = stage_block_reason(state)
    assert text is not None
    assert "stage(op=back" in text


def test_gate_fail_next_nennt_back(tmp_path, monkeypatch):
    from plan_follow.plan_stage.tool import stage_tool

    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path))
    started = json.loads(
        stage_tool(
            {
                "op": "start",
                "task_id": "t1",
                "grade": "S",
                "files": ["a.py"],
                "verify": "true",
                "repo": str(tmp_path),
            }
        )
    )
    assert started.get("ok") is True, started
    out = json.loads(stage_tool({"op": "gate", "task_id": "t1"}))
    assert out.get("ok") is True, out
    if out.get("status") == "fail":
        assert "back" in str(out.get("next", ""))
