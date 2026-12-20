#!/usr/bin/env python3
"""Live-Check nach Deploy 0.6.0 (p2g).

Prueft:
  1. Live-Ordner ~/.hermes/plugins/plan_follow: VERSION 0.6.0 + plan_stage/ vorhanden
  2. config.yaml: agentiker-stage deaktiviert, agentiker-plan-follow aktiv
  3. Registrierung aus der LIVE-Kopie (Frischimport): 40 Tools inkl. 'stage',
     Hooks pre_verify + subagent_stop

Exit 0 nur wenn alle Checks OK sind.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

EXPECTED_VERSION = "0.6.0"


def check_live(home: Path | None = None, *, check_import: bool = True) -> tuple[bool, list[str]]:
    home = Path(home or os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
    lines: list[str] = []
    ok = True

    live = home / "plugins" / "plan_follow"
    version_file = live / "VERSION"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else ""
    if version == EXPECTED_VERSION:
        lines.append(f"OK   live plan_follow {version}")
    else:
        ok = False
        lines.append(f"FAIL live plan_follow VERSION={version!r} (erwartet {EXPECTED_VERSION})")

    if (live / "plan_stage" / "tool.py").is_file():
        lines.append("OK   live plan_stage/ vorhanden")
    else:
        ok = False
        lines.append("FAIL live plan_stage/ fehlt")

    cfg_path = home / "config.yaml"
    cfg: dict = {}
    if cfg_path.is_file():
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    plugins_cfg = cfg.get("plugins") or {}
    enabled = set(plugins_cfg.get("enabled") or [])
    disabled = set(plugins_cfg.get("disabled") or [])
    stage_off = ("agentiker-stage" in disabled) or (
        "agentiker-stage" not in enabled and "stage" not in enabled
    )
    if stage_off:
        lines.append("OK   agentiker-stage deaktiviert")
    else:
        ok = False
        lines.append("FAIL agentiker-stage ist noch aktiv (Namenskollision mit plan_follow:stage)")

    plan_on = (
        "agentiker-plan-follow" in enabled or "plan_follow" in enabled
    ) and "agentiker-plan-follow" not in disabled
    if plan_on:
        lines.append("OK   agentiker-plan-follow aktiv")
    else:
        ok = False
        lines.append("FAIL agentiker-plan-follow ist nicht aktiv")

    if check_import:
        try:
            plugins_dir = str(home / "plugins")
            if plugins_dir not in sys.path:
                sys.path.insert(0, plugins_dir)
            for mod in [m for m in sys.modules if m == "plan_follow" or m.startswith("plan_follow.")]:
                del sys.modules[mod]
            import plan_follow

            class _Ctx:
                def __init__(self) -> None:
                    self.tools: dict = {}
                    self.hooks: dict = {}

                def register_tool(self, name, toolset, schema, handler, description="", **kw):
                    self.tools[name] = toolset

                def register_hook(self, name, callback):
                    self.hooks.setdefault(name, []).append(callback)

                def register_skill(self, *args, **kwargs):
                    pass

            ctx = _Ctx()
            plan_follow._register_tools(ctx)
            plan_follow._register_hooks(ctx)
            if len(ctx.tools) == 40 and "stage" in ctx.tools:
                lines.append("OK   live register: 40 Tools inkl. stage")
            else:
                ok = False
                lines.append(
                    f"FAIL live register: {len(ctx.tools)} Tools, stage={'stage' in ctx.tools}"
                )
            missing = [h for h in ("pre_verify", "subagent_stop") if h not in ctx.hooks]
            if missing:
                ok = False
                lines.append(f"FAIL live hooks fehlen: {missing}")
            else:
                lines.append("OK   live hooks: pre_verify, subagent_stop registriert")
        except Exception as exc:  # noqa: BLE001 — Check soll melden, nicht werfen
            ok = False
            lines.append(f"FAIL live Import/Registrierung: {type(exc).__name__}: {exc}")

    return ok, lines


def main() -> int:
    ok, lines = check_live()
    for line in lines:
        print(line)
    print("RESULT:", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
