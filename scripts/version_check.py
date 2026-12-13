#!/usr/bin/env python3
"""Prueft, ob VERSION, plugin.yaml, pyproject.toml und CHANGELOG dieselbe Version nennen.

Warum: Bis 0.5.60 lief diese Pruefung nur im Pre-Commit-Hook des Repos. Ein Bump,
der eine der vier Stellen vergisst, faellt damit erst beim naechsten Commit auf —
und ``hermes plugins list`` zeigt dann eine andere Version als ``pip show``.

Aufruf:
    env -u PYTHONPATH <venv>/bin/python scripts/version_check.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1]


def _lesen(name: str) -> str:
    return (PLUGIN_DIR / name).read_text(encoding="utf-8")


def main() -> int:
    version = _lesen("VERSION").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        print(f"VERSION ist keine x.y.z-Version: {version!r}")
        return 1

    gefunden: dict[str, str] = {"VERSION": version}

    yaml = _lesen("plugin.yaml")
    m = re.search(r"^version:\s*\"?([^\"\s]+)\"?\s*$", yaml, re.MULTILINE)
    gefunden["plugin.yaml"] = m.group(1) if m else "<fehlt>"

    pyproject = _lesen("pyproject.toml")
    m = re.search(r"^version\s*=\s*\"([^\"]+)\"", pyproject, re.MULTILINE)
    gefunden["pyproject.toml"] = m.group(1) if m else "<fehlt>"

    changelog = _lesen("CHANGELOG.md")
    m = re.search(r"^##\s*\[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    gefunden["CHANGELOG.md"] = m.group(1) if m else "<fehlt>"

    abweichend = {k: v for k, v in gefunden.items() if v != version}
    for name, wert in gefunden.items():
        print(f"{name}: {wert}")
    if abweichend:
        namen = ", ".join(sorted(abweichend))
        print(f"\nFEHLER: abweichend von VERSION {version}: {namen}")
        return 1
    print(f"\nOK: alle vier Stellen nennen {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
