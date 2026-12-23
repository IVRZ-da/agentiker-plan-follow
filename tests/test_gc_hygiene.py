"""A2 (0.8.11): Hygiene — .bak-Waisen, archive_stale-Zaehler, on_session_finalize, tts-GC."""

from __future__ import annotations

import json
import os
import time

from plan_follow import plan_core, plan_hooks
from plan_follow.tools import base as base_mod
from plan_follow.tools import plan_mgmt, tts_queue


def _touch(path, age_days: float) -> None:
    ts = time.time() - age_days * 86400
    os.utime(path, (ts, ts))


def _plan_dict(pid: str) -> dict:
    return {
        "plan_id": pid,
        "goal": "gc",
        "created": "2026-12-01T10:00:00+00:00",
        "plan_version": "1",
        "repo": "",
        "current_task": "t1",
        "tasks": {
            "t1": {
                "id": "t1", "status": "pending", "name": "T", "files": [], "globs": [],
                "verify": "", "review_profile": "none", "review_result": None,
                "depends_on": [], "kind": "",
            }
        },
    }


def test_tts_gc_entfernt_watermarks_und_emitted_toter_plaene(tmp_path):
    plans = tmp_path
    (plans / "archived").mkdir()
    (plans / "keep-plan.json").write_text("{}", encoding="utf-8")
    (plans / "archived" / "arch-plan.json").write_text("{}", encoding="utf-8")

    tts_queue.reset()
    tts_queue.commit_watermark(5, "keep-plan")
    tts_queue.commit_watermark(6, "arch-plan")
    tts_queue.commit_watermark(7, "weg-plan")
    tts_queue.mark_emitted(tts_queue.epilogue_key("keep-plan", "s1"))
    tts_queue.mark_emitted(tts_queue.epilogue_key("weg-plan", "s2"))

    res = tts_queue.gc(plans_dir=plans)
    assert res["status"] == "ok"
    assert res["removed"]["watermarks"] == 1
    assert res["removed"]["emitted"] == 1
    state = tts_queue._read_unlocked()
    assert set(state["last_seq"]) == {"keep-plan", "arch-plan"}
    assert set(state["emitted"]) == {tts_queue.epilogue_key("keep-plan", "s1")}

    # idempotent: zweiter Lauf entfernt nichts mehr
    again = tts_queue.gc(plans_dir=plans)
    assert again["removed"] == {"watermarks": 0, "emitted": 0, "events": 0}


def test_tts_gc_event_ttl(tmp_path):
    tts_queue.reset()
    seq_alt = tts_queue.enqueue("plan_created", "keep-plan", message="alt")
    seq_neu = tts_queue.enqueue("plan_created", "keep-plan", message="neu")
    state = tts_queue._read_unlocked()
    state["events"][0]["ts"] = time.time() - 20 * 86400
    state["events"][1]["ts"] = time.time()
    tts_queue._write_unlocked(state)
    (tmp_path / "keep-plan.json").write_text("{}", encoding="utf-8")

    res = tts_queue.gc(plans_dir=tmp_path)
    assert res["removed"]["events"] == 1
    events = tts_queue._read_unlocked()["events"]
    assert [e["seq"] for e in events] == [seq_neu]
    assert seq_alt != seq_neu


def test_archive_stale_zaehlt_backups_und_tts_gc(monkeypatch, tmp_path):
    pid = "stale-archiv-plan"
    plan_path = plan_core.PLANS_DIR / f"{pid}.json"
    plan_path.write_text(json.dumps(_plan_dict(pid)), encoding="utf-8")
    _touch(plan_path, 40)  # aelter als default 14 Tage, kein Schutz aktiv
    old_bak = plan_core.PLANS_DIR / "waise.json.bak"
    old_bak.write_text("{}", encoding="utf-8")
    _touch(old_bak, 20)

    res = plan_mgmt.archive_stale_plans(older_than_days=14, dry_run=False)

    assert res.get("status") == "archived", res
    assert pid in res.get("archived_ids", [])
    assert res.get("backups_removed", 0) >= 1
    assert not old_bak.exists()
    assert "tts_gc" in res
    assert not plan_path.exists()
    assert (plan_core.PLANS_DIR / "archived" / f"{pid}.json").exists()


def test_on_session_finalize_raeumt_auf(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(base_mod, "prune_plan_backups",
                        lambda *a, **k: calls.append("prune") or 0)
    monkeypatch.setattr(tts_queue, "gc", lambda *a, **k: calls.append("gc") or {"removed": {}})
    monkeypatch.setattr(plan_hooks, "_hook_active_plan", lambda: None)

    plan_hooks.on_session_finalize(session_id="s-finalize-test")

    assert calls == ["prune", "gc"]


def test_on_session_end_bleibt_folgenlos(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(base_mod, "prune_plan_backups",
                        lambda *a, **k: calls.append("prune") or 0)
    monkeypatch.setattr(tts_queue, "gc", lambda *a, **k: calls.append("gc") or {})
    plan_hooks.on_session_end(turn_id="t1", completed=True)
    assert calls == []
