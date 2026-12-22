#!/usr/bin/env python3
"""Legt das Hermes-Profil ``peer-reviewer`` aus der Plugin-Distribution an (0.6.17).

Das Profil (SOUL.md, Skill peer-review, config.yaml) liegt unter
``profiles/peer-reviewer/``. Modell/Provider kommen aus den Plugin-Settings
(``plugins.entries.plan_follow.settings.peer_review.model|provider``, Dashboard:
Settings -> Plugins -> plan_follow); leer = Modell/Provider des Hosts.
Ein bereits vorhandenes Profil wird nie ueberschrieben (idempotent).

Aufruf:
    python3 scripts/setup_peer_review_profile.py
    python3 scripts/setup_peer_review_profile.py --model <modell> --provider <provider>
    python3 scripts/setup_peer_review_profile.py --json

Modell/Provider aus den Settings (Dashboard-Feld ``peer_review`` unter
``plugins.entries.agentiker-plan-follow.settings``; Alt-Bestand ``plan_follow``);
ein bestehendes Profil wird nie ueberschrieben (idempotent).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from peer_review_profile import PROFILE_NAME, ensure_peer_review_profile  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Legt das Hermes-Profil '{PROFILE_NAME}' fuer plan_follow an (idempotent)."
    )
    parser.add_argument("--plugin-root", default=str(ROOT), help="Plugin-Wurzel (Default: Repo-Root)")
    parser.add_argument("--model", default="", help="Modell (Default: Plugin-Setting, sonst Host)")
    parser.add_argument("--provider", default="", help="Provider (Default: Plugin-Setting, sonst Host)")
    parser.add_argument("--json", action="store_true", help="Ergebnis als JSON ausgeben")
    args = parser.parse_args(argv)

    result = ensure_peer_review_profile(
        Path(args.plugin_root), model=args.model, provider=args.provider
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        status = result.get("status")
        if status == "already_exists":
            print(f"Profil '{PROFILE_NAME}' existiert bereits — nichts geaendert.")
        elif status == "installed":
            print(
                f"Profil '{PROFILE_NAME}' angelegt: {result.get('profile_dir')} "
                f"(Modell: {result.get('model') or '—'}, Provider: {result.get('provider') or '—'})"
            )
        elif status == "no_distribution":
            print(f"Distribution fehlt: {result.get('path')}", file=sys.stderr)
        else:
            print(f"Profil '{PROFILE_NAME}' nicht angelegt: {result.get('error')}", file=sys.stderr)
    return 0 if result.get("status") in ("installed", "already_exists") else 1


if __name__ == "__main__":
    raise SystemExit(main())
