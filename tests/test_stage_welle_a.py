"""Welle A1 (2027-01-01): Auto-Advance Grade M default + op=gate(advance=true|false).

Grundlage: Analyse references/stage-analyse-2027-01.md (B1) — 891 von ~1378 gruenen Gates
folgte `op=advance` nach Median 3,5 s. Default-Auto-Advance jetzt fuer Grade S+M; Grade L
bleibt manuell; `.stage.json` `auto_advance` und `op=gate(advance=...)` steuern.
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import create_state, load_state, save_state
from plan_follow.plan_stage.tool import STAGE_SCHEMA, stage_tool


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

    (task_dir(load_state(None, "t1")) / "REVIEW.md").write_text("## Verdict: pass\n", encoding="utf-8")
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
