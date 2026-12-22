"""Cross-Session-Notify: Projekt-Scope, Cooldown und Notification-Dedupe.

Befund 2026-12-22: jede andere Session bekam bei jedem pytest/git-Befehl eine
Warnung ("bin in deinem Projekt aktiv") — ohne Projektbezug, ohne Dedupe.
1.532 ungelesene Eintraege / 769 KB in 6 Tagen, 93 Sender, 851 exakte Dubletten.
"""

from __future__ import annotations

import time

import pytest


@pytest.fixture
def mock_time(monkeypatch):
    fake_time = [1000.0]

    def _monotonic():
        return fake_time[0]

    monkeypatch.setattr(time, "monotonic", _monotonic)
    return fake_time


# ─── coord_state: identische ungelesene Nachrichten werden nicht gestapelt ───


def test_send_notification_dedupes_identical_unread():
    from plan_follow import coord_state

    coord_state.clear_notifications("bob")
    a = coord_state.send_notification("alice", "bob", "⚠️ identische Warnung")
    b = coord_state.send_notification("alice", "bob", "⚠️ identische Warnung")
    c = coord_state.send_notification("alice", "bob", "⚠️ identische Warnung")

    assert a["id"] == b["id"] == c["id"]
    pending = coord_state.get_notifications("bob", mark_read=False)
    assert len(pending) == 1


def test_send_notification_other_sender_or_text_still_appends():
    from plan_follow import coord_state

    coord_state.clear_notifications("bob")
    coord_state.send_notification("alice", "bob", "Text A")
    coord_state.send_notification("charlie", "bob", "Text A")
    coord_state.send_notification("alice", "bob", "Text B")

    pending = coord_state.get_notifications("bob", mark_read=False)
    assert len(pending) == 3


def test_send_notification_appends_again_after_read():
    from plan_follow import coord_state

    coord_state.clear_notifications("bob")
    coord_state.send_notification("alice", "bob", "Warnung")
    gelesen = coord_state.get_notifications("bob")  # mark_read=True drainiert
    assert len(gelesen) == 1
    coord_state.send_notification("alice", "bob", "Warnung")
    assert len(coord_state.get_notifications("bob", mark_read=False)) == 1


# ─── Projekt-Scope-Helfer ────────────────────────────────────────────────────


def test_project_roots_nur_deklarierte_repos_und_cwd():
    from plan_follow.plan_hooks import _project_roots

    plan = {"repo": "/home/jo/repo", "repos": ["/home/jo/repo", "/tmp/x/"]}
    assert _project_roots(plan, {"cwd": "/home/jo/repo/sub"}) == [
        "/home/jo/repo",
        "/tmp/x",
        "/home/jo/repo/sub",
    ]
    assert _project_roots(None, {"cwd": ""}) == []
    assert _project_roots({"tasks": {}}, {}) == []


def test_projects_overlap_nested_und_fremd():
    from plan_follow.plan_hooks import _projects_overlap

    assert _projects_overlap(["/home/jo/a"], ["/home/jo/a"])
    assert _projects_overlap(["/home/jo/a"], ["/home/jo/a/sub"])
    assert _projects_overlap(["/home/jo/a/sub"], ["/home/jo/a"])
    # Prefix-Falle: /home/jo/ab ist NICHT /home/jo/a
    assert not _projects_overlap(["/home/jo/a"], ["/home/jo/ab"])
    assert not _projects_overlap(["/home/jo/a"], ["/home/jo/b"])
    assert not _projects_overlap([], ["/home/jo/a"])


def test_load_plan_json_lehnt_ungueltige_ids_ab():
    from plan_follow.plan_hooks import _load_plan_json

    assert _load_plan_json("") is None
    assert _load_plan_json("../../etc/passwd") is None
    assert _load_plan_json("nicht-vorhanden") is None


# ─── Hook: nur Sessions im selben Projekt, mit Cooldown ──────────────────────


def _run_terminal_hook(monkeypatch, cmd, my_plan, other_sessions, sent):
    import plan_follow.coord_state as cs
    from plan_follow import plan_hooks

    monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: my_plan)
    monkeypatch.setattr(
        plan_hooks, "_load_plan_json", lambda pid: other_sessions.get("_plans", {}).get(pid)
    )
    monkeypatch.setattr(plan_hooks.plan_core, "get_session_id", lambda: "my-session")
    monkeypatch.setattr(plan_hooks.plan_core, "record_tool_call", lambda *a, **k: None)
    monkeypatch.setattr(plan_hooks.plan_core, "record_drift_warning", lambda msg: None)
    monkeypatch.setattr(plan_hooks, "_refresh_snapshots", lambda *a, **k: None)
    monkeypatch.setattr(plan_hooks, "_commit_tts_state", lambda: None)
    monkeypatch.setattr(
        cs,
        "get_sessions",
        lambda: {k: v for k, v in other_sessions.items() if k != "_plans"},
    )
    monkeypatch.setattr(
        cs,
        "send_notification",
        lambda from_session=None, to_session=None, message="", kind="info": sent.append(
            (to_session, message)
        ),
    )
    plan_hooks.on_post_tool_call(
        tool_name="terminal", duration_ms=10, status="ok", args={"command": cmd}
    )


def test_hook_warned_nur_sessions_im_gleichen_repo(monkeypatch, mock_time):
    from plan_follow import plan_hooks

    monkeypatch.setattr(plan_hooks, "_cross_notify_last", {})
    sent = []
    others = {
        "same-repo": {"plan_id": "p-same"},
        "other-repo": {"plan_id": "p-other"},
        "no-plan": {"plan_id": ""},
        "_plans": {
            "p-same": {"repo": "/home/jo/proj-a"},
            "p-other": {"repo": "/home/jo/proj-b"},
        },
    }
    _run_terminal_hook(
        monkeypatch, "pytest tests/", {"plan_id": "mine", "repo": "/home/jo/proj-a"}, others, sent
    )

    assert [sid for sid, _ in sent] == ["same-repo"]


def test_hook_ohne_eigenes_projekt_warnt_niemanden(monkeypatch, mock_time):
    from plan_follow import plan_hooks

    monkeypatch.setattr(plan_hooks, "_cross_notify_last", {})
    sent = []
    others = {
        "same-repo": {"plan_id": "p-same"},
        "_plans": {"p-same": {"repo": "/home/jo/proj-a"}},
    }
    _run_terminal_hook(monkeypatch, "pytest tests/", {"plan_id": "mine"}, others, sent)
    assert sent == []


def test_hook_cooldown_verhindert_wiederholte_warnung(monkeypatch, mock_time):
    from plan_follow import plan_hooks

    monkeypatch.setattr(plan_hooks, "_cross_notify_last", {})
    sent = []
    others = {
        "same-repo": {"plan_id": "p-same"},
        "_plans": {"p-same": {"repo": "/home/jo/proj-a"}},
    }
    my_plan = {"plan_id": "mine", "repo": "/home/jo/proj-a"}

    _run_terminal_hook(monkeypatch, "pytest tests/", my_plan, others, sent)
    _run_terminal_hook(monkeypatch, "pytest tests/", my_plan, others, sent)
    assert len(sent) == 1

    # Cooldown abgelaufen -> wieder erlaubt
    mock_time[0] += plan_hooks._CROSS_NOTIFY_COOLDOWN + 1
    _run_terminal_hook(monkeypatch, "pytest tests/", my_plan, others, sent)
    assert len(sent) == 2

    # Anderer Befehl hat einen eigenen Cooldown-Schluessel
    _run_terminal_hook(monkeypatch, "git commit -m x", my_plan, others, sent)
    assert len(sent) == 3
