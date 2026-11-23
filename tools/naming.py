"""naming.py — Plan-IDs aus Freitext bauen.

Bughunt 2026-11-22 (P2/B-16): ``create_plan`` und ``plan_import`` bauten die
Plan-ID mit ``goal.lower().replace(' ', '-')``. Ein Goal mit ``/`` in der
ersten Zeile („Fix API/Client") ergab dann ``2026-11-23-fix-api/client`` und
``_plan_path`` zeigte auf einen nicht existierenden Unterordner —
``FileNotFoundError`` beim ersten Schreiben. Zeichen wie ``:`` oder ``?``
zerlegten den Namen auf Windows-Dateisystemen.
"""

from __future__ import annotations

import re
import unicodedata

_SLUG_DEFAULT = "plan"


def slugify_goal(goal: str, limit: int = 40) -> str:
    """Dateisystem-sicheres ID-Fragment aus einem Goal.

    Erlaubt sind ausschliesslich ``a-z``, ``0-9`` und ``-``. Umlaute werden
    transliteriert (ä → a), alles andere zu ``-`` zusammengezogen, und das
    Ergebnis ist nie leer (Fallback ``plan``).
    """
    text = str(goal or "").replace("ß", "ss").replace("ẞ", "SS")
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = text[:limit].strip("-")
    return text or _SLUG_DEFAULT


def plan_id_from_goal(created_iso_date: str, goal: str) -> str:
    """Plan-ID im Format ``<YYYY-MM-DD>-<slug>``."""
    return f"{created_iso_date}-{slugify_goal(goal)}"


__all__ = ["plan_id_from_goal", "slugify_goal"]
