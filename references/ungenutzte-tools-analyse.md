# Analyse: 5 ungenutzte Plan-Tools — Agent-Nutzung erzwingen oder entfernen?

Stand 2026-12-22 (nach 0.7.0-Fusion). Frage von Johannes: „macht es nicht mehr Sinn,
dafür zu sorgen, dass der Agent sie auch wirklich nutzt" statt sie zu entfernen?

> **Stand 0.8.0: umgesetzt.** plan_time, plan_decompose und plan_sync sind entfernt
> (Tool-Fläche 35 → 32); plan_duedate + plan_simulate haben ihre Trigger in 0.7.1
> bekommen, plan_create nimmt `due` pro Task an.

## 1. Datengrundlage

### Nutzung (einzige Quelle: `~/.hermes/plans/.session-logs/tool-calls.log`)
48.425 geloggte Tool-Calls, 2026-11-10 bis 2026-12-22. Davon plan_follow: 4.835.

| Tool | Aufrufe | | Tool (Vergleich) | Aufrufe |
|---|---:|---|---|---:|
| plan_complete | 3084 | | plan_validate | 25 |
| plan_update | 553 | | plan_roadmap | 22 |
| plan_create | 504 | | plan_notify | 18 |
| plan_current | 154 | | plan_lock | 10 |
| plan_select | 151 | | plan_delete | 8 |
| plan_review_save_result | 106 | | plan_abort | 6 |
| plan_status | 57 | | plan_export | 0 |
| plan_list | 40 | | plan_template | 0 |
| plan_archive | 38 | | plan_diff | 0 |
| plan_review | 27 | | plan_search | 0 |
| **plan_time** | **0** | | plan_todo | 0 |
| **plan_duedate** | **0** | | plan_suggest | 0 |
| **plan_simulate** | **1** | | plan_restore | 0 |
| **plan_decompose** | **0** | | | |
| **plan_sync** | **0** | | | |

Nebenbefund: „0 Aufrufe" ist nicht exklusiv für die 5 — plan_export, plan_template,
plan_diff, plan_search, plan_todo, plan_suggest, plan_restore haben ebenfalls 0.
Das Kriterium „nie gerufen" allein rechtfertigt also keine Entscheidung.

### Live-Daten (`~/.hermes/plans`, 441 Plaene / 2.696 Tasks)
- `depends_on` gesetzt: 1.331 Tasks (49 %) — Abhaengigkeiten sind der Normalfall.
- `parallel_groups`: 6 Plaene — parallel gearbeitet wurde fast nie.
- `subtasks` (plan_decompose): 2 Tasks; `due`: 0; `time_tracking.json`: existiert nicht.

### Sichtbarkeit im Prompt
- `skills/SKILL.md` (274 Zeilen): nur `plan_duedate` hat eine Tabellenzeile (Z. 39);
  plan_time, plan_simulate, plan_decompose, plan_sync kommen **0x** vor.
- Keine Prompt-Section im Plugin. Der `pre_llm_call`-Banner (`plan_hooks.py:1330-1342`)
  zeigt Task-Header, Drift, **Deadlines** (`_build_due_banner` → `plan_core.get_task_due_info`),
  Roadmap, Git, Coord, TTS, Review, Health, Breaker — er nennt aber keines der 5 Tools.
- Deferred Tools erscheinen nur als Katalogzeile (Name + erster Satz, max. 80 Z.)
  im `tool_search`-Katalog. `plan_export`, `plan_suggest` ... fehlen im Skill ebenfalls.

### Kosten je Tool
| Tool | Schema (Zeichen) | Code | Test-Referenzen | Daten-Konsument im Plugin |
|---|---:|---|---:|---|
| plan_time | 885 | plan_suggest.py (501 Z. fuer 3 Tools) | 55 in 7 Dateien | **keiner** (nur plan_time selbst liest time_tracking.json) |
| plan_duedate | 1002 | tools/plan_mgmt.py (Due-Teil) | 70 in 7 Dateien | Banner `_build_due_banner` (DEADLINE SOON/OVERDUE) |
| plan_simulate | 869 | plan_suggest.py | 19 in 3 Dateien | keiner (Ergebnis nur Tool-Antwort) |
| plan_decompose | 1546 | plan_decompose.py (504 Z.) | 285 in 7 Dateien | expand/promote in Tasks (plan_decompose selbst) |
| plan_sync | 1247 | plan_sync.py (499 Z.) | 127 in 7 Dateien | keiner; `export` ueberschneidet sich mit plan_export, `github` braucht `gh`-CLI |

## 2. Drei Ursachen fuer die Nicht-Nutzung

1. **Kein Ausloeser.** 4 von 5 stehen nicht im SKILL.md, keine wird vom Banner oder von
   plan_create/plan_complete erwaehnt. Der Agent kann einen deferred Tool-Namen nur
   finden, wenn er vorher weiss/dass er sucht.
2. **Kein sichtbarer Nutzen (oder kein Consumer).** Wer `plan_time` startet, sieht die
   Zeit nirgends wieder: plan_status, plan_complete, Banner, Export und Review lesen das
   Feature nicht. Ein Agent, der sich beobachtet, merkt: Ergebnis = Datei, die keiner liest.
   `plan_simulate` liefert einen Bericht, aber nichts im Workflow nutzt ihn.
3. **Der Default-Weg reicht.** plan_create(tasks=[...]) + depends_on deckt 49 % der Tasks
   ab; parallel_groups (6 Plaene) braucht niemand aktiv. Fuer Fristen gibt es keinen
   Bedarf (0 due in 441 Plaenen), fuer Zeit-Reporting keine Frage des Users.

## 3. Was „Agent nutzt es wirklich" konkret hiesse — und was es kostet

| Tool | Mechanik fuer echte Nutzung | Aufwand | Nutzen |
|---|---|---|---|
| plan_duedate | **klein:** SKILL-Zeile mit Trigger („Nutzer nennt Frist: heute/morgen/+2d/bis Freitag → plan_duedate"); Banner warnt danach automatisch (ROT/GELB). Optional: `due`-Feld in plan_create-Tasks zulassen, damit `plan_create` die Frist direkt mitnimmt. | S (SKILL-Zeile, Doku) / M (due in plan_create) | ehrlich: Fristen sind im Plan-Leben selten, aber wenn, ist der Nutzen sichtbar (Banner). Feature ist fertig verdrahtet. |
| plan_simulate | SKILL-Zeile („vor Aufgaben mit depends_on: kritischer Pfad + parallele Gruppen"); **Description ist falsch:** „Use this BEFORE plan_create" — das Tool braucht aber einen EXISTIERENDEN Plan (plan_id oder aktiv). Zeile korrigieren; Optional: plan_create-Antwort setzt bei >2 Tasks ohne parallel_groups einen Hinweis. | S | mittel: 49 % Tasks haben depends_on, aber nur 6/441 Plaene parallel_groups → echtes Parallelisierungspotenzial bleibt liegen. Automatik-Hinweis (S) wuerde den Agent davon in Kenntnis setzen. |
| plan_time | ohne Consumer sinnlos. Erst Instrumentierung bauen: Auto-Start in plan_current (Task-Wechsel), Auto-Stop in plan_complete, Dauer in plan_complete-Antwort + plan_status-Sicht + Banner. Dann ist die Datenbasis fuer „wie lange dauerte X" automatisch da. | M-L (Code + Tests) | nur wenn Zeit-Reporting gewollt ist. Sonst: entfernen. |
| plan_decompose | HTN-Compound-Tasks: kein Trigger-Bedarf erkennbar (Sub-Tasks = plan_create-tasks + depends_on). | Entfernen: M (504 Z. + 285 Test-Refs) | gering. |
| plan_sync | `export` doppelt plan_export; `github` schreibt GitHub-Issues per `gh` (Organisation ist auf Forgejo, GitHub nur Spiegel); `import` von Markdown -> Plan ist Nische. | Entfernen: M (499 Z. + 127 Test-Refs) | gering. |

## Empfehlung

**Nicht alle 5 „zum Nutzen zwingen" — nur die, deren Output der Agent oder der Nutzer
auch sieht.**

**Entscheidung (Johannes, 2026-12-22):** plan_time → entfernen; plan_decompose +
plan_sync → entfernen; Trigger fuer plan_duedate + plan_simulate + due in plan_create
→ ja. Umsetzung: 0.7.1 (Trigger + due in plan_create), 0.8.0 (Entfernen der drei Tools).

1. **plan_duedate behalten + Trigger setzen (0.7.x, klein).** SKILL-Zeile schaerfen
   („Frist im Auftrag → plan_duedate; Banner zeigt DEADLINE SOON/OVERDUE"). Optional
   `due` in plan_create-Tasks (dann uebernimmt die Plan-Erstellung die Frist ohne
   Extra-Call). Das ist der einzige der 5 mit fertigem, sichtbarem Output-Pfad.
2. **plan_simulate behalten + Trigger + Description-Fix (0.7.x, klein).** SKILL-Zeile
   („vor Tasks mit depends_on / bevor du parallel_groups von Hand bildest") und die
   irrefuehrende Description „BEFORE plan_create" korrigieren (Tools brauchen einen Plan).
   Optional (S): plan_create-Antwort haengt bei >2 Tasks ohne parallel_groups eine
   Hinweiszeile an („plan_simulate findet parallele Gruppen").
3. **plan_time: Entscheidung noetig — entweder Consumer bauen oder entfernen.** Ohne
   Instrumentierung (Auto-Start/Stop + Dauer in plan_complete/plan_status) ist
   „Agent soll es nutzen" sinnfrei; mit Instrumentierung ist es ein Feature, das
   Johannes wahrscheinlich nie abfragt (kein Zeit-Reporting in 441 Plaenen gefragt).
   Tendenz: entfernen, es sei denn Zeit-Reports sind gewollt.
4. **plan_decompose und plan_sync: entfernen (0.8.0).** Kein Trigger-Bedarf, kein
   Consumer, grosser Code-/Test-Ballast (plan_decompose 504 Z. + 285 Test-Refs,
   plan_sync 499 Z. + 127 Test-Refs). Vorher pruefen, ob ein Nutzer sie in Doku/Skill
   nennt (SKILL: 0 Treffer).
   Alternative, falls Johannes die Features behalten will: nur SKILL-Zeilen + bei
   plan_sync den `github`-Zweig auf Forgejo umstellen (API existiert, siehe
   plan_pr_create / `git.ivory.green/api/v1`).

**Aufwand der kleinen Schritte (1+2):** ~30 Minuten, 2 SKILL-Zeilen, 1 Description-Fix,
1 Doku-Test-Anpassung. Kein Breaking.

## Offene Fragen an Johannes

- plan_time: Consumer bauen (Auto-Tracking) oder Tool entfernen?
- plan_decompose + plan_sync: entfernen oder behalten (dann nur Doku-Trigger)?
- Soll plan_create `due` direkt akzeptieren (eine Quelle fuer Fristen)?
