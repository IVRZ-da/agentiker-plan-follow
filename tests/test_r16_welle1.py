"""R16 Welle 1 — Regressionstests für B1 (Boolean-Truthiness) und B2/B9 (files/Pathspec).

Beide P1-Befunde der Runde 16 (2026-12-13):
  B1  ``skip_review="false"`` (String) ist truthy und öffnete das Review-Gate,
      ``auto_commit="false"`` committete.
  B2  ``create_plan`` speicherte ``files`` verbatim; ein String wurde später
      zeichenweise an ``git add`` gegeben, "." staged den ganzen Worktree.
  B9  ``files=["*"]`` als git-Pathspec committete den ganzen Baum.
"""
import json
import subprocess
from pathlib import Path

import pytest
from plan_follow import plan_core, plan_todo
from plan_follow.tools import task as task_mod


def _create(goal: str, tasks: list, **kwargs) -> dict:
    return json.loads(task_mod.plan_create_tool({"goal": goal, "tasks": tasks, **kwargs}))


def _complete(**kwargs) -> dict:
    return json.loads(task_mod.plan_complete_tool(kwargs))


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "probe@local")
    _git(repo, "config", "user.name", "probe")
    (repo / ".env").write_text("SECRET=hunter2\n")
    (repo / "src" / "a.py").write_text("print(1)\n")
    (repo / "probe.txt").write_text("1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "initial")
    return repo


# ── B1: Boolean-Flags ────────────────────────────────────────────────────────

def test_truthiness_skip_review_string_false_blockt():
    _create("gate probe", [{"id": "a", "name": "A", "files": [], "verify": "",
                            "review_profile": "unit-test"}])
    ohne = _complete(task_id="a")
    assert "error" in ohne, ohne
    assert "Review not passed" in ohne["error"]

    # Der eigentliche Befund: String "false" darf das Gate nicht öffnen.
    mit_false = _complete(task_id="a", skip_review="false")
    assert "error" in mit_false, mit_false
    assert "Review not passed" in mit_false["error"]

    # Gegenprobe: echtes True überspringt das Gate.
    mit_true = _complete(task_id="a", skip_review=True)
    assert mit_true.get("status") == "completed", mit_true


def test_truthiness_auto_commit_string_false_committet_nicht(tmp_path):
    repo = _make_repo(tmp_path)
    head = _head(repo)
    _create("commit probe", [{"id": "a", "name": "A", "files": ["probe.txt"],
                              "verify": "", "review_profile": "none"}],
            repo=str(repo))
    (repo / "probe.txt").write_text("2\n")

    out = _complete(task_id="a", skip_review=True, auto_commit="false")
    assert out.get("status") == "completed", out
    assert _head(repo) == head, "auto_commit='false' hat trotzdem committet"


def test_truthiness_auto_commit_true_committet(tmp_path):
    repo = _make_repo(tmp_path)
    head = _head(repo)
    _create("commit probe", [{"id": "a", "name": "A", "files": ["probe.txt"],
                              "verify": "", "review_profile": "none"}],
            repo=str(repo))
    (repo / "probe.txt").write_text("3\n")

    out = _complete(task_id="a", skip_review=True, auto_commit=True)
    assert out.get("status") == "completed", out
    assert _head(repo) != head
    assert "probe.txt" in _git(repo, "show", "--stat", "--oneline", "HEAD")


def test_truthiness_plan_todo_merge_string_false_liest():
    _create("todo probe", [{"id": "a", "name": "A", "files": [], "verify": "",
                            "review_profile": "none"}])
    out = json.loads(plan_todo.plan_todo_tool(
        {"todos": [{"id": "a", "status": "completed"}], "merge": "false"}
    ))
    # Read-Modus: nichts wird abgeschlossen.
    assert out["summary"]["completed"] == 0, out


# ── B2/B9: files-Normalisierung und Pathspec-Guard ───────────────────────────

def test_files_string_wird_zu_liste():
    created = _create("files probe", [{"id": "a", "name": "A", "files": "src/a.py",
                                       "verify": "", "review_profile": "none"}])
    plan = plan_core._load_plan(created["plan_id"])
    assert plan["tasks"]["a"]["files"] == ["src/a.py"]


def test_files_string_in_subtasks_wird_zu_liste():
    created = _create("subtask probe", [
        {"id": "c", "name": "C", "files": [], "verify": "", "review_profile": "none",
         "subtasks": [{"id": "c1", "name": "C1", "files": "src/a.py"}]},
    ])
    plan = plan_core._load_plan(created["plan_id"])
    assert plan["tasks"]["c"]["subtasks"][0]["files"] == ["src/a.py"]


def test_files_string_committet_keine_fremde_datei(tmp_path):
    """Der Originalbefund: files="src/a.py" zog .env in den Commit."""
    repo = _make_repo(tmp_path)
    head = _head(repo)
    _create("files string probe", [{"id": "a", "name": "A", "files": "src/a.py",
                                    "verify": "", "review_profile": "none"}],
            repo=str(repo))
    (repo / ".env").write_text("SECRET=hunter2\nEXTRA=leak\n")
    (repo / "src" / "a.py").write_text("print(2)\n")

    out = _complete(task_id="a", skip_review=True, auto_commit=True)
    assert out.get("status") == "completed", out
    assert _head(repo) != head, "erwartet: nur src/a.py wird committet"
    stat = _git(repo, "show", "--stat", "--oneline", "HEAD")
    assert ".env" not in stat, stat
    assert "src/a.py" in stat, stat


@pytest.mark.parametrize("files", [["*"], ["."], [":"], [":(glob)*"]])
def test_pathspec_magic_wird_abgewiesen(tmp_path, files):
    repo = _make_repo(tmp_path)
    head = _head(repo)
    _create("pathspec probe", [{"id": "a", "name": "A", "files": files,
                                "verify": "", "review_profile": "none"}],
            repo=str(repo))
    (repo / ".env").write_text("SECRET=changed\n")

    out = _complete(task_id="a", skip_review=True, auto_commit=True)
    assert _head(repo) == head, f"Pathspec {files} hat committet: " + _git(
        repo, "show", "--stat", "--oneline", "HEAD"
    )
    commit_info = out.get("auto_commit") or {}
    assert commit_info.get("status") == "failed", out
    results = commit_info.get("results") or []
    assert any("ungueltiger Pfad" in (r.get("message") or "") for r in results), out
