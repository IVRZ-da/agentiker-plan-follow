"""R16 Welle 5 — Verify-Timeout konfigurierbar (Befund D1).

Die volle Suite braucht 60–85 s; mit dem festen 120-s-Timeout lief ein
Verify unter paralleler Last sporadisch in den Timeout und meldete
"exit_code: None" statt eines Ergebnisses.
"""

from plan_follow.tools import auto as auto_mod


def test_default_timeout_ist_300(monkeypatch):
    monkeypatch.delenv("PLAN_FOLLOW_VERIFY_TIMEOUT", raising=False)
    assert auto_mod._verify_timeout_default() == 300


def test_env_ueberschreibt_den_default(monkeypatch):
    monkeypatch.setenv("PLAN_FOLLOW_VERIFY_TIMEOUT", "45")
    assert auto_mod._verify_timeout_default() == 45


def test_ungueltiger_env_wert_faellt_auf_default(monkeypatch):
    monkeypatch.setenv("PLAN_FOLLOW_VERIFY_TIMEOUT", "viel")
    assert auto_mod._verify_timeout_default() == 300
    monkeypatch.setenv("PLAN_FOLLOW_VERIFY_TIMEOUT", "0")
    assert auto_mod._verify_timeout_default() == 300
    monkeypatch.setenv("PLAN_FOLLOW_VERIFY_TIMEOUT", "-5")
    assert auto_mod._verify_timeout_default() == 300


def test_expliziter_timeout_gewinnt(monkeypatch):
    """Ein Aufrufer, der timeout=1 uebergibt, bekommt genau das — der Env-Wert gilt nur als Default."""
    monkeypatch.setenv("PLAN_FOLLOW_VERIFY_TIMEOUT", "300")
    ergebnis = auto_mod.auto_verify_task("sleep 3", timeout=1)
    assert ergebnis["status"] == "failed", ergebnis
    assert "timeout" in ergebnis["message"].lower(), ergebnis
