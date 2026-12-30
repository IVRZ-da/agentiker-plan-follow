# plan_follow Adoption 0.8.23 — Baseline, Messung, KEEP/REVERT

Stand: 2026-12-30 (Release 0.8.23). Vorbild: code_intel-Policy-Doku (adoption-policy-2026-12.md im code_intel-Plugin).

## Was 0.8.23 einfuehrt (Adoptionshebel nach code_intel-Muster)

- System-Prompt-Sektion `plan-follow` (Trigger-Tabelle, 27 Tools + 15 stage-Ops; Schalter
  `prompt_section`, Env `PLAN_FOLLOW_PROMPT_SECTION=0`).
- Intent-Hints im `pre_llm_call` fuer plan_follow- und stage-Ops (kopierfertig, Bridge-bewusst;
  Schalter Env `PLAN_FOLLOW_INTENT_HINTS=0`).
- Trigger-Praefix ("Use when ...") in den Description-Katalog-Zeilen der 23 deferred Tools + stage.
- Policy-Middleware `tool_execution` (Schalter `policy_enforce`, Env `PLAN_FOLLOW_POLICY=0`):
  - Plan-Store: read_file/search_files/terminal auf `~/.hermes/plans/*.json` -> plan_admin(stats) /
    plan_list / plan_search (Erfolg statt Dateitext).
  - Markdown-Plan-Guard: write_file/patch mit Checkliste ohne aktiven Plan -> Block + plan_create.
  - Stage-Store: `~/.hermes/plugin-data/agentiker-stage/**/state.json` -> stage(op=current|status)
    bzw. Block bei write/patch.
- Stage-Fehlertexte nennen den Korrektur-Aufruf (Kein State, stale, restart, reason, update);
  rote Gates -> back-Hinweis; `_op_gate` next nennt back.
- `tool-calls.log` loggt jetzt auch stage/read_file/write_file/search_files/execute_code/tool_call.

## Baseline (vor 0.8.23, state.db, 20.–29.12.2026)

- stage-Tool: 2067 Calls, 8 aktive Tage (20.–29.12.), Ops: gate 858, advance 761, update 72,
  review 68, back 40, current 23, brief 18, status 6, start 6, restart 4, abort 2;
  0 Calls: lesson, next, handoff, cleanup; ok:false 240 (11,6 %).
- state.db plan_* gesamt: plan_complete 6058, plan_update 2228, plan_create 1340;
  plan_search 1, plan_simulate 1, plan_admin 2, plan_review_profiles 2, plan_session 4,
  plan_duedate 0, plan_git 0, plan_restore 0.
- tool-calls.log: 0 stage-Calls (Logger-Filter) — Artefakt, nicht echte 0-Nutzung.
- Guard-Ersatz (`[plan_follow Policy]`): 0 (Feature neu).
- Stage-States: 199 (done 163, aborted 22, pending 12, active 2); Grade M 165, S 21, L 13.

## Messung

    env -u PYTHONPATH <venv>/python3 scripts/adoption_report.py --days 7
    env -u PYTHONPATH <venv>/python3 scripts/adoption_report.py --days 7 --json

Report-Felder: tools_total, plan_and_stage, stage{total,ops,errors}, guards{total,by_tool}, top_tools.
Zusatz: `~/.hermes/plans/.session-logs/tool-calls.log` enthaelt ab 0.8.23 auch stage/read_file/...

## KEEP/REVERT (Wiedervorlage nach 7 Tagen)

KEEP, wenn im 7-Tage-Fenster:
1. stage-Ops lesson/handoff/next/cleanup zusammen > 0 (oder begruendet weiter 0)
2. plan_search + plan_admin + plan_duedate + plan_simulate > Baseline 0
3. Guards total > 0 und kein messbarer Anstieg ok:false bei stage/plan_complete
4. Tool-Treffer (`tool_search`) auf plan_follow-Tools vorhanden

REVERT bei Regressions: `policy_enforce: false` (Guards aus), `prompt_section: false` (Sektion aus),
`PLAN_FOLLOW_INTENT_HINTS=0` (Hints aus) — jeweils ohne Code-Aenderung, Schalter in plugin.yaml/Env.

## Bekannte Grenzen

- Guard fuer write_file/patch gilt nur ohne aktiven Plan (globaler Pointer; Multi-Session-Fall
  kann Guard abschalten).
- Maintenance-Skripte, die Plan-JSON direkt lesen/schreiben: `PLAN_FOLLOW_POLICY=0`.
