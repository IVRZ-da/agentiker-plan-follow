"""Regressionstests Bughunt 2026-12-02 (Runde 13), Welle 3 — Git/Auto.

R13-21  auto_commit verwarf den Returncode von `git add` und committete danach
        alles, was schon gestaged war (fremde Sessions) — mit status=committed.
R13-23  auto_push pushte fuer Repo 2..n den Branch von Repo 1.
R13-24  auto_verify_task dekodierte strikt UTF-8; Nicht-UTF-8-Ausgabe liess
        UnicodeDecodeError aus dem Tool fliegen.
R13-25  `.git` musste ein Verzeichnis sein — Worktrees wurden still uebersprungen.
R13-26  plan_pr_create nutzte fuer Repo 2..n den Head-Branch von Repo 1.
"""

import json
import os
import subprocess

import pytest
from plan_follow import plan_core
from plan_follow.tools import auto
from plan_follow.tools import git as git_mod


@pytest.fixture(autouse=True)
def _clean_git_env(monkeypatch):
    """GIT_DIR/GIT_INDEX_FILE aus dem Hook-Kontext entfernen.

    Laeuft die Suite im Pre-Commit-Hook, setzt git diese Variablen fuer den Hook.
    Der Plugin-Code ruft `git` ohne eigenes env auf — mit GIT_DIR liefen alle
    Test-Kommandos gegen das Aussen-Repo statt gegen das Test-Repo.
    """
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key, raising=False)

# Wichtig: GIT_* aus der Umgebung entfernen. Laeuft die Suite im Pre-Commit-Hook,
# setzt git GIT_INDEX_FILE/GIT_DIR fuer den Hook — ohne das Aufraeumen wuerden die
# Test-Repos gegen den Index des Aussen-Repos arbeiten und der Commit zerbrechen.
_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
_GIT_ENV.update({
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
})


def _git(*args, cwd=None, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True,
                          text=True, env=_GIT_ENV)


def make_repo(path, branch="main"):
    path.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", branch, cwd=path)
    (path / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git("add", "seed.txt", cwd=path)
    _git("commit", "-qm", "seed", cwd=path)
    return path


def _commit_files(repo):
    out = _git("show", "--name-only", "--pretty=format:", "HEAD", cwd=repo).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


@pytest.fixture(autouse=True)
def _no_cross_session(monkeypatch):
    monkeypatch.setattr(auto, "_warn_other_sessions", lambda repos: [])


# ─── R13-21 ──────────────────────────────────────────────────────────────────

def test_auto_commit_refuses_when_add_fails(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "foreign.txt").write_text("fremde arbeit\n", encoding="utf-8")
    _git("add", "foreign.txt", cwd=repo)  # Rest einer anderen Session

    result = auto.auto_commit("T-FAIL", ["does_not_exist.py"], repo=str(repo))

    assert result["results"][0]["status"] == "failed"
    assert "foreign.txt" not in _commit_files(repo), "fremdgestagte Datei wurde committet"


def test_auto_commit_limits_commit_to_task_files(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "foreign.txt").write_text("fremde arbeit\n", encoding="utf-8")
    _git("add", "foreign.txt", cwd=repo)
    (repo / "mine.txt").write_text("meins\n", encoding="utf-8")

    result = auto.auto_commit("T-OK", ["mine.txt"], repo=str(repo))

    assert result["results"][0]["status"] == "committed"
    files = _commit_files(repo)
    assert files == ["mine.txt"], f"Commit enthaelt unerwartete Dateien: {files}"


# ─── R13-25 ──────────────────────────────────────────────────────────────────

def test_worktree_is_recognised_and_committed(tmp_path):
    repo = make_repo(tmp_path / "repo")
    worktree = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "wt-branch", str(worktree), cwd=repo)
    assert (worktree / ".git").is_file(), "Worktree-Fixture ist kein Worktree"

    assert auto._is_git_repo(str(worktree)) is True
    (worktree / "f.txt").write_text("x\n", encoding="utf-8")

    result = auto.auto_commit("T-WT", ["f.txt"], repo=str(worktree))

    assert result["results"][0]["status"] == "committed"
    assert _git("status", "--porcelain", cwd=worktree).stdout.strip() == ""


def test_directory_without_git_stays_skipped(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("x\n", encoding="utf-8")
    assert auto._is_git_repo(str(plain)) is False
    result = auto.auto_commit("T-PLAIN", ["a.txt"], repo=str(plain))
    assert result["results"][0]["status"] == "skipped"


# ─── R13-23 ──────────────────────────────────────────────────────────────────

def test_auto_push_uses_each_repos_own_branch(tmp_path):
    works, bares = [], []
    for name, branch in (("one", "main"), ("two", "feature")):
        bare = tmp_path / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True, env=_GIT_ENV)
        work = make_repo(tmp_path / name, branch)
        _git("remote", "add", "origin", str(bare), cwd=work)
        works.append(str(work))
        bares.append(bare)

    result = auto.auto_push(works, remote="origin")

    assert [r["branch"] for r in result["results"]] == ["main", "feature"]

    def refs(bare):
        return _git("--git-dir", str(bare), "for-each-ref", "--format=%(refname)").stdout

    assert "refs/heads/main" in refs(bares[0])
    assert "refs/heads/feature" not in refs(bares[0])
    assert "refs/heads/feature" in refs(bares[1])
    assert "refs/heads/main" not in refs(bares[1])


# ─── R13-26 ──────────────────────────────────────────────────────────────────

def test_plan_pr_create_uses_each_repos_head(tmp_path, monkeypatch):
    works = []
    for name, branch in (("one", "main"), ("two", "feature")):
        work = make_repo(tmp_path / name, branch)
        _git("remote", "add", "origin", f"git@git.agentiker.de:acme/{name}.git", cwd=work)
        works.append(str(work))

    monkeypatch.setenv("FORGEJO_TOKEN", "dummy")
    # mock.patch.object statt monkeypatch: plan_follow.plan_core loest
    # _get_active_plan per Modul-__getattr__ auf. monkeypatch wuerde beim
    # Ruecksetzen die aufgeloeste Funktion als ECHTES Modul-Attribut
    # hinterlassen — spaetere Patches auf tools.base greifen dann nicht mehr.
    from unittest import mock

    payloads = []

    class _Resp:
        def read(self):
            return b'{"html_url": "https://git/u", "number": 1}'

    def fake_urlopen(req, timeout=30):
        payloads.append(json.loads(req.data))
        return _Resp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with mock.patch.object(plan_core, "_get_active_plan", lambda recover=True: {"plan_id": "r13"}), \
         mock.patch.object(plan_core, "_get_repos", lambda plan, fallback_repo=None: list(works)):
        out = git_mod.plan_pr_create_tool({"title": "R13"})

    assert "R13" not in out or "error" not in out.lower()
    assert [p["head"] for p in payloads] == ["main", "feature"]
    assert [p["base"] for p in payloads] == ["main", "main"]


# ─── R13-24 ──────────────────────────────────────────────────────────────────

def test_auto_verify_survives_non_utf8_stdout():
    result = auto.auto_verify_task("printf 'caf\\351\\n'")
    assert result["status"] == "passed", result
    assert "caf" in result["stdout"]


def test_auto_verify_survives_non_utf8_stderr_and_stays_red():
    result = auto.auto_verify_task("printf '\\377\\n' >&2; exit 1")
    assert result["status"] == "failed"
    assert result["exit_code"] == 1
