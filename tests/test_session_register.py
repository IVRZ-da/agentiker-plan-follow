"""Coverage-Tests fuer tools/session_register.py (0.8.13, c1a)."""

from __future__ import annotations

import time
from pathlib import Path

from plan_follow.tools import session_register as sr


def test_remember_plan_schreibfehler_raeumt_tmp_auf(monkeypatch, tmp_path):
    monkeypatch.setattr(sr, "_shared_dir", lambda: tmp_path)
    monkeypatch.setattr(sr, "_prune", lambda *a, **k: 0)
    monkeypatch.setattr(sr.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("voll")))
    assert sr.remember_plan("p1", session="s1") is False
    leftovers = list((tmp_path / "session_plans").glob("*"))
    assert leftovers == []


def test_forget_plan_ohne_session_und_oserror(monkeypatch, tmp_path):
    sr.forget_plan("")  # kein Session-Kontext -> still return

    ziel = tmp_path / "reg.json"
    ziel.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sr, "_datei", lambda s: ziel)
    Original = Path.unlink

    def boom(self, *a, **k):
        if self == ziel:
            raise OSError("weg")
        return Original(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", boom)
    sr.forget_plan("s1")  # OSError wird geloggt, nicht geworfen


def test_zu_alt_fehler_und_alt(tmp_path):
    assert sr._zu_alt(tmp_path / "gibt-es-nicht.json") is True
    alt = tmp_path / "alt.json"
    alt.write_text("{}", encoding="utf-8")
    ts = time.time() - sr.MAX_ALTER_SEKUNDEN - 10
    import os

    os.utime(alt, (ts, ts))
    assert sr._zu_alt(alt) is True
    frisch = tmp_path / "frisch.json"
    frisch.write_text("{}", encoding="utf-8")
    assert sr._zu_alt(frisch) is False


def test_prune_entfernt_alte_und_faengt_oserror(monkeypatch, tmp_path):
    reg = tmp_path / "session_plans"
    reg.mkdir()
    alt = reg / "alt.json"
    alt.write_text("{}", encoding="utf-8")
    ts = time.time() - sr.MAX_ALTER_SEKUNDEN - 20
    import os

    os.utime(alt, (ts, ts))
    monkeypatch.setattr(sr, "register_dir", lambda: reg)
    monkeypatch.setattr(sr, "_letzte_pruenung", 0.0)
    entfernt = sr._prune(time.time())
    assert entfernt == 1 and not alt.exists()

    # Intervall verhindert zweites Prune
    assert sr._prune(time.time()) == 0

    # glob wirft OSError -> return entfernt
    monkeypatch.setattr(sr, "_letzte_pruenung", 0.0)
    original_glob = Path.glob

    def boom_glob(self, pattern):
        if self == reg:
            raise OSError("glob kaputt")
        return original_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", boom_glob)
    assert sr._prune(time.time() + 10_000) == 0
