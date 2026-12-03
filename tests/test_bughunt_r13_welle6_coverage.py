"""Runde 13, Welle 6: Per-Modul-Coverage auf >=90 % + R13-33 (dry_run-Diskrepanz).

Die Wellen 1-5 deckten die Fix-Pfade ab; hier kommen die Fehler- und Randpfade
der sechs Module unter 90 % dazu (tts_queue, plan_hooks, base, auto,
plan_suggest, plan_mgmt). Zusaetzlich R13-33: `dry_run` meldete 32 freigebbare
Locks, der echte Cleanup entfernte 0 — beide muessen dieselbe Bedingung nutzen.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from plan_follow import coord_state, plan_core, plan_hooks, plan_suggest
from plan_follow.tools import auto, plan_mgmt
from plan_follow.tools import base as base_mod
from plan_follow.tools import tts_queue as tq


def _json(payload):
    return json.loads(payload)


# ─── R13-33: dry_run und cleanup nutzen dieselbe Bedingung ───────────────────

def _age_locks(hours: int) -> None:
    locks = coord_state._atomic_read(coord_state.LOCKS_FILE)
    old = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    for lock in locks.values():
        lock["heartbeat"] = old
        lock["since"] = old
    coord_state._atomic_write(coord_state.LOCKS_FILE, locks)


def test_dry_run_matches_cleanup_for_live_owner():
    coord_state.register_session("live-sid", plan_id="p-live", goal="g")
    coord_state.acquire_lock("live.py", "live-sid")
    _age_locks(5)

    dry = _json(coord_state.plan_coord_cleanup_tool({"lock_max_age": 120, "dry_run": True}))
    assert dry["stale_locks"] == 0, "Lock einer lebenden Session darf nicht als freigebbar gelten"

    real = _json(coord_state.plan_coord_cleanup_tool({"lock_max_age": 120}))
    assert real["removed_locks"] == dry["stale_locks"]


def test_dry_run_matches_cleanup_for_dead_owner():
    coord_state.acquire_lock("dead.py", "tote-session")
    _age_locks(5)

    dry = _json(coord_state.plan_coord_cleanup_tool({"lock_max_age": 120, "dry_run": True}))
    assert dry["stale_locks"] == 1

    real = _json(coord_state.plan_coord_cleanup_tool({"lock_max_age": 120}))
    assert real["removed_locks"] == 1


# ─── tts_queue: Fehler- und Randpfade ────────────────────────────────────────

def test_normalize_watermarks_skips_unparsable_values():
    assert tq._normalize_watermarks({"a": "x", "b": "3"}) == {"b": 3}
    assert tq._normalize_watermarks(5) == {}


def test_watermark_for_normalizes_list_format():
    assert tq._watermark_for({"last_seq": [1, 2]}, "p") == 0
    assert tq._watermark_for({"last_seq": {"p": "abc"}}, "p") == 0


def test_read_state_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(tq, "queue_path", lambda: tmp_path / "fehlt" / "q.json")
    assert tq.read_state() == tq._empty_state()


def test_read_state_not_a_directory(monkeypatch, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    monkeypatch.setattr(tq, "queue_path", lambda: blocker / "q.json")
    assert tq.read_state()["seq"] == 0


def test_read_state_oserror(monkeypatch):
    def boom(*a, **k):
        raise OSError("platte weg")

    monkeypatch.setattr(Path, "read_text", boom)
    assert tq.read_state()["events"] == []


def test_read_state_broken_json_and_wrong_root_type(monkeypatch, tmp_path):
    path = tmp_path / "q.json"
    path.write_text("{kaputt", encoding="utf-8")
    monkeypatch.setattr(tq, "queue_path", lambda: path)
    assert tq.read_state()["seq"] == 0

    path.write_text("[1, 2]", encoding="utf-8")
    assert tq.read_state()["seq"] == 0


def test_write_drops_tmp_file_when_replace_fails(monkeypatch):
    def boom(*a, **k):
        raise OSError("replace kaputt")

    unlinked = []
    real_unlink = Path.unlink

    def fake_unlink(self, *a, **k):
        unlinked.append(self)
        raise OSError("unlink kaputt")

    monkeypatch.setattr(tq.os, "replace", boom)
    monkeypatch.setattr(Path, "unlink", fake_unlink)
    with pytest.raises(OSError):
        tq._write_unlocked(tq._empty_state())
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert unlinked, "tmp-Datei wurde nicht aufgeraeumt"


def test_enqueue_truncates_events_at_max():
    tq.reset()
    state = tq._read_unlocked()
    state["seq"] = 500
    state["events"] = [{"seq": i, "kind": "x", "plan_id": "p", "ts": 0} for i in range(1, 201)]
    tq._write_unlocked(state)

    assert tq.enqueue("x", "p") == 501
    assert len(tq.read_state()["events"]) == tq.MAX_EVENTS


def test_read_events_skips_foreign_plan():
    tq.reset()
    tq.enqueue("a", "mein-plan")
    tq.enqueue("b", "fremder-plan")
    assert [e["kind"] for e in tq.read_events("fremder-plan")] == ["b"]


def test_commit_watermark_ignores_non_positive():
    tq.reset()
    tq.commit_watermark(0)
    tq.commit_watermark(-3)
    assert tq.read_state()["last_seq"] == {}


def test_mark_emitted_trims_to_200():
    tq.reset()
    state = tq._read_unlocked()
    state["emitted"] = {f"k{i}": True for i in range(205)}
    tq._write_unlocked(state)

    tq.mark_emitted("neu")
    emitted = tq.read_state()["emitted"]
    assert len(emitted) == 200
    assert emitted["neu"] is True


def test_describe_reports_counts():
    tq.reset()
    tq.enqueue("a", "p")
    text = tq.describe()
    assert text.startswith("tts_queue:")
    assert "seq=1" in text


# ─── plan_hooks: Zellbreite, Session-Liveness, Banner-Schutz ─────────────────

def test_truncate_cells_respects_wide_characters():
    assert plan_hooks._truncate_cells("abcdef", 4) == "abc…"
    assert plan_hooks._truncate_cells("✅✅✅", 5) == "✅✅…"


def test_session_is_live_handles_all_shapes():
    now = datetime.now(timezone.utc)
    assert plan_hooks._session_is_live(None) is False
    assert plan_hooks._session_is_live("") is False
    assert plan_hooks._session_is_live("kaputt") is False
    assert plan_hooks._session_is_live((now - timedelta(seconds=5)).isoformat()) is True
    assert plan_hooks._session_is_live(
        (now - timedelta(seconds=5)).replace(tzinfo=None).isoformat()
    ) is True, "naiver Zeitstempel gilt als UTC"
    assert plan_hooks._session_is_live((now - timedelta(hours=5)).isoformat()) is False


def test_safe_section_makes_failures_visible():
    def boom():
        raise RuntimeError("kaputt")

    lines = plan_hooks._safe_section("test-teil", boom)
    assert len(lines) == 1
    assert "fehlgeschlagen" in lines[0]
    assert "RuntimeError" in lines[0]


# ─── tools/base.py: Signatur- und Index-Fehlerpfade ─────────────────────────

def _simple_plan(goal="coverage"):
    return plan_core.create_plan(goal, [
        {"id": "T1", "name": "a", "files": [], "verify": "test -f a"},
    ])


def test_plan_disk_signature_returns_none_on_read_error(monkeypatch):
    pid = _simple_plan("sig-read")
    real = Path.read_bytes

    def fake(self, *a, **k):
        if self.name == f"{pid}.json":
            raise OSError("nicht lesbar")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_bytes", fake)
    assert base_mod._plan_disk_signature(pid) is None


def test_plan_disk_signature_survives_stat_error(monkeypatch):
    pid = _simple_plan("sig-stat")

    def fake(self, *a, **k):
        raise OSError("kein stat")

    monkeypatch.setattr(Path, "stat", fake)
    sig = base_mod._plan_disk_signature(pid)
    assert sig is not None and sig[0] == 0


def test_save_plan_without_plan_id_is_rejected():
    with pytest.raises(ValueError, match="plan_id"):
        base_mod._save_plan({"goal": "ohne id", "tasks": {}})


def test_index_status_hint_handles_missing_and_broken_index(monkeypatch, tmp_path):
    index = tmp_path / "plans_index.json"
    monkeypatch.setattr(base_mod, "resolve_plans_index", lambda: index)
    assert base_mod.index_status_hint() == ""

    index.write_text("{kaputt", encoding="utf-8")
    assert base_mod.index_status_hint() == ""


def test_get_active_plan_drops_cache_on_corrupt_file(monkeypatch):
    pid = _simple_plan("korrupt")
    assert plan_core.set_active_plan(pid)
    assert base_mod._get_active_plan() is not None

    base_mod._plan_path(pid).write_text("{nope", encoding="utf-8")
    monkeypatch.setattr(base_mod, "_keep_cache_on_corruption", lambda _pid: False)
    assert base_mod._get_active_plan() is None


# ─── tools/auto.py: Repo-Overlap-Warnung ────────────────────────────────────

def test_warn_other_sessions_reports_repo_overlap(monkeypatch):
    monkeypatch.setattr(plan_core, "get_session_id", lambda: "meine-sid")
    pid = plan_core.create_plan("fremd", [
        {"id": "T1", "name": "a", "files": [], "verify": "test -f a"},
    ], repos=["/srv/repo-x"])
    coord_state.register_session("andere-sid", plan_id=pid, goal="fremd")

    warnings = auto._warn_other_sessions(["/srv/repo-x"])
    assert warnings and "repo-x" in warnings[0]


def test_warn_other_sessions_without_own_session_id(monkeypatch):
    monkeypatch.setattr(plan_core, "get_session_id", lambda: "")
    assert auto._warn_other_sessions(["/srv/repo-x"]) == []


# ─── plan_suggest / plan_mgmt: Tool-Wrapper ─────────────────────────────────

def test_plan_suggest_tool_requires_goal():
    assert "goal is required" in plan_suggest.plan_suggest_tool({})


def test_plan_time_tool_requires_action():
    assert "action is required" in plan_suggest.plan_time_tool({})


def test_duedate_without_task_id_uses_current_task():
    pid = _simple_plan("due")
    assert plan_core.set_active_plan(pid)
    out = plan_mgmt.plan_duedate_tool({"due": "2026-12-31"})
    assert "2026-12-31" in out


# ─── _fmt.py: Plain-Text-Fallback ohne rich ─────────────────────────────────

def test_fmt_falls_back_to_plain_text_without_rich(monkeypatch):
    """Der ImportError-Zweig in _fmt.py ist im Testenv toter Code (rich ist da).

    Ohne rich muessen alle Shims (Console/Panel/Table/Tree/Markdown) tragen —
    sonst bricht jedes Tool in einer schlanken Installation ab.
    """
    import importlib
    import sys

    import plan_follow._fmt as fmt_mod

    for name in ("rich", "rich.console", "rich.box", "rich.panel", "rich.table",
                 "rich.text", "rich.syntax", "rich.tree", "rich.markdown",
                 "rich.rule", "rich.style", "rich.theme", "rich.ansi"):
        monkeypatch.setitem(sys.modules, name, None)
    try:
        plain = importlib.reload(fmt_mod)
        assert plain.HAS_RICH is False
        assert "a" in plain.fmt_ok({"a": 1, "b": [1, 2]})
        assert "kaputt" in plain.fmt_err("kaputt")
        assert "warnung" in plain.fmt_warn("warnung")
        assert "hinweis" in plain.fmt_info("hinweis")
        assert "A" in plain.fmt_table([{"a": "A"}, {"a": "BB"}], ["a"], title="T")
        assert "A" in plain.fmt_table_simple([["A", "B"]], ["x", "y"], title="T")
        assert "root" in plain.fmt_tree("root", [
            {"name": "s1", "kind": "function", "line": 3,
             "children": [{"name": "c1", "kind": "class", "line": 4}]},
        ])
        assert "zeile" in plain.fmt_banner(["zeile"])
        assert "print(1)" in plain.fmt_code("print(1)", "python")
        assert "text" in plain.fmt_markdown("# text")
        assert plain.fmt_rule("titel") is not None
        assert "{}" in plain.fmt_json({})
        assert plain._strip_ansi("\x1b[31mx\x1b[0m") == "x"
    finally:
        monkeypatch.undo()
        importlib.reload(fmt_mod)
    assert fmt_mod.HAS_RICH is True


# ─── __init__.py: Hook-Namen-Erkennung ohne Quelle ──────────────────────────

def test_valid_hook_names_without_source_and_broken_ast(monkeypatch, tmp_path):
    import ast

    import plan_follow as pkg

    monkeypatch.setattr(pkg, "__file__", str(tmp_path / "a" / "b" / "c" / "__init__.py"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "leer"))
    assert pkg._valid_hook_names() == set()

    def boom(*a, **k):
        raise SyntaxError("kaputt")

    monkeypatch.setattr(ast, "parse", boom)
    monkeypatch.setattr(pkg, "__file__", str(__file__))
    assert pkg._valid_hook_names() == set()
