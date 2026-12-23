"""Tests fuer scripts/pre-commit-hook: Coverage-Fehlermeldung (0.6.19).

Bis 0.6.18 meldete das Coverage-Gate bei jedem pytest-Exit != 0 "unter der
Schwelle 90%" — auch bei 91.59 %, wo die Ursache Testfehler waren (so beim
Release 0.6.18 passiert). pytest endet naemlich auch bei roten Tests mit != 0.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

HOOK_PATH = Path(__file__).resolve().parent.parent / "scripts" / "pre-commit-hook"
TOTAL_ABOVE = "TOTAL                       10957    657  94.00%"
TOTAL_BELOW = "TOTAL                       10957   1200  88.00%"


@pytest.fixture(scope="module")
def hook():
    loader = importlib.machinery.SourceFileLoader("plan_follow_pre_commit_hook", str(HOOK_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_ueber_schwelle_meldet_testfehler(hook):
    msg = hook._coverage_failure_message(TOTAL_ABOVE, 90.0)
    assert "pytest rot: Tests fehlgeschlagen" in msg
    assert "94.00%" in msg
    assert "unter der Schwelle" not in msg
    assert "Testfehler beheben" in msg


def test_unter_schwelle_meldet_coverage(hook):
    msg = hook._coverage_failure_message(TOTAL_BELOW, 90.0)
    assert "unter der Schwelle 90%" in msg
    assert "88.00%" in msg
    assert "Coverage erhöhen" in msg


def test_ohne_total_zeile_ist_meldeweg_unveraendert(hook):
    msg = hook._coverage_failure_message(None, 90.0)
    assert "Coverage <90%" in msg
    assert "Coverage erhöhen" in msg


def test_check_coverage_meldet_beim_roten_lauf_testfehler(hook, monkeypatch, capsys):
    """Integration: rc 1 + TOTAL 91.59 % -> Ausgabe nennt Testfehler, nicht Coverage."""

    def fake_run_cmd(cmd, timeout=30, cwd=None, env=None):
        if any("pytest_cov" in str(c) or "import xdist" in str(c) for c in cmd):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout=TOTAL_ABOVE + "\n", stderr="")

    monkeypatch.setattr(hook, "run_cmd", fake_run_cmd)
    ok = hook.check_coverage()
    out = capsys.readouterr().out
    assert ok is False
    assert "Tests fehlgeschlagen" in out
    assert "unter der Schwelle" not in out


def test_check_coverage_bei_gruenem_lauf(hook, monkeypatch, capsys):
    def fake_run_cmd(cmd, timeout=30, cwd=None, env=None):
        if any("pytest_cov" in str(c) or "import xdist" in str(c) for c in cmd):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout=TOTAL_ABOVE + "\n", stderr="")

    monkeypatch.setattr(hook, "run_cmd", fake_run_cmd)
    ok = hook.check_coverage()
    out = capsys.readouterr().out
    assert ok is True
    assert "Schwelle 93%" in out
