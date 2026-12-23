"""Coverage-Tests fuer peer_review_profile.py (0.8.13, c1a)."""

from __future__ import annotations

import sys
import types

from plan_follow import peer_review_profile as prp


def _fake_pkg(monkeypatch, name="hermes_cli"):
    pkg = types.ModuleType(name)
    pkg.__path__ = []
    monkeypatch.setitem(sys.modules, name, pkg)
    return pkg


def _set_submod(monkeypatch, pkg_name, sub, **attrs):
    pkg = sys.modules.get(pkg_name) or _fake_pkg(monkeypatch, pkg_name)
    mod = types.ModuleType(f"{pkg_name}.{sub}")
    for k, v in attrs.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, f"{pkg_name}.{sub}", mod)
    setattr(pkg, sub, mod)
    return mod


# ─── _load_hermes_config ─────────────────────────────────────────────────────


def test_load_hermes_config_erfolg_und_fehler(monkeypatch):
    _set_submod(monkeypatch, "hermes_cli", "config",
                load_config_readonly=lambda: {"model": {"default": "m"}})
    assert prp._load_hermes_config() == {"model": {"default": "m"}}
    _set_submod(monkeypatch, "hermes_cli", "config",
                load_config_readonly=lambda: "kein dict")
    assert prp._load_hermes_config() == {}
    _set_submod(monkeypatch, "hermes_cli", "config",
                load_config_readonly=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert prp._load_hermes_config() == {}


# ─── Profil-Erkennung / Verzeichnis / Installer ──────────────────────────────


def test_default_profile_exists_api_und_fallback(monkeypatch, tmp_path):
    _set_submod(monkeypatch, "hermes_cli", "profiles", profile_exists=lambda n: True)
    assert prp._default_profile_exists("peer-reviewer") is True

    _set_submod(monkeypatch, "hermes_cli", "profiles",
                profile_exists=lambda n: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert prp._default_profile_exists("peer-reviewer") is False
    (tmp_path / "profiles" / "peer-reviewer").mkdir(parents=True)
    assert prp._default_profile_exists("peer-reviewer") is True


def test_default_profile_dir_api_und_fallback(monkeypatch, tmp_path):
    ziel = tmp_path / "profil"
    _set_submod(monkeypatch, "hermes_cli", "profiles", get_profile_dir=lambda n: ziel)
    assert prp._default_profile_dir("peer-reviewer") == ziel

    _set_submod(monkeypatch, "hermes_cli", "profiles",
                get_profile_dir=lambda n: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert prp._default_profile_dir("peer-reviewer") == tmp_path / "profiles" / "peer-reviewer"


def test_default_installer_api_mit_und_ohne_target(monkeypatch, tmp_path):
    ziel = tmp_path / "installiert"
    _set_submod(monkeypatch, "hermes_cli", "profile_distribution",
                install_distribution=lambda *a, **k: types.SimpleNamespace(target_dir=str(ziel)))
    assert prp._default_installer(tmp_path, "peer-reviewer") == ziel

    _set_submod(monkeypatch, "hermes_cli", "profile_distribution",
                install_distribution=lambda *a, **k: types.SimpleNamespace(target_dir=None))
    monkeypatch.setattr(prp, "_default_profile_dir", lambda n: tmp_path / "fallback")
    assert prp._default_installer(tmp_path, "peer-reviewer") == tmp_path / "fallback"


def test_default_installer_fallback_subprocess(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "hermes_cli.profile_distribution", None)
    monkeypatch.setattr(prp, "_default_profile_dir", lambda n: tmp_path / "fallback")
    import subprocess

    ok = types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ok)
    assert prp._default_installer(tmp_path, "peer-reviewer") == tmp_path / "fallback"

    bad = types.SimpleNamespace(returncode=2, stdout="", stderr="kaputt")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: bad)
    try:
        prp._default_installer(tmp_path, "peer-reviewer")
    except RuntimeError as exc:
        assert "exit 2" in str(exc) and "kaputt" in str(exc)
    else:
        raise AssertionError("RuntimeError erwartet")


# ─── _write_model_into_profile ───────────────────────────────────────────────


def test_write_model_kaputte_yaml_unicode_fehler(monkeypatch, tmp_path):
    (tmp_path / "config.yaml").write_bytes(b"\xff\xfe\x00kaputt")
    assert prp._write_model_into_profile(tmp_path, "m", "p") is True
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "m" in text and "p" in text


def test_write_model_only_empty_aendert_nichts(tmp_path):
    (tmp_path / "config.yaml").write_text("model:\n  default: alt\n  provider: altp\n",
                                          encoding="utf-8")
    assert prp._write_model_into_profile(tmp_path, "neu", "neup", only_empty=True) is False
    assert "alt" in (tmp_path / "config.yaml").read_text(encoding="utf-8")


# ─── ensure_peer_review_profile Fehlerzweige ─────────────────────────────────


def test_ensure_already_exists_resolve_fehler(monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    (dist / "profiles" / "peer-reviewer").mkdir(parents=True)
    (dist / "profiles" / "peer-reviewer" / "distribution.yaml").write_text("x", encoding="utf-8")
    result = prp.ensure_peer_review_profile(
        dist,
        settings={},
        host_config={},
        profile_exists_fn=lambda n: True,
        profile_dir_fn=lambda n: (_ for _ in ()).throw(RuntimeError("kein dir")),
    )
    assert result["status"] == "already_exists"
    assert result["model_filled"] is False


def test_ensure_exists_exception_liefert_error(monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    (dist / "profiles" / "peer-reviewer").mkdir(parents=True)
    (dist / "profiles" / "peer-reviewer" / "distribution.yaml").write_text("x", encoding="utf-8")
    result = prp.ensure_peer_review_profile(
        dist,
        settings={},
        host_config={},
        profile_exists_fn=lambda n: (_ for _ in ()).throw(RuntimeError("existenz kaputt")),
    )
    assert result["status"] == "error" and result["stage"] == "exists"
