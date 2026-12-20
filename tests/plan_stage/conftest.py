"""conftest.py — Test-Isolation (eigene Data-/Plans-Dirs) + git-Fixture."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STAGE_GATE_PLANS_DIR", str(tmp_path / "plans"))
    # Aus einem git-Hook geerbte GIT_*-Variablen (GIT_INDEX_FILE=.git/index, ...)
    # wuerden git-Subprozesse in tmp-Repos auf das falsche Repo zeigen lassen.
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)
    yield


def git(repo: Path, *args: str) -> str:
    # Aus einem git-Hook geerbtes GIT_INDEX_FILE/GIT_PREFIX wuerde hier auf das
    # falsche Repo zeigen — fuer git-Befehle in tmp-Repos komplett entfernen.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.com")
    (root / "a.py").write_text("print('a')\n")
    (root / "b.py").write_text("print('b')\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root
