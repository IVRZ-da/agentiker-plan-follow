"""State-Version + Migration (0.6.10).

STATE_VERSION bleibt 1 (kein Schemawechsel). validate_state kennt 'version'
(fehlend = v1, unbekannt/hoeher = StageError), migrate_state haengt an einer
Registry mit einem synthetischen v0-Fixture, load_state migriert Altdateien
mit Backup.
"""
from __future__ import annotations

import json
import os as _os

import pytest
from plan_follow.plan_stage import state as st
from plan_follow.plan_stage.paths import state_path


def _make(task_id: str = "t1", plan_id: str = "p1") -> dict:
    return st.create_state(task_id, plan_id=plan_id, grade="M", goal="G", files=["a.py"])


def _write(state: dict, plan_id: str = "p1", task_id: str = "t1"):
    path = state_path(plan_id, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def test_state_version_bleibt_1():
    assert st.STATE_VERSION == 1


def test_validate_ohne_version_gilt_als_v1():
    s = _make()
    s.pop("version", None)
    st.validate_state(s)
    assert st.state_version(s) == 1


def test_validate_unbekannte_version_wirft():
    s = _make()
    s["version"] = 99
    with pytest.raises(st.StageError):
        st.validate_state(s)


def test_validate_nicht_numerische_version_wirft():
    s = _make()
    s["version"] = "eins"
    with pytest.raises(st.StageError):
        st.validate_state(s)


def test_state_version_bool_ist_ungueltig():
    with pytest.raises(st.StageError):
        st.state_version({"version": True})


def test_migrate_state_ist_noop_bei_aktueller_version():
    s = _make()
    vorher = json.loads(json.dumps(s))
    assert st.migrate_state(s) is s
    assert s == vorher


def test_migrate_state_hebt_synthetisches_v0_fixture_auf_v1():
    s = _make()
    s["version"] = 0
    out = st.migrate_state(s)
    assert out["version"] == 1
    assert out["task_id"] == "t1"


def test_migrate_state_ohne_schritt_wirft(monkeypatch):
    s = _make()
    s["version"] = 0
    monkeypatch.setattr(st, "MIGRATIONS", {})
    with pytest.raises(st.StageError):
        st.migrate_state(s)


def test_migrate_state_zu_neu_wirft():
    s = _make()
    s["version"] = st.STATE_VERSION + 1
    with pytest.raises(st.StageError):
        st.migrate_state(s)


def test_migrate_state_migration_ohne_versionsprung_wirft(monkeypatch):
    s = _make()
    s["version"] = 0
    monkeypatch.setattr(st, "MIGRATIONS", {0: lambda x: x})
    with pytest.raises(st.StageError):
        st.migrate_state(s)


def test_load_state_migriert_altdatei_und_sichert_backup():
    s = _make()
    s["version"] = 0
    path = _write(s)

    loaded = st.load_state("p1", "t1")

    assert loaded["version"] == 1
    backup = path.with_name(f"{path.name}.bak.v0")
    assert backup.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
    assert json.loads(backup.read_text(encoding="utf-8"))["version"] == 0
    # zweiter Load ist idempotent
    assert st.load_state("p1", "t1")["version"] == 1


def test_load_state_aktueller_state_kein_backup():
    path = _write(_make())

    st.load_state("p1", "t1")

    assert not path.with_name(f"{path.name}.bak.v1").exists()


def test_validate_state_version_0_wirft():
    s = _make()
    s["version"] = 0
    with pytest.raises(st.StageError):
        st.validate_state(s)


def test_migrate_state_sprung_ueber_version_wirft(monkeypatch):
    s = _make()
    s["version"] = 0
    monkeypatch.setattr(st, "MIGRATIONS", {0: lambda x: {**x, "version": 2}})
    with pytest.raises(st.StageError):
        st.migrate_state(s)


def test_update_state_auf_v0_state_blockiert_nicht():
    # Deadlock-Regression: update_state haelt den Lock und rief load_state, das
    # fuer die Migration denselben flock erneut nahm (Review p5, high).
    import signal

    s = _make()
    s["version"] = 0
    _write(s)

    def _alarm(*_args):
        raise AssertionError("Deadlock: update_state blockiert auf dem eigenen Lock")

    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(10)
    try:
        st.update_state("p1", "t1", lambda state: state.setdefault("goal", "X"))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)

    loaded = st.load_state("p1", "t1")
    assert loaded["version"] == 1


def test_backup_fehler_verhindert_den_migrations_write():
    s = _make()
    s["version"] = 0
    path = _write(s)
    backup = path.with_name(f"{path.name}.bak.v0")
    backup.mkdir()  # Backup-Ziel ist ein Verzeichnis -> write_text scheitert

    loaded = st.load_state("p1", "t1")

    assert loaded["version"] == 1  # in-memory migriert
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 0  # Datei unangetastet


def test_load_state_readonly_dir_gibt_in_memory_state():
    if _os.geteuid() == 0:
        pytest.skip("chmod 0o500 blockiert als root keine Schreibzugriffe")

    s = _make()
    s["version"] = 0
    path = _write(s)
    _os.chmod(path.parent, 0o500)
    try:
        loaded = st.load_state("p1", "t1")
    finally:
        _os.chmod(path.parent, 0o700)

    assert loaded["version"] == 1
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 0


def test_update_state_bricht_bei_backup_fehler_ab():
    s = _make()
    s["version"] = 0
    path = _write(s)
    path.with_name(f"{path.name}.bak.v0").mkdir()

    with pytest.raises(st.StageError):
        st.update_state("p1", "t1", lambda state: state.setdefault("goal", "X"))

    # Altdatei unangetastet: kein Write ohne Backup (Review p5 R2).
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 0


def test_active_states_migriert_v0():
    s = _make()
    s["version"] = 0
    _write(s)

    aktive = st.active_states()

    assert [x["task_id"] for x in aktive] == ["t1"]
    assert aktive[0]["version"] == 1


def test_migrations_write_nutzt_den_stand_unter_dem_lock(monkeypatch):
    import contextlib

    s = _make()
    s["version"] = 0
    s["goal"] = "ALT"
    path = _write(s)
    real_locked = st._locked
    einmal = {"done": False}

    @contextlib.contextmanager
    def racing_locked(p):
        if not einmal["done"]:
            einmal["done"] = True
            data = json.loads(path.read_text(encoding="utf-8"))
            data["goal"] = "NEU"
            path.write_text(json.dumps(data), encoding="utf-8")
        with real_locked(p):
            yield

    monkeypatch.setattr(st, "_locked", racing_locked)
    loaded = st.load_state("p1", "t1")

    assert loaded["goal"] == "NEU"


def test_bridge_validate_prueft_version():
    from plan_follow import plan_stage_bridge as bridge

    s = _make()
    s["version"] = 99
    with pytest.raises(bridge.StageBridgeError):
        bridge.validate_state(s)


def test_bridge_read_stage_state_migriert_v0():
    from plan_follow import plan_stage_bridge as bridge

    s = _make()
    s["version"] = 0
    path = bridge.stage_state_path("p1", "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(s), encoding="utf-8")

    loaded = bridge.read_stage_state("p1", "t1")

    assert loaded is not None and loaded["version"] == 1
