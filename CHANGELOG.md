# Changelog

## [0.8.34] — 2027-01-01

### Welle C — Aufraeumen (Analyse references/stage-analyse-2027-01.md)

- **C1:** tote Ops `next`/`lesson`/`handoff` entfernt (0/2067 Calls in 12 Tagen) — 12 Ops
  bleiben; Schema, Intent-Hints, Doku und Tests bereinigt; Fehlerhinweise loesen die plan_id
  ueber die Bindung auf (`_error_call_context`, C5).
- **C2:** `plan_admin(op=stage_stats)` — read-only Stage-Aggregat: Gate-Raten je Stufe,
  Top-10-Fail-Reasons, Verify-Dauern (mean/max), Review-Waived-Quote aus den Plaenen,
  offene States (Deckel 20).
- **C3:** `stage(op=cleanup, dry_run=true)` und Orphan-Erkennung (Plan fehlt oder Task nicht
  mehr im Plan -> `orphan=true`, State-Ordner wird entfernt); `pending` erlaubt, `active`
  verweigert weiterhin.
- **C4:** `scripts/release_preflight.sh` (Version, README aktuell, volle Suite) als Verify
  VOR Tag/Push; Releases laufen durchs Stage-Gate (kein pauschales `stage: false`; Doku in
  `skills/references/plan_stage.md`).
- Tests: `tests/test_stage_welle_c.py` (16 Faelle), Anpassungen fuer entfernte Ops
  (intent_hints, tool, p4, skill-Doku).

## [0.8.33] — 2027-01-01

### Welle B — Review-Kette ehrlich (Analyse references/stage-analyse-2027-01.md)

- **B1a:** `plan_complete(skip_review=true)` auf review-pflichtigem Task ohne bestandenen Review
  verlangt `skip_review_reason` (war 1.741x leer); sonst `⛔ Review-Begruendung fehlt`.
- **B1b:** Plan-Ende (letzter offener Task): wenn Tasks `review_waived` sind oder ein
  `review_invalidated` ohne Ersatz besteht, verlangt `plan_complete` `final_review="<Gesamt-Diff-Ergebnis>"`
  und schreibt `plan.final_review {at, by, note}` — sonst `⛔ Gesamt-Review fehlt (Plan-Ende)`.
- **B2:** Stage-Review substanzieller: Grade M verlangt eine Selbstcheck-/Findings-Sektion in
  `REVIEW.md` (`Verdict: pass` allein ist rot; Subagent-Reviews ausgenommen); Grade L verlangt eine
  frische Quelle (`plan_follow review_result` oder `subagent_stop`) — `REVIEW.md` allein reicht nicht.
- `op=review`-Antwort nennt den Nonce-Fallback (REVIEW.md selbst oder op=review wiederholen).
- Schema `plan_complete`: `skip_review_reason` (Pflicht-Hinweis), `final_review` neu.
- Tests: `tests/test_stage_welle_b.py` (7), `test_review_audit.py` auf den neuen Vertrag;
  REVIEW.md-Fixtures der plan_stage-Suite mit Selbstcheck-Zeile.

## [0.8.32] — 2027-01-01

### Welle A — Stage-Alltagsreibung (Analyse references/stage-analyse-2027-01.md)

- **A1 Auto-Advance Grade M:** Gruenes Gate wechselt bei Grade M die Stufe automatisch
  (Default; `.stage.json` `"auto_advance": "SM"`; `"S"` nur S, `"SML"`/`true` alle,
  `""`/`false` aus). `stage(op=gate, advance=true|false)` uebersteuert pro Aufruf;
  Grade L bleibt manuell. (`plan_stage/tool.py`, `plan_stage/gates.py`, Schema-Property `advance`.)
- **A2 Scope-Fail-Payload:** rotes implement-Gate liefert `suggested` = fertiger
  `stage(op=update, files=[bisherige+Offender])`-Aufruf und `next` nennt ihn.
- **A3 Opt-out-Auskunft:** `gate`/`current` auf bewusst stagelose Tasks (`kind` in OFF_KINDS
  oder `stage=false`) antworten `ok:true, opted_out:true, status:"no_stage"` statt
  „Kein Stage-State“ — Code-Task ohne State bleibt Fehler.
- **A4 Fehlertexte:** `back`/`abort` ohne `reason` nennen ein Beispiel; `restart` auf aktivem
  Task nennt die zulaessigen Wege; `start` auf bestehendem State nennt `status`/`abort`/`restart`.
- **A5 Kompakt-Vertraege:** `op=status` Default neueste 25 States (`count`/`shown`/`truncated`,
  `verbose=true` alle); `op=review` Default `prompt`-Pfad + `nonce` + `delegate_args`,
  `verbose=true` liefert den `delegate_block` (Diff-Volltext).
- Tests: `tests/test_stage_welle_a.py` (27 Faelle), plan_stage-Suite an den neuen
  M-Auto-Vertrag angepasst (`advance=False` wo der manuelle Pfad gemeint ist).

## [0.8.31] — 2027-01-01

### Bug-Hunt R19 Welle 4 — Dashboard/Report (B2-B9) + Intent-Hints (C5)

- **R19-B2 (`dashboard/app.js`):** parallel_groups-`tasks` nicht-Array -> `[]`
  (`ids.map` crasht nicht mehr bei `{"id":..}`).
- **R19-B3 (`plugin_api.py`):** Archiv-Scan nur noch ueber das Archiv-Verzeichnis
  (`only_archived`); `_build_summary` liefert `task_stages`, Overview nutzt sie statt
  `_stage_info` doppelt zu rufen.
- **R19-B4:** `_compute_stats` zaehlt `blocked` als offen (completion_rate nicht mehr
  100 % bei offenem blocked-Task).
- **R19-B5:** Suche prueft zusaetzlich alle Task-Namen (`task_names` im Summary).
- **R19-B6 (`app.js`):** Fortschritts-Label nutzt `completed + aborted` (konsistent mit %).
- **R19-B7:** `review_open` ignoriert `aborted` Tasks.
- **R19-B8 (`scripts/adoption_report.py`):** `[Duplicate tool output …]`-Platzhalter
  uebersprungen; Bridge-Wrapper-Zeilen (`calls=[{… 'arguments': {'op': …}}]`) werden
  geparst (op + `ok: False` zaehlt als Fehler).
- **R19-B9:** `_session_alive` filtert Sessions aelter 7 Tage oder mit totem `pid`.
- **R19-C5 (`plan_hooks.py`):** `_plan_intent_hint` ueberspringt `_NUDGE_SKIP_PLATFORMS`
  (cron/webhook/headless/kanban/api/api_server).
- Tests: `tests/test_bughunt_r19_welle4.py` (9 Tests); Dashboard-Bestandstests an neue
  Semantik angepasst; Jahres-abhaengige Plan-ID-Asserts in `test_plan_follow.py` entkoppelt.
  Findings 8689135d/d4a722a9/c95b6561/485d111a/3cca8b86/c2df9b61/9c2942e1/aa24c658/aa129ab6
  in Session 6ee51d98-9cb auf fixed.

## [0.8.30] — 2026-12-31

### Bug-Hunt R19 Welle 3 — Policy-P3 (A2/A6/A8/A9/A10/A11/A12/A13)

- **R19-A2/A6/A13:** fd-/Clobber-Redirects (`1>`, `2>`, `&>`, `>|`, `1>>`) sind Schreibziele;
  /tmp-Exemption prueft nur echte Ziele (kein FP durch /etc-Lesen, relative Ziele blocken);
  `dd of=/dev/null` frei; Shell-Flags wie `-lc` werden als `-c` gewertet; git
  apply/restore/checkout/reset --hard/clean/rm/mv/switch, find -delete/-exec, xargs, env/sudo,
  bash -c, python -c und `ln -s` blocken ohne aktiven Plan.
- **R19-A8:** Stage-Terminal-Guard strukturell (nur Pfadargumente, die expandiert im
  Stage-Store liegen und `.json` enden; `${HOME}` funktioniert) — Textnemungen loesen keinen
  Ersatz mehr aus.
- **R19-A9:** Schreibzugriffe auf Plan-Store-JSON (write_file/patch/V4A/flat code_*-Tools/
  terminal) werden IMMER blockiert (auch mit aktivem Plan) mit Hinweis auf plan-Tools.
- **R19-A10:** `search_files` auf `plans/templates` bleibt frei (wie classify_path).
- **R19-A11:** execute_code mit hermes_tools-Schreibaufruf und skill_manage-Schreibops
  blocken ohne aktiven Plan; rein lesende Aufrufe und exempt-Pfade frei.
- **R19-A12:** `_bool_setting` behandelt numerische Config-Werte (0 -> False, 1 -> True).
- Tests: `tests/test_bughunt_r19_welle3.py` (44 Tests); Findings 0fdaec6f/0dda4c3e/5574f7e5/
  0036c017/86ed895e/3837101e/c12bd56f/5b81b000 in Session 6ee51d98-9cb auf fixed.

## [0.8.29] — 2026-12-31

### Coverage-Fix zu 0.8.28 (R19 Welle 2)

- 0.8.28 verfehlte das Coverage-Gate (92.91 % < 93 %), weil der neue Shell-Parser in
  `policy.py` (Wrapper, git-Schreibops, find -delete/-exec, xargs, sed -e, tee, dd, python -c,
  V4A-Pfade) nur teilweise getestet war. `tests/test_bughunt_r19_welle2.py` deckt diese
  Branches jetzt ab (30 zusaetzliche Faelle, inkl. Negativfaelle); Gesamt-Coverage 93.13 %.
  0.8.28 ist funktional identisch, 0.8.29 ersetzt das Release.

## [0.8.28] — 2026-12-31

### Bug-Hunt R19 Welle 2 — Edit-Guard wirksam (A1/A7/A3/A5/A4)

- **R19-A1 (`policy.py` Terminal-Guard):** Kommandos werden mit shlex tokenisiert
  (Quotes liefern echte Ziele), Kontrolloperatoren/Redirects getrennt, Heredoc-Delimiter
  uebersprungen, stdlib-/fd-Praefixe erkannt. `echo > "src/x.py"`, `cp /tmp/x "pfad"`,
  `bash -c '… > x'`, `python3 -c "open('x','w')…"` blocken jetzt ohne Plan; Schreibbefehle
  werden an ihren echten Zielen geprueft (`/tmp` bleibt frei, relative Ziele blocken).
  Zusaetzlich erkannt: `git apply/checkout/restore/reset --hard/clean -f/rm/mv/switch`,
  `find -delete/-exec`, `xargs <writer>`, Wrapper (env/sudo/nohup/…).
- **R19-A7:** `_terminal_is_plan_read` prueft Kommandostruktur (Lese-Programm + Pfadargument
  im Plan-Store, `.json`) statt Substring — `git commit -m "...s plans_index.json ..."` wird
  nicht mehr durch `plan_list` ersetzt.
- **R19-A3:** Edit-Guard deckt die Flat-Mode-`code_*`-Schreibwerkzeuge (code_replace_body,
  code_rename, code_refactor, code_batch_refactor, code_move, code_safe_delete,
  code_insert_before/after, code_migration, code_format); `dry_run` truthy = Vorschau frei,
  falsy/0 = Schreiben blockt ohne aktiven Plan.
- **R19-A5:** V4A-Patch (`patch mode="patch"`, `args["patch"]`) wird geparst
  (`*** Add/Update/Delete File`, `*** Move to`): Edit-Guard, Markdown-Plan-Heuristik
  (`+`-Praefixe werden entfernt) und Stage-State-Guard sehen die Ziele; nur-`/tmp` bleibt frei.
- **R19-A4:** `_active_plan_exists` verlangt einen offenen Plan mit offenem Task;
  `completed`/`aborted`/`archived` zaehlt nicht mehr (Edit-Guard bleibt nach `plan_complete`
  in-process aktiv).
- Tests: `tests/test_bughunt_r19_welle2.py` (36 Tests); Findings 41f775ac/f1201fdd/94e2cc59/
  9e462921/6ec1b1b4 in Session 6ee51d98-9cb auf fixed.

## [0.8.27] — 2026-12-31

### Bug-Hunt R19 Welle 1 — Stage-Sync-Integritaet + Guard-Hooks (C2/C1/C3/B1/C4)

- **R19-C2 (`plan_stage.state._invalidate_gates_from_verify`, `apply_update` by="sync"):**
  ein geaendertes `task.verify` verwirft jetzt ALLE Gates ab Stufe `verify` (verify, review,
  release) und setzt eine spaetere Stufe auf `verify` zurueck. Vorher blieben review/release
  gruen und `stage(op=advance)` setzte `done` ohne gueltiges verify-Gate.
- **R19-C1:** `stale`/`stale_reason` werden beim Sync nur noch fuer die Stufe `verify`
  zurueckgesetzt; Datei-Staleness spaeterer Stufen bleibt erhalten (sonst advance(done)
  trotz geaenderter Dateien).
- **R19-C3:** leeres/entferntes `task.verify` wird per Sync geleert und invalidiert; `stage
  op=restart` unterscheidet `_plan_verify_for` None (Plan/Task nicht lesbar -> Fallback
  State) von "" (Task ohne verify -> uebernehmen).
- **R19-B1 (`dashboard/app.js`):** PlanDetail holt die Detail-URL ohne `?scope=archived`
  (Klick auf aktive Plaene aus Overview-Panels bei Listenfilter „Archiviert“ -> 404).
- **R19-C4 (`plan_hooks.on_pre_llm_call`):** Intent-Hint (truthy) und Stage-Banner werden
  kombiniert; das `[STAGE i/n]`-Banner manueller States verschwindet nicht mehr.
- Tests: `tests/test_bughunt_r19_welle1.py` (10 Tests); Findings f3b07fd0/3aaf6045/63cc2cb2/
  b8b0d2a4/b44a758b in Session 6ee51d98-9cb auf fixed.

## [0.8.26] — 2026-12-31

### Fix: Stage-State folgt geaendertem verify aus plan_update

- **`plan_stage.state.apply_update` (`by="sync"`):** uebernimmt eine geaenderte
  `task.verify` jetzt sofort in den Stage-State (vorher `verify (nur setzen wenn leer)`
  — das verify-Gate fuhr bis plan_complete den alten Befehl). Dabei wird ein altes
  `verify`-Gate entfernt und `stale`/`stale_reason`/`gate_fingerprint` zurueckgesetzt;
  History `by=sync`, applied `verify aktualisiert`. `stage op=update` (`by="update"`)
  bleibt monoton (nur setzen wenn leer).
- **`stage op=restart`:** nimmt den aktuellen Plan-Befehl (`_plan_verify_for`) statt des
  archivierten State-Werts; explizites `verify`-Argument gewinnt weiter.
- Tests: neu `tests/test_stage_verify_sync.py` (4 Tests); Bestandstests
  `test_plan_stage_update`, `test_bughunt_r18_welle1`, `test_plan_stage_autoinit` an den
  neuen Sync-Vertrag angepasst.

## [0.8.25] — 2026-12-30

### Dashboard-Tab "Pläne" (read-only)

- **Dashboard-Plugin komplett neu** (`dashboard/manifest.json` im aktuellen Schema: name
  `agentiker-plan-follow`, tab `/plans`, entry `app.js`, api `plugin_api.py`, Version = VERSION);
  altes `dashboard/dist/index.js` (Alt-SDK `registerTab`, von plugin-deploy ausgeschlossen) entfernt.
- **Frontend `dashboard/app.js`:** KPI-Karten (offen/umgesetzt/archiviert/Tasks/überfällig/stale),
  Segmente Offen/Umgesetzt/Archiviert/Alle, Suche, Sortierung, Liste mit Fortschritt/Badges,
  Plan-Detail (Tasks mit Stage/Gates/Review/due/verify/depends_on/acceptance, Parallel-Gruppen,
  Roadmap), Panels Fällig/Überfällig, Läuft gerade (Sessions+Locks), Stage-Brennpunkte,
  Roadmaps, Auto-Refresh 30s, Deep-Link `?plan=<id>`.
- **Backend `dashboard/plugin_api.py`:** Router ohne Prefix (Mount `/api/plugins/agentiker-plan-follow`),
  neue Routen `/overview` und Scope/Suche/Sort/Pagination auf `/plans`; `/plans/{id}` mit
  Archiv-Fallback und Detailfeldern; Klassifikation offen/umgesetzt/archiviert (Altpläne ohne
  `completed_at` zählen als umgesetzt), mtime/size-Cache, Sessions/Locks/Roadmaps, fehlertolerant.
- Tests: `tests/test_dashboard_api.py`, `tests/test_dashboard_manifest.py`.

## [0.8.24] — 2026-12-30

### Edit-Guard: kein Editieren ohne aktiven Plan

- **Policy-Middleware erweitert** (`policy.py`, Schalter `edit_guard` default true,
  Env `PLAN_FOLLOW_EDIT_GUARD=0`): ohne aktiven plan_follow-Plan blockiert die Middleware
  `write_file`/`patch`/`code_edit` und liefert einen Blocktext mit direktem
  `plan_create(...)`-Aufruf. `code_edit` zaehlt nur bei `dry_run=false` und `op != help`
  als Edit (Vorschau bleibt frei; delete/move/format/refactor usw. zaehlen als Edit).
- **Terminal-Schreib-Guard:** `sed -i`, `perl -i`, `tee`, `truncate`, `rm`, `mv`, `cp`,
  `touch`, `dd`, `install`, `patch`, `chmod` und `>`/`>>`-Redirects ohne aktiven Plan
  blockiert (Lesebefehle, git, systemctl, pytest, /dev/null und Temp-Ziele bleiben frei).
- Temp/Scratch-Ausnahme: TMPDIR, /tmp, /var/tmp, ~/.hermes/cache/scratch.
- `edit_guard` in `plugin.yaml` config_schema + SKILL-Doku.
- Tests: 2 neue Testdateien (Edit-Guard, Terminal-Edit-Guard).

## [0.8.23] — 2026-12-30

### Tool-Adoption erzwingen (nach code_intel-Vorbild) + Stage-Ops

- **System-Prompt-Sektion `plan-follow`:** Trigger-Tabelle (27 Tools, 15 stage-Ops, Bridge-Form)
  via `ctx.register_system_prompt_section`; Schalter `prompt_section` (Env `PLAN_FOLLOW_PROMPT_SECTION=0`).
- **Intent-Hints im pre_llm_call:** plan_follow-Muster (Frist, Status, Suche, Review, Admin, Roadmap,
  ...) + 9 stage-Op-Muster (lesson/handoff/next/brief/status/cleanup/review/restart/back; mehrdeutige
  nur mit Stage-Kontext), kopierfertig in Bridge- oder direkter Form; Env `PLAN_FOLLOW_INTENT_HINTS=0`.
- **Description-Trigger:** "Use when ..."-Praefix fuer die 23 deferred Tools und STAGE_SCHEMA;
  plan_update-Beschreibung auf Payload-Budget gekuerzt.
- **Policy-Middleware `tool_execution`** (`policy.py`, `provides_middleware`): Plan-Store-Guard
  (read_file/search_files/terminal auf ~/.hermes/plans/*.json -> plan_admin(stats)/plan_list/
  plan_search), Markdown-Plan-Guard (write_file/patch ohne aktiven Plan -> Block + plan_create-Payload),
  Stage-Store-Guard (state.json -> stage(op=current|status), Schreiben blockiert); Schalter
  `policy_enforce`, Env `PLAN_FOLLOW_POLICY=0`.
- **Stage-Fehlertexte:** konkreter Korrektur-Aufruf bei Kein State/stale/restart/State existiert/
  reason fehlt/update leer; rote Gates nennen stage(op=back, ...).
- **Logger:** tool-calls.log erfasst zusaetzlich stage/read_file/write_file/search_files/execute_code/tool_call.
- **Adoption:** `scripts/adoption_report.py` (state.db, read-only) + `references/adoption-plan-follow-2026-12.md`.
- Tests: 10 neue Testdateien (Prompt-Sektion, Intent-Hints, Description-Trigger, Policy Plan/Markdown/Stage,
  Stage-Fehler, Stage-Intent, Tool-Log, Adoptions-Report).

## [0.8.22] — 2026-12-29

### Bug-Hunt Runde 18, Welle 4 — P3 (8 Befunde, R18 damit komplett)

- **R18-C1 Templates:** `expand_template` substituiert `{{param}}` jetzt auch in
  `globs` und `kind` (vorher blieb `src/{{mod}}/**` stehen).
- **R18-C2 User-YAML:** `_load_user_templates` ueberspringt Templates mit Nicht-Objekten
  in `tasks` (Warnung) statt `AttributeError` in `plan_create`; `expand_template` prueft
  die Aufgabenliste zusaetzlich.
- **R18-C3 `save_user_template`:** `stage: "false"` (String) wird ausgewertet und als
  `false` persistiert — die Stage-Opt-out-Absicht ging ueber Templates verloren.
- **R18-C4 `depends_on` int/True:** `create_plan` lehnt ungueltige Typen mit `ValueError`
  ab (wie `acceptance`), Zyklus-Check und `analyze_plan_consistency` normalisieren
  robust (str→Liste, Liste/Tupel, sonst leer bzw. orphan-Meldung) statt `TypeError`.
- **R18-C5 `plan_simulate`:** `depends_on` als String wird als eine Abhaengigkeit
  gezaehlt (vorher zeichenweise → Critical Path zu klein).
- **R18-C6 `_safe_plan_id`:** `isinstance(str)`-Guard — int/list/dict liefern `False`
  statt `TypeError`/`AttributeError` aus `plan_create`.
- **R18-C7 `plan_admin` stats/analyze:** aktiver Plan wird read-only aufgeloest
  (`_get_active_plan(recover=False)` → Session-Register → `plans_index.active_plan_id`);
  kein `set_active_plan`/keine Disk-Adoption mehr, `read_only: True` stimmt.
- **R18-C8 Template-Name:** Nicht-String-Namen (`list`/`dict`/`int`) crashen
  `plan_template`/`plan_admin(op=template)` nicht mehr (defensive str-Coercion).
- Tests `tests/test_bughunt_r18_welle4.py` (9); volle Suite 2798 gruen.

## [0.8.21] — 2026-12-29

### Bug-Hunt Runde 18, Welle 3 — P3 (8 Befunde)

- **R18-A6 `ensure_stage_state`-Reparatur:** sichert v0-Altdateien vor dem Reparatur-Write
  als `.bak.v<N>`; Backup-Fehler → Reparatur wird nicht geschrieben (R17-A9-Luecke im
  Repair-Pfad).
- **R18-A7 `mutate_state_file`:** Backup-Fehler bei der Migration wirft `StageError`
  („Mutation abgebrochen, Altdatei unveraendert") statt still den unmutierten State zu
  liefern (task_create/task_update melden das als Warnung).
- **R18-A8 `tree_fingerprint` ohne Repo:** unabhaengig vom Prozess-CWD — nur absolute
  Pfade tragen Inhalt bei, relative nur ihren Namen (vorher: anderer cwd → anderer
  Fingerprint, cached verify pass weg/stale).
- **R18-A9 `on_session_finalize`:** `_commit_tts_state()` VOR `_drop_session_maps` —
  Watermarks werden persistiert, die naechste Session zeigt dieselben TTS-Events nicht
  erneut.
- **R18-B5 `_drop_session_maps`:** raeumt `_tts_pending_emitted`-Keys mit Suffix
  `:<session_id>` auf.
- **R18-B6 MCP HTTP:** JSON-RPC-Notifications (ohne `id`) → 202 Accepted ohne Body
  (vorher 200 mit Body `null`).
- **R18-B7 MCP JSON-RPC-Batch:** Array-Batches werden elementweise dispatcht,
  Notification-Antworten gefiltert; leerer Batch / Nicht-Objekt → -32600 (vorher
  AttributeError → 500).
- **R18-B8 Notification-Pruning:** `_prune_notifications_locked` tolerant gegen
  Nicht-Dict/str-Eintraege (entfernt + zaehlt statt AttributeError; TTL-Pruning laeuft
  wieder).
- Tests `tests/test_bughunt_r18_welle3.py` (10); volle Suite 2789 gruen.

## [0.8.20] — 2026-12-29

### Bug-Hunt Runde 18, Welle 2 — P2 (5 Befunde)

- **R18-A5 `stage op=back`:** `invalidate_review_result_for` ist jetzt gekapselt —
  ein Fehler nach dem Committen des Backs meldete vorher `ok:false` (Retry = zweiter
  Back). Antwort bleibt `ok:true` mit `review_invalidation_error`.
- **R18-B1 Hook-Housekeeping:** `_coordination_cleanup_due` zaehlt nur noch Locks oder
  eine aufloesbare, beendete `plan_id` (`_plan_done_by_id`); aufloesbare beendete Plaene
  werden im not-current-Zweig auch bei Reload geleert. Eine nicht aufloesbare `plan_id`
  bleibt Besitz-Marker (R15-A2) und loest keinen Write je Turn mehr aus (vorher 4/4 Turns).
- **R18-B2 Session-Bindung:** Housekeeping nimmt `plan_id`/`goal` aus dem Session-Task
  (`current`); im not-current-Zweig nur, wenn der Session-Eintrag den Plan schon traegt.
  Fremde Plaene aus dem Prozess-Slot landen nicht mehr im Eintrag (falscher Banner).
- **R18-B3 MCP `set_plan_status`:** Statuswechsel in einem fremden Plan (`plan_id`)
  lassen `STATE.active_plan` und den `plans_index`-Anker stehen (Update, kein `plan_select`).
- **R18-B4 `on_session_finalize`:** TTS-Maps und `_last_session_end` nur fuer den Plan der
  Session (aus `coord_state`), nicht fuer den Slot-Plan einer anderen Session; lokale
  `coord_state`-Importe in der Funktion entfernt (UnboundLocal-Risiko).
- Tests `tests/test_bughunt_r18_welle2.py` (9); volle Suite 2779 gruen.

## [0.8.19] — 2026-12-29

### Bug-Hunt Runde 18, Welle 1 — P1/P2 (4 Befunde)

- **R18-A1 `plan_for_write`:** fragt zuerst das Session-Register (`recall_plan`,
  Besitz-Check + `_load_plan`) und erst danach den Disk-Scan — im Frischprozess
  (MCP, One-Shot-CLI) landete `save_review_result`/`invalidate_review_result`
  sonst im fremden oder neuesten Plan bzw. scheiterte.
- **R18-A2 verify-Drift:** `plan_complete` richtet einen Stage-State mit
  abweichendem `verify` auf `task.verify` aus, verwirft das alte verify-Gate und
  faehrt den NEUEN Befehl. Vorher Sackgasse: „Stage-Gate offen“ und
  `stage(op=gate)` fuhr ewig den ALTEN Befehl (Folge von R17-A1). `apply_update`
  bleibt monoton (bestehende Sync-Tests).
- **R18-A3 `validate_state` Typ-Guard:** unhashbare `grade`/`status`-Werte bzw.
  Nicht-String `stage` → `StageError` statt roher `TypeError`;
  `_bound_active`/`load_active`/`stage_tool`-Bindungspfad liefern JSON-Fehler
  statt Traceback; `read_state_file` faengt `UnicodeDecodeError`.
- **R18-A4 `stage op=back`:** entwertet das plan_follow-`review_result` nach
  jedem Back, sobald der Task eines hat — auch bei Ziel `review` (Grade L) und
  bei Grade S ohne review-Stufe.
- Tests `tests/test_bughunt_r18_welle1.py` (12); volle Suite 2770 gruen.

## [0.8.18] — 2026-12-25

### Bug-Hunt Runde 17, Welle 4 — restliche P3 (17 Befunde)

- **R17-A9 `mutate_state_file`:** migriert v0-States jetzt über `_persist_migrated`
  mit Backup `.bak.v<N>` (vorher überschrieben ohne Sicherung; bei Backup-Fehler
  Mutation übersprungen).
- **R17-A10 `plan_create`:** `stage: "false"` (String) ist Opt-out via `_as_bool`.
- **R17-B6 `plan_create`:** ungültiges `acceptance` (z. B. int) → ValueError wie in
  `plan_update` (vorher still verworfen).
- **R17-B7 Monkeypatch-Fassade:** die 3 direkten Lazy-Brücken (`_advance_parallel_group`,
  `_record_verify_evidence`, `_after_task_mutation`) laufen über `tools.task`.
- **R17-B8 `plan_search`:** `include_archived` über `_as_bool` („false“ ist false).
- **R17-B9 User-Templates:** `tasks` keine Liste → Template übersprungen + Warnung,
  `expand_template` mit Guard (kein AttributeError in `insert(0)`).
- **R17-B10 `depends_on` als String:** create normalisiert, Cycle-Guard und
  Peer-Review-Normaligung behandeln String als 1 Abhängigkeit; analyze wrappt.
- **R17-B11 `plan_admin(op=stats)`-Doku** nennt Verify-Auswertung (runs, failed,
  failure_rate_pct, tasks_with_evidence).
- **R17-B12 `archive_stale`:** non-dry ohne Kandidaten → `nothing_to_archive`,
  Fehler → `partial`/`error` (nicht fälschlich `archived`).
- **R17-C6 `_drop_session_maps(session_id, plan_id)`:** räumt alle Keyformate
  (Epilogue-Suffix, TTS-Maps per plan_id, Legacy-Prefix); Aufrufer übergibt plan_id.
- **R17-C7 Notif-TTL-Pruning:** naive Timestamps → UTC normalisiert, Vergleich im try.
- **R17-C8 Stale-Lock-Banner:** nutzt `heartbeat` vor `since`.
- **R17-C9 `save/invalidate_review_result`:** laufen über `mutate_task`
  (updated_at, Stage-Sync).
- **R17-C10 `plan_update` mit ungültiger plan_id:** `_safe_plan_id`-Guard → None
  statt ValueError aus dem Handler.
- **R17-C11 MCP:** JSON-RPC-Notifications (kein id) bekommen auch auf Fehlerpfaden
  keine Antwort (`_error_response`).
- **R17-C12 Review-Banner:** Fehler werden geloggt und als Hinweiszeile gezeigt
  (`tests/test_hooks.py::test_review_exception_handled` angepasst).
- **R17-D1:** `sha1(..., usedforsecurity=False)` an allen 4 Stellen in plan_stage.
- Tests `tests/test_bughunt_r17_welle4.py` (17); volle Suite 2758 grün.

## [0.8.17] — 2026-12-24

### Bug-Hunt Runde 17, Welle 3 — Tools/Rendering/Coverage

- **R17-B1 `plan_admin(op=stats/analyze)`:** faellt ohne `plan_id` bei leerem
  `STATE.active_plan_id` (Frischprozess) auf `_get_active_plan()` zurueck.
- **R17-B2 Review-Scope-Altformat:** `_scope_fingerprint(task, legacy=True)` +
  `_scope_matches` — Fingerprints ohne `globs`-Schluessel (vor 0.6.3) gelten
  weiter, solange der Task keine globs hat; `is_review_passed`,
  `get_task_review_state` und `_apply_task_changes` nutzen den Helper.
- **R17-B4 `save_user_template`:** Whitelist um `acceptance`, `globs`, `kind`,
  `review_profile`, `stage` erweitert (vorher still verworfen).
- **R17-B5 `plan_git(op=...)`:** `op` wird `str/strip/lower` normalisiert —
  Listen/Dicts landen in der Fehlerbox statt TypeError.
- **R17-C2 Banner-Renderpfad read-only:** Stale-Cleanup aus
  `_build_coordination_banner` entfernt und in `_do_coordination_housekeeping`
  verlagert.
- **R17-C3 `pre_llm_call` ohne Plan:** Housekeeping nur bei faelligem Heartbeat
  ODER `_coordination_cleanup_due` (Session haelt Locks oder plan_id) — kein
  `sessions.json`-Write pro Turn im Leerlauf.
- **R17-C4 `on_session_finalize`:** Plan-Save in eigenem try/except; ein
  Save-Fehler bricht Lock-Freigabe/Unregister/Hygiene nicht mehr ab.
- **R17-C5 `plan_coverage`:** `env=_verify_env()` an alle subprocess-Aufrufe
  (cov_check, Coverage-Lauf, mutmut) — PYTHONPATH/VIRTUAL_ENV lecken nicht.
- Tests `tests/test_bughunt_r17_welle3.py` (8); volle Suite 2741 gruen.

## [0.8.16] — 2026-12-24

### Bug-Hunt Runde 17, Welle 2 — Stage-Sicherheit + Zyklus

- **R17-A3/A4 Session-Bindungs-Guards (`stage_tool`):** eine an einen erledigten/
  abgebrochenen Task gebundene Session faellt nicht mehr auf den globalen
  `active.json`-Pointer zurueck (Fehler „nicht mehr aktiv", op=status bleibt
  erlaubt); ein explizit anderes `plan_id` wird nicht mit der gebundenen
  `task_id` kombiniert (Fehler „an Plan X gebunden").
- **R17-A5 `read_stage_state` validiert:** `validate_state` im Lesepfad —
  ein manipuliertes dict mit `status: done` umgeht die Stage-Blockade in
  `plan_complete` nicht mehr (StageBridgeError).
- **R17-A6 `tree_fingerprint` ohne Repo:** hasht die deklarierten `files`
  (vorher konstant `sha1("")`, stale-Erkennung tot). Repo-lose Alt-States
  werden dadurch einmal stale — gewollt.
- **R17-A7 `stage op=start` TOCTOU + restart-Lock:** `save_state(expect_absent=True)`
  prueft die Existenz unter dem Task-Lock; `_op_restart` archiviert und startet
  unter `_locked` (reentrant).
- **R17-A8/B3 Stage-Verify: `auto_retry` + Review-Invalidierung:** frueher
  Fehler-Return entfernt; Retry-Schleife auch fuer das Stage-Gate; bei rotem
  Gate werden Evidenz geschrieben und `review_result` entwertet
  (`review_invalidated.reason="verify_failed"`).
- `docs/STAGE_BRIDGE.md` Zeilenangabe 316 -> 322.
- Tests `tests/test_bughunt_r17_welle2.py` (7); volle Suite 2733 gruen.

## [0.8.15] — 2026-12-24

### Bug-Hunt Runde 17, Welle 1 — die drei P1 (Gate-/Datenintegritaet)

- **R17-A1 Verify-Dedupe an den Befehl gebunden:** `cached_verify_pass`
  verlangt `evidence.cmd` == `state.verify` (Eintrag ohne cmd gilt nicht als
  Cache); `_stage_verify_for_complete` nimmt `plan_verify` (task.verify aus
  dem Plan) und gibt `None` zurueck, wenn er vom Stage-State abweicht — ein
  per `plan_update` geaenderter verify-Befehl laeuft dann neu, statt den
  alten gruenen Gate-Lauf zu erben. Bewusste Verhaltensaenderung:
  Bestandstests mit Gate-Eintraegen ohne `cmd` setzen `evidence.cmd`;
  `_stage_verify_for_complete`-Stubs akzeptieren `**kwargs`.
- **R17-A2 `stage op=back` entwertet das plan_follow-review_result:**
  neue Funktion `tools/review.py::invalidate_review_result_for(plan_id,
  task_id, reason)` (Signatur vor dem Laden, `expected_sig`, STATE-Restore);
  `_op_back` ruft sie, wenn `review` wieder vor dem Task liegt, und meldet
  `review_result_invalidated`; `review_invalidated.reason = "stage_back"`.
- **R17-C1 MCP `set_plan_status` konfliktgeschuetzt:** expliziter `plan_id`
  liest die Platten-Signatur VOR dem Laden und reicht `expected_sig` an
  `_save_plan` (aborted und weitere Status) — fremde Parallel-Updates
  loesen PlanConflictError aus (`success: false`) statt Lost Update.
  Bestandstests `test_mcp_server` auf `expected_sig=None` mitgezogen.
- Regressionstests: `tests/test_bughunt_r17_welle1.py` (7 Tests, inkl.
  Mutantenprobe fuer C1); volle Suite 2729 Tests gruen.

## [0.8.14] — 2026-12-23

### Welle D: Metriken + Evidenz

- **D1 `plan_admin(op=stats)`:** read-only Kennzahlen aus dem Plan-Dict
  (nie Save, Bytes/mtime unveraendert): `tasks_total`, `tasks_by_status`,
  `open_tasks`; `cycle_time {samples, avg_seconds, median_seconds,
  min_seconds, max_seconds, excluded_missing, excluded_invalid}` (nur
  `completed` mit beiden Stempeln und Delta >= 0); `review {required,
  with_result, pending, coverage_pct, waived, waived_pct, invalidated,
  invalidated_pct}`; `overdue_due` (offene Tasks, due UTC < heute);
  Missing-Policy `missing {created_at, completed_at, cycle}` — Tasks ohne
  gueltige Stempel (Alt-Tasks) werden ausgeschlossen und gezaehlt.
- **D2 Verify-Evidenz:** `auto_verify_task` misst `duration_ms`;
  `plan_complete(auto_verify)` schreibt per `mutate_task` (Lock/Konflikt)
  `verify_last {ts, exit, duration_ms}` und `verify_history` (max 3) an den
  Task — auch beim roten Pfad und Stage-Gate-Failed; skipped schreibt keine
  Evidenz. `plan_status` zeigt `verify_last`/`verify_history`;
  `plan_admin(op=stats)` ergaenzt `verify {runs, failed, failure_rate_pct,
  tasks_with_evidence}` (exit != 0 = failed).
- **D3 Akzeptanz-Checkliste:** optionales Task-Feld `acceptance` (Liste von
  Strings) in `plan_create`/`plan_update` (String->Liste, Typvalidierung,
  supported_keys); Templates feature/bugfix setzen Kriterien je Task
  (builtin + YAML, expand_template substituiert); `plan_admin(op=analyze)`
  meldet `missing_acceptance` (warning) fuer Tasks mit kind feature/bugfix
  ohne nicht-leere acceptance-Liste + `summary.missing_acceptance`.
  Schema-Budgets gehalten (plan_create < 1850, plan_update <= 1500 Zeichen).
- README regeneriert; volle Suite ~2.7k Tests, Coverage ~93,8 %.

## [0.8.13] — 2026-12-23

### Welle C: Qualitaet + Doku

- **C1 Coverage-Core + Modul-Tests:** neue Testdateien fuer `plugin_api.py`,
  `peer_review_profile.py`, `tools/session_register.py`, `tools/base.py`,
  `__init__.py`, `plan_stage/gates.py`, `plan_stage/hooks.py` (+90 Tests).
  Verbindliche Coverage-Schwelle in `.coveragerc` `[report] fail_under = 93`
  (wirksam fuer lokale Laeufe und `scripts/pre-commit-hook`; der redundante
  `[tool.coverage.report]`-Block in `pyproject.toml` ist entfernt, weil
  coverage.py bei vorhandener `.coveragerc` nur diese liest). Volle Suite:
  ~2.695 Tests, Coverage 93,8 % (TOTAL 10660/654).
- **C3 Register-Nebenwirkungen entfernt:** Steering-Hint fuer `plan_create`
  steht direkt in `tools/descriptions.py` (`TOOL_DESCRIPTIONS["plan_create"]`);
  `_inject_steering_hints` + Laufzeit-Patch des globalen Registry-Schemas
  sind geloescht. `ensure_peer_review_profile` fasst ein existierendes
  `peer-reviewer`-Profil nicht mehr an (kein Backfill, kein Installer,
  `model_filled=False`, Modell/Provider nur lesend); angelegt wird nur ein
  fehlendes Profil.
- **C4 `tools/task.py` gesplittet:** Logik in `tools/task_create.py`,
  `tools/task_complete.py`, `tools/task_update.py`; `tools/task.py` ist reine
  Re-Export-Fassade (alle bisherigen Namen inkl. privater Helfer und
  Monkeypatch-Bruecken fuer `_save_plan`/`_load_plan`/`set_active_plan`
  erhalten). Zyklen ueber Lazy-Wrapper geloest; Verhalten unveraendert.
- **plan_create-Beschreibung gekuerzt** (Schema-Budget < 1850 Zeichen bleibt
  eingehalten), README regeneriert.

## [0.8.12] — 2026-12-23

### Welle B: Tool-Surface + Audit

- **B1 `plan_verify` entfernt (28 → 27 Tools):** 0 Calls in 6 Wochen; die
  Drift-Pruefung laeuft seit 0.8.x in `plan_complete` (Git-Diff gegen Task-Scope).
  Entfernt aus `PLAN_TOOLS`, `tools/schemas.py`, `tools/descriptions.py`,
  `plan_tools.py` (Re-Export/`__all__`), `scripts/generate_readme.py`,
  `plugin.yaml` (`provides_tools` + Beschreibung) und `skills/SKILL.md`; README
  regeneriert. Der interne Helper `tools/auto.py::plan_verify_tool` bleibt fuer
  Tests/Rueckwaertskompatibilitaet importierbar. 27 Tools = 26 `plan_*` + `stage`.
- **B2 `plan_admin(op=analyze)`:** read-only Konsistenzbericht fuer einen Plan
  (`plan_id` optional, Default aktiver Plan). Findings: `missing_verify`
  (warning, offener Task ohne verify/files/globs), `orphan_depends_on` (error),
  `review_pending` (warning), `review_waived` (info), `review_invalidated`
  (warning), `stale_open_task` (created_at aelter `older_than_days`),
  `overdue_due` (UTC-Datum), `duplicate_name` (case-insensitiv). Severity-
  Sortierung, Cap 50 (`max_findings`, hart gekappt), `truncated`, `counts`
  {severity,type}, `summary` {tasks,open_tasks,review_pending,waived,invalidated}.
  Schreibt nie (weder Plan-Datei noch Index/.bak).
- **B3 Stale-Hygiene:** `plan_list(filter=open)` liefert `stale_count` und bei
  Bedarf `stale_hint` („X offene Plaene aelter als 14 Tage ohne Aktivitaet",
  mtime-basiert, limit-unabhaengig). `archive_stale` schont Plaene mit
  `in_progress`-Tasks nur, solange die mtime juenger als 7 Tage ist
  (`in_progress_grace_days`), zaehlt uebersprungene in `skipped_in_progress` und
  akzeptiert `force=true` (Tool-Wrapper parst `_as_bool`), um den 7-Tage-Schutz
  zu umgehen; `older_than_days` bleibt Pflicht.
- Schema/Description/SKILL/README fuer `plan_admin` nachgezogen (`analyze`,
  `max_findings`, `force`, 27 Tools); Architektur-Referenz auf Stand 0.8.12.

### Tests

- `tests/test_plan_analyze.py` (12), `tests/test_plan_lifecycle.py` (+7),
  `tests/test_plan_follow.py` (+1 Absicherung `plan_verify` komplett entfernt);
  bestehende Zaehler-/Drift-Tests nachgezogen. Volle Suite: 2.605 passed.

### Limitations

- `op=analyze` analysiert genau einen Plan (Default: aktiver Plan) — kein
  Multi-Plan-Scan; dafuer `plan_list` + Schleife.
- Kosmetische Altkommentare in `_fmt.py`/`tools/task.py` nennen noch
  `plan_verify` (kein Verhalten).
- Config-Sync der neuen Settings-Felder folgt separat (b4-config-sync).

## [0.8.11] — 2026-12-23

### Wellen A0–A2: Doku-Entlastung, Task-Zeitstempel, Hygiene/GC

- **A0 Doku-Entlastung:** `skills/SKILL.md` von 18,3 auf 18,0 KiB gebracht (Limit 18 KiB
  laut `tests/test_docs_weight.py`), Architektur-Block nach
  `skills/references/architecture.md` ausgelagert, `references/plan_stage.md` nach
  `skills/references/plan_stage.md` umgezogen (der `skill_view`-Pfad loest relativ zu
  `skills/` auf — die Root-Datei war seit 0.6.13 blind). Drift-Tests pruefen jetzt echte
  Existenz statt String-Vorkommen; Doku-Test fuer den echten Settings-Key
  `agentiker-plan-follow` wieder erfuellt.
- **A1 Task-Zeitstempel (additiv):** optionale ISO-UTC-Felder
  `created_at`/`started_at`/`completed_at`/`updated_at` pro Task; gesetzt in
  `create_plan`, `complete_task`, `mutate_task` (nur bei `updated=True`),
  `_apply_task_changes` (`in_progress` setzt `started_at`), `_activate_group` und
  `_advance_linear`. Altdaten ohne Felder bleiben gueltig.
- **A2 Hygiene/GC:** `prune_plan_backups` unterscheidet Waisen-`.bak` (kein passender
  Plan, TTL 14 Tage) von Backups aktiver Plaene (TTL 30 Tage); frisch erzeugte Backups
  erhalten per `os.utime` die aktuelle mtime (vorher erbte `copy2` die alte Plan-mtime
  und der Pruner loeschte sie sofort). `archive_stale` und `on_session_finalize` rufen
  Prune + neues `tts_queue.gc()` auf; GC entfernt `last_seq`/`emitted`-Merker fuer
  nicht mehr existierende Plaene (Plan-ID mit ':' bleibt korrekt, nutzt konfiguriertes
  `ARCHIVE_DIR`) und Events aelter als 14 Tage. Zaehler `backups_removed`/`tts_gc` im
  Ergebnis von `plan_admin(op=archive_stale)`.

### Tests

- Neu: `tests/test_task_timestamps.py` (6), `tests/test_gc_hygiene.py` (8), erweitert:
  `tests/test_bak_prune.py` (Waisen-TTL, aktive TTL, Backup-mtime). Volle Suite:
  2.585 passed, 0 skipped.

### Limitations

- `abort_plan`, `set_task_due` und MCP-`set_plan_status` schreiben Task-Status/Keys
  direkt per `_save_plan` und stempeln `updated_at` (bzw. `started_at`) nicht — bewusst
  ausserhalb des A1-Scopes (A1 deckt `plan_create`/`plan_update`/`plan_complete` ab).
- `on_session_end` bleibt absichtlich folgenlos (feuert pro Turn); Hygiene laeuft am
  echten Sitzungsrand `on_session_finalize`.
- Waisen-`.bak` juenger als 14 Tage und Backups aktiver Plaene juenger als 30 Tage
  bleiben liegen; GC laeuft nur bei `archive_stale` und Session-Ende, nicht pro Save.
- `epilogue`-Keys mit Doppelpunkt in der Session-ID waeren mehrdeutig (Invariante:
  Session-IDs enthalten kein ':').

## [0.8.10] — 2026-12-22

### plan_list-Default offen + plan_admin(op=archive_stale)

- **`plan_list` zeigt per Default nur offene Plaene** (`filter=open`: nicht fertig, nicht
  archiviert). Historie explizit: `all=true`, `filter=finished` oder `filter=all`;
  `include_archived=true` nimmt Archiv-Plaene dazu (mit `all=true`/`filter=finished`).
  Antwort enthaelt `filter`. Befund 22.12.: 444 Plaene, 418 fertig/abgebrochen — die
  letzten 20 waren fast immer alt; offene Arbeit war unsichtbar.
- **`plan_admin(op=archive_stale)`**: `older_than_days` (default 14), `dry_run`
  (default true) meldet nur; `dry_run=false` verschiebt ins Archiv. Kriterium mtime der
  Plan-Datei; geschont: aktiver Plan, Plaene aus `coord_state`-Sessions und aus dem
  Session-Register (`session_plans/`); leere/kaputte Dateien bleiben liegen; max. 30
  IDs je Antwort (`truncated`).
- Schema/Description/SKILL nachgezogen (`plan_list`-Properties, `plan_admin`-Op +
  `older_than_days`/`dry_run`). SKILL v1.11.9.
- Tests: neu `tests/test_plan_lifecycle.py` (9: Default-Filter, Archiv-Ausschluss,
  Preview/Apply, String-`dry_run`, session_register-Schutz, Cap 30, Fehler, kaputte
  Dateien); `tests/test_plan_admin.py` Schema-Update.

## [0.8.9] — 2026-12-22

### Cross-Session-Auto-Notify opt-in, Notify-TTL 1 Tag

- **Auto-Warnung an fremde Sessions ist opt-in** (`PLAN_FOLLOW_CROSS_NOTIFY=1`, Default
  aus): `plan_hooks._cross_notify_enabled()` gated die Schleife in `on_post_tool_call`;
  die lokale Drift-Warnung der eigenen Session und manuelles `plan_notify` bleiben.
  Befund 22.12.: 1.408 ungelesene Warnungen / 711 KB / 41 Empfaenger; der Banner liest
  `mark_read=False` und setzt nie `read=true`, der Cooldown lebt nur im Prozess.
- **Notify-TTL 1 Tag** statt 7 (`coord_state._prune_notifications_locked(max_age_days=1)`):
  ungelesene Warnungen verfallen nach 24 h, statt 7 Tage liegen zu bleiben.
- Tests: `tests/test_notify_flood.py` (+3: Default aus inkl. lokaler Warnung, Opt-in-Werte,
  TTL 25 h/20 h; Hook-Tests mit Env-Opt-in), `tests/test_hooks_coverage.py` (2 Tests mit
  Opt-in).
- Doku: `skills/SKILL.md` Cross-Session-Zeile. SKILL v1.11.8.

## [0.8.8] — 2026-12-22

### Review-Audit: Waiver und Invalidierung sichtbar

- **`skip_review=true` hinterlaesst eine Spur (Waiver).** Auf einem review-pflichtigen,
  nicht bestandenen Task schreibt `plan_complete` `review_waived={at, session, reason}` an
  den Task (neuer optionaler Parameter `skip_review_reason`, auf 200 Zeichen gekappt) und
  liefert den Record im Ergebnis. Befund 22.12.: 372 von 518 review-pflichtigen
  abgeschlossenen Tasks hatten `review_result=None` — Bypass, nie geprueft und verworfen
  waren nicht unterscheidbar. (Review bereits passed: kein Waiver.)
- **`review_invalidated={at, reason}` statt stillem `pop`:** `invalidate_review_result`
  traegt den Grund (`scope_changed` bei Datei-/Verify-/Profilwechsel via `plan_update`,
  `verify_failed` bei rotem Auto-Verify); ein neues `plan_review_save_result` loescht
  `review_invalidated` und `review_waived`.
- **Anzeige:** `get_task_review_state` kennt `waived`/`invalidated`, der Banner zeigt
  `⚠️ REVIEW VERWORFEN — Grund: …`, `plan_status` markiert Tasks mit `review`.
- Doku: `skills/SKILL.md` (Review-Audit-Absatz; <= 20 KiB) und
  `skills`-Referenz review-workflow.md. SKILL v1.11.7.
- **README-AUTO-Block repariert + Generator-Fix:** `_ensure_mcp_section` zaehlt Marker nur
  noch als eigenstaendige Zeile — das Changelog-Zitat `<!-- PLAN_FOLLOW_MCP -->` im
  AUTO-Block hatte den Block zerschnitten (END-Marker + halber Changelog fehlten seit
  0.8.7); README wieder vollstaendig, MCP-Abschnitt hinter dem END-Marker. Tests:
  `test_readme_auto_block_ist_vollstaendig`,
  `test_mcp_abschnitt_ignoriert_inline_zitat_im_changelog`.
- Tests: neu `tests/test_review_audit.py` (12); Alt-Tests auf die neue Signatur/Marker
  umgestellt. Volle Suite gruen, Coverage 91,55 %.

## [0.8.7] — 2026-12-22

### Doku: MCP-Server-Abschnitt in README

- README bekommt einen MCP-Abschnitt (optional/manuell, `--transport stdio|http`,
  127.0.0.1:8123, keine Authentifizierung, 6 Tools, bewusst nicht erweitert).
- Generator (`scripts/generate_readme.py`) pflegt den Block idempotent ueber
  `<!-- PLAN_FOLLOW_MCP -->`-Marker, damit er beim Regenerieren bleibt.
- Tests: `test_readme_mcp_abschnitt` + Idempotenz-Test. SKILL v1.11.6.

## [0.8.6] — 2026-12-22

### Doku: kind-Semantik im Stage-Gate

- SKILL.md (v1.11.5): `kind` ist optional — leer + vorhandenes `verify` gilt als
  Code-Task mit Grade S; `review_profile` (z. B. unit-test) oder release-Kinds
  heben auf M bzw. L. Kein Default im Code (Stage-Grade bleibt wie bisher).

## [0.8.5] — 2026-12-22

### Tool-Fläche: plan_admin-Dispatcher (export/diff/template)

- **`plan_export` + `plan_diff` + `plan_template` → `plan_admin(op=...)` (breaking):**
  alle drei 0 Aufrufe in 6 Wochen. Neuer Dispatcher `plan_admin.py`:
  `op=export` (`plan_id`, `output`), `op=diff` (`plan_id`), `op=template`
  (`action=list|detail|save|delete`, `name`, `tasks`, `description`, `review_profile`).
  Fehlende/unbekannte op → klare Fehlermeldung; Implementierungen bleiben in
  `tools/mini_ops.py` / `plan_templates.py`.
- Schemas/Descriptions/Manifest/README-Mapping auf `plan_admin` umgestellt;
  `plan_tools` re-exportiert nur noch `plan_admin_tool`.
- SKILL-Tabelle: plan_diff/plan_export-Zeilen → plan_admin; fehlende
  `plan_coord_cleanup`-Zeile ergänzt.
- Tool-Fläche 30 → 28 Tools (27 PER_TOOL_SCHEMAS + stage); SKILL v1.11.4.
- Tests: neu `tests/test_plan_admin.py` (Dispatch, Fehlerfall, Schema, Registrierung);
  `test_mini_ops` prüft plan_admin statt der drei Einzelnamen.

## [0.8.4] — 2026-12-22

### Tool-Fläche: plan_todo entfernt

- **`plan_todo` entfernt (breaking):** 0 Aufrufe in 6 Wochen, dupliziert das
  Builtin `todo_list` (das selbst 0 Calls hatte); Fortschritt/Status zeigen
  `plan_status`/`plan_current`. Entfernt: `plan_todo.py` (247 Z., 45-Z.-Handler),
  Schema/Description/Manifest/README-Mapping, PLAN_TOOLS-Eintrag, todo-Reste in
  `tools/task.py`-Kommentaren; `_register_skill`-Description ohne `/todo`.
- Tool-Fläche 31 → 30 Tools (29 PER_TOOL_SCHEMAS + stage); SKILL v1.11.3.
- Tests: `test_todo.py` gelöscht; `test_templates_and_todo.py` →
  `test_templates_edge.py` (nur Templates); 14 plan_todo-Tests in 7 Dateien
  entfernt (R13-19, R15-C4/C5, R16-B7/B11, Truthiness-Test, Init-Merge-Test).

## [0.8.3] — 2026-12-22

### Tool-Fläche: plan_suggest entfernt

- **`plan_suggest` entfernt (breaking):** 0 Aufrufe in 6 Wochen, nicht in der
  SKILL-Tool-Tabelle; die Heuristik war durch `plan_create(template=...)`
  abgedeckt. Entfernt: `suggest_plan`, `_find_project_root`, `_detect_project_type`,
  `_suggest_tasks_for_goal`, `plan_suggest_tool`, Schema/Description/Manifest.
- **`plan_suggest.py` → `plan_simulate.py`:** Modul enthält nur noch
  `simulate_plan` + `plan_simulate_tool` (Tool `plan_simulate` bleibt).
- Tool-Fläche 32 → 31 Tools (30 PER_TOOL_SCHEMAS + stage); SKILL v1.11.2.
- Tests: `test_plan_suggest.py` → `test_plan_simulate.py` (nur Simulate-Klasse),
  R13-12-Regressionstest entfernt, R13-13 nutzt `plan_simulate`.

## [0.8.2] — 2026-12-22

### P2-Paket: Schema-Budget, Plan-Abschluss, Integrationstests

- **plan_create Eager-Schema weiter gekuerzt:** Schema 1.497 -> 1.264 Zeichen,
  Description 522 -> 464; Auditwert 2.638 -> 2.289 Zeichen (Eager-Summe 5.039 ->
  4.690, ≈ -87 Tokens/Turn). Feldnamen, review_profile-Werte, title-Alias und
  due-Syntax stehen weiter in der tasks-Beschreibung; Budget-Test 3000 -> 1850.
- **Plan-Status ``completed`` + ``finished``-Flag.** Bisher wurde nur ``stalled``
  gesetzt: 417 von 442 aktiven Plaenen hatten alle Tasks erledigt, aber status
  blieb leer. ``_mark_plan_completed()`` setzt beim letzten Task ``status=completed``
  und ``completed_at`` (ersetzt zugleich einen frueheren Stall). ``plan_list`` zeigt
  je Plan ``finished`` (keine offenen/blockierten Tasks) — auch fuer Altplaene.
  Redundantes Feld ``completed_tasks`` entfernt (``progress`` traegt es), damit das
  20-Eintraege-Result unter dem 4000-Zeichen-Budget bleibt.
- **fts5-Integrationstests laufen automatisch.** ``tests/conftest.py`` haengt
  ``~/.hermes/plugins`` ans sys.path-Ende; ``test_memory_integration.py`` skippt
  nur noch, wenn ``fts5_memory.store`` fehlt (vorher zusaetzlich opt-in per
  ``PLAN_FOLLOW_INTEGRATION=1``). 4 Tests statt Skip; DB bleibt per
  ``PLAN_FOLLOW_MEMORY_DB`` in tmp_path.
- **Tests:** neu ``tests/test_plan_finished.py`` (7: linear/Gruppe/stalled, finished-
  Flag inkl. Altplaene, Budget); ``test_r16_welle2`` erwartet ``completed``;
  ``test_memory_integration`` Doku/Skip umgestellt. README regeneriert.

### Limitations

- Keine. Release-Stand: 2610 passed, 0 skipped, Coverage 91.48 %.

## [0.8.1] — 2026-12-22

### Verbesserungs-Audit P1: Notify-Flut, .bak-Wildwuchs, SKILL-Drift

- **Cross-Session-Notify projektbezogen + dedupliziert.** Frueher bekam jede andere
  Session bei jedem terminal-Befehl (pytest/build/git commit) eine Warnung — ohne
  Projektbezug ("bin in deinem Projekt aktiv"). Messung 2026-12-22: 1.532 ungelesene
  Warnungen / 769 KB in 6 Tagen, 93 Sender, 43 Empfaenger, 851 exakte Dubletten.
  Jetzt: `_project_roots` (deklarierte Repos + Session-cwd) und `_projects_overlap`
  (gleich oder verschachtelt, kein Prefix-Trick `/a` vs `/ab`); ohne eigenes Projekt
  wird niemand gewarnt, ohne gemeinsames Projekt keine Warnung. In-Process-Cooldown
  `_cross_notify_allowed` (10 min pro Ziel+Befehl). `coord_state.send_notification`
  dedupliziert identische ungelesene Nachrichten desselben Absenders (returned den
  bestehenden Eintrag, kein Anhang).
- **Plan-`.json.bak`-Cleanup.** `prune_plan_backups()` (TTL 30 Tage, nur `*.json.bak`,
  normale Plan-/Konfliktdateien unberuehrt) laeuft throttled (1x/Stunde/Prozess) aus
  `_save_plan_locked`. Befund: 463 Dateien / 2,7 MB in `~/.hermes/plans`.
- **SKILL.md-Drift + Drift-Waechter.** Frontmatter/Header jetzt 1.11.0; Plugin-Version
  v0.8.1 statt v0.5.59; Architektur 31 PER_TOOL_SCHEMAS / 31 Tool-Handler / 13 Built-in.
  `test_doc_tool_drift` prueft neu: Frontmatter == Header, SKILL-Plugin-Version ==
  `VERSION`, Architektur-Zahlen gegen `PER_TOOL_SCHEMAS`/`BUILTIN_TEMPLATES`.
- **Tests:** neue `tests/test_notify_flood.py` (Dedupe, Projekt-Roots, Overlap,
  Hook-Scoping, Cooldown, ohne Projekt keine Warnung) und `tests/test_bak_prune.py`
  (TTL-Grenze, Save-Pfad, Throttle, Fehler schlucken); `test_hooks_coverage` fuer
  Projekt-Scope nachgezogen (Repo-Mocks). README regeneriert.

### Limitations

- Keine. Release-Stand: 2600 passed, 4 skipped, Coverage 91.48 % (Pre-Commit-Gate).

## [0.8.0] — 2026-12-22

### BREAKING: plan_time, plan_decompose, plan_sync entfernt

- Entfernt: `plan_time` (Time-Tracking ohne Consumer — time_tracking.json las kein Tool),
  `plan_decompose` (HTN-Compound-Tasks; Sub-Tasks deckt plan_create nativ ab),
  `plan_sync` (GitHub-Issues/Export/Import; Export doppelt plan_export).
  Begruendung + Daten: `references/ungenutzte-tools-analyse.md` (0 Aufrufe in 48.425
  geloggten Calls). Keine Aliasse.
- `plan_decompose.py` (504 Z.) und `plan_sync.py` (499 Z.) geloescht; `plan_suggest.py`
  traegt nur noch `suggest_plan`/`plan_suggest_tool` (`simulate_plan` bleibt!).
- Tool-Flaeche 35 -> 32 (PLAN_TOOLS 34 -> 31 + stage); Schema-Summe 44.922 -> 41.244
  Zeichen; Schema/Description-Eintraege entfernt; Kategorien in generate_readme:
  "Simulation — Critical Path & Parallel Groups" (plan_simulate), "Roadmap — Strategy Phases".
- Doku: SKILL.md "32 Tools"/"## Tools (32)"; plugin.yaml neu generiert (32 Tools, 6 Hooks);
  README regeneriert (32 tools · 2585 tests); references-Doks mit 0.8.0-Stand.
- Tests: 4 Dateien geloescht (test_plan_decompose, test_decompose_coverage, test_plan_sync,
  test_sync_coverage); Testfunktionen/-klassen fuer die entfernten Symbole aus 10 Dateien
  gestrippt (u.a. TestDecompose, TestGithubSyncIdempotent, TestTimeTrack);
  conftest ohne _TRACKING_FILE-Isolation; simulate-Tests bleiben.
- bleibt aus 0.7.1: plan_duedate/plan_simulate Trigger, due in plan_create.

### Limitations

- Keine. Release-Stand: 2581 passed, 4 skipped, Coverage 91.30 % (Pre-Commit-Gate).

## [0.7.1] — 2026-12-22

### Trigger fuer plan_duedate + plan_simulate (aus der Ungenutzt-Analyse)

- `plan_duedate`: Banner-Pfad war fertig (DEADLINE SOON/OVERDUE), es fehlte die Regel.
  SKILL-Zeile mit **Trigger** („Nutzer nennt eine Frist → sofort setzen"); Description
  nennt relative Eingaben (+2d, +1w, morgen/tomorrow) und den plan_create-Weg.
- `plan_simulate`: Description behauptete falsch „Use this BEFORE plan_create" — das Tool
  braucht einen EXISTIERENDEN Plan. Korrigiert („EXISTING plan", nach plan_create, vor
  depends_on-Ketten / bevor man parallel_groups von Hand bildet); neue SKILL-Zeile mit Trigger.
- `plan_create` akzeptiert `due` pro Task (ISO-8601 oder relativ +2d/+1w/morgen/heute);
  ungueltige Angabe -> Fehlerantwort „Ungueltiger Plan" statt stillem Verwerfen.
  Neuer Helfer `tools.plan_mgmt.normalize_due_date()` (auch von `set_task_due` genutzt);
  `tools/schemas.py` nennt `due` in der Task-Liste; 10 neue Tests
  (`tests/test_due_in_plan_create.py`).
- `references/ungenutzte-tools-analyse.md`: Entscheidung dokumentiert (0.8.0 entfernt
  plan_time, plan_decompose, plan_sync).

### Limitations

- Keine. Tests 2743 collected (2739 passed, 4 skipped in der Release-Suite), Coverage >= 91 %.

## [0.7.0] — 2026-12-22

### BREAKING: 9 Git-Tools sind ein Dispatcher `plan_git(op=...)`

- Entfernt: `plan_git_init`, `plan_git_push`, `plan_git_status`, `plan_git_sync`,
  `plan_git_stash`, `plan_git_branch`, `plan_git_tag`, `plan_pr_create`, `plan_history`.
  Ersatz (Args unveraendert, nur `op` davor):
  `plan_git(op="init", commit_message=...)`, `op="push"` (remote, branch), `op="status"`,
  `op="sync"` (remote, branch, push), `op="stash"` (action, message), `op="branch"`
  (action, name, start_point), `op="tag"` (action, tag_name, message), `op="pr"`
  (title, body, head, base, owner, repo_name), `op="history"` (plan_id, lines).
- Begruendung: die 9 Tools wurden in 48.425 geloggten Calls 0x aufgerufen
  (references/tool-fusion-analyse.md); Katalog 9 Zeilen (654 Z. ≈ 163 Tokens/Turn) -> 1;
  Tool-Flaeche 43 -> 35, Schema-Summe 49.320 -> 44.425 Zeichen, `plan_git` 3.875
  (Budget 4.000). Keine Aliasse (niemand rief die alten Namen).
- `tools/git.py`: `GIT_HANDLERS` + `plan_git_tool(args, **kwargs)` (Dispatcher, unbekannter
  op -> Fehler mit erlaubter Liste); die 9 Handler bleiben unveraendert und werden von
  den Sub-Anrufen weiterbenutzt. Hinweistexte (git.py, coord_state.py) auf plan_git(op=...).
- `tools/schemas.py` / `tools/descriptions.py`: 9 -> 1 (`op` required Enum + Union-Felder).
- Doku: SKILL.md "Tools (35)", eine Dispatcher-Tabellenzeile; README regeneriert;
  plugin.yaml via gen_manifest_capabilities (35 Tools, 6 Hooks).
- Tests: `TestPlanGitDispatcher` (9 parametrisierte op-Routen, unbekannter/fehlender op,
  None-args, kwargs, End-zu-End status); harte Zahlen 42/43 -> 34/35.

### Analyse: 5 ungenutzte Plan-Tools (`references/ungenutzte-tools-analyse.md`)

- Daten: 48.425 Calls (2026-11-10..22), 441 Plaene/2.696 Tasks; plan_time/duedate/
  simulate(1)/decompose/sync praktisch 0; 4 von 5 fehlen im SKILL.md komplett;
  plan_time hat keinen Consumer (time_tracking.json wird von keinem Tool gelesen).
- Empfehlung: plan_duedate + plan_simulate behalten und per SKILL-Zeile/Description-Fix
  triggern (simulate-Description "BEFORE plan_create" ist falsch); plan_time nur mit
  Auto-Instrumentierung (Start/Stop + Anzeige) sonst entfernen; plan_decompose und
  plan_sync in 0.8.0 entfernen (kein Trigger, kein Consumer, 504+499 Zeilen, 412 Test-Refs).

### xdist-Flakes isoliert

- `tests/conftest.py`: reset_shared_state ruft `plan_roadmap.reset_active_roadmap()` —
  test_r14_fixes lekte die In-Memory-Roadmap in TestBuildRoadmapBanner.test_no_roadmap.
- `tests/test_decompose_coverage.py::test_delegate_success`: patcht zusaetzlich
  `plan_follow.plan_core._get_active_plan` (monkeypatch-Undo eines frueheren Tests
  hinterlaesst ein echtes Modul-Attribut, das den tools.base-Patch aushebelt).

### Limitations

- Keine. Release-Stand: 2729 passed, 4 skipped (test_memory_integration), Coverage >= 91 %.

## [0.6.19] — 2026-12-22

### pre-commit-hook: Coverage-Meldung unterscheidet Testfehler von Coverage-Mangel

- `check_coverage()` meldete bei jedem pytest-Exit != 0 "unter der Schwelle 90%" — auch
  bei 91.59 %, wo die Ursache Testfehler waren (so beim Release 0.6.18 geschehen).
  pytest endet naemlich auch bei roten Tests mit != 0.
- Neue reine Funktion `_coverage_failure_message(cov_line, threshold)`: TOTAL-Prozent >=
  Schwelle → "pytest rot: Tests fehlgeschlagen — Coverage X% liegt über der Schwelle";
  darunter → "unter der Schwelle"; ohne TOTAL-Zeile → alte Meldung "Coverage <90%".
- `tests/test_precommit_hook.py` (5 Tests): laedt scripts/pre-commit-hook per
  SourceFileLoader; die drei Meldungsfaelle plus check_coverage mit gefaktem run_cmd.

### README-Kopfzeile + Badges pflegt der Generator

- `PlanFollowReadmeGenerator.update_readme()` ruft `super()` + `_sync_header()`:
  Zeile `> N tools · N hooks · N templates · N tests · VERSION` und die Shields-Badges
  vor `<!-- README_AUTO -->` werden angeglichen (tools = get_tools, hooks = provides_hooks,
  templates = BUILTIN_TEMPLATES, tests = get_test_count, version = get_version);
  idempotent (False ohne Aenderung).
- Befund: nach dem 0.6.18-Release standen in Zeile 5/Badge noch "2699 tests · 0.6.17".
- Tests in `tests/test_doc_tool_drift.py`: Kopf == Manifest/Templates/VERSION;
  `_sync_header` aktualisiert ein veraltetes tmp-README und ist beim zweiten Lauf False.

### Analyse Tool-Fusion

- `references/tool-fusion-analyse.md`: `plan_git_*` (9 Tools) in 48.362 geloggten
  Tool-Calls 0x aufgerufen (Katalog 654 Zeichen ≈ 163 Tokens/Turn); `plan_time`,
  `plan_duedate`, `plan_simulate` (1), `plan_decompose`, `plan_sync` ebenfalls ungenutzt.
  Empfehlung: `plan_git(op=...)` in 0.7.0 (breaking, keine Aliasse); Entfernen der
  ungenutzten Plan-Tools nur nach Rueckfrage (Produktentscheidung).

### Limitations

- Keine. Release-Stand: 2718 Tests (4 skipped: test_memory_integration), Coverage >= 91 %.

## [0.6.18] — 2026-12-22

### notifications.json: Lese-Cache, TTL fuer ungelesene, Waisen-Pruning

- Befund: ~/.hermes/shared/notifications.json 14 MB / 31.363 Eintraege / ~500 Waisen,
  alle `read=False`. `get_notifications(mark_read=False)` (jeder `pre_llm_call` ueber
  `plan_hooks._get_coord_snapshot`) parste die Datei pro Turn neu: **122 ms/Turn**.
- `coord_state._read_notifications_cached()`: stat-Cache (Pfad, Inode, Groesse,
  mtime_ns); `_atomic_write` ersetzt per `os.replace` → neue Inode, Invalidierung sicher.
  `get_notifications(mark_read=False)` liefert eine `list()`-Kopie.
- `_prune_notifications_locked`: TTL (7 Tage) gilt fuer ALLE Eintraege, auch ungelesene
  (der Banner setzt nie `read=True`, der read-Filter liess sie unbegrenzt wachsen).
  `_cleanup_stale_sessions_locked` ruft den Prune immer, nicht nur wenn in diesem Lauf
  eine Session stale wurde.
- Tests: `TestNotificationCacheAndPrune` (5) in `tests/test_coord_state.py`;
  `test_banner_liest_grosse_notifications_datei_nur_einmal` (2000 Sessions / 20k
  Eintraege, warm avg <= 25 ms) in `tests/test_hook_latency.py`.

### Hook-Manifest + toter Waechter-Test

- `plugin.yaml` `hooks:` auf 6 (`pre_verify`, `subagent_stop` fehlten; == registrierte
  Hooks == `provides_hooks`).
- `tests/test_hook_names.py`: `_find_hermes_root()` (HERMES_SRC → venv →
  `~/.hermes/hermes-agent` → alte `parents[3]`-Tiefe). Vorher fanden die drei
  Manifest-Tests Hermes nicht und skippten still (3 der 7 Skips).

### Doku-Drift

- `scripts/generate_readme.py`: `EXTRA_TOOLS` (`stage` steht nicht in PLAN_TOOLS),
  Kategorie "Plan Stage — Stage-Gate", Beschreibung aus `STAGE_SCHEMA`.
  README: Tools (43), `stage`-Zeile, neue plan_update-Beschreibung.
- `skills/SKILL.md`: Description 43 Tools / 6 Hooks, "## Hooks (6)" inkl.
  on_session_end / on_session_finalize / pre_verify / subagent_stop.
- `tests/test_doc_tool_drift.py`: README-Tool-Tabelle == `provides_tools`, Kopf-Toolzahl,
  SKILL-Zahlen gegen Manifest/Templates, Hook-Abschnitte.

### plan_update-Schema 2.742 → 1.490 Zeichen

- Der Payload zaehlt die Description doppelt (Tool-Schema + description-Feld): Beschreibung
  in `tools/descriptions.py` gekuerzt, `tools/schemas.py` kompakt; Vertrag 0.6.7 bleibt
  (status-Enum, `additionalProperties: false`, `task_id` optional, alle keys).
- Budget-Test (`BUDGET_CHARS = 1500`) in `tests/test_update_schema_contract.py`;
  audit `--max-chars plan_update=1500` exit 0. Bleibt deferred (Entscheidung im Test).

### Weitere Fixes (Release-Stabilisierung unter xdist)

- `tools/base.py::plan_corrupt_info()` meldet den ZULETZT erkannten beschaedigten Plan
  (`next(reversed(_CORRUPT_PLANS.items()))`) — vorher den aeltesten offenen Eintrag.
  Unter xdist variiert die Worker-Reihenfolge, `test_base_cache` war dadurch flaky.
  Fixture leert `_CORRUPT_PLANS`, neuer Test `test_corrupt_info_meldet_zuletzt_erkannten_plan`.
- `tests/test_hook_latency.py`: Cache-Nachweis deterministisch (0x `_atomic_read` fuer
  notifications.json im warmen Banner), Zeitbudget nur noch die weite Schranke (100 ms)
  statt 25 ms — unter `-n auto` + Coverage war das knapp.
- `scripts/generate_readme.py`: `get_test_count()`-Override — `-n auto` in addopts aendert
  die collect-Ausgabe ("Tests: ?" in der README).

### Tests: pytest-xdist

- `pyproject.toml`: dev += `pytest-xdist>=3`, addopts `-q -n auto --dist loadscope`.
  Volle Suite 90 s → 35 s. `CONTRIBUTING.md`: Hinweis + serielle Ausweichzeile.

### Limitations

- `-n auto` setzt xdist voraus; ohne: `pytest -p no:xdist -o addopts=""`.
- Der Drift-Test prueft die README-Tool-Tabelle, nicht den Testzahl-Badge
  (`generate_readme.py --check` schreibt die README — kein Test-Aufruf).
- Ungelesene Notifications aelter als 7 Tage verfallen jetzt (vorher nie).
- Release-Stand: 2706 passed, 4 skipped (test_memory_integration, bedingt auf
  installiertes fts5_memory), Coverage 91.67 % (Gate 90).

## [0.6.17] — 2026-12-21

### Peer-Review-Profil `peer-reviewer` + Dashboard-Konfiguration

- `plugin.yaml` `config_schema`: ein `dict`-Feld `peer_review`
  (JSON `{"model": "", "provider": ""}`, Default `{}` = Host-Standard) →
  Hermes-Dashboard Settings → Plugins → plan_follow. Gespeichert unter
  `plugins.entries.agentiker-plan-follow.settings.peer_review.*` (echte
  Manifest-ID; Alt-Bestand `plan_follow` wird weiter gelesen, `ctx.get_config`
  via `peer_review.model` / `peer_review.provider`).
- Profil-Distribution `profiles/peer-reviewer/` (`distribution.yaml`,
  `profile.yaml`, `config.yaml`-Vorlage, `SOUL.md`,
  `skills/peer-review/SKILL.md`) — eigener Reviewer-Agent mit SOUL und Skill,
  Aufruf `hermes -p peer-reviewer -z "<prompt>"`.
- `peer_review_profile.py` (neu): `ensure_peer_review_profile()` legt das Profil
  idempotent an (existiert → `already_exists`, nie ueberschreiben), installiert
  via `hermes_cli.profile_distribution.install_distribution` (Fallback
  `hermes profile install <dir> --yes`), schreibt Modell/Provider aus den
  Settings in `<profil>/config.yaml` (leer = Host-Modell), wirft nie.
  Settings wirken nur bei der Neuanlage; bestehende Profile bleiben unangetastet.
- `__init__.py`: `_register_peer_review_profile(ctx)` in `register()` — bei
  Laden/Installation; aus unter `PLAN_FOLLOW_TEST_GUARD=1` oder
  `PLAN_FOLLOW_SETUP_PROFILE=0`.
- `scripts/setup_peer_review_profile.py` (neu): CLI (`--json`, `--model`,
  `--provider`, `--plugin-root`).
- Doku: `skills/SKILL.md` + `skills/references/` (`peer-review.md`) nennen kein
  hartes Modell mehr, verweisen auf Profil + Dashboard-Feld; README-Abschnitt
  „Peer-Review-Profil (peer-reviewer) und Dashboard-Konfiguration“.
- Tests: `tests/test_peer_review_profile.py` (20 Tests) inkl. echter
  hermes_cli-Installation in tmp-HERMES_HOME (`/tmp`; erster Lauf `installed`,
  zweiter `already_exists`) und Dashboard-Roundtrip
  (`hermes_cli.plugins_settings.plugin_settings_fields` liefert das
  `peer_review`-dict als JSON-Feld zurueck).
- Review-Fixes (deleg_f19a1afe): echte Plugin-ID `agentiker-plan-follow`
  (Fallback `plan_follow`), dotted `config_schema`-Keys → `dict`-Feld
  `peer_review` (der Settings-Hub liest Schema-Keys flach; dotted zeigte leer),
  Doku-Pfade korrigiert, Skript-Beispiel ohne hartes Modell, e2e-Skip ueber
  `HERMES_SRC` statt hartem Pfad.
- Nachtrag (vor Release-Verifikation, Live-Profil kam mit leerem `model` aus
  einem frueheren Pre-Commit-Lauf): existiert das Profil mit leeren
  `model.default`/`model.provider`, ergaenzt `ensure_peer_review_profile` sie
  beim Laden aus Settings/Host (`only_empty`, gesetzte Werte nie ueberschrieben,
  `model_filled`); `scripts/gen_manifest_capabilities.py` setzt
  `PLAN_FOLLOW_SETUP_PROFILE=0` (Capability-Check ruft `register()` und legte
  sonst ein echtes Profil an); Tests 22 (`tests/test_peer_review_profile.py`).

## [0.6.16] — 2026-12-21

### Latenz-Budget fuer den Turn-Banner

- Neu: `tests/test_hook_latency.py` (3 Tests) — synthetische Fixture in
  tmp_path (200-Task-Plan; 500-Dateien-tmp-Repo mit git-init gilt dem
  Observer-Refresh, der Banner-Pfad liest nur Snapshots; nie das echte Repo):
  - `plan_hooks.on_pre_llm_call` (voller Banner, inkl. Sektions-Checks 🛠️/Stand):
    avg <= 100 ms, p95 <= 150 ms, erster Lauf <= 150 ms (`COLD_BUDGET_MS`).
    Gemessen: avg ~2,3 ms, p95 ~3 ms, erster ~12,5 ms.
  - `plan_hooks._refresh_snapshots(force=True)` (Observer: git status + Drift
    ueber 500 Dateien): avg <= 250 ms. Gemessen ~16–22 ms.
  - Invariante: `pre_llm_call` startet keine Subprozesse (subprocess.run/Popen
    geblockt -> Banner wird trotzdem gebaut; git/drift nur aus Snapshots).
- Abgrenzung: `tests/plan_stage/test_plan_stage_hooks.py` misst den Stage-Hook
  (`plan_stage.hooks.on_pre_llm_call`, 5 ms, kleiner State) — anderer Pfad,
  eigenes Budget, daher eigene Datei.
- Befund: Budget deutlich eingehalten; keine Aenderung an `plan_hooks.py`
  notwendig (kein Engpass, kein Cache-Eingriff).
- Review-Fixes (deleg_08401569, verdict pass, 6 low): Kommentar N=4 statt
  „jeden 2. Lauf“, `COLD_BUDGET_MS`, `_p95` mit `math.ceil`, Sektions-Asserts,
  Subprozess-Invariante, CHANGELOG-Formulierung (Repo nur fuer Refresh-Test).

## [0.6.15] — 2026-12-21

### Mini-Ops: plan_search, plan_diff, plan_export

- Neu: `tools/mini_ops.py` mit drei deferred Tools (PLAN_TOOLS 39 → 42, mit
  `stage` = 43):
  - `plan_search(query, plan_id?, include_archived?, limit?)` — case-insensitive
    Suche in goal + Task-Feldern (task_id, name, verify, files, kind,
    review_profile), Treffer mit Snippet, total/shown/truncated.
  - `plan_diff(plan_id?)` — Vergleich des aktuellen Stands mit dem Snapshot vom
    Session-Ende (`.diff_snapshot.json`, Env `PLAN_FOLLOW_DIFF_SNAPSHOT`):
    Plaene dazu/weg, Tasks dazu/weg, Statuswechsel, current_task. Writer ist
    `plan_hooks.on_session_finalize`; das Tool schreibt nie.
  - `plan_export(plan_id?, output?)` — Plan als Markdown (Default: aktiver Plan);
    ohne `output` im Ergebnis, sonst in die Datei.
- Registrierung: `__init__.py` PLAN_TOOLS, `plan_tools`-Fassade, `tools/schemas.py`,
  `tools/descriptions.py`, `plugin.yaml` provides_tools (+3), `scripts/generate_readme.py`
  Kategorien, README neu generiert.
- Doku: `skills/SKILL.md` Tools (43) + 3 Tabellenzeilen; plugin.yaml-Zaehlung
  aktualisiert (43 Tools, 6 Hooks, ueber 2600 Tests).
- Tests: `tests/test_mini_ops.py` (22 Tests incl. Session-Finalize-Writer);
  `tests/test_plan_stage_registration.py` 40 → 43, `tests/test_skill_plan_stage_doc.py`
  Tools (43).
- Review-Fixes: archivierte Plaene werden geladen (`load_plan_by_id` ueber
  `ARCHIVE_DIR`) — `include_archived` und `plan_id` fuer archivierte Plaene
  wirken jetzt; `load_diff_snapshot` prueft `version`; `write_diff_snapshot`
  raeumt die tmp-Datei bei Fehlern; leere Suche liefert 0 Treffer;
  `plan_export_tool` faengt auch `ValueError`/`RuntimeError`; `plan_diff`
  meldet unbekannte `plan_id` als `not found`; README-Kopfzeile aktualisiert
  (43 tools · 6 hooks · 2674 tests · 0.6.15), `tests/test_mini_ops.py` jetzt
  26 Tests (kind/review_profile/task_id, Archiv, Version, tmp-Cleanup).

## [0.6.14] — 2026-12-21

### Stage-Bridge-Doku auf 0.6.12-Stand

- `docs/STAGE_BRIDGE.md`: Adapter-Aufbau statt Vor-0.6.12-Prosa — Bridge ist
  duenner Kompatibilitaets-Adapter (316 Zeilen), Logik in
  `plan_stage/{state,gates,tool}.py`; Format/Migration (ab 0.6.10),
  `save_stage_state` (Lock-Write + active.json-Sync), API-Tabelle um
  `validate_ids`/`validate_state`/`guard_enabled` ergaenzt, Bridge-Abschnitt
  in Betrieb, Verifikations-Kommando inkl. `test_bridge_characterization.py`.
- `references/plan_stage.md`: Bridge-Eintrag auf den Adapter-Stand.
- Tests: `tests/test_stage_bridge_doc.py` (7 Tests: Adapter-Prosa,
  Zeilenangabe gegen die Datei, Negativ-Checks alter Aussagen, API-Tabelle
  nennt nur echte Bridge-Attribute, keine duplizierte Logik in der Bridge,
  Referenz nicht veraltet).

## [0.6.13] — 2026-12-21

### Doku-Gewicht

- `skills/SKILL.md`: 56,5 KB -> 18,2 KB. Drei grosse Bloecke nach
  `skills/references/` ausgelagert (lazy via skill_view):
  `ops-infra-plaene-ohne-code.md` (29,9 KB), `review-workflow.md` (5,8 KB),
  `peer-review.md` (4,5 KB); im Skill bleibt je ein Kurzabschnitt mit Verweis.
- Bug-Hunt-Reports: 8 alte Berichte (2026-11-22 x5, 2026-12-02 x2,
  2026-12-13-bestand) nach `docs/archive/` verschoben, `docs/archive/README.md`
  als Index; der neueste Report (2026-12-13-report) bleibt in `references/`.
  Interne Links und die vier CHANGELOG-Verweise zeigen auf die neuen Pfade.
- `plan_roadmap`-Schema: 1584 Zeichen (Budget 2500, unveraendert).
- Tests: `tests/test_docs_weight.py` (9 Tests: Skill-Budget <= 20 KB,
  Verweise/Links, Archiv-Vollstaendigkeit, README-Index, keine toten
  Doku-Links, Schema-Budget).

## [0.6.12] — 2026-12-21

### Bridge-Slim: duenner Adapter statt 955 Zeilen

- `plan_stage_bridge.py`: von 955 auf 316 Zeilen reduziert. Die Datei ist jetzt
  ein duenner Kompatibilitaets-Adapter: sie importiert State-, Gate- und
  Lebenszyklus-Funktionen aus `plan_stage/` und reicht sie unter den bisherigen
  Namen weiter (`__all__` und private Test-Hooks bleiben erhalten).
- Entfernte Duplikate: `validate_ids`, `validate_state`, `create_state`,
  `_write_unlocked`, `save_state`, `read_state_file`, `resolve_repo`,
  `_git_toplevel`, `_expand`, `git_head` (`_git_head`), `normalize_files`,
  `grade_for_task`, `ensure_stage_state`, `sync_stage_state`, `activate_plan`,
  `_repair_existing_state`, `_mutate_state_file` sowie `stage_summary`,
  `next_step`, `stage_banner_line`, `stage_block_reason` und
  `is_stage_blocking`. Die Logik lebt in `plan_stage/state.py`,
  `plan_stage/gates.py` und `plan_stage/tool.py`.
- `plan_stage/state.py`: `create_state` akzeptiert optional `status` und
  `base_head`; neu `read_state_file`, `mutate_state_file` und `str_list`
  (atomarer Locked-RMW mit Test-Guard-Callback, Migration ohne Validierung).
- `plan_stage/gates.py`: neu `resolve_repo`, `_git_toplevel`, `_expand` und
  `repair_existing_state` (Legacy-State-Reparatur mit repo/files-Normalisierung).
- `plan_stage/tool.py`: neu `CODE_KINDS`/`OFF_KINDS`, `is_code_task`,
  `grade_for_task`, `ensure_stage_state`, `sync_stage_state`, `activate_plan`,
  `stage_summary`, `next_step`, `stage_banner_line`, `stage_block_reason`,
  `is_stage_blocking` und `write_briefing`; die Bruecke reicht Plan-Loader,
  Git-HEAD und Write-Guard als Callbacks durch (Monkeypatch-Verhalten bleibt).
- Oeffentliche Fehler bleiben `StageBridgeError`: die Bruecke uebersetzt
  `StageError` aus `plan_stage/` an der Oberflaeche und behaelt die
  zusaetzliche Pruefung auf leere `task_id` in `validate_state`.
- Tests: neu `tests/test_bridge_characterization.py` (37 Tests) nagelt die
  oeffentliche API, Fehlertypen, `stage_summary`/Banner/`next_step`,
  Blockade-Texte, `validate_state`-Fehler, build/read/save-Roundtrip,
  `validate_ids`-Pfadausbruch sowie `grade_for_task`/`is_code_task` fest und
  war vor dem Umbau gruen. Volle Suite: 2625 passed, 7 skipped.

## [0.6.11] — 2026-12-21

### MCP-Server + Dashboard auf 0.6.x

- `mcp_server.py`: `get_plan`/`get_active_plan` liefern `stage` des current_task
  (`stage_summary` + `gates`-Status je Stufe + `next`); neues Tool
  `stage_status(plan_id?, task_id?)` fuer einzelne oder alle Tasks mit Stage-State;
  Tool-Liste und Handler-Map auf 6 Tools.
- `dashboard/plugin_api.py`: `stage` je Task in `GET /plans/{id}`, `stage_current`
  und `stage_stale` je Plan in `/plans`, `stage_stale_tasks` in `/stats`.
  Bridge-Lookup best-effort (None ohne Stage-State).
- Tests: `tests/test_mcp_dashboard_stage.py` (28 Tests: Tool-Liste, Schema von
  `stage_status`, Token-Budget der Tool-Definitionen <= 1500 Zeichen — Ist 1268
  Zeichen, get_plan/get_active_plan-Stage, stage_status-Varianten, Dashboard-Felder).
  `tests/test_mcp_server.py`: Tool-Zahl 5 -> 6.
- Nachgezogen (Review p6 R1): Bridge-Fallback im Dashboard importiert beide
  Modulnamen (`plan_follow.plan_stage_bridge` und `plan_stage_bridge`);
  Fehlerbehandlung faengt nur `StageBridgeError` (mit Warnung), Programmfehler
  propagieren; kaputte Stage-States erscheinen in `stage_status` unter
  `errors` (get_plan: `stage: null`); Token-Budget-Test auf 1500 Zeichen
  (Ist 1268); `_load_plans` nimmt `stage_current` aus derselben Schleife;
  `plan_id: null` faellt auf den Dateinamen zurueck.
- Nachgezogen (Review p6 R2): semantisch kaputte Stage-States (z.B. `gates` als
  Liste) und Nicht-UTF-8-Dateien werden als Fehler je Task (`errors` in
  `stage_status`) bzw. als `None` im Dashboard gefuehrt, statt die Anfrage mit
  500/`success: false` abzubrechen; der Import-Fallback-Test deckt beide
  Modulnamen ab; `_stage_bridge` loggt fehlgeschlagene Importe.

## [0.6.10] — 2026-12-21

### Stage-State-Version + Migration

- `plan_stage/state.py`: `STATE_VERSION` bleibt 1 (kein Schemawechsel). Neu
  `state_version()` (fehlendes `version` gilt als 1), `migrate_state()` mit
  `MIGRATIONS`-Registry (`{0: _migrate_v0_to_v1}` — synthetische v0->v1-Migration)
  und der Regel: zu neue/unbekannte Version oder fehlender Schritt = `StageError`,
  eine Migration muss die Version erhoehen.
- `validate_state()` prueft `version` (fehlend = 1, unbekannt/hoeher = StageError).
- `load_state()` migriert vor der Validierung; aendert die Migration die Version,
  wird die Altdatei als `state.json.bak.v<N>` gesichert und der migrierte Stand
  atomar zurueckgeschrieben (Lock).
- Tests: `tests/plan_stage/test_state_migration.py` (17 Tests: Version-Checks,
  v0-Fixture, fehlender/zu neuer/unveraenderlicher Schritt, Altdatei-Migration
  mit Backup und Idempotenz).
- Nachgezogen (Review p5 R1): `_locked` ist pro Thread reentrant (flock ist es
  nicht — `update_state` auf einem v0-State blockierte auf dem eigenen Lock);
  die Migration liest unter dem Lock frisch (kein Lost Update), ein Backup-Fehler
  verhindert den Write, ein read-only-Verzeichnis hinterlaesst den In-Memory-Stand;
  `validate_state` verlangt exakt `STATE_VERSION`, `migrate_state` lehnt Spruenge
  ueber `STATE_VERSION` ab, `list_states` migriert vor der Pruefung.

- Nachgezogen (Review p5 R2): `_persist_migrated` liefert `(state, gesichert)`;
  `update_state` bricht mit StageError ab, wenn die Migration nicht gesichert werden
  konnte (kein Write ohne Backup); der unter dem Lock frisch gelesene Stand gewinnt
  auch bei noch-alter Version (kein Lost Update); `active_states`/`list_states`
  migrieren vor der Pruefung; Reentranz-Key des Locks ist die `.lock`-Datei
  (Geschwisterpfade); die Bridge prueft die Version und migriert beim Lesen; 22 Tests.

## [0.6.9] — 2026-12-21

### Ein Mutationspfad fuer Task-Zustand

- `tools/task.py`: `mutate_task()` ist der einzige Schreibpfad fuer Task-Zustand. Feste
  Reihenfolge: Plan frisch laden → Task/Keys pruefen → anwenden (`changes` und/oder
  `apply(plan, task)`) → Review-Invalidierung + `aborted`-Weiterzug → `_save_plan` →
  `_after_task_mutation` (Stage-Bridge ensure+sync+activate/bind, best-effort mit
  Warnliste). Helfer: `_apply_task_changes`, `_apply_parallel_groups`. `bind` wird VOR dem
  Save bestimmt (ein fremder `plan_id` bleibt fremd).
- `update_task()` ist ein Wrapper um `mutate_task` (Signatur unveraendert, neu
  `warnings_out`); der `plan_update`-Handler ruft keine Stage-Bridge mehr selbst, die
  Warnungen kommen ueber `warnings_out` (`stage_bridge_warnings` in der Antwort).
- `complete_task()` ruft nach dem Save `_after_task_mutation(activate=False)` — der
  Stage-State des abgeschlossenen Tasks wird gesichert/gesynct; die Aktivierung des
  Folge-Tasks bleibt im Handler (erst NACH dem Auto-Commit).
- `plan_decompose.expand_task`/`collapse_task` mutieren ueber `mutate_task(task_id, apply=...)`;
  `plan_todo` profitiert ohne Code-Aenderung (ruft `update_task`/`complete_task`).
- `plan_core` re-exportiert `mutate_task`.
- Tests: `tests/test_mutation_paths.py` (17 Tests: Pfadmatrix aus Update, Complete,
  Plan-Todo, Expand/Collapse gegen Review-Invalidierung, Stage-State, Idempotenz,
  unbekannter Task ohne Save, Bridge-Fehler best-effort mit Warnung in der Tool-Antwort,
  Fremd-Plan-Update ohne Konflikt, genau ein Save);
  `tests/test_plan_decompose.py` und `tests/test_decompose_coverage.py` folgen dem neuen
  Pfad, `tests/test_plan_stage_session_lock.py` bleibt beim Handler-Pfad.
- Nachgezogen (Review p4 R1): wertgleiche `changes` aendern nichts mehr (kein Save, kein Sync,
  Rueckgabe `None`); `complete_task` ruft die Bridge mit `ensure=False` (kein neuer
  pending-State fuer einen abgeschlossenen Task); `expand_task` meldet die promoteten
  Sub-Tasks ueber `after_tasks` an die Bridge (jeder Sub-Task bekommt seinen State);
  `_stage_bind_for_plan` liest mit `recover=False` (Bind-Check adoptiert keinen fremden
  Plan); `_save_plan_locked` prueft die Disk-Signatur nur fuer den AKTIVEN Plan
  (Fremd-Update mit `plan_id=` warf vorher PlanConflictError).
- Nachgezogen (Review p4 R2): ein Update mit explizitem fremdem `plan_id` stellt den
  vorherigen STATE (active_plan/active_plan_id/active_plan_sig) wieder her und prueft die
  Disk-Signatur gegen den Stand VOR dem Laden (PlanConflictError bei paralleler Aenderung);
  `plan_update` antwortet bei wertgleichen Werten mit `status: "unchanged"` statt einer
  Fehlermeldung; `_after_task_mutation` isoliert Fehler pro Task (ein Bridge-Fehler bei
  einem Task stoppt die uebrigen nicht); 20 Matrix-Tests.
- Nachgezogen (Review p4 R3): `plan_update` faengt `PlanConflictError` und antwortet mit
  einer Fehlerbox statt einem Traceback am Tool-Rand; die Konfliktpruefung laeuft jetzt
  unter dem Schreib-Lock (`_save_plan(plan, expected_sig=...)`), damit auch explizite
  `plan_id`-Writes gegen ihren geladenen Stand geprueft werden und kein TOCTOU-Fenster
  bleibt; `unchanged` greift nur noch bei unterstuetzten Keys (ein Tippfehler wie
  `verfy` bleibt Fehler), auch planweit (`scope: "plan"`); der STATE-restore beim
  Fremd-Update liegt in `finally`; `STATE.active_plan/active_plan_sig` werden fuer den
  eigenen Plan nur zusammen nachgezogen.

- Nachgezogen (Review p4 R4): unbekannte Keys in `changes` werden abgelehnt (auch neben
  gueltigen — Tippfehler-Schutz: `Unbekannte Keys in changes: ...`); `plan_decompose_tool`
  faengt `PlanConflictError` als Fehlerbox (expand/collapse); `plan_for_write` merkt die
  Signatur VOR dem Laden (Race -> Konflikt statt stilles Lost Update); die fruehe
  STATE-Zuweisung im eigenen `plan_id`-Pfad entfaellt (nur `_save_plan_locked` setzt den
  Cache nach dem Write); die `unchanged`-Pruefung sieht frisch nach, ob der Task noch
  da ist; 25 Matrix-Tests.

## [0.6.8] — 2026-12-21

### Session-faehiger plans_index

- `plans_index.json` traegt jetzt `index_version: 2` und
  `sessions: {sid: {plan_id, goal, since, updated}}` neben dem Legacy-Feld `active_plan_id`.
  Jede Session schreibt ihren Eintrag ueber `tools/session_scope.scope_key()`
  (Gateway-ContextVar → Env), auch wenn der geteilte Legacy-Anker einer anderen lebenden
  Session gehoert — bisher wurde in dem Fall gar nichts geschrieben.
- Stale-Cleanup: Eintraege mit `updated` aelter als 14 Tage, ohne parsebares Datum, ohne
  `plan_id` oder die kein dict sind, werden beim Schreiben entfernt
  (`_prune_index_sessions`); `_clear_plans_index` laeuft seit 0.6.8 unter
  `plans_index_lock()` und bereinigt die sessions-Map genauso.
- Recovery (`_recover_plan_from_disk`) prueft zuerst `sessions[eigene sid]`, dann den
  Legacy-Anker; `index_status_hint()` schweigt, wenn die eigene Session ihren Eintrag hat;
  `_clear_plans_index` entfernt den eigenen sessions-Eintrag und laesst fremde Anker stehen.
- v1-Indexe bleiben lesbar und werden beim naechsten Write auf v2 gehoben
  (`_load_plans_index` / `_index_sessions` tolerieren beide Formen).
- Tests: `tests/test_session_plan_index.py` (13 Tests: Eintrag je Session, zweite Session
  trotz fremdem Legacy-Anker, Hinweis-Unterdrueckung, Recovery in zwei Sessions im selben
  Prozess, v1-Migration, Stale-Cleanup inkl. naiver Timestamps und kaputter Eintraege,
  Eintrag-Entfernen ohne current_task, Clear, Aufruf ohne Session-Kontext, sessions als
  Nicht-dict, Clear auf v1-Index; eigener Shared-Dir je Test).

## [0.6.7] — 2026-12-21

### plan_update: Schema und Implementierung deckungsgleich

- `tools/schemas.py`: `plan_update.changes.properties` enthaelt `status` mit Enum
  `pending|in_progress|aborted|blocked` (`completed` bleibt dem `plan_complete`-Pfad
  vorbehalten) und nennt es in der Beschreibung; `required` ist nur noch `["changes"]` —
  `task_id` darf fehlen, wenn `changes` ausschliesslich planweit ist (`parallel_groups`).
- `tools/task.py`: `update_task` akzeptiert eine leere `task_id` fuer rein planweite
  Aenderungen und gibt dann das Plan-Dict zurueck (mit gesetzter `task_id` muss der Task
  weiter existieren). `plan_update_tool` verlangt `task_id` nur noch fuer Task-Aenderungen
  ("nur parallel_groups ist planweit"), ruft die Stage-Bridge ohne Task-Liste auf
  (Aktivierung/Bindung laufen weiter, nur die Task-Schleife entfaellt) und traegt
  `scope: "plan"` in die Antwort ein.
- `tools/descriptions.py`: die registrierte, modell-sichtbare Beschreibung von `plan_update`
  angeglichen (task_id optional fuer planweite Aenderungen, status-Enum, vollstaendige
  Feldliste files/globs/verify/depends_on/name/kind/stage/status/review_profile/parallel_groups).
- `skills/SKILL.md`: veraltete Aussage "`plan_update` setzt keinen Status" korrigiert
  (Status war seit R15-C5/R16-B7 erlaubt, jetzt auch im Schema); Tool-Tabelle zeigt
  `plan_update(task_id?, changes)`; `references/plan_stage.md` und `docs/STAGE_BRIDGE.md`
  nennen den vollen Feldumfang inkl. `status` und den planweiten Aufruf ohne `task_id`.
- Tests: `tests/test_update_schema_contract.py` (16 Tests: Schema-Enum ==
  `_SETTABLE_STATUSES`, required, status=aborted, completed abgelehnt, planweit ohne
  task_id, gemischte changes ohne task_id abgelehnt, mit task_id + parallel_groups kein
  scope='plan', unbekannte task_id, update_task ohne task_id).

## [0.6.6] — 2026-12-21

### verify-Env: geerbte Python-Variablen des Gateways entfernt

- `tools/auto.py:_verify_env()` entfernt `PYTHONPATH`, `PYTHONHOME` und `VIRTUAL_ENV` aus der
  Kind-Umgebung. Der Gateway-Prozess setzt `PYTHONPATH` auf seine Runtime-venv (Python 3.14);
  ein verify mit einem 3.13-Interpreter lud damit fremde site-packages ("No module named
  pytest", Extensions der falschen Version). Inline-Zuweisungen im verify-String
  (`PYTHONPATH=... pytest`) bleiben gueltig, weil bash sie erst im Kind-Kommando setzt.
- `plan_stage/gates.py`: `_verify_gate()` und der optionale Release-Build `_release_build()`
  starten ihre Subprozesse mit `env=_verify_env()` — bisher erbte bash die volle
  Gateway-Umgebung (kein `env=` im `subprocess.Popen`); `_git()` (rev-parse/status/diff)
  ebenso.
- `tools/auto.py`: alle schreibenden git-Aufrufe laufen mit `env=_verify_env()` —
  `_commit_in_repo()` (add/diff/commit), `git_sync()` (pull/add/diff/commit/push) und
  `auto_push()` (rev-parse/push). Der `git commit` von dort triggert den Pre-Commit-Hook,
  der am geerbten PYTHONPATH scheitert. Nicht saniert sind die uebrigen git-Tools
  (`get_git_status`, `git_stash`, `git_branch`, `git_tag`) — sie loesen keinen Commit-Hook
  aus; `git_stash`/`git_branch`/`git_tag` schreiben aber ins Repo.
- `VIRTUAL_ENV` wird mit entfernt; ein verify, das die geerbte venv brauchte, setzt den
  Interpreter absolut oder die Variable inline (`VIRTUAL_ENV=... cmd`).
- Tests: `tests/test_verify_env_sanitize.py` (10 Tests: Variablen entfernt, andere Variablen
  bleiben, `auto_verify_task` erbt kein PYTHONPATH/PYTHONHOME/VIRTUAL_ENV, Inline-Zuweisung
  erlaubt, `_verify_gate`, `_release_build`, `_commit_in_repo`, `git_sync`, `auto_push`,
  `gates._git`).

## [0.6.5] — 2026-12-21

### Betrieb: Gate-Telemetrie, tree_fingerprint-Performance, back-Override, Bridge-Konsolidierung

- Telemetrie: `plan_stage/state.py:record_gate_telemetry` aggregiert je Stufe
  `runs/pass/fail/duration_s/last_duration_s/duration_max_s/fail_reasons` in
  `state.telemetry.gates` (Fail-Gruppen ueber `classify_fail_reason`, z. B. `timeout`,
  `verify_failed`, `scope`, `review_findings`, `review_verdict`). `status op=status`
  summiert zusaetzlich `gate_runs`, `gate_duration_s`, `gate_duration_avg_s`,
  `gate_duration_max_s` und `fail_reasons` ueber die gefilterten States. Legacy-States
  ohne `telemetry` bleiben gueltig; `stage op=gate` (nicht-idempotenter Lauf) und der
  Review-Hook `subagent_stop` schreiben Telemetrie; `run_gate` setzt `duration_s` im
  Gate-Eintrag (auch in der `op=gate`-Antwort).
- `tree_fingerprint`: Glob-Suche via `os.walk` mit Skip-Dir-Pruning (`.git`,
  `node_modules`, `.venv`, `venv`, Caches werden nie betreten); Datei-Digests
  werden immer frisch gelesen (kein stat-only Cache — Linux-Timestamps haben
  coarse Aufloesung, Same-Size-Rewrites wuerden sonst uebersehen);
  `op=gate` berechnet den Fingerprint 2x statt 4x (`pre_fp` wird fuer das Gate
  erwartet, unter dem Lock einmal gegengeprueft).
- `stage op=back`: Default-Limit 2 bleibt; ein nicht-leeres `force_reason` erlaubt
  dem Lead weitere Backs und protokolliert sie zusaetzlich als History `by=force`
  (plus normalem `back`-Eintrag); Rueckgabe und History nennen `forced`.
- Bridge-Konsolidierung: `plan_stage_bridge.py` uebernimmt `GRADE_STAGES/GRADES/
  STATUSES/STATE_VERSION`, Pfadaufloesung (`plan_stage.paths`), `_locked/_tmp_suffix`
  und die State-Initialisierung (`create_state`) aus `plan_stage`; `build_initial_state`
  uebersetzt `StageError` an der Brueckengrenze. API/Exceptions bleiben unveraendert.
- Doku (`docs/STAGE_BRIDGE.md`, `references/plan_stage.md`) und README nachgezogen.
- Tests: `tests/plan_stage/test_plan_stage_betrieb.py` (11 Tests).

## [0.6.4] — 2026-12-21

### Gates ehrlicher: Review-Findings ≥ high, Release-VERSION/Build, Verify-Dedupe cached-first

- `gates._review_gate` / `_plan_review_gate`: Findings mit Schwere `high|critical|blocker|error|important`
  (`[high]` in REVIEW.md, `"severity": "high"`, `severity: error` in Issues) machen das Review-Gate rot,
  auch wenn Verdict/Status `pass`/`passed` ist (Evidence `high_count`, `high_findings`).
- `_release_gate`: `.stage.json` `release.require_files` (Default `["CHANGELOG.md"]`) muessen geaendert
  sein; existiert `VERSION` im Repo, ist ein Versionsbump Pflicht; optionales `release.build_command`
  laeuft mit Timeout (`build_timeout_s`, Default `STAGE_GATE_VERIFY_TIMEOUT`) und Log `BUILD.log`
  (Evidence exit/duration/stdout_tail; exit != 0/Timeout = fail).
- Verify-Dedupe cached-first: `tools/task.py:_stage_verify_for_complete` prueft `cached_verify_pass(state)`
  VOR dem Gate-Lauf — frischer gruener verify-Eintrag wird ohne erneuten verify-Command genutzt; ein
  aktiver Grade-S-State auf `verify` zieht beim Cache-Treffer den Auto-Advance nach (Task wird done).
- understand/design: unter `strictness=enforce` Inhaltspflicht (NOTES.md nennt mind. einen deklarierten
  Pfad; DESIGN.md nennt Pfad/glob/verify); `warn` bleibt Existenz/Inhalt-Pruefung.
- `changed_paths` nutzt `git status --porcelain -uall` (untracked Dateien einzeln).
- Review-High-Erkennung kontextgenau: Finding-Zeilen brauchen Pfad/Ort (Pfad mit `/` oder
  Dateiendung `name.ext` oder `datei:zeile`; Dezimalzahlen/Versionsangaben wie `0.5%`/`v0.6.4`
  zaehlen nicht) — Formen: Pfad+Severity (`- a.py:1 [high]`), severity-first nur mit
  explizitem Marker + Pfad (`- [high] a.py:1`, `- **high**: a.py:1`, `- [high]: a.py:1`, `- **[high]** a.py:1`) oder
  Severity direkt vor Pfad (`- high a.py:1`), Tabellenzeile mit Pfad + Severity-Zelle,
  `Finding high:` / `Finding: [high]` / `Befund: [high]`; Legende/Format/Summary/Prosa ohne
  Pfad, Abkuerzungen (`z.B.`, `d.h.`, `e.g.`, `i.e.`), Dezimalzahlen/Versionen (`0.5%`,
  `v0.6.4`) und Kuerzel-/Zahlenketten mit Slash (`S/M/L`, `CI/CD`, `n/a`, `2026/12/21`,
  `0.5%/v0.6.4/0.0%`) sowie normale Prosa-Bullets mit Severity-Wort (`- Important: ... a.py`)
  zaehlen nicht; Prosa nur `Finding high:` (Doppelpunkt direkt nach Severity) oder
  `Finding: [high]`/`Befund: [high]`; JSON-Findings werden strukturiert gelesen.
  Release vergleicht Pflichtpfade exakt (kein Suffix-Match), fehlende/geloeschte Dateien sind
  kein "geaendert"; Inhaltspflicht matcht Tokens mit Pfad-/Wortgrenzen (`a.py` != `data.py`,
  Satzendpunkt `a.py.` erlaubt, `.bak` nicht); `build_timeout_s` ignoriert bool.

## [0.6.3] — 2026-12-21

### Sync plan_update→State + `stage op=update` (monoton)

- `plan_create`/`plan_update` persistieren `globs`; `plan_update` akzeptiert zusaetzlich `globs`,
  `kind` und `stage` (bool; `false` wird persistiert, `true` entfernt das Flag).
- `plan_stage/state.py:apply_update`: monotone Regeln („nur hoch") — `files`/`globs` Union (nie
  entfernen), `verify`/`goal` nur setzen wenn leer, `grade` nur hochstufen S<M<L (`stages` neu,
  `stage` bleibt), `opt_out` beendet pending/aktive States als `aborted`, done/aborted sind
  eingefroren; jede Aenderung mit History-Eintrag.
- `plan_stage_bridge.sync_stage_state`: uebernimmt Task-Aenderungen nach `plan_update` in den
  vorhandenen Stage-State (`by=sync`; Opt-out aus `is_code_task` beendet die Blockade).
- `stage op=update` (15. Op): dieselbe monotone Regel direkt auf den State
  (`files/globs/verify/goal/grade/opt_out`, mindestens eines Pflicht), BRIEFING.md-Refresh,
  Rueckgabe `changed/applied/ignored`.
- Review-Scope (`tools/review.py:_scope_fingerprint`) enthaelt jetzt `globs` — Glob-Aenderungen
  invalidieren ein gespeichertes `review_result` wie Datei-Aenderungen. `stage=true` bzw. `kind`
  wieder Code hebt ein Sync-Opt-out (`opt-out (sync)`) wieder auf (`by=reactivate`); ein manuelles
  `stage op=update opt_out=true` (`opt-out (update)`) bleibt endgueltig. Grade-Upgrade auf pending
  setzt `stage` auf die neue erste Stufe. Fehlermeldung/Doku (Ops, Tippfehler) korrigiert.
- Schema-Beschreibungen (plan_create/plan_update/stage) und Doku (docs/STAGE_BRIDGE.md,
  references/plan_stage.md) nachgezogen; Tests: neue Datei tests/test_plan_stage_update.py.

## [0.6.2] — 2026-12-21

### Task-Lebenszyklus: pending/aktiv, base_head beim Task-Start, Session-Bindung

- Status `pending` in `plan_stage/state.py` + Bridge: Code-Task-States starten `pending`, solange der
  Task nicht laeuft; `active` sind nur `current_task` und `status=in_progress` (parallele Gruppen).
  `ensure_stage_state` leitet das aus dem Plan ab (ohne lesbaren Plan bleibt es `active`).
- `activate_plan(plan_id, repo="")`: aktiviert laufende Tasks (`pending -> active`), setzt
  `base_head` auf das aktuelle HEAD (Task-Start; Legacy-`base_head`/Fingerprints werden
  nachgezogen), demotiert unberuehrte Geschwister auf `pending` (History `by=lifecycle`); idempotent.
- `plan_create`/`plan_update`/`plan_select`/`plan_complete` aktivieren und binden die Session
  (`sessions.json` + `state.session_id`) an den aktuellen Task; nach `plan_complete` wird der
  Folge-Task erst nach `auto_commit` aktiviert und gebunden. `activate`-Marker verhindert, dass
  WIP-Commits den `base_head`-Baseline verschieben (Legacy-Refresh genau einmal); `active.json`
  wird synchronisiert, beim Demoten `session_id` geleert; `plan_update` auf einen fremden Plan
  (explizites `plan_id`) biegt weder Session-Bindung noch `active.json` um (Entscheidung vor
  `update_task`, weil `_save_plan` den STATE auf den geschriebenen Plan schaltet).
- `stage`-Tool: Status-Filter kennt `pending`; Gate/Advance auf pending scheitert; `pending`
  blockiert `plan_complete` mit eigenem Text; `status_metrics` zaehlt `pending`.
- Doku nachgezogen (docs/STAGE_BRIDGE.md, references/plan_stage.md); Tests: Stage-Teilmenge 338 passed.

## [0.6.1] — 2026-12-21

### Auto-Init korrekt: Repo-Aufloesung, Pfad-Normalisierung, Opt-out, BRIEFING

- Repo-Aufloesung (`plan_stage_bridge.resolve_repo`): Argument > `task.repo` > git-Toplevel
  der deklarierten files > `cd` im verify-Command (auch mit Prefix/Quotes). Explizite Pfade
  werden expandiert/absolutiert und nur akzeptiert, wenn das Verzeichnis existiert. Bleibt
  das Repo leer, entsteht kein Stage-State (logger.warning) statt eines States, der sicher
  am implement-Gate scheitert.
- Pfad-Normalisierung (`plan_stage.gates.normalize_files`): absolute files innerhalb des Repos
  werden repo-relativ gespeichert; `_implement_gate` und `tree_fingerprint` normalisieren
  ebenfalls, sodass bestehende States mit absoluten Pfaden das Gate bestehen.
- Opt-out erweitert: `OFF_KINDS` enthaelt zusaetzlich `review`, `plan`, `report` (die
  Template-Review-Tasks a4/dc4/s4 bekamen bisher einen M-State ohne Aenderung im Repo).
- Legacy-Reparatur: aktive States werden bei `ensure_stage_state` normalisiert (repo/files,
  base_head nachgezogen, `gate_fingerprint` neu berechnet, History-Eintrag `by=repair`),
  solange kein repo-abhaengiges Gate (implement/verify/review/release) gruen ist; ein
  fehlendes `BRIEFING.md` wird fuer bestehende States ergaenzt.
- `BRIEFING.md` wird beim Anlegen des States in den Task-Ordner geschrieben und nach einer
  Reparatur neu erzeugt.
- Referenz/Doku nachgezogen: `references/plan_stage.md` (Auto-Init, Opt-out) und
  `docs/STAGE_BRIDGE.md` (API: `resolve_repo`, `normalize_files`).
- Tests: Stage-Teilmenge 326 passed.

## [0.6.0] — 2026-12-20

### Stage-Gate ist Teil von plan_follow (Phase 2)

Der frueher eigenstaendige agentiker-stage steckt jetzt als Paket `plan_stage/` in
plan_follow. Ein Plugin, ein Tool-Set (40 Tools), ein State-Owner — die Bruecke aus 0.5.67
bleibt als Kompatibilitaetsschicht (`plan_stage_bridge.py`) erhalten.

- `plan_stage/` uebernommen: state/gates/hooks/brief/paths/tool (14 Ops, unveraendert) mit
  eigenen Tests unter `tests/plan_stage/`.
- Registrierung: Tool `stage` (toolset plan_follow) + Hooks `pre_verify` und `subagent_stop`;
  Stage-Banner/Nudge/Stale-Markierung/REVIEW.md-Nonce laufen ueber plan_hooks-Wrapper
  (ein Handler je Event). Manifest: 40 Tools, 6 Hooks.
- Session-Bindung: plan_create/plan_update binden den Stage-State an die plan_follow-Session
  (sessions.json + state.session_id); load_active nutzt die Bindung vor dem active.json-Pointer.
- Verify-Dedupe: plan_complete(auto_verify=true) nutzt bei Tasks mit Stage-State das Gate —
  ein verify-Lauf pro Befehl (frischer verify-Gate-Eintrag wird wiederverwendet, ein State
  auf Stufe verify wird direkt durch das Gate gefahren).
- Review-Dedupe: das Stage-Review-Gate akzeptiert plan_follow `review_result=pass`
  (Scope-geprueft); der REVIEW.md-/Nonce-Pfad gilt nur noch ohne gespeichertes review_result.
- Hook-Fix: der pre-commit-Hook reicht GIT_*-Variablen (GIT_INDEX_FILE) nicht mehr an pytest
  weiter und liest FAILED/ERROR aus stdout+stderr (vorher „0 Test(s) fehlgeschlagen" trotz
  echter Fehlschlaege).
- Tests: volle Suite gruen (2380+ passed, 7 skipped); Schema-Audit 40 Tools, 46.261 Zeichen.

## [0.5.67] — 2026-12-20

### Stage-Bruecke (Phase 1): plan_follow erzeugt und erzwingt den agentiker-stage-State

Entscheidung (2026-12-20): Stage-Gate soll bei jeder Code-Arbeit laufen, ohne dass der Agent
den Start vergisst. Der Trigger sitzt jetzt in plan_create/plan_complete. Vertrag:
`docs/STAGE_BRIDGE.md`; Modul: `plan_stage_bridge.py`.

- Auto-Init: `plan_create` legt fuer Code-Tasks den Stage-State im Format des
  agentiker-stage-Plugins an (`plugin-data/agentiker-stage/<plan_id>/<task>/state.json`,
  Version 1, atomar unter `.lock`); `plan_update` holt das nach, wenn ein Task erst durch
  `verify` zur Code-Arbeit wird. Opt-out: `kind` in docs/documentation/research/analysis/spec/ops
  oder `stage: false` am Task (wird persistiert; fehlt das Feld, ist Stage an).
- Grade: 1:1-Port des Mappings aus stage (kind/review_profile -> S/M/L).
- `plan_complete` verweigert den Abschluss, solange ein aktiver Stage-State fuer (plan_id, task_id)
  existiert oder die State-Datei nicht lesbar ist; die Meldung nennt den naechsten stage-Op.
- `[PLAN]`-Banner zeigt eine Stage-Zeile (`Stage: [STAGE i/n stufe] gate: ... | naechster: op=...`)
  im Task-Header; ein kaputter State wird sichtbar gemeldet, nicht still versteckt.
- Bridge-Fehler bei plan_create/plan_update blockieren den Plan nie: sie stehen als
  `stage_bridge_warnings` in der Antwort.
- Tests: tests/test_plan_stage_bridge.py (95), test_plan_stage_autoinit.py (11),
  test_plan_stage_block.py (7), test_plan_stage_banner.py (9); bestehende Gate-/Verify-Tests
  nutzen jetzt `stage: false` (Opt-out). Suite: 2222 passed, 7 skipped.

## [0.5.66] — 2026-12-19

### auto_verify_task: PATH um User-Bin-Verzeichnisse ergänzt (P0-Stage-Gate-Pilot, m1-verify-path)

Der Gateway-Prozess (systemd) hat eine minimale PATH — `~/.cargo/bin` fehlt dort. Ein Verify wie
`cargo test` endete deshalb mit exit 127, obwohl derselbe Befehl in der Login-Shell läuft.

- `tools/auto.py`: `_verify_env()` ergänzt die PATH des Verify-Subprozesses um existierende
  `~/.cargo/bin`, `~/go/bin`, `~/.local/bin`, `~/bin`; bestehende Einträge bleiben vorn, keine
  Duplikate. `auto_verify_task` übergibt die Umgebung an `Popen`.
- Tests: `tests/test_p0_verify_path.py` (3 Tests: Ergänzung, kein Duplikat, Integration mit Tool
  im User-Bin). Repro vorher exit 127, nachher exit 0; Suite: 2100 passed, 7 skipped.

## [0.5.65] — 2026-12-13

### Verify-Timeout konfigurierbar (Befund R16-D1, aus Welle 4)

Der feste 120-s-Timeout für Verify-Kommandos war zu knapp: die volle
plan_follow-Suite braucht 60–85 s, unter paralleler Last lief ein Verify
sporadisch in den Timeout und meldete `exit_code: None` statt eines echten
Ergebnisses (ein `plan_complete` schlug fehl, obwohl die Suite grün war).

- Default ist jetzt **300 s**, überschreibbar per `PLAN_FOLLOW_VERIFY_TIMEOUT`
  (Sekunden). Ungültige oder nicht-positive Werte fallen mit einer Warning auf
  300 s zurück.
- Ein explizites `timeout=` eines Aufrufers gewinnt weiterhin.
- Bewusst keine neue Schema-Property: das eager-Schema liegt bei 6.698 von
  7.000 Zeichen, eine Env-Variable kostet keine Tokens pro Turn.

Tests: `tests/test_r16_welle5.py` (4 Tests). Suite: 2097 passed, 7 skipped.

## [0.5.64] — 2026-12-13

### Bug-Hunt Runde 16, Welle 4 — die 20 P3-Befunde

**Session-Register (A3–A6)**
- Der Eintrag wird über `mkstemp` + `fsync` + `os.replace` mit 0600 geschrieben; ein
  fester tmp-Name liess parallele Schreiber derselben Session zu ~40 % scheitern, und
  die Datei mit der Session-ID im Klartext war 0664 (A4/A6).
- `forget_plan` hat jetzt Aufrufer: `plan_abort` (Ganzplan), `plan_delete`, `plan_archive`
  räumen den Registereintrag auf (A5).
- `_register_own_plan` trägt ohne Session-Kontext (Thread/CLI, `scope_key() == ""`) keinen
  Besitz mehr ein — die frische UUID machte den eigenen Plan 180 min „fremd" (A3).

**Task/Auto (B10–B14)**
- `auto_retry` wird typisiert (`int`) und meldet bei Unsinn eine Fehlerbox statt TypeError.
- `plan_todo` liefert je Item ein Ergebnis; ein `completed` auf einem nicht-current Task
  war vorher ein stilles „✅ Success" ohne Wirkung.
- Parallel-Gruppen werden natürlich sortiert (`g2` vor `g10`).
- `create_compound_task` legt kein `echo`-verify mehr an, das nie fehlschlagen kann.
- `PlanConflictError` wird am Tool-Rand als Fehlerbox ausgegeben statt als Traceback.

**Hooks/Coordination (C3–C7)**
- Session-Heartbeat höchstens alle 60 s statt bei jedem Modell-Call (vorher ~2,7 ms
  blockierende IO pro Turn); das 60-Minuten-Fenster aus R15-A4 bleibt.
- `notifications.json` wird beim Session-Cleanup mit aufgeräumt (Posteingänge toter
  Sessions, alte gelesene nach 7 Tagen) — vorher gab es weder TTL noch Pruning.
- TTS-Legacy-Dedupe ist plan-scoped; ein Plan unterdrückte die Meldung jedes weiteren.
- Der Banner kennt den Review-Zustand `stale` (Gate blockte, Banner schwieg).
- `since` eines Locks bleibt beim Renew stehen (es ist der Beginn der Haltung).

**Dashboard/MCP (C8–C13)**
- Prefix-Fallback liefert nur noch einen eindeutigen Treffer mit passender `plan_id`,
  sonst 404 (vorher HTTP 200 mit fremdem Plan); 500-Antworten nennen keinen absoluten Pfad.
- MCP antwortet nicht mehr auf Notifications (keine `id: 0`-Antwort) und meldet Parse-Fehler
  im stdio-Transport als `-32700` statt zu schweigen.
- Quarantäne-Namen für korrupte Koordinations-Dateien sind eindeutig (Sekunde + PID + Zähler).
- `sha1(usedforsecurity=False)` für den Scope-Fingerprint (FIPS-sicher, Format unverändert).

Tests: `tests/test_r16_welle4.py` (23 Tests). Suite: 2093 passed, 7 skipped.

## [0.5.63] — 2026-12-13

### Bug-Hunt Runde 16, Welle 3 — paralleles Task-Modell

Vier Befunde, alle im selben Zyklus; jeder Fix ist per Mutantenprobe abgesichert
(Fix herausgenommen → Tests rot):

- **Gruppen-Aktivierung respektiert Status (R16-B4).** `_activate_group` setzt nur noch
  `pending` → `in_progress`. Vorher bekam JEDER Task der Gruppe den Status: ein
  abgebrochener wurde wiederbelebt (das R15-B4-Gate war damit umgehbar), ein bereits
  erledigter liess sich doppelt abschliessen.
- **Keine offene Arbeit ohne `current_task` (R16-B3).** Drei Lücken geschlossen:
  `create_plan` aktiviert die erste Gruppe mit offener Arbeit (eine leere erste Gruppe
  liess den Plan ohne current_task zurück), `plan_update(parallel_groups=…)` aktiviert
  nach dem Ersetzen, und `_advance_parallel_group` überspringt Gruppen ohne offene Tasks
  statt sie zu „aktivieren". Bleibt offene Arbeit ohne Gruppenzuordnung, zieht linearer
  Advance weiter statt still „done" zu melden.
- **Eine Definition offener Arbeit (R16-B5).** `_open_task_ids`: `blocked` zählt offen
  (vorher meldete so ein Plan „done"), expandierte Compound-Container zählen nicht mehr
  (vorher dauerhafter `stalled`-Selbstbezug nach dem letzten Subtask).
- **Abbruch des current Task zieht weiter (R16-B7).** `plan_update(status="aborted")` und
  `plan_todo(cancelled)` liefen in den R13-22-Deadlock (Plan bleibt auf dem abgebrochenen
  Task, der Rest unerreichbar). Sie nutzen jetzt denselben Advance wie `abort_plan`.

Zwei Bestandstests hielten altes Verhalten fest und wurden bewusst angepasst
(`test_group_sets_all_tasks_in_progress`, `test_parallel_groups_missing_status_gets_default`).

Tests: `tests/test_r16_welle3.py` (9 Tests). Suite: 2070 passed, 7 skipped.

## [0.5.62] — 2026-12-13

### Bug-Hunt Runde 16, Welle 2 — Gate-Rendite und Commit-Sicherheit

Sechs Befunde, jeder mit Regressionstest:

- **`drift_detected` rendert rot.** `_fmt._FAILURE_STATUS` kannte den Status nicht, den
  `plan_verify` bei ungeplanten Änderungen zurückgibt — das Panel meldete „✅ Success"
  (R16-C1).
- **`plan_git_status` aggregiert.** Der Tool-Status war hartkodiert `ok`; ein Repo mit
  `fatal: not a git repository` rendert jetzt `error`/`partial`, wie `plan_git_push`
  es mit denselben Daten schon tat (R16-C2).
- **`auto_verify` läuft mit `pipefail`.** `false | cat` war „passed", weil nur der
  Exit-Code des letzten Pipeline-Glieds zählte. Jedes `pytest -q | tail -20` war damit
  strukturell grün (R16-B8). **Verhaltensänderung:** Pipeline-Verifies können jetzt rot
  werden; wer die Maskierung braucht, sagt `set +o pipefail` explizit.
- **`status="stalled"` wird zurückgesetzt.** Blieb der Plan-Status nach einem Stall
  stehen, meldete die letzte fertige Task „Fehlgeschlagen", und Auto-Commit/Drift/TTS
  (Gating auf `completed`) fielen still aus (R16-B6).
- **`create_plan` schreibt ins Session-Register.** Bisher nur `set_active_plan` und
  `plan_for_write`; ein frisch angelegter Plan war nach einem Reload weg, sobald eine
  parallele Session den Index-Anker hielt (R16-A2).
- **Register-Adoption prüft Fremdbesitz.** Disk-Scan und fts5-Spiegel prüften ihn, das
  Register war die letzte Lücke — eine Session adoptierte den Plan einer anderen lebenden
  Session und wurde Co-Owner in `sessions.json` (R16-A1).

Tests: `tests/test_r16_welle2.py` (8 Tests) plus angepasster Pipe-Test in
`test_auto_verify_pytest.py`. Suite: 2061 passed, 7 skipped.

## [0.5.61] — 2026-12-13

### Bug-Hunt Runde 16, Welle 1 — P1: Truthiness-Gate und files-Normalisierung

Zwei Befunde, beide vor dem Fix im Frischprozess reproduziert:

- **Boolean-Flags per Truthiness.** `plan_complete` las `skip_review`, `auto_verify` und
  `auto_commit` mit `args.get(..., False)`. `bool("false")` ist `True`: `skip_review="false"`
  öffnete das Review-Gate (gemessen „⛔ Review verweigert" ohne Flag → „✅ completed" mit
  String), `auto_commit="false"` committete. Jetzt läuft alles durch `_as_bool` — dieselbe
  Semantik wie `p0_review` seit 0.5.59. Dieselbe Klasse zusätzlich geschlossen in
  `plan_git_sync` (`push`, hätte gepusht), `plan_todo` (`merge`, ein Read-Aufruf landete im
  Schreibpfad) und `plan_list` (`include_archived`).
- **`files` verbatim gespeichert.** `create_plan` übernahm `files` unverändert; ein
  String-`files` wurde beim Auto-Commit zeichenweise an `git add` gegeben, und das "." in
  `"src/a.py"` staged den ganzen Worktree — eine `.env` landete im Commit (Beweis-Commit im
  Scratch-Repo). `create_plan` (inkl. `subtasks`) und `normalize_tasks` normalisieren jetzt
  über `_as_str_list` wie `update_task` seit 0.5.58. `_commit_in_repo` weist Pathspec-Magic
  (`*`, `:(glob)…`), `:` und `.` ab, statt den Baum zu stagen; `add_failures` nennt den Grund.

Tests: `tests/test_r16_welle1.py` (11 Tests gegen ein echtes Mini-Repo). Suite: 2053 passed,
7 skipped. Neues `scripts/version_check.py` prüft VERSION/plugin.yaml/pyproject/CHANGELOG.

## [0.5.60] — 2026-12-13

### Session-Register — der eigene Plan überlebt Reload und Neustart

Gemessen am 2026-12-12: Die Deploys einer parallelen Session luden das Plugin-Modul neu,
damit war `STATE.active_plan` weg. Die Recovery griff zum neuesten fts5-Spiegel — der
gehörte der anderen Session —, der Besitz-Check verwarf ihn, und diese Session meldete
„No active plan", obwohl ihr Plan offen war. `plans_index.json` hat dasselbe Problem: er
zeigt auf die zuletzt schreibende Session.

Neu (`tools/session_register.py`): Jede Session merkt ihren Plan in
`SHARED_DIR/session_plans/<sha256(session)>.json`. `_get_active_plan` fragt dieses
Register **vor** Index und fts5-Spiegel; die Auflösung ist exakt und braucht keine
Fremdbesitz-Prüfung — die Datei ist per Definition meine. Geschrieben wird in
`set_active_plan` (plan_create, plan_select, Recovery) und beim Wechsel in
`plan_for_write`; `recover=False` (Banner) liest, ohne zu adoptieren und ohne Locks.

Adoptiert wird nur, wenn `current_task` gesetzt ist und der Status nicht
`aborted`/`archived`/`completed` lautet — ein abgebrochener Plan wird nicht wiederbelebt.
Einträge altern nach 14 Tagen und werden beim Schreiben aufgeräumt (höchstens einmal pro
Stunde). Kein Session-Kontext (`scope_key() == ""`) heißt: kein Register, altes Verhalten.

Der Dateiname ist ein Hash; der Inhalt muss zur Session passen, sonst wird der Eintrag
ignoriert — eine wiederverwendete Session-ID darf keinen fremden Plan liefern.

Tests: `tests/test_r16_session_register.py` (12). Rotprobe: Register-Stufe deaktiviert →
3 Recovery-Tests rot. `conftest` leert das Register zwischen Tests (ein Test setzt
`HERMES_SESSION_ID` prozessweit, sonst leckt seine Bindung in den nächsten). Volle Suite:
2041 passed, 8 skipped.

## [0.5.59] — 2026-12-12

### Bug-Hunt Runde 15, Fixwelle 5 — offene Reste (C14–C17, B17)

Abschluss der Runde: die vier Randbefunde und die eine bewusst offen gelassene
Designfrage.

**C15 — Pfad-Traversal in der Dashboard-API (Sicherheit).** `GET
/api/plugins/plan-follow-dashboard/plans/{plan_id}` setzte die ID ungeprueft zu
`plans_dir / f"{id}.json"` zusammen und suchte danach per `glob(f"{id}*.json")`:
`../../…/x` las jede JSON-Datei auf dem Host, ein Symlink im Plans-Ordner
reichte ebenfalls. Zusaetzlich war das Verzeichnis auf `~/.hermes/plans`
hartkodiert und ignorierte `PLAN_FOLLOW_PLANS_DIR` bzw. ein gepatchtes
`plan_core.PLANS_DIR`. Neu: `_SAFE_PLAN_ID` (nur `[A-Za-z0-9._-]`, kein `..`),
`_safe_plan_path()` mit `resolve()`-Containment-Pruefung (Ausbruch → 404) und
`_get_plans_dir()` in dieser Reihenfolge: Env-Var → geladenes `plan_core.PLANS_DIR`
→ Default.

**C16 — MCP-Aufrufweg.** `python3 -m plan_follow.mcp_server` stand als einziger
Weg in der Doku, funktioniert aber nur mit gesetztem `PYTHONPATH`/cwd. Der
Server selbst ist gesund (stdio-`initialize` liefert `serverInfo.version` aus
`VERSION`); die Doku nennt jetzt zuerst den direkten Dateiaufruf. Ein
Regressionstest startet den Server als Subprozess und prueft den Handshake —
damit faellt ein stiller Bruch des Einstiegs sofort auf.

**C14 — GitHub-Sync war nicht idempotent.** `sync_to_github` rief fuer jeden
Task bedingungslos `gh issue create`; jeder zweite Lauf erzeugte ein komplettes
Duplikat-Set. Neu: Body enthaelt den Marker
`<!-- plan-follow-key:<plan_id>:<task_id> -->`, ein `gh issue list`
(`--label plan-follow --state all`) indexiert vorhandene Issues einmal, danach
`gh issue edit` statt `create`. Schlaegt das Listing fehl, faellt der Sync auf
das alte Verhalten zurueck (create) statt abzubrechen; das Ergebnis meldet
`created` und `updated` getrennt.

**B17 — Review galt fuer immer.** Ein gespeichertes `passed` blieb gueltig,
auch wenn danach Dateien ergaenzt oder `verify` umgestellt wurden — der Task
war damit ohne Pruefung des neuen Umfangs freigabefaehig. Neu: `review_result`
traegt `scope` (sha1 ueber `files`+`verify`+`review_profile`), `is_review_passed`
vergleicht ihn, `get_task_review_state` meldet `stale`, und `update_task`
verwirft ein vorhandenes Review-Ergebnis, sobald sich der Umfang aendert.
Ergebnisse ohne `scope` (aeltere Plaene) bleiben gueltig.

**C17 — bewusst nicht geaendert.** Der Env-Var-Name `HERMES_PLUGIN_HOST_PROCESS`
ist im Host real und war zum Fundzeitpunkt korrekt; ein Umbenennen haette nur
Risiko ohne Nutzen. Im Hunt-Store als `fixed/INFO` vermerkt.

**Tests:** 13 neue in `tests/test_r15_welle5.py` (Traversal inkl. Symlink-Ausbruch,
echter MCP-stdio-Handshake, idempotenter Sync mit drei Laeufen, Scope-Invalidierung).
Drei Bestandstests in `tests/test_plan_sync.py` mocken `_fetch_plan_issues` mit.

## [0.5.58] — 2026-12-12

### Bug-Hunt Runde 15, Fixwelle 4 — Decompose/Roadmap, Persistenz, Randmodule

Letzter Block der Runde: 6 P2 und 8 P3-Befunde (Sammel-Findings aufgeloest).

**Subtask-Dependencies blockierten die Substructure (R15-C1).**
`expand` haengte jedem promoteten Subtask den Parent als `depends_on` an — der
Parent ist danach `in_progress` und damit nie `completed`. Nach dem Abschluss des
ersten Subtasks war kein weiterer "ready", der Cursor sprang aus der Gruppe heraus,
alle restlichen Subtasks blieben ewig `pending`. Neu: der erste Subtask erbt die
Dependencies des Compounds, Folgesubtasks haengen am Vorgaenger; die promoteten
Subtasks werden direkt hinter den Compound einsortiert, und ein expandierter
Compound gilt nicht mehr als Kandidat fuer `_advance_linear`.

**`collapse` setzte den Cursor auf den abgeschlossenen Compound (R15-C2)**, und der
Zaehler meldete nicht-promotete Subtasks als entfernt (R15-C11). Neu: bei
`completed`/`aborted` sucht `collapse` den naechsten offenen Task (oder laesst
`current_task` leer) und meldet `len(expanded_ids)`.

**`expand` eines abgeschlossenen Compounds oeffnete ihn still wieder (R15-C12)** —
jetzt `status: error` mit Hinweis auf `plan_update(status='pending')`.
`create_compound_task` vergibt kollisionsfreie IDs statt `ct{len+1}` (R15-C13).

**Auto-Advance uebersah `in_progress`-Tasks (R15-C3).** Ein bereits laufender Task
(z. B. aus einer Parallel-Gruppe) galt nicht als "naechster"; `next_task` wurde
`None` bei offener Arbeit. Neu: `pending` und `in_progress` sind gleichrangig.

**`plan_todo` ignorierte `cancelled` still (R15-C5)** und `update_task` kannte gar
kein `status`-Feld — deshalb waren auch `in_progress`/`pending` No-ops. Neu:
`_SETTABLE_STATUSES = (pending, in_progress, aborted, blocked)` (Abschluss bleibt
dem Gate-Pfad vorbehalten), `cancelled` wird auf `aborted` abgebildet, und
`_validate_changes` weist unbekannte Werte mit Klartext ab.

**Roadmap-Handler starb mit `AttributeError` (R15-C6)**, sobald eine `blocked`-Phase
auf eine geloeschte Phase zeigte: `_get_phase(...).get(...)` ohne `or {}`. Und
`edit-phase` schrieb `status`/`priority` unvalidiert ins YAML (R15-C7) — jetzt
laufen beide durch `_update_phase_status` bzw. `VALID_PRIORITIES`.

**`validation.py` war worktree-blind (R15-C9 / R14-Restfall).** `.git` ist im
Worktree eine Datei; `isdir` uebersprang die Branch-Konventionspruefung still.
Jetzt `os.path.exists` wie in `tools/auto._is_git_repo`.

**Persistenz-Robustheit (R15-A6..A9).** Eine korrupte `sessions.json` wurde still
als `{}` gelesen und beim naechsten Write persistiert (Session-/Lock-/Notification-
Verlust) — jetzt Quarantaene nach `*.corrupt-<ts>` plus `fsync` vor `os.replace`.
`plan_write_lock` validiert die `plan_id` **vor** dem Lock-Pfad (kein `*.lock`
ausserhalb `PLANS_DIR`), und ein alter Lock auf eine lebende, aber nicht-Python-PID
(PID-Reuse nach Reboot) gilt als Leiche statt jeden Write 5 s zu blockieren.
`stat()` im Recovery-Sort-Key ist abgesichert (baumelnder Symlink), und
`_write_json_atomic` legt den Zielordner an.

**Session-Maps, Slot-Leak, Notification-IDs (R15-A10/A11/A14).** `on_session_finalize`
gibt jetzt `_snapshots`, `_hook_cache`, `_epilogue_shown` und die TTS-Maps frei;
der State-Getter legt keine leeren Slots mehr an; Notification-IDs sind kurze UUIDs
statt `len+1` (kollidierte nach einem Drain).

**Validierung/Randmodule (R15-B9..B18).** Unbekanntes `review_profile` wird beim
Update abgewiesen; `due="heute"` ist nicht mehr ab Mitternacht ueberfaellig (Frist
gilt bis Tagesende); `plan_review_save_result` verlangt `status` (kein Default
"passed" mehr); `plan_delete` deregistriert nur die eigene Session; `git_stash`
zaehlt Stashes statt eines lokalisierten Strings; `p0_review="false"` als String
schaltet den Peer-Review-Task wirklich ab; die Progress-Zeile rendert nach Status
statt nach Index; untracked Verzeichnisse (`dir/`) sind kein Drift, wenn sie
erlaubte Dateien enthalten.

**Bewusst offen (dokumentiert):** R15-B17 (ein Review bleibt nach Scope-Wachstum
gueltig) braucht eine Designentscheidung zur Review-Signatur und bleibt im
Hunt-Store offen.

**Tests:** 26 neue in `tests/test_r15_welle4.py` (echte git-Repos/Worktrees,
PID-Reuse via `sleep`-Kindprozess). Vier Bestandstests auf die neue Semantik
umgestellt (`test_plan_decompose` Expand/Collapse, `test_validation` Worktree-Check).

## [0.5.57] — 2026-12-12

### Bug-Hunt Runde 15, Fixwelle 3 — Session-Isolation

Schliesst die fuenf P2-Befunde aus dem Session-/State-Bereich. Der rote Faden war
ein prozessglobaler Zustand, der pro Session gelten muss.

**`get_session_id()` vererbte die Session des Main-Threads an fremde Threads (R15-A1).**
`session_scope.runtime_session_id()` liefert im fremden Thread absichtlich `""`;
danach fiel die Funktion auf den prozessweiten `STATE.session_id` zurueck — genau
die zuletzt gesehene ID des Main-Threads. Ein Gateway-Worker, MCP- oder Tool-Thread
schrieb damit `sessions.json`, Locks und Drift-Zustand unter einer fremden Session.
Neu: Fremde Threads bekommen eine **thread-lokale** ID (`threading.local()`), stabil
pro Thread; `STATE.session_id` gilt nur fuer den Main-Thread. `reset_session_id()`
leert beides.

**Housekeeping loeschte den Besitz-Marker einer anderen Session (R15-A2).**
`_do_coordination_housekeeping` holte `plan_id`/`goal` aus dem Kontext-Slot, die
Session-ID aber aus dem Hook-Payload. Passte beides nicht zusammen (fremder Thread:
Slot leer), wurde `plan_id=""` in den Eintrag der *arbeitenden* Session geschrieben —
Banner leer, `get_current_task_fresh` liefert `None`, `index_owner` gibt den Plan
frei. Neu: es werden nur bekannte Felder geschrieben, und `update_session` hat eine
Semantik (`None` = nicht anfassen, `""` = bewusst loeschen).

**`_update_plans_index` war ein ungelockter Read-modify-write (R15-A3).**
Zwei gleichzeitige Plananlagen sahen beide einen freien Index; der letzte Write
gewann, der Recovery-Anker des Verlierers war weg — und beim naechsten Start
adoptierte die Verlierer-Session den Plan der anderen. Neu:
`plans_index_lock()` (fcntl.flock auf `.plans_index.lock`) um Lesen+Schreiben, und
der eigene Plan wird **vor** dem Anker in `sessions.json` registriert, damit die
Besitz-Pruefung auch beim ersten Schreiber greift.

**Heartbeat hing an der Banner-Frequenz (R15-A4).**
`_do_coordination_housekeeping` lief erst hinter dem Frequenz-Gate, `last_seen`
wurde also nur alle vier Turns erneuert. Ein langer Turn (Build, Review, Subagent)
sprengte das 60-Minuten-Fenster: die lebende Session galt als tot, ihr Plan wurde
adoptierbar. Neu: Housekeeping laeuft jeden Turn (vor dem Gate); Sessions tragen
ihre `pid`, und `cleanup_stale_sessions` laesst lebende Prozesse bis zu 12 h stehen
(Gnadenfrist 180 min, `max_age_minutes<=0` raeumt weiterhin alles). TTL fuer
`index_owner`/`SESSION_STALE_MIN` von 60 auf 180 Minuten.

**Drift-Dedupe war prozessweit (R15-A5).**
`_drift_reported` war ein Tupel fuer den ganzen Prozess — Session B mit derselben
Drift-Liste (gleiches Repo!) traf die Signatur von A und sah die Warnung nie. Neu:
`dict[str, tuple]` je Session, geraeumt in `on_session_finalize`.

**Mitgenommen (R15-A12, P3):** der Index-Kollisionshinweis lief als roher
`STATE.drift_warnings.append()` in den Scope der zuletzt schreibenden fremden
Session; jetzt `record_drift_warning()` (setzt Scope, dedupliziert).

**Tests:** 15 neue in `tests/test_r15_welle3.py`. Fuenf Bestandstests auf die neue
Semantik umgestellt (Sessions ohne `pid` gelten nach Alter als stale, `index_owner`
mit 200 statt 90 Minuten); `conftest`/`test_hooks` resetten `_drift_reported` als
dict.

## [0.5.56] — 2026-12-12

### Bug-Hunt Runde 15, Fixwelle 2 — Datenintegritaet

Schliesst die sechs Datenintegritaets-Befunde aus Runde 15 (Session `722f9d7a-adb`).

**`auto_verify` lief im Prozess-cwd statt im Plan-Repo (R15-B19).**
Ein verify mit relativen Pfaden (`pytest tests/...`) scheiterte mit pytest exit 4
„no tests ran", obwohl das Kommando im Repo gruen laeuft. Neu:
`auto_verify_task(verify_cmd, timeout=120, cwd=None)` plus `plan_verify_cwd(plan)`
(`plan.repo`, sonst erstes `plan.repos`, nur bei existierendem Verzeichnis).
`plan_complete` und `plan_todo` reichen das Verzeichnis durch; ein fehlender
Repo-Pfad faellt mit Warnung auf den Prozess-cwd zurueck.

**`plan_update` schrieb kaputte Strukturen (R15-B8).**
`files="src/main.py"` wurde zeichenweise gespeichert — `auto_commit` iterierte
danach ueber die Buchstaben und staggte per `git add -- .` den ganzen Worktree.
`files`/`depends_on` werden jetzt auf Listen normalisiert (`_as_str_list`), andere
Typen weist `_validate_changes` mit Klartext ab.

**`plan_update(parallel_groups=…)` erzeugte unlesbare Plaene (R15-B2).**
Ein Gruppen-Dict ohne `status` liess `plan_current`, `plan_complete` und
`plan_verify` mit `KeyError 'status'` sterben, waehrend `plan_validate` „valid"
meldete. Neu: Struktur- und ID-Validierung in `_validate_changes` (tasks-Liste,
existierende Task-IDs, Status aus `pending|in_progress|completed|aborted`),
`status` default `pending` beim Schreiben, und `group.get("status")` an allen
Lesestellen (`_advance_parallel_group`, `_format_progress`).

**Dangling `depends_on` liess den Plan stumm „fertig" werden (R15-B5).**
`_advance_linear` fand keinen Nachfolger, meldete `status="completed"` mit
`next_task=None`, und `plan_current` antwortete „No active plan. Use
plan_create()" — mitten in offener Arbeit. Neu: bleiben `pending`/`in_progress`
Tasks uebrig, setzt der Plan `status="stalled"` mit `stall_reason` (offene Tasks
+ unerfuellbare Dependencies), `complete_task` liefert `status="stalled"` plus
Klartext, `plan_current` erklaert die Blockade, und `stalled` zaehlt in `_fmt`
als Fehlerzustand. `plan_update` weist unbekannte `depends_on`-IDs ab.

**Abgebrochene Tasks in `parallel_groups` waren wieder abschliessbar (R15-B4).**
`_find_next_in_group` behandelte `aborted` wie `pending`; der Task wurde wieder
current und `plan_complete` setzte ihn auf `completed` — der Abbruch verschwand
spurlos. Neu: nur `pending`/`in_progress` sind offen, `complete_task` verweigert
`aborted`-Tasks mit Klartext-Hinweis, und eine Gruppe ohne offene Tasks wird
`aborted` (nicht `completed`) geschlossen.

**`git_sync` committete fremdgestagte Dateien (R15-B3).**
R13-21 war nur in `_commit_in_repo` gefixt; der zweite Pfad rief
`git commit -m …` ohne Pathspec und nahm mit, was eine andere Session gestaged
hatte — und pushte es. Neu: Pathspec-Commit (`git commit … -- <files>`),
`git diff --cached -- <files>`, kein Commit bei fehlgeschlagenem `git add`, kein
Commit/Push bei leerer `files`-Liste (Status `skipped` mit Hinweis).

**Tests:** 24 neue Regressionstests in `tests/test_r15_welle2.py` (echte
Bare-Origins fuer die git_sync-Faelle), ein Welle-1-Test auf die neue
`auto_verify_task`-Signatur angepasst.

## [0.5.55] — 2026-12-12

### Bug-Hunt Runde 15, Fixwelle 1 — Gates zu, stille Erfolge weg

Runde 15 (Session `722f9d7a-adb`) fand 49 Einzelbefunde, davon 1× P1, 22× P2. Diese
Welle schließt alle Gate- und Erfolgsmeldungs-Befunde; Datenintegritaet,
Session-Isolation und die Randmodule folgen in Wellen 2–4.

**P1 — Review-Gate war fail-open.**
`validate_review_result` normalisierte Severities nur gegen
`error|warning|suggestion` und machte aus allem anderen `warning`. `plan_peer_review`
vergibt aber selbst `critical`/`important`/`cosmetic` — ein kritisches Finding
(SQL-Injection) erzeugte damit `passed=True`, und `plan_complete` oeffnete das Gate
ohne Review. Neu: `_SEVERITY_MAP` (critical|blocker|high|important → error,
cosmetic|low|info|note → suggestion), case-insensitiv, **unbekannte Severity →
`error` (fail-closed)**. Zusaetzlich wird `issues` als einzelnes dict gewrappt
statt verworfen, und ein ungueltiger Typ ergibt einen `parse`-Fehler statt `[]`.

**Zweiter Schreibpfad geschlossen: `plan_todo` umging das Review-Gate.**
`plan_todo(status="completed")` rief `plan_core.complete_task` direkt auf. Jetzt
laeuft derselbe Gate- und Verify-Pfad (`_complete_with_gates`): Review muss
bestanden sein, ein vorhandener verify-Command muss gruen sein. Tasks ohne
verify-Command bleiben abschliessbar (Ops-Tasks).

**`plan_verify` meldet keine Pruefung mehr als „clean".**
Der Handler nutzte `check_drift()` (nur die Dateiliste). Ohne Git-Repo kam
`checked=false` heraus und das Panel sagte trotzdem „Keine ungeplanten
Aenderungen". Jetzt entscheidet `check_drift_report()`; `checked=false` ergibt
`status="unchecked"` mit Grund und Repos, und `unchecked` zaehlt in `_fmt` als
Fehlerzustand.

**Git-Panels melden keinen Erfolg mehr, wenn nichts passierte.**
`plan_git_push`/`plan_git_sync` behandelten nur `failed/error/cancelled` als
Fehler — ein Lauf, in dem jedes Repo als `skipped` („No .git in repo") durchfiel,
erschien gruen. Neu: `_git_aggregate_status()` (alle Repos uebersprungen → `error`,
Mischung → `partial`, mindestens ein Erfolg → `ok`) plus Klartext-Hinweis
„Kein Repo mit .git gefunden". `plan_git_stash`/`plan_git_branch`/`plan_git_tag`
hatten gar keinen Aggregat-Status und nutzen jetzt dieselbe Funktion.

**`_fmt._FAILURE_STATUS` deckte nur 7 Statuswerte ab.**
`plan_time(status)` mit `not_found` und `plan_lock(unlock)` mit `not_holder`
rendeten ein gruenes „✅ Success"-Panel. Die Liste umfasst jetzt alle
Fehlerstatus, die die Produktion zurueckgibt (`not_found`, `not_holder`,
`not_locked`, `invalid_status`, `review_files_missing`, `coverage_failed`,
`coverage_unmeasured`, `degraded`, `timeout`, `denied`, `missing`, `expired`,
`unchecked`). `skipped` bleibt bewusst gruen — ein uebersprungenes Einzel-Repo ist
kein Fehler.

**MCP meldete `success: true` fuer gescheiterte Operationen.**
`create_plan_from_mcp` verpackte jeden Handler-String als Erfolg (auch
„❌ Template-Fehler"). Erfolg wird jetzt am Zustand gemessen: ein neuer Plan in
`list_plans` vor/nach dem Aufruf. `set_plan_status` wertet das Ergebnis von
`complete_task` aus und akzeptiert nur bekannte Statuswerte
(`_MCP_TASK_STATUSES`) statt beliebige Strings in die Plan-Datei zu schreiben.

**Nebenbefund (erfasst, Welle 2):** `auto_verify_task` laeuft im Prozess-cwd
statt in `plan["repo"]` — ein verify mit relativen Pfaden scheitert mit pytest
exit 4 (R15-B19).

**Tests:** 36 neue Regressionstests in `tests/test_r15_welle1.py`; vier
Bestandstests wurden auf das fail-closed-Verhalten umgestellt
(`test_plan_follow`, `test_review_coverage`, `test_mcp_server`). Suite: siehe
Lauf unten.

## [0.5.54] — 2026-12-03

### Host-Isolation — Fehlschlag sichtbar machen

- **Eager-Markierung im Plugin-Host übersprungen.** `plugins.isolation: host` lädt
  Plugin-Code in einem eigenen Prozess mit einer eigenen Kopie der Core-Module; der
  Append an `toolsets._HERMES_CORE_TOOLS` erreicht Hermes dort nie. Bisher blieb das
  still: die Hot-Path-Tools (`plan_create`, `plan_current`, `plan_complete`) wurden
  deferred, ohne dass jemand es merkte. Jetzt erkennt `_mark_tools_eager()` den
  Host-Prozess (`HERMES_PLUGIN_HOST_PROCESS=1`), überspringt den Patch und loggt eine
  Warnung mit den betroffenen Tools. In-process unverändert.

## [0.5.53] — 2026-12-03

### Hygiene — Manifest, Dependencies, Doku

- **Dependency-Obergrenzen:** `rich>=13` → `rich>=13,<15`, `PyYAML>=6` → `PyYAML>=6,<7`
  — in `pyproject.toml` **und** `plugin.yaml` gleichlautend (Doctor-Policy verlangt
  Obergrenzen; Drift zwischen beiden Quellen ist damit ausgeschlossen).
- **`repo:` aus `plugin.yaml` entfernt.** Das Feld steht nicht im Manifest-v2-Schema
  (`_KNOWN_MANIFEST_FIELDS`) und erzeugte bei jedem Boot
  `unknown manifest field(s) ignored: repo`. Die Repo-URL steht im README.
- **`registry.deregister("todo")` entfernt.** Das Builtin heißt `todo_list` (Toolset
  `todo`); ein Tool `todo` existiert nicht mehr. Der Aufruf war ein No-op, loggte aber
  „built-in 'todo' tool deregistered“ — eine falsche Erfolgsmeldung. Tests
  (`test_init.py`) prüfen jetzt das Gegenteil (`assert_not_called`), der Companion-Skill
  beschreibt das Verhalten korrekt.
- **Companion-Skill-Kopf** auf 0.5.53 gezogen (stand noch auf v0.5.44/1.8.1).

## [0.5.52] — 2026-12-03

### Build-Fix — Plugin ließ sich nicht installieren (Flat-Layout)

Ohne Paket-Deklaration im `pyproject.toml` scheiterte der Wheel-Build an der
Flat-Layout-Autoerkennung: `error: Multiple top-level packages discovered in a
flat-layout: ['data', 'skills', 'dashboard', 'references']`. Der Plugin-Manager
konnte die Dependencies dadurch nicht installieren (`hermes status` brach mit
`Call to setuptools.build_meta.get_requires_for_build_editable failed` ab) und
legte pro Versuch einen neuen Env-Baum an.

- `[tool.setuptools] packages = []` — Hermes lädt das Plugin aus seinem
  Verzeichnis als Paket `plan_follow`; eine Kopie in `site-packages` würde diese
  Fassung verschatten und nach Updates veralteten Code ausliefern.
- `requires = ["setuptools>=69", "wheel"]`.
- Verifiziert mit `uv build --wheel` und dem echten PM-Pfad (Member-Snapshot
  `plugin-sources/plan_follow-2c1dc191bbd636df`).

## [0.5.51] — 2026-12-03

### Bug-Hunt Runde 14 auf `plan_follow` — 26 Befunde (3× P1, 19× P2, 4× P3)

Alle 26 Befunde im Frischprozess reproduziert (Skripte: `~/.hermes/cache/scratch/r14/`),
nach dem Fix gegen dieselben Repros erneut geprüft. Deferred-Lauf mit drei parallelen
Tiefenanalysen (State/Session, IO/Concurrency, Randmodule); die Vorrunden-Reste aus R13
wurden vorher als geschlossen verifiziert.

**P1 — Review-Gate: `status="skipped"` wurde als `passed=True` gespeichert.**
`validate_review_result({"status": "skipped"})` setzte `passed = not has_errors` und
normalisierte danach auf `status="passed"`. Die Tool-Ausgabe sagte „skipped", die
Plan-Datei „passed", und `plan_complete` öffnete das Gate ohne Review. `skipped`
gewinnt jetzt immer (`passed=False`).

**P1 — MCP-stdio-Server starb bei einem falschen Tool-Argument.**
`_TOOL_HANDLERS` sind `lambda a: fn(**a)`; ein unbekannter Parameter warf `TypeError`,
der aus `run_stdio` entkam (nur der HTTP-Zweig fing Exception). Der Prozess endete mit
Exit 1, der Client bekam keinen JSON-RPC-Fehler. Jetzt: `-32602` bei ungültigen
Argumenten, `-32603` bei Handler-Fehlern, plus generisches `except` in `run_stdio`.

**P1 — Session-Isolation war nur im Banner umgesetzt.**
`plan_for_write` und `_get_active_plan(recover=True)` adoptierten per Disk-Recovery den
Plan einer **fremden** Session; `plan_complete` mutierte dessen Tasks. `_foreign_plan_owner()`
prüft jetzt `index_owner()` vor jeder Recovery (explizite `plan_id` bleibt erlaubt),
auch im fts5-Spiegel.

**P2 — Session-/State-Integrität**
- `_clear_plans_index`/`_update_plans_index` löschten den Recovery-Anker einer fremden
  Session und schrieben nicht-atomar → Besitzprüfung + `_write_json_atomic` (tempfile+replace).
- Banner-Recovery lief nach Neustart mit History nie (`is_first_turn=False`) → an
  `_recovered_sessions` gebunden; `on_session_end` (pro Turn) räumt nichts mehr auf.
- Nudge „Kein aktiver Plan" war tot, weil `on_session_end` `_nudge_turns` pro Turn löschte.
- Git-/Drift-Snapshot war prozessglobal → jetzt pro Session (`_snapshots[_snap_key()]`).
- `plan_create` mit gleichem Ziel am selben Tag überschrieb den laufenden Plan →
  Suffix `-2`, `-3`, … statt Overwrite.
- `plan_write_lock` stahl den Lock eines **lebenden** Halters (nur mtime > 60 s) und
  unlinkte danach fremde Locks → PID-Prüfung (`os.kill(pid, 0)`), atomarer Steal via
  `os.replace`, `unlink` nur bei eigener Übernahme.

**P2 — stille Erfolge**
- `plan_git_init` meldete „1 initial commit" ohne HEAD → `rev-parse --verify HEAD`,
  echte Commit-Anzahl; Commit mit expliziter Identität.
- `plan_git_sync`/`plan_git_push` verpackten Totalausfall in „✅ Success".
- `git_sync` verwarf den `git add`-Returncode (`add: ok` bei `index.lock`).
- `fmt_ok()` rendert Payloads mit `status=error/partial`, `success=False` oder
  `failed>0` jetzt als rotes „⚠️ Fehlgeschlagen" (deckt decompose/time/auto_review/review).
- `plan_sync(action=import)` meldete „parsed" und schrieb nichts → speichert jetzt,
  bei Kollision nicht-destruktiv mit Suffix.
- `_git_commit_if_active` verwarf den Commit-Returncode → loggt jetzt.

**P2 — Robustheit**
- `_task_from_plan`/`_format_task`: KeyError auf decompose-Altbeständen ohne
  `files`/`verify`/`depends_on` (2 echte Pläne betroffen).
- `plan_roadmap`: `add-phase`/`create` validieren Typen **vor** dem Schreiben;
  dangling `depends_on` crasht `status` nicht mehr; `edit-phase` hat mit `roadmap=`
  einen echten Selektor (`name` ist Phasen-Eigenschaft).
- Templates: `infrastructure` löste `{{service}}`/`{{test_command}}` nicht auf
  (unbrauchbarer bzw. leerer verify); `plan_template save` zerlegte `files`-Strings
  zeichenweise in Phantom-Dateien und crashte bei `tasks` als JSON-String.
- Worktree-Blindheit an 6 verbliebenen `isdir(".git")`-Stellen (R13-25 war nur
  teilweise gefixt) → `_is_git_repo()` überall; `check_drift` wertet `git status`-Fehler
  nicht mehr als „kein Drift".

**P3**
- `STATE._slots` wuchs monoton (120 Sessions ≈ 0,5 MB) → `drop_scope()` in `on_session_finalize`.
- `session_scope.runtime_session_id()` erbte in fremden Gateway-Threads die
  prozessglobale Env → Main-Thread-Bedingung.
- `tts_queue` verschluckte Events bei `seq` als String (`int()`-ValueError) → `_coerce_seq`.
- Dashboard-API deckelte hart auf 50 Pläne (154 Dateien, falsche Completion-Rate).
- `coverage.json` im Repo war ein 94-Byte-Artefakt (`num_statements: 100`, „95 %").

**Tests:** 26 neue Regressionstests in `tests/test_r14_fixes.py`; Suite 1919 passed,
5 skipped. Vier bestehende Tests wurden auf das neue Verhalten umgestellt
(`skipped`-Gate, Recovery nach Neustart, MCP-Fehlerantwort, Git-Identität).

## [0.5.50] — 2026-12-03

### Nacharbeiten zu Runde 13: R13-33 und Per-Modul-Coverage

**R13-33 — `dry_run` und `cleanup` widersprachen sich.** Beim Aufräumen des
Coord-State meldete `plan_coord_cleanup(dry_run=true)` **32 freigebbare Locks**,
der echte Lauf entfernte **0**. Ursache: der dry_run zählte nur nach Alter, während
`cleanup_stale_locks` seit 0.5.33 zusätzlich verlangt, dass die Besitzer-Session fehlt
oder selbst stale ist — und der echte Lauf zuerst die stale Sessions löscht, wodurch
deren Locks besitzerlos werden. Jetzt berechnen beide Seiten dieselbe Menge:
`_stale_session_ids()` und `_stale_lock_paths()` werden von Cleanup und dry_run
gemeinsam genutzt, der dry_run simuliert die Reihenfolge (Sessions prunen, dann Locks).
Damit stimmt die Vorschau wieder mit dem Ergebnis überein — auch im Grenzfall
`session_max_age=0`, wo der Cleanup Lock und Session gemeinsam entfernt.

**Per-Modul-Coverage ≥90 %.** Die Gesamtdeckung lag bei 95,98 %, sechs Module aber
darunter (Fehler- und Randpfade, die kein Fix berührt hatte). Neu abgedeckt:

| Modul | vorher | jetzt |
|---|---|---|
| `tools/tts_queue.py` | 81,21 % | 100,00 % |
| `plan_hooks.py` | 87,99 % | 90,50 % |
| `tools/base.py` | 88,38 % | 90,46 % |
| `tools/auto.py` | 88,94 % | 93,00 % |
| `plan_suggest.py` | 89,22 % | 90,95 % |
| `tools/plan_mgmt.py` | 89,91 % | 91,23 % |
| `_fmt.py` | 44,57 % | 100,00 % |
| `__init__.py` | 89,42 % | 91,35 % |

TOTAL 96,91 %, **keine Produktionsdatei mehr unter 90 %**. 30 neue Tests in
`tests/test_bughunt_r13_welle6_coverage.py`; sie decken die Fehlerpfade der
Queue (kaputtes JSON, falscher Wurzeltyp, OSError beim Lesen/Schreiben, TMP-Aufräumen,
Event-Truncation, fremde Pläne, Watermark-Randfälle), die Banner-Zellbreite,
`_session_is_live` (naive/kaputte/alte Zeitstempel), Plan-Signatur- und Index-Fehler,
die Repo-Overlap-Warnung, die Tool-Wrapper-Gates und den kompletten **rich-losen
Fallback** in `_fmt.py` (ImportError-Zweig, der im Testenv sonst toter Code ist).

Der bestehende Test `test_hooks.py::TestCoordCleanup::test_cleanup_dry_run` blieb
unverändert grün — er beschreibt jetzt das korrekte Verhalten.

## [0.5.49] — 2026-12-02

### Bug-Hunt Runde 13: 30 Befunde, alle im Frischprozess reproduziert

Vollständiger Hunt über alle 14 k LOC (Baseline 1805 Tests grün, 96 % Coverage).
Referenz mit Repro-Pfaden: `docs/archive/bughunt-2026-12-02.md`. Ein Subagenten-Befund
wurde widerlegt (`STATE.active_plan_sig` ist session-scoped) und als False Positive
geführt.

**P1 — Daten und Pfade**

- **Template-Name war ungeprüft** (`plan_templates.py`): `save_user_template("../../x")`
  schrieb `*.yaml` außerhalb `TEMPLATES_DIR`, `delete_user_template` löschte dort. Jetzt
  Whitelist (`A-Z a-z 0-9 . _ -`, kein `..`) plus `resolve()`-Prüfung, Fehler als
  `status=error`.
- **`coord_state` ohne `_state_lock`**: `register_session`, `update_session`,
  `unregister_session`, `send_notification`, `get_notifications`, `clear_notifications`
  machten read-modify-write ohne die Lock, die der eigene Kommentar ab Z. 126 für alle
  mutierenden Funktionen verlangt. Messung mit 24 Prozessen: 22/24 Sessions und 22/24
  Notifications verloren — und `index_owner()` verliert damit den Besitzer, was den
  Index-Guard aushebelt. `_state_lock` ist jetzt reentrant (flock blockiert auch im
  selben Prozess) und um alle Mutationen gelegt; Notification-IDs zählen pro Empfänger.
- **`plan_id` war ein Pfadanteil** (`tools/base.py`): `plan_delete("../hermes/config")`
  löschte eine Datei außerhalb `PLANS_DIR` und meldete `deleted`;
  `create_plan(plan_id_override="../../../x")` ließ eine rohe `FileNotFoundError` aus dem
  Tool fliegen. `_plan_path()` validiert jetzt zentral (`_safe_plan_id`), Lese-Pfade
  bleiben tolerant, Tool-Antworten werden `fmt_err`.

**P2 — Gates, Sync, Git, Banner**

- Auto-Peer-Review: `verify=None` brach mit `AttributeError` ab (Gate fiel still aus);
  `apply_findings` wandte alle Fixes gegen den Ausgangsstand an, sodass bei zwei
  Phantom-Dependencies eine stehen blieb und der Plan erneut blockte (Listen-Felder
  werden jetzt als Diff angewandt).
- `import_from_markdown` verlor **alle blocked-Tasks** (Regex-Alternation `(…|🚫❓)`
  statt zweier Alternativen) und ignorierte die Files-Spalte. Export/Import haben jetzt
  die Spalten `Verify`/`Depends on`/`Review`, `|` wird escaped, und der Parser liest die
  Spalten aus der Kopfzeile (alte 5-Spalten-Exporte bleiben lesbar).
- `measure_coverage`: die TOTAL-Regex verlangte vier Zahlen und matchte die echte
  Ausgabe nie (drei Zahlen) → ohne `coverage.json` kam nie eine Zahl an. Zusätzlich
  ersetzt `cwd=project_path` das prozessweite `os.chdir` (Race zwischen Sessions).
- `auto_commit` verwarf den Returncode von `git add` und committete danach **alles**, was
  schon gestaged war (fremde Sessions) — mit `status=committed`. Jetzt: Add-Fehler →
  `failed`, Commit auf die erfolgreich gestagten Task-Pfade begrenzt.
- `auto_push`/`plan_pr_create` pushten für Repo 2..n den Branch von Repo 1 (Schleifen-
  Variable). Branch/Head jetzt pro Repo lokal.
- `auto_verify_task` dekodierte strikt UTF-8: Nicht-UTF-8-Ausgabe ließ
  `UnicodeDecodeError` aus dem Tool fliegen (`errors="replace"` + Fangnetz).
- Repo-Erkennung verlangte `.git` als **Verzeichnis** → git-Worktrees wurden still
  übersprungen (`_is_git_repo` prüft jetzt `rev-parse --is-inside-work-tree`).
- `abort_plan` auf dem aktuellen Task ließ `current_task=None` zurück, ohne
  vorzurücken: kein Tool konnte einen pending Task wieder aktivieren. Jetzt läuft
  derselbe Advance wie in `complete_task`.
- Banner: der Coord-Snapshot cachete `my_sid`/`notifs` 30 s prozessweit (Session B sah
  A's Nachrichten); die Frequenz hing nur an `task_id` (neuer Plan mit gleicher Task-ID
  bekam bis zu 4 Turns keinen Startbanner); `_build_task_header` lief als einziger
  Builder ohne `_safe_section` (`files=null` verschluckte den ganzen Banner).
- `plan_suggest` erzeugte `verify="echo '✅ verify pending'"` — das eigene Peer-Review
  bewertet das als **critical** und `plan_create` verweigerte den Plan. Unbekannte
  Projekttypen bleiben leer (Hinweis statt Scheinprüfung), bekannte bekommen den echten
  Testbefehl ohne `|| echo`.

**P3/INFO**

- `plan_core.__setattr__` war toter Code (PEP 562 kennt nur `__getattr__`): Zuweisungen
  an `_active_plan*` landeten im Modul-Dict, `tools/*` las weiter STATE (Split-Brain).
  Das Modul hat jetzt eine eigene `__class__` mit `__setattr__`.
- `plan_decompose`: `expand_task` warf `KeyError 'subtasks_expanded'`, `collapse_task`
  markierte einen nie expandierten Compound als `completed` und ließ `depends_on` auf
  gelöschte Subtasks zeigen (Plan hing still). `plan_create` verwarf `subtasks`
  stillschweigend — beides behoben, collapse verweigert ohne expand.
- `expand_template`: `p0_review="false"` (String) galt als True; `skip_refactor` +
  `p0_review=false` erzeugte `depends_on ["p0"]` auf einen nicht existierenden Task.
  `_as_bool()` parst jetzt Strings, p0 wird nur eingetragen, wenn er existiert.
- `plan_validate` kannte das Profil `code-intel` nicht (falsche Warnung), `plan_todo`
  zeigte abgebrochene Tasks als `pending`, `get_plan_status` verwarf die blocked-Zahl,
  `sync_to_github` stürzte bei leerem `gh`-stdout auf `None.get()` ab, `time_track` warf
  bei kaputtem Startwert und schrieb nicht-atomar, `tts_queue` warf bei falschen Typen.
- Banner-Padding rechnet jetzt in Zellen (`_cells`) statt `len()` — Emoji-Zeilen standen
  eine Zelle über den Rahmen hinaus.

Tests: 57 neue Regressionstests in `tests/test_bughunt_r13_welle1..5.py`; sechs bestehende
Tests, die das alte (fehlerhafte) Verhalten festschrieben, wurden im selben Commit
korrigiert (`test_skipped_no_changes`, `test_collapse_subtask_not_in_plan`,
`test_unknown_type_verify`, Banner-Breite, Export-Kopfzeile, Coverage-`chdir`-Mocks).
Gesamt 1862 Tests, Coverage 95,98 %.

## [0.5.48] — 2026-12-02

### Auto-Verify nennt die Umgebung als Ursache

Scheitert ein verify-Befehl, weil der Interpreter kein pytest hat oder der Befehl
im PATH des Gateway-Prozesses fehlt, trug das Ergebnis bisher nur `exit_code` und
`stderr` — gesucht wurde der Fehler dann im Code, obwohl die Umgebung schuld war.
`auto_verify_task` liefert jetzt ein `hint`-Feld:

- `No module named pytest` → Interpreter absolut setzen
  (`/usr/bin/python3 -m pytest …`), nicht bloss `python3`.
- Shell-eigenes „Kommando nicht gefunden" → absoluter Pfad oder ein Script unter
  `~/.hermes/scripts/`.

Ein fehlendes Eingabefile (`cat: daten.csv: No such file or directory`) erzeugt
bewusst **keinen** PATH-Hinweis. Die erste Fassung prüfte auf `No such file` und
meldete damit bei jedem fehlenden File einen falschen PATH-Fehler; der Hinweis
greift jetzt nur bei einer Shell-Meldung in der ersten Zeile (deutsch und
englisch).

Tests: `tests/test_auto_verify_pytest.py` (12) — Exit-Code als Urteil,
Pipe-Semantik (`false | true` = 0, mit `pipefail` rot), echter pytest-Lauf,
Hinweis-Fälle inklusive Negativprobe.

## [0.5.47] — 2026-12-02

### Honcho raus, fts5-Memory rein

Der Plan-State-Spiegel ging bis hier an Honcho — und war seit 0.5.32 faktisch tot:
der Lesepfad war ein No-op (Workspace/Peer passten nicht zu `~/.hermes/honcho.json`,
der Query-Endpoint antwortete 422) und der Schreibpfad hing hinter
`PLAN_FOLLOW_HONCHO_SYNC=1`, weil jeder Aufruf bei nicht laufendem Dienst 3 s
Backoff kostete (Bughunt 2026-11-22, P1). Honcho ist auf diesem Host abgeschaltet
(`honcho: {}`, keine Unit) — der Code schrieb also nur ins Leere.

Jetzt spiegelt das Plugin den Plan-Zustand ins lokale agentiker-fts5-memory:

- `_save_plan_state_to_memory()` schreibt
  `plan_follow state: plan_id=… task=… status=… session=… updated=…` unter
  origin `plan_follow/<plan_id>`. `Store.replace_origins()` ist ein Diff: pro Plan
  bleibt genau EINE gültige Zeile, ein unveränderter Lauf schreibt null Zeilen.
- `_load_plan_state_from_memory(plan_id="")` liest den Zustand zurück;
  `base._get_active_plan()` nutzt ihn als dritten Recovery-Schritt — aber nur für
  Pläne mit Status `active`/`in_progress` UND existierender Disk-Datei. Die Datei
  bleibt die einzige Wahrheit.
- Kopplung ist lose: direkter Import von `fts5_memory.store.Store`, sonst
  Registry-Dispatch auf `fts5_memory_add`/`fts5_memory_list`, sonst no-op. Kein
  Fehler im Spiegel blockiert `plan_create`/`plan_complete`.
- Opt-out `PLAN_FOLLOW_MEMORY_SYNC=0` (conftest nutzt das; die Suite berührt die
  Produktions-DB nicht), `PLAN_FOLLOW_MEMORY_DB` für eine andere DB.

Entfernt: `_save_plan_state_to_honcho`, `_load_plan_state_from_honcho`,
`_dispatch_honcho_tool`, `_retry_with_backoff`, `resolve_honcho_*`,
`plan_core.HONCHO_*` sowie `honcho_` als Circuit-Breaker-Prefix (ein
fts5-Memory-Fehler ist kein kritischer Tool-Ausfall). Der Health-Check prüft im
Verbose-Modus stattdessen, ob der Store erreichbar ist.

Bug-Hunt-Nebenbefund: `_dispatch_honcho_tool` war über `plan_core.__getattr__`
öffentlich exportiert, obwohl der einzige Aufrufer im Plugin selbst lag — mit dem
Honcho-Pfad entfällt der Export.

Tests: 1791 (vorher 1765; 4 Integrations-Tests skippen ohne installiertes
`fts5_memory`). Schwerpunkte: `TestMemoryStore`, `TestSavePlanStateToMemory`,
`TestLoadPlanStateFromMemory`, `TestMemoryRecentState`,
`TestGetActivePlanMemoryRecovery`, `TestAbortMirrorsState`.

### Review-Nachlauf: drei echte Defekte behoben

Ein unabhängiger Review-Subagent hat die erste Fassung geprüft und drei Defekte
reproduziert, die jetzt Tests abdecken:

- **P1 — abgebrochene/fertige Pläne wurden wieder aktiv.** Schritt 3 prüfte nur
  den gespiegelten Status und die Datei-Existenz; `abort_plan`/`complete_task`
  lassen die Plandatei aber liegen. Jetzt verlangt die Recovery zusätzlich
  `plan["current_task"]` (wie die Disk-Recovery seit immer), und `abort_plan`
  spiegelt `aborted`.
- **P1 — stale Lese-Cache bis 120 s.** `_save_plan_state_to_memory` zieht den
  Cache jetzt sofort auf den neuen Stand; vorher konnte die Recovery einen
  fertigen Plan als `in_progress` sehen, wenn zwischen Read und Abschluss
  weniger als `_RECENT_TTL` lag.
- **P2 — Path-Traversal über die gespiegelte plan_id.** `_safe_plan_id()` lehnt
  Pfadanteile (`/`, `\`, `..`, führender Punkt) ab, bevor `_load_plan` läuft.

Dazu kleinere Härtungen: äußerer `try/except` um den gesamten Save (auch der
Session-Lookup kann werfen), `read_only=True` für Lesezugriffe, Origin-Filter im
Registry-Fallback, `limit=200` vor dem Origin-Filter (fremde Zeilen im selben
Scope verdrängten sonst die eigenen) und ein opt-in-Integrationstest gegen den
echten Store (`PLAN_FOLLOW_INTEGRATION=1 PYTHONPATH=~/.hermes/plugins`).

## [0.5.46] — 2026-11-25

### Nudge nennt den Aufruf, der wirklich funktioniert

Der `pre_llm_call`-Hinweis bei fehlendem Plan war unter Tool Search unbrauchbar: er
nannte `tool_call(name='plan_create', arguments={...})`, was kein gültiger Aufruf ist
(der Sanitizer repariert das nur manchmal), und behauptete zugleich, `plan_create`
liege eager im Set — stimmt nur ohne Bridge.

Jetzt zustandsabhängig: ohne Bridge der direkte Tool-Name, mit Bridge der kopierbare
Block `tool_call({"calls":[{"name":"plan_create","arguments":{...}}]})`, auf zwei
Zeilen unter der 96-Zeichen-Kappung von `_build_banner`. Neu:
`tests/test_nudge_lines.py` (12 Tests, davon einer rot ohne den Fix) — einmal pro
Session, Plattform-Skip (cron/webhook/headless/kanban/api), Zeilenlänge in beiden
Zweigen.

README: Abschnitt „Tools under `tool_search` (deferral)" mit dem `calls`-Format,
Batching mehrerer Kontroll-Tools in einem Aufruf, und was `enabled: off` kostet.

## [0.5.45] — 2026-11-23

### Review-Profil `code-intel`

Neues Profil für Umbauten an bestehendem Code. Es prüft, was ein Kompilierlauf
nicht sieht:

- `code_intel_diagnostics` — `code_lsp op=diagnostics` auf den geänderten
  Dateien ist leer (statt auf den Build zu warten)
- `code_intel_impact_checked` — `code_graph op=impact` wurde vor Symbol-
  Änderungen bemüht (Blast-Radius bekannt)
- `no_unused_symbols` — `code_review op=unused_finder` meldet keine neuen
  verwaisten Symbole
- `no_structural_drift` — Umbenennungen liefen über `code_edit op=rename`

Registriert in `VALID_REVIEW_PROFILES` und `VALID_PROFILES` (Peer-Review),
Beschreibungen in `get_check_description`. Aufruf:
`review_profile: "code-intel"` im Task.

## [0.5.44] — 2026-11-23

### 🔇 Welle 4: Peer-Review-Rauschen entfernen

Beim Anlegen des Welle-3-Plans meldete der Peer Review zwei „important"-Befunde
für Tasks, die nichts falsch gemacht hatten. Beide Meldungen stammten aus
Namensheuristiken mit Substring-Matching — und beide brachten einen
Auto-Fix mit, der nichts veränderte. Genau dieses Rauschen lässt echte Befunde
untergehen.

**P3-19 — `depends_on`-Heuristik**

- Die Prüfung war `word in task_name` gegen
  `{use, run, test, deploy, migrate, update, build}`. „Ände**run**gen" traf
  `run`, „because" traf `use`, „Runner" traf `run`. Ergebnis: fast jeder
  Code-Task bekam einen Befund.
- Jetzt `\b`-Wortgrenzen, und gemeldet wird nur, wenn es tatsächlich einen
  **früheren** Task gibt, dessen Name nach Vorarbeit klingt
  (setup/init/migrate/install/bootstrap/seed) **und** der dieselben Dateien
  anfasst. Ohne Kandidat gibt es keine Aussage — also keine Meldung.
- Die Meldung nennt den Kandidaten (`p1`) und ist `cosmetic` statt `important`.
- Der Vorschlag liegt in `suggestion`, **nicht** in `fix`:
  `apply_findings` setzt nur `APPLYABLE_FIX_KEYS`, und der bisherige
  Platzhalter `{"depends_on": []}` änderte nie etwas (dieselbe Klasse wie
  P3-18 in 0.5.43).

**P3-20 — `grep` als verify**

- `grep -q 'x' datei` wurde als **CRITICAL** gemeldet mit dem Auto-Fix
  `&& echo '✅ found'`. Ein Exit 1 bei fehlendem Treffer ist aber genau das
  gewünschte Gate-Verhalten; der „Fix" schrieb in fremde Verify-Befehle, ohne
  die Semantik zu ändern.
- Jetzt `cosmetic` und ohne `fix`, mit korrigierter Begründung: der Exit-Code
  entscheidet; soll ein Fehlen grün sein, gehört `! grep -q …` hin.

**Messung.** Der Welle-3-Plan (12 Tasks) erzeugte mit der alten Logik zwei
Fehlmeldungen (`w3-09` wegen „Ände**run**gen", `w3-10` durch einen
Substring-Treffer), mit der neuen null.

### ✅ Tests

- Neu: `TestDependsOnHeuristicNoise` (5) — Substring-Treffer feuern nicht,
  Setup-Task in fremdem Dateibereich zählt nicht, realer Kandidat wird benannt,
  `suggestion` wird von `apply_findings` nicht angewendet.
- `test_verify_grep_without_fallback_flags` prüft jetzt Severity `cosmetic`,
  leeren `fix` und den Hinweis auf `! grep`.
- 1742 passed, 1 skipped.

### ⚙️ Verhalten, das sich ändert

- `plan_create` meldet deutlich weniger Peer-Review-Befunde (nur noch bei
  belegbarem Kandidaten), und diese sind `cosmetic` — sie blockieren nie.
- Verify-Befehle werden nicht mehr automatisch umgeschrieben.

## [0.5.43] — 2026-11-23

### 🐛 Bug-Hunt-Welle 3: Härtung

Dritte und letzte Welle aus dem Bug-Hunt 2026-11-22
(`docs/archive/bughunt-2026-11-22.md`). Welle 1 (0.5.41) schloss die P0 und die
P1-Kernbefunde, Welle 2 (0.5.42) die restlichen P1/P2-Gates. Hier folgen die
P2-Protokoll- und Persistenzbefunde sowie die P3.

**MCP-Server (P2-6, P2-7, P3-4)**

- Der Server antwortete auf `list_tools`/`call_tool` — **nicht** auf die
  Spec-Namen `tools/list`/`tools/call`. Jeder echte Client sah 0 Tools. Beide
  Namen werden bedient (Altnamen als Alias), Antworten tragen `"jsonrpc": "2.0"`.
- stdio listete 5 Tools, HTTP nur 3 — jetzt **eine** `tool_definitions()` und
  **ein** `handle_request()` für beide Transporte.
- `serverInfo.version` war hartkodiert `0.1.0`; jetzt aus `VERSION`.
- `set_plan_status(plan_id=X)` prüfte X, rief `complete_task` aber auf dem
  aktiven Plan — der **falsche** Plan wurde vollendet. Der genannte Plan wird
  aktiviert. (Beim Abarbeiten dieser Welle selbst aufgetreten: `plan_complete`
  schloss in einem fremden Plan ab.)
- Unbekannte Tools → JSON-RPC `-32602`, unbekannte Methoden → `-32601`,
  kaputtes JSON → `-32700` mit HTTP 200 (Protokollfehler ≠ Transportfehler),
  Ausnahmen im Tool → HTTP 500 + `-32603`.
- Die HTTP-Handler-Klasse liegt in `_handler_class()`; die Tests fischten sie
  per Zeilenslicing (`all_lines[370:382]`) aus dem Quelltext und brachen bei
  jeder Verschiebung.

**Persistenz**

- **P2/B-17 korrupte Plan-JSON:** `_load_plan` liest jetzt die `.bak` (wurde
  immer geschrieben, nie gelesen) und meldet den Schaden über
  `plan_corrupt_info()`. `_get_active_plan` behält bei Korruption den
  Cache-Stand, statt auf irgendeinen anderen Plan der Platte zu wechseln —
  genau dieser stille Wechsel war der Schaden.
- **P2/B-18 Konfliktkopien:** `<plan_id>.conflict-<ts>.json` erschien als
  eigener Plan in `plan_list` und überlebte `plan_delete`. Jetzt gefiltert, beim
  Löschen mitentfernt (`removed_backups`).
- **P2/B-16 `plan_id` aus Goal:** „Fix API/Client" erzeugte
  `2026-11-23-fix-api/client` → `FileNotFoundError` beim ersten Schreiben.
  Neues `tools/naming.py` (`slugify_goal`, nur `[a-z0-9-]`), genutzt in
  `create_plan` und `plan_import`.

**Coverage (P2/B-12)**

- `get_project_path` hatte als letzten Fallback `os.getcwd()`. Dort steht der
  Agent (oft `~` oder das Plugin), nicht das Projekt des Tasks — die Zahl eines
  **fremden** Projekts wurde als Coverage verbucht. Ohne Belege gibt es jetzt
  keine Messung: `plan_auto_review` antwortet `status=coverage_unmeasured` mit
  Begründung und Vorschlag.

**Gate-Antworten**

- **P3-16** Ein abgelehntes Review und ein roter Verify meldeten sich als
  **grüne Success-Box** mit einem Feld `error`. Jetzt `fmt_err` mit eigenem
  Titel („⛔ Review verweigert", „⛔ Verify rot") und dem Tail der Testausgabe.
- **P3-18** `applied_fixes` zählte jeden Fix mit passendem Key, auch wenn er
  nichts änderte (`{"depends_on": []}` auf einen Task, der schon `[]` hat).
  Jetzt wird der Task-Zustand vor/nach verglichen.

**Prozesse (P3-2)**

- `auto_verify_task` nutzt `start_new_session=True` + `killpg`. Vorher killte
  `subprocess.run(timeout=…)` nur den `bash`, während pytest/npm/sleep
  weiterliefen, Ports und Pipes hielten und den nächsten Lauf blockierten.

**Eine Pfadquelle (P3-3, P3-5)**

- `tools/config.py` gelöscht: kein Produktionsnutzer, ignorierte
  `PLAN_FOLLOW_PLANS_DIR` und war der zweite Ort für dieselben Pfade.
- `TEMPLATES_DIR` kommt aus `resolve_templates_dir()` statt aus einer eigenen
  ENV-Auswertung — vorher schrieben Tests, die `PLANS_DIR` umbogen, ihre
  Templates weiter in die Produktion.

**Banner-Hygiene (P2/F8, P3-1)**

- `drift_warnings` sind an `(Session, Task)` gebunden: der Banner zeigt keine
  Drift-Meldungen einer fremden Session mehr.
- TTS-Watermark ist **pro Plan**: `commit_watermark(seq, plan_id)` löschte
  vorher die Events **aller** Pläne — Session B verlor „Plan B erstellt", weil
  Session A ihre Ansagen quittierte. Altformat (eine Zahl) wird nicht
  übernommen, damit ein Upgrade keine Ansagen verschluckt.

### ✅ Tests

- Neu: `TestProtocolConformance` (6), `TestWatermarkPerPlan` (3),
  `TestDriftWarningsSessionScoped` (3), `TestCycleAndOrphanDetection` (3),
  `TestLoadPlanCorrupt` (6), `TestConflictCopies` (3),
  `TestPlanIdSanitizing` (3), `TestNoCwdFallback` (3),
  `TestReviewDefaultOwnership` (3), `TestAppliedFixesCounting` (1),
  `TestVerifyKillsProcessGroup` (2), `TestTemplatesDirSingleSource` (3).
- 1734 passed, 1 skipped in 32,7 s.

### ⚙️ Verhalten, das sich ändert

- `plan_auto_review` liefert `coverage_unmeasured`, wenn kein Projektpfad
  belegbar ist (vorher: Messung im CWD).
- MCP-Clients müssen nichts anpassen, wenn sie die Spec-Namen nutzen; die alten
  Namen funktionieren weiter.
- Nach dem Upgrade kann ein TTS-Event einmalig erneut angesagt werden
  (Alt-Watermark wird ignoriert).
- `plan_delete` entfernt Konfliktkopien und `.bak` des Plans mit.

## [0.5.42] — 2026-11-23

### 🐛 Bug-Hunt-Welle 2: Gates ehrlich machen

Zweite Welle aus dem Bug-Hunt 2026-11-22 (`docs/archive/bughunt-2026-11-22.md`).
Welle 1 (0.5.41) schloss die P0 und die P1-Kernbefunde; hier folgen die
P1-Restposten und die Gates, die grün meldeten, ohne zu prüfen.

**Peer-Review**

- **P1-7 Check ④ (Reihenfolge) war blind:** Jede Abhängigkeit eines
  Gruppen-Tasks auf einen Task außerhalb der Gruppe wurde als `critical`
  gemeldet — ohne Positionsprüfung. Der Normalfall „Setup-Task T0 → g1{T1,T2}"
  wurde abgelehnt; die echte Fehlstellung erzeugte dasselbe Finding. Jetzt wird
  die Position im Task-Array verglichen (Gruppeneintritt = kleinster Index der
  Mitglieder).
- **P1-8 Check ⑦ existierte nur im Docstring:** Ein Plan mit kaputtem `verify`
  erzeugte null Findings. Neu: `verify_executable` prüft `bash -n` und ob der
  Befehl überhaupt fehlschlagen kann (`|| echo`, `|| true`, `| cat`,
  `; exit 0`). Die RED-Form `… && exit 1 || echo …` ist ausgenommen.
  Check ⑧ („Template geprüft") ist ehrlich als **nicht implementiert**
  dokumentiert statt als vorhanden gezählt.
- **P2/B-5 Peer-Review-Ausnahme war unsichtbar:** Warf `run_peer_review`, wurde
  der Plan mit grüner Success-Box und ohne `peer_review`-Feld persistiert —
  ununterscheidbar von „0 Findings". Jetzt `status=warning` plus
  `peer_review: {status: error, error: …}`.

**Review-Verdict**

- **P1-9 Verdict war frei setzbar:** `save_review_result` übernahm den `status`
  des Aufrufers. `{"status": "passed", "issues": [error]}` landete als „passed"
  in der Plan-Datei. Jetzt läuft jedes Ergebnis durch `validate_review_result`;
  `passed` und `status` können sich nicht mehr widersprechen (Priorität:
  explizites `passed` > `status=failed|blocked|error|pending` > Issues).
- **P2/B-15 Review überlebte einen gescheiterten Verify:** Das `passed` bezog
  sich auf einen älteren Code-Stand und schaltete den Task beim nächsten Versuch
  frei. Ein fehlgeschlagener Verify verwirft das Review-Ergebnis jetzt
  (`review_invalidated`).

**Verify**

- **P2/B-10 `verify=""` wurde still durchgewunken:** `auto_verify=true` ohne
  verify lieferte `skipped` und der Task galt als geprüft. Das Ergebnis nennt
  die Lücke jetzt (`no_verify_command`), und `plan_validate` warnt bei Tasks
  ohne verify.
- **P2/B-1 Template-Katalog:** 16 von 39 Template-Tasks hatten ein leeres oder
  strukturell immer-grünes verify (`… || echo "⚠️ fehlt"`). Alle Tasks haben
  jetzt ein prüfbares Artefakt (`test -s <datei>`) im Namen und im verify; der
  `p0`-Review-Task ist als `kind: review` deklariert statt mit `echo` zu lügen.

**Drift, Review-Dateien, Schema, IDs, Validierung**

- **P2/B-2 Drift-Check:** `git diff --name-only HEAD` sah neue Dateien nicht —
  genau die entstehen, wenn ein Task eine Datei anlegt. Jetzt
  `git status --porcelain` (inkl. untracked und Renames); ohne Repo kommt
  `drift_checked: false` plus Begründung statt still `[]`.
- **P2/B-4 Review ohne lesbaren Quelltext:** Waren alle Task-Dateien leer oder
  fehlend, ging das als `ready` durch. Neu: `review_files_missing`, kein
  Review-Prompt.
- **P2/B-8 Schema-Drift:** `plan_update.changes` verbot per
  `additionalProperties: false` genau `parallel_groups`, das der Handler
  verarbeitet; `auto_retry` fehlte im Schema von `plan_complete`.
- **P1-11 `normalize_tasks`:** `['a','a','a-2']` verlor den zweiten Task, weil
  die generierte ID `a-2` mit der echten ID `a-2` kollidierte. Generierte IDs
  weichen jetzt allen vorab vergebenen IDs aus; `create_plan` weist doppelte
  IDs zusätzlich hart ab.
- **P2/B-19 Abhängigkeitszyklen** wurden persistiert und der Plan war
  unvollendbar. `create_plan` lehnt Zyklen jetzt ab (`ValueError` mit den
  betroffenen IDs).
- **P2/B-13 `validate_plan`-Orphan-Check war toter Code:** Er las `in_degree`
  nach dem Kahn-Lauf (alle Knoten 0) und fand deshalb nie etwas. Die
  Wurzelmenge wird jetzt vor dem Lauf festgehalten; Tasks außerhalb jedes
  Wurzelbaums werden gemeldet.

### ✅ Tests

- Neue Regressionstests: `TestVerifyExecutableCheck` (5),
  `TestPeerReviewExceptionVisible` (1), `TestVerdictNotFreeForm` (3),
  `TestReviewInvalidatedByFailedVerify` (1), `TestVerifyMissingIsVisible` (1),
  `TestVerifyMissingWarning` (2), `TestTemplateVerifyIsFailworthy` (1),
  `TestDriftReport` (2), `TestReviewWithoutReadableFiles` (2),
  `TestSchemaHandlerConsistency` (3), `TestNormalizeTasksDuplicateIds` (3),
  `TestCycleAndOrphanDetection` (3).
- 1723 passed, 2 skipped in 23,9 s.

### ⚙️ Verhalten, das sich ändert

- `plan_create` bricht bei doppelten Task-IDs oder Abhängigkeitszyklen mit
  `ValueError` ab, statt einen kaputten Plan zu speichern.
- `plan_auto_review` liefert `review_files_missing`, wenn keine Task-Datei
  lesbaren Inhalt hat.
- `plan_create` meldet `status="warning"`, wenn das Peer-Review geworfen hat.
- Ein fehlgeschlagener `auto_verify` verwirft das gespeicherte Review-Ergebnis.

## [0.5.41] — 2026-11-22

### 🐛 Bug-Hunt-Welle 1: Gates, Hooks, Persistenz

Ergebnis eines vollständigen Bug-Hunts (46 Befunde: 3 P0, 11 P1, 20 P2, 12 P3,
`docs/archive/bughunt-2026-11-22.md`). Beigelegt sind die drei P0 und die
P1-Kernbefunde; Wellen 2/3 folgen.

**Gates**

- **P0 Review-Gate:** `plan_complete` schrieb bei fehlendem Review-Ergebnis
  selbst `{"status": "passed"}` in den Plan und schloss ab. Das Gate blockierte
  damit nur noch „Review lief und fiel durch" — und der Audit-Trail behauptete
  ein Review, das nie stattfand. Jetzt blockiert der Task mit Anleitung.
- **P0 Coverage fail-open:** `auto_review` blockierte nur bei *erfolgreicher*
  Messung mit zu wenig Prozent. Jeder Messfehler (kein `tests/`, kein
  `pytest-cov`, kaputter Fallback, kein Projektpfad) landete in `ready` — der
  Check `test_coverage_90` meldete grün, ohne etwas zu messen. Jetzt fail-closed.
- **P1 rotes Test-Gate:** Der pytest-Returncode wurde ignoriert; „rote Suite +
  100 % Coverage" galt grün. `tests_passed`/`exit_code` sind Teil des Ergebnisses.
- **P1 Testdateien wurden mitgezählt:** `--cov <projekt>` zieht `tests/` mit,
  wenn es im Projekt liegt (60 % Quelle → 87,5 % gemeldet). Per-Datei-Auswertung
  ohne Testverzeichnis.
- **P1 Schwelle 80 → 90:** widersprach dem dokumentierten Gate und dem
  Profil-Check.
- Coverage-Zahlen erreichen jetzt den Review-Prompt (`build_review_prompt(...,
  coverage=...)`); `validate_review_result` kann `passed` und `status` nicht
  mehr widersprüchlich zurückgeben.
- Die `coverage.json` des Zielprojekts wird nicht mehr gelöscht, sondern
  gesichert und wiederhergestellt.

**Hooks / Sessions**

- **P1 `on_session_end` war ein Per-Turn-Hook:** Hermes feuert ihn am Ende
  *jedes* Turns. Dort hing der komplette Cleanup (Plan speichern, alle Locks
  freigeben, Session abmelden) — `plan_lock` war damit wirkungslos und
  `sessions.json` sammelte Leichen. Cleanup liegt jetzt in
  `on_session_finalize`; `on_session_end` räumt nur Prozess-State ab.
- **P1 `coord_state`-Importe kaputt:** vier Stellen importierten
  `from .coord_state` statt `from ..coord_state` → `ModuleNotFoundError`, von
  `except Exception` still verschluckt. Session-Registrierung, -Update und
  -Deregistrierung liefen nie. Fehler werden jetzt als Warnung gemeldet.
- Banner-Recovery prüft die Besitzverhältnisse über `coord_state` und fremde
  lebende Sessions (`_session_is_live`, 3600 s).

**Persistenz**

- **P1 Honcho-Schreibpfad:** kostete bei jedem `create_plan`/`complete_task`
  3 s (3 Versuche, Backoff 1 s + 2 s) für einen Dienst, der keinen Leser hat
  (der Lesepfad ist seit 0.5.32 ein No-op). Jetzt opt-in über
  `PLAN_FOLLOW_HONCHO_SYNC`, ein HTTP-Versuch mit 1 s Timeout.
  Messung: `create_plan` 3,05 s → 0,01 s; volle Suite 911 s → 23 s.
- **P1 Save-Locking:** Signaturprüfung und `os.replace` lagen in zwei Schritten;
  zwei Schreiber konnten beide prüfen und dann beide schreiben. `_save_plan`
  läuft jetzt unter `plan_write_lock` (fail-open nach Timeout, Leichen-Lock nach
  60 s übernommen).
- **P2 `plan_suggest`:** ein explizit übergebener `project_root` wurde nach oben
  verlassen — ein leerer Ordner unterhalb eines Node-Projekts galt als `node`.

### ✅ Tests

- Neue Regressionsdateien: `tests/test_session_hooks.py` (3),
  `tests/test_review_gate.py` (3), `tests/test_plan_write_lock.py` (4),
  `tests/test_cross_session.py` (3), `TestCoverageGateHardening` (4).
- 1694 passed, 2 skipped in 23 s (vorher 1 failed / 1675 passed in 911 s).

### ⚙️ Verhalten, das sich ändert

- `plan_complete` schließt Tasks mit `review_profile != "none"` nur noch mit
  bestandenem Review ab (oder `skip_review=true`).
- Review-Default ist `none`; global erzwingbar per
  `PLAN_FOLLOW_DEFAULT_REVIEW=unit-test`.
- Honcho-Sync ist aus, bis `PLAN_FOLLOW_HONCHO_SYNC=1` gesetzt ist.

## [0.5.40] — 2026-11-19

### 🔌 Nudge nennt keinen toten Bridge-Weg mehr

`tools.tool_search.enabled: off` setzt alle Plugin-Tools eager — dann existiert
`tool_call` nicht. Der Nudge („Kein aktiver Plan") nannte trotzdem
`tool_call(name='plan_create', …)`; das ist bei jedem dritten Turn ein toter
Tool-Name im Prompt.

- `_tool_search_active()` fragt `should_activate(load_config_readonly(), …)`; die
  Bridge-Zeile erscheint nur, wenn Hermes die Tools wirklich deferrt.
- Test `test_nudge_omits_bridge_hint_when_tools_are_eager` deckt den eager-Fall ab,
  der bestehende Nudge-Test mockt den Bridge-Status explizit.
- `_mark_tools_eager()` bleibt unverändert nötig, wenn die Bridge aktiv ist; bei
  `enabled: off` ist der Rebind wirkungslos, aber harmlos.

## [0.5.39] — 2026-11-18

### 🔧 Das Coverage-Gate misst jetzt wirklich

`check_coverage()` lief mit `--cov-config .coveragerc`, aber **ohne `--cov`**. pytest-cov
berichtet dann nichts, es gibt keine TOTAL-Zeile — und der Hook meldete trotzdem
„✅ Coverage >=90%". Das Gate war seit seiner Einführung wirkungslos.

- `--cov` und `--cov-report=term` ergänzt; die Schwelle kommt aus `.coveragerc`
  (`fail_under`, eine Quelle) und wird im Log angezeigt.
- Fehlt die TOTAL-Zeile im Report oder fehlt `pytest-cov`, **bricht der Hook ab** statt
  grün zu melden. Grün ohne Messung ist kein Gate.
- Timeout wird als Timeout gemeldet, nicht als „Coverage zu niedrig".

**Reale Quote (gemessen, 18.11.):** TOTAL **91,25 %** — 5735 Statements, 502 fehlend
(vorher als „≥90 %" behauptet, tatsächlich nie geprüft). Schwelle 90 ist erreichbar und
greift: mit `fail_under = 99` bricht der Hook mit
„TOTAL … 91.25% — unter der Schwelle 99%" ab (verifiziert).

### 🧪 Eigene neue Zeilen nachgetestet

- `tools/session_scope.py`: 75 % → **100 %** (ungenutzter Helfer-Cache entfernt statt
  getestet).
- `tools/base.py`: 84 % → **89,26 %** — Cache-Freshness-Zweige, die vorher ungetestet
  waren: Cache ohne `plan_id`, Signatur ohne Anker (Platte gewinnt), verschwundene Datei,
  geänderte Datei, kaputtes JSON bei abweichender Signatur, `plan_for_write` ohne Plan,
  Legacy-Aliase via `__getattr__`.
- Neu: `tests/test_base_cache.py` (16 Tests), `tests/test_session_scope.py` +2
  (Gateway-Import kaputt → Env gilt).

**Verifikation:** 1675 passed, 1 skipped, 0 failed; TOTAL 91,25 %.

## [0.5.38] — 2026-11-18

### 🔒 Parallele Sessions nehmen sich den aktiven Plan nicht mehr weg

Drei Ursachen, drei Fixes — jede Ebene einzeln getestet
(`references/cross-session-kollision.md`).

- **Session-ID pro Session statt pro Prozess.** `get_session_id()` las `HERMES_SESSION_ID`
  aus `os.environ` und cachte sie prozessweit; im Gateway erbten alle Sessions die ID der
  ersten. Neue Auflösung in `tools/session_scope.py`: ContextVar des Gateways
  (`gateway.session_context.get_session_env`) vor Env vor UUID. Der Cache vererbt keine
  fremde Session mehr.
- **State pro Session.** `STATE.active_plan` / `active_plan_id` / `active_plan_sig` liegen
  jetzt in session-scoped Slots (Properties, `tools/state.py`). Die 56 Aufrufstellen bleiben
  unverändert; ohne Runtime-Session greift ein gemeinsamer Fallback-Slot wie bisher.
  `tool_metrics` und `drift_warnings` bleiben bewusst prozessweit.
- **Ownership-Guard am geteilten Index.** `_update_plans_index()` überschreibt
  `plans_index.json` nicht mehr, wenn der Eintrag einer anderen *lebenden* Session gehört
  (`sessions.json`, `last_seen` < 60 min). Der eigene Plan wird stattdessen in
  `sessions.json` geführt, eine Warnung landet in den Drift-Warnungen. Tote Sessions
  blockieren nicht (TTL), das Schreiben eines erledigten Plans leert den Anker wie bisher.

### ✨ Sichtbarkeit

- `index_status_hint()` + `plan_current`/`plan_status` melden, wenn der Index auf einen
  fremden Plan zeigt. Damit ist „Task X is not the current task (Aktuell: T5)" sofort als
  fremder Anker erkennbar statt als eigener Fehler.

### 🧪 Tests

- `tests/test_session_scope.py` (9): ContextVar → Env → UUID, Cache-Vererbung, Slots pro
  Session, Fallback, Slot-Aufräumen.
- `tests/test_index_ownership.py` (8): fremde lebende Session, eigene Session, stale Owner,
  leerer Index, erledigter Plan, Hinweistexte.
- Zwei **pre-existing** Failures der Suite repariert statt toleriert:
  `test_tool_becomes_non_deferrable` prüfte gegen `sys.executable` und scheiterte an
  Interpreter/PYTHONPATH (System-Python vs. 3.14-Runtime, `pydantic_core`-ImportError) —
  jetzt Kandidatenwahl gegen den echten `toolsets`-Import mit ergänztem statt ersetztem
  PYTHONPATH, sonst Skip. `test_dispatch_tool_entry_not_found` war reihenfolgeabhängig, weil
  ein anderes Testmodul ein Fake-`tools.registry` in `sys.modules` hinterließ — jetzt
  explizit leeres Registry.

**Verifikation:** `/usr/bin/python3 -m pytest tests -q -n 8 -p no:cacheprovider` →
1657 passed, 1 skipped, 0 failed (vorher 1638 passed, 2 failed).

## [0.5.37] — 2026-11-18

### 🔒 Pre-Commit: Schema-Token-Budget

Neuer blockierender Check `check_schema_budget()` — ruft
`scripts/tool_schema_audit.py . --max-eager-chars 7000` auf. Die drei eager Tools
kosten derzeit 6.698 Zeichen; waechst eines davon (neue Properties, laengere
Beschreibung), faellt der Commit statt still den Prompt zu vergroessern.

**Verifikation:** `check_schema_budget()` → True; 12/13 Checks gruen.

## [0.5.36] — 2026-11-18

### 🏷️ Katalog-Fähigkeit: `requires_hermes` + generierte Capabilities

- **`requires_hermes: ">=0.23.1"`** deklariert (Hermes validiert die SemVer-Untergrenze).
- **`scripts/gen_manifest_capabilities.py`** — leitet `provides_tools`/`provides_hooks` aus der
  echten `register()`-Registrierung ab (Stub-Context, kein PyYAML-Dump) und schreibt sie ins
  Manifest; `--check` meldet Drift. Die vorher handgepflegte 39er-Liste wich in Format und
  Reihenfolge ab, `manifest_version: 2` fehlte.
- **Pre-Commit-Gate:** `check_manifest_capabilities()` in `.githooks/pre-commit` (blockierend) —
  ein Manifest, das nicht zur Registrierung passt, blockiert den Commit statt still zu driften.

**Verifikation:** `gen_manifest_capabilities.py --check` → OK (39 Tools, 3 Hooks);
`hermes plugins validate` 14/15 grün (Allowlist: `no core override`).

## [0.5.35] — 2026-11-18

### ⚡ Tool-Fläche: −1.063 Tokens pro Turn (2.737 → 1.674)

Nach dem Vorbild des code_intel-Umbaus (v0.6.25) erst gemessen, dann gekürzt:

- **`plan_create`-Schema 6.713 → 2.383 Zeichen (−64 %)** — die `items`-Struktur und die
  Parameter-Wiederholung in der Tool-Beschreibung sind raus; die Feldnamen (inkl.
  `title`-Alias) und die `review_profile`-Werte stehen jetzt kompakt in der
  `tasks`-Beschreibung. Details im Companion-Skill statt im Schema.
- **Eager-Set 5 → 3** (`plan_create`, `plan_current`, `plan_complete`). `plan_update` und
  `plan_status` sind nicht im Loop und kommen über die Bridge. Gemessen:
  10.947 → 6.698 Zeichen eager (−39 %).
- **`scripts/tool_schema_audit.py`** — registriert das Plugin gegen einen Stub-Context und
  weist chars/Tokens pro Tool sowie die Eager-Summe aus; CI-taugliche Budgets via
  `--max-chars TOOL=N` / `--max-eager-chars N` (Exit 1 bei Verletzung).
  Baseline dokumentiert in `references/tool-surface-baseline.md`.

### 🐛 Health-Selbst-Check meldete faelschlich DEGRADED

`_self_check()` importierte die eigenen Module absolut (`importlib.import_module("plan_follow.plan_hooks")`).
Im Host liegt das Plugin als Namespace-Paket und das Verzeichnis nicht auf `sys.path` —
der Banner zeigte „plan_tools/plan_hooks nicht ladbar: ModuleNotFoundError", während beide
Module im selben Prozess liefen (dieselbe Falle, die der Modul-Docstring für Fremdmodule
beschreibt, hier für die eigenen). Neu: `_plugin_module()` nimmt das geladene Modul aus
`sys.modules` (Suffix-tolerant) und importiert sonst relativ über das Host-Paket. Fehler
nennen jetzt Modul + Ursache statt nur die Exception-Klasse.

### 🐛 Tool ohne Beschreibung

`plan_coord_cleanup` wurde ohne `TOOL_DESCRIPTIONS`-Eintrag publiziert — für das Modell ein
Tool ohne Zweck. Beschreibung ergänzt; der neue Test schlägt bei jedem weiteren Fall fehl.

### 🧪 Neue Gates

- **`tests/test_schema_publishing.py`** (6) — jedes registrierte Tool liefert ein echtes
  `parameters`-Objekt, keine deklarierte Property geht bei der Registrierung verloren,
  `required` bleibt erhalten, keine leere Beschreibung, Eager-Summe unter Budget.
  (Der code_intel-Vorfall: 27 LSP-Tools mit leerem Schema, monatelang unbemerkt.)
- **`tests/test_eager_tools.py`** (5) — Eager-Set ist der Hot-Path, idempotent, fail-open
  ohne `toolsets`, keine toten Namen.
- **`tests/test_plan_create_schema.py`** (7) — Budget, dokumentierte Feldnamen, Happy Path
  mit Liste und ohne `id`, Fehler ohne `goal`.
- **`scripts/validate_gate.py`** + `references/core_override_allowlist.txt` — prüft
  `hermes plugins validate` als CI-Gate; der bewusst rote Check `no core override` ist mit
  Begründung allowlistet, ein veralteter Eintrag lässt das Gate fehlschlagen.
  `--self-test` beweist, dass das Gate rot werden kann (3 Fälle).
- **`references/core-override-analysis.md`** — Wirkungsnachweis für den
  `_HERMES_CORE_TOOLS`-Rebind: warum es keine Plugin-eager-API gibt, wie der Rebind wirkt
  (Test gegen die echte Runtime), was er kostet und was beim Nachrüsten einer API zu tun ist.

**Verifikation:** 1645 passed, 1 skipped; `hermes plugins validate` 14/15 grün
(Allowlist: `no core override`).

## [0.5.34] — 2026-11-11

Anlass: Am 11.11. scheiterte `plan_create` in einer Session mit „Tool 'plan_create' does not
exist", dann mit „template is required", und drei Pläne blockierten sich selbst. Eine
Auswertung von 479 Sessions (state.db, nur echte Tool-Ausgaben) ergab ~56 % Fehlschläge beim
ersten Versuch: 65× `Each task needs 'id' and 'name'`, 49× `template is required`, 29×
`Plan could not be created — critical issues remain`, 25× `multi-Template erfordert
params.tasks`, 11× `Tool 'plan_create' does not exist`.

### 🔴 Root-Cause — Auto-Fixes wurden nie angewandt
- **`apply_findings()` verwarf jeden Fix, dessen Schlüssel im Task noch nicht existierte**
  (`if key in task`). Ein Task ohne `verify` bekam den vorgeschlagenen Testbefehl deshalb nie,
  die Nachprüfung fand das Finding erneut und der Plan blockierte sich selbst — genau die
  29 dokumentierten Blockaden. Jetzt Whitelist `APPLYABLE_FIX_KEYS` (verify, files,
  review_profile, depends_on) statt Existenzprüfung.

### 🔴 Der Plan blockiert sich nicht mehr selbst
- **Review-Tasks sind von der Prüfung ausgenommen** (`is_review_task()`): `kind: review`,
  Namensmuster für die Review-Handlung, oder `id: p0` ohne Dateien und ohne echten verify.
  Der vom Template erzeugte p0-Task (`verify: echo '✅ …'`) erzeugte vorher ein CRITICAL-Finding
  gegen den eigenen Plan. Tasks, die Reviews *abarbeiten* („Peer-Review-Kommentare
  einarbeiten"), bleiben bewusst prüfpflichtig.
- **Kein erfundenes pytest für Ops-Pläne:** ohne Projekt-Marker (package.json, pyproject.toml,
  go.mod, Cargo.toml, composer.json, requirements.txt, tox.ini, pytest.ini, Makefile, Gemfile,
  pom.xml, build.gradle[.kts], deno.json, uv.lock, *.csproj, *.sln) wird kein Testbefehl
  eingesetzt. Ohne `repo` wird nicht auf das Agenten-cwd zurückgefallen; `repos` und `~` werden
  aufgelöst.
- **Severity-Trennung:** fehlender verify = Hinweis (IMPORTANT); bewusst wertloser verify
  (`echo`, `true`, `:`) = CRITICAL, auch ohne Projekt-Marker.
- Vorbestehender Bug behoben: die `|| true`-Maskierungsprüfung lag eingerückt im grep-Zweig
  und griff bei `make test || true` nie.

### 🟠 Eingaben robust — ein Fehlerbild statt fünf
- **`normalize_tasks()`** für alle Zweige (top-level `tasks`, `params.tasks`, Template-Tasks):
  Liste, Dict `{id: {...}}`, `{"tasks": …}`, JSON-String, Einzel-Task, Liste von Strings.
  `id` wird String (numerische IDs machten den Task nach dem Reload unauflösbar),
  doppelte IDs werden eindeutig (`T1` → `T1-2`) statt still überschrieben,
  fehlende `id` laufend vergeben, `name` aus `title`/`task`/`summary`/`description`.
  Korrekturen werden unter `normalized` ausgewiesen (sichtbar gekappt).
- **Ein Fehlertext** nennt beide Optionen (`tasks` ODER `template`), mit kopierfertigem Beispiel
  und der Template-Liste. Kaputtes JSON wird als solches gemeldet, nicht als „keine Tasks".
- **`task-dict`-Falle:** ein einzelner Task (`{id, name, …}`) erzeugte vorher drei
  Phantom-Tasks mit den IDs `id`, `name`, `verify`.

### 🟠 Ehrliche Fehlerpfade
- **Review läuft VOR dem Persistieren** (Draft): ein blockierter Plan hinterlässt keine Datei
  mehr auf der Platte. Vorher stand „nicht erstellt" in der Antwort, die Datei lag aber da.
- **`fmt_err` statt `fmt_ok`** bei Blockade und bei Template-Fehlern — keine grüne Success-Box
  mit `error`-Feld mehr.
- **Response kompakt:** max. 3 Findings, nach Severity priorisiert, plus `peer_review_summary`
  mit Zählern und `peer_review_more`. Vorher bis 24 KB Finding-Lawine; `auto-fixes applied`
  wird nur noch behauptet, wenn wirklich etwas angewandt wurde.

### 🟢 plan_follow wird Standard statt Option
- **Die 5 Hot-Path-Tools liegen eager im Tool-Set** (`plan_create`, `plan_current`,
  `plan_complete`, `plan_update`, `plan_status`). Hermes deferrt Plugin-Tools grundsätzlich
  hinter `tool_search`; `plan_create` war damit nur über `tool_describe` + `tool_call`
  erreichbar (2 Extra-Turns, „Tool does not exist"-Fehler). Gemessen: 1834 Tokens Schema pro
  Turn für die 5, die übrigen 34 bleiben deferred (plan_roadmap allein ~850). Fail-open: fehlt
  oder ändert sich `_HERMES_CORE_TOOLS`, bleibt es beim Deferral, mit Warning im Log.
  Bekannter Nebeneffekt: die 5 zählen im GUI-Plugin-Panel als „builtin".
- ⚠️ **Bekannte Einschränkung (Hermes-Seite):** bei ``hermes --resume`` wird das
  Tool-Set gebaut, *bevor* das Plugin geladen wird (im Log: ``tool_search activated``
  1 s vor ``5 tools eager``). Die 5 Tools sind dann in dieser einen fortgesetzten
  Session weiter deferred; ein frischer Start (oder ``hermes prompt-size``) zeigt
  ``plan_follow 5 tools``. Kein Plugin-Bug — Reihenfolge im Hermes-Start.
- **Einmaliger Nudge ohne aktiven Plan:** ab Turn 3, 1× pro Session, nennt den exakten
  Aufrufweg (eager bzw. `tool_call(name='plan_create', arguments={...})`), jede Zeile ≤ 90
  Zeichen (der Banner schneidet bei 96). Nicht in delegierten Kindern, nicht auf
  cron/webhook/headless/kanban/api. Abschaltbar: `PLAN_FOLLOW_NUDGE=0`.

### 🟡 Doku, Tests, Umgebung
- **Schema der echten Toleranz angepasst:** `tasks` ist nicht mehr nur `array` mit
  `required [id, name]` — sonst weist Hermes' Bridge (`tool_call`) genau die Dicts,
  `title`-Tasks und id-losen Tasks ab, die `normalize_tasks` reparieren kann. `kind` und
  `title` sind deklariert, numerische IDs erlaubt.
- **`kind: review` wird persistiert** (`create_plan`-Whitelist), sonst verschwand die
  Review-Ausnahme nach einem Reload wieder.
- **`depends_on` wird stringifiziert** wie die Task-ID: numerische Abhängigkeiten fielen
  vorher still weg (Review meldete „depends_on 1 does not exist", Auto-Fix löschte die
  Abhängigkeit, Plan hatte am Ende `depends_on: []` — ohne Hinweis).
- **Template-Platzhalter entfernt:** `echo 'build: nicht konfiguriert'` & Co. sind
  Scheinprüfungen und blockierten `deploy`/`feature`/`refactoring`/`infrastructure` ohne
  `repo`. Jetzt leer = Hinweis statt Blocker.
- **`free`/`multi` ohne echte Tasks** werden abgelehnt (vorher entstand ein Plan, der nur
  aus dem p0-Review-Task bestand — und der ist von allen Prüfungen ausgenommen).
- `status=warning` nur noch bei tatsächlich offenen critical Findings (vorher auch bei
  „1 auto-fix, 0 offen").
- Nudge-Skipliste enthält `api_server` (Hermes' Plattform-Key) statt nur `api`.
- `coverage.json` (kaputtes 13-Byte-Artefakt) nicht mehr getrackt.
- `plan_create`-Beschreibung und Schema sagen die Wahrheit (kein „TEMPLATE IS REQUIRED",
  `free` in der Template-Liste, Beispiel, Review-Semantik). Companion-Skill v1.7.0: korrekter
  Aufrufweg, task/template-Semantik, Ops-Plan-Abschnitt neu.
- Templates aufgeräumt: Review-Schritte mit `kind: review`, Status-`echo`-Verifies entfernt,
  `research`-Checks ohne maskierendes `echo`.
- **+99 Tests** (1521 → 1620, kein Skip), u.a. `tests/test_plan_create_contract.py` mit den fünf
  Fehlersignaturen aus dem Incident als Contract. Coverage 91,03 % (Gate 90).
- Test-Umgebung dokumentiert: das kaputte repo-lokale `.venv` (ohne pip/rich) ist entfernt,
  CONTRIBUTING nennt `HERMES_PYTHON` / `~/.hermes/hermes-agent/venv/bin/python3`,
  `pyproject.toml` hat `[project.optional-dependencies] dev`. `.coverage` nicht mehr getrackt.

## [0.5.33] — 2026-11-11

### 🔴 Critical — der Banner behauptete Zustände, die nicht auf der Platte standen
- **Disk-Freshness statt Prozess-Cache.** `STATE.active_plan` gilt nur noch, solange die Signatur der Plan-Datei (mtime_ns, Größe, sha256) unverändert ist. Andernfalls wird neu geladen; ist die Datei weg, wird der Cache geleert. Ohne Signatur (Altbestand/Restart) ist die Datei autoritativ. Vorher meldete der Banner am 11.11. „CURRENT TASK: t1 — 1/15“, während die Datei 14/14 completed war.
- **`get_current_task_fresh(session_id)`** ist der einzige Banner-Einstieg: Disk-Stand plus Besitzprüfung (`coord_state` session → plan_id). Ein Gateway-Prozess zeigt damit nicht mehr den Plan einer fremden Session. Lesezugriffe adoptieren keinen Plan mehr (`_get_active_plan(recover=False)`).
- **Der Renderer schreibt nicht mehr.** `_build_tts_banner()` rief `_save_plan()` auf und konnte so einen veralteten In-Memory-Stand über den neueren Disk-Stand schreiben (inkl. `.bak`, `plans_index.json`, Git-Commit). TTS-Events liegen jetzt in `~/.hermes/shared/tts_queue.json`; der Renderpfad liest nur, den Water mark setzt `post_tool_call`.
- **Keine Subprozesse im Renderpfad.** `check_drift` und `get_git_status` (je 10 s Timeout pro Repo) laufen im Observer-Hook und füllen Snapshots; der Banner liest sie nur.
- **Abschluss-Epilog statt Dauer-Banner.** Bei erledigtem Plan ist der Banner stumm, bis auf zwei Zeilen („✅ Plan abgeschlossen …“ + berechnete Offen-Liste), genau einmal pro (plan_id, session_id). Abschluss wird aus den Tasks berechnet — plan-level `status` schreibt keine Codezeile; `current_task is None` allein trifft auch Abbrüche.
- **Provenienz-Zeile** in jedem Banner: `Stand | Quelle (Disk, mtime) | Tasks n/m | Cache`. Falschmeldungen sind damit von echten Fortschritten unterscheidbar.

### 🟠 Schreibpfad — Lost Updates verhindert
- **`PlanConflictError`**: `_save_plan` vergleicht vor dem Schreiben die Disk-Signatur mit der geladenen. Hat ein anderer Prozess geschrieben, wird nicht überschrieben; der eigene Stand landet als `<plan_id>.conflict-<ts>.json`.
- **Atomares Schreiben**: `tempfile.mkstemp` + `fsync` + `os.replace`, `.bak` aus dem alten Inhalt, Signatur wird NACH dem Write gesetzt (sonst Konflikt mit sich selbst).
- **`PlanGoneError`**: ein archivierter Plan wird nicht wiederbelebt.
- **`plan_for_write()`**: mutierende Tools (complete/update) laden frisch von der Platte statt auf einem beliebig alten Objekt zu arbeiten.
- **`_load_plan` tolerant**: kaputtes JSON/OSError liefert `None` + Warnung statt einer Exception im Hook.
- **`plans_index.active_plan_id`** wird nur noch bei gesetztem `current_task` geschrieben; ein erledigter Plan gilt nicht mehr als aktiv.

### 🟡 Locks
- **`PLAN_FOLLOW_LOCKS` (Default aus)**: kein Auto-Lock, kein Lock-Block im Banner. Die Fehlerklasse „Lock-Leiche auf abgeschlossenem Plan“ entfällt im Normalfall.
- **Release im Lifecycle**: `complete`/`abort`/`archive`/`delete` und Session-Ende; Housekeeping läuft auch ohne aktiven Task (vorher early return → nichts wurde je aufgeräumt).
- **Heartbeat + Owner-Liveness**: Locks tragen `heartbeat`; `cleanup_stale_locks` gibt nur frei, wenn zusätzlich die Besitzer-Session fehlt oder selbst stale ist. Ein 45-Minuten-Lock einer aktiven Session bleibt.
- **Einheitliche Schwellen** `LOCK_STALE_MIN=30` / `SESSION_STALE_MIN=60` für Anzeige und Cleanup (vorher 30 vs. 120).
- **Session-ID aus dem Hook-Payload** statt prozessglobalem `get_session_id()`.

### 🟡 Health & Tool-Check
- **Kein `find_spec`/`import_module` mehr für Fremdmodule**: Der Check maß `sys.path`. Im Hermes-Prozess liegt das Plugin-Verzeichnis dort nicht — deshalb „plan_follow/code_intel nicht importierbar“, während die Tools liefen. Jetzt `sys.modules` + Selbst-Check der eigenen Attribute.
- **Flap-Dämpfung**: DEGRADED erst nach zwei aufeinanderfolgenden Fehlschlägen; ein einzelner Fehlschlag ist ein Hinweis.
- **Zeitstempel** (`checked_at`, „geprüft vor Ns“) und **HTTP-Checks nur mit `PLAN_FOLLOW_VERBOSE_HEALTH=1`** (kosteten bis zu 6 s pro Turn).
- **Tool-Check-Banner**: eine Zeile aus dem geladenen Zustand, keine Imports, keine hartkodierte Tool-Hierarchie („unbekannt“ = `?`, nicht ❌).
- **Fehler werden sichtbar**: jeder Banner-Teil hat einen eigenen Guard und rendert `⚠️ Banner-Teil <name> fehlgeschlagen: <Typ>` statt `except Exception: pass`.

### Changed (Verhalten)
- **`review_failed`-TTS-Event entfernt** — es hatte nie einen Writer (nur Leser).
- **`plan_follow/hooks/` gelöscht** — zweiter Hook-Baum, dessen `__init__.py` ein nicht existierendes `hooks/base.py` importierte; `breaker.py` war eine Kopie. `tests/test_breaker.py` prüft jetzt `plan_hooks`.
- **Layout**: Box wird zentral gepolstert (einheitliche Breite, < 1500 Zeichen im Normalfall).
- **Drift-Warnung** einmal pro Änderung statt in jedem Turn.

### Tests
- **1556 Tests** grün (vorher 1521). Neu: `test_banner_freshness`, `test_tts_pure`, `test_lock_lifecycle`, `test_health_flap`, `test_banner_provenance`, `test_banner_side_effects`, `test_save_conflict`, `test_epilogue`; Test-Migration für `test_hooks`, `test_hooks_coverage`, `test_tts_markers`, `test_health`, `test_plan_follow`, `test_review_integration`.
- `scripts/check_isolation.sh`: Ausnahme für `shared/tts_queue.json|lock`; Lauf mit laufendem Gateway bleibt grün.

## [0.5.32] — 2026-11-10

### 🔴 Critical — Datenverlust durch die Testsuite
- **Test-Isolation auf Import-Ebene** — `tests/conftest.py` bog bisher nur `plan_core.PLANS_DIR` um (und das auch nur in 7 von 37 Testfiles). Die autouse-Fixture schrieb `"{}"` in ALLE `*.json` des ECHTEN `~/.hermes/plans` und `rmtree`'te Unterordner. Am 10.11.2026 wurden so 81 Pläne, `plans_index.json`, `archived/` und `templates/` zerstört — bei 1480/1480 grünen Tests. Jetzt werden alle sieben Import-Zeit-Pfadkonstanten (`plan_core.PLANS_DIR/PLANS_INDEX/ARCHIVE_DIR/ROADMAPS_DIR`, `plan_templates.TEMPLATES_DIR`, `plan_suggest._TRACKING_FILE`, `coord_state.SHARED_DIR`) auf ein tmp-Root umgebogen, inkl. fail-fast-Assertion pro Test. `except Exception: pass` im destruktiven Block entfernt.
- **Write-Guard im Produktionscode** — neues `tools/paths.py` mit `assert_writable()`; aufgerufen in allen Schreib-Primitiven (`_save_plan`, `_update_plans_index`, `_clear_plans_index`, `_ensure_dirs`, `coord_state._atomic_write`, `save_user_template`, `delete_user_template`, `_ensure_tracking_file`, `archive_plan`, `delete_plan`, `restore_plan`, `plan_git_init`). Aktiv bei `PLAN_FOLLOW_TEST_GUARD=1`.
- **`_save_plan` verweigert kaputte Pläne** — `ValueError` ohne `plan_id` oder ohne `tasks`; vor dem Überschreiben eines Plans mit Inhalt wird ein `.json.bak` angelegt.
- **Env-Overrides für Isolation** — `PLAN_FOLLOW_PLANS_DIR`, `PLAN_FOLLOW_ROADMAPS_DIR`, `PLAN_FOLLOW_SHARED_DIR` wirken bereits beim Import (auch für Subprozesse/Skripte).
- **`scripts/check_isolation.sh`** — CI-Beweis: Manifest vor/nach der vollen Suite muss identisch sein.

### Fixed
- **Hook-Regression `session_end` → `on_session_end`** — der falsche Name wurde bei jedem Load nur als WARNING gemeldet; `_register_hooks` prüft die Namen jetzt gegen die Hermes-`VALID_HOOKS`-Liste und protokolliert Fehler als ERROR (`HOOK_REGISTRATION_ERRORS`).
- **Companion-Skill wurde nie registriert** — `_register_skill` suchte `skills/plan-follow.md`, real heißt die Datei `skills/SKILL.md`. Jetzt Fallback auf beide Namen + `logger.error` wenn keine Datei existiert; der Test in `test_init.py` ist nicht mehr bedingt formuliert.
- **Banner-Recovery ohne Session-Leak** — nach einem Hermes-Restart blieb der Task-Banner stumm, bis ein `plan_`-Tool lief. Jetzt wird beim ersten Turn einer Session (`is_first_turn`) einmalig von Disk adoptiert — aber nur, wenn die Session den Plan besitzt (`coord_state.get_session`), sonst nicht. Regressionstest: zwei Sessions, kein Cross-Banner.
- **Circuit-Breaker las `error`** — Hermes sendet `error_type`/`error_message`; der Fallback auf `result` schrieb die komplette Tool-Ausgabe (bei `terminal` die volle stdout) als "Fehlertext" in den Banner. Jetzt `error_type: error_message`, Platzhalter wenn leer.
- **`plan_list` unbrauchbar** — 82 Einträge, 80 leere 2-Byte-Dateien, alle als `is_active: true` (Vergleich `None == None`). Leere/beschädigte Dateien werden übersprungen, `is_active` nur bei gesetzter `active_plan_id`, Sortierung nach `created`, Default-Limit 20 mit `total`/`has_more`.
- **Honcho-Fallback entfernt** — `POST /v3/workspaces/{ws}/conclusions/query` ist semantische Suche (HTTP 422 ohne observer/observed), Workspace/Peer passten nicht zu `~/.hermes/honcho.json`, und Honcho speicherte nur die `plan_id`. `_load_plan_state_from_honcho()` ist jetzt ein No-op.
- **`plans_index.json`-Timestamps** — `active_since` war naiv/lokal, `last_updated` UTC-aware (Vergleiche 1-2h falsch, `TypeError` möglich). `created` wird UTC-aware geschrieben, Bestandswerte werden konvertiert (`_to_utc_iso`).
- **`rich` und `PyYAML` waren undeklariert** — das Plugin-`.venv` konnte 13 Testdateien nicht einsammeln. `_fmt.py` hat jetzt einen reinen Text-Fallback (12 Formatter, 300 Aufrufstellen unverändert), `plan_templates.py` behandelt PyYAML optional; beide sind in `pyproject.toml` (`dependencies`) und `plugin.yaml` (`python_dependencies`) deklariert. `build-backend` korrigiert (`setuptools.build_meta`).

### Changed (Verhalten)
- **`create_plan()` gibt `None` bei leeren Tasks** — statt in die neue `_save_plan`-Sperre zu laufen (`ValueError`). Rückgabetyp jetzt `Optional[str]`.
- **`plan_list`-Sortierung** — `created` hat nur Sekundengenauigkeit; bei Gleichstand entscheidet die Datei-mtime (zuletzt geschrieben = neuer).
- **`plan_roadmap` mit fehlendem `name`** — der Hinweis nennt jetzt den Parameter `name=<name>`, auch wenn (noch) keine Roadmap existiert.
- **Aufräumarbeiten nach dem Datenverlust** — die 80 leeren 2-Byte-Plan-Dateien in `~/.hermes/plans` wurden gelöscht; erhalten bleiben die zwei echten Pläne (`2026-11-10-code-intel-hermes-v0231-kompatibilitaet`, `2026-11-10-plan-follow-v0231-fixes`). Keine Rekonstruktion aus `state.db`.

### Tests
- **An das neue Verhalten angepasst** — `test_list_plans_skips_missing_tasks_key` (Dateien ohne `tasks` werden übersprungen), `test_on_post_tool_call_error_result_fallback` (kein `result`-Fallback, Platzhalter statt Tool-Output), `test_git_skip_on_no_git` (Plan braucht mindestens einen Task), `TestLoadPlanStateFromHoncho` (5 Tests durch 2 No-op-Assertions ersetzt).
- **Neu** — `tests/test_status.py` (8), `tests/test_breaker_fields.py` (5), `tests/test_write_guard.py` (14), `tests/test_hook_names.py` (4), `tests/test_fmt_fallback.py` (2), `tests/test_banner_recovery.py`, `tests/test_base.py::TestIndexTimestamps` (4), `tests/test_templates.py::TestP0OptOut` (5).
- **`scripts/check_isolation.sh`** — Manifest-basierter Beweis, dass die Suite `~/.hermes/{plans,roadmaps,shared}` unberührt lässt (ignoriert nur Laufzeitdateien des Live-Gateways).

### Added
- **`p0_review`-Opt-out** — `plan_create(p0_review=false)` (bzw. `params.p0_review`) überspringt den automatischen p0-Peer-Review-Task. Default bleibt `true`.
- **Doku/Manifest auf Ist-Stand** — `plugin.yaml` nennt jetzt 39 Tools, 3 Hooks, 13 Templates; `hooks` enthält `on_session_end`. Companion-Skill auf v1.5.2 (Banner-Frequenz, Recovery-Semantik, Write-Guard).


## [0.5.30] — 2026-07-07

### Fixed
- **plan_update Schema um plan_id ergänzt** — `plan_id` jetzt als optionales Property im JSON-Schema deklariert (Handler hatte es schon seit v0.5.29)
- **test_coord_state.py: JSON-Parse-Tests gefixt** — Tests erwarteten JSON-Output, Handler gibt Rich-formatierten Text zurück

## [0.5.29] — 2026-07-04

### Fixed
- **plan_create akzeptiert jetzt top-level `tasks` auch mit template** — `tasks` werden automatisch in `params.tasks` gemerged (bisher nur via `params={"tasks": [...]}`)
- **Error-Message zeigt alle 12 Templates** — dynamisch aus `get_template_names()` statt hardcodierter 7er-Liste

### Added
- **Neues `free` Template** — ohne TDD-Zwang, review_profile=none, Tasks direkt via `tasks` oder `params.tasks`

[0.5.28] — 2026-06-30

### Fixed
- **Doppelter README_AUTO-Block entfernt** — zweiter Block zwischen Architecture und Limitations war stale

[0.5.27] — 2026-06-29

### 📝 README-Verbesserungen

- **README_AUTO Marker hinzugefügt** — Generator erkennt jetzt 39 Tools in 4 Kategorien (CRUD, Advanced, Git, Review)
- **Limitations-Sektion** — Neu: Session Isolation, Review Profiles, Git Branching
- **Subagent-Integration dokumentiert** — Auto-Review, Profiles, Hooks
- **Header aufgewertet** — Inspirierender Title + aktuelle Metriken (v0.5.27, 1480+ Tests)
- **Stale Version gefixt** — Architektur-Sektion zeigte v1.1.0 statt v0.5.x

## [0.5.26] (2026-06-29)

### Removed
- **Hardcodierte Frameworks:** `_detect_project_type()` entfernt medusa, nextjs, react dependency-scan
- **Dead Code:** Duplicate Tool-Handler aus plan_suggest.py (Relikt aus Monolith-Split v0.5.7)

### Changed
- **Framework Detection:** _detect_project_type() ist jetzt rein marker-basiert (package.json, go.mod, pyproject.toml, Cargo.toml, composer.json, Gemfile)

### Tests
- 5 Framework-spezifische Tests entfernt, 60 Tests passed


## [0.5.25] - 2026-06-28

### Changed
- **Performance: Tool-Schema-Deduplizierung** — `__init__.py` von 933→143 Zeilen (-86%), Tool-Metadaten via Import aus `tools/descriptions.py` + `tools/schemas.py`
- **Performance: Koordinations-Banner** — 30s TTL Cache + Change-Detection + Compact-Mode (1-Zeiler wenn unverändert)
- **Pre-Commit Hook** — Coverage-Gate nur bei vollem Test-Durchlauf, MODULE_TEST_MAP erweitert

### Fixed
- **Test-Isolation:** 9 Test-Failures in test_hooks_coverage, TestReviewBanner, mcp_server_coverage gefixt
- **Cache-Poisoning:** conftest.py mit autouse Fixture für Koordinations-Cache-Reset
- **pre-commit hook:** Ruff I001 Import-Order in Tests

### Added
- **test_base.py:** 10 Tests für tools/base.py Error-Handling (uuid, JSON/OSError, __getattr__)
- **test_task.py:** 6 Tests für tools/task.py Edge Cases (plan_id_override, parallel_groups)
- **test_plan_mgmt.py:** 9 Tests für tools/plan_mgmt.py (relative dates, validation, errors)
- **test_plan_core.py:** 14 Tests für plan_core.py (__getattr__ lazy imports, __setattr__, HONCHO defaults)

## [0.5.24] - 2026-06-27

### Fixed
- **Test-Failures:** 3 pre-existing Failures in test_auto.py gefixt (_get_repos os.getcwd Mock)
- **Coverage-Lücken:** health.py 100%, validation.py 93.58%, roadmap_data.py 88.28%
- **mcp_server.py:** sys.path.insert(0) durch from . import plan_core ersetzt

### Added
- **test_health.py:** 16 Tests für health.py Error-Pfade
- **test_validation.py:** 19 Tests für validate_plan (deps, profiles, groups, git-branch)
- **test_roadmap_data.py:** 23 Tests für roadmap CRUD + Parser

## [0.5.23] - 2026-06-27

### Added
- **plan_duedate: relative Dates** — unterstützt jetzt +2d, +1w, tomorrow (ISO-8601 bleibt)
- **plan_git_*: repo-Parameter** — optionaler repo=<path> pro Tool + CWD .git Fallback

### Fixed
- **_format_phase_detail character-split:** Gleicher Type-Guard wie in _phase_to_plan_tasks

## [0.5.22] - 2026-06-27

### Fixed
- **parallel_groups KeyError:** Auto-Create fehlender Task-IDs aus parallel_groups in create_plan()
- **plan_roadmap to_plan character-split:** Type-Guard in _phase_to_plan_tasks() bei tasks-als-String
- **plan_roadmap show character-split:** Gleicher Type-Guard in _format_phase_detail()

## [0.5.21] - 2026-06-27

### Removed
- **P6: Dead Code Bereinigung** — backward-compat stubs tools/handlers_*.py gelöscht (51 Zeilen)
- **conftest.py:** Veraltete handler_*-Einträge aus mock_fmt-Fixture entfernt

## [0.5.20] - 2026-06-27

### Added
- **P2: tools/git.py Coverage 42%→100%** — 59 neue Tests für alle 9 Git-Handler
- **P5: mcp_server.py Coverage 74%→94.74%** — 15 neue Tests für MCP-Server
- **Multi-Template Bugfix:** Falscher Indent in Zeile 462 gefixt (ERROR immer returned)

### Changed
- **Gesamt-Coverage: 90.42% → 93.52%** (4584 Stmts, 297 Miss)
- **1388 Tests** (+75 seit v0.5.19)

## [0.5.19] - 2026-06-27

### Added
- **Coverage-Sprint P1:** Coverage von 82.88% auf 90.34% gesteigert
  - `hooks/breaker.py` 0%→100%, `hooks/__init__.py` 0%→100%
  - `tools/config.py` 0%→100%, `tools/schemas.py` 0%→100%, `tools/descriptions.py` 0%→100%
  - `tools/coordination.py` 68%→100%
  - `plan_hooks.py` 87%→100%, `plan_review.py` 81%→100%, `plan_sync.py` 87%→100%
  - `plan_templates.py` 52%→99%, `plan_todo.py` 70%→92%
  - `plan_decompose.py` 85%→96%, `plan_peer_review.py` 88%→93%
- **Neue Test-Dateien:** test_breaker, test_config_module, test_coordination, test_templates_and_todo, test_hooks_coverage, test_decompose_coverage, test_sync_coverage, test_review_coverage, test_peer_review_coverage
- **Bug gefunden:** `multi` Template in plan_templates.py Z.462 — falscher Indent, immer Error

## [0.5.18] - 2026-06-27

### Changed
- **Modul-Split abgeschlossen:** handlers_*.py Funktionen in logische Module verteilt
  - `tools/handlers_crud.py` → `tools/task.py`, `tools/status.py`, `tools/auto.py`, `tools/plan_mgmt.py`, `tools/validation.py`, `plan_templates.py`, `plan_suggest.py`
  - `tools/handlers_git.py` → `tools/git.py`
  - `tools/handlers_misc.py` → `coord_state.py`, `plan_decompose.py`, `plan_sync.py`, `plan_suggest.py`
  - `tools/handlers_review.py` → `tools/review.py`
- **plan_tools.py:** Importiert jetzt direkt aus neuen Modulen statt via backward-compat Stubs
- **conftest.py:** `mock_fmt`-Fixture patcht jetzt alle neuen Modul-Standorte

## [0.5.17] - 2026-06-27

### Changed
- plan_tools.py Module-Split: 37 Handler in tools/handlers_*.py ausgelagert
- plan_tools.py ist jetzt eine Re-Export Facade (Rückwärtskompatibel)
- Coverage von 71% → 83% durch Wegfall von 914 Zeilen Dead Code

### Removed
- tools/handlers_crud.py, handlers_git.py, handlers_misc.py, handlers_review.py:
  Alte ungenutzte Duplikate gelöscht, durch echte Implementierungen ersetzt

## [0.5.16] - 2026-06-26

### Added
- Cross-Session Warnung in post_tool_call Hook (terminal() auf test/build/git)
- Cross-Session Git-Check in handlers_git.py (sync/push prüft andere Sessions)
- Cross-Session Git-Check in auto.py (auto_commit/auto_push prüft andere Sessions)
- Coordination-Banner: Repo-Konflikt-Warnung bei Überschneidungen

## [0.5.15] - 2026-06-26

### Fixed
- coord_state.py: fcntl flock für Race-Condition-Schutz bei atomic_read/atomic_write
- coord_state.py: logger.warning bei atomic_write-Fehlern hinzugefügt
- coord_state.py: logger.debug bei Notification-Fehlern hinzugefügt
- plan_hooks.py: logger.debug in _cached_or_fresh() bei fetcher-Fehlern
- plan_hooks.py: logger.debug in allen banner-builder except:pass Blöcken (10+ Stellen)
- plan_tools.py: f-string → %s-Formatierung in logger.warning() (P1 Bug)
- plan_tools.py: Exception-Message sanitizing in plan_pr_create_tool

## [0.5.14] - 2026-06-25

### Fixed
- plan_update Bug: plan_id wird durchgereicht

## [0.5.10] - 2026-06-24

### Changed
- Kanban-Integration revertiert
- Cross-Session Koordination via coord_state.py
