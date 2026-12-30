"""Ad-hoc-Markdown-Plan-Guard (Task markdown_guard, 0.8.23)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))

PLAN_MD = (
    "# Migration\n\n## Tasks\n"
    "- [ ] Paket pruefen\n"
    "- [ ] Daten migrieren\n"
    "- [ ] Tests anpassen\n"
)


@pytest.fixture(autouse=True)
def _reset_policy(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_CTX", None)
    monkeypatch.delenv("PLAN_FOLLOW_POLICY", raising=False)


def test_looks_like_markdown_plan():
    from plan_follow import policy

    assert policy._looks_like_markdown_plan(PLAN_MD) is True
    assert policy._looks_like_markdown_plan("Nur ein normaler Absatz ohne Liste.") is False
    assert policy._looks_like_markdown_plan("## Aufgaben\n- [ ] eins\n- [ ] zwei\n") is True
    assert policy._looks_like_markdown_plan("- [ ] eins\n- [ ] zwei\n") is False
    assert policy._looks_like_markdown_plan(None) is False


def test_extract_tasks():
    from plan_follow import policy

    tasks = policy._extract_markdown_plan_tasks(PLAN_MD)
    assert tasks == ["Paket pruefen", "Daten migrieren", "Tests anpassen"]


def test_write_file_plan_ohne_aktiven_plan_blockiert(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    calls = []

    def next_call(args):
        calls.append(args)
        return "ORIGINAL"

    out = policy.on_tool_execution(
        "write_file", {"path": "/tmp/plan.md", "content": PLAN_MD}, next_call
    )
    assert "plan_create" in out
    assert "Paket pruefen" in out
    assert "Policy" in out
    assert calls == []


def test_patch_new_string_plan_blockiert(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    out = policy.on_tool_execution(
        "patch",
        {"path": "/tmp/plan.md", "old_string": "alt", "new_string": PLAN_MD},
        lambda a: "ORIGINAL",
    )
    assert "plan_create" in out


def test_mit_aktivem_plan_passthrough(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_active_plan_exists", lambda: True)
    out = policy.on_tool_execution(
        "write_file", {"path": "/tmp/plan.md", "content": PLAN_MD}, lambda a: "ORIGINAL"
    )
    assert out == "ORIGINAL"


def test_nicht_plan_text_passthrough(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    out = policy.on_tool_execution(
        "write_file",
        {"path": "/tmp/notes.md", "content": "Einfacher Text ohne Checkliste."},
        lambda a: "ORIGINAL",
    )
    assert out == "ORIGINAL"


def test_andere_endung_passthrough(monkeypatch):
    from plan_follow import policy

    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    out = policy.on_tool_execution(
        "write_file", {"path": "/tmp/plan.json", "content": PLAN_MD}, lambda a: "ORIGINAL"
    )
    assert out == "ORIGINAL"


def test_env_aus_passthrough(monkeypatch):
    from plan_follow import policy

    monkeypatch.setenv("PLAN_FOLLOW_POLICY", "0")
    monkeypatch.setattr(policy, "_active_plan_exists", lambda: False)
    out = policy.on_tool_execution(
        "write_file", {"path": "/tmp/plan.md", "content": PLAN_MD}, lambda a: "ORIGINAL"
    )
    assert out == "ORIGINAL"
