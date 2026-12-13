"""Tests fuer das Verify-Gate: Urteil am Exit-Code, Hinweis bei Umgebungsfehlern.

Anlass (2026-11-30): Zwei vollstaendig gruene Tasks (t6, t7) wurden vom Gate
abgelehnt, weil der Verify-Befehl `python3 -m pytest …` im Gateway-Prozess mit
dem Hermes-Interpreter lief — dort fehlt pytest. Der Befehl endete mit Exit 1,
obwohl derselbe Befehl im Terminal gruen war. `auto_verify_task` urteilt
korrekt am Exit-Code; was fehlte, war ein Hinweis auf die Ursache.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from plan_follow.tools.auto import auto_verify_task  # noqa: E402


class TestExitCodeIsTheVerdict:
    def test_zero_passes(self):
        result = auto_verify_task("true", timeout=30)
        assert result["status"] == "passed"
        assert result["exit_code"] == 0

    def test_nonzero_fails(self):
        result = auto_verify_task("exit 3", timeout=30)
        assert result["status"] == "failed"
        assert result["exit_code"] == 3

    def test_pipe_reveals_failure_seit_0_5_62(self):
        """`false | true` ist seit 0.5.62 rot: auto_verify laeuft mit pipefail.

        Vorher lieferte die Pipeline immer den Exit-Code des letzten Glieds —
        jedes `pytest -q | tail -20` war strukturell grün, auch wenn pytest
        scheiterte (Bughunt R16-B8). Wer die Maskierung wirklich braucht, sagt
        es explizit.
        """
        assert auto_verify_task("false | true", timeout=30)["status"] == "failed"
        assert auto_verify_task("set +o pipefail; false | true", timeout=30)["status"] == "passed"

    def test_pipefail_reveals_failure(self):
        result = auto_verify_task("set -o pipefail; false | true", timeout=30)
        assert result["status"] == "failed"

    def test_empty_command_is_skipped(self):
        assert auto_verify_task("   ", timeout=10)["status"] == "skipped"


class TestRealPytest:
    def test_pytest_run_passes(self, tmp_path):
        test_file = tmp_path / "test_ok.py"
        test_file.write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
        cmd = f"{sys.executable} -m pytest {test_file} -q --no-header -p no:cacheprovider"
        result = auto_verify_task(cmd, timeout=120)
        assert result["status"] == "passed", result.get("stderr", "")[-400:]

    def test_failing_pytest_fails(self, tmp_path):
        test_file = tmp_path / "test_fail.py"
        test_file.write_text("def test_fail():\n    assert 1 == 2\n", encoding="utf-8")
        cmd = f"{sys.executable} -m pytest {test_file} -q --no-header -p no:cacheprovider"
        result = auto_verify_task(cmd, timeout=120)
        assert result["status"] == "failed"
        assert result["exit_code"] != 0


class TestEnvironmentHint:
    def test_missing_pytest_gets_a_hint(self):
        result = auto_verify_task(
            "echo \"No module named pytest\" >&2; exit 1", timeout=30
        )
        assert result["status"] == "failed"
        assert "hint" in result
        assert "/usr/bin/python3" in result["hint"]

    def test_unknown_command_gets_a_hint(self):
        result = auto_verify_task("definitiv_kein_befehl_xyz", timeout=30)
        assert result["status"] == "failed"
        assert "PATH" in result.get("hint", "")

    def test_normal_failure_has_no_hint(self):
        result = auto_verify_task("exit 2", timeout=30)
        assert result["status"] == "failed"
        assert "hint" not in result

    def test_missing_input_file_gets_no_path_hint(self):
        """Ein fehlendes Eingabefile ist kein PATH-Problem (Review 2026-12-02)."""
        result = auto_verify_task(
            "cat definitiv_fehlt.csv", timeout=30
        )
        assert result["status"] == "failed"
        assert "hint" not in result

    def test_shell_not_found_still_gets_a_hint(self):
        result = auto_verify_task("definitiv_kein_befehl_xyz", timeout=30)
        assert "PATH" in result.get("hint", "")
