"""Tests 0.6.3: Sync plan_update -> Stage-State + stage op=update (monoton)."""

from __future__ import annotations

import json

import pytest
from plan_follow import plan_core
from plan_follow import plan_stage_bridge as bridge
from plan_follow.plan_stage import state as stage_state
from plan_follow.plan_stage.tool import stage_tool
from plan_follow.plan_tools import plan_create_tool, plan_update_tool


def _parse(output: str) -> dict:
    text = output.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


def _call_stage(**kwargs) -> dict:
    return json.loads(stage_tool(kwargs))


@pytest.fixture
def temp_plans(monkeypatch, tmp_path):
    test_plans = tmp_path / "plans_update_sync"
    test_plans.mkdir()
    monkeypatch.setattr(plan_core, "PLANS_DIR", test_plans)
    monkeypatch.setattr(plan_core, "PLANS_INDEX", test_plans / "plans_index.json")
    monkeypatch.setattr(plan_core, "ARCHIVE_DIR", test_plans / "archived")
    plan_core._reset_cache()
    yield test_plans


@pytest.fixture
def stage_dir(tmp_path, monkeypatch):
    d = tmp_path / "stage-data"
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(d))
    return d


def _create(plan_id: str, tasks: list, **extra) -> dict:
    args = {
        "goal": f"Ziel {plan_id}",
        "plan_id": plan_id,
        "tasks": tasks,
        "repo": str(plan_core.PLANS_DIR),
    }
    args.update(extra)
    return _parse(plan_create_tool(args))


# ─── apply_update: Monotonie ────────────────────────────────────────────────

def test_apply_update_monoton(stage_dir):
    st = bridge.build_initial_state(
        "p", "t1", grade="S", files=["a.py"], globs=["tests/*"],
        verify="", goal="", repo="/repo",
    )
    res = stage_state.apply_update(
        st, files=["a.py", "b.py"], globs=["src/*"], verify="pytest -q",
        goal="Neu", grade="M", by="update",
    )
    assert res["changed"] is True
    assert st["files"] == ["a.py", "b.py"]
    assert st["globs"] == ["tests/*", "src/*"]
    assert st["verify"] == "pytest -q"
    assert st["goal"] == "Neu"
    assert st["grade"] == "M"
    assert st["stages"] == list(stage_state.stages_for("M"))
    assert st["history"][-1]["by"] == "update"
    assert "files:+b.py" in st["history"][-1]["reason"]

    hist_len = len(st["history"])
    weaker = stage_state.apply_update(
        st, files=["a.py"], globs=[], verify="true", goal="Anders", grade="S",
    )
    assert weaker["changed"] is False
    assert weaker["applied"] == []
    assert any("verify" in note for note in weaker["ignored"])
    assert any("goal" in note for note in weaker["ignored"])
    assert any("grade" in note for note in weaker["ignored"])
    assert st["files"] == ["a.py", "b.py"]
    assert st["globs"] == ["tests/*", "src/*"]
    assert st["verify"] == "pytest -q"
    assert st["goal"] == "Neu"
    assert st["grade"] == "M"
    assert len(st["history"]) == hist_len

    res_l = stage_state.apply_update(st, grade="L")
    assert res_l["changed"] is True and st["grade"] == "L"
    assert st["stages"] == list(stage_state.stages_for("L"))

    with pytest.raises(stage_state.StageError):
        stage_state.apply_update(st, grade="X")


def test_apply_update_opt_out_und_eingefroren(stage_dir):
    active = bridge.build_initial_state("p", "t1", grade="M", status="active")
    out = stage_state.apply_update(active, opt_out=True, by="sync")
    assert out["changed"] is True and out["applied"] == ["opt_out"]
    assert active["status"] == "aborted"
    assert active["history"][-1]["by"] == "opt_out"
    again = stage_state.apply_update(active, opt_out=True)
    assert again["changed"] is False

    done = bridge.build_initial_state("p", "t2", grade="M", status="done")
    frozen = stage_state.apply_update(done, files=["x.py"], verify="true", grade="L")
    assert frozen["changed"] is False
    assert done["files"] == [] and done["verify"] == "" and done["grade"] == "M"
    assert any("eingefroren" in note for note in frozen["ignored"])


def test_grade_upgrade_pending_setzt_stage_zurueck(stage_dir):
    pending = bridge.build_initial_state("p", "t1", grade="S", status="pending")
    assert pending["stage"] == "implement"
    res = stage_state.apply_update(pending, grade="L")
    assert res["changed"] is True
    assert pending["grade"] == "L" and pending["stage"] == "understand"
    assert pending["stages"] == list(stage_state.stages_for("L"))
    assert "stage -> understand" in res["applied"]

    active = bridge.build_initial_state("p", "t2", grade="S", status="active")
    active["stage"] = "implement"
    stage_state.apply_update(active, grade="M")
    assert active["grade"] == "M" and active["stage"] == "implement"


def test_apply_update_goal_nur_wenn_leer(stage_dir):
    st = bridge.build_initial_state("p", "t1", grade="S", goal="")
    assert stage_state.apply_update(st, goal="Neues Ziel")["changed"] is True
    assert st["goal"] == "Neues Ziel"
    assert stage_state.apply_update(st, goal="Anderes")["changed"] is False
    assert st["goal"] == "Neues Ziel"


# ─── stage op=update ────────────────────────────────────────────────────────

def test_stage_op_update_monoton(stage_dir):
    st = bridge.build_initial_state(
        "p-upd", "t1", grade="S", files=["a.py"], globs=[], verify="", goal="", repo="/repo",
    )
    bridge.save_stage_state(st)
    out = _call_stage(
        op="update", plan_id="p-upd", task_id="t1",
        files=["b.py"], globs=["tests/*"], verify="pytest -q", goal="Ziel X", grade="M",
    )
    assert out["ok"] is True and out["changed"] is True, out
    assert "files:+b.py" in out["applied"]
    assert "globs:+tests/*" in out["applied"]
    assert out["verify"] == "pytest -q" and out["goal"] == "Ziel X"
    assert out["grade"] == "M" and out["stage"] == "implement"

    weak = _call_stage(
        op="update", plan_id="p-upd", task_id="t1",
        verify="true", goal="Anders", grade="S",
    )
    assert weak["ok"] is True and weak["changed"] is False
    assert weak["verify"] == "pytest -q" and weak["goal"] == "Ziel X"
    assert weak["grade"] == "M"
    assert weak["ignored"]

    missing = _call_stage(op="update", plan_id="p-upd", task_id="t1")
    assert missing["ok"] is False and "mindestens" in missing["error"]

    aborted = _call_stage(op="update", plan_id="p-upd", task_id="t1", opt_out=True)
    assert aborted["ok"] is True and aborted["changed"] is True
    assert aborted["status"] == "aborted"
    assert stage_state.load_state("p-upd", "t1")["history"][-1]["by"] == "opt_out"


# ─── Persistenz + Sync plan_create/plan_update ──────────────────────────────

def test_plan_create_persistiert_globs(temp_plans, stage_dir):
    task = {
        "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
        "globs": ["tests/*"], "verify": "pytest -q",
    }
    out = _create("p-glob", [task])
    assert out["status"] in ("created", "warning"), out
    plan = plan_core._load_plan("p-glob")
    assert plan["tasks"]["T1"]["globs"] == ["tests/*"]
    state = bridge.read_stage_state("p-glob", "T1")
    assert state["globs"] == ["tests/*"]


def test_plan_update_sync_monoton_und_grade_hoch(temp_plans, stage_dir):
    task = {
        "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
        "globs": ["tests/*"], "verify": "",
    }
    out = _create("p-sync", [task])
    assert out["status"] in ("created", "warning"), out
    initial = bridge.read_stage_state("p-sync", "T1")
    assert initial["grade"] == "M" and initial["verify"] == ""
    assert initial["goal"] == "Fix"

    upd = _parse(plan_update_tool({
        "task_id": "T1",
        "changes": {
            "files": ["b.py"], "globs": ["docs/*"], "verify": "pytest -q",
            "name": "Neu", "kind": "release",
        },
    }))
    assert upd["status"] == "updated", upd
    state = bridge.read_stage_state("p-sync", "T1")
    assert state["files"] == ["a.py", "b.py"]
    assert state["globs"] == ["tests/*", "docs/*"]
    assert state["verify"] == "pytest -q"
    assert state["grade"] == "L"
    assert state["stages"] == list(stage_state.stages_for("L"))
    assert state["goal"] == "Fix"  # goal nur setzen wenn leer
    assert state["history"][-1]["by"] == "sync"

    weak = _parse(plan_update_tool({
        "task_id": "T1",
        "changes": {"kind": "fix", "verify": "true", "name": "Anders"},
    }))
    assert weak["status"] == "updated", weak
    state2 = bridge.read_stage_state("p-sync", "T1")
    assert state2["verify"] == "true"  # 0.8.26: Plan-Verify gewinnt beim Sync
    assert state2["grade"] == "L"
    assert state2["goal"] == "Fix"
    assert plan_core._load_plan("p-sync")["tasks"]["T1"]["name"] == "Anders"


def test_plan_update_opt_out_kind_und_flag(temp_plans, stage_dir):
    task = {
        "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
        "globs": [], "verify": "pytest -q",
    }
    assert _create("p-opt", [task])["status"] in ("created", "warning")
    assert bridge.read_stage_state("p-opt", "T1")["status"] == "active"

    upd = _parse(plan_update_tool({"task_id": "T1", "changes": {"kind": "docs"}}))
    assert upd["status"] == "updated", upd
    state = bridge.read_stage_state("p-opt", "T1")
    assert state["status"] == "aborted"
    assert state["history"][-1]["by"] == "opt_out"
    assert bridge.stage_block_reason(state) is None
    assert not bridge.is_stage_blocking(state)

    task2 = {
        "id": "T2", "name": "Fix 2", "kind": "fix", "files": ["b.py"],
        "globs": [], "verify": "pytest -q",
    }
    assert _create("p-opt2", [task2])["status"] in ("created", "warning")
    upd2 = _parse(plan_update_tool({"task_id": "T2", "changes": {"stage": False}}))
    assert upd2["status"] == "updated", upd2
    assert plan_core._load_plan("p-opt2")["tasks"]["T2"]["stage"] is False
    assert bridge.read_stage_state("p-opt2", "T2")["status"] == "aborted"

    # stage=true hebt den Opt-out wieder auf (State reaktiviert, Flag entfernt)
    upd3 = _parse(plan_update_tool({"task_id": "T2", "changes": {"stage": True}}))
    assert upd3["status"] == "updated", upd3
    plan_t2 = plan_core._load_plan("p-opt2")["tasks"]["T2"]
    assert "stage" not in plan_t2
    revived = bridge.read_stage_state("p-opt2", "T2")
    assert revived["status"] == "active"
    assert revived["history"][-1]["by"] == "reactivate"
    assert bridge.stage_block_reason(revived) is not None

    # kind docs -> fix reaktiviert ebenfalls
    upd_kind = _parse(plan_update_tool({"task_id": "T2", "changes": {"kind": "docs"}}))
    assert upd_kind["status"] == "updated", upd_kind
    assert bridge.read_stage_state("p-opt2", "T2")["status"] == "aborted"
    upd_back = _parse(plan_update_tool({"task_id": "T2", "changes": {"kind": "fix"}}))
    assert upd_back["status"] == "updated", upd_back
    assert bridge.read_stage_state("p-opt2", "T2")["status"] == "active"


def test_manuelles_opt_out_bleibt_trotz_plan_update(temp_plans, stage_dir):
    task = {
        "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
        "globs": [], "verify": "pytest -q",
    }
    assert _create("p-man", [task])["status"] in ("created", "warning")
    out = _call_stage(op="update", plan_id="p-man", task_id="T1", opt_out=True)
    assert out["ok"] is True and out["status"] == "aborted"
    state = bridge.read_stage_state("p-man", "T1")
    assert state["history"][-1]["reason"].startswith("opt-out (update)")

    upd = _parse(plan_update_tool({"task_id": "T1", "changes": {"name": "Neu"}}))
    assert upd["status"] == "updated", upd
    state2 = bridge.read_stage_state("p-man", "T1")
    assert state2["status"] == "aborted"
    assert all(h.get("by") != "reactivate" for h in state2["history"])
    assert bridge.stage_block_reason(state2) is None


def test_review_scope_erkennt_globs(temp_plans, stage_dir):
    from plan_follow.tools.review import _scope_fingerprint

    base = {"files": ["a.py"], "verify": "pytest -q", "review_profile": "none"}
    with_globs = {**base, "globs": ["tests/*"]}
    assert _scope_fingerprint(base) != _scope_fingerprint(with_globs)

    task = {
        "id": "T1", "name": "Fix", "kind": "fix", "files": ["a.py"],
        "globs": [], "verify": "pytest -q",
    }
    assert _create("p-rv", [task])["status"] in ("created", "warning")
    plan = plan_core._load_plan("p-rv")
    plan_core.set_active_plan("p-rv")
    plan = plan_core._load_plan("p-rv")
    plan["tasks"]["T1"]["review_result"] = {
        "status": "passed", "passed": True, "issues": [],
        "scope": _scope_fingerprint(plan["tasks"]["T1"]),
    }
    plan_core._save_plan(plan)
    upd = _parse(plan_update_tool({
        "task_id": "T1", "changes": {"globs": ["tests/*"]},
    }))
    assert upd["status"] == "updated", upd
    task = plan_core._load_plan("p-rv")["tasks"]["T1"]
    assert "review_result" not in task
    assert task["review_invalidated"]["reason"] == "scope_changed"


def test_validate_changes_globs_kind_stage(temp_plans):
    from plan_follow.tools.task import _validate_changes

    assert _validate_changes({"globs": 5}) and any("globs" in p for p in _validate_changes({"globs": 5}))
    assert any("kind" in p for p in _validate_changes({"kind": 5}))
    assert any("stage" in p for p in _validate_changes({"stage": "no"}))
    assert _validate_changes({"globs": ["tests/*"], "kind": "fix", "stage": False}) == []


def test_schema_deckt_update_und_opt_out():
    from plan_follow.plan_stage.tool import OPS, STAGE_SCHEMA
    from plan_follow.tools.schemas import PER_TOOL_SCHEMAS

    assert "update" in OPS
    props = STAGE_SCHEMA["parameters"]["properties"]
    assert "opt_out" in props
    assert "update" in props["op"]["enum"]
    changes = PER_TOOL_SCHEMAS["plan_update"]["properties"]["changes"]["properties"]
    assert {"globs", "kind", "stage"} <= set(changes)
