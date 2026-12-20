"""Briefing-Renderer: eine Stufe, ein Deliverable, ein Gate (Datei als Wahrheit, kein Chat)."""

from __future__ import annotations

DELIVERABLES = {
    "understand": "NOTES.md (Fakten: Dateien, Repro, Root-Cause, Optionen)",
    "design": "DESIGN.md (Schnittstelle, Aenderung, Risiken, Testplan)",
    "implement": "Diff (nur deklarierte Pfade)",
    "verify": "EVIDENCE im State (verify-Exit, stdout-Tail, Fingerprint)",
    "review": "REVIEW.md (Verdict pass, Findings mit Datei/Zeile/Severity)",
    "release": "CHANGELOG.md geaendert + verify-Gate gruen",
}

GATE_HINTS = {
    "understand": "NOTES.md in den Task-Ordner schreiben, dann stage op=gate",
    "design": "DESIGN.md in den Task-Ordner schreiben, dann stage op=gate",
    "implement": "nur deklarierte files/globs aendern, dann stage op=gate",
    "verify": "stage op=gate fuehrt den verify-Command aus (Exit 0 = gruen)",
    "review": "REVIEW.md mit 'verdict: pass' ablegen (frischer Kontext), dann stage op=gate",
    "release": "CHANGELOG.md aendern (verify bleibt gruen), dann stage op=gate",
}


def render_brief(state: dict) -> str:
    stages = state.get("stages") or []
    stage = state["stage"]
    idx = stages.index(stage) + 1 if stage in stages else 0
    files = ", ".join(state.get("files") or []) or "-"
    globs = ", ".join(state.get("globs") or []) or "-"
    lines = [
        f"STAGE {idx}/{len(stages)} — {stage} (Grade {state['grade']})",
        f"TASK: {state['task_id']}" + (f"  PLAN: {state['plan_id']}" if state.get("plan_id") else ""),
    ]
    if state.get("goal"):
        lines.append(f"ZIEL: {state['goal']}")
    lines += [
        f"ERLAUBTE PFADE: files=[{files}] globs=[{globs}]",
        f"REPO: {state.get('repo') or '-'}",
        f"DELIVERABLE: {DELIVERABLES.get(stage, '-')}",
        f"GATE: {GATE_HINTS.get(stage, 'stage op=gate')}",
        "REGELN: keine anderen Pfade aendern; Behauptung nur mit Exit-Code (Evidence im State);",
        "        bei gruenem Gate sofort stage op=advance; bei rotem Gate Ursache fixen und Gate neu.",
        "KONTEXT: nur die hier genannten Pfade und das BRIEFING laden (keine Chat-Historie).",
    ]
    return "\n".join(lines) + "\n"


def banner_text(state: dict) -> str:
    """Ein-Zeilen-Banner fuer pre_llm_call (kurz halten: <= 80 Token)."""
    stages = state.get("stages") or []
    stage = state["stage"]
    idx = stages.index(stage) + 1 if stage in stages else 0
    gate = ((state.get("gates") or {}).get(stage) or {}).get("status") or "offen"
    stale = " STALE" if state.get("stale") else ""
    next_cmd = "advance" if gate == "pass" and not state.get("stale") else "gate"
    return (
        f"[STAGE {idx}/{len(stages)} {stage}] gate: {gate}{stale} | "
        f"task: {state['task_id']} | naechster: stage op={next_cmd} task_id={state['task_id']}"
    )
