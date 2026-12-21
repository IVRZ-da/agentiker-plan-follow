"""verify-/git-Kindprozesse erben keine Python-Env des Gateway-Prozesses (0.6.6).

Der Hermes-Gateway laeuft mit PYTHONPATH auf die Runtime-venv (Python 3.14). Ein verify
mit einem 3.13-Interpreter laedt dann fremde site-packages ("No module named pytest").
_verify_env entfernt PYTHONPATH/PYTHONHOME/VIRTUAL_ENV; auto_verify_task, das Stage-Gate
(_verify_gate), der Release-Build (_release_build) und _commit_in_repo muessen sie nutzen.
"""
from __future__ import annotations

import os
import subprocess

from plan_follow.plan_stage import gates as stage_gates
from plan_follow.tools import auto as plan_auto

FREMD = "/tmp/fremd-runtime/lib/python3.14/site-packages"


def test_verify_env_entfernt_python_variablen(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setenv("PYTHONHOME", "/tmp/fremd-runtime")
    monkeypatch.setenv("VIRTUAL_ENV", "/tmp/fremd-venv")

    env = plan_auto._verify_env()

    assert "PYTHONPATH" not in env
    assert "PYTHONHOME" not in env
    assert "VIRTUAL_ENV" not in env
    assert env.get("PATH", "").strip()


def test_verify_env_laesst_andere_variablen_stehen(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setenv("PLAN_FOLLOW_PROBE", "bleibt")

    assert plan_auto._verify_env().get("PLAN_FOLLOW_PROBE") == "bleibt"


def test_auto_verify_erbt_keine_python_variablen(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setenv("PYTHONHOME", "/tmp/fremd-runtime")
    monkeypatch.setenv("VIRTUAL_ENV", "/tmp/fremd-venv")

    res = plan_auto.auto_verify_task(
        'test -z "${PYTHONPATH:-}" && test -z "${PYTHONHOME:-}" && test -z "${VIRTUAL_ENV:-}"',
        timeout=30,
    )

    assert res["status"] == "passed", res


def test_auto_verify_inline_pythonpath_bleibt_erlaubt(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", FREMD)

    res = plan_auto.auto_verify_task(
        "PYTHONPATH=/tmp/gewollt bash -c 'test \"$PYTHONPATH\" = /tmp/gewollt'", timeout=30
    )

    assert res["status"] == "passed", res


def test_stage_verify_gate_erbt_keine_python_variablen(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setenv("PYTHONHOME", "/tmp/fremd-runtime")
    monkeypatch.setenv("VIRTUAL_ENV", "/tmp/fremd-venv")
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage"))
    state = {
        "plan_id": "testplan",
        "task_id": "t1",
        "repo": str(tmp_path),
        "verify": 'test -z "${PYTHONPATH:-}" && test -z "${PYTHONHOME:-}" && test -z "${VIRTUAL_ENV:-}"',
    }

    status, reason, evidence = stage_gates._verify_gate(state)

    assert status == "pass", (reason, evidence)


def test_stage_release_build_erbt_kein_pythonpath(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setenv("PYTHONHOME", "/tmp/fremd-runtime")
    monkeypatch.setenv("VIRTUAL_ENV", "/tmp/fremd-venv")
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage"))
    state = {"plan_id": "testplan", "task_id": "t1", "repo": str(tmp_path)}

    ok, reason, evidence = stage_gates._release_build(
        state,
        'test -z "${PYTHONPATH:-}" && test -z "${PYTHONHOME:-}" && test -z "${VIRTUAL_ENV:-}"',
        30,
    )

    assert ok is True, (reason, evidence)


def test_commit_in_repo_gibt_sanitisierte_env_mit(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    seen: list[dict | None] = []

    class _Res:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(args, **kwargs):
        seen.append(kwargs.get("env"))
        return _Res()

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = plan_auto._commit_in_repo(str(repo), "t1", ["a.txt"])

    assert res["status"] == "skipped"  # leeres diff --stat
    assert len(seen) == 2  # git add + git diff --cached
    assert all(env is not None for env in seen), "env-Kwarg fehlt"
    assert all("PYTHONPATH" not in env for env in seen)
    assert all(env.get("PATH", "").startswith(os.environ.get("PATH", "")) for env in seen)


class _GitRes:
    returncode = 0
    stdout = ""
    stderr = ""


def test_git_sync_gibt_sanitisierte_env_mit(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    seen: list[dict | None] = []

    def fake_run(args, **kwargs):
        seen.append(kwargs.get("env"))
        return _GitRes()

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = plan_auto.git_sync(str(repo), "t1", ["a.txt"], remote="origin")

    assert res["steps"][0]["step"] == "pull"
    assert len(seen) == 3  # pull, add, diff --cached (kein Commit ohne Diff)
    assert all(env is not None for env in seen), "env-Kwarg fehlt"
    assert all("PYTHONPATH" not in env for env in seen)


def test_auto_push_gibt_sanitisierte_env_mit(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    monkeypatch.setattr(plan_auto, "_warn_other_sessions", lambda repos: [])
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    seen: list[dict | None] = []

    def fake_run(args, **kwargs):
        seen.append(kwargs.get("env"))
        return _GitRes()

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = plan_auto.auto_push([str(repo)], branch="main")

    assert res["results"][0]["status"] == "pushed"
    assert len(seen) == 1  # push, Branch vorgegeben
    assert seen[0] is not None, "env-Kwarg fehlt"
    assert "PYTHONPATH" not in seen[0]


def test_stage_git_erbt_kein_pythonpath(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", FREMD)
    seen: list[dict | None] = []

    class _Res:
        returncode = 0
        stdout = ""

    def fake_run(args, **kwargs):
        seen.append(kwargs.get("env"))
        return _Res()

    monkeypatch.setattr(subprocess, "run", fake_run)

    rc, out = stage_gates._git("/tmp", ["rev-parse", "HEAD"])

    assert rc == 0
    assert seen and seen[0] is not None, "env-Kwarg fehlt"
    assert "PYTHONPATH" not in seen[0]
