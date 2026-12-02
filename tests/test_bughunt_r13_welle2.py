"""Regressionstests Bughunt 2026-12-02 (Runde 13), Welle 2 — Gates/Persistenz.

R13-07  run_peer_review: verify=None brach den Auto-Review mit AttributeError ab
        (der Plan wurde dann ohne Gate gespeichert).
R13-08  apply_findings: mehrere Fixes auf demselben Task ueberschrieben sich,
        eine Phantom-Dependency blieb stehen und der Plan blockte erneut.
R13-09  import_from_markdown verlor alle blocked-Tasks (Regex '🚫❓') und die
        Spalten files/verify/review; '|' in Namen zerlegte die Zeile.
R13-10  measure_coverage: TOTAL-Regex verlangte vier Zahlen und matchte die
        echte Ausgabe nie.
R13-14  plan_core.__setattr__ war toter Code (PEP 562) — Zuweisungen an
        _active_plan* erreichten STATE nicht.
R13-17  sync_to_github: data=None -> AttributeError auf None.get().
R13-22  abort_plan auf dem aktuellen Task liess current_task=None ohne Advance
        zurueck — der Rest des Plans war unerreichbar.
"""

import pytest
from plan_follow import plan_core, plan_coverage, plan_sync
from plan_follow.tools import auto  # noqa: F401  (Import-Seiteneffekte wie im Plugin)
from plan_follow.tools.state import STATE


def _tasks(*specs):
    out = []
    for spec in specs:
        tid, name, files, verify = spec[:4]
        extra = spec[4] if len(spec) > 4 else {}
        out.append({"id": tid, "name": name, "files": files, "verify": verify, **extra})
    return out


# ─── R13-07 ──────────────────────────────────────────────────────────────────

def test_peer_review_tolerates_verify_none():
    from plan_follow.plan_peer_review import run_peer_review

    plan = {"plan_id": "x", "goal": "g", "tasks": {
        "T1": {"id": "T1", "name": "a", "files": ["a.py"], "verify": None},
    }}
    findings = run_peer_review(plan)  # darf nicht werfen
    assert any(f["check"] == "verify" for f in findings)


# ─── R13-08 ──────────────────────────────────────────────────────────────────

def test_apply_findings_removes_all_phantom_dependencies():
    from plan_follow.plan_peer_review import apply_findings, run_peer_review

    plan = {"plan_id": "x", "goal": "g", "tasks": {
        "T1": {"id": "T1", "name": "a", "files": ["a.py"],
               "verify": "test -f a.py", "depends_on": ["ghost1", "ghost2"]},
        "T2": {"id": "T2", "name": "b", "files": ["b.py"], "verify": "test -f b.py"},
    }}
    findings = run_peer_review(plan)
    updated = apply_findings(plan, findings)
    assert updated["tasks"]["T1"]["depends_on"] == []
    remaining = [f for f in run_peer_review(updated) if f["severity"] == "critical"]
    assert remaining == [], f"kritische Findings ueberleben den Auto-Fix: {remaining}"


# ─── R13-09 ──────────────────────────────────────────────────────────────────

def _roundtrip_plan():
    return {
        "plan_id": "2026-12-02-rt",
        "goal": "Roundtrip",
        "created": "2026-12-02T00:00:00",
        "current_task": "T1",
        "tasks": {
            "T1": {"id": "T1", "name": "alpha", "status": "completed",
                   "files": ["a.py"], "verify": "pytest -q", "depends_on": [],
                   "review_profile": "unit-test"},
            "T2": {"id": "T2", "name": "beta", "status": "blocked",
                   "files": ["b.py"], "verify": "make test", "depends_on": ["T1"],
                   "review_profile": "none"},
            "T3": {"id": "T3", "name": "gamma | pipe", "status": "aborted",
                   "files": [], "verify": "", "depends_on": [],
                   "review_profile": "none"},
            "T4": {"id": "T4", "name": "delta", "status": "pending",
                   "files": [], "verify": "", "depends_on": [],
                   "review_profile": "none"},
        },
        "parallel_groups": {},
    }


def test_markdown_roundtrip_keeps_all_tasks_and_columns():
    plan = _roundtrip_plan()
    md = plan_sync.export_to_markdown(plan)
    back = plan_sync.import_from_markdown(md)
    assert back is not None
    assert sorted(back["tasks"]) == ["T1", "T2", "T3", "T4"]
    assert back["tasks"]["T2"]["status"] == "blocked"
    assert back["tasks"]["T2"]["files"] == ["b.py"]
    assert back["tasks"]["T2"]["verify"] == "make test"
    assert back["tasks"]["T2"]["depends_on"] == ["T1"]
    assert back["tasks"]["T1"]["review_profile"] == "unit-test"
    assert back["tasks"]["T3"]["name"] == "gamma | pipe"


def test_import_accepts_legacy_table_without_verify_column():
    md = "\n".join([
        "# Alt",
        "",
        "| ID | Name | Status | Files | Review |",
        "|----|------|--------|-------|--------|",
        "| T1 | alt | 🚫 blocked | `a.py` | none |",
    ])
    back = plan_sync.import_from_markdown(md)
    assert back["tasks"]["T1"]["status"] == "blocked"
    assert back["tasks"]["T1"]["files"] == ["a.py"]


# ─── R13-10 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line,expected", [
    ("TOTAL                20049    805    96%", (96.0, 19244, 20049)),
    ("TOTAL      100      5    95%", (95.0, 95, 100)),
    ("TOTAL  20,049  805  96%", (96.0, 19244, 20049)),
])
def test_parse_total_line_reads_real_coverage_output(line, expected):
    assert plan_coverage._parse_total_line(line) == expected


def test_parse_total_line_ignores_other_output():
    assert plan_coverage._parse_total_line("12 passed in 3.4s") is None


# ─── R13-14 ──────────────────────────────────────────────────────────────────

def test_module_assignment_reaches_state():
    plan_core._active_plan_id = "r13-direct"
    try:
        assert STATE.active_plan_id == "r13-direct"
        assert plan_core._active_plan_id == "r13-direct"
        plan_core._active_plan = {"plan_id": "r13-direct", "tasks": {}}
        assert STATE.active_plan == {"plan_id": "r13-direct", "tasks": {}}
    finally:
        STATE.active_plan = None
        STATE.active_plan_id = None


def test_other_module_attributes_stay_plain(monkeypatch):
    monkeypatch.setattr(plan_core, "PLANS_DIR", "/tmp/r13-plans-check")
    assert plan_core.PLANS_DIR == "/tmp/r13-plans-check"


# ─── R13-17 ──────────────────────────────────────────────────────────────────

def test_sync_to_github_survives_empty_gh_output(monkeypatch):
    monkeypatch.setattr(plan_sync, "_check_gh", lambda: True)
    monkeypatch.setattr(plan_sync, "_run_gh", lambda *a, **k: {"success": True, "data": None})
    plan = _roundtrip_plan()
    result = plan_sync.sync_to_github(plan, repo="acme/repo")
    assert result["success"] is True
    assert result["created"] == 4
    assert all(r["url"] == "" for r in result["results"])


# ─── R13-22 ──────────────────────────────────────────────────────────────────

def test_abort_current_task_advances_to_next():
    plan_id = plan_core.create_plan(
        "abort advance",
        _tasks(("p1", "erster", [], "test -f p1"),
               ("p2", "zweiter", [], "test -f p2"),
               ("p3", "dritter", [], "test -f p3")),
    )
    assert plan_id
    assert plan_core.set_active_plan(plan_id)
    assert plan_core.get_current_task()["task_id"] == "p1"

    result = plan_core.abort_plan("p1")
    assert result["status"] == "aborted"

    current = plan_core.get_current_task()
    assert current is not None, "nach dem Abbruch ist kein Task mehr aktiv"
    assert current["task_id"] == "p2"
    done = plan_core.complete_task("p2")
    assert done["status"] == "completed"
    assert done["next_task"] == "p3"


def test_abort_current_task_respects_dependencies():
    plan_id = plan_core.create_plan(
        "abort deps",
        _tasks(("p1", "erster", [], "test -f p1"),
               ("p2", "zweiter", [], "test -f p2", {"depends_on": ["p1"]}),
               ("p3", "dritter", [], "test -f p3")),
    )
    assert plan_core.set_active_plan(plan_id)
    plan_core.abort_plan("p1")
    current = plan_core.get_current_task()
    assert current is not None and current["task_id"] == "p3", (
        "p2 haengt an einem abgebrochenen Task und darf nicht aktiv werden"
    )
