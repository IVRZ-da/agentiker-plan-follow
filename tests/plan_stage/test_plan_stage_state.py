"""State-Layer: Stufen-Matrix, Validierung, Atomar, Lock, advance."""

from __future__ import annotations

import pytest
from plan_follow.plan_stage import state as st


def _green(state: dict) -> dict:
    state["gates"][state["stage"]] = {"status": "pass", "reason": "ok", "evidence": {}}
    state["stale"] = False
    state["gate_fingerprint"] = None
    return state


def test_stages_for_grades():
    assert st.stages_for("S") == ["implement", "verify"]
    assert st.stages_for("M") == ["understand", "implement", "verify", "review"]
    assert st.stages_for("L") == [
        "understand", "design", "implement", "verify", "review", "release",
    ]


def test_stages_for_unknown_grade_raises():
    with pytest.raises(st.StageError, match="Grade"):
        st.stages_for("XL")


def test_create_state_defaults():
    state = st.create_state("t1")
    assert state["stage"] == "understand"
    assert state["grade"] == "M"
    assert state["status"] == "active"
    assert state["stages"] == ["understand", "implement", "verify", "review"]


def test_create_state_requires_task_id():
    with pytest.raises(st.StageError, match="task_id"):
        st.create_state("   ")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.pop("stage"),
        lambda s: s.__setitem__("grade", "XXX"),
        lambda s: s.__setitem__("status", "weird"),
        lambda s: s.__setitem__("stages", ["implement"]),
        lambda s: s.__setitem__("files", "a.py"),
        lambda s: s.__setitem__("gates", []),
        lambda s: s.__setitem__("stage", "release"),
    ],
)
def test_validate_rejects_invalid(mutate):
    state = st.create_state("t1")
    mutate(state)
    with pytest.raises(st.StageError):
        st.validate_state(state)


def test_save_load_roundtrip_and_no_tmp_left():
    state = st.create_state("t1")
    path = st.save_state(state)
    assert path.exists()
    assert list(path.parent.glob("*.tmp.*")) == []
    loaded = st.load_state(None, "t1")
    assert loaded["task_id"] == "t1" and loaded["stage"] == "understand"


def test_load_missing_raises():
    with pytest.raises(st.StageError, match="Kein Stage-State"):
        st.load_state(None, "nope")


def test_load_corrupt_raises():
    path = st.save_state(st.create_state("t1"))
    path.write_text("{defekt", encoding="utf-8")
    with pytest.raises(st.StageError, match="nicht lesbar"):
        st.load_state(None, "t1")


def test_advance_blocked_without_gate():
    state = st.create_state("t1", grade="S")
    with pytest.raises(st.StageError, match="nicht gruen"):
        st.advance(state)


def test_advance_walks_to_done():
    state = st.create_state("t1", grade="S")
    _green(state)
    st.advance(state)
    assert state["stage"] == "verify" and state["status"] == "active"
    _green(state)
    st.advance(state)
    assert state["status"] == "done"
    assert state["history"][-1]["to"] == "done"


def test_advance_blocked_when_stale():
    state = st.create_state("t1", grade="S")
    _green(state)
    state["stale"] = True
    with pytest.raises(st.StageError, match="stale"):
        st.advance(state)


def test_advance_rejected_when_not_active():
    state = st.create_state("t1", grade="S")
    state["status"] = "aborted"
    with pytest.raises(st.StageError, match="aborted"):
        st.advance(state)


def test_abort_requires_reason():
    state = st.create_state("t1")
    with pytest.raises(st.StageError, match="reason"):
        st.abort(state, "  ")
    st.abort(state, "nicht mehr noetig")
    assert state["status"] == "aborted"
    assert state["history"][-1]["to"] == "aborted"


def test_active_pointer_follows_active_and_clears_on_done():
    state = st.create_state("t1", grade="S")
    st.save_state(state)
    assert st.load_active()["task_id"] == "t1"
    _green(state)
    st.advance(state)
    st.save_state(state)
    assert st.load_active()["task_id"] == "t1"
    _green(state)
    st.advance(state)
    st.save_state(state)
    assert st.load_active() is None


def test_abort_clears_active_pointer():
    state = st.create_state("t1", grade="S")
    st.save_state(state)
    assert st.active_pointer().exists()
    assert st.load_active()["task_id"] == "t1"
    st.abort(state, "obsolet")
    st.save_state(state)
    assert not st.active_pointer().exists()
    assert st.load_active() is None


def test_list_states_skips_corrupt(tmp_path):
    st.save_state(st.create_state("t1"))
    bad = tmp_path / "data" / "manual" / "broken" / "state.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{kaputt", encoding="utf-8")
    tasks = st.list_states()
    assert [t["task_id"] for t in tasks] == ["t1"]


def test_update_state_locked():
    import fcntl
    import threading
    import time

    from plan_follow.plan_stage import state as st
    from plan_follow.plan_stage.paths import state_path

    created = st.create_state("t1", grade="S")
    st.save_state(created)
    lock_file = state_path(None, "t1").parent / ".lock"
    done: list[int] = []

    def worker() -> None:
        def mutate(state: dict) -> int:
            state["counter"] = int(state.get("counter") or 0) + 1
            return state["counter"]

        done.append(st.update_state(None, "t1", mutate))

    fh = lock_file.open("w", encoding="utf-8")
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    thread = threading.Thread(target=worker)
    thread.start()
    time.sleep(0.25)
    assert done == []                        # wartet auf den Task-Lock
    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    fh.close()
    thread.join(timeout=3)
    assert done == [1]
    assert st.load_state(None, "t1")["counter"] == 1

    errors: list[Exception] = []

    def bump() -> None:
        try:
            for _ in range(10):
                def mutate(state: dict) -> int:
                    state["counter"] = int(state.get("counter") or 0) + 1
                    return state["counter"]

                st.update_state(None, "t1", mutate)
        except Exception as exc:  # pragma: no cover - nur bei Lock-Fehler
            errors.append(exc)

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert not errors
    assert st.load_state(None, "t1")["counter"] == 41
