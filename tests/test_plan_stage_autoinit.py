"""Tests fuer die Stage-Auto-Init in plan_create/plan_update (p1b, docs/STAGE_BRIDGE.md)."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_tools import plan_create_tool, plan_update_tool


def _parse(output: str) -> dict:
    """Tool-Output als dict (conftest::patch_fmt macht alle fmt_*-Aufrufe zu JSON)."""
    text = output.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


@pytest.fixture
def temp_plans(monkeypatch, tmp_path):
    """Eigenes Plans-Verzeichnis pro Test (zusaetzlich zur conftest-Isolation)."""
    test_plans = tmp_path / "plans_autoinit"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    plan_core._reset_cache()
    yield test_plans


@pytest.fixture
def stage_dir(tmp_path, monkeypatch):
    """Eigenes Stage-Datenverzeichnis pro Test."""
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


TASKS = [
    {"id": "T1", "name": "Code-Fix", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"},
    {"id": "T2", "name": "Doku", "kind": "docs", "files": ["docs/x.md"], "verify": "test -f docs/x.md"},
    {"id": "T3", "name": "Bugfix", "kind": "bugfix", "files": ["b.py"], "verify": "test -f b.py"},
]


def _create(plan_id: str, tasks: list, **extra):
    args = {
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": tasks,
        "repo": str(plan_core.PLANS_DIR),
    }
    args.update(extra)
    return _parse(plan_create_tool(args))


# ─── plan_create ─────────────────────────────────────────────────────────────

def test_plan_create_legt_states_nur_fuer_code_tasks_an(temp_plans, stage_dir):
    result = _create("p-auto", TASKS)
    assert result["status"] in ("created", "warning"), result

    t1 = bridge.read_stage_state("p-auto", "T1")
    assert t1 is not None
    assert t1["grade"] == "M"
    assert t1["plan_id"] == "p-auto"
    assert t1["task_id"] == "T1"
    assert t1["goal"] == "Code-Fix"
    assert t1["files"] == ["a.py"]
    assert t1["verify"] == "test -f a.py"
    assert (stage_dir / "p-auto" / "T1" / "state.json").exists()

    assert bridge.read_stage_state("p-auto", "T3") is not None
    # docs ist per Konvention aus (kind in OFF_KINDS)
    assert bridge.read_stage_state("p-auto", "T2") is None
    assert not (stage_dir / "p-auto" / "T2").exists()


def test_plan_create_leitet_repo_aus_absoluten_files_ab(temp_plans, stage_dir, tmp_path):
    repo = tmp_path / "realrepo"
    (repo / ".git").mkdir(parents=True)
    task = {
        "id": "T1", "name": "Fix", "kind": "fix",
        "files": [str(repo / "x.py")], "verify": "pytest -q",
    }
    result = _create("p-infer", [task], repo="")
    assert result["status"] in ("created", "warning"), result
    state = bridge.read_stage_state("p-infer", "T1")
    assert state is not None
    assert state["repo"] == str(repo.resolve())
    assert state["files"] == ["x.py"]


def test_plan_create_ohne_aufloesbares_repo_kein_state(temp_plans, stage_dir):
    task = {"id": "T9", "name": "Fix", "kind": "fix", "files": ["x.py"], "verify": "pytest -q"}
    result = _create("p-norepo", [task], repo="")
    assert result["status"] in ("created", "warning"), result
    assert bridge.read_stage_state("p-norepo", "T9") is None


def test_plan_create_erster_task_active_folgetask_pending(temp_plans, stage_dir):
    tasks = [
        {"id": "T1", "name": "Fix 1", "kind": "fix", "files": ["a.py"], "verify": "test -f a.py"},
        {"id": "T2", "name": "Fix 2", "kind": "fix", "files": ["b.py"], "verify": "test -f b.py"},
    ]
    result = _create("p-life", tasks)
    assert result["status"] in ("created", "warning"), result
    s1 = bridge.read_stage_state("p-life", "T1")
    s2 = bridge.read_stage_state("p-life", "T2")
    assert s1["status"] == "active"
    assert s2 is not None and s2["status"] == "pending" and s2.get("base_head") is None


def test_plan_create_grade_nach_task(temp_plans, stage_dir):
    tasks = [
        {"id": "L1", "name": "Release", "kind": "release", "verify": "test -f a.py"},
        {"id": "M1", "name": "Feature", "kind": "feature", "verify": "test -f a.py"},
        {"id": "S1", "name": "Sonstiges", "verify": "test -f a.py"},
    ]
    result = _create("p-grade", tasks)
    assert result["status"] in ("created", "warning"), result
    assert bridge.read_stage_state("p-grade", "L1")["grade"] == "L"
    assert bridge.read_stage_state("p-grade", "M1")["grade"] == "M"
    assert bridge.read_stage_state("p-grade", "S1")["grade"] == "S"


def test_plan_create_stage_false_persistiert_und_stage_aus(temp_plans, stage_dir):
    tasks = [
        {"id": "S1", "name": "Ohne Stage", "kind": "fix", "stage": False, "verify": "test -f a.py"},
        {"id": "S2", "name": "Mit Stage", "kind": "fix", "verify": "test -f a.py"},
    ]
    result = _create("p-off", tasks)
    assert result["status"] in ("created", "warning"), result

    plan = plan_core._load_plan("p-off")
    assert plan["tasks"]["S1"]["stage"] is False
    assert "stage" not in plan["tasks"]["S2"]

    assert bridge.read_stage_state("p-off", "S1") is None
    assert bridge.read_stage_state("p-off", "S2") is not None


def test_plan_create_unbekannter_kind_ohne_verify_bleibt_aus(temp_plans, stage_dir):
    tasks = [
        {"id": "U1", "name": "Ohne verify", "kind": "chore"},
        {"id": "U2", "name": "Mit verify", "verify": "test -f a.py"},
    ]
    result = _create("p-unknown", tasks)
    assert result["status"] in ("created", "warning"), result
    assert bridge.read_stage_state("p-unknown", "U1") is None
    u2 = bridge.read_stage_state("p-unknown", "U2")
    assert u2 is not None
    assert u2["grade"] == "S"


def test_plan_create_bridge_fehler_blockiert_nicht_und_wird_gewarnt(temp_plans, stage_dir):
    # Task-ID mit '/' verletzt die ID-Regel der Bruecke -> Warnung, Plan steht.
    tasks = [
        {"id": "a/b", "name": "Kaputte ID", "kind": "fix", "verify": "test -f a.py"},
        {"id": "OK", "name": "Guter Task", "kind": "fix", "verify": "test -f a.py"},
    ]
    result = _create("p-badid", tasks)
    assert result["status"] in ("created", "warning"), result
    warnings = result.get("stage_bridge_warnings") or []
    assert any("a/b" in w for w in warnings), result
    assert plan_core._load_plan("p-badid") is not None
    assert bridge.read_stage_state("p-badid", "OK") is not None


def test_plan_create_ungeerwartete_bridge_exception_wird_gewarnt(temp_plans, stage_dir, monkeypatch):
    def _boom(*_args, **_kwargs):
        raise RuntimeError("bruecke kaputt")

    monkeypatch.setattr(bridge, "ensure_stage_state", _boom)
    result = _create("p-boom", TASKS[:1])
    assert result["status"] in ("created", "warning"), result
    warnings = result.get("stage_bridge_warnings") or []
    assert any("bruecke kaputt" in w for w in warnings), result
    assert plan_core._load_plan("p-boom") is not None


def test_plan_create_ohne_warnung_hat_kein_warnings_feld(temp_plans, stage_dir):
    result = _create("p-clean", TASKS[:1])
    assert result["status"] in ("created", "warning"), result
    assert "stage_bridge_warnings" not in result


# ─── plan_update ────────────────────────────────────────────────────────────

def test_plan_update_legt_state_nach_wenn_task_code_arbeit_wird(temp_plans, stage_dir):
    # kind leer + kein verify -> bei plan_create noch keine Code-Arbeit
    result = _create("p-upd", [{"id": "U1", "name": "Spaeter Code", "kind": ""}])
    assert result["status"] in ("created", "warning"), result
    assert bridge.read_stage_state("p-upd", "U1") is None

    updated = _parse(plan_update_tool({"task_id": "U1", "changes": {"verify": "test -f a.py"}}))
    assert updated["status"] == "updated", updated
    state = bridge.read_stage_state("p-upd", "U1")
    assert state is not None
    assert state["verify"] == "test -f a.py"
    assert state["grade"] == "S"


def test_plan_update_laesst_off_kind_ohne_state(temp_plans, stage_dir):
    tasks = [{"id": "D1", "name": "Doku", "kind": "docs", "verify": "test -f docs/a.md"}]
    result = _create("p-upd-docs", tasks)
    assert result["status"] in ("created", "warning"), result

    updated = _parse(plan_update_tool({
        "task_id": "D1", "changes": {"verify": "test -f docs/b.md", "name": "Doku neu"},
    }))
    assert updated["status"] == "updated", updated
    assert bridge.read_stage_state("p-upd-docs", "D1") is None


def test_plan_update_ueberschreibt_bestehenden_state_nur_verify(temp_plans, stage_dir):
    tasks = [{"id": "T1", "name": "Fix", "kind": "fix", "verify": "test -f a.py"}]
    result = _create("p-upd-keep", tasks)
    assert result["status"] in ("created", "warning"), result
    before = bridge.read_stage_state("p-upd-keep", "T1")
    assert before is not None

    updated = _parse(plan_update_tool({"task_id": "T1", "changes": {"verify": "pytest -q"}}))
    assert updated["status"] == "updated", updated
    after = bridge.read_stage_state("p-upd-keep", "T1")
    # 0.8.26: verify folgt dem Plan (Sync), alles andere bleibt wie angelegt.
    assert after["verify"] == "pytest -q"
    for key in ("repo", "base_head", "created", "goal", "grade", "status", "stage", "files", "globs"):
        assert after.get(key) == before.get(key)


def test_plan_update_warnung_blockiert_update_nicht(temp_plans, stage_dir, monkeypatch):
    result = _create("p-upd-warn", [{"id": "T1", "name": "Fix", "kind": "fix", "verify": "test -f a.py"}])
    assert result["status"] in ("created", "warning"), result

    def _boom(*_args, **_kwargs):
        raise RuntimeError("bruecke kaputt")

    monkeypatch.setattr(bridge, "ensure_stage_state", _boom)
    updated = _parse(plan_update_tool({"task_id": "T1", "changes": {"name": "Fix 2"}}))
    assert updated["status"] == "updated", updated
    assert any("bruecke kaputt" in w for w in updated.get("stage_bridge_warnings") or [])
