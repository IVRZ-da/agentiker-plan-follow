"""peer_review_profile.py — Peer-Review-Profil (peer-reviewer) anlegen (0.6.17).

Das Plugin bringt eine Profil-Distribution ``profiles/peer-reviewer/`` mit
(SOUL.md, eigener Skill, config.yaml-Vorlage). Bei Laden/Installation wird das
Profil idempotent angelegt:

* existiert ``peer-reviewer`` schon -> nichts anfassen (nie ueberschreiben);
* sonst: ``hermes_cli.profile_distribution.install_distribution(<dir>)``
  (Fallback: ``hermes profile install <dir> --name peer-reviewer --yes``);
* danach Modell/Provider in ``<profile>/config.yaml`` schreiben:
  ``peer_review.model`` / ``peer_review.provider`` aus den Plugin-Settings
  (Hermes-Dashboard: Settings -> Plugins -> plan_follow); leer = Modell und
  Provider des Hosts (Default-Profil).

Oeffentliche API:
    distribution_dir(plugin_root)
    read_plugin_settings()
    resolve_model_provider(settings, host_config)
    ensure_peer_review_profile(plugin_root, model="", provider="", ...)
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("plan_follow.peer_review_profile")

PROFILE_NAME = "peer-reviewer"
#: Echte Hermes-Plugin-ID ist der Manifest-`name` (`agentiker-plan-follow`;
#: belegt: bestehender Config-Eintrag `plugins.entries.agentiker-code-intel`
#: trotz Verzeichnis `code_intel`). `plan_follow` (Verzeichnisname) wird als
#: Alt-Fallback weiter gelesen.
PACKAGE_IDS = ("agentiker-plan-follow", "plan_follow")
PACKAGE_ID = PACKAGE_IDS[0]
SETTING_MODEL_KEY = "peer_review.model"
SETTING_PROVIDER_KEY = "peer_review.provider"

#: Env-Schalter: falsy = automatisches Anlegen beim Laden aus (z.B. Tests/CI).
SETUP_ENV = "PLAN_FOLLOW_SETUP_PROFILE"
#: conftest setzt PLAN_FOLLOW_TEST_GUARD=1 — nie waehrend der Testsuite.
TEST_GUARD_ENV = "PLAN_FOLLOW_TEST_GUARD"


def distribution_dir(plugin_root: str | Path) -> Path:
    """Verzeichnis der mitgelieferten Profil-Distribution."""
    return Path(plugin_root) / "profiles" / PROFILE_NAME


def setup_disabled() -> bool:
    """True, wenn das automatische Anlegen beim Laden uebersprungen werden soll."""
    if os.environ.get(TEST_GUARD_ENV) == "1":
        return True
    raw = os.environ.get(SETUP_ENV, "").strip().lower()
    return raw in ("0", "false", "no", "off")


def _load_hermes_config() -> dict:
    """Host-Config (config.yaml des aktiven Profils) lesen; {} wenn nicht verfuegbar."""
    try:
        from hermes_cli.config import load_config_readonly

        cfg = load_config_readonly()
        return cfg if isinstance(cfg, dict) else {}
    except Exception as e:  # hermes_cli fehlt / kaputte Config: best effort
        logger.debug("peer_review_profile: load_config_readonly: %s", e)
        return {}


def read_plugin_settings(host_config: Optional[dict] = None) -> dict:
    """Settings des Plugins: ``plugins.entries.<id>.settings`` (echte ID zuerst)."""
    raw = _load_hermes_config() if host_config is None else host_config
    cfg: dict = raw if isinstance(raw, dict) else {}
    plugins_raw = cfg.get("plugins")
    plugins: dict = plugins_raw if isinstance(plugins_raw, dict) else {}
    entries_raw = plugins.get("entries")
    entries: dict = entries_raw if isinstance(entries_raw, dict) else {}
    for package_id in PACKAGE_IDS:
        entry_raw = entries.get(package_id)
        entry: dict = entry_raw if isinstance(entry_raw, dict) else {}
        settings_raw = entry.get("settings")
        settings = settings_raw if isinstance(settings_raw, dict) else {}
        if settings:
            return settings
    return {}


def _dig(data: Any, *keys: str) -> str:
    cur = data
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return ""
        cur = cur[key]
    return str(cur).strip() if cur is not None else ""


def _setting(settings: dict, key: str) -> str:
    """Liest ``peer_review.model`` sowohl verschachtelt als auch flach (dotted)."""
    if key in settings:
        return str(settings.get(key) or "").strip()
    parts = key.split(".")
    return _dig(settings, *parts)


def resolve_model_provider(
    settings: dict,
    host_config: dict,
    model: str = "",
    provider: str = "",
) -> tuple[str, str]:
    """Peer-Review-Modell/-Provider: Argument > Settings > Host (Default-Profil)."""
    resolved_model = (model or "").strip() or _setting(settings, SETTING_MODEL_KEY)
    resolved_provider = (provider or "").strip() or _setting(settings, SETTING_PROVIDER_KEY)
    if not resolved_model:
        resolved_model = _dig(host_config, "model", "default")
    if not resolved_provider:
        resolved_provider = _dig(host_config, "model", "provider")
    return resolved_model, resolved_provider


def _default_profile_exists(name: str) -> bool:
    """Existiert das Profl bereits (Hermes-API, sonst Verzeichnis-Check)?"""
    try:
        from hermes_cli.profiles import profile_exists

        return bool(profile_exists(name))
    except Exception:
        pass
    home = os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes")
    return (Path(home) / "profiles" / name).is_dir()


def _default_profile_dir(name: str) -> Path:
    try:
        from hermes_cli.profiles import get_profile_dir

        return Path(get_profile_dir(name))
    except Exception:
        home = os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes")
        return Path(home) / "profiles" / name


def _default_installer(dist_dir: Path, name: str) -> Path:
    """Profil-Distribution installieren; liefert das Profil-Verzeichnis.

    Bevorzugt die Hermes-API ``install_distribution`` (kein Subprozess, kein
    Prompt). Fallback: ``hermes profile install <dir> --name <name> --yes``.
    """
    try:
        from hermes_cli.profile_distribution import install_distribution

        plan = install_distribution(str(dist_dir), name=name, force=False, create_alias=False)
        target = getattr(plan, "target_dir", None)
        return Path(target) if target is not None else _default_profile_dir(name)
    except ImportError:
        pass
    import subprocess

    res = subprocess.run(
        ["hermes", "profile", "install", str(dist_dir), "--name", name, "--yes"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"hermes profile install exit {res.returncode}: {(res.stderr or res.stdout).strip()[:300]}"
        )
    return _default_profile_dir(name)


def _write_model_into_profile(
    profile_dir: Path, model: str, provider: str, *, only_empty: bool = False
) -> bool:
    """Schreibt model.default / model.provider in <profile>/config.yaml (atomar).

    ``only_empty=True``: nur leere/fehlende Felder ergaenzen (existierendes
    Profil) — gesetzte Werte werden NIE ueberschrieben. Rueckgabe: ob geschrieben.
    """
    if not model and not provider:
        return False
    import yaml

    cfg_path = Path(profile_dir) / "config.yaml"
    data: dict = {}
    if cfg_path.is_file():
        try:
            loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError) as e:
            logger.debug("peer_review_profile: config.yaml nicht lesbar: %s", e)
    model_raw = data.get("model")
    block: dict = model_raw if isinstance(model_raw, dict) else {}
    changed = False
    if model and (not only_empty or not str(block.get("default") or "").strip()):
        block["default"] = model
        changed = True
    if provider and (not only_empty or not str(block.get("provider") or "").strip()):
        block["provider"] = provider
        changed = True
    if not changed:
        return False
    data["model"] = block
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_path.with_name(f"{cfg_path.name}.tmp-{os.getpid()}")
    tmp.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    os.replace(tmp, cfg_path)
    return True


def ensure_peer_review_profile(
    plugin_root: str | Path,
    *,
    model: str = "",
    provider: str = "",
    settings: Optional[dict] = None,
    host_config: Optional[dict] = None,
    profile_exists_fn: Optional[Callable[[str], bool]] = None,
    profile_dir_fn: Optional[Callable[[str], Path]] = None,
    installer: Optional[Callable[[Path, str], Path]] = None,
) -> dict:
    """Legt das Profil ``peer-reviewer`` idempotent an (nie ueberschreiben).

    Existiert das Profil, bleibt es unangetastet bis auf leere Modell-/Provider-
    Felder: ein leeres ``model.default``/``model.provider`` wird aus Settings
    bzw. Host ergaenzt, ein gesetzter Wert nie ueberschrieben (``model_filled``).

    Rueckgabe: ``{"status": "already_exists"|"installed"|"no_distribution"|"error", ...}``.
    Wirft nicht — der Aufrufer (Hook/Register) darf nie am Profil scheitern.
    """
    dist_dir = distribution_dir(plugin_root)
    if not (dist_dir / "distribution.yaml").is_file():
        return {"status": "no_distribution", "path": str(dist_dir)}

    def _resolve() -> tuple[str, str]:
        plan_settings = read_plugin_settings(host_config) if settings is None else settings
        cfg = _load_hermes_config() if host_config is None else host_config
        return resolve_model_provider(
            plan_settings if isinstance(plan_settings, dict) else {},
            cfg if isinstance(cfg, dict) else {},
            model=model,
            provider=provider,
        )

    exists = profile_exists_fn or _default_profile_exists
    try:
        if exists(PROFILE_NAME):
            filled = False
            resolved_model = resolved_provider = ""
            try:
                resolved_model, resolved_provider = _resolve()
                dir_fn = profile_dir_fn or _default_profile_dir
                filled = _write_model_into_profile(
                    dir_fn(PROFILE_NAME), resolved_model, resolved_provider, only_empty=True
                )
            except Exception as e:
                logger.debug("peer_review_profile: leere Modellfelder nicht ergaenzt: %s", e)
            return {
                "status": "already_exists",
                "profile": PROFILE_NAME,
                "model_filled": filled,
                "model": resolved_model,
                "provider": resolved_provider,
            }
    except Exception as e:  # Existenzpruefung kaputt: lieber nichts anlegen
        return {"status": "error", "stage": "exists", "error": str(e)}

    try:
        resolved_model, resolved_provider = _resolve()
        install = installer or _default_installer
        profile_dir = Path(install(dist_dir, PROFILE_NAME))
        written = _write_model_into_profile(profile_dir, resolved_model, resolved_provider)
        return {
            "status": "installed",
            "profile": PROFILE_NAME,
            "profile_dir": str(profile_dir),
            "model": resolved_model,
            "provider": resolved_provider,
            "model_written": written,
        }
    except Exception as e:
        logger.warning("peer_review_profile: Anlegen fehlgeschlagen: %s", e)
        return {"status": "error", "stage": "install", "error": str(e)}
