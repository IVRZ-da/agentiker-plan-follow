"""Tests fuer den plan_admin-Dispatcher (0.8.5): export | diff | template."""

from __future__ import annotations

import pytest
from plan_follow import PLAN_TOOLS, plan_admin, plan_core
from plan_follow.tools import descriptions, schemas


def test_op_export_routes_to_export_handler(monkeypatch):
    monkeypatch.setitem(
        plan_admin._ADMIN_OPS, "export",
        lambda args, **kw: f"export:{args.get('plan_id')}:{args.get('output')}",
    )
    out = plan_admin.plan_admin_tool({"op": "export", "plan_id": "p1", "output": "x.md"})
    assert out == "export:p1:x.md"


def test_op_diff_routes_to_diff_handler(monkeypatch):
    monkeypatch.setitem(
        plan_admin._ADMIN_OPS, "diff", lambda args, **kw: f"diff:{args.get('plan_id')}"
    )
    assert plan_admin.plan_admin_tool({"op": "diff", "plan_id": "p2"}) == "diff:p2"


def test_op_template_routes_to_template_handler(monkeypatch):
    monkeypatch.setitem(
        plan_admin._ADMIN_OPS, "template", lambda args, **kw: f"tpl:{args.get('action')}"
    )
    assert plan_admin.plan_admin_tool({"op": "template", "action": "list"}) == "tpl:list"


@pytest.mark.parametrize("op", [" Export ", "DIFF", "Template"])
def test_op_is_case_and_whitespace_tolerant(op, monkeypatch):
    monkeypatch.setitem(plan_admin._ADMIN_OPS, "export", lambda a, **k: "E")
    monkeypatch.setitem(plan_admin._ADMIN_OPS, "diff", lambda a, **k: "D")
    monkeypatch.setitem(plan_admin._ADMIN_OPS, "template", lambda a, **k: "T")
    assert plan_admin.plan_admin_tool({"op": op}) in ("E", "D", "T")


def test_missing_op_returns_error():
    out = plan_admin.plan_admin_tool({})
    assert "op required" in out and "export" in out


def test_unknown_op_returns_error():
    out = plan_admin.plan_admin_tool({"op": "wat"})
    assert "op required" in out


def test_op_none_and_non_string_returns_error():
    assert "op required" in plan_admin.plan_admin_tool({"op": None})
    assert "op required" in plan_admin.plan_admin_tool({"op": 123})


def test_real_export_active_plan():
    pid = plan_core.create_plan(
        "admin export goal",
        [{"id": "t1", "name": "erster", "files": [], "verify": ""}],
    )
    assert plan_core.set_active_plan(pid)
    out = plan_admin.plan_admin_tool({"op": "export"})
    assert "admin export goal" in out


def test_real_template_list():
    out = plan_admin.plan_admin_tool({"op": "template", "action": "list"})
    assert "bugfix" in out


def test_real_diff_without_snapshot(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FOLLOW_DIFF_SNAPSHOT", str(tmp_path / "fehlt.json"))
    out = plan_admin.plan_admin_tool({"op": "diff"})
    assert "fehlt" in out or "snapshot" in out.lower()


def test_schema_has_op_enum_and_required():
    schema = schemas.PER_TOOL_SCHEMAS["plan_admin"]
    assert schema["required"] == ["op"]
    assert set(schema["properties"]["op"]["enum"]) == {
        "export", "diff", "template", "archive_stale", "analyze", "stats", "stage_stats",
    }
    for param in ("plan_id", "output", "action", "name", "tasks", "description",
                  "review_profile", "older_than_days", "dry_run", "max_findings"):
        assert param in schema["properties"]


def test_registered_as_single_tool():
    namen = {name for name, _h in PLAN_TOOLS}
    assert "plan_admin" in namen
    for old in ("plan_export", "plan_diff", "plan_template"):
        assert old not in namen
        assert old not in schemas.PER_TOOL_SCHEMAS
        assert old not in descriptions.TOOL_DESCRIPTIONS
    assert "op=export" in descriptions.TOOL_DESCRIPTIONS["plan_admin"]
