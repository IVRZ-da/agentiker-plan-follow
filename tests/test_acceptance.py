"""Tests fuer acceptance-Akzeptanzkriterien je Task (0.8.13, D3)."""

from __future__ import annotations

import json

from plan_follow import plan_admin, plan_core
from plan_follow.plan_templates import expand_template
from plan_follow.tools.plan_mgmt import analyze_plan_consistency
from plan_follow.tools.task_create import normalize_tasks
from plan_follow.tools.task_update import plan_update_tool


def _write_plan(plan_id: str, tasks: dict) -> None:
    path = plan_core.PLANS_DIR / f"{plan_id}.json"
    path.write_text(
        json.dumps({"plan_id": plan_id, "goal": "acceptance", "tasks": tasks}),
        encoding="utf-8",
    )


def test_normalize_tasks_acceptance_string_und_liste():
    tasks, notes = normalize_tasks([
        {"id": "a", "name": "A", "verify": "true", "files": [], "acceptance": "Kriterium 1"},
        {"id": "b", "name": "B", "verify": "true", "files": [],
         "acceptance": ["K1", " K2 ", ""]},
        {"id": "c", "name": "C", "verify": "true", "files": []},
    ])
    by_id = {t["id"]: t for t in tasks}
    assert by_id["a"]["acceptance"] == ["Kriterium 1"]
    assert any("acceptance" in n and "'a'" in n for n in notes)
    assert by_id["b"]["acceptance"] == ["K1", "K2"]
    assert "acceptance" not in by_id["c"]


def test_plan_create_speichert_acceptance_normiert():
    tasks, _notes = normalize_tasks([
        {"id": "t1", "name": "T1", "verify": "true", "files": [],
         "acceptance": "fertig wenn gruen"},
    ])
    pid = plan_core.create_plan("acceptance-create", tasks)
    assert pid
    task = plan_core._load_plan(pid)["tasks"]["t1"]
    assert task["acceptance"] == ["fertig wenn gruen"]


def test_plan_update_setzt_acceptance_und_validiert_typ():
    pid = plan_core.create_plan(
        "acceptance-update",
        [{"id": "t1", "name": "T1", "verify": "true", "files": [],
          "review_profile": "none"}],
    )
    assert pid and plan_core.set_active_plan(pid)

    out = plan_update_tool(
        {"task_id": "t1", "changes": {"acceptance": ["a", "b"]}, "plan_id": pid}
    )
    assert "updated" in out
    assert plan_core._load_plan(pid)["tasks"]["t1"]["acceptance"] == ["a", "b"]

    out2 = plan_update_tool(
        {"task_id": "t1", "changes": {"acceptance": "einzeln"}, "plan_id": pid}
    )
    assert "updated" in out2
    assert plan_core._load_plan(pid)["tasks"]["t1"]["acceptance"] == ["einzeln"]

    bad = plan_update_tool(
        {"task_id": "t1", "changes": {"acceptance": 123}, "plan_id": pid}
    )
    assert "Ungültige changes" in bad and "acceptance" in bad


def test_schema_und_description_nennen_acceptance():
    from plan_follow.tools import descriptions, schemas
    props = schemas.PER_TOOL_SCHEMAS["plan_update"]["properties"]["changes"]["properties"]
    assert props["acceptance"] == {"type": "array", "items": {"type": "string"}}
    create_desc = schemas.PER_TOOL_SCHEMAS["plan_create"]["properties"]["tasks"]["description"]
    assert "acceptance[]" in create_desc
    assert "acceptance" in descriptions.TOOL_DESCRIPTIONS["plan_update"]


def test_templates_feature_und_bugfix_setzen_acceptance():
    for name in ("feature", "bugfix"):
        res = expand_template(name, goal="x", params={"p0_review": False})
        assert "error" not in res
        tasks = res["tasks"]
        assert tasks
        for task in tasks:
            assert isinstance(task.get("acceptance"), list), (name, task)
            assert task["acceptance"]
            assert all(isinstance(x, str) and x.strip() for x in task["acceptance"])


def test_template_p0_review_braucht_keine_acceptance():
    res = expand_template("feature", goal="x")  # p0 default an
    assert "error" not in res
    p0 = res["tasks"][0]
    assert p0["id"] == "p0" and "acceptance" not in p0


def test_analyze_meldet_feature_bugfix_ohne_acceptance():
    tasks = {
        "t_feat": {"id": "t_feat", "name": "Feature ohne", "status": "pending",
                   "kind": "feature", "verify": "true", "files": ["a.py"]},
        "t_fix_empty": {"id": "t_fix_empty", "name": "Bugfix leer", "status": "pending",
                        "kind": "bugfix", "verify": "true", "files": ["a.py"],
                        "acceptance": []},
        "t_fix_ok": {"id": "t_fix_ok", "name": "Bugfix mit", "status": "pending",
                     "kind": "bugfix", "verify": "true", "files": ["a.py"],
                     "acceptance": ["Test gruen"]},
        "t_ops": {"id": "t_ops", "name": "Ops", "status": "pending",
                  "kind": "ops", "verify": "true", "files": ["a.py"]},
    }
    _write_plan("acc-analyze", tasks)
    res = analyze_plan_consistency(plan_id="acc-analyze")
    findings = [f for f in res["findings"] if f["type"] == "missing_acceptance"]
    assert {f["task_id"] for f in findings} == {"t_feat", "t_fix_empty"}
    assert all(f["severity"] == "warning" for f in findings)
    assert res["counts"]["type"]["missing_acceptance"] == 2
    assert res["summary"]["missing_acceptance"] == 2

    out = plan_admin.plan_admin_tool({"op": "analyze", "plan_id": "acc-analyze"})
    assert "missing_acceptance" in out
