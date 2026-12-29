"""Regressionstests Bug-Hunt Runde 18, Welle 3 (plan_follow 0.8.21, Session bed6ed4c-3f7).

- R18-A6: ensure_stage_state-Reparatur sichert v0-Datei (.bak.v0).
- R18-A7: mutate_state_file wirft StageError, wenn Migration nicht sicherbar.
- R18-A8: tree_fingerprint ohne Repo ist CWD-unabhaengig.
- R18-A9/B5: on_session_finalize committet TTS-Watermark vor Drop; pending_emitted.
- R18-B6/B7: MCP HTTP 202 fuer Notifications; JSON-RPC-Batch.
- R18-B8: Notification-Pruning tolerant gegen Nicht-Dict-Eintraege.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

import pytest


@pytest.fixture
def stage_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE_GATE_DATA_DIR", str(tmp_path / "stage-data"))
    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "stage-data"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args: str) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    (root / "a.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    return root


def _create_plan(repo, *, kind: str = "fix", review_profile: str = "unit-test") -> str:
    from plan_follow.plan_tools import plan_create_tool

    pid = "r18w3-" + uuid.uuid4().hex[:8]
    plan_create_tool({
        "goal": "w3", "plan_id": pid, "repo": str(repo),
        "tasks": [{"id": "T1", "name": "T1", "kind": kind, "files": ["a.py"],
                   "verify": "test -f a.py", "review_profile": review_profile}],
    })
    return pid


# ─── R18-A6: Reparatur-Pfad sichert v0-Datei ─────────────────────────────────


def test_r18_a6_reparatur_v0_sichert_backup(stage_env, repo):
    from plan_follow import plan_stage_bridge as bridge

    pid = _create_plan(repo)
    sf = stage_env / pid / "T1" / "state.json"
    st = json.loads(sf.read_text(encoding="utf-8"))
    st["version"] = 0
    st["repo"] = ""
    st["files"] = [str(repo / "a.py")]
    st["base_head"] = None
    raw_v0 = json.dumps(st)
    sf.write_text(raw_v0, encoding="utf-8")
    assert not (sf.parent / "state.json.bak.v0").exists()

    task = {"id": "T1", "name": "T1", "kind": "fix", "files": ["a.py"],
            "verify": "test -f a.py"}
    bridge.ensure_stage_state(pid, task, repo=str(repo))

    st2 = json.loads(sf.read_text(encoding="utf-8"))
    assert st2.get("version") == 1
    assert st2.get("repo") == str(repo)
    assert st2.get("files") == ["a.py"]
    bak = sf.parent / "state.json.bak.v0"
    assert bak.exists(), "v0-Altdatei wurde ohne Backup ueberschrieben"
    assert bak.read_text(encoding="utf-8") == raw_v0


# ─── R18-A7: Backup-Fehler -> StageError statt stillem Skip ──────────────────


def test_r18_a7_backup_fehler_wirft_stageerror(stage_env, repo):
    from plan_follow.plan_stage.state import StageError, mutate_state_file

    pid = _create_plan(repo)
    sf = stage_env / pid / "T1" / "state.json"
    st = json.loads(sf.read_text(encoding="utf-8"))
    st["version"] = 0
    raw_v0 = json.dumps(st)
    sf.write_text(raw_v0, encoding="utf-8")
    (sf.parent / "state.json.bak.v0").mkdir()  # Backup-Ziel ist ein Verzeichnis

    called = {"n": 0}

    def mutate(cand: dict) -> bool:
        called["n"] += 1
        cand["goal"] = "neu"
        return True

    with pytest.raises(StageError):
        mutate_state_file(sf, mutate)

    assert called["n"] == 0, "Mutation lief trotz Fehler"
    assert sf.read_text(encoding="utf-8") == raw_v0, "Altdatei wurde veraendert"


# ─── R18-A8: tree_fingerprint ohne Repo ist CWD-unabhaengig ──────────────────


def test_r18_a8_tree_fingerprint_repo_less_cwd_stabil(tmp_path, monkeypatch):
    from plan_follow.plan_stage import gates

    dir_a = tmp_path / "cwdA"
    dir_b = tmp_path / "cwdB"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "a.py").write_text("x = 1\n")
    (dir_b / "a.py").write_text("x = 2\n")

    monkeypatch.chdir(dir_a)
    fp_a = gates.tree_fingerprint(None, ["a.py"], [], None)
    monkeypatch.chdir(dir_b)
    fp_b = gates.tree_fingerprint(None, ["a.py"], [], None)
    assert fp_a == fp_b, "relativer Pfad ohne Repo haengt noch am CWD"

    abs_fp = str(dir_a / "a.py")
    monkeypatch.chdir(dir_a)
    fp1 = gates.tree_fingerprint(None, [abs_fp], [], None)
    monkeypatch.chdir(dir_b)
    fp2 = gates.tree_fingerprint(None, [abs_fp], [], None)
    assert fp1 == fp2
    (dir_a / "a.py").write_text("x = 3\n")
    assert gates.tree_fingerprint(None, [abs_fp], [], None) != fp1


# ─── R18-A9/B5: TTS-Watermark beim Finalize + pending_emitted ────────────────


def test_r18_a9_finalize_committet_tts_watermark_vor_drop():
    from plan_follow import coord_state, plan_core
    from plan_follow import plan_hooks as ph
    from plan_follow.tools import base, tts_queue
    from plan_follow.tools import state as state_mod

    tts_queue.reset()
    plan = {"plan_id": "PT", "goal": "Ziel P", "current_task": "T1",
            "tasks": {"T1": {"id": "T1", "name": "t", "status": "in_progress"}}}
    (plan_core.PLANS_DIR / "PT.json").write_text(json.dumps(plan), encoding="utf-8")
    base._reset_cache()
    state_mod.STATE.active_plan = plan
    state_mod.STATE.active_plan_id = "PT"
    state_mod.STATE.active_plan_sig = base._plan_disk_signature("PT")
    coord_state.register_session("S1", plan_id="PT", goal="Ziel P")
    tts_queue.enqueue("plan_created", "PT", message="Ziel P")

    lines = ph._build_tts_banner("S1")
    assert any("TTS:event=plan_created" in line for line in lines), lines
    assert ph._tts_pending_watermark.get("PT")
    assert int((tts_queue.read_state().get("last_seq") or {}).get("PT", 0)) == 0

    ph.on_session_finalize(session_id="S1")

    assert int((tts_queue.read_state().get("last_seq") or {}).get("PT", 0)) > 0, (
        "Wasserzeichen wurde beim Finalize nicht persistiert"
    )
    lines2 = ph._build_tts_banner("S2")
    assert not any("TTS:event=plan_created" in line for line in lines2), lines2


def test_r18_b5_drop_session_maps_raeumt_pending_emitted():
    from plan_follow import plan_hooks as ph

    ph._tts_pending_emitted.clear()
    ph._tts_pending_emitted.update({"epilogue:PT:S1", "epilogue:PT:S2"})

    ph._drop_session_maps("S1", "PT")

    assert "epilogue:PT:S1" not in ph._tts_pending_emitted
    assert "epilogue:PT:S2" in ph._tts_pending_emitted


# ─── R18-B6/B7: MCP-Transport ────────────────────────────────────────────────


def test_r18_b7_jsonrpc_batch_dispatcht_und_filtert_notifications():
    from plan_follow import mcp_server as mcp

    answer = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}

    out = mcp.handle_request([answer, note])
    assert isinstance(out, list) and len(out) == 1, out
    assert out[0].get("id") == 1 and "result" in out[0]

    assert mcp.handle_request([note]) is None

    empty = mcp.handle_request([])
    assert isinstance(empty, dict) and empty["error"]["code"] == -32600, empty

    bad = mcp.handle_request([1, "x"])
    assert isinstance(bad, list) and all(r["error"]["code"] == -32600 for r in bad), bad

    number = mcp.handle_request(7)
    assert isinstance(number, dict) and number["error"]["code"] == -32600, number


def test_r18_b6_http_notification_antwortet_202_ohne_body():
    import io
    from unittest.mock import MagicMock

    from plan_follow import mcp_server as mcp

    cls = mcp._handler_class()
    body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
    handler = object.__new__(cls)
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.send_response = MagicMock()
    handler.send_header = MagicMock()
    handler.end_headers = MagicMock()

    handler.do_POST()

    handler.send_response.assert_called_once_with(202)
    assert handler.wfile.getvalue() == b"", handler.wfile.getvalue()


def test_r18_b7_http_batch_antwortet_200_mit_liste():
    import io
    from unittest.mock import MagicMock

    from plan_follow import mcp_server as mcp

    cls = mcp._handler_class()
    body = json.dumps([
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ]).encode()
    handler = object.__new__(cls)
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.send_response = MagicMock()
    handler.send_header = MagicMock()
    handler.end_headers = MagicMock()

    handler.do_POST()

    handler.send_response.assert_called_once_with(200)
    payload = json.loads(handler.wfile.getvalue())
    assert isinstance(payload, list) and len(payload) == 1 and payload[0]["id"] == 1


# ─── R18-B8: Notification-Pruning tolerant gegen Nicht-Dict-Eintraege ────────


def test_r18_b8_prune_notifications_ueberlebt_nicht_dict_eintraege():
    from plan_follow import coord_state as cs

    cs._atomic_write(cs.NOTIFICATIONS_FILE, {
        "S-GUT": [{"timestamp": "2020-01-01T00:00:00", "message": "alt"}],
        "S-KAPUTT": ["kein-dict", {"timestamp": "2020-01-01T00:00:00", "message": "alt2"}],
    })

    removed = cs._prune_notifications_locked(set())

    assert removed == 3, removed
    left = cs._atomic_read(cs.NOTIFICATIONS_FILE)
    assert not left, left
    cs.cleanup_stale_sessions(60)  # darf nicht mehr werfen


def test_r18_b8_prune_behaelt_gueltige_zukunft_eintraege():
    from plan_follow import coord_state as cs

    cs._atomic_write(cs.NOTIFICATIONS_FILE, {
        "S-NEU": ["kaputt", None,
                  {"timestamp": "2999-01-01T00:00:00+00:00", "message": "neu"}],
    })

    removed = cs._prune_notifications_locked(set())

    assert removed == 2, removed
    left = cs._atomic_read(cs.NOTIFICATIONS_FILE)
    assert [e["message"] for e in left["S-NEU"]] == ["neu"], left
