# Bug-Hunt Runde 18 — Report (2026-12-29, plan_follow)

Projekt: /home/jo/dev/plugins/plan_follow · HEAD 56c68fd · VERSION 0.8.18
Hunt-Session: bed6ed4c-3f7 (25 Findings offen) · Baseline: 2700+ Tests rc=0, ruff clean
Diff-Basis: 184df63..HEAD (0.8.15–0.8.18, R17-Fixwellen, 1700+/−204) + Peripherie
Methodik: drei Lanes (A Stage-Modul, B Hooks/Coord/MCP/Coverage, C Tools/Templates) +
eigene Diff-Jagd (Parent-Verifikation); alle Befunde im Frischprozess reproduziert
(Probes: `/home/jo/.hermes/cache/scratch/r18-planfollow/`).

## Ergebnis

25 Findings — **P1: 1, P2: 8, P3: 16**. Alle reproduziert (kein Spekulatives).
R17 ist bis auf R17-A1 (Folgefehler, siehe A2) sauber uebernommen.

## P1 — sofort

1. **R18-A1 tools/review.py:99 (+ tools/base.py:1249)** — `save_review_result` /
   `invalidate_review_result` schreiben im Frischprozess ins falsche Plan-File:
   R17-C9 routet sie ueber `mutate_task` → `plan_for_write`, und `plan_for_write`
   ignoriert das Session-Register (`session_register.recall_plan`) und nimmt
   `_recover_plan_from_disk()`. Ohne `STATE.active_plan_id` (MCP, One-Shot-CLI) wird ein
   fremder Plan gewaehlt oder abgelehnt; bei toter Fremd-Session landet das Review im
   fremden Plan und die Session wird auf ihn umgebogen.
   Repro: `laneC/probe_review_fresh2.py` (deadB: `save_ok True, B_review 'ok A', active_after planB`).

## P2 — Integritaet

- **R18-A2 tools/task_complete.py:494 (+ plan_stage/state.py:612)** — verify-Drift ist eine
  Sackgasse (R17-A1-Regression): `_stage_verify_for_complete` gibt `None` bei
  `state.verify != plan_verify`, `apply_update` uebernimmt einen geaenderten verify aber nie
  („nur setzen wenn leer“). `plan_complete` landet im stage_block-Zweig („Stage-Gate offen →
  stage(op=gate)“), und das Gate faehrt ewig den ALTEN Befehl. Nur abort+restart loest das.
  Repro: `r18-planfollow/repro_a1_deadlock.py`.
- **R18-A3 plan_stage/state.py:422** — `validate_state` wirft bei unhashbarem `grade`
  (JSON-Liste/Dict) rohe `TypeError`; `_bridge_call` faengt nur `StageError`, `_bound_active`
  liegt ausserhalb des try → `plan_complete`, `stage_tool`, `list_states` crashen statt Meldung.
  Repro: `laneA/c1_probe.py`.
- **R18-A4 plan_stage/tool.py:539** — R17-A2 invalidiert bei `back` nicht vollstaendig:
  (a) Ziel `review` (z. B. release→review) hat `index == index`, obwohl REVIEW.md + Gates
  weg sind — naechstes Review-Gate meldet `pass` aus altem `review_result`;
  (b) Grade-S-Stages `['implement','verify']` kennen kein `review` → nie invalidiert.
  Repro: `laneA/c2_probe.py`, `laneC/probe_a2_gradeS.py`.
- **R18-A5 plan_stage/tool.py:544** — `op=back` wirft nach bereits committetem Back
  (`invalidate_review_result_for` → PlanConflictError/PlanGoneError/OSError/ValueError),
  Tool meldet `ok:false` obwohl Stage/Gates/REVIEW.md zurueckgesetzt sind → Retry = zweiter Back.
  Repro: `laneA/c3_probe.py`.
- **R18-B1 plan_hooks.py:1406** — R17-C3-Guard greift bei verwaister `plan_id` nicht: der
  not-current-Zweig leert `plan_id` nur bei `_plan_finished(plan)`, nicht wenn der Plan
  archiviert/geloescht ist → `_coordination_cleanup_due` dauerhaft True, jeder `pre_llm_call`
  schreibt `sessions.json` + Cleanup. Repro: `laneB/probe_c3.py`.
- **R18-B2 plan_hooks.py:291** — Housekeeping schreibt `_hook_active_plan()` (Prozess-Slot)
  als `plan_id` in den Session-Eintrag einer planlosen Session → naechster Turn zeigt das
  Task-Banner eines fremden Plans. Repro: `laneB/probe_cross.py`.
- **R18-B3 mcp_server.py:342** — `set_plan_status(plan_id=fremd, aborted/pending)`:
  `_save_plan` setzt `STATE.active_plan/active_plan_id/active_plan_sig` und den Index-Anker;
  anders als `mutate_task` (0.6.9: fremder plan_id ist Update, kein plan_select) wird der
  vorher aktive Plan danach nicht wiederhergestellt → ein MCP-Client, der einen fremden Plan
  pausiert/abbricht, schaltet den aktiven Plan des Prozesses und den Index-Anker um.
  Repro: `laneB/probe_c1_active.py`.
- **R18-B4 plan_hooks.py:1718** — `on_session_finalize` nimmt `plan_id_drop` aus dem
  Prozess-Slot: beim Finalisieren von Session B werden TTS-Maps von Plan A geloescht und
  `_last_session_end` in `PA.json` geschrieben; B's eigene Eintraege bleiben.
  Repro: `laneB/probe_c6.py`.

## P3 — Robustheit (16)

Stage: A6 (`ensure_stage_state`-Reparaturpfad schreibt v0 ohne `.bak`, tool.py:1087),
A7 (`mutate_state_file` liefert bei Backup-Fehler migrierten State und ueberspringt die
Mutation still, state.py:329), A8 (`tree_fingerprint` ohne Repo haengt vom Prozess-CWD ab,
gates.py:402), A9 (`on_session_finalize` → `_drop_session_maps` ohne `_commit_tts_state` →
doppelte TTS-Ansagen, plan_hooks.py:212).
Hooks/Coord/MCP: B5 (`_tts_pending_emitted` wird nie aufgeraeumt, plan_hooks.py:198),
B6 (HTTP-Notification → 200 + Body `null`, mcp_server.py:577), B7 (JSON-RPC-Batch →
AttributeError/500, mcp_server.py:449), B8 (`_prune_notifications_locked`: Nicht-Dict-Eintrag
→ AttributeError blockiert Pruning dauerhaft, coord_state.py:393).
Tools/Templates: C1 (`{{param}}` in `globs` nicht substituiert, plan_templates.py:712),
C2 (Nicht-Dict-Task in User-YAML crasht `plan_create`, :667), C3 (`save_user_template`
verwirft `stage:"false"` String, :524), C4 (`depends_on` int/True crasht create+analyze,
tools/task_create.py:91), C5 (`plan_simulate` ignoriert depends_on-String, plan_simulate.py:43),
C6 (`_safe_plan_id` crasht bei int/list/dict, tools/base.py:1093), C7 (`plan_admin(stats/
analyze)` schreibt trotz `read_only` ueber `_get_active_plan(recover=True)`, plan_mgmt.py:616),
C8 (`plan_template`/`admin template` crasht bei Nicht-String `name`, plan_templates.py:750).

## Fix-Roadmap (Vorschlag)

1. **Welle 1 (P1 + Gate-Integritaet):** A1 (`plan_for_write` zuerst Session-Register
   fragen), A2 (verify-Drift aufloesbar: `apply_update` darf verify aendern, solange
   `gates.verify` kein frischer pass ist; alternativ Gate mit Plan-Befehl fahren und im
   State festschreiben), A3 (Typ-Guard in `validate_state` + Bindungspfad kapseln),
   A4 (`back` invalidiert immer, wenn der Task ein Review hat).
2. **Welle 2 (Hooks/Bindung):** B1, B2, B3, B4, A5.
3. **Welle 3 (P3 Stage/Hooks):** A6–A9, B5–B8.
4. **Welle 4 (P3 Tools/Templates):** C1–C8.
   Je Welle: Tests, VERSION/CHANGELOG, Pre-Commit, Tag, Push, Release, Deploy, Findings
   in `bed6ed4c-3f7` auf fixed.

## Muster der Runde

- **Zwei Aufloesungswege fuer „aktiver Plan“:** A1 (`plan_for_write` vs `_get_active_plan`),
  B3 (Save-Nebenwirkung vs Restore), B4 (Prozess-Slot vs Session-Eintrag), B2 (Fremd-Plan
  im Sessions-Eintrag). Ein gemeinsamer „welcher Plan gehoert dieser Session“-Helfer fehlt.
- **Guard gegen Service-Leichen:** B1 — Bedingungen, die „irgendein Eintrag traegt plan_id“
  als „es gibt Arbeit“ lesen, werden von Leichen dauerhaft wahr gehalten.
- **Monotone Updates vs. veraenderliche Konfiguration:** A2 — `verify` ist monoton
  eingefroren, wird aber von plan_complete gegen den Plan verglichen; beide Welten passen
  nicht zusammen.
- **Typklasse (R16/R17 wieder):** A3, C4, C6, C8 — JSON-Tool-Args liefern List/Dict/int/str,
  Handler casten nicht zentral.

Randnotiz: `.coveragerc` nennt weiter `.plan_suggest`, `.plan_decompose`, `.plan_sync`
(seit 0.8.0 weg) — harmlos, tote Konfiguration.
