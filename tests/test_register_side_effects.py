"""Regressionstests c3: register()-Nebenwirkungen und Profil-Schutz (0.8.13)."""

from __future__ import annotations

import sys
import types

import plan_follow as plugin
from plan_follow import peer_review_profile as prp
from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS


def test_steering_hint_nur_in_description_quelle():
    desc = TOOL_DESCRIPTIONS["plan_create"]
    assert "After creating a plan, call plan_current()" in desc
    assert "plan_complete(task_id)" in desc
    assert not hasattr(plugin, "_inject_steering_hints")


def test_register_patcht_globales_registry_nicht(monkeypatch):
    class Entry:
        schema = {"description": "original"}

    entry = Entry()
    seen = []

    class Registry:
        def get_entry(self, name):
            seen.append(name)
            return entry

    monkeypatch.setitem(sys.modules, "tools.registry",
                        types.SimpleNamespace(registry=Registry()))
    monkeypatch.setattr(plugin, "_mark_tools_eager", lambda: None)
    monkeypatch.setattr(plugin, "_register_tools", lambda ctx: None)
    monkeypatch.setattr(plugin, "_register_hooks", lambda ctx: None)
    monkeypatch.setattr(plugin, "_register_skill", lambda ctx: None)
    monkeypatch.setattr(plugin, "_register_peer_review_profile", lambda ctx: None)

    plugin.register(object())
    assert seen == []
    assert entry.schema == {"description": "original"}


def test_existierendes_profil_kein_schreibzugriff(monkeypatch, tmp_path):
    root = tmp_path / "plugin"
    dist = root / "profiles" / "peer-reviewer"
    dist.mkdir(parents=True)
    (dist / "distribution.yaml").write_text("x", encoding="utf-8")

    def write_verboten(*a, **k):  # pragma: no cover - muss unerreicht bleiben
        raise AssertionError("_write_model_into_profile darf nicht laufen")

    def dir_verboten(*a, **k):  # pragma: no cover - muss unerreicht bleiben
        raise AssertionError("Profil-Verzeichnis darf nicht angefasst werden")

    def installer_verboten(*a, **k):  # pragma: no cover
        raise AssertionError("Installer darf nicht laufen")

    monkeypatch.setattr(prp, "_write_model_into_profile", write_verboten)
    res = prp.ensure_peer_review_profile(
        root,
        settings={"peer_review": {"model": "m-lesen", "provider": "p-lesen"}},
        host_config={},
        profile_exists_fn=lambda name: True,
        profile_dir_fn=dir_verboten,
        installer=installer_verboten,
    )
    assert res["status"] == "already_exists"
    assert res["model_filled"] is False
    assert res["model"] == "m-lesen" and res["provider"] == "p-lesen"


def test_profil_wird_bei_fehlendem_profil_weiter_angelegt(tmp_path):
    root = tmp_path / "plugin"
    dist = root / "profiles" / "peer-reviewer"
    dist.mkdir(parents=True)
    (dist / "distribution.yaml").write_text("x", encoding="utf-8")
    ziel = tmp_path / "profil"
    ziel.mkdir()
    calls = []

    def installer(dist_dir, name):
        calls.append((dist_dir, name))
        return ziel

    res = prp.ensure_peer_review_profile(
        root,
        settings={"peer_review": {"model": "m", "provider": "p"}},
        host_config={},
        profile_exists_fn=lambda name: False,
        installer=installer,
    )
    assert res["status"] == "installed"
    assert res["model_written"] is True
    assert calls == [(root / "profiles" / "peer-reviewer", "peer-reviewer")]
