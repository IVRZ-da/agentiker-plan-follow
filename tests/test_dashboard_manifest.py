"""Manifest-/Contract-Tests fuer den Dashboard-Tab (0.8.25)."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
ALLOWED_ICONS = {
    "Activity", "BarChart3", "Clock", "Code", "Database", "Eye", "FileText", "Globe", "Heart",
    "KeyRound", "MessageSquare", "Package", "Puzzle", "Settings", "Shield", "Sparkles", "Star",
    "Terminal", "Wrench", "Zap",
}


def _manifest() -> dict:
    return json.loads((DASH / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_name_entspricht_plugin_yaml():
    plugin = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    assert _manifest()["name"] == plugin["name"] == "agentiker-plan-follow"


def test_manifest_version_entspricht_version_datei():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert _manifest()["version"] == version


def test_manifest_tab_und_entry():
    m = _manifest()
    assert m["label"]
    assert m["icon"] in ALLOWED_ICONS
    assert m["tab"]["path"] == "/plans"
    assert m["tab"]["position"] == "after:skills"
    assert m["entry"] == "app.js"
    assert not m["entry"].startswith("dist/")
    assert (DASH / m["entry"]).is_file()
    assert m["api"] == "plugin_api.py"
    assert (DASH / m["api"]).is_file()


def test_altes_dist_frontend_entfernt():
    assert not (DASH / "dist").exists()


def test_app_js_registriert_aktuelles_sdk_und_kein_altes_registertab():
    text = (DASH / "app.js").read_text(encoding="utf-8")
    assert 'window.__HERMES_PLUGINS__.register("agentiker-plan-follow"' in text
    assert "registerTab" not in text
    assert "window.__HERMES_PLUGIN_SDK__" in text
    assert "/api/plugins/agentiker-plan-follow" in text
    assert "SDK.fetchJSON" in text


def test_plugin_api_router_ohne_prefix():
    from plan_follow.dashboard import plugin_api

    assert plugin_api.router.prefix == ""
    paths = [getattr(route, "path", "") for route in plugin_api.router.routes]
    assert "/plans" in paths
    assert "/plans/{plan_id}" in paths
    assert "/stats" in paths
    assert "/overview" in paths
