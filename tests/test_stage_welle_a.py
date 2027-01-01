"""Welle A1 (2027-01-01): Auto-Advance Grade M default + op=gate(advance=true|false).

Grundlage: Analyse references/stage-analyse-2027-01.md (B1) — 891 von ~1378 gruenen Gates
folgte `op=advance` nach Median 3,5 s. Default-Auto-Advance jetzt fuer Grade S+M; Grade L
bleibt manuell; `.stage.json` `auto_advance` und `op=gate(advance=...)` steuern.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from plan_follow import plan_core
from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import STAGE_SCHEMA, stage_tool
from plan_follow.plan_tools import plan_create_tool


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(tmp_path / "plans"))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)
    yield


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    (root / "a.py").write_text("print('a')\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def call(**args):
    return json.loads(stage_tool(args))


def _task(repo, grade="M", stage="implement", verify="true"):
    state = create_state("t1", grade=grade, repo=str(repo), files=["a.py"], verify=verify)
    state["stage"] = stage
    save_state(state)
    (repo / "a.py").write_text("print('changed')\n", encoding="utf-8")


def _cfg(repo, payload):
    """`.stage.json` VOR create_state schreiben+committen (sonst Scope-Offender)."""
    (repo / ".stage.json").write_text(json.dumps(payload), encoding="utf-8")
    _git(repo, "add", ".stage.json")
    _git(repo, "commit", "-q", "-m", "stage config")


def test_m_verify_gate_auto_advanced_zu_review_und_done(repo):
    _task(repo, grade="M")
    first = call(op="gate", task_id="t1")
    assert first["status"] == "pass" and first["auto_advanced"] is True
    assert first["stage"] == "verify"

    second = call(op="gate", task_id="t1")
    assert second["status"] == "pass" and second["auto_advanced"] is True
    assert second["stage"] == "review"  # M hat nach verify noch die Review-Stufe

    (task_dir(load_state(None, "t1")) / "REVIEW.md").write_text(
        "## Verdict: pass\n\nSelbstcheck: Tests gruen, keine Findings\n", encoding="utf-8"
    )
    done = call(op="gate", task_id="t1")
    assert done["status"] == "pass" and done["auto_advanced"] is True
    assert done["task_status"] == "done"
    assert done["next"] == "auto-advanced — Task done"
    assert load_state(None, "t1")["status"] == "done"


def test_m_rotes_gate_advanced_nicht(repo):
    _task(repo, grade="M", stage="verify", verify="false")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "fail"
    assert out["auto_advanced"] is False
    assert out["stage"] == "verify"
    assert load_state(None, "t1")["status"] == "active"


def test_l_bleibt_manuell_default(repo):
    _task(repo, grade="L")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "pass" and out["auto_advanced"] is False
    assert out["stage"] == "implement"


def test_l_advance_true_erzwingt_auto(repo):
    _task(repo, grade="L")
    out = call(op="gate", task_id="t1", advance=True)
    assert out["status"] == "pass" and out["auto_advanced"] is True
    assert out["stage"] == "verify"


def test_advance_string_wird_verstanden(repo):
    _task(repo, grade="L")
    out = call(op="gate", task_id="t1", advance="true")
    assert out["auto_advanced"] is True and out["stage"] == "verify"

    _task(repo, grade="M", stage="implement")
    out2 = call(op="gate", task_id="t1", advance="false")
    assert out2["auto_advanced"] is False and out2["stage"] == "implement"


def test_config_auto_advance_s_nur_grade_s(repo):
    _cfg(repo, {"auto_advance": "S"})
    _task(repo, grade="M")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "pass" and out["auto_advanced"] is False
    assert out["stage"] == "implement"


def test_config_auto_advance_false_schaltet_aus(repo):
    _cfg(repo, {"auto_advance": False})
    _task(repo, grade="M")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "pass" and out["auto_advanced"] is False
    assert out["stage"] == "implement"


def test_config_auto_advance_true_alle_grade(repo):
    _cfg(repo, {"auto_advance": True})
    _task(repo, grade="L")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "pass" and out["auto_advanced"] is True
    assert out["stage"] == "verify"


def test_config_auto_advance_ungueltig_faellt_auf_default(repo):
    from plan_follow.plan_stage.gates import _normalize_auto_advance, load_config

    assert _normalize_auto_advance("quatsch") == "SM"
    assert _normalize_auto_advance("ms") == "SM"
    assert _normalize_auto_advance("all") == "SML"
    assert _normalize_auto_advance("none") == ""
    assert _normalize_auto_advance(12) == "SM"
    _cfg(repo, {"auto_advance": "quatsch"})
    assert load_config(str(repo))["auto_advance"] == "SM"


def test_schema_hat_advance_flag():
    props = STAGE_SCHEMA["parameters"]["properties"]
    assert props["advance"]["type"] == "boolean"
    assert "auto_advance" in props["advance"]["description"]
    assert "S+M" in STAGE_SCHEMA["description"] or "S+M" in json.dumps(STAGE_SCHEMA)


# ── Welle A2 (2027-01-01): Scope-Fail-Payload + Opt-out-Auskunft + Fehlertexte ──


def test_scope_fail_liefert_fertigen_update_aufruf(repo):
    _task(repo, grade="M", stage="implement")
    (repo / "b.py").write_text("print('neu')\n", encoding="utf-8")
    out = call(op="gate", task_id="t1")
    assert out["status"] == "fail"
    assert "b.py" in out["reason"]
    sug = out["suggested"]
    assert sug["op"] == "update" and sug["task_id"] == "t1"
    assert "a.py" in sug["files"] and "b.py" in sug["files"]
    assert "stage(op=update" in out["next"] and "b.py" in out["next"]


def test_scope_fail_ohne_offender_hat_kein_suggested(repo):
    _task(repo, grade="M", stage="implement", verify="true")
    (repo / "a.py").write_text("print('zurueck')\n", encoding="utf-8")
    _git(repo, "checkout", "--", "a.py")  # keine Aenderung mehr im Repo
    out = call(op="gate", task_id="t1")
    assert out["status"] == "fail" and out["suggested"] is None
    assert "keine Aenderung" in out["reason"]


@pytest.fixture
def temp_plans(tmp_path, monkeypatch):
    test_plans = tmp_path / "plans_optout"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(test_plans))
    plan_core._reset_cache()
    yield test_plans


def test_optout_task_antwortet_ok_true_statt_fehler(temp_plans, repo):
    created = json.loads(plan_create_tool({
        "goal": "Doku-Plan", "plan_id": "p-docs",
        "tasks": [{"id": "d1", "name": "Doku", "kind": "docs", "files": ["a.py"]}],
        "repo": str(repo),
    }))
    assert created["status"] in ("created", "warning"), created
    out = call(op="gate", plan_id="p-docs", task_id="d1")
    assert out["ok"] is True and out["opted_out"] is True
    assert out["status"] == "no_stage" and out["stage"] is None
    assert "kein Stage-Gate" in out["message"] and "kind=docs" in out["message"]
    cur = call(op="current", plan_id="p-docs", task_id="d1")
    assert cur["ok"] is True and cur["opted_out"] is True


def test_optout_stage_false_antwortet_ok_true(temp_plans, repo):
    created = json.loads(plan_create_tool({
        "goal": "Manuell-Plan", "plan_id": "p-manual",
        "tasks": [{"id": "m1", "name": "Fix", "kind": "fix", "stage": False, "files": ["a.py"]}],
        "repo": str(repo),
    }))
    assert created["status"] in ("created", "warning"), created
    out = call(op="gate", plan_id="p-manual", task_id="m1")
    assert out["ok"] is True and out["opted_out"] is True
    assert "stage=false" in out["message"]


def test_code_task_ohne_state_bleibt_fehler(temp_plans, repo):
    # Gegenprobe: ein Code-Task ohne State (z.B. State geloescht) muss weiter Fehler liefern
    created = json.loads(plan_create_tool({
        "goal": "Code-Plan", "plan_id": "p-code",
        "tasks": [{"id": "c1", "name": "Fix", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"}],
        "repo": str(repo),
    }))
    assert created["status"] in ("created", "warning"), created
    from plan_follow import plan_stage_bridge as bridge

    state_file = bridge.stage_state_path("p-code", "c1")
    state_file.unlink()
    out = call(op="gate", plan_id="p-code", task_id="c1")
    assert out["ok"] is False and "Kein Stage-State" in out["error"]


def test_back_ohne_reason_nennt_beispiel(repo):
    _task(repo, grade="M", stage="implement")
    out = call(op="back", task_id="t1")
    assert out["ok"] is False and "reason" in out["error"]
    assert "stage(op=back" in out["error"]


def test_abort_ohne_reason_nennt_beispiel():
    call(op="start", task_id="t1", grade="S")
    out = call(op="abort", task_id="t1")
    assert out["ok"] is False and "reason" in out["error"]
    assert "stage(op=abort" in out["error"]


def test_restart_auf_aktivem_task_nennt_wege():
    call(op="start", task_id="t1", grade="S")
    out = call(op="restart", task_id="t1")
    assert out["ok"] is False and "aktiv" in out["error"]
    assert "op=abort" in out["error"]


def test_start_auf_existierendem_state_nennt_restart():
    call(op="start", task_id="t1", grade="S")
    out = call(op="start", task_id="t1", grade="S")
    assert out["ok"] is False and "existiert bereits" in out["error"]
    assert "op=restart" in out["error"]


# ── Welle A3 (2027-01-01): Kompakt-Vertraege (status, review) ────────────────


def test_review_default_kompakt_mit_prompt_pfad(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true",
         goal="Kompakt")
    (repo / "a.py").write_text("print('neu')\n", encoding="utf-8")
    out = call(op="review", task_id="t1")
    assert out["ok"] and "delegate_block" not in out
    assert "hint" in out and "context_file" in out["hint"]
    args = out["delegate_args"]
    assert args["context_file"] == out["prompt"]
    assert "Kompakt" in args["goal"] and "output_schema" in args
    prompt = Path(out["prompt"])
    assert prompt.exists() and "print('neu')" in prompt.read_text(encoding="utf-8")
    assert out["nonce"] in prompt.read_text(encoding="utf-8")


def test_review_verbose_liefert_delegate_block(repo):
    call(op="start", task_id="t1", grade="S", repo=str(repo), files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('neu')\n", encoding="utf-8")
    out = call(op="review", task_id="t1", verbose=True)
    assert out["delegate_block"].startswith("tool_call(")
    assert "hint" not in out


def test_status_default_deckelt_auf_25():
    for idx in range(27):
        call(op="start", task_id=f"t{idx}", grade="S")
    out = call(op="status")
    assert out["count"] == 27 and out["shown"] == 25 and out["truncated"] is True
    full = call(op="status", verbose=True)
    assert full["count"] == 27 and full["shown"] == 27 and full["truncated"] is False


def test_schema_hat_verbose_flag():
    props = STAGE_SCHEMA["parameters"]["properties"]
    assert props["verbose"]["type"] == "boolean"
