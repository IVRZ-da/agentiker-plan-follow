"""Vertrag plan_update: Schema <-> Handler <-> update_task (0.6.7).

Der Task p2 verlangt: status im Schema (pending/in_progress/aborted/blocked;
completed nur ueber plan_complete), task_id nur fuer Task-Aenderungen (parallel_groups
ist planweit), Tests ueber die Tool-Schnittstelle.
"""
from __future__ import annotations

import json

from plan_follow import plan_core
from plan_follow.tools import task as task_mod
from plan_follow.tools.schemas import PER_TOOL_SCHEMAS


def _parse(output: str) -> dict:
    text = output.strip()
    if text.startswith("{"):
        return json.loads(text)
    raise AssertionError(f"Tool-Output ist kein JSON: {output[:400]}")


def _changes_props() -> dict:
    return PER_TOOL_SCHEMAS["plan_update"]["properties"]["changes"]["properties"]


def _create(goal: str = "Schema-Vertrag") -> str:
    # plan_core.create_plan direkt: der Tool-Handler startet die Auto-Peer-Review,
    # die fuer diese Fixture-Tasks blockt (Tests brauchen nur einen Plan).
    return plan_core.create_plan(goal, [
        {"id": "t1", "name": "erster", "files": [], "verify": "true",
         "review_profile": "none"},
        {"id": "t2", "name": "zweiter", "files": [], "verify": "true",
         "review_profile": "none"},
    ])


# ── Schema-Vertrag ───────────────────────────────────────────────────────────

def test_schema_declares_status_with_enum():
    props = _changes_props()
    assert "status" in props
    assert props["status"]["enum"] == ["pending", "in_progress", "aborted", "blocked"]


def test_schema_enum_matches_settable_statuses():
    assert tuple(_changes_props()["status"]["enum"]) == tuple(task_mod._SETTABLE_STATUSES)


def test_schema_required_only_changes_task_id_optional():
    schema = PER_TOOL_SCHEMAS["plan_update"]
    assert schema["required"] == ["changes"]
    assert "task_id" in schema["properties"]


def test_schema_properties_cover_all_update_keys():
    props = set(_changes_props())
    expected = {"files", "globs", "verify", "depends_on", "name", "kind", "stage",
                "status", "review_profile", "parallel_groups", "acceptance"}
    assert expected <= props
    # completed ist bewusst nicht im Enum: das laeuft ueber plan_complete.
    assert "completed" not in _changes_props()["status"]["enum"]


BUDGET_CHARS = 1500


def _payload_chars() -> int:
    """Wie scripts/tool_schema_audit.py: Schema {name, description, parameters} +
    description-Feld — die Description zaehlt doppelt (sie stand 2x im Payload,
    zusammen 1.138 der alten 2.742 Zeichen).

    Eager-Entscheidung 2026-12-22: plan_update bleibt DEFERRED. Unter dem Budget
    sind es ~345 Tokens pro Turn waeren — zu teuer fuer ein Tool, das nur
    sporadisch kommt; deferred kostet nur den Katalognamen.
    """
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    desc = TOOL_DESCRIPTIONS["plan_update"]
    return len(
        json.dumps(
            {
                "schema": {
                    "name": "plan_update",
                    "description": desc,
                    "parameters": PER_TOOL_SCHEMAS["plan_update"],
                },
                "description": desc,
            },
            ensure_ascii=False,
        )
    )


def test_plan_update_payload_bleibt_unter_budget():
    chars = _payload_chars()
    assert chars <= BUDGET_CHARS, (
        f"plan_update ist {chars} Zeichen (Budget {BUDGET_CHARS}) — "
        "Description in tools/descriptions.py oder Schema-Texte kuerzen"
    )


def test_validate_changes_rejects_completed():
    problems = task_mod._validate_changes({"status": "completed"}, None)
    assert problems and "status" in problems[0]


# ── Handler-Schnittstelle ────────────────────────────────────────────────────

def test_plan_update_setzt_status_aborted():
    pid = _create("Status aborted")
    out = _parse(task_mod.plan_update_tool(
        {"task_id": "t1", "changes": {"status": "aborted"}, "plan_id": pid}))
    assert out["status"] == "updated"
    assert plan_core._load_plan(pid)["tasks"]["t1"]["status"] == "aborted"


def test_plan_update_lehnt_completed_ab():
    pid = _create("Status completed")
    out = task_mod.plan_update_tool(
        {"task_id": "t1", "changes": {"status": "completed"}, "plan_id": pid})
    assert "Ungültige changes" in out


def test_plan_update_planweit_ohne_task_id():
    pid = _create("Planweit")
    out = _parse(task_mod.plan_update_tool({
        "changes": {"parallel_groups": {"g1": {"tasks": ["t1", "t2"]}}},
        "plan_id": pid,
    }))
    assert out["status"] == "updated"
    assert out.get("scope") == "plan"
    assert "g1" in plan_core._load_plan(pid)["parallel_groups"]


def test_plan_update_task_aenderung_ohne_task_id_abgelehnt():
    out = task_mod.plan_update_tool({"changes": {"files": ["a.py"]}})
    assert "task_id is required" in out


def test_plan_update_unbekannte_task_id_bleibt_fehler():
    pid = _create("Unbekannt")
    out = task_mod.plan_update_tool(
        {"task_id": "gibtsnicht", "changes": {"status": "pending"}, "plan_id": pid})
    assert "not found" in out or "no changes applied" in out


# ── update_task direkt ───────────────────────────────────────────────────────

def test_update_task_planweit_ohne_task_id_gibt_plan_zurueck():
    pid = _create("Plan-dict")
    res = plan_core.update_task("", {"parallel_groups": {"g1": {"tasks": ["t1", "t2"]}}},
                                plan_id=pid)
    assert isinstance(res, dict) and "tasks" in res


def test_update_task_ohne_task_id_nur_planweite_keys():
    pid = _create("Guard")
    assert plan_core.update_task("", {"files": ["a.py"]}, plan_id=pid) is None


def test_plan_update_gemischte_changes_ohne_task_id_abgelehnt():
    out = task_mod.plan_update_tool({
        "changes": {"files": ["a.py"], "parallel_groups": {"g1": {"tasks": ["t1"]}}},
    })
    assert "task_id is required" in out


def test_plan_update_mit_task_id_und_parallelen_gruppen():
    pid = _create("Mit Task-ID")
    out = _parse(task_mod.plan_update_tool({
        "task_id": "t1",
        "changes": {"parallel_groups": {"g1": {"tasks": ["t1", "t2"]}}},
        "plan_id": pid,
    }))
    assert out["status"] == "updated"
    assert "scope" not in out
    assert "g1" in plan_core._load_plan(pid)["parallel_groups"]


def test_plan_update_planweit_unbekannter_plan_meldet_plan_nicht_gefunden():
    out = task_mod.plan_update_tool({
        "changes": {"parallel_groups": {"g1": {"tasks": ["t1"]}}},
        "plan_id": "plan-kennt-niemand",
    })
    assert "kein Plan gefunden" in out


def test_description_steht_nicht_gegen_das_schema():
    from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS

    desc = TOOL_DESCRIPTIONS["plan_update"]
    assert "status" in desc
    assert "task_id (str, optional)" in desc
    for key in _changes_props():
        assert key in desc, key
