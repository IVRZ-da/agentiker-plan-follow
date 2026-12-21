# plan_follow Bug-Hunt — Runde 1 für 0.5.40 (inkl. code_intel-Interop)

Stand: 2026-11-22 · Basis: 0.5.40 (HEAD 713a4fd) · Session f58b738c-883
Alle Befunde mit Messbeleg. Probe-Skripte: /home/jo/.hermes/cache/scratch/pf_probe_*.py

---

## P1-1 — Honcho-Schreibpfad blockiert JEDEN Plan-Write 3–6 Sekunden

**Datei:** `tools/coordination.py:59-100` (`_save_plan_state_to_honcho` → `_retry_with_backoff`),
aufgerufen aus `tools/task.py:155` (create_plan) und `tools/task.py:319` (complete_task).

**Root-Cause:** `_load_plan_state_from_honcho()` wurde in 0.5.32 bewusst zum No-op gemacht, weil
Honcho als Plan-Recovery untaugt (Workspace/Peer-Mismatch: Plugin schreibt `plan-follow` /
`plan-follow-agent`, `~/.hermes/honcho.json` kennt `hermes` / `johannes`; außerdem 422 auf den
Query-Endpoint). Der **Schreib**pfad auf denselben falschen Workspace blieb drin — er hat keinen
Leser. Und er läuft synchron im Write-Pfad mit 3 Versuchen und Backoff (1s+2s), Timeout 5s/Aufruf.
Fehlt der Dienst, ist jeder Aufruf ein Verbindungsfehler → 3s Schlaf. Hängt auf Port 8001 ein
anderer Dienst, sind es bis zu 3×(5s+2s) = 21s.

**Messung** (`pf_probe_speed`, eigener $HOME, ohne Netzwerkdienst):
```
import: 0.10s  create_plan: 3.05s  complete: 6.05s
cProfile: create_plan 3.189s davon _save_plan_state_to_honcho 3.174s,
          time.sleep 3.002s (2 Aufrufe), urllib nur 0.055s
```

**Ist-Zustand Host:** `honcho: {}` in config.yaml, kein systemd-Unit, Port 8001 nicht belegt
(nur :8000). Der Normalfall ist also der 3s-Straffall.

**Wirkung:** Jeder `plan_create`, `plan_complete`, `plan_abort` kostet 3–6 s. Es erklärt auch die
Test-Suite-Laufzeit (1678 Tests, >6 min, fast kein CPU-Verbrauch — die Suite schläft).

**Fix:** Schreibpfad entfernen (wie den Lesepfad) oder hinter `PLAN_FOLLOW_HONCHO_SYNC=1` legen,
max. 1 Versuch, Timeout 0.5s, und den Aufruf aus dem Write-Pfad in einen Daemon/Thread ziehen.

---

## P1-2 — Review-Gate vergibt sich selbst ein „passed"

**Datei:** `tools/task.py:850-875` (`plan_complete_tool`, Zweig „Auto-save review result if none
exists yet (auto-pass)“).

**Root-Cause:** Existiert für einen Task mit Profil noch kein Review-Ergebnis
(`review_state == "in_review"`), schreibt `plan_complete` selbst
`{"status": "passed", "summary": "Auto-review: Gate passed (kein manuelles Review angefordert)"}`
und fährt fort. Das Gate prüft also nur den Fall „Review lief schon und ist durchgefallen“.
Tool-Beschreibung („Before completing, checks review gate“), Skill und `plan_review`-Workflow
versprechen das Gegenteil.

**Messung** (`pf_probe_gate.py`):
```
[D2] review_profile: 'unit-test'
[D2] review_result vorher: None
[D2] is_review_passed vorher: False
[D2] plan_complete(skip_review=False) -> status: completed
[D2] review_result nachher: {"status": "passed", "summary": "Auto-review: Gate passed (…)"}
[D2] status nachher: completed
```
Kein Review, kein Fehler, nur ein `logger.info`.

**Fix:** Statt Auto-Pass blockieren und auf `plan_review(task_id)` verweisen (der
`suggestion`-Text im else-Zweig existiert bereits und ist genau richtig).

---

## P1-3 — Dokumentierter Profil-Default `unit-test` ist unerreichbar

**Datei:** `tools/review.py:59-65` (`is_review_passed`) vs. `tools/task.py:74` (`create_plan`).

**Root-Cause:** `is_review_passed` will Tasks ohne `review_profile` als `unit-test` behandeln,
prüft dafür aber `"review_profile" not in task`. `create_plan` schreibt das Feld **immer**
(`t.get("review_profile", "none")`), also ist die Bedingung nie wahr.

**Messung:**
```
[D1] gespeichertes review_profile: 'none'
[D1] 'review_profile' in task: True
[D1] is_review_passed(task): True        ← Gate wird nie betreten
```

**Wirkung:** Jeder Task, der ohne explizites Profil angelegt wird (der Normalfall, auch für alle
Template-Tasks), hat kein Review — obwohl Skill und Docstring den Default zusagen.

**Fix:** Default in `create_plan`/`plan_create_tool` setzen („unit-test“ für kind != „review“),
nicht im Prüfpfad raten.

---

## P2-1 — Peer-Review-Ausnahme: Plan wird ungeprüft persistiert, Antwort sagt „created“

**Datei:** `tools/task.py:759-770`.

**Root-Cause:** `except Exception: logger.warning("Auto peer review failed (non-blocking)")` →
der Plan wird ohne Peer Review gespeichert und die Antwort enthält **kein** Feld, das den
Ausfall meldet (`status: created`). Die beworbene Invariante „Peer Review läuft vor dem
Persistieren, ein kritisches Finding stoppt den Plan“ fällt damit still aus.

**Beleg:** Codepfad gelesen; Ausnahme wird nicht nach außen signalisiert. Verifikation der
Wirkung: `run_peer_review` durch eine werfende Funktion ersetzen → Response enthält keinen
Hinweis (siehe Beleg im Bericht der Gate-Runde).

**Fix:** `peer_review: {"status": "failed", "error": ...}` in die Antwort, plus Warnung im Banner.

---

## P2-2 — Auto-Review: fehlgeschlagene Coverage-Messung blockiert nicht, Coverage erreicht den Reviewer nie

**Datei:** `plan_review.py:300-360` (`auto_review`, `build_review_prompt`).

**Root-Cause (zwei Teile):**
1. `if coverage_result and coverage_result.get("success") and not passed:` — bei einer
   fehlgeschlagenen Messung (`success=False`) wird der Zweig „coverage_failed“ übersprungen und
   der Status bleibt `ready`. Fail-open.
2. `build_review_prompt(...)` hat gar keinen Coverage-Parameter. Der Docstring verspricht
   „Review-Prompt bauen (mit Coverage-Daten als Kontext)“ — die Werte werden berechnet und dann
   verworfen (nur im Rückgabedict, das der Aufrufer nicht sieht). Der Check `test_coverage_90`
   steht im Profil, der Reviewer hat aber keine Zahl.

**Fix:** Messfehler = Status `coverage_failed`; Coverage-Zahlen in den Prompt.

---

## P2-3 — Review „ready“, obwohl keine einzige Datei lesbar war

**Datei:** `plan_review.py:197-296` (`read_task_files`), `build_review_prompt`.

**Root-Cause:** Für jeden Pfad aus `task["files"]` wird ein Eintrag angelegt — auch für nicht
existierende (`files_content[path] = ""`, „Non-existent files return empty content silently“).
Die Prüfung `if not files_content:` greift deshalb nie, und der Prompt endet mit
`"No files to review."`. Ein Task mit vertippten Pfaden gilt damit als review-fähig.

**Fix:** Nur existierende, nicht-leere Dateien zählen; wenn keine übrig bleibt → Status
`failed` mit „files nicht lesbar“.

---

## P2-4 — `validate_review_result` kann gleichzeitig `passed=False` und `status="passed"` liefern

**Datei:** `plan_review.py:180-195`.

**Root-Cause:** `passed` und `status` werden unabhängig normalisiert. Beispiel
`{"passed": False, "status": "blocked", "issues": []}` → `passed=False`, aber
`status="passed"` (weil `issues` leer und „blocked“ kein gültiger Status ist). Wer `status`
liest, sieht „passed“; wer `passed` liest, sieht „failed“.

**Fix:** `status` aus `passed` ableiten, nie unabhängig.

---

## P2-5 — MCP-Server spricht nicht MCP: `tools/list` wird nicht beantwortet

**Datei:** `mcp_server.py:191` (`if method == "list_tools"`), `mcp_server.py:251`
(`call_tool`), Fallback am Ende (`result: {}`).

**Root-Cause:** Die MCP-Spezifikation verwendet `tools/list` und `tools/call`. Der Server
behandelt `list_tools` / `call_tool`; jeder echte MCP-Client bekommt auf `tools/list` ein leeres
`result: {}` und sieht **null** Tools. Unbekannte Methoden erhalten ebenfalls `result: {}` statt
eines JSON-RPC-Fehlers (-32601), Fehler beim Aufruf landen als Text im `result` statt in `error`.

**Status:** Der Server läuft auf diesem Host nicht (kein systemd-Unit, Port 8123 frei) — deshalb
P2, nicht P1.

**Fix:** `tools/list`, `tools/call`, `initialize`-Versions-Echo, JSON-RPC-Fehlerobjekte.

---

## P2-6 — MCP `set_plan_status(task_id, "completed", plan_id="X")` schließt den Task im AKTIVEN Plan

**Datei:** `mcp_server.py:141-159`.

**Root-Cause:** Der Task wird gegen `plan_id` validiert, `complete_task(task_id)` arbeitet aber
immer auf dem aktiven Plan (`pc._get_active_plan()`). Existiert dieselbe Task-ID in beiden Plänen,
wird der falsche Plan fortgeschrieben. Die `aborted`/`else`-Zweige schreiben dagegen in `plan`
und ignorieren Locking/Besitzprüfung.

**Fix:** `set_active_plan(plan_id)` vor dem Aufruf oder `complete_task` plan-gebunden aufrufen.

---

## P2-7 — `plan_update` verbietet per Schema genau das Feld, das der Docstring bewirbt

**Datei:** `tools/schemas.py` (`plan_update.changes.additionalProperties: false` ohne
`parallel_groups`) vs. `tools/task.py:471-475` (Handler unterstützt es) und
`tools/descriptions.py` („parallel_groups is a plan-level change“).

**Beleg:** Schema-Dump zeigt `additionalProperties: false` und nur
`files/verify/depends_on/name/review_profile`; Handler verarbeitet `parallel_groups`.
→ Ein Schema-führendes Modell sendet das Feld nie; ein strikt validierender Client lehnt es ab.

---

## P3-1 — `plan_complete`: `auto_retry` im Text, nicht im Schema

Handler liest `args.get("auto_retry", 0)` und benutzt es für den Retry-Loop; das Schema kennt
nur `task_id`, `skip_review`, `auto_verify`, `auto_commit`. Beschreibung nennt `auto_retry (int)`.
Ein Client, der das Schema strikt befolgt, kann die dokumentierte Retry-Funktion nicht nutzen.

## P3-2 — `auto_verify`-Timeout lässt Kindprozesse weiterlaufen

`tools/auto.py:166-187`: `subprocess.run([... ,"bash","-c",cmd], timeout=…)` killt nur die bash.
Messung: `auto_verify_task("sleep 6; echo done", timeout=1)` → `sleep 6` läuft mit PPID 1 weiter
(verifiziert per `ps`). Bei `pytest`/`npm` bleiben Ports und Dateilocks hängen.
Fix: `start_new_session=True` + `os.killpg`.

## P3-3 — `tools/config.py`: zweite Pfadquelle ohne Nutzer

Docstring: „All modules access config via get/set“ — kein Produktionsmodul liest `CFG`
(nur `tests/test_config_module.py`). `CFG` ignoriert `PLAN_FOLLOW_PLANS_DIR`, das der echte
Resolver respektiert. Wer künftig „CFG benutzt wie dokumentiert“, schreibt in `~/.hermes/plans`
und umgeht die Test-Isolation. Fix: löschen oder auf den Resolver zeigen lassen.

## P3-4 — MCP: zwei Transporte, zwei Tool-Listen; `serverInfo.version` = 0.1.0

stdio listet 5 Tools (`list_plans`, `get_plan`, `get_active_plan`, `create_plan_from_mcp`,
`set_plan_status`), HTTP nur 3. `serverInfo.version` ist hartkodiert `0.1.0`, Plugin-VERSION ist
`0.5.40` — Drift ist für Clients sichtbar, die beides vergleichen.

---

## P2-8 — 16 von 39 Template-Tasks haben ein `verify`, das nicht fehlschlagen kann

**Datei:** `plan_templates.py:192-330` (`BUILTIN_TEMPLATES`).

**Root-Cause:** Systematische Prüfung aller 13 Vorlagen (39 Tasks):

| Fall | Tasks |
|---|---|
| `verify` fehlt ganz | analysis a1, a4 · docs dc1, dc4 · infrastructure i1, i2 · research rs1 · security s1, s3, s4 = **10** |
| `verify` endet in `\|\| echo '⚠️ …'` → immer Exit 0 | analysis a2, a3 · docs dc2, dc3 · infrastructure i4 · security s2 = **6** |
| absichtliche RED-Prüfung (`exit 1`/`exit 0` im if) | bugfix b1 · feature f2 · fix f1 = 3 (kein Befund) |

**Messung:** `pf_probe_templates.py` (Ausgabe oben im Bericht).

**Wirkung:** `plan_complete(auto_verify=true)` meldet für diese 16 Tasks „passed“, ohne irgendetwas
geprüft zu haben — und zwar genau bei den Plänen, die `plan_create` selbst aus einer Vorlage baut
(also im Normalfall). Das ist die Regel „ein Plan ohne verify-Command, der fehlschlagen kann, ist
kein Plan“, angewandt auf den eigenen Katalog.

**Fix:** `verify` pro Task Pflicht in `BUILTIN_TEMPLATES`, `|| echo` durch
`|| exit 1` ersetzen, und in `plan_create` beim Befüllen aus Templates ein Gate
(„Task ohne verify → Warnung im Ergebnis“) — analog zum Peer-Review-Gate.

## P3-5 — `TEMPLATES_DIR` friert den Pfad beim Import ein (gegen das Resolver-Muster)

`plan_templates.py:31-32` liest `PLAN_FOLLOW_PLANS_DIR` beim Import; `tools/resolver.py` liest
`plan_core.PLANS_DIR` bei jedem Aufruf. Wer den Pfad zur Laufzeit setzt (Tests, Gateway mit
mehreren Homes), liest User-Templates aus dem falschen Verzeichnis — dieselbe Doppelquelle wie
`tools/config.py:CFG` (P3-3).

---

## P2-9 — Drift-Check sieht neue Dateien nicht

**Datei:** `tools/auto.py:653-686` (`check_drift`), Zeile 676: `["git", "diff", "--name-only", "HEAD"]`.

**Root-Cause:** `git diff --name-only HEAD` listet nur Änderungen an **getrackten** Dateien.
Genau der häufigste Fall von Scope-Creep — der Agent legt eine neue Datei an, die nicht in
`task.files` steht — ist unsichtbar. Zusätzlich liefert der Check `[]` (kein Drift), wenn der Plan
kein `repo`/`repos` hat und das CWD kein Git-Repo ist; Pläne ohne `repo` (der Default in
`plan_create`) prüfen also nie.

**Messung** (`pf_probe_drift.py`, echtes Git-Repo, eigener $HOME):
```
Fall 1 (nur neue, ungeplante Datei):   Drift = []
Fall 2 (neue + geplante Datei):        Drift = []
Fall 3 (fremde getrackte Datei):       Drift = ['fremd.py']
```

**Wirkung:** `plan_complete(drift_info)` und `plan_verify()` melden „kein Drift“, obwohl eine
ungeplante Datei entstanden ist. Der Drift-Hinweis ist damit für den wichtigsten Fall stumm.

**Fix:** `git status --porcelain --untracked-files=all` und `??`-Einträge mitzählen; ohne
`repo`-Angabe den Git-Root des CWD ermitteln statt still `[]` zurückzugeben.

---

## Interop mit code_intel (Auftrag: „unter Einbezug des code_intel-Plugins“)

Geprüft, keine Defekte in plan_follow:

- **Health-Banner:** `tools/health.py:47` (`_loaded`) matcht `sys.modules`-Schlüssel
  suffix-tolerant (`key == name or key.endswith("." + name)`). Der Host lädt Plugins als
  `hermes_plugins.code_intel` — das Match greift. Der `_EXTERNAL_MODULES`-Loop
  (`health.py:148-150`) loggt nur auf DEBUG und beeinflusst kein Ergebnis (toter Loop, INFO).
- **Keine veralteten Tool-Namen:** plan_follow referenziert **keinen** `code_*`-op
  (`code_diagnostics`, `code_symbols`, `code_refactor`, `analysis_*` …). Die im code_intel-Repo
  verbreitete Fehlerklasse „Beschreibung nennt gelöschte Tool-/Op-Namen“ kommt hier nicht vor.
  Einzige Treffer sind Test-Fixtures und die Breaker-Präfixe (`code_`, `plan_`, `analysis_`,
  `research_`), die absichtlich greifen (Circuit-Breaker-Steering).
- **MCP spiegelt keine Fremd-Tools:** `mcp_server.py` exportiert nur plan_*-Funktionen; die
  `code_search`/`code_refactor`-Treffer stammen aus Test-Mocks, nicht aus Produktivcode.
- **`_fmt.py`-Divergenz (Befund für code_intel, nicht für plan_follow):**
  `plan_follow/_fmt.py` hat einen vollständigen rich-losen Fallback (Shim für Console, Panel,
  Table, Tree, Markdown, Syntax, Rule, `HAS_RICH`), `code_intel/_fmt.py:16-22` importiert rich
  **unguarded**. In einer Umgebung ohne rich scheitert `import code_intel` komplett (alle 70 Tools
  weg), während plan_follow weiterläuft. Belegt durch `diff -u` beider Dateien.
- **Doppelte `pre_llm_call`-/`post_tool_call`-Hooks:** beide Plugins registrieren sie. Der Host
  hängt die Rückgaben aneinander (verifiziert in den Hook-Signaturen beider Plugins), kein
  Überschreiben beobachtet.

---

## Widerlegt (kein Befund)

- **`_fmt.py`-Fallback ohne rich:** Shim (`Console`/`Panel`/`Table`/`Tree`/`Markdown`/`Syntax`/
  `Rule`) liefert korrekte Klartext-Ausgabe für `fmt_ok`/`fmt_err`/`fmt_table`/`fmt_info`/`fmt_warn`.
  Probe mit blockiertem `rich`-Import: Ausgabe sauber, `test_fmt_fallback.py` deckt es ab.
- **Tool-Schemas:** alle 39 Tools haben Schema + Beschreibung + `properties`
  (`PER_TOOL_SCHEMAS` vollständig, kein leeres Schema wie im code_intel-Vorfall).
- **Hook-Namen:** `pre_llm_call`, `post_tool_call`, `on_session_end` stehen alle in
  `VALID_HOOKS` der installierten Hermes-Version.
- **`shell=True`:** kommt im ganzen Plugin nicht vor.
- **MCP-Methodennamen sind der einzige Grund, warum kein Client Tools sieht** — die Tool-Liste
  selbst ist korrekt aufgebaut.
