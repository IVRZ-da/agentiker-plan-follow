# STAGE_BRIDGE — Stage-Gate in plan_follow integriert

Entscheidung (2026-12-20, Johannes): Stage-Gate soll bei **jeder** Code-Arbeit
laufen, ohne dass der Agent es startet. Der Trigger sitzt dort, wo jeder Task
ohnehin vorbeikommt: `plan_create` / `plan_complete` in `agentiker-plan-follow`.
Zwei getrennte Plugins koennen das nicht verlaesslich (kein Cross-Plugin-Import
im Gateway), deshalb wurde `agentiker-stage` als Modul `plan_stage/` nach
plan_follow gezogen (Phase 2, 0.6.0).

Status: Phase 1 (Bruecke, 0.5.67) und Phase 2 (Code-Umzug nach `plan_stage/`,
Tool `stage` + Hooks in plan_follow) sind geliefert. `plan_stage_bridge.py`
ist seit 0.6.12 ein duenner Kompatibilitaets-Adapter (322 Zeilen) fuer
`plan_create`/`plan_update`/`plan_complete`, `plan_hooks`, MCP-Server und
Dashboard: die Logik lebt in `plan_stage/state.py` (Schema, Persistenz,
Migration), `plan_stage/gates.py` (Repo-Aufloesung, Fingerprint, Gate-Helfer)
und `plan_stage/tool.py` (Grade/Opt-out, ensure/sync/activate, Summary, Banner,
Blockade). Die Bruecke importiert und re-exportiert die oeffentliche API
(`__all__`), uebersetzt `StageError` in `StageBridgeError`, bewacht Test-Writes
und reicht `_load_plan_safe`/`git_head` an den Lifecycle durch.

Implementierung: `plan_stage_bridge.py` (Adapter), `plan_stage/` (Stage-Runner),
Tests: `tests/test_plan_stage_bridge.py`, `tests/test_bridge_characterization.py`
(37 Charakterisierungstests der Bruecke), `tests/plan_stage/`.

## Entscheidungen (gelten fuer Phase 1 und Phase 2)

| Frage | Entscheidung |
|---|---|
| Wann ist Stage an? | Default an fuer Code-Tasks; Opt-out per Konvention und per Flag |
| Opt-out per Konvention | `kind` in `docs`, `documentation`, `research`, `analysis`, `spec`, `ops`, `review`, `plan`, `report` -> nie Stage |
| Opt-out per Flag | `task["stage"] is False` -> nie Stage (bool, kein String) |
| Grade S | Auto-Advance erlaubt: gruenes Gate fuehrt automatisch auf die naechste Stufe (`implement` -> `verify` -> `done`) |
| Grade M/L | Stufenwechsel bleibt manuell (`stage op=advance`), Review-Gate gilt |
| Reihenfolge | Phase 1 Bruecke zuerst, dann Umzug (Phase 2) |

## State-Ort und Format

- Pfad: `$STAGE_GATE_DATA_DIR/<plan_id|manual>/<task_id>/state.json`
  Default `$HERMES_HOME/plugin-data/agentiker-stage` (wie `agentiker-stage`),
  danach `~/.hermes/plugin-data/agentiker-stage`.
- Format: `agentiker-stage` State-Version 1 (`state.version == 1`), erzeugt von
  `plan_stage_bridge.build_initial_state()` (delegiert an
  `plan_stage.state.create_state(status=..., base_head=...)`) mit denselben
  Pflichtfeldern:
  `version, task_id, plan_id, grade, stages, stage, status, goal, files, globs,
  verify, repo, base_head, gates, gate_fingerprint, stale, stale_reason, reviews,
  history, created_at, updated_at`.
- `validate_state` verlangt exakt `STATE_VERSION`; aeltere Staende migriert
  `plan_stage.state.migrate_state` beim Laden (Backup `state.json.bak.vN`, ab 0.6.10).
- Schreiben: atomar (`tmp` + `replace`) unter `<task_dir>/.lock` (fcntl LOCK_EX,
  identisches Schema wie stage). Lesen: `read_stage_state()` liefert `None`, wenn
  keine Datei da ist; kaputtes JSON / kein Objekt -> `StageBridgeError` (nie still).
- Test-Guard: Bei `PLAN_FOLLOW_TEST_GUARD=1` (setzt `tests/conftest.py`) wirft
  jeder Write unter `~/.hermes/plugin-data` einen `RuntimeError`. Tests setzen
  `STAGE_GATE_DATA_DIR` auf ein temporaeres Verzeichnis.

Der plan_follow-Task bleibt Quelle der Deklaration (name, files, globs, verify,
kind, review_profile). Der Stage-State ist Quelle des Fortschritts (stage,
gates, stale, status). Kein Feld wird doppelt gepflegt: `ensure_stage_state`
ist idempotent (legt an, repariert aktive Legacy-States ohne repo-abhaengiges
gruenes Gate, schreibt BRIEFING.md), `save_stage_state` validiert und schreibt
ueber `plan_stage.state.save_state` (atomar unter Lock, synct `active.json`).

## Grade-Mapping (`grade_for_task`)

1:1-Port von `stage/tool.py:_grade_from_plan_task`:

| Bedingung (zuerst zutreffend gewinnt) | Grade | Stufen |
|---|---|---|
| `review_profile == "full"` oder `kind` in `release, deploy, infrastructure` | L | understand, design, implement, verify, review, release |
| `review_profile` in `unit-test, api-route, ui-component, security` oder `kind` in `feature, fix, bugfix, refactor, refactoring, code, implementation, test, testing` | M | understand, implement, verify, review |
| sonst | S | implement, verify |

`kind`/`review_profile` werden lowercased und getrimmt; `review_profile` default
`none`. `code-intel` faellt nicht in die M-Profile (Port, nicht erweitern).

## Code-/Opt-out-Regel (`is_code_task`)

Reihenfolge:

1. `task["stage"] is False` -> `False`
2. `kind` in `OFF_KINDS` -> `False`
3. `kind` in `CODE_KINDS` -> `True`
4. sonst (kind fehlt/unbekannt): `True` nur wenn `verify` nicht leer ist

Begruendung zu 4: ein Task ohne verify ist nicht Gate-faehig und wuerde am
verify-Gate haengenbleiben. Ein Task mit `verify` und ohne kind ist Code-Arbeit.

`CODE_KINDS`: feature, fix, bugfix, refactor, refactoring, code, implementation,
test, testing, release, deploy, infrastructure.

`OFF_KINDS`: docs, documentation, research, analysis, spec, ops (seit 0.6.1 zusaetzlich
review, plan, report).

## API (plan_stage_bridge)

| Funktion | Zweck |
|---|---|
| `grade_for_task(task) -> "S"|"M"|"L"` | Grade aus dem Plan-Task (`plan_stage.tool`) |
| `is_code_task(task) -> bool` | Opt-out-Regel (`plan_stage.tool`) |
| `validate_ids(plan_id, task_id)` | ID-Validierung (`plan_stage.state.validate_ids`) |
| `validate_state(state)` | Pflichtfelder; `task_id` prueft die Bruecke vorab |
| `guard_enabled() -> bool` | Test-Write-Guard aktiv (`PLAN_FOLLOW_TEST_GUARD`) |
| `stage_data_dir() -> Path` | Datenwurzel (Env `STAGE_GATE_DATA_DIR`, `HERMES_HOME`) |
| `stage_state_path(plan_id, task_id) / stage_task_dir(...)` | Pfad, validiert IDs (kein `/`, `\\`, `..`) |
| `read_stage_state(plan_id, task_id) -> dict|None` | Lesen; wirft bei kaputter Datei |
| `build_initial_state(...)` | State-Dict Version 1 (delegiert an `plan_stage.state.create_state` mit `status`/`base_head`), validiert |
| `ensure_stage_state(plan_id, task, repo="")` | idempotent; `None` wenn kein Code-Task oder kein Repo aufloesbar (repo-Argument, task.repo, git-Toplevel der files, `cd` in verify); setzt `base_head` per `git rev-parse HEAD`; schreibt `BRIEFING.md`; repariert aktive Legacy-States ohne repo-abhaengiges gruenes Gate |
| `resolve_repo(repo, task) -> str` | Repo-Aufloesung in der Reihenfolge Argument > task.repo > git-Toplevel der files > `cd` in verify; explizite Pfade expandiert/absolutiert und nur als existierendes Verzeichnis; `""` wenn nicht aufloesbar |
| `normalize_files(repo, files) -> list[str]` | absolute Pfade innerhalb des Repos -> repo-relativ (delegiert an `plan_stage.gates.normalize_files`) |
| `save_stage_state(state) -> Path` | validiert + `plan_stage.state.save_state` (Lock-Write, `active.json`-Sync); Test-Guard prueft `_assert_writable` |
| `stage_summary(state)` | `task_id, plan_id, grade, stage, index, total, status, stale, gate, done` |
| `next_step(state)` | `gate` / `advance` / `done` / `aborted` |
| `stage_banner_line(state)` | Ein-Zeilen-Banner wie `stage.brief.banner_text` |
| `stage_block_reason(state)` | Blockade-Text oder `None` (done/aborted/kein State) |
| `is_stage_blocking(state)` | `stage_block_reason(...) is not None` |

## Task-Lebenszyklus (ab 0.6.2)

- `ensure_stage_state` legt States von Code-Tasks nur dann `active` an, wenn der Task laut
  Plan laeuft (`current_task` oder `status=in_progress` einer parallelen Gruppe); alle
  anderen starten `pending` (ohne `base_head`). Ohne lesbaren Plan bleibt es bei `active`.
- `activate_plan(plan_id, repo="")`: aktiviert laufende Tasks (`pending -> active`), setzt bei
  Tasks ohne repo-abhaengiges Gate das `base_head` auf das aktuelle HEAD (Task-Start; Legacy-
  `base_head` wird mitgezogen, `gate_fingerprint`/Gate-Fingerprints neu) und demotiert
  unberuehrte aktive Geschwister auf `pending` (History `by=lifecycle`). Idempotent.
- Session-Bindung: `plan_create`/`plan_update`/`plan_select` und `plan_complete` binden die
  Session ueber `sessions.json` + `state.session_id` an den jeweils aktuellen Task, nicht an
  den zuletzt angelegten. Nach `plan_complete` wird der Folge-Task aktiviert und gebunden.
- `stage status` zaehlt `pending` mit; ein Gate-/Advance-Lauf auf einem pending State ist ein
  Fehler ("Task ist pending — kein Gate mehr").

## Sync plan_update -> State (ab 0.6.3)

- `plan_create`/`plan_update` persistieren `globs`; `plan_update` akzeptiert zusaetzlich
  `globs`, `kind`, `stage` (bool), `status` (pending|in_progress|aborted|blocked) und ist
  mit `parallel_groups` planweit ohne `task_id` aufrufbar. `stage=true` entfernt das Flag und hebt ein *Sync*-Opt-out
  (History `by=opt_out`, Reason `opt-out (sync)`) wieder auf (`active`/`pending`, History
  `by=reactivate`); ein manuelles `stage op=update opt_out=true` (`opt-out (update)`) bleibt
  endgueltig.
- `review.py:_scope_fingerprint` enthaelt `globs`; eine `globs`-Aenderung invalidiert ein
  gespeichertes `review_result` wie eine `files`-Aenderung.
- `plan_stage_bridge.sync_stage_state(plan_id, task, repo="", sync_active=True)` uebernimmt
  Task-Aenderungen (`plan_stage.state.apply_update`, History `by=sync`):
  `files`/`globs` Union; `verify` folgt dem Plan (geaenderter `task.verify` wird
  uebernommen, altes `verify`-Gate entfernt, `stale` zurueckgesetzt — ab 0.8.26);
  `goal` nur wenn leer; `grade` nur hoch (S<M<L, `stages` neu);
  Opt-out (`stage=false`/OFF_KIND) beendet pending/aktive States als `aborted` (History
  `by=opt_out`); done/aborted eingefroren. `sync_active=False` laesst `active.json` unberuehrt.
  `stage op=restart` uebernimmt `verify` aus dem aktuellen Plan-Task (Fallback State-Wert;
  explizites `verify`-Argument gewinnt).
- `stage op=update` wendet dieselbe Regel direkt an (`files/globs/verify/goal/grade/opt_out`,
  mindestens eines noetig; BRIEFING.md wird bei Aenderung neu geschrieben; Rueckgabe
  `changed/applied/ignored`). Hier bleiben `verify`/`goal` monoton (nur wenn leer).
  `gate_fingerprint` bleibt unveraendert — erweiterte Deklaration
  macht bestehende Gates via `refresh_stale` stale, bis sie neu laufen.

## Gate-Haertung (ab 0.6.4)

- **Review**: `verdict: pass` genuegt nicht, wenn `REVIEW.md` Findings mit Schwere
  `high`/`critical`/`blocker`/`error`/`important` nennt (`[high]`, `"severity": "high"`,
  `severity: error`). Erkannt werden Pfad-first-Findings (`- a.py:1 [high] ...`),
  severity-first nur mit explizitem Marker + Pfad (`- [high] a.py:1 ...`, `- **high** a.py:1 ...`,
  `- [high]: a.py:1 ...`, `- **[high]** a.py:1 ...`) oder Severity direkt vor Pfad
  (`- high a.py:1 ...`), Tabellenzeilen mit Pfad und Severity-Zelle (`| 1 | a.py:1 | high | ... |`)
  sowie `Finding high: ...` / `Finding: [high] ...` / `Befund: [high] ...`; JSON-Findings werden
  strukturiert gelesen. Als Pfad zaehlt Slash-Pfad (kein Zahlen-/Versions-/Kuerzelverbund:
  `S/M/L`, `CI/CD`, `n/a`, `2026/12/21`, `0.5%/v0.6.4/0.0%` nicht), Dateiendung oder `:zeile` —
  `0.5%`/`v0.6.4` und Abkuerzungen (`z.B.`, `d.h.`, `e.g.`, `i.e.`) nicht. Legenden und
  Summary-Tabellen ohne Pfad, Prosa-Bullets mit Severity-Wort (`- Important: ... a.py`) und
  blosse Prosa (`Befund: high confidence`) zaehlen nicht; Prosa nur `Finding high:` oder
  `Finding: [high]`/`Befund: [high]`. Auch `plan_follow review_result=passed` mit solchen
  `issues` ist rot.
- **Release**: `.stage.json` `release.require_files` (Default `["CHANGELOG.md"]`) muessen
  geaendert sein; existiert `<repo>/VERSION`, muss sie geaendert sein (Versionsbump).
  Optionales `release.build_command` wird waehrend des release-Gates ausgefuehrt
  (Log `BUILD.log` im Task-Ordner, Evidence `exit`/`duration_s`/`stdout_tail`; exit != 0
  oder Timeout = fail). `build_timeout_s` > 0 ueberschreibt den verify-Timeout.
  Beispiel `.stage.json`:
  `{"strictness":"enforce","release":{"require_files":["CHANGELOG.md"],"build_command":"npx medusa build"}}`
- **understand/design**: nur bei `strictness=enforce` zusaetzlich Inhaltspflicht —
  `NOTES.md` nennt mind. einen deklarierten Pfad/Glob, `DESIGN.md` nennt Pfad/Glob oder
  `verify`; bei `warn` bleibt es bei existiert/nicht leer.
- **Git-Status**: `changed_paths` listet untracked Dateien per `status --porcelain -uall`
  einzeln (keine Verzeichnis-Kollabierung wie `?? docs/`).

Blockade-Regel: `state.status == "active"` blockiert immer (auch bei gruenem
Gate), bis die letzte Stufe erreicht und das Gate gruen ist
(`next_step == "advance"` -> `stage op=advance` setzt `done`). `status` in
`done, aborted` und "kein State" blockieren nicht.

Banner-Format: `[STAGE <i>/<n> <stage>] gate: <gate>[ STALE] | task: <id> |
naechster: stage op=<op> task_id=<id>`.

## Betrieb (ab 0.6.5)

- **Telemetrie**: `state["telemetry"]["gates"][<stage>]` sammelt
  `runs/pass/fail/duration_s/last_duration_s/duration_max_s/fail_reasons`.
  `run_gate` misst `duration_s`; `stage op=gate` (nicht-idempotent) und der
  Review-Hook `subagent_stop` rufen `record_gate_telemetry`. Fail-Gruppen:
  `timeout`, `start_failed`, `verify_missing`, `verify_failed`, `review_findings`,
  `review_verdict`, `version`, `build`, `scope`, `repo`, `missing_file`, `stale`,
  `other` (`classify_fail_reason`; `review_findings` bei `evidence.high_count`).
  `stage op=status` aggregiert zusaetzlich `gate_runs`, `gate_duration_s`,
  `gate_duration_avg_s`, `gate_duration_max_s`, `fail_reasons`.
- **Fingerprint**: `tree_fingerprint` laeuft `os.walk` mit Skip-Dir-Pruning
  (`tree_skip`: `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, Caches);
  Datei-Digests werden immer frisch aus dem Inhalt gelesen (kein stat-only Cache:
  mtime/ctime haben coarse Aufloesung und wuerden Same-Size-Rewrites uebersehen).
  `stage op=gate` nutzt `pre_fp` fuer `run_gate` und prueft unter dem
  State-Lock einmal (2 Scans statt 4).
- **back-Limit**: Default bleibt 2 pro Task. `stage op=back` mit nicht-leerem
  `force_reason` erlaubt dem Lead weitere Backs (History `by=force`, Antwort
  `forced: true`); ohne `force_reason` bleibt es beim Fehler „back-Limit erreicht“.
- **Bridge (ab 0.6.12)**: `plan_stage_bridge` ist ein duenner Adapter
  (322 Zeilen): Import/Re-Export aus `plan_stage.state` (`validate_ids`,
  `validate_state`, `create_state`, `read_state_file`, `mutate_state_file`,
  `save_state`, `str_list`, `migrate_state`, `now_iso`, Konstanten/Lock-Helfer),
  `plan_stage.gates` (`git_head`, `normalize_files`, `resolve_repo`, `_expand`,
  `_VERIFY_CD_RE`, `_git_toplevel`, `repair_existing_state`) und
  `plan_stage.tool` (`CODE_KINDS`, `OFF_KINDS`, `grade_for_task`, `is_code_task`,
  `ensure_stage_state`, `sync_stage_state`, `activate_plan`, `stage_summary`,
  `next_step`, `stage_banner_line`, `stage_block_reason`, `is_stage_blocking`,
  `write_briefing`). `build_initial_state` delegiert an `create_state` (mit
  `status`/`base_head`); `StageError` wird in `StageBridgeError` uebersetzt;
  `validate_state` prueft `task_id` vorab vor der Delegation.

## Phase-1-Punkte (erledigt)

p1b-p1g sind mit 0.5.67/0.6.0 umgesetzt: Auto-Init in plan_create/plan_update,
Blockade in plan_complete, Stage-Zeile im Banner, kein Doppelbanner fuer
plan-gebundene States, Auto-Advance nur bei Grade S, Release 0.5.67 + Deploy.
Historische Einzelheiten: CHANGELOG 0.5.67/0.6.0.

## Verifikation

```
cd /home/jo/dev/plugins/plan_follow
env -u PYTHONPATH /home/jo/.hermes/hermes-agent/venv/bin/python3 -m pytest \
  tests/plan_stage tests/test_plan_stage_bridge.py \
  tests/test_bridge_characterization.py -q --no-cov
```
