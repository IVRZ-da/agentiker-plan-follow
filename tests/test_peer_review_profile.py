"""Tests fuer das Peer-Review-Profil (peer-reviewer) + Dashboard-Konfig (0.6.17)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from plan_follow import peer_review_profile as prp

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "profiles" / "peer-reviewer"


# ─── Profil-Distribution ─────────────────────────────────────────────────────


def test_distribution_vollstaendig():
    for rel in (
        "distribution.yaml",
        "profile.yaml",
        "config.yaml",
        "SOUL.md",
        "skills/peer-review/SKILL.md",
    ):
        assert (DIST / rel).is_file(), f"fehlt: {rel}"

    manifest = yaml.safe_load((DIST / "distribution.yaml").read_text(encoding="utf-8"))
    assert manifest["name"] == "peer-reviewer"
    assert manifest["version"]
    assert manifest.get("hermes_requires")
    owned = set(manifest["distribution_owned"])
    assert {"distribution.yaml", "profile.yaml", "config.yaml", "SOUL.md", "skills"} <= owned

    profile = yaml.safe_load((DIST / "profile.yaml").read_text(encoding="utf-8"))
    assert "peer" in str(profile.get("description", "")).lower()

    cfg = yaml.safe_load((DIST / "config.yaml").read_text(encoding="utf-8"))
    assert isinstance(cfg["model"], dict)
    assert cfg["model"]["default"] == "" and cfg["model"]["provider"] == ""
    # toolsets liegt wie im Host-Profil als JSON-String
    assert isinstance(cfg["toolsets"], str) and json.loads(cfg["toolsets"])


def test_soul_und_skill_beschreiben_den_review_vertrag():
    soul = (DIST / "SOUL.md").read_text(encoding="utf-8")
    assert "Peer-Reviewer" in soul
    assert "NIE" in soul and "Dateien" in soul
    assert "verdict" in soul and "nonce" in soul and "JSON" in soul
    assert "deepseek" not in soul.lower()

    skill = (DIST / "skills" / "peer-review" / "SKILL.md").read_text(encoding="utf-8")
    assert "name: peer-review" in skill
    assert "hermes -p peer-reviewer -z" in skill
    assert "nonce" in skill and "verdict" in skill
    assert "deepseek" not in skill.lower()


# ─── Doku ohne hartes Modell ─────────────────────────────────────────────────


def test_doku_nennt_kein_hartes_modell_und_verweist_auf_profil():
    for rel in (
        "skills/SKILL.md",
        "skills/references/peer-review.md",
        "scripts/setup_peer_review_profile.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "deepseek" not in text.lower(), f"hartes Modell in {rel}"
        assert "peer-reviewer" in text, f"Profil-Verweis fehlt in {rel}"
        assert "peer_review" in text, f"Settings-Feld fehlt in {rel}"
    for rel in ("skills/SKILL.md", "skills/references/peer-review.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "agentiker-plan-follow" in text, f"echter Settings-Key fehlt in {rel}"


# ─── Settings lesen / aufloesen ──────────────────────────────────────────────


def test_config_schema_dict_feld_fuer_dashboard():
    """Dashboard-Hub liest Schema-Keys flach: ein dict-Feld `peer_review` statt
    dotted Keys (dotted zeigte im Formular leer, Review 2026-12-22)."""
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    schema = manifest["config_schema"]
    assert {"peer_review", "prompt_section"} <= set(schema)
    assert schema["peer_review"]["type"] == "dict"
    assert schema["peer_review"]["default"] == {}
    assert schema["prompt_section"]["type"] == "bool"
    assert schema["prompt_section"]["default"] is True


def _hermes_agent_src():
    import importlib.util

    candidates = [
        Path(sys.executable).resolve().parent.parent.parent,  # <hermes-agent>/venv/bin/python
        Path.home() / ".hermes" / "hermes-agent",
    ]
    for cand in candidates:
        if (cand / "hermes_cli" / "profile_distribution.py").is_file():
            return cand
    for cand in candidates:
        try:
            spec = importlib.util.find_spec("hermes_cli")
        except Exception:
            spec = None
        if spec is not None:
            return cand
    return None


HERMES_SRC = _hermes_agent_src()


def test_dashboard_roundtrip_nested_peer_review():
    """plugins_settings liest `peer_review` als dict (value nested) — im
    Frischprozess, weil andere Tests sys.modules["hermes_cli"] stubben."""
    if HERMES_SRC is None:
        pytest.skip("hermes_cli nicht importierbar")
    stored = {
        "plugins": {
            "entries": {
                "agentiker-plan-follow": {
                    "settings": {"peer_review": {"model": "m1", "provider": "p1"}}
                }
            }
        }
    }
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(HERMES_SRC)!r})\n"
        "from hermes_cli import config as hc, plugins_settings\n"
        f"stored = {stored!r}\n"
        "hc.load_config_readonly = lambda: stored\n"
        f"fields = plugins_settings.plugin_settings_fields('agentiker-plan-follow', {str(ROOT)!r})\n"
        "print(json.dumps({f['key']: {'type': f['type'], 'value': f.get('value')} for f in fields}))\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(HERMES_SRC)
    res = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env
    )
    assert res.returncode == 0, res.stderr + res.stdout
    fields = json.loads(res.stdout.strip().splitlines()[-1])
    assert fields["peer_review"]["type"] == "json"
    assert fields["peer_review"]["value"] == {"model": "m1", "provider": "p1"}
    # Settings-Resolver sieht dieselben Werte
    assert prp.resolve_model_provider(prp.read_plugin_settings(stored), {}) == (
        "m1",
        "p1",
    )


def test_read_plugin_settings_liest_entries():
    nested = {"peer_review": {"model": "m1", "provider": "p1"}}
    assert prp.read_plugin_settings(
        {"plugins": {"entries": {"agentiker-plan-follow": {"settings": nested}}}}
    ) == nested
    # Alt-Bestand (Verzeichnisname) wird weiter gelesen
    assert prp.read_plugin_settings(
        {"plugins": {"entries": {"plan_follow": {"settings": nested}}}}
    ) == nested
    # echte ID gewinnt vor Alt-Bestand
    assert prp.read_plugin_settings(
        {
            "plugins": {
                "entries": {
                    "agentiker-plan-follow": {"settings": {"peer_review": {"model": "neu"}}},
                    "plan_follow": {"settings": {"peer_review": {"model": "alt"}}},
                }
            }
        }
    ) == {"peer_review": {"model": "neu"}}
    assert prp.read_plugin_settings({}) == {}
    assert prp.read_plugin_settings({"plugins": "kaputt"}) == {}


def test_read_plugin_settings_liest_echte_hermes_config(tmp_path, monkeypatch):
    cfg = {
        "plugins": {
            "entries": {
                "agentiker-plan-follow": {
                    "settings": {"peer_review": {"model": "m9"}}
                }
            }
        }
    }
    monkeypatch.setattr(prp, "_load_hermes_config", lambda: cfg)
    assert prp.read_plugin_settings() == {"peer_review": {"model": "m9"}}


def test_resolve_model_provider_nested_flat_und_host_fallback():
    host = {"model": {"default": "host-model", "provider": "host-prov"}}
    assert prp.resolve_model_provider({}, host) == ("host-model", "host-prov")
    assert prp.resolve_model_provider(
        {"peer_review": {"model": "m1", "provider": "p1"}}, host
    ) == ("m1", "p1")
    assert prp.resolve_model_provider(
        {"peer_review.model": "m2", "peer_review.provider": "p2"}, host
    ) == ("m2", "p2")
    # nur model gesetzt -> Provider vom Host
    assert prp.resolve_model_provider({"peer_review.model": "m3"}, host) == (
        "m3",
        "host-prov",
    )
    # explizite Argumente gewinnen
    assert prp.resolve_model_provider(
        {"peer_review.model": "m4"}, host, model="arg-m", provider="arg-p"
    ) == ("arg-m", "arg-p")


def test_setup_disabled_ueber_env(monkeypatch):
    monkeypatch.delenv(prp.SETUP_ENV, raising=False)
    monkeypatch.delenv(prp.TEST_GUARD_ENV, raising=False)
    assert prp.setup_disabled() is False
    monkeypatch.setenv(prp.SETUP_ENV, "0")
    assert prp.setup_disabled() is True
    monkeypatch.setenv(prp.SETUP_ENV, "1")
    assert prp.setup_disabled() is False
    monkeypatch.setenv(prp.TEST_GUARD_ENV, "1")
    assert prp.setup_disabled() is True


# ─── ensure_peer_review_profile ─────────────────────────────────────────────


@pytest.fixture
def plugin_root(tmp_path):
    root = tmp_path / "plugin"
    shutil.copytree(ROOT / "profiles", root / "profiles")
    return root


def _installer(calls, tmp_path):
    def install(dist_dir, name):
        calls.append((Path(dist_dir), name))
        target = tmp_path / "hermes" / "profiles" / name
        target.mkdir(parents=True)
        for item in ("SOUL.md", "config.yaml", "profile.yaml", "distribution.yaml"):
            shutil.copy2(Path(dist_dir) / item, target / item)
        shutil.copytree(Path(dist_dir) / "skills", target / "skills")
        return target

    return install


def test_ohne_distribution_status_no_distribution(tmp_path):
    res = prp.ensure_peer_review_profile(tmp_path / "leer")
    assert res["status"] == "no_distribution"


def test_existierendes_profil_wird_nicht_ueberschrieben(plugin_root, tmp_path):
    calls = []
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={},
        host_config={},
        profile_exists_fn=lambda name: True,
        profile_dir_fn=lambda name: tmp_path / "gibt-es-nicht",
        installer=_installer(calls, tmp_path),
    )
    assert res["status"] == "already_exists"
    assert res["model_filled"] is False
    assert calls == []


def _existing_profile(tmp_path, model_default="", model_provider=""):
    target = tmp_path / "hermes" / "profiles" / "peer-reviewer"
    target.mkdir(parents=True, exist_ok=True)
    (target / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "model": {"default": model_default, "provider": model_provider},
                "toolsets": '["terminal","file"]',
            }
        ),
        encoding="utf-8",
    )
    return target


def test_existierendes_profil_wird_nicht_angefasst(plugin_root, tmp_path):
    """Regression c3: vorhandenes Profil bleibt byte-identisch, kein Backfill."""
    target = _existing_profile(tmp_path)
    vorher = (target / "config.yaml").read_bytes()
    calls = []
    dir_calls = []
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={"peer_review": {"model": "m-neu", "provider": "p-neu"}},
        host_config={},
        profile_exists_fn=lambda name: True,
        profile_dir_fn=lambda name: dir_calls.append(name) or target,
        installer=_installer(calls, tmp_path),
    )
    assert res["status"] == "already_exists" and res["model_filled"] is False
    assert res["model"] == "m-neu" and res["provider"] == "p-neu"
    assert calls == [] and dir_calls == []
    assert (target / "config.yaml").read_bytes() == vorher
    assert not list(target.glob("config.yaml.tmp-*"))


def test_existierendes_profil_gesetzte_werte_bleiben(plugin_root, tmp_path):
    target = _existing_profile(tmp_path, model_default="eigenes", model_provider="eigener")
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={"peer_review": {"model": "m-neu", "provider": "p-neu"}},
        host_config={},
        profile_exists_fn=lambda name: True,
        profile_dir_fn=lambda name: target,
        installer=_installer([], tmp_path),
    )
    assert res["status"] == "already_exists" and res["model_filled"] is False
    cfg = yaml.safe_load((target / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["model"] == {"default": "eigenes", "provider": "eigener"}


def test_install_schreibt_modell_und_provider_ins_profil(plugin_root, tmp_path):
    calls = []
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={"peer_review": {"model": "review-model", "provider": "review-prov"}},
        host_config={},
        profile_exists_fn=lambda name: False,
        installer=_installer(calls, tmp_path),
    )
    assert res["status"] == "installed"
    assert res["model"] == "review-model" and res["provider"] == "review-prov"
    assert res["model_written"] is True
    assert len(calls) == 1
    assert calls[0][0] == plugin_root / "profiles" / "peer-reviewer"
    assert calls[0][1] == "peer-reviewer"

    target = tmp_path / "hermes" / "profiles" / "peer-reviewer"
    cfg = yaml.safe_load((target / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["model"] == {"default": "review-model", "provider": "review-prov"}
    # Vorlage-Felder bleiben erhalten
    assert isinstance(cfg["toolsets"], str) and json.loads(cfg["toolsets"])
    assert (target / "SOUL.md").is_file()
    assert (target / "skills" / "peer-review" / "SKILL.md").is_file()
    # keine tmp-Datei zurueckgelassen
    assert not list(target.glob("config.yaml.tmp-*"))


def test_install_ohne_settings_nutzt_host_modell(plugin_root, tmp_path):
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={},
        host_config={"model": {"default": "host-model", "provider": "host-prov"}},
        profile_exists_fn=lambda name: False,
        installer=_installer([], tmp_path),
    )
    assert res["status"] == "installed"
    assert res["model"] == "host-model" and res["provider"] == "host-prov"
    cfg = yaml.safe_load(
        (tmp_path / "hermes" / "profiles" / "peer-reviewer" / "config.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert cfg["model"]["default"] == "host-model"
    assert cfg["model"]["provider"] == "host-prov"


def test_installer_fehler_landet_als_status_error(plugin_root, tmp_path):
    def _boom(dist_dir, name):
        raise RuntimeError("install kaputt")

    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={},
        host_config={},
        profile_exists_fn=lambda name: False,
        installer=_boom,
    )
    assert res["status"] == "error"
    assert "install kaputt" in res["error"]


def test_zweiter_lauf_ist_idempotent_ueber_default_existenz(plugin_root, tmp_path, monkeypatch):
    """Ohne profile_exists_fn entscheidet _default_profile_exists -> already_exists."""
    monkeypatch.setattr(prp, "_default_profile_exists", lambda name: True)
    calls = []
    res = prp.ensure_peer_review_profile(
        plugin_root,
        settings={},
        host_config={},
        profile_dir_fn=lambda name: tmp_path / "fehlt",
        installer=_installer(calls, tmp_path),
    )
    assert res["status"] == "already_exists"
    assert calls == []


# ─── register()-Anbindung ────────────────────────────────────────────────────


class _Ctx:
    def __init__(self, settings=None):
        self.settings = settings or {}
        self.calls = []

    def get_config(self, key, default=None):
        self.calls.append(key)
        return self.settings.get(key, default)


def test_register_setup_ist_unter_test_guard_aus(monkeypatch, plugin_root):
    import plan_follow

    called = []
    monkeypatch.setattr(
        prp, "ensure_peer_review_profile", lambda *a, **k: called.append((a, k)) or {}
    )
    monkeypatch.setenv(prp.TEST_GUARD_ENV, "1")
    plan_follow._register_peer_review_profile(_Ctx())
    assert called == []


def test_register_setup_uebergibt_ctx_settings(monkeypatch, plugin_root):
    import plan_follow

    captured = {}

    def _fake_ensure(root, **kwargs):
        captured["root"] = Path(root)
        captured.update(kwargs)
        return {"status": "installed", "profile_dir": "/x", "model": "m", "provider": "p"}

    monkeypatch.delenv(prp.TEST_GUARD_ENV, raising=False)
    monkeypatch.delenv(prp.SETUP_ENV, raising=False)
    monkeypatch.setattr(prp, "ensure_peer_review_profile", _fake_ensure)
    ctx = _Ctx({"peer_review.model": " m1 ", "peer_review.provider": " p1 "})
    plan_follow._register_peer_review_profile(ctx)
    assert captured["model"] == "m1" and captured["provider"] == "p1"
    assert captured["root"] == Path(plan_follow.__file__).parent
    assert ctx.calls == ["peer_review.model", "peer_review.provider"]


def test_register_setup_ohne_get_config_faellt_nicht_um(monkeypatch, plugin_root):
    import plan_follow

    class _CtxOhneConfig:
        pass

    seen = []
    monkeypatch.delenv(prp.TEST_GUARD_ENV, raising=False)
    monkeypatch.delenv(prp.SETUP_ENV, raising=False)
    monkeypatch.setattr(
        prp, "ensure_peer_review_profile", lambda root, **kw: seen.append(kw) or {"status": "no_distribution"}
    )
    plan_follow._register_peer_review_profile(_CtxOhneConfig())
    assert seen and seen[0]["model"] == "" and seen[0]["provider"] == ""


# ─── Setup-Skript (CLI) ──────────────────────────────────────────────────────


def test_setup_script_cli_json_auf_leerem_root(tmp_path):
    script = ROOT / "scripts" / "setup_peer_review_profile.py"
    res = subprocess.run(
        [sys.executable, str(script), "--plugin-root", str(tmp_path / "leer"), "--json"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 1
    data = json.loads(res.stdout.strip().splitlines()[-1])
    assert data["status"] == "no_distribution"


@pytest.mark.skipif(HERMES_SRC is None, reason="hermes_cli nicht importierbar")
def test_setup_script_e2e_installiert_profil_in_tmp_hermes_home():
    """Echter Lauf mit hermes_cli: install_distribution + Modell aus Settings."""
    import tempfile

    hermes_src = HERMES_SRC
    # HERMES_HOME MUSS ausserhalb von ~/.hermes liegen: get_default_hermes_root()
    # behandelt ein HERMES_HOME unter ~/.hermes als Profil-Home und ignoriert es
    # (dann wuerde der Test das echte ~/.hermes treffen — einmal passiert).
    home = Path(tempfile.mkdtemp(prefix="peer-reviewer-e2e-", dir="/tmp"))
    try:
        (home / "config.yaml").write_text(
            yaml.safe_dump(
                {
                    "model": {"default": "host-model", "provider": "host-prov"},
                    "plugins": {
                        "entries": {
                            "agentiker-plan-follow": {
                                "settings": {
                                    "peer_review": {"model": "cfg-model", "provider": "cfg-prov"}
                                }
                            }
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["HERMES_HOME"] = str(home)
        env["PYTHONPATH"] = str(hermes_src)
        env.pop(prp.TEST_GUARD_ENV, None)
        script = ROOT / "scripts" / "setup_peer_review_profile.py"

        first = subprocess.run(
            [sys.executable, str(script), "--json"],
            capture_output=True, text=True, timeout=120, env=env, cwd=str(ROOT),
        )
        assert first.returncode == 0, first.stderr + first.stdout
        data = json.loads(first.stdout.strip().splitlines()[-1])
        assert data["status"] == "installed", data
        profile_dir = home / "profiles" / "peer-reviewer"
        assert (profile_dir / "SOUL.md").is_file()
        assert (profile_dir / "skills" / "peer-review" / "SKILL.md").is_file()
        cfg = yaml.safe_load((profile_dir / "config.yaml").read_text(encoding="utf-8"))
        assert cfg["model"] == {"default": "cfg-model", "provider": "cfg-prov"}

        second = subprocess.run(
            [sys.executable, str(script), "--json"],
            capture_output=True, text=True, timeout=120, env=env, cwd=str(ROOT),
        )
        assert second.returncode == 0, second.stderr + second.stdout
        data2 = json.loads(second.stdout.strip().splitlines()[-1])
        assert data2["status"] == "already_exists", data2
    finally:
        shutil.rmtree(home, ignore_errors=True)
