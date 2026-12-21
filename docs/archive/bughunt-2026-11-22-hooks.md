# Deep Bug-Hunt: HOOKS + TOOL-FLÄCHE — `agentiker-plan-follow` 0.5.40

**Projekt:** `/home/jo/.hermes/plugins/plan_follow` (Hermes-Plugin, 39 Tools, 3 Hooks, 1.678 Tests)
**Datum:** 2026-11-22
**Arbeitskopie (unverändert):** `/tmp/pf_a/plan_follow` — das Original-Repo wurde nicht angefasst.
**Messumgebung:** `env -u PYTHONPATH /usr/bin/python3`, isolierte `PLAN_FOLLOW_PLANS_DIR` / `PLAN_FOLLOW_SHARED_DIR` je Probe unter `/tmp/pf_a/<probe>`.
**Host-Referenz:** `/home/jo/.hermes/hermes-agent` (Hermes ≥ 0.23.1) — Hook-Payloads und Tool-Result-Klassifikation wurden dort im Quelltext verifiziert, nicht angenommen.

Jeder Befund unten ist mit einem Skript belegt (`/tmp/pf_a/p*.py`); die Ausgaben sind zitiert.
Befunde, die sich **nicht** reproduzieren ließen, stehen in Abschnitt „Widerlegt" — inklusive der drei Muster aus der Schwester-Runde, die hier *nicht* zutreffen.

---

## Übersicht

| ID | Sev | Titel | Ort |
|----|-----|-------|-----|
| F1 | **P1** | `on_session_end` feuert pro **Turn** → Banner stirbt nach Turn 1, Locks werden jedes Turn-Ende freigegeben | `plan_hooks.py:1314`, Host `agent/turn_finalizer.py:888` |
| F2 | **P1** | Vier `from .coord_state import …` in `tools/` zeigen ins falsche Paket, werden still verschluckt | `tools/task.py:143,335`, `tools/plan_mgmt.py:72,112` |
| F3 | **P1** | Review-Gate passt sich selbst frei: `plan_complete` schreibt ein „passed"-Review, das nie stattfand | `tools/task.py:851-875` |
| F4 | **P1** | `on_session_end` arbeitet mit `get_session_id()` statt Payload-ID → löscht fremde Session/Locks oder gar nichts | `plan_hooks.py:1338,1350` |
| F5 | **P1** | Banner-Recovery adoptiert fremde Pläne: Besitzprüfung ist für neue Sessions leer → Session B übernimmt Plan von A | `plan_hooks.py:939-961` |
| F6 | P2 | Erster Turn nach Restart/`plan_select` ohne Banner **und** mit Lock-Release | `plan_hooks.py:1061-1069` |
| F7 | P2 | `_coord_cache` ist nicht session-keyed → fremde Notifications/„← du" im Banner, `plan_notify` wirkt nicht | `plan_hooks.py:523-549` |
| F8 | P2 | TTS-Queue: globaler Watermark, `commit_watermark` löscht Events **fremder Pläne** | `plan_hooks.py:44,770`, `tools/tts_queue.py:168-196` |
| F9 | P2 | Fehler werden als Erfolg gemeldet (fmt_err/fmt_ok ohne JSON-Fehlerkennzeichen) → Host sieht `status=ok` | `_fmt.py:208`, `tools/task.py:865`, `plan_sync.py` |
| F10 | P2 | Banner-Frequenz ist prozessglobal (`_last_task_id`) → Session B mit gleicher Task-ID bekommt keinen Banner; Off-by-one | `plan_hooks.py:26-28,1082-1093` |
| F11 | P3 | Dispatcher-Doc vs. Enum: `plan_lock` kann `list`/`my`, `plan_notify` `list`/`clear` — für das Modell unerreichbar | `tools/schemas.py:333,346` |
| F12 | P3 | `record_tool_call` ignoriert `status` (zählt Versuche) und wird nirgends angezeigt (toter Zähler) | `tools/base.py:94-106` |
| F13 | P3 | `_build_review_banner` schluckt Exceptions (`except: pass`); `is_review_passed` mutiert Task-Dicts | `plan_hooks.py:833`, `tools/review.py:56-61` |
| F14 | P3 | Schema verbietet dokumentierte Felder: `plan_update.changes.parallel_groups`, `plan_complete.auto_retry` | `tools/schemas.py:111`, `tools/descriptions.py:25` |

---

## F1 (P1) — `on_session_end` feuert nach **jedem Turn**; der Banner stirbt danach

**Mechanismus.** Der Hook heißt „session end", wird im Host aber am Ende **jedes Agent-Runs** ausgelöst — `agent/turn_finalizer.py:884-901`:

```python
# Memory provider on_session_end()/shutdown_all() are NOT called here:
# run_conversation() runs once per message; CLI/gateway own session-end cleanup.
_invoke_hook_safely(
    "on_session_end", logger,
    session_id=agent.session_id, task_id=effective_task_id, turn_id=turn_id,
    completed=completed, failed=failed, interrupted=interrupted,
    turn_exit_reason=_turn_exit_reason, model=agent.model, platform=_platform,
)
```

Das Payload enthält `turn_id`/`turn_exit_reason` — es ist ein Turn-Ende. (Für echte Session-Enden gibt es `on_session_finalize`, das das Plugin nicht registriert.)

Der Plugin-Hook (`plan_hooks.py:1314-1371`) behandelt es als Session-Ende und macht drei Dinge: Plan-Datei schreiben (`_last_session_end`), **alle Locks der Session freigeben**, **Session aus `sessions.json` löschen**.

Der Banner prüft Besitz in `tools/task.py:199-208`:
```python
owner = (get_session("sess") or {}).get("plan_id") or ""
if owner != plan.get("plan_id"):
    return None            # kein Banner
```
Ist die Session am Turn-Ende deregistriert, liefert der Besitz-Check im nächsten Turn `None` → kein Banner. Die Wieder-Registrierung passiert erst **danach** in `_do_coordination_housekeeping` (`plan_hooks.py:1067`) und wird am Ende desselben Turns erneut gelöscht.

**Messung** (`/tmp/pf_a/p16_lifecycle.py`, konsistente Session-ID = Normalfall Gateway/CLI):

```
Turn 1: BANNER   | session registriert:     0 | locks: []
Turn 2: NONE     | session registriert:     0 | locks: []
Turn 3: NONE     | session registriert:     0 | locks: []
Turn 4: NONE     | session registriert:     0 | locks: []
```

**Wirkung.** Der `[PLAN]`-Banner erscheint **genau einmal pro Session** und danach nie wieder; Task-Enforcement, Review-Hinweis, Drift-Warnung und die Lock-Anzeige sind ab Turn 2 aus. Zusätzlich ist jeder `plan_lock` wertlos: der Lock wird am Ende des Turns freigegeben, in dem er gesetzt wurde. (Dass es in der Praxis oft „funktioniert", liegt an F4: bei abweichender Prozess-ID schlägt das Unregister fehl und der Banner bleibt zufällig stehen.)

**Fix-Skizze.** Cleanup an `on_session_finalize` hängen (oder `on_session_end` nur reagieren lassen, wenn `completed and not turn_id`-artige Signale ein echtes Session-Ende anzeigen); Lock-Release/Unregister niemals im Turn-Pfad.

---

## F2 (P1) — Vier `coord_state`-Importe in `tools/` scheitern still

**Mechanismus.** `tools/task.py` und `tools/plan_mgmt.py` importieren `coord_state` eine Paketebene zu tief:

```python
# tools/task.py:143 (in create_plan)
from .coord_state import register_session      # -> plan_follow.tools.coord_state: existiert nicht
# tools/task.py:335 (in complete_task)
from .coord_state import update_session
# tools/plan_mgmt.py:72 / :112 (abort/delete)
from .coord_state import unregister_session
```

Belegt:
```
plan_follow.tools.coord_state -> ModuleNotFoundError No module named 'plan_follow.tools.coord_state'
plan_follow.coord_state       -> importierbar
```
Alle vier stehen in `try/except Exception` mit `logger.debug(...)`; in `create_plan` lautet die Meldung sogar irreführend „Honcho session registration failed (best-effort)". Korrekt wäre `from ..coord_state import …` (so macht es `tools/base.py:203`).

**Messung** (`/tmp/pf_a/p15_coordimp.py`):

```
1) nach create_plan ist die Session registriert? False | sessions: {}
4) plan_abort:  -> Success   Session noch in sessions.json? True  | {'sess-x': '2026-11-22-imp'}
5) plan_delete: -> True      Session noch registriert?      True  | {'sess-y': '2026-11-22-imp2'}
```

Mit DEBUG-Log sichtbar: `DEBUG:plan_follow:Honcho session registration failed (best-effort)` — der eigentliche `ModuleNotFoundError` wird nie geloggt.

**Wirkung.**
* Nach `plan_create` fehlt der Koordinations-Eintrag → der Folgeturn hat keinen Besitz → **kein Banner** (verstärkt F6).
* `plan_abort`/`plan_delete`/`plan_archive` melden Erfolg, lassen die Session aber auf einen abgebrochenen/gelöschten Plan zeigen → `plan_session` zeigt Phantome, `plan_notify` adressiert sie weiter, `get_current_task_fresh` prüft gegen eine tote Bindung.
* `complete_task` aktualisiert die Session-Bindung nicht.

---

## F3 (P1) — Das Review-Gate passt sich selbst frei

**Mechanismus.** `tools/task.py:850-875`:

```python
if not skip_review and not plan_core.is_review_passed(current):
    review_state = plan_core.get_task_review_state(current)
    if review_state == "in_review":                # genau der Fall "noch kein Review gelaufen"
        plan_core.save_review_result(task_id, {
            "status": "passed", "issues": [],
            "summary": "Auto-review: Gate passed (kein manuelles Review angefordert).",
        })
        ...
```

`in_review` heißt: `review_profile != "none"` **und** `review_result is None` (`tools/review.py:90-92`) — also „Review ist noch nicht passiert". Statt zu blockieren, schreibt der Handler ein bestandenes Review in die Plan-Datei und fährt fort. Blockiert wird nur, wenn ein Review **existiert** und `failed`/`pending` ist — der einzige Fall, in dem das Gate nichts nützt.

**Messung** (`/tmp/pf_a/p5_gate2.py`, Task mit `review_profile="full"`, `review_result=None`):

```
(a) review_state: in_review | is_review_passed: False
(a) plan_complete -> SUCCESS
(a) danach: t1.status = completed | review_result = {"status": "passed", "issues": [],
            "summary": "Auto-review: Gate passed (kein manuelles Review angefordert).", ...}
(a) auf Platte: {"status": "passed", ...}
```

**Wirkung.** Ein `review_profile` (`full`, `security`, …) erzwingt nichts; der Banner fordert gleichzeitig „⚠️ REVIEW REQUIRED → plan_review(...) vor plan_complete()". Die Plan-Datei enthält danach einen Review-Datensatz, der eine Prüfung behauptet, die nie stattfand — ein gefälschter Audit-Trail, den `plan_status`/`plan_auto_review` weiterverwenden.

**Nebenbefund (F13).** `is_review_passed` (`tools/review.py:56-61`) mutiert das übergebene Task-Dict: fehlt der Key `review_profile` (Altbestand), setzt es `task["review_profile"] = "unit-test"` und gibt `False` zurück. Dadurch wird im selben Aufruf `get_task_review_state()` zu `in_review` — und der Auto-Pass aus F3 greift auch für Tasks, für die nie ein Review konfiguriert war. Messung (`p5_gate2.py` (b)): `review_profile` fehlt → `is_review_passed` → `task['review_profile'] jetzt: unit-test`, `plan_complete -> SUCCESS`.

---

## F4 (P1) — `on_session_end` benutzt eine andere Identität als das Hook-Payload

**Mechanismus.** `plan_hooks.py:1334-1355`:

```python
session_id = plan_core.get_session_id()     # ContextVar/Env/Fallback-UUID
coord_state.release_all_locks(session_id)
coord_state.unregister_session(session_id)
```

Die Payload-ID (`kwargs["session_id"]`) wird nur für die Nudge-Buchführung verwendet (`:1317`). `get_session_id()` (`tools/base.py:53-70`) liefert ContextVar → `HERMES_SESSION_ID` → `SESSION_ID` → **neu erzeugte Zufalls-UUID**. `_do_coordination_housekeeping` macht es an derselben Stelle richtig (`sid = session_id or plan_core.get_session_id()`, `:98`).

**Messung** (`/tmp/pf_a/p6_session_end.py`):

```
vorher sessions: ['sess-A', 'sess-B']   locks: ['/proj/a.py', '/proj/b.py']
Fall 1 (keine Env-ID), on_session_end(session_id='sess-A'):
  sessions: ['sess-A', 'sess-B']        locks: ['/proj/a.py', '/proj/b.py']     # nichts passiert
Fall 2 (Env=Sess-A), on_session_end(session_id='sess-B'):
  sessions: ['sess-B']                  locks: ['/proj/b.py']
  -> sess-B beendet?  False
  -> sess-A (läuft weiter) gelöscht?  True
```

**Wirkung.** Zwei Fehlerbilder aus einer Ursache:
* **No-Op** (Subprozess/Worker/Cron ohne Laufzeit-ID): Session und Locks bleiben bis zu 60/120 min liegen (Cleanup `cleanup_stale_sessions/locks`), `plan_session` zeigt Leichen, fremde Sessions bekommen Lock-Konflikte auf Dateien, die niemand mehr hält.
* **Falsche Löschung** (Gateway/Subagent, Env-ID ≠ Payload-ID): das Ende von Session B deregistriert **Session A** und gibt **deren** Locks frei; B behält seinen Lock und bleibt registriert.

---

## F5 (P1) — Banner-Recovery adoptiert fremde Pläne

**Mechanismus.** `plan_hooks.py:939-961`:

```python
owner = (coord_state.get_session(session_id) or {}).get("plan_id") or ""
if owner and owner != plan_id:        # nur wenn schon eine ANDERE Bindung existiert
    return
set_active_plan(plan_id)              # adoptiert den neuesten Plan von der Platte
```

Für eine **neue** Session ist `owner == ""` → die Prüfung ist leer → sie adoptiert den Plan aus `plans_index.json` bzw. die neueste JSON mit `current_task` (`tools/base.py:_recover_plan_from_disk`) — also den Plan der laufenden Session. Der Docstring behauptet das Gegenteil („kein Cross-Session-Leak von Plänen fremder Sessions im Gateway-Prozess", `:31-34`).

**Messung** (`/tmp/pf_a/p13_adopt.py`):

```
A besitzt: 2026-11-22-plan-von-a | current: t1
B: STATE.active_plan vor Turn = None
B: STATE.active_plan nach Turn = 2026-11-22-plan-von-a
B: coord-Eintrag = {'plan_id': '2026-11-22-plan-von-a', ...}
B Turn 2: Banner? True -> CURRENT TASK: t1 — A-Task
B schließt A's Task ab: completed | current_task jetzt: t2
Sessions: {'sess-A': '…plan-von-a', 'sess-B': '…plan-von-a'}
```

**Wirkung.** Eine frische Session (neuer Telegram-Thread, Subagent, zweites CLI) übernimmt den Plan einer lebenden Session, zeigt deren Tasks und kann sie abschließen/weiterschalten. Zusammen mit F2 (keine Registrierung nach `plan_create`) ist das der Regelfall für jede zweite Session im selben Prozess. Der Plan ist danach zwei Sessions zugeordnet.

---

## F6 (P2) — Erster Turn ohne Banner; der „kein Task"-Pfad gibt Locks frei

**Mechanismus.** Reihenfolge in `on_pre_llm_call` (`plan_hooks.py:1051-1078`): erst Besitz-Check (`get_current_task_fresh`), dann — nur im `not current`-Zweig — `_do_coordination_housekeeping`, das die Session registriert. Nach Restart/`plan_select`/`plan_create` ist die Session (noch) nicht registriert → `current is None` → kein Banner. `_do_coordination_housekeeping(None, …)` ruft dabei zusätzlich `_release_locks_for_plan(sid, plan_id)` (`:112-119`).

**Messung** (`/tmp/pf_a/p9_recovery.py`, Prozess-Neustart simuliert, Plan auf Platte + Index):

```
Turn 1: NONE   | active_plan=True | owner=2026-11-22-restart-plan
Turn 2: BANNER | active_plan=True | owner=2026-11-22-restart-plan
Turn 3: NONE   | …   (Frequenz-Reduktion, s. F10)
```

und (`/tmp/pf_a/p10_freq.py`):
```
locks vorher: ['/proj/b.py']   ->  hooks._do_coordination_housekeeping(None, session_id="sess-B")
locks nachher: []
```

**Wirkung.** Genau der Turn, in dem die Session nach einem Neustart wieder anfängt, läuft ohne Task-Kontext; gleichzeitig werden ihre Locks fallengelassen. Das ist der Turn, in dem `is_first_turn=True` ist und `_try_session_recovery` den Plan adoptiert — die Adoption wird also nicht angezeigt.

---

## F7 (P2) — Koordinations-Snapshot ist nicht session-keyed

**Mechanismus.** `plan_hooks.py:523-549` cached `{sessions, locks, notifs, my_sid}` unter dem Schlüssel `"snapshot"` mit 30 s TTL. `my_sid` und `notifs` stammen aus `plan_core.get_session_id()` — die *erste* Session, die den Cache füllt, bestimmt 30 s lang das „ich" aller anderen.

**Messung** (`/tmp/pf_a/p7_coord_cache.py`): Notification von A an B liegt auf Platte; A rendert zuerst.

```
Snapshot nach A: my_sid = sess-A | notifs = []
Snapshot nach B: my_sid = sess-A | notifs = []      # B ist sess-B und hat 1 Nachricht
B-Banner enthält 'Nachricht'? False
Notifications-Datei danach: {"sess-B": [{... "read": false}]}
```

**Wirkung.** `plan_notify` verspricht laut Tool-Beschreibung „Notifications appear in the target session's Hook-Banner" — im Ziel-Banner erscheinen sie nicht (bzw. beim falschen Empfänger), solange der Cache warm ist; die Nachricht bleibt unread liegen. Zusätzlich ist die `_prev_coord_sig`-Kompaktzeile (`:596-609`) prozessglobal, sodass Session B Änderungen von A als „nichts geändert" sieht.

---

## F8 (P2) — TTS-Watermark ist global; `commit_watermark` löscht fremde Events

**Mechanismus.** Die Queue hat **eine** Datei mit **einem** `seq`/`last_seq` für alle Pläne (`tools/tts_queue.py`), `commit_watermark(seq)` entfernt **alle** Events `seq <= n`, und `read_events` flusht gegen `max(since_seq, state["last_seq"])`. Der Plugin-Zähler `_tts_announced_seq` (`plan_hooks.py:44`) ist ebenfalls prozessglobal statt pro (plan, session).

**Messung** (`/tmp/pf_a/p8c_tts.py`): Events `(1, plan-B, plan_created)`, `(2, plan-A, task_completed)`, `(3, plan-A, task_completed)`.

```
A-Banner TTS: [... Aufgabe abgeschlossen: A1], [... A2]
_tts_announced_seq = 3 | pending_watermark = 3
Queue nach commit: tts_queue: 0 offen, seq=3, last_seq=3
Events nach commit: []
B-Banner TTS: KEINE      |  B sieht 'Plan B erstellt'? False
read_events(pid_b, 'sess-B', 0): []
```

**Wirkung.** Die „Plan erstellt"-Ansage von Plan B ist dauerhaft weg, weil eine andere Session ihren Watermark committet hat. Der Fehler ist still (kein Log, keine Anzeige) und trifft jede parallele Session im selben Prozess. Der Renderpfad ist dabei korrekt rein lesend — der Verlust entsteht im Observer-Pfad.

---

## F9 (P2) — Fehler werden als Erfolg gemeldet (auch dem Host)

**Mechanismus.** `fmt_err` liefert eine Rich-Box mit dem Titel „❌ Error" (`_fmt.py:208`), also **kein JSON**. Der Host klassifiziert Tool-Ergebnisse über `agent/display._detect_tool_failure` → `has_failure_marker()` (`agent/tool_result_classification.py:52-57`), das nach einem `"error"`/`"failed"`-Key im Kopf sucht. Beides trifft nicht zu:

```
fmt_err ist gültiges JSON: nein -> JSONDecodeError
has_failure_marker(fmt_err) = False
has_failure_marker(fmt_ok)  = False
```

Zusätzlich werden echte Fehler als `fmt_ok({... "error": "Review not passed ..."})` ausgegeben (`tools/task.py:865-888`) und in `plan_sync.py` als `fmt_ok({"success": False, "error": "repo is required (owner/repo)"})`:

```
╭───────────────────────────── ✅ Success ─────────────────────────────╮
│   success │ False                                                     │
│   error   │ repo is required (owner/repo)                             │
╰───────────────────────────────────────────────────────────────────────╯
```

**Wirkung.**
* `post_tool_call` erhält `status="ok"` für gescheiterte `plan_*`-Aufrufe → der **Circuit Breaker kann für plan_-Tools nie auslösen**, obwohl `_BREAKER_CRITICAL_PREFIXES` `plan_` enthält (`plan_hooks.py:144-147`). (Der vollständige Host-Pfad `agent.display._detect_tool_failure` ließ sich in der Sandbox nicht importieren — `ModuleNotFoundError: ruamel`; die Entscheidung hängt dort aber an genau den beiden gemessenen Prädikaten `json.loads`/`has_failure_marker`, und `model_tools._tool_result_observer_fields:679-694` liefert ohne beide `("ok", None, None)`.)
* Host-seitige Wiederholungs-/Loop-Guardrails und Telemetrie zählen Fehlschläge als Erfolge.
* Für das Modell ist der grüne Rahmen das dominante Signal; der Fehler steht nur im Payload.

---

## F10 (P2) — Banner-Frequenz ist prozessglobal (und zählt falsch)

**Mechanismus.** `_last_task_id` und `_banner_turn_counter` sind Modul-Globals (`plan_hooks.py:26-28`), nicht pro Session. `if task_id != _last_task_id: … else: counter += 1; if counter < 4: return None` (`:1082-1093`).

**Messung.** (`/tmp/pf_a/p10_freq.py`, zwei Pläne, beide `current_task == "t1"`):
```
sess-A: BANNER  CURRENT TASK: t1 — A-Eins
sess-B: KEIN BANNER
sess-B: KEIN BANNER
```
(`/tmp/pf_a/p9_recovery.py`): nach einem Banner in Turn 2 folgen Turn 3, 4, 5 ohne Banner — bei `_BANNER_FULL_EVERY_N_TURNS = 4` also ein Banner alle **5** Turns (Off-by-one: der Zähler wird nach dem Banner auf 0 gesetzt und vergleicht `< 4`).

**Wirkung.** Session B sieht ihren Task gar nicht, wenn ihre Task-ID zufällig der von A entspricht (bei Template-Plänen immer: `t1`, `p0`, …); zugleich erscheint der Banner seltener als dokumentiert. Review-/Drift-Hinweise hängen am selben Pfad und verschwinden mit.

---

## F11 (P3) — Dispatcher-Aktionen außerhalb von Enum und Modell-Beschreibung

`plan_lock_tool` dokumentiert `'lock', 'unlock', 'status', 'list', 'my'` (`coord_state.py:524`), `plan_notify_tool` `'send', 'check', 'list', 'clear'` (`:575`). Das Modell sieht:

```
plan_lock.action:   enum=["lock","unlock","status"]   (tools/schemas.py:333)
plan_notify.action: enum=["send","check"]             (tools/schemas.py:346)
```

Direkt aufgerufen funktionieren alle fünf bzw. vier Aktionen (`/tmp/pf_a/p3_ops.py`: alle „✅ Success", kein „Unknown action"). Die Fähigkeiten sind also implementiert, aber über das Schema nicht wählbar und in der Tool-Beschreibung nicht genannt — ein schema-strenger Client kann sie nicht aufrufen. (Die *strengere* Variante des Musters — Beschreibung nennt einen op, der im Enum fehlt — liegt **nicht** vor, siehe „Widerlegt".)

---

## F12 (P3) — `record_tool_call` zählt Versuche und wird nie angezeigt

```python
def record_tool_call(tool_name, duration_ms, status):   # tools/base.py:94
    STATE.tool_metrics[tid]["total_calls"] += 1          # status wird nicht benutzt
    ...
```
`status` fließt in keine Zahl ein (Fehlversuche zählen wie Erfolge), und `get_tool_metrics()` hat **keinen Leser** außer dem Re-Export in `plan_core.py:91` — kein Banner, kein Tool gibt die Metriken aus. Der Zähler ist toter Code; würde er angezeigt, wäre er irreführend.

---

## F13 (P3) — Stille Ausnahmen im Banner-Pfad

`_build_review_banner` (`plan_hooks.py:805-835`) endet mit `except Exception: pass` — ein Fehler dort entfernt den Review-Hinweis unsichtbar, obwohl alle anderen Banner-Teile über `_safe_section` sichtbar gemacht werden (`:185-191`). Der Effekt ist derselbe wie bei F3, nur ohne Spur: der Agent sieht weder „REVIEW REQUIRED" noch eine Fehlermeldung.
Zusätzlich mutiert `is_review_passed` das Task-Dict (siehe F3) — ein Lesezugriff mit Schreibnebenwirkung auf ein Plan-Objekt.

---

## F14 (P3) — Schema verbietet, was Beschreibung und Handler anbieten

* `plan_update.changes` hat `additionalProperties: false` mit nur `files, verify, depends_on, name, review_profile` (`tools/schemas.py:98-111`). `plan_update_tool` verweist in der Fehlermeldung ausdrücklich auf `parallel_groups` (`tools/task.py:978`), `update_task` unterstützt es als Plan-Feld (`:471-475`), und die Tool-Beschreibung nennt es „a plan-level change". Ein schema-treuer Client darf es nicht senden → die dokumentierte Änderung der Parallel-Gruppen ist über `plan_update` nicht erreichbar.
* `plan_complete` bewirbt `auto_retry` (`tools/descriptions.py:25`), der Handler liest es (`tools/task.py:893`), das Schema hat kein solches Feld (`tools/schemas.py:49-56`).

Beides ist kein Absturz (Hermes validiert Argumente nicht hart), aber die Tool-Fläche widerspricht sich selbst.

---

# Widerlegt (gemessen, kein Befund)

**1. „Hook liest ein kwargs-Feld, das der Host nicht liefert" — trifft nicht zu.**
Host-Quellen: `model_tools.py:697-719` sendet `tool_name, args, result, task_id, session_id, tool_call_id, turn_id, duration_ms, status, error_type, error_message`; `agent/turn_context.py:919-932` sendet `session_id, task_id, turn_id, user_message, conversation_history, is_first_turn, model, platform, parent_session_id, sender_id`. Der Plugin-Hook liest genau diese Namen (`plan_hooks.py:1142-1149`, `904-917`). Das Feld `error` (das der Hook als Fallback liest) existiert nicht mehr, ist aber nur ein Fallback. Der reale Defekt ist die *umgekehrte* Richtung: der Hook **ignoriert** die gelieferte `session_id` (F4).
Nebenprüfung: `_valid_hook_names()` liest 48 VALID_HOOKS per AST; alle drei Plugin-Hooks sind enthalten → Hook-Registrierung ist wirksam, kein stiller Ausfall.

**2. „Dispatcher-Description nennt einen op, der im Enum fehlt" — in der strengen Form nicht vorhanden.**
Automatischer Abgleich aller 39 registrierten Schemas (Description + Parameter-Doku vs. `enum`): `plan_lock` und `plan_notify` nennen in der **Modell-Beschreibung** exakt die Enum-Werte (`tools/descriptions.py:239-258`); Abweichungen gibt es nur zwischen **Handler-Docstring** und Enum (→ F11). `plan_roadmap` führt `cmd` als dokumentierten Alias mit identischem Enum (`schemas.py:284`, `:268-284`) — kein toter Wert. Alle im Enum beworbenen Templates (`plan_create.template`, 13 Werte) lassen sich erzeugen (Probe `p11_templates.py`: 11/11 ohne Zusatz-Tasks erfolgreich; `multi`/`free` scheiterten nur an meinem Test-`verify: "true"`, das die Peer-Review zu Recht ablehnt).

**3. „Schemas umgehen den Token-Budget-Gate" — kein solcher Gate vorhanden.**
Der Host hat kein Pro-Tool-Schema-Budget; `tools/tool_search_catalog.py` (`CHARS_PER_TOKEN`, `listing_max_tokens`) begrenzt nur das **Katalog-Listing** der deferred Tools. Eager gestellte Tools sind davon bewusst ausgenommen; das Plugin markiert drei davon (`__init__.py:83,120-136`) und dokumentiert den `_HERMES_CORE_TOOLS`-Rebind als einzigen Hebel (`scripts/validate_gate.py`, Allowlist `no core override`). `tools/tool_search.py:129-135` liest `_HERMES_CORE_TOOLS` ungecacht → die Markierung wirkt (im Hermes-Kontext; in meiner Sandbox fehlt `toolsets`, das Plugin loggt das korrekt und bleibt deferred).

**4. „Template `infrastructure` fehlt in `plan_template(action=list)`" — Messfehler meinerseits.**
Die Erstmessung (`n in txt`) schlug fehl, weil die Rich-Tabelle den Namen auf `infrastruct…` kürzt. Der Eintrag ist vorhanden (`plan_templates.py:285`, `TEMPLATE_NAMES:494`), `plan_create(template="infrastructure")` funktioniert.

**5. Weitere geprüfte und unauffällige Punkte.**
* Manifest ↔ Registrierung: 39/39 Tools, keine Differenz; Hooks `pre_llm_call`, `post_tool_call`, `on_session_end` stimmen mit `plugin.yaml` überein.
* Alle 39 Tools haben eine nicht-leere Beschreibung und einen `parameters`-Block.
* Banner-Geometrie: alle Zeilen exakt gleich breit (75 Zeichen im Testfall), keine abgeschnittene Provenienz-Zeile; die 96-Zeichen-Kappung greift erst bei langen Task-Namen.
* `_refresh_snapshots` (git/drift) respektiert `_SNAPSHOT_TTL = 120 s` — kein Subprozess pro Tool-Aufruf.
* `plan_todo` Write-Mode: `in_progress`/`pending`-Änderungen werden tatsächlich ignoriert, aber das ist in der Tool-Beschreibung so dokumentiert („Other status changes are ignored").

---

# Hinweise ohne Befund-Status (nicht verfolgt)

* `send_notification` bildet IDs als `f"{from_session}-{len(notifs)+1}"` (`coord_state.py:427`) — IDs sind pro Empfänger nicht eindeutig; für Dedupe unbrauchbar.
* `on_post_tool_call` matcht Terminal-Kommandos per Substring (`f" {p}" in cmd`, `plan_hooks.py:1187-1191`) und Task-Dateien per Substring (`any(f in file_path …)`, `:1249`) — beides erzeugt Fehlklassifikationen (z. B. `echo "git commit"`, `a.py` matcht `xa.py`).
* `plan_time` speichert pro `task_id` (ohne `plan_id`-Default) in eine globale Tracking-Datei — gleiche Task-IDs in zwei Plänen kollidieren (`plan_suggest.py:241-261`).
* `_build_governance`/`_build_breaker_banner` enthalten die Zeile „→ Johannes entscheiden lassen" (`plan_hooks.py:851`) — projektspezifischer Text in einem generischen Plugin.

---

# Repro-Index

| Datei | Befund |
|-------|--------|
| `/tmp/pf_a/probe_lib.py` | Harness (isolierte Dirs, Modul-Reload, Plan-Helfer) |
| `/tmp/pf_a/p1_turns.py`, `p16_lifecycle.py` | F1, F6 |
| `/tmp/pf_a/p2_surface.py` | Tool-Fläche: Enums, Beschreibungen, Schema-Dump (`tool_surface.json`) |
| `/tmp/pf_a/p3_ops.py` | alle dokumentierten Dispatcher-Aktionen direkt aufgerufen |
| `/tmp/pf_a/p4_gate.py`, `p5_gate2.py` | F3, F13 |
| `/tmp/pf_a/p6_session_end.py` | F4 |
| `/tmp/pf_a/p7_coord_cache.py` | F7 |
| `/tmp/pf_a/p8c_tts.py` | F8 |
| `/tmp/pf_a/p9_recovery.py` | F6, F10 |
| `/tmp/pf_a/p10_freq.py` | F6 (Lock-Release), F10 |
| `/tmp/pf_a/p11_templates.py` | Template-Enum (Widerlegt 4) |
| `/tmp/pf_a/p12_fmt.py` | F9 |
| `/tmp/pf_a/p13_adopt.py` | F5 |
| `/tmp/pf_a/p15_coordimp.py` | F2 |

Aufruf immer als:
```bash
cd /tmp/pf_a && env -u PYTHONPATH /usr/bin/python3 p16_lifecycle.py
```
