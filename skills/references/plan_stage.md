# Stage-Gate in plan_follow (ab 0.6.0)

Das fruehere Plugin `agentiker-stage` ist als Paket `plan_stage/` in `agentiker-plan-follow`
aufgegangen. Ein Plan-Task fuer Code-Arbeit bekommt automatisch einen Stage-State; der
Abschluss (`plan_complete`) ist erst nach dem gruenen Gate der letzten Stufe moeglich.

## Opt-out-Regel (Entscheidung 2026-12-20)

- Kein Stage-State fuer `kind` in `docs`, `documentation`, `research`, `analysis`, `spec`, `ops`,
  `review`, `plan`, `report`.
- Explizit aus: Task-Feld `stage: false` / `stage=false` (wird persistiert; fehlt das Feld, ist Stage an).
- Alles andere (feature/fix/refactor/…, auch ohne kind mit `verify`) bekommt Stage.

## Auto-Init (ab 0.6.1)

- `ensure_stage_state` loest das Repo auf: repo-Argument > `task.repo` > git-Toplevel der
  deklarierten `files` > `cd` im `verify`-Command (auch Prefix/Quotes/mehrzeilig/`$(...)`).
  Ist kein Repo aufloesbar, entsteht kein State (logger.warning).
- Explizite Repo-Pfade werden expandiert/absolutiert und nur als existierendes Verzeichnis
  akzeptiert; absolute `files` innerhalb des Repos speichert der State repo-relativ
  (`plan_stage.gates.normalize_files`, ebenso in `_implement_gate`/`tree_fingerprint`).
- `BRIEFING.md` liegt beim Anlegen im Task-Ordner. Aktive Legacy-States ohne repo-abhaengiges
  gruenes Gate (implement/verify/review/release) repariert `ensure_stage_state`: repo/files,
  `base_head`, `gate_fingerprint` neu, History-Eintrag `by=repair`.

## Task-Lebenszyklus (ab 0.6.2)

- States von Code-Tasks sind nur `active`, wenn der Task laeuft (`current_task` oder
  `status=in_progress`); kuenftige Tasks sind `pending` (ohne `base_head`).
- `activate_plan(plan_id, repo="")` aktiviert laufende Tasks, setzt `base_head` auf das
  aktuelle HEAD (Task-Start), zieht Legacy-`base_head`/Fingerprints nach und demotiert
  unberuehrte Geschwister auf `pending`.
- Session-Bindung (`sessions.json`, `state.session_id`) zeigt auf den aktuellen Task;
  `plan_complete` aktiviert und bindet den Folge-Task.
- `stage status` zaehlt `pending`; Gate/Advance auf pending schlaegt fehl. `pending` blockt
  `plan_complete` mit eigenem Text.

## Sync plan_update -> State und `stage op=update` (ab 0.6.3)

- `plan_create`/`plan_update` persistieren `globs` (Liste, wie `files` normalisiert);
  `plan_update` akzeptiert `files`, `globs`, `verify`, `depends_on`, `name`, `kind`, `stage`
  (bool), `status` (pending|in_progress|aborted|blocked; `completed` nur ueber
  `plan_complete`), `review_profile`, `parallel_groups`; `task_id` darf fehlen, wenn
  `changes` nur `parallel_groups` enthaelt (planweite Aenderung, `scope: "plan"`).
- Nach jedem `plan_update` werden Aenderungen in den vorhandenen Stage-State
  uebernommen (`plan_stage_bridge.sync_stage_state`, History `by=sync`):
  - `files`/`globs`: Union (nur ergaenzen, nie entfernen)
  - `verify`: folgt dem Plan (`task.verify` wird uebernommen, altes `verify`-Gate entfernt,
    `stale` zurueckgesetzt — ab 0.8.26); `goal`: nur setzen, wenn im State leer
  - `grade`: nur hochstufen S<M<L (`grade_for_task` aus kind/review_profile), `stages` neu
  - Opt-out (`stage=false` oder `kind` in OFF_KINDS): pending/aktive States -> `aborted`
    (Blockade weg, History `by=opt_out`, Reason `opt-out (sync)`); `stage=true` bzw. `kind` wieder
    Code hebt genau diese Sync-Opt-outs wieder auf (`by=reactivate`). Ein manuelles
    `stage op=update opt_out=true` (Reason `opt-out (update)`) bleibt endgueltig (eingefroren).
  - done/aborted sind eingefroren (normale Updates ignoriert); `stage=true` ohne Flag ist ein
    gueltiger No-op (kein Fehler)
  - Grade-Anhebung auf `pending` setzt `stage` auf die neue erste Stufe (`understand`), aktive
    States behalten ihre laufende Stufe
  - `review.py:_scope_fingerprint` enthaelt `globs` (Review wird bei Glob-Aenderung ungueltig)
- `stage op=update task_id=... files=... globs=... verify=... goal=... grade=... opt_out=true`
  wendet dieselbe monotone Regel direkt an (`by=update`; `verify`/`goal` nur wenn leer),
  schreibt bei Aenderung BRIEFING.md neu und meldet `changed/applied/ignored`. Mindestens
  ein Feld/opt_out ist Pflicht.
- `stage op=restart` uebernimmt `verify` aus dem aktuellen Plan-Task (Fallback: State-Wert,
  explizites `verify`-Argument gewinnt).
- `gate_fingerprint` bleibt unangetastet: erweiterte `files`/`globs` aendern den
  `tree_fingerprint` -> `refresh_stale` markiert ehrlich stale, bis das Gate neu laeuft.

## Grade und Stufen

| Grade | Stufen | Weiter |
|---|---|---|
| S | implement -> verify | gruenes Gate advance't automatisch (`auto_advanced: true`) |
| M | understand -> implement -> verify -> review | gruenes Gate advance't automatisch (Default; abschaltbar) |
| L | understand -> design -> implement -> verify -> review -> release | manuell (`advance`) |

Auto-Advance steuern: `<repo>/.stage.json` `"auto_advance": "SM"` (Default; `"S"` nur S,
`"SML"`/`true` alle, `""`/`false` aus; ungueltig -> Default) und pro Aufruf
`stage(op=gate, advance=true|false)` (uebersteuert die Config).

Grade-Mapping (aus plan_follow-Task): `review_profile=full` oder kind release/deploy/infrastructure -> L;
review_profile unit-test/api-route/ui-component/security oder kind feature/fix/bugfix/refactor/test -> M; sonst S.

## Tool `stage` (deferred, 12 Ops, Toolset plan_follow)

`start` (auch `plan_id=`/`worktree=true`), `current`, `brief`, `gate`, `advance`, `back`,
`review` (Delegate-Payload + Nonce), `update` (monoton: files/globs/verify/goal/grade,
opt_out), `status`, `abort`, `cleanup`, `restart`.
Tote Ops `next`/`lesson`/`handoff` sind seit 0.8.34 entfernt (0/2067 Calls in 12 Tagen) —
unbekannt → `Unbekannter op`.
State: `$HERMES_HOME/plugin-data/agentiker-stage/<plan_id|manual>/<task_id>/state.json`
(Env `STAGE_GATE_DATA_DIR`), atomar unter `.lock`. Task-Ordner enthaelt `BRIEFING.md`,
`VERIFY.log`, `REVIEW.md`/`REVIEW_PROMPT.md`.
Kompakt-Vertraege (A5, 2027-01-01): `op=status` liefert Default die neuesten 25 States
(`count`/`shown`/`truncated`), `verbose=true` alle; `op=review` liefert Default `prompt`-Pfad,
`nonce` und `delegate_args` (context_file), `verbose=true` den fertigen `delegate_block`.
Orphan-Hygiene (C3, 2027-01-01): `op=cleanup` entfernt Worktree/Branch (nach done/abort/pending)
und verwaiste State-Ordner (Plan fehlt oder Task nicht mehr im Plan, `orphan=true`);
`dry_run=true` meldet nur (`would_remove`). Aktive States verweigern cleanup.

## Release durchs Stage-Gate (C4, 2027-01-01)

- Release-Tasks (kind=release) bekommen KEIN pauschales `stage: false` — sie laufen durch
  Stufen/Gates (Grade L: Review ueber `subagent_stop`/`plan_review_result`, B2). `stage: false`
  nur mit Begruendung (reine Doku-/Ops-Releases) setzen.
- `verify` des Release-Tasks: `scripts/release_preflight.sh` (Version konsistent, README
  aktuell/generiert, volle Suite) — gruen VOR Tag/Push (Lehre 0.8.32: Coverage-Fail wurde
  erst im verify_release.sh NACH dem Tag sichtbar).
- release-Gate (`_release_gate`): verify-Evidence frisch — `.stage.json` `release.require_files`
  (z. B. `["VERSION", "CHANGELOG.md", "README.md"]`) erzwingt die geaenderten Release-Dateien;
  `VERSION` muss geaendert sein; optional `build_command`.

## Gates

- `understand`: `NOTES.md` im Task-Ordner; `design`: `DESIGN.md`. Bei `strictness=enforce`
  zusaetzlich: NOTES.md nennt mind. einen deklarierten Pfad/Glob, DESIGN.md nennt Pfad/Glob
  oder verify.
- `implement`: nur deklarierte `files`/`globs` geaendert (Working Tree + Commits ab `base_head`;
  untracked Dateien einzeln via `git status --porcelain -uall`). Scope-Fail liefert `suggested`
  (fertiger `stage(op=update, files=[…])`-Aufruf mit files-Union inkl. Offender) und nennt
  ihn in `next` (A2, 2027-01-01).
- `verify`: `verify`-Command Exit 0 (Timeout `STAGE_GATE_VERIFY_TIMEOUT`, Default 300 s).
- `review`: plan_follow `review_result=pass` (Scope-geprueft) hat Vorrang; ohne review_result
  zaehlt `REVIEW.md` mit Verdict `pass` (Nonce-Pfad ueber `stage(op=review)` + `subagent_stop`).
  Grade M verlangt zusaetzlich eine Selbstcheck-/Findings-Sektion in REVIEW.md (Verdict allein
  ist rot; Subagent-Reviews ausgenommen); Grade L verlangt eine frische Quelle
  (plan_follow review_result oder `subagent_stop` — REVIEW.md allein reicht fuer L nicht)
  (B2, 2027-01-01).
  Findings mit Schwere `high|critical|blocker|error|important` (`[high]`, `severity: high`,
  `"severity": "error"` in issues) machen das Gate rot, auch bei Verdict/Status pass.
- `release`: verify-Evidence frisch (gleicher Fingerprint), `.stage.json`
  `release.require_files` (Default `["CHANGELOG.md"]`) geaendert, `VERSION` geaendert wenn im
  Repo vorhanden, optional `.stage.json` `release.build_command` Exit 0 (Log `BUILD.log`,
  Timeout `release.build_timeout_s` oder `STAGE_GATE_VERIFY_TIMEOUT`).

## Integration mit plan_follow

- **Auto-Init**: `plan_create`/`plan_update` legen den State an (`plan_stage_bridge.py`) und binden
  ihn an die plan_follow-Session (`sessions.json` + `state.session_id`).
- **Abschluss-Gate**: `plan_complete` verweigert bei aktivem Stage-State / unlesbarem State und
  nennt den naechsten stage-Op.
- **Banner**: die Stage-Zeile steht im `[PLAN]`-Task-Header; das stage-eigene `pre_llm_call`-Banner
  erscheint nur fuer manuelle States (`plan_id` fehlt).
- **Hooks** (ueber plan_hooks-Wrapper): `pre_verify` (Nudge, bei `strictness=enforce` block),
  `post_tool_call` (markiert verify-Evidence stale), `subagent_stop` (REVIEW.md mit Nonce).
- **Verify-Dedupe**: `plan_complete(auto_verify=true)` prueft cached-first einen frischen gruenen
  verify-Gate-Eintrag (`cached_verify_pass`) VOR dem Gate-Lauf und startet den verify-Command
  nicht erneut; ohne Cache faehrt bei State auf Stufe `verify` das Gate selbst (ein Lauf).
- **Review-Dedupe**: Stage-Review-Gate akzeptiert `review_result=pass` aus plan_follow.
- **Telemetrie**: `state.telemetry.gates.<stage>` fuehrt `runs/pass/fail/duration_s/
  last_duration_s/duration_max_s/fail_reasons` (Gruppen via `classify_fail_reason`);
  `status_metrics` liefert zusaetzlich `gate_runs`, `gate_duration_s`,
  `gate_duration_avg_s`, `gate_duration_max_s`, `fail_reasons`. `run_gate` traegt
  `duration_s` pro Eintrag; `op=gate`/Review-Hook speisen die Telemetrie (idempotente
  Review-Wiederholungen zaehlen nicht doppelt).
- **Bridge**: `plan_stage_bridge.py` ist seit 0.6.12 ein duenner Adapter: die Logik lebt
  in `plan_stage.state/gates/tool`, die Bruecke uebersetzt `StageError` in `StageBridgeError`,
  bewacht Test-Writes und reicht `_load_plan_safe`/`git_head` durch; `build_initial_state`
  delegiert an `create_state` (`status`/`base_head`); `save_stage_state` synct `active.json`.

## Fallen

- Tasks ohne Stage-State, die bewusst stagelos sind (`kind` in OFF_KINDS oder `stage=false`),
  antworten auf `gate`/`current` mit `ok: true, opted_out: true, status: "no_stage"` statt
  „Kein Stage-State“ (A3, 2027-01-01) — ein State wird dafuer NICHT angelegt.
- `implement` prueft den ganzen Working Tree; fremde Aenderungen committen oder `worktree=true`.
- `advance` verweigert bei rotem Gate oder `stale`; `force_reason="..."` erzwingt mit History-Eintrag.
- `back` leert die Gates ab Zielstufe; `verify` muss danach neu laufen. Default-Limit 2;
  `force_reason="..."` (Lead-Override) erlaubt weitere Backs mit History `by=force`.
- CHANGELOG vor `verify` aendern, sonst ist die Evidence im `release`-Gate veraltet.
- IDs (`task_id`, `plan_id`) duerfen keine Pfadtrenner enthalten.
- Strictness: `<repo>/.stage.json` `strictness: off|warn|enforce` (Default warn).
