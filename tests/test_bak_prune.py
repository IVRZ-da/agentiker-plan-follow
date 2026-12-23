"""TTL-Cleanup fuer Plan-``.json.bak``-Backups (Befund 2026-12-22).

``_save_plan_locked`` legt vor jedem Ueberschreiben ``<plan_id>.json.bak`` an;
gelesen wird sie nur bei korrupter JSON. Ohne Cleanup lagen 463 Dateien / 2,7 MB
in ``~/.hermes/plans``.
"""

from __future__ import annotations

import json
import os
import time

from plan_follow import plan_core
from plan_follow.tools import base as base_mod


def _touch(path, age_days: float) -> None:
    ts = time.time() - age_days * 86400
    os.utime(path, (ts, ts))


def _plan(pid: str = "p-bak") -> dict:
    return {
        "plan_id": pid,
        "goal": "bak prune",
        "created": "2026-12-22T10:00:00Z",
        "plan_version": "1",
        "repo": "",
        "current_task": "t1",
        "tasks": {
            "t1": {
                "id": "t1",
                "name": "T",
                "status": "in_progress",
                "files": [],
                "verify": "",
                "review_profile": "none",
                "review_result": None,
                "depends_on": [],
                "kind": "",
            }
        },
    }


def test_prune_entfernt_nur_alte_baks(tmp_path):
    alt = tmp_path / "alt.json.bak"
    neu = tmp_path / "neu.json.bak"
    plan = tmp_path / "plan.json"
    for f in (alt, neu, plan):
        f.write_text("{}", encoding="utf-8")
    _touch(alt, 40)
    _touch(neu, 2)
    _touch(plan, 100)  # normale Plan-Datei wird nie angefasst

    removed = base_mod.prune_plan_backups(dir_path=tmp_path)

    assert removed == 1
    assert not alt.exists()
    assert neu.exists()
    assert plan.exists()


def test_prune_ttl_grenze_30_tage(tmp_path):
    knapp = tmp_path / "knapp.json.bak"
    drueber = tmp_path / "drueber.json.bak"
    knapp.write_text("{}", encoding="utf-8")
    drueber.write_text("{}", encoding="utf-8")
    # aktive Plaene -> 30-Tage-TTL (nicht Waisen-TTL 14)
    (tmp_path / "knapp.json").write_text("{}", encoding="utf-8")
    (tmp_path / "drueber.json").write_text("{}", encoding="utf-8")
    now = time.time()
    _touch(knapp, 29.5)
    _touch(drueber, 31)

    assert base_mod.prune_plan_backups(dir_path=tmp_path, now=now) == 1
    assert knapp.exists()
    assert not drueber.exists()


def test_waise_verfaellt_nach_14_tagen(tmp_path):
    jung = tmp_path / "waise-jung.json.bak"
    alt = tmp_path / "waise-alt.json.bak"
    for f in (jung, alt):
        f.write_text("{}", encoding="utf-8")
    _touch(jung, 10)
    _touch(alt, 15)

    assert base_mod.prune_plan_backups(dir_path=tmp_path) == 1
    assert jung.exists()
    assert not alt.exists()


def test_prune_leeres_oder_fehlerndes_verzeichnis(tmp_path):
    assert base_mod.prune_plan_backups(dir_path=tmp_path) == 0
    assert base_mod.prune_plan_backups(dir_path=tmp_path / "gibt-es-nicht") == 0


def test_save_plan_raeumt_alte_baks_auf(monkeypatch, tmp_path):
    monkeypatch.setattr(plan_core, "PLANS_DIR", tmp_path)
    monkeypatch.setattr(base_mod, "_bak_pruned_at", 0.0)
    old = tmp_path / "alter-plan.json.bak"
    old.write_text("{}", encoding="utf-8")
    _touch(old, 45)

    base_mod._save_plan(_plan())

    assert (tmp_path / "p-bak.json").exists()
    assert not old.exists()


def test_maybe_prune_throttled(monkeypatch):
    calls = []
    monkeypatch.setattr(base_mod, "prune_plan_backups", lambda *a, **k: calls.append(1) or 0)

    monkeypatch.setattr(base_mod, "_bak_pruned_at", time.monotonic())
    base_mod._maybe_prune_plan_backups()
    assert calls == []

    monkeypatch.setattr(base_mod, "_bak_pruned_at", 0.0)
    base_mod._maybe_prune_plan_backups()
    assert len(calls) == 1


def test_maybe_prune_schluckt_fehler(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("fs kaputt")

    monkeypatch.setattr(base_mod, "prune_plan_backups", boom)
    monkeypatch.setattr(base_mod, "_bak_pruned_at", 0.0)
    # darf Speichern nie stoeren
    base_mod._maybe_prune_plan_backups()


def test_persistierter_json_bak_bleibt_lesbar_fuer_recovery(tmp_path):
    """Frische .bak bleibt erhalten (nur Alter zaehlt)."""
    bak = tmp_path / "p-bak.json.bak"
    bak.write_text(json.dumps(_plan()), encoding="utf-8")
    assert base_mod.prune_plan_backups(dir_path=tmp_path) == 0
    assert json.loads(bak.read_text(encoding="utf-8"))["plan_id"] == "p-bak"
