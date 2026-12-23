"""Coverage-Tests fuer plan_stage/hooks.py (0.8.13, c1b)."""

from __future__ import annotations

from plan_follow.plan_stage import hooks


def test_arg_paths_listen_keys():
    paths = hooks._arg_paths({"files": ["a.py", " ", "/b.py"], "path": "c.py"})
    assert paths == ["c.py", "a.py", "/b.py"]


def test_rel_in_repo_zweige(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert hooks._rel_in_repo("", "a.py") is None
    assert hooks._rel_in_repo(str(repo), "a.py") == "a.py"
    assert hooks._rel_in_repo(str(repo), "/etc/passwd") is None


def test_matches_changes_leer():
    assert hooks._matches_changes({"files": ["a.py"]}, None) is True


def test_on_pre_llm_call_exception(monkeypatch):
    monkeypatch.setattr(hooks, "load_active",
                        lambda k: (_ for _ in ()).throw(RuntimeError("kaputt")))
    assert hooks.on_pre_llm_call(session_id="s") is None


def test_on_pre_verify_stage_und_exception(monkeypatch):
    monkeypatch.setattr(hooks, "load_active",
                        lambda k: {"repo": "", "stage": "review", "plan_id": "p"})
    monkeypatch.setattr(hooks, "load_config", lambda repo: {"strictness": "warn"})
    assert hooks.on_pre_verify(session_id="s") is None

    monkeypatch.setattr(hooks, "load_active",
                        lambda k: (_ for _ in ()).throw(RuntimeError("kaputt")))
    assert hooks.on_pre_verify(session_id="s") is None


def test_on_post_tool_call_kein_state_und_fehler(monkeypatch):
    monkeypatch.setattr(hooks, "load_active", lambda k: None)
    # kein State -> continue im Loop, kein Fehler
    assert hooks.on_post_tool_call(tool_name="write_file", args={}, session_id="s") is None

    monkeypatch.setattr(hooks, "load_active",
                        lambda k: (_ for _ in ()).throw(RuntimeError("kaputt")))
    assert hooks.on_post_tool_call(tool_name="write_file", args={}, session_id="s") is None


def test_on_post_tool_call_update_state_exception(monkeypatch, tmp_path):
    state = {
        "plan_id": "p", "task_id": "t", "repo": str(tmp_path), "stale": False,
        "files": ["a.py"], "globs": [], "gates": {"verify": {"status": "pass"}},
    }
    monkeypatch.setattr(hooks, "load_active", lambda k: state)
    monkeypatch.setattr(hooks, "load_config", lambda repo: {"strictness": "warn"})
    monkeypatch.setattr(hooks, "update_state",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("state")))
    assert hooks.on_post_tool_call(
        tool_name="write_file", args={"path": "a.py"}, session_id="s"
    ) is None


def test_on_subagent_stop_guards_und_exception(monkeypatch, tmp_path):
    monkeypatch.setattr(hooks, "_extract_review", lambda s: None)
    assert hooks.on_subagent_stop(child_summary="x", session_id="s") is None

    monkeypatch.setattr(hooks, "_extract_review",
                        lambda s: {"verdict": "maybe", "nonce": "n"})
    assert hooks.on_subagent_stop(child_summary="x", session_id="s") is None

    monkeypatch.setattr(hooks, "_extract_review",
                        lambda s: {"verdict": "pass", "nonce": "n"})
    monkeypatch.setattr(hooks, "load_active", lambda k: None)
    monkeypatch.setattr(hooks, "active_states",
                        lambda: [None, {"status": "completed", "stage": "review"}])
    assert hooks.on_subagent_stop(child_summary="x", session_id="s") is None

    monkeypatch.setattr(hooks, "_extract_review",
                        lambda s: (_ for _ in ()).throw(RuntimeError("parse")))
    assert hooks.on_subagent_stop(child_summary="x", session_id="s") is None


def test_on_subagent_stop_mutate_guards(monkeypatch):
    state = {
        "plan_id": "p", "task_id": "t", "status": "active", "stage": "review",
        "pending_review": {"nonce": "n"},
    }
    monkeypatch.setattr(hooks, "_extract_review",
                        lambda s: {"verdict": "pass", "nonce": "n", "findings": []})
    monkeypatch.setattr(hooks, "load_active", lambda k: state)
    monkeypatch.setattr(hooks, "active_states", lambda: [])
    results = []

    def fake_update(plan_id, task_id, mutate):
        results.append(mutate({"status": "pending", "stage": "review"}))
        results.append(mutate({"status": "active", "stage": "review",
                               "pending_review": {"nonce": "anders"}}))

    monkeypatch.setattr(hooks, "update_state", fake_update)
    hooks.on_subagent_stop(child_summary="x", session_id="s")
    assert results == [False, False]
