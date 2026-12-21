# Bug-Hunt: Gates in `agentiker-plan-follow` v0.5.40

**Projekt:** `/home/jo/.hermes/plugins/plan_follow` (Repo unverändert)
**Scope:** Coverage-Gate (`plan_coverage.py`), Review-Gate (`plan_review.py` + `tools/review.py`), Peer-Review (`plan_peer_review.py`, `review_profiles.py`), Validierung (`tools/validation.py`), Verify-Gate (`tools/auto.py`)
**Methode:** Code-Lesen + 13 lauffähige Proben. Alle Proben laufen in einer Kopie unter `/tmp/pf_b/plan_follow` mit `env -u PYTHONPATH /usr/bin/python3`, Plan-State jeweils auf ein temporäres Verzeichnis umgebogen (`plan_core.PLANS_DIR`). Repo `git status` danach unverändert.
**Datum:** 2026-11-22

Reproduktion:

```bash
cd /tmp/pf_b && for p in probe1b_review_gate_pass.py probe3_coverage_gate.py \
  probe4_coverage_red_cwd_del.py probe5_verdict_bypass.py probe6_peer_review.py \
  probe7_validation.py probe8_verify_gate.py probe10_threshold_envelope.py \
  probe11_coverage_inflation.py probe12_fallback.py probe13_peer_ordering.py; do
  echo "== $p"; env -u PYTHONPATH /usr/bin/python3 "$p"; done
```

---

## Ergebnis-Übersicht

| # | Sev | Gate | Befund | Beleg |
|---|-----|------|--------|-------|
| 1 | **P0** | Review | Gate schreibt sich selbst `status: passed` und schließt den Task ab — ohne Review | `probe1b` |
| 2 | **P0** | Coverage | Messfehler (`success=False`) blockt nicht → `status: ready` | `probe3` #3 |
| 3 | P1 | Coverage | Messung enthält Testdateien: Quellfile 60 %, Gate 87,5 % → grün | `probe11` |
| 4 | P1 | Coverage | pytest-Returncode ignoriert: rote Suite + 100 % = `passed=True` | `probe4` #1 |
| 5 | P1 | Coverage | Fallback-Zweig funktionsunfähig (API-Drift + Regex) → endet immer in Befund 2 | `probe12` |
| 6 | P1 | Coverage | Schwelle 80 statt dokumentierter 90 | `probe10` |
| 7 | P1 | Peer | Check ④ blockiert legitime Pläne und prüft keine Reihenfolge | `probe13` |
| 8 | P1 | Peer | 8 Checks dokumentiert, 6 implementiert; ⑦/⑧ existieren nicht | `probe6` |
| 9 | P1 | Review | Verdict frei setzbar; `validate_review_result` ungenutzt **und** inkohärent | `probe5` |
| 10 | P2 | Verify | Leerer `verify` → `skipped` → Task `completed` | `probe8` |
| 11 | P2 | Coverage | Löscht vorhandene `coverage.json` des Zielprojekts | `probe4` #3 |
| 12 | P2 | Coverage | CWD-Fallback misst fremdes Projekt (100 % grün) | `probe4` #2 |
| 13 | P2 | Review | Nicht existierende Task-Dateien → Review auf leerem Inhalt, `ready` | `probe9` #2 |
| 14 | P2 | Peer | Exception im Peer-Review → Plan wird trotzdem erstellt | `probe6` #5 |
| 15 | P2 | Validierung | `validate_plan` prüft nicht, was es verspricht; Orphan-Check ist toter Code | `probe7` |
| 16 | P3 | Review | Auto-Default `unit-test` feuer nie (Key immer vorhanden) + mutiert Task | `probe8` #3 |
| 17 | P3 | Review | Abgelehntes Gate antwortet als `✅ Success`-Envelope | `probe10` #2 |
| 18 | P3 | Peer | `applied_fixes` zählt Platzhalter-Fixes als angewandt | Code + `probe8` #1 |

---

## P0-1 — Review-Gate erteilt sich selbst „passed"

**Ort:** `tools/task.py:849-865` (Kommentar im Code: `# Auto-save review result if none exists yet (auto-pass)`)

```python
if not skip_review and not plan_core.is_review_passed(current):
    review_state = plan_core.get_task_review_state(current)
    # Auto-save review result if none exists yet (auto-pass)
    if review_state == "in_review":
        plan_core.save_review_result(task_id, {
            "status": "passed",
            "issues": [],
            "summary": "Auto-review: Gate passed (kein manuelles Review angefordert).",
        })
```

**Behauptung:** Tool-Beschreibung/Skill: „Before completing, checks review gate" (`tools/descriptions.py:23`), Skill: „`plan_complete(task_id)` → Review-Gate gibt frei" (`skills/SKILL.md:410`), Banner: „⚠️ REVIEW REQUIRED".
**Realität:** Bei `review_state == "in_review"` (= Review nötig, noch keiner gelaufen) schreibt das Gate selbst ein `passed` in die Plandatei und fährt fort. Es wird nie ein Review gestartet, kein Check ausgeführt, kein Reviewer befragt. Der Zweig „Review verweigert" (`else:` ab Zeile 877) ist für frische Tasks unerreichbar.

**Probe** `probe1b_review_gate_pass.py` — Task mit `review_profile: "security"`, `verify` erfolgreich, kein Review:

```
vorher: profile=security review_result=None
nachher: status=completed review_result={"status": "passed", "issues": [], "summary": "Auto-review: Gate passed (kein manuelles Review angefordert).", ...}
erreicht: completed
```

**Impact:** Jeder Task mit Review-Pflicht (alle Templates außer `none`) gilt automatisch als reviewt. Das Gate ist zu 100 % wirkungslos; eine „Review-Pflicht" existiert faktisch nicht.
**Fix:** Auto-Pass entfernen. Stattdessen `return fmt_err("Review required: plan_review(...) ausführen")`. Wenn Autopass gewollt ist, darf das nicht `status: passed` heißen, sondern `status: "skipped"` und `is_review_passed` muss das je Profil unterscheiden.

---

## P0-2 — Coverage-Gate ist fail-open, sobald die Messung scheitert

**Ort:** `plan_review.py:315`

```python
if coverage_result and coverage_result.get("success") and not coverage_result["passed"]:
    return {"status": "coverage_failed", ...}
```

**Behauptung:** Profil-Check `test_coverage_measured` = „Coverage-Messung wurde erfolgreich durchgeführt (kein Fehler im Messprozess)" (`review_profiles.py:145`); CHANGELOG 0.5.39: „Fehlt die TOTAL-Zeile im Report oder fehlt pytest-cov, **bricht der Hook ab** statt grün zu melden. Grün ohne Messung ist kein Gate."
**Realität:** `success=False` fällt durch bis `return {"status": "ready"}` (Zeile 342). Kein Block, keine Warnung im Status — die Fehlermeldung steht nur im `coverage`-Objekt, das der Aufrufer ignorieren darf. Der Check `test_coverage_measured` wird nirgends ausgewertet.

**Probe** `probe3_coverage_gate.py`, Fall 3 (Testverzeichnis `tests/` → `specs/`, sonst identisch):

```
### 2) auto_review mit Profil 'unit-test' (Coverage niedrig, aber gemessen)
status=coverage_failed pct=57.78
### 3) Derselbe Fall, aber Messung schlaegt fehl (tests/ -> specs/)
status=ready  success=False  error=No test directory found
   -> Gate laesst durch? True
```

**Impact:** Jede Messlücke (kein `tests/`-Verzeichnis, fehlendes pytest-cov, Timeout, unparsebare Ausgabe, siehe P1-5) ergibt grün. Genau der Zustand, den 0.5.39 als behoben beschreibt, existiert im Plugin-Pfad weiter — der Fix betraf nur `scripts/pre-commit-hook` (dortige `check_coverage()` mit `fail_under`), nicht `measure_coverage()`.
**Fix:** `if coverage_result is None or not coverage_result.get("success"): return {"status": "coverage_unmeasured", ...}` und im Gate wie `coverage_failed` behandeln.

---

## P1-3 — Coverage-Gate misst die Testdateien mit

**Ort:** `plan_coverage.py:237-238` (`--cov <project_path>` = ganzes Projekt inkl. `tests/`), Auswertung nur über `totals` (Zeile 330-333); die Per-Datei-Daten liegen vor, werden aber nur als `missing_files` dekorativ mitgegeben.

**Probe** `probe11_coverage_inflation.py` (50 Funktionen, 10 getestet + 100 triviale Padding-Tests):

```
Gate-Total: pct=87.54 covered=281 total=321 threshold=80.0 passed=True
Per-Datei-Coverage (vom Gate verworfen): [('pkg/mod.py', 60.0)]
auto_review -> status=ready  (Quellfile real ~60%, Testdatei blaeht das Total auf 88%)
```

**Impact:** Da Testcode zu ~100 % abgedeckt ist, hebelt jede große Suite die Schwelle aus: 60 % Quell-Coverage → Gate grün. Der Effekt skaliert mit der Testmenge, also genau in den Projekten, in denen das Gate greifen soll.
**Fix:** `--cov` auf die Task-Dateien/`src/` beschränken (oder `[run] source` aus `.coveragerc` respektieren) und `pct` aus den Per-Datei-Summen der Quellen bilden; Testdateien ausschließen.

---

## P1-4 — pytest-Returncode wird ignoriert: rote Suite + hohe Coverage = grün

**Ort:** `plan_coverage.py:243-248` — `result = subprocess.run(...)`; `result.returncode` wird nirgends geprüft.

**Probe** `probe4_coverage_red_cwd_del.py`, Fall 1 (ein Test grün, ein Test `assert add(1,1)==3`):

```
### 1) ROTE Tests, aber hohe Coverage (100%)
success=True pct=100.0 passed=True error=None
pytest exitcode (unabhaengig nachgemessen): 1 | letzte Zeile: 1 failed, 1 passed in 0.02s
   -> Coverage-Gate sagt passed=True, obwohl die Testsuite ROT ist.
```

**Impact:** Das Coverage-Gate kann einen kaputten Build als „Coverage in Ordnung" melden. Zusammen mit P0-1 heißt das: Task gilt als reviewt und als coverage-geprüft, obwohl die Tests rot sind.
**Fix:** `if result.returncode not in (0, 5): return {"success": False, "error": f"Tests failed (exit {result.returncode})", ...}` — Coverage eines roten Laufs ist kein Qualitätssignal.

---

## P1-5 — Fallback-Zweig ist funktionsunfähig (API-Drift + toter Regex)

**Ort:** `plan_coverage.py:252-306`

```python
cov_data = cov_mod.CoverageData()
cov_data.read()
measured = cov_data.line_counts()      # Zeile 263
...
pct_match = re.search(r"TOTAL\s+\d+\s+\d+\s+(\d+)\s+(\d+)%\s*$", stdout, re.MULTILINE)   # Zeile 281
```

**Probe** `probe12_fallback.py`:

```
### 1) API-Check gegen installiertes coverage 7.17.4
    hat CoverageData.line_counts(): False
    hat CoverageData.read_file():   False
### 2) Regex-Fallback gegen eine echte pytest-cov-TOTAL-Zeile
    TOTAL-Zeile: 'TOTAL                 137     12    91%' | Muster matcht: False
### 3) Zweig erzwungen (nur os.path.exists('coverage.json') gepatcht) — echter Rueckgabewert
    success=False pct=0.0 passed=False error=Could not parse coverage data. stdout: ...
### 4) auto_review -> ready (kein Block!)
```

**Realität:** `CoverageData` in coverage 7.x hat kein `line_counts()` (die Methode sitzt auf `Coverage`, nicht auf den Rohdaten). Der `AttributeError` wird von `except Exception` (Zeile 277) auf `logger.debug` geschluckt. Der Regex verlangt **zwei** Zahlen vor dem Prozentzeichen, die echte `TOTAL`-Zeile hat eine — er matcht nie (zusätzlich unterdrückt `--cov-report=json` ohne `term` die TOTAL-Zeile komplett). Ergebnis: der komplette Fallback endet immer bei `success=False`.

**Impact:** (a) Jeder Pfad ohne `coverage.json` liefert „nicht messbar" — und landet via P0-2 auf grün. (b) Ein stiller `except`-Zweig macht den Defekt unsichtbar (nur DEBUG-Log).
**Fix:** `Coverage().load(); pct = analysis` korrekt nutzen oder `--cov-report=json:<tmpfile>` explizit setzen (dann braucht es keinen Fallback). `except` darf nicht schlucken, sondern muss `success=False` mit Grund zurückgeben — was es tut, aber das Gate ignoriert es (P0-2).

---

## P1-6 — Schwelle 80 vs. dokumentierte 90

**Orte:** `plan_coverage.py:114` (`threshold=DEFAULT_COVERAGE_THRESHOLD` = `80.0`), `plan_coverage.py:122` („default: 90.0"), `review_profiles.py:35/94` (Check-Name `test_coverage_90`), `review_profiles.py:144` („Test-Coverage ist ≥ 90%"), `.coveragerc` (`fail_under = 90`), `README.md:364` („Coverage ≥ 90 %").

**Probe** `probe10_threshold_envelope.py`:

```
### 1) Gemessene Coverage 91.24% | threshold=80 | passed=True
    Profil-Check heisst 'test_coverage_90' und verspricht '>= 90%'.
    auto_review -> status=ready
```

(Die 91,24 % sind selbst schon durch P1-3 verfälscht: `pkg/mod.py` steht bei 85 %.)

**Impact:** Das Gate prüft 80 %, verspricht 90 % — im Bereich 80-90 % ist es grün, obwohl die dokumentierte Zusage verletzt ist. Drei verschiedene Quellen nennen drei Wahrheiten (80 Code, 90 Docstring/`.coveragerc`, „≥90" Profil).
**Fix:** Eine Quelle: `fail_under` aus `.coveragerc` lesen (wie `scripts/pre-commit-hook`), Default an Doku angleichen.

---

## P1-7 — Peer-Review Check ④ blockiert legitime Pläne und prüft keine Reihenfolge

**Ort:** `plan_peer_review.py:339-365` (Severity `CRITICAL`, kein Fix → blockiert `plan_create`)

**Behauptung (Docstring ④):** „Reihenfolge — Liegen Tasks in korrekter Ordnung?"
**Realität:** Der Check vergleicht **nie Positionen**. Er meldet jeden Gruppentask, der von einem Task *außerhalb* der Gruppe abhängt — also den Normalfall „Setup läuft zuerst, dann Parallelgruppe".

**Probe** `probe13_peer_ordering.py`:

```
### 1) Legitimer Plan: T0 (setup) laeuft vor der Parallelgruppe g1; T1/T2 haengen von T0 ab
    Findings: [('ordering','critical',"Task 'T1' in parallel group depends on 'T0', but 'T0' is out..."),
               ('ordering','critical',"Task 'T2' ...")]
### 2) plan_create -> Plan NICHT erstellt — critical findings ueberleben den Auto-Fix
Plan existiert: False
### 3) identische Findings bei umgekehrter Reihenfolge: True -> keine Positionspruefung
```

**Impact:** Der Plan wird nicht erstellt; der einzige Ausweg für den Agenten ist, `depends_on` zu entfernen — das Gate erzwingt also das Gegenteil seines Zwecks (falsche Abhängigkeiten). Zusätzlich ist die Meldung irreführend („Ensure 'T0' runs before the group" — genau das ist der Fall).
**Fix:** Entweder Positionen wirklich vergleichen (Index von `dep` < Index des Gruppentasks **und** `dep` nicht in `current_task`-Reihenfolge vor der Gruppe) oder die Severity auf `cosmetic`/`important` senken und keinen Blocker daraus machen.

---

## P1-8 — Peer-Review: 8 Checks dokumentiert, 6 implementiert

**Ort:** `plan_peer_review.py:1-30` (Docstring ①-⑧), `PEER_REVIEW_CHECKS` (6 Einträge, Zeile ~30-68), `plan_peer_review.py:261` (Kommentar „Check ② + ⑦", Implementierung nur ②).

**Probe** `probe6_peer_review.py`:

```
### 2) PEER_REVIEW_CHECKS enthaelt tatsaechlich:
    ['depends_on','verify','files','ordering','review_profile','parallel_groups']  (6)
### 3) Vorkommen von subprocess/run im Modul: False
### 4) Plan mit kaputtem verify ('pytest /gibt/es/nicht --cov=nonexistent') — merkt Peer-Review das?
    Findings: KEINE
```

**Impact:** ⑦ („Funktioniert der verify-Command wirklich?") und ⑧ („Passt eines der Templates?") werden nirgends ausgeführt; es gibt kein `subprocess` im Modul. Dokumentation, Skill (`skills/SKILL.md:139`, `:155` „8-Punkt-Checkliste") und Response (`peer_review_summary`) behaupten 8 Prüfungen. Ein nachweislich kaputter verify-Command passiert das Review fehlerfrei — der Agent glaubt, er sei geprüft.
**Fix:** Entweder ⑦ implementieren (Dry-Run mit Timeout, Exit-Code prüfen, `shutil.which` für Programme) oder die Doku auf 6 Checks korrigieren und den Check-Namen aus der Response entfernen.

---

## P1-9 — Review-Verdict ist frei setzbar; der Validator ist ungenutzt **und** inkohärent

**Orte:** `tools/review.py:20-40` (`save_review_result`), `tools/review.py:43-70` (`is_review_passed` prüft nur `status == "passed"`), `tools/schemas.py:162` (`"status": {"default": "passed"}`), `plan_review.py:148-192` (`validate_review_result`, im Produktivcode **nie** aufgerufen — nur Definition + Tests).

**Probe** `probe5_verdict_bypass.py`:

```
### 1) Aufrufer setzt 'passed' selbst, mit 3 ERROR-Issues
    status │ saved
is_review_passed -> True
### 2) plan_complete laeuft durch
status = completed | review_result.status = passed
### 3) Review ohne status-Parameter -> Tool-Default 'passed'
### 4) Produktivcode-Treffer fuer validate_review_result: nur die Definition selbst
### 5) validate_review_result({"passed": True, "issues":[{severity:error}]}) -> {'passed': True, 'status': 'passed'}
```

**Realität:** (a) `save_review_result` schreibt jedes Dict ungeprüft; `issues` mit `severity: "error"` und `status: "passed"` sind erlaubt und werden nicht beanstandet. (b) Das Tool-Schema defaultet `status` auf `passed` — ein Aufruf ohne Argumente markiert als bestanden. (c) `validate_review_result` würde das auch nicht reparieren: `has_errors` wird nur benutzt, wenn `passed` **kein** Bool ist (Zeile 188) bzw. `status` nicht in der Whitelist steht (Zeile 189). Der dokumentierte Grundsatz aus `build_review_prompt` („passed MUST be false if any error-severity issue exists") ist damit nirgends durchgesetzt.

**Impact:** Der Prüfmechanismus hängt zu 100 % am Wohlwollen des Aufrufers — und der Aufrufer ist derselbe Agent, dessen Arbeit geprüft werden soll.
**Fix:** `save_review_result` muss `validate_review_result` aufrufen **und** der Validator muss `has_errors` hart durchsetzen (`passed = result["passed"] and not has_errors`). Schema-Default für `status` auf `failed` (wie in `save_review_result` Zeile 34).

---

## P2-10 — Verify-Gate: leerer `verify` → `skipped` → Task `completed`

**Orte:** `tools/auto.py:168-169` (`if not verify_cmd: return {"status": "skipped"}`), `plan_peer_review.py:281` (leerer verify = `IMPORTANT`, nicht blockierend), `tools/task.py` (Completion blockt nur bei `status == "failed"`).

**Probe** `probe8_verify_gate.py`:

```
### 1) plan_create mit verify='' -> status: created (Plan existiert: True), Peer-Review nur IMPORTANT
### 2) plan_complete(auto_verify=True)
    status │ completed ... auto_verify │ {'status': 'skipped', 'message': 'No verify command ...'}
   status: completed
```

**Impact:** Ein Task ohne jede Erfolgsprüfung gilt als verifiziert erledigt. Peer-Review-Docstring ② („Hat jeder Task einen verifizierbaren Erfolgs-Command?") wird nur als Hinweis ausgegeben; die einzige Instanz, die das durchsetzen könnte, blockiert nicht.
**Fix:** `skipped` im Completion-Gate wie `failed` behandeln (oder mindestens als `warning` im Status), und einen leeren `verify` für Nicht-Review-Tasks als `critical` führen.

---

## P2-11 — `measure_coverage` löscht eine vorhandene `coverage.json` des Zielprojekts

**Ort:** `plan_coverage.py:386-397` — im `finally` wird `project_path/coverage.json` **immer** entfernt, unabhängig davon, ob die Datei vom Lauf stammt.

**Probe** `probe4_coverage_red_cwd_del.py`, Fall 3:

```
vorher existiert: True | Inhalt: {"ich":"gehoere-dem-projekt","totals":{"
nachher existiert: False
```

**Impact:** Datenverlust im fremden Repo (eine eingecheckte/getrackte `coverage.json` verschwindet nach einem Review-Lauf). Zusätzlich räumt Zeile 386 `coverage_json_path` (Tempdatei) auf, die nie beschrieben wird — der eigentliche Report landet im Projekt.
**Fix:** Report nach `tempfile` schreiben (`--cov-report=json:<tmp>`), nur diese Datei löschen, Projektdateien nie anfassen.

---

## P2-12 — CWD-Fallback misst das falsche Projekt

**Ort:** `plan_coverage.py:get_project_path` (letzter Fallback `os.getcwd()`).

**Probe** `probe4_coverage_red_cwd_del.py`, Fall 2 (Task-Datei in einem Verzeichnis ohne Projektmarker, CWD = anderes Projekt mit 100 %):

```
get_project_path -> /tmp/pf_b/proj_green
auto_review status=ready pct=100.0 (gemessen im FREMDEN Projekt /tmp/pf_b/proj_green)
```

**Impact:** Ein Task außerhalb eines erkannten Projekts wird gegen das Arbeitsverzeichnis des Agenten gemessen. Das Ergebnis ist zufällig grün (fremdes, gut getestetes Projekt) oder zufällig rot — in beiden Fällen ohne Aussage über den Task und ohne dass der Aufrufer es merkt (`threshold`/`pct` sehen plausibel aus).
**Fix:** Kein CWD-Fallback; `None` zurückgeben und das Gate auf `coverage_unmeasured` (rot) stellen.

---

## P2-13 — Review auf leeren Dateien meldet `ready`

**Ort:** `plan_review.py:197-230` (`read_task_files` liefert für nicht existierende Pfade `{path: ""}`), Prompt-Builder schreibt dann „No files to review.".

**Probe** `probe9_threshold_files_envelope.py`, Fall 2:

```
status=ready | 'Files to Review'-Abschnitt: ['## Files to Review', 'No files to review.']
files_content: {'/tmp/pf_b/gibt_es_nicht.py': ''}
```

**Impact:** Der Reviewer bekommt einen leeren Prompt und wird „passed" liefern; der Gate-Zustand ist `ready`. Fehlende Dateien sind kein Fehlerfall — obwohl der Task laut `files` genau diese Dateien ändern sollte.
**Fix:** Wenn `files_content` nur leere Strings enthält → `{"status": "error", "message": "Keine der deklarierten Dateien existiert"}`.

---

## P2-14 — Exception im Peer-Review → Plan wird ohne Review erstellt

**Ort:** `tools/task.py:768-770` — `except Exception: logger.warning("Auto peer review failed (non-blocking)")`, danach läuft `create_plan` weiter.

**Probe** `probe6_peer_review.py`, Fall 5 (`run_peer_review` wirft):

```
Auto peer review failed (non-blocking): simulierter interner Fehler im Review
   Antwort: status │ created ... Plan existiert: True
```

**Impact:** Jeder interne Fehler (unerwarteter Task-Typ, Bug im Review) deaktiviert die einzige Vorabprüfung still. Der Aufrufer sieht `status: created` und keinen Hinweis. Die Doku sagt „critical Findings verhindern das Speichern" — bei Exception wird gar nicht geprüft.
**Fix:** Im Fehlerfall `fmt_err("Peer-Review nicht ausführbar")` oder mindestens `response["status"] = "review_failed"` + Warnung in der Antwort.

---

## P2-15 — `validate_plan` prüft nicht, was es verspricht; Orphan-Check ist toter Code

**Ort:** `tools/validation.py:1-120`

**Probe** `probe7_validation.py`:

```
### 1) Task mit LEEREM verify — Docstring: 'All verify commands are non-empty'
   status=valid errors=None warnings=None
### 2) Task mit verify='true' (Scheinpruefung)
   status=valid errors=None warnings=None
### 3) Orphan-Check: in_degree nach Kahn: {'T3':0,'T2':0,'T1':0} -> root_tasks = ALLE -> 'orphaned' immer leer
### 4) Zyklus wird erkannt: invalid / 'Circular dependencies detected between: T2, T1'
### 5) validate_plan wird im Produktivcode nur vom Tool selbst aufgerufen (kein Automatik-Aufrufer)
```

**Realität:** (a) Der Docstring verspricht „verify commands are non-empty" und „(or at least syntactically valid)"; der Code prüft nur `0 < len(verify) < 3` (Zeile 60) — leerer `verify` erzeugt **gar keinen** Befund, `verify: "true"` ebenfalls nicht. (b) Der Orphan-Check läuft nach Kahn: alle erreichbaren Knoten haben `in_degree == 0`, also ist `root_tasks` die Menge aller Tasks, die BFS erreicht alles, `orphaned` ist immer leer. Der einzige Fall mit `in_degree != 0` ist ein Zyklus — der vorher schon als Fehler gemeldet wird. (Der Branch-Naming-Check existiert, Zeile 134-165; er ist warn-only und läuft nur bei einem Repo mit `.git` — kein Befund.)

**Impact:** „Validierung" ist kein Gate: sie wird nie automatisch aufgerufen und würde die zentrale Zusage (verify vorhanden) nicht erkennen. Ein per `plan_update` kaputtgemachter Plan bleibt „valid".
**Fix:** Die Checks implementieren (leerer verify → error; Orphan-Erkennung über Erreichbarkeit **vor** der Kahn-Mutation berechnen) und `validate_plan` in `plan_complete` aufrufen.

---

## P3-16 — Auto-Default `unit-test` feuer nie; `is_review_passed` mutiert das Task-Dict

**Ort:** `tools/review.py:56-60` — Default greift nur bei `"review_profile" not in task`; `plan_core.create_plan` schreibt den Key aber **immer** (`review_profile: t.get("review_profile","none")`, `plan_core.py:74`).

**Probe** `probe8_verify_gate.py`, Fall 3:

```
Task ohne review_profile-Key  -> is_review_passed: False | gesetztes Profil danach: unit-test
Task wie von create_plan erzeugt (Key='none') -> is_review_passed: True
```

**Impact:** Der dokumentierte Schutz („Code tasks without review_profile default to 'unit-test'") existiert für echte Pläne nicht — jeder Task ohne explizites Profil ist review-frei. Nebenwirkung: die Funktion schreibt in das übergebene Dict (`task["review_profile"] = "unit-test"`), was bei geteilten Dicts überrascht.
**Fix:** Default in `create_plan` setzen (dort, wo die Entscheidung fällt), nicht im Prüfer; `is_review_passed` ohne Seiteneffekt.

---

## P3-17 — Abgelehntes Gate antwortet als `✅ Success`

**Ort:** `tools/task.py:869-887` — `return fmt_ok({"error": "Review not passed — task cannot be completed."})`

**Probe** `probe10_threshold_envelope.py`, Fall 2:

```
Kopfzeile: ╭───────────────────────────────── ✅ Success ─────────────────────────────────╮
error-Feld vorhanden: True | Task-Status: in_progress
```

**Impact:** Ein blockiertes `plan_complete` sieht wie ein Erfolg aus (Titel + Rahmen). Ein Agent, der die Kopfzeile liest, hält den Task für erledigt.
**Fix:** `fmt_err(..., title="⛔ Review verweigert")`.

---

## P3-18 — `applied_fixes` zählt Platzhalter-Fixes als angewandt

**Ort:** `tools/task.py:761-767` (zählt jeden Fund mit einem Key aus `APPLYABLE_FIX_KEYS`), `plan_peer_review.py:258` (`fix={"depends_on": []}`), `:336` (`fix={"files": []}`) — beide ausdrücklich als „placeholder" kommentiert, ändern nichts.

**Impact:** `open_findings = len(findings) - applied_fixes` untertreibt die offenen Punkte; die Response behauptet „auto-fixes applied", obwohl der Task weiterhin keine Dateien deklariert. Bei `probe8` #1 (leerer verify) trägt der Platzhalter-Fix `files: []` zur Zählung bei.
**Fix:** Nur Fixes zählen, deren Wert vom Vorher-Wert abweicht (oder Platzhalter mit `fix=None` markieren).

---

## Widerlegt (nicht reproduzierbar / kein Defekt)

1. **„Das Coverage-Gate meldet immer grün."** Falsch pauschal: bei *erfolgreicher* Messung unter der Schwelle blockt es korrekt — `probe3` #2 liefert `status=coverage_failed pct=57.78`. Der Defekt ist der Fail-open-Pfad (P0-2) plus die verfälschte Messung (P1-3/4), nicht die Schwellenlogik selbst.
2. **„`check_coverage()` aus CHANGELOG 0.5.39 ist der Plugin-Pfad und damit auch kaputt."** Falsch: `check_coverage()` lebt in `scripts/pre-commit-hook` (Zeile 723 ff.), liest `fail_under` aus `.coveragerc`, bricht bei fehlendem pytest-cov ab. Dort ist der Fix korrekt umgesetzt — er erreicht nur `plan_coverage.measure_coverage` nicht. Kein Befund gegen den Hook.
3. **„Zyklen werden nicht erkannt."** Widerlegt: `probe7` #4 → `status=invalid`, `Circular dependencies detected between: T2, T1`.
4. **„Mutation-Testing ist Teil des Coverage-Gates und liefert grün."** `run_mutation_testing()` wird nirgends aufgerufen (nur definiert, als PoC dokumentiert). Kein Gate, also kein Fail-open — aber auch keine Wirkung; als Doku-Irreführung in P2-15 mitgeführt (Skill nennt „Coverage + Mutation Testing").
5. **„`plan_review_save_result` erlaubt nur den aktuellen Task."** Stimmt nicht (jede `task_id` im Plan wird akzeptiert), ist aber ohne eigenständige Folge, weil das Gate ohnehin offen ist (P0-1) — als Variante in P1-9 enthalten, kein separater Befund.
6. **„Fehlender Projektpfad führt zu `skipped`/Fehler."** Nur wenn `files` leer ist (`probe3` #4 → `skipped`). Bei vorhandenen Dateien greift immer der CWD-Fallback (P2-12), der `else`-Zweig in `plan_review.py:331-337` ist praktisch unerreichbar.
