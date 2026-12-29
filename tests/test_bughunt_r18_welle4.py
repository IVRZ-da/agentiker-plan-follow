"""Regressionstests Bug-Hunt Runde 18, Welle 4 (plan_follow 0.8.22, Session bed6ed4c-3f7).

- R18-C1: expand_template substituiert {{param}} in globs/kind.
- R18-C2: User-YAML mit Nicht-Dict-Task wird uebersprungen (kein Crash).
- R18-C3: save_user_template persistiert stage "false" als false.
- R18-C4: depends_on int/True crasht plan_create/analyze nicht mehr.
- R18-C5: plan_simulate zaehlt depends_on als String.
- R18-C6: _safe_plan_id vertraegt Nicht-Strings.
- R18-C7: plan_stats/analyze schreiben read-only nichts.
- R18-C8: Template-Name falscher Typ crasht nicht.
"""

from __future__ import annotations

import json

# ─── R18-C1: globs {{param}}-Substitution ────────────────────────────────────


def test_r18_c1_expand_template_substituiert_globs_und_kind():
    from plan_follow.plan_templates import expand_template, save_user_template

    r = save_user_template("w4-c1", [{
        "id": "a", "name": "A", "files": ["src/{{mod}}/a.py"],
        "globs": ["src/{{mod}}/**"], "verify": "true", "kind": "{{kind}}",
    }], review_profile="none")
    assert r.get("status") == "saved", r

    exp = expand_template("w4-c1", params={"mod": "core", "kind": "fix"})
    task = next(t for t in exp["tasks"] if t.get("id") == "a")
    assert task["globs"] == ["src/core/**"]
    assert task["kind"] == "fix"


# ─── R18-C2: Nicht-Dict-Task im User-YAML ────────────────────────────────────


def test_r18_c2_kaputter_user_yaml_task_wird_uebersprungen():
    from plan_follow import plan_templates as pt
    from plan_follow.plan_tools import plan_create_tool

    pt.TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    (pt.TEMPLATES_DIR / "w4broken.yaml").write_text(
        "name: w4broken\ntasks:\n  - kaputt\n", encoding="utf-8")

    loaded = pt._load_user_templates()
    assert "w4broken" not in loaded

    exp = pt.expand_template("w4broken")
    assert "error" in exp, exp

    out = plan_create_tool({"goal": "g", "plan_id": "w4c2",
                            "template": "w4broken", "p0_review": False})
    assert isinstance(out, str) and "w4broken" in out, out


# ─── R18-C3: stage "false" ueber save_user_template ──────────────────────────


def test_r18_c3_save_user_template_persistiert_stage_false_string():
    from plan_follow import plan_templates as pt
    from plan_follow.tools.base import _load_plan
    from plan_follow.tools.task_create import create_plan

    r = pt.save_user_template("w4-c3", [{
        "id": "a", "name": "A", "kind": "feature", "files": ["a.py"],
        "verify": "pytest -q", "stage": "false", "acceptance": ["ok"],
    }])
    assert r.get("status") == "saved", r
    text = (pt.TEMPLATES_DIR / "w4-c3.yaml").read_text(encoding="utf-8")
    assert "stage: false" in text

    exp = pt.expand_template("w4-c3")
    task = next(t for t in exp["tasks"] if t.get("id") == "a")
    assert task.get("stage") is False

    pid = create_plan("g", exp["tasks"], plan_id_override="w4c3")
    assert pid
    saved = _load_plan(pid)
    assert saved["tasks"]["a"].get("stage") is False


# ─── R18-C8: Template-Name falscher Typ ──────────────────────────────────────


def test_r18_c8_template_name_falscher_typ_crasht_nicht():
    from plan_follow.plan_admin import plan_admin_tool
    from plan_follow.plan_templates import get_template_detail, plan_template_tool

    assert get_template_detail(["x"]) is None
    assert get_template_detail({"a": 1}) is None

    outputs = [
        plan_template_tool({"action": "detail", "name": ["x"]}),
        plan_template_tool({"action": "delete", "name": 12}),
        plan_admin_tool({"op": "template", "action": "detail", "name": ["x"]}),
    ]
    for out in outputs:
        assert isinstance(out, str) and out.strip(), out
        low = out.lower()
        assert ("not found" in low or "error" in low or "ungültig" in low
                or "invalid" in low), out


# ─── R18-C4: depends_on int/True crasht create/analyze ───────────────────────


def test_r18_c4_depends_on_int_crasht_create_nicht():
    from plan_follow.plan_tools import plan_create_tool

    out = plan_create_tool({"goal": "g", "plan_id": "w4c4", "tasks": [
        {"id": "a", "name": "A", "depends_on": 123}]})
    assert isinstance(out, str) and "depends_on" in out, out

    out2 = plan_create_tool({"goal": "g", "plan_id": "w4c4b", "tasks": [
        {"id": "a", "name": "A", "depends_on": True}]})
    assert isinstance(out2, str) and "depends_on" in out2, out2


def test_r18_c4_analyze_depends_on_int_wirft_nicht():
    from plan_follow import plan_core
    from plan_follow.tools.plan_mgmt import analyze_plan_consistency

    plan = {"plan_id": "w4c4a", "goal": "g",
            "tasks": {"t1": {"id": "t1", "name": "A", "depends_on": 123}}}
    (plan_core.PLANS_DIR / "w4c4a.json").write_text(json.dumps(plan), encoding="utf-8")

    res = analyze_plan_consistency("w4c4a")
    assert res.get("status") == "ok", res
    assert res["counts"]["type"].get("orphan_depends_on", 0) >= 1, res


# ─── R18-C5: plan_simulate depends_on als String ─────────────────────────────


def test_r18_c5_simulate_zaehlt_depends_on_string():
    from plan_follow.plan_simulate import simulate_plan

    plan = {"plan_id": "legacy", "goal": "g", "tasks": {
        "t1": {"id": "t1", "name": "A", "status": "pending", "depends_on": []},
        "t2": {"id": "t2", "name": "B", "status": "pending", "depends_on": "t1"},
    }}
    res = simulate_plan(plan)
    assert res["critical_path_length"] == 2, res


# ─── R18-C6: _safe_plan_id Nicht-String ──────────────────────────────────────


def test_r18_c6_safe_plan_id_nicht_string():
    from plan_follow.plan_tools import plan_create_tool
    from plan_follow.tools.base import _safe_plan_id

    for bad in (123, ["x"], {"a": 1}, True):
        assert _safe_plan_id(bad) is False, bad

    out = plan_create_tool({"goal": "g", "plan_id": 123, "tasks": [
        {"id": "a", "name": "A", "kind": "docs"}]})
    assert isinstance(out, str) and ("plan_id" in out or "ungueltig" in out), out


# ─── R18-C7: plan_admin stats/analyze echt read-only ─────────────────────────


def _snapshot_files():
    from plan_follow import coord_state

    snap = {}
    roots = [pt_plans_dir()]
    try:
        roots.append(coord_state._shared_dir())
    except Exception:
        pass
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file():
                snap[str(p)] = (p.stat().st_mtime_ns, p.read_bytes())
    return snap


def pt_plans_dir():
    from plan_follow import plan_core

    return plan_core.PLANS_DIR


def test_r18_c7_stats_analyze_schreiben_read_only_nichts():
    from plan_follow import plan_core
    from plan_follow.tools.plan_mgmt import analyze_plan_consistency, plan_stats
    from plan_follow.tools.state import STATE

    pid = plan_core.create_plan(
        "read only goal",
        [{"id": "t1", "name": "A", "files": ["src/x.py"], "verify": "true",
          "review_profile": "full"}],
        plan_id_override="w4c7ro",
    )
    assert pid == "w4c7ro"

    # Frischprozess simulieren: kein In-Memory-State
    STATE.active_plan = None
    STATE.active_plan_id = ""
    STATE.active_plan_sig = None

    before = _snapshot_files()
    stats = plan_stats("")
    analysis = analyze_plan_consistency("")
    after = _snapshot_files()

    assert stats.get("status") == "ok", stats
    assert stats.get("plan_id") == "w4c7ro", stats
    assert analysis.get("status") == "ok", analysis
    assert analysis.get("plan_id") == "w4c7ro", analysis
    assert before == after, sorted(set(before) ^ set(after))
