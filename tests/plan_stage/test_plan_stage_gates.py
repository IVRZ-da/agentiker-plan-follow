"""Gate-Runner: Negativfaelle zuerst — rot, stale, Pfad-Ausbruch, fehlende Evidence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import git
from plan_follow.plan_stage import gates
from plan_follow.plan_stage.paths import task_dir
from plan_follow.plan_stage.state import StageError, advance, create_state, save_state


def _mk(stage: str = "implement", *, task_id: str = "t1", **kw) -> dict:
    """State, der bereits auf *stage* steht (vorherige Gates als pass markiert)."""
    grade = kw.pop("grade", None)
    if grade is None:
        if stage in ("implement", "verify"):
            grade = "S"
        elif stage in ("design", "release"):
            grade = "L"
        else:
            grade = "M"
    repo = str(kw.pop("repo", ""))
    state = create_state(task_id, grade=grade, repo=repo, **kw)
    stages = state["stages"]
    idx = stages.index(stage)
    for prev in stages[:idx]:
        state["gates"][prev] = {"status": "pass", "reason": "ok", "evidence": {}}
    if idx:
        state["history"].append(
            {"from": stages[idx - 1], "to": stage, "by": "test", "at": "1970-01-01T00:00:00Z"}
        )
    state["stage"] = stage
    save_state(state)
    return state


def test_implement_gate_fails_on_undeclared_path(repo):
    state = _mk(repo=repo, files=["a.py"])
    (repo / "b.py").write_text("print('changed')\n")
    status, reason, evidence = gates.check_gate(state, "implement")
    assert status == "fail"
    assert "ausserhalb" in reason
    assert "b.py" in evidence["offenders"]


def test_implement_gate_passes_declared(repo):
    state = _mk(repo=repo, files=["a.py"])
    (repo / "a.py").write_text("print('neu')\n")
    status, _, evidence = gates.check_gate(state, "implement")
    assert status == "pass"
    assert "a.py" in evidence["changed"]


def test_implement_gate_accepts_absolute_declared_files(repo):
    state = _mk(repo=repo, files=[str(repo / "a.py")])
    (repo / "a.py").write_text("print('neu')\n")
    status, reason, evidence = gates.check_gate(state, "implement")
    assert status == "pass", reason
    assert evidence["changed"] == ["a.py"]


def test_normalize_files_keeps_outside_absolute_and_relativizes_inside(repo):
    outside = "/tmp/ausserhalb/repo.txt"
    assert gates.normalize_files([str(repo / "a.py"), "a.py", "./b.py", outside], str(repo)) == [
        "a.py", "b.py", outside,
    ]
    assert gates.normalize_files(["a.py"], "") == ["a.py"]


def test_tree_fingerprint_normalisiert_absolute_files(repo):
    abs_fp = gates.tree_fingerprint(str(repo), [str(repo / "a.py")], [], None)
    rel_fp = gates.tree_fingerprint(str(repo), ["a.py"], [], None)
    assert abs_fp == rel_fp


def test_implement_gate_globs(repo):
    state = _mk(repo=repo, globs=["*.py"])
    (repo / "a.py").write_text("print('x')\n")
    assert gates.check_gate(state, "implement")[0] == "pass"


def test_default_skips_ignore_pycache(repo):
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "pkg/mod.py")
    git(repo, "commit", "-q", "-m", "pkg")
    state = _mk(repo=repo, files=["a.py"])
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    cache = repo / "__pycache__"
    cache.mkdir()
    (cache / "a.cpython-313.pyc").write_bytes(b"x")
    nested = pkg / "__pycache__"
    nested.mkdir()
    (nested / "mod.cpython-313.pyc").write_bytes(b"x")
    pytest_cache = repo / ".pytest_cache" / "v"
    pytest_cache.mkdir(parents=True)
    (pytest_cache / "nodeids").write_text("[]\n", encoding="utf-8")
    nested_pytest = pkg / ".pytest_cache" / "v"
    nested_pytest.mkdir(parents=True)
    (nested_pytest / "nodeids").write_text("[]\n", encoding="utf-8")
    (repo / "stray.pyc").write_bytes(b"x")
    status, _, evidence = gates.check_gate(state, "implement")
    assert status == "pass"
    changed = evidence["changed"]
    assert "a.py" in changed
    assert not any(
        "__pycache__" in item or ".pytest_cache" in item or item.endswith(".pyc")
        for item in changed
    )
    assert "__pycache__/**" in gates.load_config(str(repo))["skip_paths"]
    assert "**/__pycache__/**" in gates.load_config(str(repo))["skip_paths"]


def test_default_skips_globs_and_ruff_cache_not_stale(repo):
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "pkg/mod.py")
    git(repo, "commit", "-q", "-m", "pkg")
    cmd = "mkdir -p pkg/.ruff_cache && echo x > pkg/.ruff_cache/c"
    state = _mk("verify", repo=repo, verify=cmd, globs=["**/*"])
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    status, _, _ = gates.check_gate(state, "verify")
    assert status == "pass"
    raw = gates.changed_paths(str(repo), None)
    assert any(".ruff_cache" in item for item in raw)
    assert not any(".ruff_cache" in item for item in gates.filter_skipped(raw, str(repo)))
    fingerprint = gates.tree_fingerprint(
        str(repo), state["files"], state["globs"], state["base_head"],
    )
    state["gate_fingerprint"] = fingerprint
    assert gates.refresh_stale(state) is False


def test_default_skips_verify_cache_not_stale(repo):
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "mod.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "pkg/mod.py")
    git(repo, "commit", "-q", "-m", "pkg")
    cmd = "mkdir -p pkg/__pycache__ && echo x > pkg/__pycache__/mod.pyc"
    state = _mk("verify", repo=repo, verify=cmd, files=["a.py"])
    (repo / "a.py").write_text("print('x')\n", encoding="utf-8")
    status, _, _ = gates.check_gate(state, "verify")
    assert status == "pass"
    raw = gates.changed_paths(str(repo), None)
    assert any("__pycache__" in item for item in raw)
    assert not any("__pycache__" in item for item in gates.filter_skipped(raw, str(repo)))
    fingerprint = gates.tree_fingerprint(
        str(repo), state["files"], state["globs"], state["base_head"],
    )
    state["gate_fingerprint"] = fingerprint
    assert gates.refresh_stale(state) is False


def test_config_skip_paths_extends_defaults(repo):
    (repo / ".stage.json").write_text(json.dumps({"skip_paths": ["*.lock"]}), encoding="utf-8")
    cfg = gates.load_config(str(repo))
    assert {"__pycache__/**", "*.pyc", ".pytest_cache/**"} <= set(cfg["skip_paths"])
    assert "*.lock" in cfg["skip_paths"]


def test_implement_gate_fails_without_change(repo):
    state = _mk(repo=repo, files=["a.py"])
    status, reason, _ = gates.check_gate(state, "implement")
    assert status == "fail" and "keine Aenderung" in reason


def test_verify_gate_fails_on_nonzero(repo):
    state = _mk("verify", repo=repo, verify="exit 3")
    status, reason, evidence = gates.check_gate(state, "verify")
    assert status == "fail"
    assert "exit 3" in reason and evidence["exit"] == 3


def test_verify_gate_passes_and_records_evidence(repo):
    state = _mk("verify", repo=repo, verify="echo ok")
    status, _, evidence = gates.check_gate(state, "verify")
    assert status == "pass"
    assert evidence["exit"] == 0 and "ok" in evidence["stdout_tail"]


def test_verify_gate_without_cmd_fails(repo):
    state = _mk("verify", repo=repo)
    assert gates.check_gate(state, "verify")[0] == "fail"


def test_understand_requires_notes():
    state = _mk("understand")
    assert gates.check_gate(state, "understand")[0] == "fail"
    (task_dir(state) / "NOTES.md").write_text("")
    assert gates.check_gate(state, "understand")[0] == "fail"
    (task_dir(state) / "NOTES.md").write_text("Fakten\n")
    assert gates.check_gate(state, "understand")[0] == "pass"


def test_design_requires_design_md():
    state = _mk("design")
    assert gates.check_gate(state, "design")[0] == "fail"
    (task_dir(state) / "DESIGN.md").write_text("Entwurf\n")
    assert gates.check_gate(state, "design")[0] == "pass"


def test_review_gate_verdicts():
    state = _mk("review")
    folder = task_dir(state)
    assert gates.check_gate(state, "review")[0] == "fail"          # keine REVIEW.md
    (folder / "REVIEW.md").write_text("nur Text")
    assert gates.check_gate(state, "review")[0] == "fail"          # kein verdict
    (folder / "REVIEW.md").write_text("verdict: changes\n1 Finding")
    assert gates.check_gate(state, "review")[0] == "fail"          # changes
    (folder / "REVIEW.md").write_text("# Review\n**Verdict: PASS**\n0 Findings")
    assert gates.check_gate(state, "review")[0] == "pass"


def test_review_gate_fails_on_high_finding_even_with_pass():
    state = _mk("review")
    folder = task_dir(state)
    (folder / "REVIEW.md").write_text(
        "# Review\nVerdict: pass\n- tools/a.py:1 [high] Sicherheitsluecke\n"
        "- tools/b.py:2 [medium] Stil\n"
    )
    status, reason, evidence = gates.check_gate(state, "review")
    assert status == "fail" and "Finding(s) >= high" in reason
    assert evidence["high_count"] == 1
    assert "[high]" in evidence["high_findings"][0]

    (folder / "REVIEW.md").write_text(
        "# Review\nVerdict: pass\n- tools/b.py:2 [medium] Stil\nFindings: 1 medium (keine high)\n"
    )
    assert gates.check_gate(state, "review")[0] == "pass"

    (folder / "REVIEW.md").write_text(
        '{"verdict": "pass", "findings": [{"severity": "high", "text": "x"}]}'
    )
    status, reason, evidence = gates.check_gate(state, "review")
    assert status == "fail" and evidence["high_count"] == 1

    # Weitere Finding-Formate: severity-first, Tabelle, Prosa
    for line_text in (
        "- [high] tools/a.py:1 Sicherheitsluecke",
        "- **high** tools/a.py:2 kaputt",
        "- high tools/a.py:3 kaputt",
        "- **[high]** tools/a.py:4 kaputt",
        "- [high]: tools/a.py:5 kaputt",
        "- **high**: tools/a.py:6 kaputt",
        "Befund: [high] tools/a.py:7 kaputt",
        "Finding: [high] tools/a.py:8 kaputt",
        "| 1 | tools/auto.py:247 | high | kaputt |",
        "Finding high: kaputte Pruefung",
    ):
        (folder / "REVIEW.md").write_text("# Review\nVerdict: pass\n" + line_text + "\n")
        status, _, evidence = gates.check_gate(state, "review")
        assert status == "fail" and evidence["high_count"] == 1, line_text

    # Legende, Tabelle, Prosa und normale Severity-Woerter sind keine Findings
    (folder / "REVIEW.md").write_text(
        "# Review\nVerdict: pass\n"
        "- [high] = Blocker\n"
        "| high | 0 |\n"
        "| high | 0 | 0.0% |\n"
        "- **high** = Blocker\n"
        "- **high** 0.5% coverage\n"
        "- **high** z.B. kein Finding\n"
        "- **high** d.h. kein Pfad\n"
        "- **high** 0.5%/v0.6.4/0.0%\n"
        "- **high** = Blocker (S/M/L)\n"
        "- **high** CI/CD pipeline\n"
        "- **high** n/a\n"
        "- **high** 2026/12/21\n"
        "| high | 0 | z.B. |\n"
        "| high | 0 | S/M/L |\n"
        "Befund: high confidence in fix\n"
        "Befund: high-level overview\n"
        "Befund high-level overview\n"
        "Befund high-priority\n"
        "Finding high-level overview\n"
        "Finding high-risk change in a.py\n"
        "Finding: important note about tests\n"
        "Keine Findings mit [high]\n"
        "`severity: error` wird behandelt.\n"
        "- Legende: `severity: high` = Blocker\n"
        "- Format: [high] = Blocker\n"
        "- Summary: 0 [high] Findings\n"
        "- Important: tests cover a.py\n"
        "- Error handling in a.py works\n"
        "- High-level summary of a.py\n"
    )
    assert gates.check_gate(state, "review")[0] == "pass"


def test_release_gate_requires_version_when_file_exists(repo):
    (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    git(repo, "add", "VERSION")
    git(repo, "commit", "-q", "-m", "version baseline")
    state = _mk("release", repo=repo, files=["CHANGELOG.md", "VERSION"], verify="true")
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    state["gates"]["verify"] = {
        "status": "pass",
        "fingerprint": gates.tree_fingerprint(str(repo), state["files"], [], None),
    }
    status, reason, _ = gates.check_gate(state, "release")
    assert status == "fail" and "VERSION nicht geaendert" in reason

    (repo / "VERSION").write_text("0.1.1\n", encoding="utf-8")
    state["gates"]["verify"]["fingerprint"] = gates.tree_fingerprint(
        str(repo), state["files"], [], None
    )
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "pass", reason
    assert "VERSION" in reason and "required" in evidence

    # Geloeschte VERSION ist kein Versionsbump
    (repo / "VERSION").unlink()
    state["gates"]["verify"]["fingerprint"] = gates.tree_fingerprint(
        str(repo), state["files"], [], None
    )
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "fail" and "VERSION geloescht" in reason
    assert evidence["version_deleted"] is True


def test_release_gate_exact_paths_kein_suffix_und_bool_timeout(repo):
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    git(repo, "add", "CHANGELOG.md", "VERSION")
    git(repo, "commit", "-q", "-m", "release baseline")
    state = _mk("release", repo=repo, files=["CHANGELOG.md", "VERSION"], verify="true")

    # Nur Pfade in Unterordnern geaendert: erfuellt die Root-Deklaration nicht
    (repo / "sub").mkdir()
    (repo / "sub" / "CHANGELOG.md").write_text("x\n", encoding="utf-8")
    (repo / "sub" / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    state["gates"]["verify"] = {
        "status": "pass",
        "fingerprint": gates.tree_fingerprint(str(repo), state["files"], [], None),
    }
    status, reason, _ = gates.check_gate(state, "release")
    assert status == "fail" and "CHANGELOG.md" in reason

    (repo / ".stage.json").write_text(
        json.dumps({"release": {"build_timeout_s": True}}), encoding="utf-8"
    )
    assert gates.load_config(str(repo))["release"]["build_timeout_s"] == 0


def test_release_gate_require_files_config(repo):
    (repo / ".stage.json").write_text(
        json.dumps({"release": {"require_files": ["CHANGELOG.md", "docs/RELEASE.md"]}}),
        encoding="utf-8",
    )
    state = _mk("release", repo=repo, files=["CHANGELOG.md", "docs/RELEASE.md"], verify="true")
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    state["gates"]["verify"] = {
        "status": "pass",
        "fingerprint": gates.tree_fingerprint(str(repo), state["files"], [], None),
    }
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "fail" and "docs/RELEASE.md" in reason
    assert evidence["absent"] == ["docs/RELEASE.md"]

    (repo / "docs").mkdir()
    (repo / "docs" / "RELEASE.md").write_text("Notizen\n", encoding="utf-8")
    state["gates"]["verify"]["fingerprint"] = gates.tree_fingerprint(
        str(repo), state["files"], [], None
    )
    assert gates.check_gate(state, "release")[0] == "pass"

    # Geloeschte Pflichtdatei ist kein "geaendert"
    (repo / "docs" / "RELEASE.md").unlink()
    state["gates"]["verify"]["fingerprint"] = gates.tree_fingerprint(
        str(repo), state["files"], [], None
    )
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "fail" and "fehlt oder geloescht" in reason
    assert evidence["absent"] == ["docs/RELEASE.md"]


def test_release_gate_build_command_log_und_exit(repo):
    state = _mk("release", repo=repo, files=["CHANGELOG.md"], verify="true")
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")

    def _cfg(cmd: str) -> None:
        (repo / ".stage.json").write_text(
            json.dumps({"release": {"build_command": cmd}}), encoding="utf-8"
        )
        state["gates"]["verify"] = {
            "status": "pass",
            "fingerprint": gates.tree_fingerprint(str(repo), state["files"], [], None),
        }

    _cfg("echo build-ok")
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "pass", reason
    assert "Build exit 0" in reason
    assert evidence["build"]["exit"] == 0
    log = Path(evidence["build"]["log"])
    assert log.name == "BUILD.log" and "build-ok" in log.read_text(encoding="utf-8")

    _cfg("echo boom; exit 7")
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "fail" and reason == "build exit 7"
    assert evidence["build"]["exit"] == 7
    assert "boom" in Path(evidence["build"]["log"]).read_text(encoding="utf-8")


def test_enforce_content_checks_fuer_understand_design(repo):
    (repo / ".stage.json").write_text(json.dumps({"strictness": "enforce"}), encoding="utf-8")
    state = _mk("understand", repo=repo, files=["a.py"])
    (task_dir(state) / "NOTES.md").write_text("Fakten ohne Pfad\n", encoding="utf-8")
    status, reason, _ = gates.check_gate(state, "understand")
    assert status == "fail" and "NOTES.md nennt keinen deklarierten Pfad" in reason
    (task_dir(state) / "NOTES.md").write_text("Fakten zu data.py\n", encoding="utf-8")
    assert gates.check_gate(state, "understand")[0] == "fail"  # a.py nicht in data.py
    (task_dir(state) / "NOTES.md").write_text("Fakten zu a.py.bak\n", encoding="utf-8")
    assert gates.check_gate(state, "understand")[0] == "fail"  # .bak-Fortsetzung zaehlt nicht
    (task_dir(state) / "NOTES.md").write_text("Geaendert: a.py.\n", encoding="utf-8")
    assert gates.check_gate(state, "understand")[0] == "pass"  # Satzendpunkt erlaubt
    assert gates._token_in_text("docs/*.md", "Pfad docs/*.md.")

    design = _mk("design", repo=repo, files=["a.py"], verify="pytest -q")
    (task_dir(design) / "DESIGN.md").write_text("Entwurf ohne Bezug\n", encoding="utf-8")
    status, reason, _ = gates.check_gate(design, "design")
    assert status == "fail" and "DESIGN.md nennt keinen" in reason
    (task_dir(design) / "DESIGN.md").write_text("Verifikation: pytest -q\n", encoding="utf-8")
    assert gates.check_gate(design, "design")[0] == "pass"

    # Kurze verify-Tokens brauchen Wortgrenzen (true != untrue)
    short = _mk("design", repo=repo, files=[], verify="true")
    (task_dir(short) / "DESIGN.md").write_text("Das ist untrue\n", encoding="utf-8")
    assert gates.check_gate(short, "design")[0] == "fail"
    (task_dir(short) / "DESIGN.md").write_text("Flag true gesetzt\n", encoding="utf-8")
    assert gates.check_gate(short, "design")[0] == "pass"

    # Default warn bleibt bei reiner Existenz/Inhalt-Pruefung
    (repo / ".stage.json").write_text(json.dumps({"strictness": "warn"}), encoding="utf-8")
    warn = _mk("understand", repo=repo, files=["a.py"])
    (task_dir(warn) / "NOTES.md").write_text("Fakten ohne Pfad\n", encoding="utf-8")
    assert gates.check_gate(warn, "understand")[0] == "pass"


def test_release_gate_requires_green_verify_and_changelog(repo):
    state = _mk("release", repo=repo, verify="true", files=["CHANGELOG.md"])
    assert gates.check_gate(state, "release")[0] == "fail"         # verify nicht pass
    state["gates"]["verify"] = {"status": "pass"}                  # ohne Fingerprint
    (repo / "CHANGELOG.md").write_text("# Changelog\n")
    assert gates.check_gate(state, "release")[0] == "fail"         # Freshness fehlt
    fp = gates.tree_fingerprint(str(repo), ["CHANGELOG.md"], [], state.get("base_head"))
    state["gates"]["verify"] = {"status": "pass", "fingerprint": fp}
    assert gates.check_gate(state, "release")[0] == "pass"


def test_release_gate_rejects_stale_verify(repo):
    state = _mk("release", repo=repo, verify="true", files=["CHANGELOG.md"])
    (repo / "CHANGELOG.md").write_text("# Changelog\n")
    fp = gates.tree_fingerprint(str(repo), ["CHANGELOG.md"], [], state.get("base_head"))
    state["gates"]["verify"] = {"status": "pass", "fingerprint": fp}
    assert gates.check_gate(state, "release")[0] == "pass"
    (repo / "a.py").write_text("print('changed')\n")
    status, reason, evidence = gates.check_gate(state, "release")
    assert status == "fail" and "veraltet" in reason
    assert evidence["verify_fingerprint"] == fp


def test_verify_gate_then_edit_marks_stale_and_blocks_advance(repo):
    state = _mk("verify", repo=repo, files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('v1')\n")
    entry = gates.run_gate(state)
    assert entry["status"] == "pass"
    assert gates.refresh_stale(state) is False
    (repo / "a.py").write_text("print('v2')\n")                   # Datei nach Gate geaendert
    assert gates.refresh_stale(state) is True
    assert state["stale"] is True
    with pytest.raises(StageError, match="stale"):
        advance(state)
    entry = gates.run_gate(state)                                # Gate neu
    assert entry["status"] == "pass" and state["stale"] is False
    advance(state)
    assert state["status"] == "done"


def test_commit_does_not_make_evidence_stale(repo):
    state = _mk("verify", repo=repo, files=["a.py"], verify="true")
    (repo / "a.py").write_text("print('v1')\n")
    gates.run_gate(state)
    git(repo, "add", "a.py")
    git(repo, "commit", "-q", "-m", "change")
    assert gates.refresh_stale(state) is False


def test_tree_fingerprint_ignores_unrelated_files(repo):
    state = _mk("verify", repo=repo, files=["a.py"], verify="true")
    fp1 = gates.tree_fingerprint(str(repo), ["a.py"], [])
    (repo / "b.py").write_text("print('unrelated')\n")
    fp2 = gates.tree_fingerprint(str(repo), ["a.py"], [])
    # b.py ist geaendert, aber nicht deklariert -> Fingerprint aendert sich,
    # weil changed_paths mitzaehlt (gewollt: jede Working-Tree-Aenderung zaehlt).
    assert fp1 != fp2
    (repo / "b.py").write_text("print('b')\n")
    assert gates.tree_fingerprint(str(repo), ["a.py"], []) == fp1
    assert state["stage"] == "verify"


def test_collect_diff_includes_untracked(repo):
    (repo / "neu.py").write_text("print('neu')\n")
    digest = gates.collect_diff(str(repo), gates.git_head(str(repo)))
    assert "neu.py" in digest["files"]
    assert "+print('neu')" in digest["diff"]


def test_verify_writes_log_and_duration(repo):
    state = _mk("verify", repo=repo, verify="echo logzeile; echo fehler >&2; exit 0")
    status, _, evidence = gates.check_gate(state, "verify")
    assert status == "pass"
    assert isinstance(evidence["duration_s"], (int, float)) and evidence["duration_s"] >= 0
    log = Path(evidence["log"])
    assert log.exists()
    text = log.read_text(encoding="utf-8")
    assert "logzeile" in text and "fehler" in text
    assert "logzeile" in evidence["stdout_tail"]


def test_verify_kills_process_group(repo, monkeypatch, tmp_path):
    import time
    pidfile = tmp_path / "child.pid"
    cmd = f"sleep 30 & echo $! > '{pidfile}'; wait"
    monkeypatch.setenv("STAGE_GATE_VERIFY_TIMEOUT", "0.5")
    state = _mk("verify", repo=repo, verify=cmd, files=["a.py"], globs=[])
    started = time.monotonic()
    status, reason, evidence = gates.check_gate(state, "verify")
    elapsed = time.monotonic() - started
    assert status == "fail" and "timeout" in reason
    assert elapsed < 5, f"timeout hat nicht gegriffen ({elapsed:.1f}s)"
    assert evidence["exit"] is None
    assert pidfile.exists()
    child_pid = int(pidfile.read_text(encoding="utf-8").strip())
    alive = True
    for _ in range(50):
        try:
            stat = Path(f"/proc/{child_pid}/stat").read_text(encoding="utf-8")
            alive = ") Z " not in stat
        except OSError:
            alive = False
        if not alive:
            break
        time.sleep(0.1)
    assert not alive, f"Kindprozess {child_pid} lebt noch"


def test_tree_fingerprint_skips_git(repo):
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / ".git" / "fake.py").write_text("x=1\n", encoding="utf-8")
    fp1 = gates.tree_fingerprint(str(repo), [], ["*.py"])
    (repo / "node_modules" / "dep.py").write_text("x=1\n", encoding="utf-8")
    (repo / ".git" / "other.py").write_text("y=1\n", encoding="utf-8")
    assert gates.tree_fingerprint(str(repo), [], ["*.py"]) == fp1
    (repo / "top.py").write_text("print('x')\n", encoding="utf-8")
    assert gates.tree_fingerprint(str(repo), [], ["*.py"]) != fp1
