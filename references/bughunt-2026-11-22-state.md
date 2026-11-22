# Deep Bug-Hunt: STATE / PERSISTENZ / CROSS-SESSION-KOORDINATION
## Plugin `agentiker-plan-follow` v0.5.40 (Repo: `/home/jo/.hermes/plugins/plan_follow`)

**Datum:** 2026-11-22 · **Methode:** Kopie des Plugins unter `/tmp/pf_c/lib` (unverändert) bzw.
`/tmp/pf_c/lib_race` (nur zur Fenster-Verbreiterung instrumentiert, siehe F-03), eigene
`HERMES_HOME`/`PLAN_FOLLOW_*`-Wurzeln unter `/tmp/pf_c/<probe>`, alle Läufe mit
`env -u PYTHONPATH /usr/bin/python3`. Repo und `~/.hermes/plans` wurden nicht verändert.

**Prüfschwerpunkte des Auftrags:** (a) atomares Schreiben / abgebrochener Write / korrupte
JSON, (b) Locking zwischen Prozessen, (c) Pfadableitung, (d) Nur-Lese-Ops, (e) Task-ID-Vergabe,
(f) Statuswechsel — inkl. Gegenfall zum 0.5.38-Fix.

**Ergebnis: 16 Befunde — 3× P1, 11× P2, 2× P3.** Der 0.5.38-Fix ist konzeptionell richtig und
hält in der STATE-Ebene; er ist in der Praxis aber **inert**, weil seine Datenquelle
(`sessions.json`) aus dem Schreibpfad nie gefüllt wird (F-01) und ihr Read-Modify-Write
ungeschützt ist (F-13).

---

## F-01 · P1 · Die 0.5.38-Besitzprüfung ist im Nicht-Hook-Betrieb wirkungslos — falscher relativer Import

**Ort:** `tools/task.py:143` (`from .coord_state import register_session`),
`tools/task.py:335` (`from .coord_state import update_session`),
`tools/plan_mgmt.py:72` und `:112` (`from .coord_state import unregister_session`)

**Mechanik:** Die Dateien liegen in `plan_follow/tools/`, `coord_state.py` liegt in
`plan_follow/`. `from .coord_state` zeigt damit auf `plan_follow.tools.coord_state` — das Modul
existiert nicht:

```
$ python3 -c "import plan_follow.tools.coord_state"
ModuleNotFoundError: No module named 'plan_follow.tools.coord_state'
```

Jeder Aufruf steht in `try/except Exception` mit `logger.debug(...)` **ohne `exc_info`**. Folge:
`plan_create` registriert die Session nie, `plan_complete` aktualisiert `last_seen` nie,
`plan_delete` deregistriert nie. `index_owner()` liest `sessions.json` → findet niemanden →
der Ownership-Guard aus 0.5.38 überschreibt immer.

**Messbeleg** (`probes/p9c_fix.py`, zwei lebende Sessions im selben Prozess, ohne Hook):

```
1) beide live, sessions.json leer:
   index = 2026-11-22-plan-b | STATE(A) = 2026-11-22-plan-a | STATE(B) = 2026-11-22-plan-b
   sessions = {}
```

Der Index wird von B übernommen, obwohl A lebt — genau der Fehler, den 0.5.38 beheben soll.
Zum Vergleich derselbe Lauf **mit** gefüllter `sessions.json` (wie sie der `pre_llm_call`-Hook
schreibt):

```
2b) B legt an (A lebt): index = 2026-11-22-plan-a | STATE(A) = 2026-11-22-plan-a | STATE(B) = 2026-11-22-plan-b
```

D. h. die Logik ist korrekt, nur die Zulieferung fehlt. Betroffen sind alle Kontexte ohne
laufenden Hook: CLI-Skripte, Subagenten, MCP-/API-getriebene Läufe, `plan_*`-Tools aus
Automatisierung.

**Zusatzbeleg** (`probes/p9d_coord.py`): `complete_task("t1")` → `completed`, aber
`last_seen` bleibt `2026-11-22T00:00:00` (nicht aktualisiert). Eine **aktive** Session wird
dadurch nach 60 min für den Guard „tot“ und verliert ihren Anker an den nächsten Schreiber.
`delete_plan` lässt den Eintrag mit der gelöschten `plan_id` in `sessions.json` stehen.

**Fix:** `from ..coord_state import …` (bzw. `from .. import coord_state`), und `except
Exception` dort durch `except ImportError` + `logger.warning(..., exc_info=True)` ersetzen.
Ein Regressions-Test, der nach `plan_create` `sessions.json` prüft, hätte das verhindert.

---

## F-02 · P1 · `normalize_tasks` erzeugt kollidierende IDs → stiller Task-Verlust bei `plan_create`

**Ort:** `tools/task.py:567-593` (Dedupe), `tools/task.py:139` (`_save_plan`)

**Mechanik:** Bei einer doppelten ID wird `f"{tid}-{seen_ids[tid]}"` gebildet, ohne zu prüfen,
ob diese ID bereits als *echte* ID vergeben ist. `["a", "a-2", "a"]` ergibt `["a", "a-2", "a-2"]`;
`create_plan` baut daraus ein Dict → der zweite Task überschreibt den ersten.

**Messbeleg** (`probes/p1_dedupe.py`):

```
normalized ids: ['a', 'a-2', 'a-2']
notes: ["Task #3: doppelte id 'a' -> 'a-2'"]
tasks auf Platte: ['a', 'a-2']
Namen auf Platte: ['erster', 'dritter, doppeltes a']
ANZAHL input=3  auf Platte=2
```

Der Task mit der **echten** ID `a-2` (Name „zweiter (echte id a-2)“) ist weg — ohne Fehler, die
Note nennt nur die Umbenennung. Kein `ValueError`, kein Hinweis auf den Verlust.

**Fix:** Kollisionsschleife gegen `set(all_ids)` inkl. bereits vergebener IDs, oder beim
Zusammenbau in `create_plan` auf doppelte Keys prüfen und mit Fehler abbrechen.

---

## F-03 · P1 · `_save_plan`: Check-then-Write ohne Lock (TOCTOU) → verlorene Updates zwischen zwei Prozessen

**Ort:** `tools/base.py:419-430` (Signaturvergleich), `:451/:457` (mkstemp + `os.replace`)

**Mechanik:** Der Konfliktcheck liest die Signatur, vergleicht gegen `STATE.active_plan_sig` und
schreibt **danach** — ohne Lock über den Zyklus. Beide Writer können mit demselben Snapshot
durchkommen; der zweite `os.replace` gewinnt, die Änderung des ersten ist weg. Weil jeder
mutierende Aufruf zuerst `plan_for_write()` macht (frische Signatur), ist das Fenster zwar klein,
aber vorhanden — und es ist die **einzige** Situation, in der `PlanConflictError` überhaupt
greifen kann.

**Messbeleg A (natürlicher Lauf, `probes/p8b_lost.py`, 2 Prozesse × 80 Updates auf je eigenen
Task derselben Datei, 4 Läufe):**

```
Worker: [{'tid':'t1','ok':75,'last_ok':80,'errs':{'PlanConflictError':5}},
         {'tid':'t2','ok':78,'last_ok':80,'errs':{'PlanConflictError':2}}]
t1: letzter erfolgreicher Write=A-80 | auf Platte=A-75 | verloren=5
```

In 2 von 4 Läufen gingen 1 bzw. 5 **erfolgreich gemeldete** Writes verloren (`update_task`
lieferte kein Fehlerobjekt).

**Messbeleg B (deterministisch, `probes/p8c_barrier.py`):** In `/tmp/pf_c/lib_race` wurde
ausschließlich das Fenster verbreitert (Barrier nach dem Signaturvergleich, Prüfung unverändert):

```
Worker: ['{"tid":"t1","result":"ok"}', '{"tid":"t2","result":"ok"}']
Payload W1: {'t1': 'A-99', 't2': 'B-0'}
Payload W2: {'t1': 'A-0',  't2': 'B-99'}
Endstand: t1='A-99' t2='B-0'  -> beide Aenderungen drauf: False
keine Konfliktkopie
```

Beide Aufrufe melden Erfolg, W2s `t2=B-99` ist verloren.

**Fix:** Schreib-Lock (`flock` auf `<plan>.json.lock`) über Read-Signatur-Vergleich-Write, oder
`open(O_CREAT|O_EXCL)`-Anker + Retry; alternativ optimistisches Locking mit Rebase
(Signatur im Payload mitschreiben und beim Schreiben erneut prüfen, dann erneut anwenden).

---

## F-04 · P2 · `plans_index.json` wird **nicht** atomar und **ohne Lock** geschrieben → Anker-Verlust

**Ort:** `tools/base.py:292` und `:298` (`resolve_plans_index().write_text(...)`), Read-Modify-Write
über `:246-250`; gleiches Muster in `_clear_plans_index` (`:283-299`)

**Mechanik:** Der Plan selbst wird atomar geschrieben (mkstemp+fsync+replace, siehe „Widerlegt“),
der geteilte Index dagegen mit `write_text` — `open(...,"w")` truncatet sofort, danach folgt der
Write. Ein paralleler Leser sieht 0 Bytes oder ein halbes Dokument; zwei parallele Schreiber
überschreiben sich gegenseitig. `JSONDecodeError` wird still zu `{}` — danach fehlt
`active_plan_id`, und alle Fremdkeys sind weg.

**Messbeleg** (`probes/p4c_run.py`, Writer 6 s im Loop, Reader pollt `getsize`):

```
WRITER: writes 1960
READER: stats 1258813  size_zero 386604  size_partial 610722
```

~31 % der Lesungen sahen eine **leere**, ~49 % eine **unvollständige** Datei. In-process
(20 Writes auf 3,7 MB): `zero: 2722` von 14693 Samples.

**Konsequenz-Messung** (`probes/p5b_shadow.py`): fällt der Index weg/ist er korrupt, greift
Stufe 2 der Recovery und liefert einen **falschen** Plan (siehe F-07).

**Fix:** dieselbe `_atomic_write`-Primitive wie `coord_state` benutzen (Lock + tmp + `os.replace`).

---

## F-05 · P2 · Korrupte Plan-Datei: kein Crash, aber die Session arbeitet still auf einem **anderen** Plan weiter — `.bak` wird nie gelesen

**Ort:** `tools/base.py:336-346` (`_recover_plan_from_disk`, Stufe 2), `:477-495` (`_load_plan`
liefert `None`), `:444` (`.bak` wird geschrieben)

**Mechanik:** Ist der aktive Plan nicht parsebar, liefert `_load_plan` `None`, die Recovery fällt
auf „neueste JSON mit `current_task`“ zurück und adoptiert einen **fremden** Plan. Der vorhandene
`.bak` (vollständig, valide) wird von keiner Code-Stelle gelesen — `grep -rn "\.bak"` findet nur
`tools/base.py:444` (Schreiben).

**Messbeleg** (`probes/p10b_corrupt.py`):

```
.bak existiert nach 2. Write: True
.bak lesbar/tasks: ['a1', 'a2', 'a3']
Anker: index = 2026-11-22-plan-a | STATE = 2026-11-22-plan-a
Plan '2026-11-22-plan-a' ist beschaedigt (JSON): Expecting ':' delimiter: line 1 column 48
nach Korruption von plan-a: aktiver Plan = 2026-11-22-plan-b | Task = b1
complete_task -> completed b1 | next: b2
plan-b wurde mutiert: {'b1': 'completed', 'b2': 'in_progress'}
```

Ein abgebrochener Fremd-Write auf Plan A führt also dazu, dass die Session **Plan B
weiterarbeitet und mutiert**. Das ist der schwerwiegendste Folgeschaden im ganzen Hunt.

**Fix:** Bei `JSONDecodeError` den `.bak` prüfen und (mit Warnung) restaurieren, sonst Recovery
abbrechen statt auf einen fremden Plan zu wechseln.

---

## F-06 · P2 · Konfliktkopien erscheinen doppelt in `plan_list` und überleben `plan_delete`

**Ort:** `tools/status.py:83` (`glob("*.json")`, Filter nur auf `plans_index.json`),
`tools/plan_mgmt.py:101` (`path.unlink()` — nur die Plandatei)

**Messbeleg** (`probes/p5_ghost.py`):

```
-- nach Konflikt
     list: 2026-11-22-ghost-plan 0/2 current= t1
     list: 2026-11-22-ghost-plan 1/2 current= t2      <-- dieselbe plan_id, anderer Fortschritt
delete_plan -> {'status': 'deleted', ...}
-- nach delete_plan
     list: 2026-11-22-ghost-plan 0/2 current= t1      <-- gelöschter Plan lebt weiter
```

Der „gelöschte“ Plan ist weiter adressierbar (`is_active`, `plan_select`), und seine Tasks sehen
für den Agenten wie offene Arbeit aus. `archive_plan` lässt die Kopie ebenfalls liegen.

**Fix:** Konfliktkopien nach `<PLANS_DIR>/conflicts/` (eigenes Verzeichnis, nicht von
`glob("*.json")` erfasst), `delete_plan`/`archive_plan` räumen die zugehörigen Kopien mit ab.

---

## F-07 · P2 · Konfliktkopie verdeckt die Recovery → „No active plan“ trotz laufendem Plan

**Ort:** `tools/base.py:336-346` — Stufe 2 sortiert nur nach mtime und liefert den ersten Treffer,
ohne zu prüfen, ob die Datei überhaupt zu einer existierenden `plan_id` gehört.

**Messbeleg** (`probes/p5b_shadow.py`, Index entfernt):

```
Dateien: ['2026-11-22-echter-plan.json', '2026-11-22-ghost-plan.conflict-20261122-213934.json']
_recover_plan_from_disk() ohne Index -> 2026-11-22-ghost-plan
  Datei dazu existiert: False
get_current_task() -> None | STATE.active_plan_id: None
Aber plan_list zeigt in Arbeit: [('2026-11-22-echter-plan', '0/2'), ('2026-11-22-ghost-plan', '0/2')]
```

Die Recovery gibt auf, statt den nächsten Kandidaten zu prüfen — der Nutzer bekommt „No active
plan“ und einen Nudge zum Neuanlegen, obwohl ein gültiger Plan läuft.

**Fix:** In Stufe 2 nur Dateien akzeptieren, deren `plan_id` auf eine existierende Plandatei
zeigt (oder `.conflict-`/`.bak` hart ausschließen); Loop weiterlaufen lassen, wenn
`set_active_plan` False liefert.

---

## F-08 · P3 · Konfliktkopie hat Sekundenauflösung → zwei Konflikte in einer Sekunde überschreiben sich

**Ort:** `tools/base.py:421-429` (`f"{plan_id}.conflict-{now:%Y%m%d-%H%M%S}.json"` + `write_text`)

**Messbeleg** (`probes/p11_collision.py`):

```
Konflikt erster  -> 2026-11-22-kollision.conflict-20261122-214609.json
Konflikt zweiter -> 2026-11-22-kollision.conflict-20261122-214609.json
Konfliktkopien auf Platte: 1
   Inhalt: ... -> t1.name = mein-zweiter
```

Beide Meldungen nennen dieselbe Datei; der erste „gesicherte“ Stand ist weg. Die Sicherung, die
Datenverlust verhindern soll, verliert selbst Daten (relevant beim Agent-Retry im Sekundentakt).

**Fix:** `%f` (Mikrosekunden) oder `O_CREAT|O_EXCL` mit Suffix-Zähler.

---

## F-09 · P2 · `complete_task`: Nebenwirkungen vor dem validierenden Write; Konflikt erreicht das Tool als roher Traceback

**Ort:** `tools/task.py:319` (Honcho), `:321` (Locks freigeben), `:331` (`_save_plan`)

**Mechanik:** Status, Honcho-Eintrag und Lock-Freigabe passieren **vor** `_save_plan`. Scheitert
der Write (`PlanConflictError`), bleibt der Task auf Platte `in_progress`, aber seine Dateien sind
entsperrt. `plan_complete_tool` fängt die Exception nicht.

**Messbeleg** (`probes/p7_sidefx.py`, Konflikt natürlich erzeugt über den Honcho-Retry im
Kindprozess; Fremd-Write nach 1,5 s):

```
Locks vorher: ['/tmp/pf_c/p7/repo/a.py']
externer Write erfolgt, Kind laeuft noch: True
TOOL_EXC PlanConflictError Plan '2026-11-22-nebenwirkungen' wurde von einem anderen Prozess geaendert...
Locks nachher: []
Disk: t1.status = in_progress | current_task = t1
```

Also: Task unfertig, Datei ungeschützt, Modell bekommt einen Traceback statt einer
`{"error": "conflict", …}`-Antwort. `abort_plan` (`tools/plan_mgmt.py:38-58`) arbeitet genauso
(Cache-Plan → `_save_plan`) und kann denselben Zustand erzeugen.

**Fix:** Reihenfolge Save → (Honcho, Locks) oder Save-Ergebnis abwarten und bei Konflikt
zurückrollen; `PlanConflictError`/`PlanGoneError` in `plan_complete_tool`/`plan_update_tool` in
`fmt_ok`-Fehlerobjekte übersetzen.

---

## F-10 · P2 · Review-Gate wird **vor** dem Verify „passed“ gespeichert → Gate dauerhaft offen

**Ort:** `tools/task.py:855-863` (Auto-Save `review_result.status = "passed"`) vor
`:891-908` (Auto-Verify)

**Messbeleg** (`probes/p6_review.py`, Task mit `verify: "false"`, `review_profile: unit-test`):

```
vor complete | t1.status= in_progress | review_result= None
1) auto_verify=True -> Banner "✅ Success", error "Auto-verify failed — task not completed."
nach fehlgeschlagenem complete | t1.status= in_progress
   review_result= {'status': 'passed', 'issues': [], 'summary': 'Auto-review: Gate passed ...'}
2) zweiter Versuch ohne auto_verify -> status completed, next_task t2
```

Der fehlgeschlagene Lauf hinterlässt ein bestandenes Review; der zweite Aufruf vollendet den Task
ohne jede Prüfung. Zusätzlich wird ein Fehler unter „✅ Success“ gerendert (`fmt_ok`), was für das
Modell ein falsches Statussignal ist.

**Fix:** Review-Ergebnis erst nach erfolgreichem Verify persistieren (oder als „pending“ ablegen
und erst bei Erfolg auf „passed“ setzen); Fehlerfälle mit `fmt_err` rendern.

---

## F-11 · P2 · `plan_id` wird ungeprüft aus `goal` abgeleitet → roher `FileNotFoundError`

**Ort:** `tools/task.py:64` (`f"{now[:10]}-{goal.lower().replace(' ', '-')[:40]}"`), verwendet in
`_plan_path` (`tools/base.py:358`), `mkstemp(dir=path.parent, prefix=f".{plan_id}.")` (`:451`)

**Messbeleg** (`probes/p2_traversal.py`):

```
A goal='fix api/v2 handling' -> EXCEPTION FileNotFoundError:
   '/tmp/pf_c/p2/plans/2026-11-22-fix-api/.2026-11-22-fix-api/v2-handling.b9rbg4sv.tmp'
A goal='a/../../entkommen'   -> EXCEPTION FileNotFoundError: ... '/tmp/pf_c/p2/.2026-11-22-a/../../entkommen...tmp'
A goal='normal'              -> plan_id='2026-11-22-normal'  (ok)
```

Ein Goal, das einen Pfad nennt („fix api/v2 handling“, „src/admin/components“), lässt
`plan_create` mit einem nackten Traceback scheitern — statt zu normalisieren oder sauber zu
melden. Der absolute `plan_id`-Parameter scheitert ebenfalls (`probes/p2b_override.py`), d. h. ein
Ausbruch aus `PLANS_DIR` gelingt nur deshalb nicht, weil `mkstemp` einen Slash im Prefix nicht
mag — nicht, weil geprüft wird. Dieselbe Ableitung erzeugt Dateinamen mit `:`/`&`/Umlauten (in
`~/.hermes/plans` real vorhanden) und ist auf exotischen Filesystemen (exFAT/SMB) ein Ausfallgrund.

**Fix:** `plan_id` slugifizieren (`[^a-z0-9._-] → '-'`, `os.sep` verbieten) und in `_plan_path`
zusätzlich `Path(plan_id).name == plan_id` erzwingen.

---

## F-12 · P2 · `HERMES_HOME` wird für die Datenverzeichnisse ignoriert

**Ort:** `plan_core.py:48-63` (`PLANS_DIR`/`ROADMAPS_DIR` nur aus `PLAN_FOLLOW_*` oder
`Path.home()`), `coord_state.py:25` (gleiches Muster für `SHARED_DIR`)

**Messbeleg** (`probes/p3_home.py`, **nur** `HERMES_HOME=/tmp/pf_c/p3` gesetzt):

```
HERMES_HOME = /tmp/pf_c/p3
PLANS_DIR   = /home/jo/.hermes/plans
zeigt in HERMES_HOME: False
HOME-basiert: True
Roadmaps: /home/jo/.hermes/roadmaps
```

Zwei Konsequenzen: (1) Eine Hermes-Instanz mit eigenem `HERMES_HOME` (Test-, Staging-, zweiter
Nutzer-Account) schreibt ihre Pläne in das **produktive** `~/.hermes/plans` — Pläne und
`plans_index.json` vermischen sich über Instanzen hinweg, inklusive der Recovery (die dann fremde
Pläne adoptiert). (2) Der `PLAN_FOLLOW_TEST_GUARD` friert seine Wurzeln beim Import aus
`Path.home()` ein (`tools/paths.py:41`) und schützt damit ebenfalls nicht das tatsächlich benutzte
Verzeichnis, wenn `HERMES_HOME` abweicht.

**Fix:** `HERMES_HOME` als Fallback vor `Path.home()/".hermes"` auswerten (das Plugin kennt die
Variable bereits, `__init__.py:187`) und den Guard auf die *aufgelösten* Verzeichnisse beziehen.

---

## F-13 · P2 · `sessions.json`: Read-Modify-Write ohne `_state_lock` → ~50 % der Registrierungen verloren

**Ort:** `coord_state.py:167-205` (`register_session`, `unregister_session`, `update_session`) —
im Gegensatz zu `acquire_lock`/`release_lock`/`cleanup_stale_sessions`, die `_state_lock` nutzen.
Der Kommentar bei `:127-132` behauptet: „Alle mutierenden Funktionen halten deshalb eine
gemeinsame State-Lock über den kompletten Zyklus.“

**Messbeleg** (`probes/p14_sessions_race.py`, 3 Prozesse × 150 `register_session`):

```
registriert: 218 von 450 erwartet -> verloren: 232
registriert: 236 von 450 erwartet -> verloren: 214
```

Verlorene Einträge heißen: `index_owner()` findet den Besitzer nicht → Guard aus (F-01) → Index
wird überschrieben. Damit ist derselbe Schutz betroffen, dessen Korrektheit 0.5.38 behauptet.

**Fix:** `with _state_lock():` um alle drei Funktionen (Reihenfolge State-Lock → Datei-Lock
einhalten, wie im Kommentar beschrieben).

---

## F-14 · P2 · Abhängigkeitszyklus wird persistiert → unvollendbarer Plan ohne Fehlermeldung

**Ort:** `tools/task.py:122-139` (Statusvergabe + `_save_plan` ohne `validate_plan`)

**Messbeleg** (`probes/p13_cycle.py`):

```
Plan persistiert: 2026-11-22-zyklus | current_task = None | Status: {'t1': 'pending', 't2': 'pending'}
plan_current: None
complete_task(t1): {'status': 'error', 'message': "Task 't1' is not the current task."}
get_plan_status: 0/2 tasks (0%)
validate_plan: {"status": "invalid", ..., "errors": ["Circular dependencies detected between: t2, t1"]}
Index: None -> Recovery findet: None
```

Der Plan ist angelegt („Erfolg“), kann aber nie einen `current_task` bekommen, wird von der
Recovery nie gefunden und erscheint in `plan_list` als 0/2. `plan_validate` kennt den Fehler,
läuft aber nur auf Zuruf. (Die Statuszeile `blocked` wird in `tools/status.py:27` berechnet und
verworfen; nichts im Code setzt je `status = "blocked"`.)

**Fix:** `validate_plan` vor `_save_plan` in `create_plan` (und `plan_decompose`) aufrufen;
Zyklen/fehlende Deps als Fehler zurückgeben, nichts persistieren.

---

## F-15 · P2 · „Nur lesen“ ist kein Lesen: `plan_current` adoptiert fremden Besitz, schreibt den Index und nimmt Locks

**Ort:** `tools/status.py:160-173` → `get_current_task()` → `_get_active_plan(recover=True)`
(`tools/base.py:511-520`) → `set_active_plan` (`tools/task.py:483-503`: `_update_plans_index` +
`_auto_lock_task_files`)

**Messbeleg** (`probes/p12_read_write.py`, Session B ohne eigenen Plan, `PLAN_FOLLOW_LOCKS=1`):

```
A: Locks: [] | Index: 2026-11-22-besitz
B (nur plan_current): {"task": "t1", "adopted_plan": "2026-11-22-besitz",
                       "index_datei_geschrieben": true,
                       "locks": ["/tmp/pf_c/p12/repo/a.py"]}
B complete_task: {"status": "completed", "task_id": "t1", ...}
Plan des A auf Platte: {'t1': 'completed'}
```

Ein reines `plan_current` schreibt `plans_index.json` neu, übernimmt Locks auf Dateien, die eine
andere Session bearbeitet, und verschafft B danach Schreibrecht auf A's Plan (kein Besitz-Check in
`complete_task`/`update_task`). 0.5.38 schützt also den *Besitz* (A verliert seinen Plan nicht),
aber nicht den *Schreibzugriff*. Der Banner nutzt bewusst `recover=False`; die Tool-Ebene nicht.

**Fix:** Adoption in Lese-Tools nur, wenn kein fremder lebender Besitzer eingetragen ist (dieselbe
`index_owner`-Prüfung), oder `plan_current` mit `recover=False` und explizitem `plan_select`.

---

## F-16 · P3 · `drift_warnings` ist prozessweit — die Index-Warnung landet in der falschen Session

**Ort:** `tools/state.py:40` (`drift_warnings` bewusst prozessweit), `tools/base.py:262-266`
(Warnung wird dort angehängt)

**Messbeleg** (`probes/p16_warnleak.py`, Sessions A und B im selben Prozess):

```
Warnungen unter S-A (hat den Index): ["plans_index.json gehört Session S-A (Plan '2026-11-22-a') —
   eigener Plan '2026-11-22-b' wird nicht als globaler Anker eingetragen"]
Warnungen unter S-B (Verursacher):   [ ... identisch ... ]
```

Session A wird über ihren **eigenen** Anker informiert, als gehörte er einer fremden Session; die
Meldung nennt A's Plan als „eigenen Plan“ von B. Da der Banner `drift_warnings` anzeigt, sieht der
Nutzer von A eine falsche Aussage über seinen eigenen Plan.

**Fix:** Die Warnung im session-scoped Slot ablegen (oder mit der Session-ID filtern), nicht in
der prozessweiten Liste.

---

# Widerlegt (Kandidaten, die der Messung nicht standhielten)

| Kandidat | Ergebnis |
|---|---|
| **Plandatei wird bei Crash halb geschrieben** | Widerlegt. `mkstemp` + `flush` + `fsync` + `os.replace` (`base.py:451-457`); SIGKILL im Fenster lässt die Zieldatei byte-identisch und parsebar (`probes/p15_crashwrite.py`: `Zieldatei unveraendert/vollstaendig: True`). |
| **Verwaiste `.tmp`-Dateien stören Recovery/Listing** | Widerlegt. `glob("*.json")` und die Recovery ignorieren sie; ein künstlich neuer, valider `.tmp` mit `current_task` änderte das Recovery-Ergebnis nicht (`Recovery mit neuestem .tmp: 2026-11-22-tmp-rest`). Nur Disk-Litter (kein Cleanup). |
| **0.5.38: parallele Sessions nehmen sich den aktiven Plan (STATE) weg** | Hält. `STATE(A)` bleibt `plan-a`, während B `plan-b` anlegt (`probes/p9c_fix.py`), Slots sind sauber getrennt (`scope_key` = Session-ID). |
| **0.5.38: Ownership-Guard blockiert auch tote Sessions** | Hält. `last_seen` 2 h alt → Index wechselt korrekt auf den neuen Plan (`p9c`, Fall 3: `index = plan-c`). |
| **0.5.38: Ownership-Guard funktioniert, wenn `sessions.json` gefüllt ist** | Hält (`p9c`, Fall 2b). Der Defekt ist die Zulieferung (F-01/F-13), nicht die Logik. |
| **Doppeltes `complete_task` zählt doppelt** | Widerlegt. Zweiter Aufruf → `{"status":"error","message":"Task 't1' is not the current task."}`; Fortschritt zählt nur `completed`. |
| **Korrupte JSON lässt einen Hook/Banner crashen** | Widerlegt. `_load_plan` ist tolerant (Warnung + `None`). Der Schaden ist der stille Planwechsel (F-05), kein Crash. |
| **Task-ID-Kollision durch `plan_id_override` schreibt außerhalb `PLANS_DIR`** | Widerlegt (jedenfalls nicht erreichbar): `mkstemp` scheitert am `/` im Prefix → `FileNotFoundError`. Bleibt als Robustheitsmangel (F-11), nicht als Escape. |
| **`_recover_plan_from_disk` ignoriert den Index** | Widerlegt, Index hat Vorrang (Stufe 1) — das ist korrekt so. |

---

# Empfehlungen (Reihenfolge = Wirkung)

1. **F-01 fixen und mit Test absichern** — ein Test „nach `plan_create` steht die Session in
   `sessions.json`“ hätte die Regression verhindert. Alle `from .coord_state` in `tools/` auf
   `from ..` umstellen; `except Exception: logger.debug` durch `ImportError` + `warning(exc_info=True)`
   ersetzen (stille Fehlschläge sind hier die eigentliche Ursache).
2. **F-03 + F-04:** eine gemeinsame atomare, gelockte Schreibprimitive (`flock` + tmp + `replace`)
   für Plandatei **und** `plans_index.json`; `coord_state._atomic_write` existiert schon und ist
   benutzbar.
3. **F-05:** `.bak`-Restore bei `JSONDecodeError`; Recovery darf niemals still auf einen anderen
   Plan wechseln.
4. **F-06/F-07:** Konfliktkopien in ein Unterverzeichnis, aus Listing/Recovery ausschließen,
   bei `delete`/`archive` mitentfernen.
5. **F-02/F-11:** Eingabenormalisierung (Task-IDs, `plan_id`-Slug) mit harten Fehlern statt stiller
   Korrektur — die „Notes“-Mechanik von `normalize_tasks` ist gut, sie muss aber Verluste als
   Fehler melden.
6. **F-09/F-10:** Schreibreihenfolge „validieren → schreiben → Nebenwirkungen“; Fehler als
   formatierte Tool-Antwort, nicht als Traceback.
7. **F-12:** `HERMES_HOME` respektieren; Test-Guard an die aufgelösten Pfade binden.

---

# Anhang: Proben

| Probe | prüft | Befund |
|---|---|---|
| `probes/p1_dedupe.py` | Task-ID-Kollision | F-02 |
| `probes/p2_traversal.py`, `p2b_override.py` | `plan_id` aus Goal | F-11 |
| `probes/p3_home.py` | Pfadableitung / `HERMES_HOME` | F-12 |
| `probes/p4_index_atomic.py`, `p4b_trunc.py`, `p4c_run.py`, `p4b/{r2,w2}.py` | Index atomar? | F-04 |
| `probes/p5_ghost.py`, `p5b_shadow.py` | Konfliktkopien | F-06, F-07 |
| `probes/p6_review.py` | Review-Gate vs. Verify | F-10 |
| `probes/p7_sidefx.py` | Nebenwirkungen vor Save | F-09 |
| `probes/p8_race_natural.py`, `p8b_lost.py`, `p8c_barrier.py` (+ `lib_race`) | zwei Writer, gleicher Plan | F-03 |
| `probes/p9_fix.py`, `p9c_fix.py`, `p9d_coord.py` | 0.5.38-Fix + Gegenfall | F-01, Widerlegt |
| `probes/p10_corrupt.py`, `p10b_corrupt.py` | korrupte Plan-JSON | F-05 |
| `probes/p11_collision.py` | Konfliktkopie-Namenskollision | F-08 |
| `probes/p12_read_write.py` | Nur-Lese-Ops | F-15 |
| `probes/p13_cycle.py` | Abhängigkeitszyklus | F-14 |
| `probes/p14_sessions_race.py` | `sessions.json`-Race | F-13 |
| `probes/p15_crashwrite.py`, `p15b` | abgebrochener Write | Widerlegt |

Reproduktion: `cd /tmp/pf_c && env -u PYTHONPATH /usr/bin/python3 probes/<probe>.py`
(jede Probe legt ihr eigenes `BASE` unter `/tmp/pf_c/<name>` neu an; `HERMES_HOME` und
`PLAN_FOLLOW_*` werden darin gesetzt, das Repo bleibt unberührt).
