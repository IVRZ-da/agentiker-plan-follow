# Stage-Arbeit in plan_follow — Analyse und Verbesserungswellen

Stand: 2027-01-01 · Basis: plan_follow 0.8.31 (HEAD 9ba9b6f) · Methode: Plugin-Zustands-Audit
(Messfenster state.db 2026-12-20 bis 2027-01-01, 12 Tage; 315 Stage-States; 237 Plan-JSONs;
Code 0.8.31; zuletzt gewonnene Suite-Coverage 93,13 % in 0.8.29; Bug-Hunt R19 27/27 fix).

## 1. Messbasis

- Stage-Code: 4.403 Zeilen (`plan_stage/` 4.081: tool.py 1.491, gates.py 1.098, state.py 1.055,
  hooks.py 306, brief.py 59, paths.py 40; `plan_stage_bridge.py` 322).
- Tool `stage`: 15 Ops, Schema 1.645 Zeichen / 411 Tokens (deferred, kein Dauerposten).
- Quellen: `~/.hermes/state.db` (Tool-Antworten, Timeline), `~/.hermes/plugin-data/agentiker-stage/`
  (state.json), `~/.hermes/plans/*.json`, `scripts/adoption_report.py`, `scripts/tool_schema_audit.py`.
- Hinweis: `adoption_report.py --days 30` zeigt faktisch nur 12 Tage — state.db reicht nicht weiter zurueck.

## 2. Was die Stage-Arbeit heute leistet

- States 315: 282 done, 29 aborted, 2 pending, 2 active. Grade M 275, S 22, L 18.
- Gates: 1.128 gruen / 118 rot (9,5 %). 55 von 315 States (17 %) hatten mindestens ein rotes Gate.
- Verify: 308 Laeufe, Ø 6,8 s (gesamt 35 min, max 161 s).
- Abdeckung: 302 Tasks in Plaenen ab 23.12., davon 232 mit Stage-State; 70 explizit `stage: false`
  (30 release, 22 analysis, 10 ops, 4 docs, 1 fix, 1 bugfix). Opt-out-Regeln greifen sauber.
- Stabilitaet: `stage`-Tool ok:false = 79/3.905 = 2,0 % (vor 0.8.23: 240/2.067 = 11,6 %).
- Nutzung 12 Tage: 3.905 stage-Calls, 2,66 M Zeichen ~ 665 k Tok Antwortvolumen.
  Ops: gate 1514, advance 1350, update 193, review 104, back 69, brief 51, current 37, start 32,
  abort 24, status 23, restart 7, cleanup 3. lesson/next/handoff: 0.
- Rote Gates nach Telemetrie: implement-scope 45, review-verdict 30, verify-exit 9,
  understand NOTES.md fehlt 8, review REVIEW.md fehlt 6, review findings 6, release stale 5,
  implement repo 5, version 3/1.
- Antwort-Ebene (95 rote Gate-Antworten): scope 62, NOTES.md fehlt 13, verify exit 11,
  keine Aenderung 8, REVIEW.md fehlt 7, Evidence veraltet 6, review_result failed 2.

## 3. Befunde

B1 — Manueller advance ist fast immer Zeremonie (groesster Hebel).
   891 von ~1.378 gruenen Gates (65 %) folgt als naechster Tool-Call `op=advance`, Median 3,5 s
   (p90 7 s). Die 1.350 advance-Calls sind 23 % aller stage-Calls. Auto-Advance gibt es nur bei
   Grade S (22 von 315 States = 7 %).

B2 — Implement-Scope-Fails teuer und mechanisch reparierbar.
   62 rote scope-Antworten (45 Tasks), haeufigster Grund; Median 3 Tool-Calls bis zum naechsten
   gruenen Gate (p90 17, max 161). Offender: code 77, docs/md 76 (README.md 27x, CHANGELOG 6,
   VERSION 6, plugin.yaml 7), tests 53, config 17, __init__.py 10. 26 von 62 Faellen: genau EIN
   Offender. Fehlermeldung nennt Offender, aber keinen fertigen Reparaturschritt.

B3 — „Kein Stage-State“ fuer bewusst stagelose Tasks.
   26 Fehler; ~12 auf Opt-out-Tasks (kind in docs/analysis/ops oder stage:false), 11x mit
   nicht aufgeloester plan_id („plan '?'“). Antwort sollte ok:true sein: kein Gate noetig.

B4 — Review-Kette ausgeduennt.
   `plan_complete`: 1.916/2.904 Calls mit skip_review=true (66 %), 1.741 ohne Begruendung.
   Profil-Tasks: 78 passed review_result, 77 review_waived, 15 ohne beides (7 Altfaelle,
   4 nach scope_changed invalidiert). Stage-Review: 240 pass / 18 unknown / 2 changes; Quelle
   REVIEW.md/manuell 230, Subagent-Hook 30, leer 76. Nonce-Pfad `op=review`: 104 Calls a Ø 7,6 KB
   (793 KB), 44 pending_review angelegt -> 30 vom Hook eingeloest (68 %).

B5 — Release-Gate laeuft an der Zielgruppe vorbei.
   30 von 34 release-Tasks haben `stage: false` (Opt-out-Konvention); das Release-Gate lief 11x.
   5 von 6 roten Releases waren „stale“ (Datei-Edit nach verify).

B6 — Zustands-Hygiene.
   29 aborted, 21 ohne Grund; Gruende u.a. „versehentlich ohne plan_id“, „falscher Pfad (manual/)“,
   „Doku/Test-Task“. 12x start-Konflikt, 7x restart auf aktivem Task abgelehnt, 5x back ohne
   reason, 3x back-Limit, 2x abort ohne reason.

B7 — Antwort-Vertraege ungleich.
   status Ø 10,3 KB (23 Calls = 236 KB), review Ø 7,6 KB, update Ø 1,4 KB, gate Ø 541 B.

B8 — Tote Flaechen.
   Ops lesson/next/handoff 0x in 12 Tagen, cleanup 3x. plan_follow: plan_duedate, plan_git,
   plan_restore, plan_simulate 0x im Fenster.

B9 — Kein Aggregat ueber States.
   Gate-Raten, Fail-Reasons, Dauern, waived-Quote nur per Ad-hoc-SQL aus state.json.

## 4. Entscheidungen (Johannes, 2027-01-01)

1. Auto-Advance fuer Grade M: ja (Default an).
2. skip_review-Begruendungspflicht + Gesamt-Review: einfuehren.
3. Releases durchs Stage-Gate: ja (kein pauschales stage:false mehr).
4. Alle Wellen A/B/C als ein Plan anlegen und umsetzen.

## 5. Wellen, Tasks, Versionen

Plan: `2027-01-01-stage-reibung-wellen-a-b-c` (13 Tasks, t0–t12, 9 Stage-States).

Welle A — Alltagsreibung (Release 0.8.32)
  t1  Auto-Advance Grade M default; `op=gate(advance=true)`; Abschalten per .stage.json.
  t2  Scope-Fail-Payload mit fertigem `stage(op=update, files=[bisherige+Offender])`;
      Opt-out-Auskunft (ok:true statt "Kein Stage-State"); Pflichtfelder/Fehlertexte
      (back/abort reason, restart auf aktivem Task).
  t3  status kompakt (~1-2 KB, verbose=true); op=review liefert Prompt-Pfad+Nonce statt Volltext.
  t4  Release 0.8.32.

Welle B — Review-Kette ehrlich (Release 0.8.33)
  t5  plan_complete: skip_review nur mit Begruendung; Gesamt-Review-Pflicht am Planende bei
      gehaueften Waives; invalidierte Reviews blocken/verlangen Ersatz.
  t6  Stage-Review substanzieller: Grade M verlangt Selbstcheck-/Findings-Sektion im REVIEW.md;
      Grade L verlangt frische-Quelle (op=review/subagent_stop); Nonce-Fallback-Hinweis.
  t7  Release 0.8.33.

Welle C — Aufraeumen & Sichtbarkeit (Release 0.8.34)
  t8  tote Ops lesson/next/handoff streichen (OPS, Schema, Hints, Doku, Tests);
      Fehlertexte loesen plan_id/task_id der Session-Bindung auf.
  t9  plan_admin op=stage_stats (Gate-Raten, Fail-Reasons, Dauern, waived-Quote, offene States).
  t10 Orphan-Hygiene: abort-Pflichtgrund; cleanup um pending ohne plan_id/falsche Pfade (dry_run).
  t11 Releases durchs Stage-Gate: release-Task ohne pauschales stage:false, `scripts/release_preflight.sh`
      als verify (Version/CHANGELOG/version_check/git status VOR Deploy), verify_release.sh
      bleibt Post-Deploy-Check; release-Gate (VERSION+CHANGELOG geaendert, frischer Fingerprint).
  t12 Release 0.8.34.

Erwartete Wirkung: ~890 Roundtrips/12 d weniger durch Auto-Advance (23 % der Stage-Calls),
~1-2 Calls je Scope-Fail gespart, 26 Fehler/Jahr-Fenster -> 0, Review-Kette nachvollziehbar,
tote Ops weg, Stage-Qualitaet als 1 Aufruf sichtbar, Releases im Gate statt daneben.

Risiko-Hinweise: Auto-Advance nimmt den manuellen Stufenwechsel als Checkpoint — Messung zeigt
er war keiner (Median 3,5 s). Grade L bleibt manuell. Release-Tasks des laufenden Plans behalten
bis t11 die bisherige Konvention (`stage: false`, verify_release.sh) — die neue Regel gilt ab
dem naechsten Plan.

## 6. Rohdaten/Luecken

- state.db-Fenster 12 Tage; aeltere stage-Aufrufe nicht auswertbar.
- Coverage der plan_stage-Module nur ueber Teil-Suite gemessen (72,19 %, nicht aussagekraeftig,
  Luecken werden von tests/test_plan_stage_bridge.py und tests/test_plan_stage_review_dedupe.py
  abgedeckt); Gesamtsuite-Gate 93 %.
- Offene Wiedervorlage nach Release 0.8.34: Nachmessung adoption_report + stage-Aggregat
  (auto_advance-Anteil, scope-Fail-Rate, nochmal 7 Tage).
