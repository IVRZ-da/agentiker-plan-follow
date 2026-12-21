"""Tests fuer plan_stage_bridge.py (Phase 1: Bruecke plan_follow -> agentiker-stage)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from plan_follow import plan_stage_bridge as bridge

ROOT = Path(__file__).resolve().parents[1]


def _commit_file(repo: Path, name: str, text: str) -> str:
    env = {"PATH": "/usr/bin:/bin"}
    (repo / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", name], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", name], cwd=repo, check=True, env=env)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def _git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"PATH": "/usr/bin:/bin"}
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, env=env)
    (repo / "a.py").write_text("print('a')\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.py"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, env=env)
    return repo


@pytest.fixture(autouse=True)
def _isolate_stage_data(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    return tmp_path / "stage-data"


def _task(**kw):
    task = {
        "id": "t1",
        "name": "Fix bridge",
        "kind": "fix",
        "files": ["/home/jo/dev/plugins/plan_follow/plan_core.py"],
        "verify": "pytest -q",
    }
    task.update(kw)
    return task


def _state(**kw):
    state = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="g", files=["a.py"], verify="pytest -q",
    )
    state.update(kw)
    return state


# ─── Grade-Mapping ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("task", "expected"),
    [
        ({"kind": "feature"}, "M"),
        ({"kind": "fix"}, "M"),
        ({"kind": "bugfix"}, "M"),
        ({"kind": "refactor"}, "M"),
        ({"kind": "refactoring"}, "M"),
        ({"kind": "code"}, "M"),
        ({"kind": "implementation"}, "M"),
        ({"kind": "test"}, "M"),
        ({"kind": "testing"}, "M"),
        ({"review_profile": "unit-test"}, "M"),
        ({"review_profile": "api-route"}, "M"),
        ({"review_profile": "ui-component"}, "M"),
        ({"review_profile": "security"}, "M"),
        ({"kind": "fix", "review_profile": "unit-test"}, "M"),
        ({"kind": "release"}, "L"),
        ({"kind": "deploy"}, "L"),
        ({"kind": "infrastructure"}, "L"),
        ({"kind": "fix", "review_profile": "full"}, "L"),
        ({"review_profile": "full"}, "L"),
        ({"kind": "docs"}, "S"),
        ({"kind": "research"}, "S"),
        ({"review_profile": "none"}, "S"),
        ({"review_profile": "code-intel"}, "S"),
        ({}, "S"),
    ],
)
def test_grade_for_task_mapping(task, expected):
    assert bridge.grade_for_task(task) == expected


def test_grade_for_task_ignores_case_and_whitespace():
    assert bridge.grade_for_task({"kind": " Fix "}) == "M"
    assert bridge.grade_for_task({"review_profile": " FULL "}) == "L"


def test_grade_for_task_tolerates_non_mapping_values():
    assert bridge.grade_for_task({"kind": None, "review_profile": None}) == "S"


# ─── Code-/Opt-out-Regel ─────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "kind",
    [
        "docs", "documentation", "research", "analysis", "spec", "ops",
        "review", "plan", "report", "DOCS", " Research ",
    ],
)
def test_is_code_task_off_kinds_are_never_stage(kind):
    task = _task(kind=kind)  # hat files+verify -> trotzdem aus
    assert bridge.is_code_task(task) is False
    assert bridge.ensure_stage_state("plan1", task) is None


def test_is_code_task_stage_flag_false_disables():
    assert bridge.is_code_task(_task(stage=False)) is False
    assert bridge.is_code_task(_task(kind="release", stage=False)) is False


@pytest.mark.parametrize(
    "kind", ["feature", "fix", "bugfix", "refactor", "release", "deploy", "infrastructure"],
)
def test_is_code_task_code_kinds_always_on(kind):
    assert bridge.is_code_task(_task(kind=kind, verify="", files=[])) is True


def test_is_code_task_unknown_kind_requires_verify():
    assert bridge.is_code_task({"id": "t1", "kind": None, "verify": "pytest -q"}) is True
    assert bridge.is_code_task({"id": "t1", "kind": None, "verify": ""}) is False
    assert bridge.is_code_task({"id": "t1", "kind": None, "files": ["a.py"]}) is False
    assert bridge.is_code_task({"id": "t1", "kind": "chore", "verify": "make"}) is True
    assert bridge.is_code_task({"id": "t1", "kind": "chore"}) is False


def test_is_code_task_non_dict_false():
    assert bridge.is_code_task(None) is False
    assert bridge.is_code_task("fix") is False


# ─── Pfade ───────────────────────────────────────────────────────────────────

def test_stage_state_path_layout(_isolate_stage_data):
    path = bridge.stage_state_path("2026-12-20-plan", "p1a")
    assert path == _isolate_stage_data / "2026-12-20-plan" / "p1a" / "state.json"
    assert bridge.stage_task_dir("2026-12-20-plan", "p1a") == path.parent


def test_stage_state_path_manual_scope(_isolate_stage_data):
    assert bridge.stage_state_path(None, "t1") == _isolate_stage_data / "manual" / "t1" / "state.json"
    assert bridge.stage_state_path("", "t1") == _isolate_stage_data / "manual" / "t1" / "state.json"


@pytest.mark.parametrize(
    ("plan_id", "task_id"),
    [
        ("../evil", "t1"),
        ("plan/1", "t1"),
        ("plan1", "a/b"),
        ("plan1", ".."),
        ("plan1", "."),
        ("plan1", "a\\b"),
        ("plan1", " "),
    ],
)
def test_stage_state_path_rejects_bad_ids(plan_id, task_id):
    with pytest.raises(bridge.StageBridgeError):
        bridge.stage_state_path(plan_id, task_id)


def test_validate_ids_allows_none_and_empty():
    bridge.validate_ids(None, None)
    bridge.validate_ids("", "")
    bridge.validate_ids("plan-1", "t.1")


def test_stage_data_dir_env_override(_isolate_stage_data):
    assert bridge.stage_data_dir() == _isolate_stage_data


def test_stage_data_dir_hermes_home_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("STAGE_GATE_DATA_DIR", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hh"))
    assert bridge.stage_data_dir() == tmp_path / "hh" / "plugin-data" / "agentiker-stage"


def test_stage_data_dir_home_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("STAGE_GATE_DATA_DIR", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert bridge.stage_data_dir() == tmp_path / "home" / ".hermes" / "plugin-data" / "agentiker-stage"


# ─── State-Schema ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("grade", "stages"),
    [
        ("S", ["implement", "verify"]),
        ("M", ["understand", "implement", "verify", "review"]),
        ("L", ["understand", "design", "implement", "verify", "review", "release"]),
    ],
)
def test_build_initial_state_grades(grade, stages):
    state = bridge.build_initial_state("plan1", "t1", grade=grade)
    assert state["grade"] == grade
    assert state["stages"] == stages
    assert state["stage"] == stages[0]


def test_build_initial_state_fields():
    state = bridge.build_initial_state(
        "plan1", " t1 ", grade="m", goal="Fix X", files=["a.py", " b.py", ""],
        globs=["*.py"], verify="pytest -q", repo="/repo", base_head="abc123",
    )
    assert state["version"] == bridge.STATE_VERSION == 1
    assert state["task_id"] == "t1"
    assert state["plan_id"] == "plan1"
    assert state["grade"] == "M"
    assert state["status"] == "active"
    assert state["goal"] == "Fix X"
    assert state["files"] == ["a.py", " b.py"]
    assert state["globs"] == ["*.py"]
    assert state["verify"] == "pytest -q"
    assert state["repo"] == "/repo"
    assert state["base_head"] == "abc123"
    assert state["gates"] == {}
    assert state["stale"] is False
    assert state["stale_reason"] is None
    assert state["reviews"] == []
    assert len(state["history"]) == 1
    entry = state["history"][0]
    assert entry["by"] == "start"
    assert entry["from"] is None
    assert entry["to"] == "understand"
    assert entry["reason"] is None
    assert state["created_at"] == state["updated_at"]
    assert str(state["created_at"]).endswith("Z")


def test_build_initial_state_none_plan_is_null():
    state = bridge.build_initial_state(None, "t1", grade="S")
    assert state["plan_id"] is None


def test_build_initial_state_defaults_are_empty_strings_and_lists():
    state = bridge.build_initial_state("plan1", "t1")
    assert state["grade"] == "M"
    assert state["goal"] == ""
    assert state["files"] == []
    assert state["globs"] == []
    assert state["verify"] == ""
    assert state["repo"] == ""
    assert state["base_head"] is None


def test_build_initial_state_rejects_unknown_grade():
    with pytest.raises(bridge.StageBridgeError):
        bridge.build_initial_state("plan1", "t1", grade="XL")


def test_build_initial_state_rejects_empty_task_id():
    with pytest.raises(bridge.StageBridgeError):
        bridge.build_initial_state("plan1", "  ")


def test_build_initial_state_normalizes_string_files():
    state = bridge.build_initial_state("plan1", "t1", files="a.py")  # type: ignore[arg-type]
    assert state["files"] == ["a.py"]


def test_validate_state_rejects_broken_states():
    base = _state()
    for broken in (
        "kein dict",
        {k: v for k, v in base.items() if k == "task_id"},
        {**base, "grade": "XL"},
        {**base, "status": "weird"},
        {**base, "stages": ["nur", "zwei"]},
        {**base, "stage": "nicht-da"},
        {**base, "files": "a.py"},
        {**base, "globs": "*.py"},
        {**base, "gates": []},
        {**base, "history": {}},
        {**base, "base_head": 123},
        {**base, "task_id": ""},
        {**base, "plan_id": "../evil"},
    ):
        with pytest.raises(bridge.StageBridgeError):
            bridge.validate_state(broken)


# ─── Lesen / Schreiben ───────────────────────────────────────────────────────

def test_read_stage_state_missing_is_none(_isolate_stage_data):
    assert bridge.read_stage_state("plan1", "t1") is None


def test_save_and_read_roundtrip(_isolate_stage_data):
    state = _state()
    path = bridge.save_stage_state(state)
    assert path == _isolate_stage_data / "plan1" / "t1" / "state.json"
    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["task_id"] == "t1"
    assert bridge.read_stage_state("plan1", "t1") == state
    assert sorted(p.name for p in path.parent.iterdir()) == [".lock", "state.json"]


def test_read_stage_state_corrupt_json_raises(_isolate_stage_data):
    path = bridge.stage_state_path("plan1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ kaputt", encoding="utf-8")
    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state("plan1", "t1")


def test_read_stage_state_non_dict_raises(_isolate_stage_data):
    path = bridge.stage_state_path("plan1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(bridge.StageBridgeError):
        bridge.read_stage_state("plan1", "t1")


def test_save_stage_state_invalid_raises(_isolate_stage_data):
    state = _state()
    del state["task_id"]
    with pytest.raises(bridge.StageBridgeError):
        bridge.save_stage_state(state)


def test_guard_blocks_production_plugin_data():
    if not bridge.guard_enabled():
        pytest.skip("Test-Guard nicht aktiv")
    target = bridge._PROTECTED_PLUGIN_DATA / "agentiker-stage" / "plan1" / "t1" / "state.json"
    with pytest.raises(RuntimeError, match="Write-Guard aktiv"):
        bridge._assert_writable(target)


def test_ensure_stage_state_guard_before_mkdir(tmp_path, monkeypatch):
    if not bridge.guard_enabled():
        pytest.skip("Test-Guard nicht aktiv")
    monkeypatch.delenv("STAGE_GATE_DATA_DIR", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(bridge._PROTECTED_PLUGIN_DATA.parent))
    with pytest.raises(RuntimeError, match="Write-Guard aktiv"):
        bridge.ensure_stage_state("plan1", _task())


# ─── ensure_stage_state ──────────────────────────────────────────────────────

def test_ensure_stage_state_creates_for_code_task(_isolate_stage_data):
    state = bridge.ensure_stage_state("plan1", _task(), repo=str(ROOT))
    assert state is not None
    assert state["grade"] == "M"
    assert state["plan_id"] == "plan1"
    assert state["task_id"] == "t1"
    assert state["goal"] == "Fix bridge"
    assert state["files"] == ["plan_core.py"]
    assert state["verify"] == "pytest -q"
    assert state["repo"] == str(ROOT)
    assert bridge.read_stage_state("plan1", "t1") == state
    assert (bridge.stage_task_dir("plan1", "t1") / "BRIEFING.md").is_file()


def test_ensure_stage_state_is_idempotent(_isolate_stage_data):
    first = bridge.ensure_stage_state("plan1", _task(), repo=str(ROOT))
    path = bridge.stage_state_path("plan1", "t1")
    before = path.read_text(encoding="utf-8")
    second = bridge.ensure_stage_state(
        "plan1", _task(verify="anderer befehl", files=["x.py"]), repo=str(ROOT)
    )
    assert second == first
    assert path.read_text(encoding="utf-8") == before


def test_ensure_stage_state_keeps_existing_status(_isolate_stage_data):
    state = _state(status="done", stage="review")
    bridge.save_stage_state(state)
    again = bridge.ensure_stage_state("plan1", _task())
    assert again["status"] == "done"


def test_ensure_stage_state_uses_git_head(tmp_path, monkeypatch):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    expected_repo = str(repo_dir.resolve())
    monkeypatch.setattr(
        bridge, "_git_head", lambda repo: "deadbeef" if repo == expected_repo else None
    )
    state = bridge.ensure_stage_state("plan1", _task(), repo=str(repo_dir))
    assert state is not None
    assert state["base_head"] == "deadbeef"
    assert state["repo"] == expected_repo


def test_ensure_stage_state_skips_without_resolvable_repo(_isolate_stage_data):
    task = _task(files=["relative/a.py"], verify="pytest -q")
    assert bridge.resolve_repo("", task) == ""
    assert bridge.ensure_stage_state("plan1", task) is None
    assert bridge.read_stage_state("plan1", "t1") is None
    assert not bridge.stage_state_path("plan1", "t1").parent.exists()


def test_resolve_repo_from_absolute_declared_file(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[str(repo / "a.py")], repo="")
    assert bridge.resolve_repo("", task) == str(repo)


def test_resolve_repo_from_verify_cd(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[], verify=f"cd {repo} && exit 0")
    assert bridge.resolve_repo("", task) == str(repo)


def test_resolve_repo_prefers_explicit_argument(tmp_path):
    repo = _git_repo(tmp_path)
    explizit = tmp_path / "explizit"
    explizit.mkdir()
    assert bridge.resolve_repo(str(explizit), _task(files=[str(repo / "a.py")])) == str(explizit.resolve())


def test_resolve_repo_ignoriert_nicht_existierenden_expliziten_pfad(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[str(repo / "a.py")])
    assert bridge.resolve_repo("/gibt/es/nicht", task) == str(repo)


def test_resolve_repo_macht_relativen_expliziten_pfad_absolut(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert bridge.resolve_repo("repo", _task(files=[])) == str(repo.resolve())


def test_resolve_repo_quoted_cd_mit_leerzeichen_und_prefix(tmp_path):
    repo = tmp_path / "re po"
    (repo / ".git").mkdir(parents=True)
    task = _task(files=[], verify=f"set -e; cd \"{repo}\" && exit 0")
    assert bridge.resolve_repo("", task) == str(repo.resolve())


def test_resolve_repo_unbekannter_benutzer_ist_none(tmp_path):
    task = _task(files=["~gibtesnicht_xyz/a.py"], verify="")
    assert bridge.resolve_repo("", task) == ""


def test_resolve_repo_empty_when_nothing_resolvable(_isolate_stage_data):
    assert bridge.resolve_repo("", _task(files=["rel/a.py"], verify="pytest -q")) == ""


def test_ensure_stage_state_normalisiert_absolute_pfade_und_legt_briefing_an(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[str(repo / "a.py")], repo="")
    state = bridge.ensure_stage_state("plan1", task)
    assert state is not None
    assert state["repo"] == str(repo)
    assert state["files"] == ["a.py"]
    assert state["base_head"]
    briefing = bridge.stage_task_dir("plan1", "t1") / "BRIEFING.md"
    assert briefing.is_file()
    assert "t1" in briefing.read_text(encoding="utf-8")


def test_ensure_stage_state_repariert_legacy_state_vor_gruenem_gate(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=[str(repo / "a.py")], verify="pytest -q",
    )
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state("plan1", _task(files=[str(repo / "a.py")], repo=""))
    assert state is not None
    assert state["repo"] == str(repo)
    assert state["files"] == ["a.py"]
    assert state["base_head"]
    assert state["history"][-1]["by"] == "repair"


def test_ensure_stage_state_repariert_nach_datei_gate_und_rechnet_fingerprint_neu(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=[str(repo / "a.py")], verify="pytest -q",
    )
    legacy["gates"] = {"understand": {"status": "pass", "fingerprint": "alterfingerprint"}}
    legacy["gate_fingerprint"] = "alterfingerprint"
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state("plan1", _task(files=[str(repo / "a.py")], repo=""))
    assert state is not None
    assert state["repo"] == str(repo)
    assert state["files"] == ["a.py"]
    assert state["gate_fingerprint"] != "alterfingerprint"
    assert state["gates"]["understand"]["fingerprint"] == state["gate_fingerprint"]
    assert state["history"][-1]["by"] == "repair"


@pytest.mark.parametrize("gate", ["implement", "verify", "review", "release"])
def test_ensure_stage_state_repariert_nicht_nach_repo_gate(gate, tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=[str(repo / "a.py")], verify="pytest -q",
    )
    legacy["gates"] = {gate: {"status": "pass"}}
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state("plan1", _task(files=[str(repo / "a.py")], repo=""))
    assert state is not None
    assert state["repo"] == ""
    assert state["files"] == [str(repo / "a.py")]


def test_repair_nutzt_task_repo(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=["a.py"], verify="pytest -q",
    )
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state("plan1", _task(files=["a.py"], repo=str(repo)), repo="")
    assert state is not None
    assert state["repo"] == str(repo)


def test_repair_ersetzt_veraltetes_state_repo_durch_argument(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo=str(tmp_path / "gone"),
        files=["a.py"], verify="pytest -q",
    )
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state(
        "plan1", _task(files=["a.py"], repo=""), repo=str(repo)
    )
    assert state is not None
    assert state["repo"] == str(repo)
    assert state["history"][-1]["by"] == "repair"


def test_blockade_hinweis_nennt_neue_opt_out_kinds():
    state = bridge.build_initial_state("p", "t1", grade="M", repo="/r", files=[], verify="true")
    text = bridge.stage_block_reason(state)
    assert text is not None
    assert "review/plan/report" in text


def _plan_task(tid: str, status: str) -> dict:
    return {
        "id": tid, "name": f"Task {tid}", "status": status, "kind": "fix",
        "files": ["a.py"], "verify": "pytest -q",
    }


def test_ensure_stage_state_pending_fuer_nicht_aktuellen_task(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path)
    plan = {
        "current_task": "t1",
        "tasks": {
            "t1": _plan_task("t1", "in_progress"),
            "t2": _plan_task("t2", "pending"),
        },
    }
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan)
    s1 = bridge.ensure_stage_state("plan1", _task(id="t1", files=[str(repo / "a.py")], repo=""))
    s2 = bridge.ensure_stage_state("plan1", _task(id="t2", files=[str(repo / "a.py")], repo=""))
    assert s1 is not None and s1["status"] == "active" and s1["base_head"]
    assert s2 is not None and s2["status"] == "pending" and s2["base_head"] is None


def test_activate_plan_aktiviert_folgetask_demotiert_vorgaenger(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path)
    plan = {
        "current_task": "t1",
        "tasks": {
            "t1": _plan_task("t1", "in_progress"),
            "t2": _plan_task("t2", "pending"),
        },
    }
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan)
    bridge.ensure_stage_state("plan1", _task(id="t1", files=["a.py"], repo=str(repo)))
    bridge.ensure_stage_state("plan1", _task(id="t2", files=["a.py"], repo=str(repo)))
    old_t1_head = bridge.read_stage_state("plan1", "t1")["base_head"]

    new_head = _commit_file(repo, "b.py", "print('b')\n")
    plan2 = {
        "current_task": "t2",
        "tasks": {
            "t1": _plan_task("t1", "completed"),
            "t2": _plan_task("t2", "in_progress"),
        },
    }
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan2)
    assert bridge.activate_plan("plan1", repo=str(repo)) == ["t2"]
    s1 = bridge.read_stage_state("plan1", "t1")
    s2 = bridge.read_stage_state("plan1", "t2")
    assert s1["status"] == "pending" and s1["base_head"] is None
    assert s1["history"][-1]["by"] == "lifecycle"
    assert s2["status"] == "active"
    assert s2["base_head"] == new_head and s2["base_head"] != old_t1_head
    assert s2["history"][-1]["by"] == "activate"

    before = bridge.stage_state_path("plan1", "t2").read_text(encoding="utf-8")
    assert bridge.activate_plan("plan1", repo=str(repo)) == ["t2"]
    assert bridge.stage_state_path("plan1", "t2").read_text(encoding="utf-8") == before


def test_activate_plan_refresht_legacy_base_head_nach_understand(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path)
    plan = {"current_task": "t1", "tasks": {"t1": _plan_task("t1", "in_progress")}}
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan)
    state = bridge.ensure_stage_state("plan1", _task(files=["a.py"], repo=str(repo)))
    old_head = state["base_head"]
    state["gates"] = {"understand": {"status": "pass", "fingerprint": "alt"}}
    state["gate_fingerprint"] = "alt"
    bridge.save_stage_state(state)

    new_head = _commit_file(repo, "b.py", "print('b')\n")
    bridge.activate_plan("plan1", repo=str(repo))
    fresh = bridge.read_stage_state("plan1", "t1")
    assert fresh["base_head"] == new_head and new_head != old_head
    assert fresh["gate_fingerprint"] != "alt"
    assert fresh["gates"]["understand"]["fingerprint"] == fresh["gate_fingerprint"]
    assert fresh["history"][-1]["by"] == "activate"


def test_activate_plan_refresht_nicht_nach_implement_gate(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path)
    plan = {"current_task": "t1", "tasks": {"t1": _plan_task("t1", "in_progress")}}
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan)
    state = bridge.ensure_stage_state("plan1", _task(files=["a.py"], repo=str(repo)))
    old_head = state["base_head"]
    state["gates"] = {"implement": {"status": "pass", "fingerprint": "fp"}}
    state["gate_fingerprint"] = "fp"
    bridge.save_stage_state(state)
    _commit_file(repo, "b.py", "print('b')\n")
    bridge.activate_plan("plan1", repo=str(repo))
    fresh = bridge.read_stage_state("plan1", "t1")
    assert fresh["base_head"] == old_head
    assert fresh["gate_fingerprint"] == "fp"


def test_pending_state_blockade_und_metrics():
    from plan_follow.plan_stage.state import status_metrics

    pending = bridge.build_initial_state("p", "t1", grade="M", status="pending")
    assert pending["status"] == "pending"
    text = bridge.stage_block_reason(pending)
    assert text is not None and "pending" in text
    metrics = status_metrics([pending, {"status": "active"}])
    assert metrics["pending"] == 1 and metrics["active"] == 1 and metrics["tasks"] == 2


def test_activate_plan_verschiebt_base_head_nicht_bei_wip_commit(tmp_path, monkeypatch):
    from plan_follow.plan_stage.state import active_pointer

    repo = _git_repo(tmp_path)
    plan = {"current_task": "t1", "tasks": {"t1": _plan_task("t1", "in_progress")}}
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan)
    state = bridge.ensure_stage_state("plan1", _task(files=["a.py"], repo=str(repo)))
    state["session_id"] = "sess-alt"
    bridge.save_stage_state(state)
    bridge.activate_plan("plan1", repo=str(repo))
    h0 = bridge.read_stage_state("plan1", "t1")["base_head"]
    assert bridge.read_stage_state("plan1", "t1")["history"][-1]["by"] == "activate"
    ptr = json.loads(active_pointer().read_text(encoding="utf-8"))
    assert ptr["task_id"] == "t1"

    _commit_file(repo, "b.py", "print('b')\n")
    bridge.activate_plan("plan1", repo=str(repo))
    fresh = bridge.read_stage_state("plan1", "t1")
    assert fresh["base_head"] == h0
    assert sum(1 for h in fresh["history"] if h.get("by") == "activate") == 1

    # Wechsel auf t2: t1 wird pending (session_id geleert), Pointer zeigt auf t2
    plan2 = {
        "current_task": "t2",
        "tasks": {
            "t1": _plan_task("t1", "completed"),
            "t2": _plan_task("t2", "in_progress"),
        },
    }
    bridge.ensure_stage_state("plan1", _task(id="t2", files=["a.py"], repo=str(repo)))
    monkeypatch.setattr(bridge, "_load_plan_safe", lambda _pid: plan2)
    bridge.activate_plan("plan1", repo=str(repo))
    s1 = bridge.read_stage_state("plan1", "t1")
    s2 = bridge.read_stage_state("plan1", "t2")
    assert s1["status"] == "pending" and "session_id" not in s1
    assert s2["status"] == "active" and s2["base_head"] is not None
    ptr = json.loads(active_pointer().read_text(encoding="utf-8"))
    assert ptr == {"plan_id": "plan1", "task_id": "t2"}


def test_stage_gate_pending_schlaegt_fehl(_isolate_stage_data):
    from plan_follow.plan_stage.tool import stage_tool

    state = bridge.build_initial_state("plan1", "t1", grade="M", status="pending")
    bridge.save_stage_state(state)
    out = json.loads(stage_tool({"op": "gate", "task_id": "t1", "plan_id": "plan1"}))
    assert out["ok"] is False
    assert "pending" in out["error"]


def test_repair_idempotent_und_briefing_neu(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=[str(repo / "a.py")], verify="pytest -q",
    )
    folder = bridge.stage_task_dir("plan1", "t1")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "BRIEFING.md").write_text("ALT\n", encoding="utf-8")
    bridge.save_stage_state(legacy)

    first = bridge.ensure_stage_state("plan1", _task(files=[str(repo / "a.py")], repo=""))
    assert first is not None and first["repo"] == str(repo)
    text = (folder / "BRIEFING.md").read_text(encoding="utf-8")
    assert text != "ALT\n" and str(repo) in text

    path = bridge.stage_state_path("plan1", "t1")
    before = path.read_text(encoding="utf-8")
    second = bridge.ensure_stage_state("plan1", _task(files=[str(repo / "a.py")], repo=""))
    assert path.read_text(encoding="utf-8") == before
    assert [h for h in second["history"] if h.get("by") == "repair"] == [
        h for h in first["history"] if h.get("by") == "repair"
    ]


def test_bestehendes_briefing_bleibt_ohne_reparatur(tmp_path):
    repo = _git_repo(tmp_path)
    bridge.ensure_stage_state("plan1", _task(), repo=str(repo))
    briefing = bridge.stage_task_dir("plan1", "t1") / "BRIEFING.md"
    briefing.write_text("EIGEN\n", encoding="utf-8")
    bridge.ensure_stage_state("plan1", _task(), repo=str(repo))
    assert briefing.read_text(encoding="utf-8") == "EIGEN\n"


def test_resolve_repo_mehrzeilig_und_subshell_cd(tmp_path):
    repo = _git_repo(tmp_path)
    multiline = _task(files=[], verify=f"set -e\ncd {repo}\nexit 0")
    assert bridge.resolve_repo("", multiline) == str(repo)
    subshell = _task(files=[], verify=f'test -z "$(cd {repo} && git status --porcelain)"')
    assert bridge.resolve_repo("", subshell) == str(repo)


def test_resolve_repo_task_repo_fallback_wenn_argument_ungueltig(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[], repo=str(repo), verify="")
    assert bridge.resolve_repo("/gibt/es/nicht", task) == str(repo)


def test_ensure_stage_state_nutzt_task_repo(tmp_path):
    repo = _git_repo(tmp_path)
    task = _task(files=[], repo=str(repo), verify="pytest -q")
    state = bridge.ensure_stage_state("plan1", task, repo="")
    assert state is not None
    assert state["repo"] == str(repo)


def test_ensure_stage_state_repariert_relative_files_mit_repo_argument(tmp_path):
    repo = _git_repo(tmp_path)
    legacy = bridge.build_initial_state(
        "plan1", "t1", grade="M", goal="alt", repo="",
        files=["a.py"], verify="pytest -q",
    )
    bridge.save_stage_state(legacy)
    state = bridge.ensure_stage_state("plan1", _task(files=["a.py"], repo=""), repo=str(repo))
    assert state is not None
    assert state["repo"] == str(repo)
    assert state["files"] == ["a.py"]
    briefing = bridge.stage_task_dir("plan1", "t1") / "BRIEFING.md"
    assert briefing.is_file()


def test_ensure_stage_state_unknown_kind_without_verify_is_none(_isolate_stage_data):
    task = {"id": "t1", "name": "irgendwas", "kind": None}
    assert bridge.ensure_stage_state("plan1", task) is None


def test_ensure_stage_state_requires_task_id():
    with pytest.raises(bridge.StageBridgeError):
        bridge.ensure_stage_state("plan1", {"kind": "fix"})


def test_ensure_stage_state_uses_task_id_alias(tmp_path):
    state = bridge.ensure_stage_state(
        "plan1", {"task_id": "alias1", "kind": "fix"}, repo=str(tmp_path)
    )
    assert state is not None
    assert state["task_id"] == "alias1"


def test_ensure_stage_state_rejects_bad_plan_id():
    with pytest.raises(bridge.StageBridgeError):
        bridge.ensure_stage_state("../evil", _task())


def test_git_head_none_for_non_repo(tmp_path):
    assert bridge._git_head("") is None
    assert bridge._git_head(str(tmp_path)) is None
    assert bridge._git_head(str(tmp_path / "fehlt")) is None


# ─── Summary / Banner / Blockade ─────────────────────────────────────────────

def test_stage_summary_initial_m_state():
    state = _state()
    summary = bridge.stage_summary(state)
    assert summary == {
        "task_id": "t1", "plan_id": "plan1", "grade": "M", "stage": "understand",
        "index": 1, "total": 4, "status": "active", "stale": False, "gate": "offen", "done": False,
    }
    assert bridge.next_step(state) == "gate"


def test_stage_summary_gate_pass_and_stale():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}})
    summary = bridge.stage_summary(state)
    assert summary["index"] == 2
    assert summary["gate"] == "pass"
    assert bridge.next_step(state) == "advance"

    state["stale"] = True
    assert bridge.stage_summary(state)["stale"] is True
    assert bridge.next_step(state) == "gate"


def test_stage_summary_done_and_aborted():
    done = _state(status="done", stage="review")
    assert bridge.stage_summary(done)["done"] is True
    assert bridge.next_step(done) == "done"
    aborted = _state(status="aborted")
    assert bridge.stage_summary(aborted)["done"] is False
    assert bridge.next_step(aborted) == "aborted"


def test_stage_summary_unknown_stage_and_null_gate():
    state = _state(stage="nirgendwo", gates={"implement": None})
    summary = bridge.stage_summary(state)
    assert summary["index"] == 0
    assert summary["gate"] == "offen"


def test_stage_banner_line_format():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}})
    line = bridge.stage_banner_line(state)
    assert line == (
        "[STAGE 2/4 implement] gate: pass | task: t1 | naechster: stage op=advance task_id=t1"
    )


def test_stage_banner_line_marks_stale():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}}, stale=True)
    line = bridge.stage_banner_line(state)
    assert "gate: pass STALE" in line
    assert "op=gate" in line


def test_stage_block_reason_allows_missing_done_aborted():
    assert bridge.stage_block_reason(None) is None
    assert bridge.stage_block_reason(_state(status="done", stage="review")) is None
    assert bridge.stage_block_reason(_state(status="aborted")) is None
    assert bridge.is_stage_blocking(None) is False
    assert bridge.is_stage_blocking(_state(status="done", stage="review")) is False


def test_stage_block_reason_active_initial():
    state = _state()
    reason = bridge.stage_block_reason(state)
    assert reason is not None
    assert "Stage-Gate offen" in reason
    assert "Stufe 1/4 'understand'" in reason
    assert "Gate: offen" in reason
    assert "stage(op=gate, task_id=t1, plan_id=plan1)" in reason
    assert bridge.is_stage_blocking(state) is True


def test_stage_block_reason_stale_forces_gate():
    state = _state(stage="implement", gates={"implement": {"status": "pass"}}, stale=True)
    reason = bridge.stage_block_reason(state)
    assert reason is not None
    assert "stale" in reason
    assert "stage(op=gate, task_id=t1" in reason


def test_stage_block_reason_final_stage_green_points_to_advance():
    state = bridge.build_initial_state("plan1", "t1", grade="S")
    state["stage"] = "verify"
    state["gates"] = {"verify": {"status": "pass"}}
    reason = bridge.stage_block_reason(state)
    assert reason is not None
    assert "Stufe 2/2 'verify'" in reason
    assert "stage(op=advance, task_id=t1, plan_id=plan1)" in reason


def test_stage_block_reason_manual_task_has_no_plan_id():
    state = bridge.build_initial_state(None, "t1", grade="S")
    reason = bridge.stage_block_reason(state)
    assert reason is not None
    assert "plan_id=" not in reason
    assert "stage(op=gate, task_id=t1)" in reason
