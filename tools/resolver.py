"""resolver.py — Monkeypatch-safe config resolution for plan_follow.

Allows tests to monkeypatch plan_core.PLANS_DIR and have the change
propagate to all submodules at call time.

Pattern:
  from . resolver import resolve_plans_dir, resolve_archive_dir, resolve_roadmaps_dir

  pd = resolve_plans_dir()  # returns plan_core.PLANS_DIR (monkeypatchable!)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Union


def _resolve(name: str, default: Union[Path, str]) -> Union[Path, str]:
    """Resolve a config value from plan_core facade at call time.

    Falls back to the default if plan_core isn't loaded yet (e.g. during
    initial import of the tools package).
    """
    pc = sys.modules.get("plan_follow.plan_core")
    if pc is not None:
        return getattr(pc, name, default)
    return default


def resolve_plans_dir() -> Path:
    return _resolve("PLANS_DIR", Path.home() / ".hermes" / "plans")


def resolve_plans_index() -> Path:
    return _resolve("PLANS_INDEX", Path.home() / ".hermes" / "plans" / "plans_index.json")


def resolve_archive_dir() -> Path:
    return _resolve("ARCHIVE_DIR", Path.home() / ".hermes" / "plans" / "archived")


def resolve_roadmaps_dir() -> Path:
    return _resolve("ROADMAPS_DIR", Path.home() / ".hermes" / "roadmaps")


def resolve_templates_dir() -> Path:
    """Templates-Verzeichnis — EINE Quelle statt drei.

    Bis 0.5.42 baute ``plan_templates`` den Pfad selbst aus
    ``PLAN_FOLLOW_PLANS_DIR`` (oder ``~/.hermes/plans``) und ignorierte damit
    sowohl ``plan_core.PLANS_DIR`` als auch eine andere ENV-Konfiguration:
    ein Test, der ``PLANS_DIR`` umbog, schrieb seine Templates weiter in die
    Produktion (Bughunt 2026-11-22, P3-5).
    """
    return Path(_resolve("TEMPLATES_DIR", Path(resolve_plans_dir()) / "templates"))


def resolve_memory_db() -> Union[Path, str]:
    """DB-Pfad des fts5-Memory (leer = dessen Standard-DB).

    ``PLAN_FOLLOW_MEMORY_DB`` erlaubt Tests, eine temporaere Kopie zu benutzen,
    ohne die Produktions-DB zu beruehren.
    """
    import os

    raw = os.environ.get("PLAN_FOLLOW_MEMORY_DB") or _resolve("MEMORY_DB", "")
    return Path(raw) if raw else ""


def resolve_memory_scope() -> str:
    """Scope, unter dem der Plan-Zustand im fts5-Memory liegt."""
    return str(_resolve("MEMORY_SCOPE", "plan_follow"))
