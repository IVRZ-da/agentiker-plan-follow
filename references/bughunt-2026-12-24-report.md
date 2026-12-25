# Bug-Hunt Runde 17 — Report (2026-12-24, plan_follow)

## Fix-Stand

- **Welle 1 (0.8.15, 2026-12-24):** R17-A1, R17-A2, R17-C1 gefixt; Regressionstests
  `tests/test_bughunt_r17_welle1.py` (7 Tests). Offen: 15 P2, 17 P3.
- **Welle 2 (0.8.16, 2026-12-24):** R17-A3, A4, A5, A6, A7, A8, B3 gefixt;
  `tests/test_bughunt_r17_welle2.py` (7 Tests). Offen: 8 P2, 17 P3.
- **Welle 3 (0.8.17, 2026-12-24):** R17-B1, B2, B4, B5, C2, C3, C4, C5 gefixt;
  `tests/test_bughunt_r17_welle3.py` (8 Tests). Offen: 0 P2, 17 P3.
- **Welle 4 (0.8.18, 2026-12-25):** R17-A9, A10, B6–B12, C6–C12, D1 gefixt;
  `tests/test_bughunt_r17_welle4.py` (17 Tests). Offen: 0.


Projekt: /home/jo/dev/plugins/plan_follow · HEAD b95c8da · VERSION 0.8.14
Hunt-Session: 55884143-3d2 (35 Findings offen) · Baseline: 2719 Tests rc=0
Diff-Basis: 0.5.66 (e40000c, Ende Runde 16) .. HEAD — 87 Commits, 171 Dateien, +24.714/−8.045
Methodik: drei Lanes (A Stage-Bridge/plan_stage, B Wellen 0.7–0.8.14, C Hooks/MCP/
Dashboard/Register/Locks) + Scan (python-backend) + Parent-Verifikation aller P1/P2-Probes
(`.hermes/cache/scratch/r17-planfollow/verify-out/`, `verifiziert.md`).

## Ergebnis

35 Findings — **P1: 3, P2: 15, P3: 17**. Alle P1/P2 im Frischprozess reproduziert.
Die vierzehn Befunde der Wellen A/B/C liegen als `R17-*` in der Session; die drei P1 sind
Gate-/Datenintegrität und zuerst zu fixen.

## P1 — sofort

1. **R17-A1 plan_stage/gates.py:901** — Verify-Dedupe vergleicht nur den tree_fingerprint,
   nicht den verify-Command. Wer `verify` ändert (oder es nach einem gruenen Lauf leer wird),
   bekommt `plan_complete(auto_verify=true)` mit dem alten Gate-Lauf gruen: Task completed,
   verify_last exit 0, obwohl der neue Befehl nie lief. Klasse: R16-B1 (Truthiness) —
   hier „Cache-Schluessel zu klein".
2. **R17-A2 plan_stage/tool.py:478** — `stage(op=back)` loescht REVIEW.md und die Gates,
   aber nicht `task.review_result`. Das naechste Review-Gate meldet wieder pass
   („plan_follow review_result=pass") ohne neues REVIEW.md.
3. **R17-C1 mcp_server.py:299** — `set_plan_status(plan_id=…)` schreibt mit
   `pc._save_plan(plan)` ohne expected_sig; bei expliziter plan_id ist
   `STATE.active_plan_id` leer → keine Konfliktpruefung, fremde Parallel-Updates gehen verloren.

## P2 — Integritaet

- **R17-A3/A4 plan_stage/tool.py:866** — Session-Bindung kaputt: (A3) gebundene Session an
  erledigtem Task faellt auf den globalen `active.json`-Pointer zurueck; (A4) explizites
  `plan_id` kombiniert mit gebundener `task_id` bindet die Session auf einen fremden Plan um.
- **R17-A5 plan_stage_bridge.py:183** — `read_stage_state` validiert nicht: ein State mit
  `"status": "done"` (JSON-Dict) genuegt, `stage_block_reason` ist None, `plan_complete`
  schliesst ohne Gate ab.
- **R17-A6 plan_stage/gates.py:363** — `tree_fingerprint` ohne Repo ist `sha1("")` = konstant;
  die stale-Erkennung ist tot, verify→review-Advance laeuft gruen durch.
- **R17-A7 plan_stage/tool.py:226** — `stage op=start` TOCTOU (exists() ausserhalb Lock,
  save_state prueft nicht); `op=restart` archiviert ohne Task-Lock.
- **R17-A8 tools/task_complete.py:596** — `auto_retry` greift nicht, wenn das Stage-Gate-Verify
  fehlschlaegt (frueher Return vor der Retry-Schleife).
- **R17-B1 tools/plan_mgmt.py:767** — `plan_admin(stats/analyze)` liest nur `STATE.active_plan_id`
  → „Kein aktiver Plan" im Frischprozess (Tests, MCP, erster Call), `export` findet ihn aber.
- **R17-B2 tools/review.py:22** — Scope-Fingerprint um `globs` erweitert ohne Migration:
  alle Alt-Reviews werden ungueltig, naechstes `plan_update` loescht `review_result`.
- **R17-B3 tools/task_complete.py:596** — Stage-Verify-Fehler invalidiert ein bestehendes
  Review-Ergebnis nicht (gleicher frueher Return wie A8).
- **R17-B4 plan_templates.py:495** — `save_user_template` verwirft `acceptance` (und globs/kind/
  stage/review_profile) und meldet `saved`.
- **R17-B5 tools/git.py:504** — `plan_git(op=[…])` bzw. `op={…}`: `GIT_HANDLERS.get(op)`
  wirft TypeError; kein Normalisieren von Whitespace/Case.
- **R17-C2 plan_hooks.py:817** — Banner-Renderpfad schreibt Shared-State:
  `pre_llm_call` → `_build_coordination_banner` → `cleanup_stale_sessions` (loescht
  Sessions/Locks und seit dem Diff Notifications aelter 1 Tag).
- **R17-C3 plan_hooks.py:1366** — `pre_llm_call` ohne aktiven Plan schreibt `sessions.json`
  in jedem Turn (Heartbeat-Guard fehlt im not-current-Zweig); 10 Calls = 10 Writes, 14,2 ms.
- **R17-C4 plan_hooks.py:1693** — `on_session_finalize`: Schritte 1–6 in einem try; ein
  Save-Fehler ueberspringt Lock-Release, Unregister und Hygiene.
- **R17-C5 plan_coverage.py:213** — `measure_coverage` vererbt PYTHONPATH/PYTHONHOME/VIRTUAL_ENV
  (falsche Coverage-Messung im Gateway; `auto._verify_env` nicht angewandt).

## P3 — 17 Stueck nach Risiko

Stage: A9 (v0-Migration ohne .bak), A10 (`stage="false"` String ignoriert — Klasse R16-B1),
D1 (plan_stage `sha1()` ohne usedforsecurity=False an gates.py:358,397, hooks.py:293,
tool.py:367 — Klasse R16-C13).
Tools: B6 (acceptance-Validierung create vs update ungleich), B7 (Task-Split-Fassade deckt
nur _save_plan/_load_plan), B8 (`include_archived="false"` truthy in mini_ops.py:287),
B9 (kaputtes User-Template → AttributeError), B10 (analyze: depends_on-String → Phantom-
Findings je Zeichen), B11 (Schema/Description-Drift D2), B12 (archive_stale meldet archived
auch ohne Archivierung).
Hooks/Coord/MCP: C6 (_drop_session_maps falsche Schluessel), C7 (naiver Timestamp →
TypeError im Prune), C8 (Stale-Lock-Banner nutzt since statt heartbeat), C9
(save/invalidate_review_result umgehen mutate_task), C10 (plan_update ungueltige plan_id →
rohe ValueError), C11 (MCP beantwortet Notifications mit Error-Objekten), C12
(Review-Banner verschluckt Fehler still).

## Fix-Roadmap

1. **Welle 1 (P1, Gate-Integritaet):** A1 (Cache-Key = fingerprint+verify/verify_env),
   A2 (back → review_result loeschen), C1 (expected_sig auch bei expliziter plan_id).
   Je ein Regressionstest: geaenderter verify muss blocken; back+advance ohne neues REVIEW.md
   muss „REVIEW.md fehlt" sein; paralleles Update muss PlanConflictError melden.
2. **Welle 2 (Stage-Bindung/State):** A3/A4, A5, A6, A7, A8+B3 (gemeinsamer Complete-Pfad).
3. **Welle 3 (Tools/Rendering):** B1–B5, C2, C3 (Heartbeat-Guard in den not-current-Zweig),
   C4, C5.
4. **Welle 4 (P3):** D1 zuerst (FIPS, 4 Stellen), dann B6–B12, C6–C12.
   Nach jeder Welle: `env -u PYTHONPATH …/venv/bin/python -m pytest tests -q --no-cov`,
   VERSION/CHANGELOG, Pre-Commit, Tag, Push, Release, Deploy, Findings auf fixed.

## Muster der Runde (Klasse statt Stelle)

- **Cache-/Dedupe-Schluessel zu klein:** A1 (verify fehlt), B2 (Fingerprint migriert nicht),
  A6 (leerer Input → konstanter Hash). Ein „gruenes Gate" muss an den Umfang gebunden sein,
  den es geprueft hat.
- **Fruehe Returns im Complete-Pfad:** A8 und B3 sitzen beide am selben vorzeitigen
  `return` des Stage-Zweigs — dort gehen Retry UND Review-Invalidierung verloren.
- **Zwei Wege fuer dieselbe Sache:** B1 (STATE vs. _get_active_plan), C9 (Direkt-Mutation vs.
  mutate_task), C1 (MCP-Save vs. _save_plan_locked), A3/A4 (gebunden vs. globaler Pointer).
- **Truthiness-/Typklasse (R16):** A10, B8, B6, B10 — immer noch vorhanden; nach dem Fix
  `bool(args.get(`/`is False`-Suche wiederholen.
- **Renderpfad darf nichts schreiben (R16-C3):** C2/C3 — der Banner-Renderpfad ruft weiter
  Cleanup/Heartbeat. Ein Test, der `pre_llm_call` mit schreibgeschuetztem Shared-Dir ausfuehrt,
  faengt beide.

## Verworfen

Scan-Fehlalarme S022 (HERMES_HOME), S023 (Doku-Text in auto.py:170), C009-Muster (best-effort
excepts in MCP/Peer-Review/Coverage) — in R16 bereits als Fehlalarm gefuehrt. Ferner:
plan_id/task_id-Traversal (base.py validiert, Tests decken `../`), State-Locking/Atomik,
Dashboard-Pfadpruefung, .bak-Pruning, TTS-Renderpfad, MCP-Crash bei Fremd-Requests.
Randnotiz: `.coveragerc` listet noch `plan_follow.plan_suggest`, `.plan_decompose`, `.plan_sync`
(geloeschte Module seit 0.8.0) — harmlos, aber tote Konfiguration.
