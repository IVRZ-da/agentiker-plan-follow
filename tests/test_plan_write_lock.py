"""Regression: Planschreiben laeuft unter einem exklusiven Lock.

Bughunt 2026-11-22 (P1): Signaturpruefung und ``os.replace`` lagen in zwei
Schritten. Zwei Schreiber konnten beide die Pruefung bestehen und dann beide
schreiben — der letzte gewinnt, der erste Commit ist verloren (gemessen: 2 von 4
Laeufen).
"""

import threading
import time

from plan_follow.tools.base import plan_write_lock
from plan_follow.tools.resolver import resolve_plans_dir


def _lock_file(plan_id: str):
    return resolve_plans_dir() / ".locks" / f"{plan_id}.lock"


def test_lock_is_exclusive():
    """Zwei Schreiber duerfen sich nicht verschraenken."""
    order: list[str] = []

    def worker(name: str) -> None:
        with plan_write_lock("locktest", timeout=10):
            order.append(f"{name}-enter")
            time.sleep(0.05)
            order.append(f"{name}-exit")

    threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(order) == 4, order
    first, second = order[0], order[1]
    assert first.endswith("-enter"), order
    assert second.endswith("-exit"), f"Lock war nicht exklusiv: {order}"
    assert first.split("-")[0] == second.split("-")[0], order


def test_lock_file_is_removed_after_release():
    with plan_write_lock("lockleft"):
        assert _lock_file("lockleft").exists()
    assert not _lock_file("lockleft").exists()


def test_stale_lock_is_reclaimed():
    """Ein Leichen-Lock (abgestuerzter Prozess) blockiert nicht dauerhaft."""
    lock = _lock_file("stale")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("999999")
    old = time.time() - 3600
    import os
    os.utime(lock, (old, old))

    started = time.monotonic()
    with plan_write_lock("stale", timeout=2):
        elapsed = time.monotonic() - started

    assert elapsed < 1.0, f"Leichen-Lock nicht uebernommen ({elapsed:.2f}s)"
    assert not lock.exists()


def test_save_plan_leaves_no_lock_behind():
    from plan_follow import plan_core

    task = plan_core._load_plan
    plan = {
        "plan_id": "savelock",
        "goal": "lock-check",
        "tasks": {"t1": {"id": "t1", "name": "x", "status": "pending"}},
        "current_task": "t1",
        "created_at": "2026-11-22T00:00:00+00:00",
        "status": "active",
    }
    plan_core._save_plan(plan)
    plan_core._save_plan(plan)

    assert task("savelock") is not None
    assert not _lock_file("savelock").exists()
