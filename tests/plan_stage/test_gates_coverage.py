"""Coverage-Tests fuer plan_stage/gates.py (0.8.13, c1b) — Fehler-/Grenzpfade."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from plan_follow.plan_stage import gates


def test_is_slash_path_und_json_high_findings():
    assert gates._is_slash_path("a/") is False
    assert gates._is_slash_path("v0.5/v0.6.4") is False
    assert gates._json_high_findings("{kaputt") == []
    assert gates.parse_verdict("Verdict: Pass") == ("pass", "pass")


def test_load_config_kaputt_valid_und_timeout(tmp_path):
    (tmp_path / ".stage.json").write_text("{kaputt", encoding="utf-8")
    assert gates.load_config(str(tmp_path))["strictness"] == "warn"

    (tmp_path / ".stage.json").write_text(json.dumps({
        "strictness": "unbekannt",
        "release": {"build_timeout_s": 12, "build_command": " make "},
    }), encoding="utf-8")
    cfg = gates.load_config(str(tmp_path))
    assert cfg["strictness"] == "warn"
    assert cfg["release"]["build_timeout_s"] == 12.0
    assert cfg["release"]["build_command"] == "make"


def test_filter_skipped_ohne_skip(monkeypatch):
    monkeypatch.setattr(gates, "load_config", lambda repo: {"skip_paths": []})
    assert gates.filter_skipped(["a", "b"], "/x") == ["a", "b"]


def test_git_fehlerpfade(monkeypatch, tmp_path):
    monkeypatch.setattr(gates.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("git")))
    assert gates._git(str(tmp_path), ["status"]) == (1, "")

    monkeypatch.setattr(gates, "_git", lambda *a, **k: (1, ""))
    assert gates.committed_paths(str(tmp_path), "abc") == []
    assert gates.changed_paths("", None) == []
    assert gates.changed_paths(str(tmp_path / "fehlt"), None) == []

    monkeypatch.setattr(gates, "_git", lambda *a, **k: (0, "XY\n M a.py\n"))
    repo = tmp_path / "r"
    repo.mkdir()
    assert gates.changed_paths(str(repo), None) == ["a.py"]

    monkeypatch.setattr(gates, "_git", lambda *a, **k: (1, ""))
    assert gates.untracked_paths(str(tmp_path / "fehlt")) == []
    assert gates.untracked_paths(str(tmp_path)) == []
    assert gates.collect_diff(str(tmp_path / "fehlt"), None) == {
        "files": [], "diff": "", "truncated": False, "bytes": 0,
    }


def test_refresh_stale_und_implementation_gate(monkeypatch, tmp_path):
    assert gates.refresh_stale({"stale": True}) is True

    assert gates._implement_gate({"repo": str(tmp_path / "fehlt")})[0] == "fail"

    monkeypatch.setattr(gates, "changed_paths", lambda repo, base: [])
    res = gates._implement_gate({"repo": str(tmp_path), "files": [], "globs": []})
    assert res[0] == "fail" and "keine Aenderung" in res[1]

    monkeypatch.setattr(gates, "changed_paths", lambda repo, base: ["a.py"])
    res2 = gates._implement_gate({"repo": str(tmp_path), "files": [], "globs": []})
    assert res2[0] == "pass"


def test_verify_timeout_ungueltig(monkeypatch):
    monkeypatch.setenv("STAGE_GATE_VERIFY_TIMEOUT", "kein-float")
    assert gates._verify_timeout() == gates.GATE_TIMEOUT_S


def test_verify_gate_repo_start_und_timeout(monkeypatch, tmp_path):
    state = {"verify": "true", "repo": str(tmp_path / "fehlt"), "task_id": "t"}
    res = gates._verify_gate(state)
    assert res[0] == "fail" and "repo nicht gefunden" in res[1]

    monkeypatch.setattr(gates.subprocess, "Popen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("kein start")))
    state2 = {"verify": "true", "repo": str(tmp_path), "task_id": "t2", "plan_id": "p2"}
    res2 = gates._verify_gate(state2)
    assert res2[0] == "fail" and "nicht startbar" in res2[1]

    monkeypatch.undo()
    monkeypatch.setenv("STAGE_GATE_VERIFY_TIMEOUT", "0.05")

    class FakeProc:
        pid = 12345

        def __init__(self):
            self.calls = 0
            self.killed = False

        def wait(self, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("sleep", timeout)
            return 0

        def kill(self):
            self.killed = True

    proc = FakeProc()
    monkeypatch.setattr(gates.subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(gates.os, "killpg",
                        lambda *a: (_ for _ in ()).throw(ProcessLookupError("weg")))
    state3 = {"verify": "sleep 5", "repo": str(tmp_path), "task_id": "t3", "plan_id": "p3"}
    res3 = gates._verify_gate(state3)
    assert res3[0] == "fail" and "timeout" in res3[1]
    assert proc.killed is True


def test_review_gate_leere_review_md(monkeypatch, tmp_path):
    monkeypatch.setattr(gates, "_plan_review_gate", lambda state: None)
    monkeypatch.setattr(gates, "task_dir", lambda state: tmp_path)
    (tmp_path / "REVIEW.md").write_text("   \n", encoding="utf-8")
    res = gates._review_gate({"plan_id": "p", "task_id": "t"})
    assert res[0] == "fail" and "leer" in res[1]


def test_release_gate_ohne_verify_und_content_gate_leer(monkeypatch, tmp_path):
    assert gates._release_gate({"repo": "", "gates": {}})[0] == "fail"

    monkeypatch.setattr(gates, "load_config", lambda repo: {"strictness": "enforce"})
    monkeypatch.setattr(gates, "task_dir", lambda state: tmp_path / "fehlt")
    assert gates._enforce_content_gate({"repo": ""}, "BRIEF.md", [], "X") is None
    assert gates._enforce_content_gate({"repo": ""}, "BRIEF.md", ["ref"], "X") is None


def test_cached_verify_pass_ohne_fingerprint():
    assert gates.cached_verify_pass({"gates": {"verify": {"status": "pass"}}}) is None


def test_check_gate_unbekannte_stufe(monkeypatch):
    monkeypatch.setattr(gates, "load_config", lambda repo: {"strictness": "warn"})
    with pytest.raises(gates.StageError):
        gates.check_gate({}, "quatsch")


def test_expand_und_git_toplevel(monkeypatch, tmp_path):
    monkeypatch.setattr(gates, "_expand", lambda path: None)
    assert gates._git_toplevel(Path("x")) == ""

    monkeypatch.undo()
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    assert gates._git_toplevel(sub) == str(repo.resolve())


def test_oserror_in_git_toplevel(monkeypatch):
    monkeypatch.setattr(gates, "_expand", lambda path: Path("x"))
    monkeypatch.setattr(Path, "is_dir",
                        lambda self: (_ for _ in ()).throw(OSError("fs")))
    assert gates._git_toplevel(Path("x")) == ""
