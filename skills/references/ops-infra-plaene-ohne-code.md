# Ops-/Infra-Pläne ohne Code

<!-- Ausgelagert aus skills/SKILL.md (0.6.13). Lazy: skill_view(name="plan-follow", file_path="references/ops-infra-plaene-ohne-code.md") -->


1. **Aufrufweg:** Ab v0.5.34 liegen `plan_create`, `plan_current`, `plan_complete`, `plan_update`
   und `plan_status` eager im Tool-Set — direkt aufrufen. Ist nur die Bridge verfügbar (ältere
   Installation oder `tool_search` greift), zuerst `tool_describe(['plan_create'])`, dann
   `tool_call({"calls": [{"name": "plan_create", "arguments": {...}}]})`. `arguments` NICHT
   verschachteln — genau eine Ebene `{name, arguments}`.
2. **Tasks statt Template:** `plan_create` akzeptiert `tasks` direkt (ohne `template`) oder
   `template: 'free'`/`'multi'` mit `params.tasks`. Beides gleichzeitig ist nicht verlassen:
   mit `template: 'research'` + eigenen `tasks` gewann das Template — es entstanden `p0` plus
   `rs1..rs3`, die eigenen Tasks waren weg. Also immer nur EINE Quelle übergeben, und nach
   jedem `plan_create` `plan_status()` prüfen: stimmt die Gliederung nicht, die Tasks per
   `plan_update` (Name, `verify`, `files`) umschreiben, **bevor** der erste Task startet.
   Sonst arbeitest du die Template-Phrasen ab statt der eigenen Analyse.
   Der Direkt-Zweig erzeugt keinen p0-Task — bei Bedarf selbst einen Task `p0` anlegen und
   vom ersten Task per `depends_on` referenzieren.
3. **verify ehrlich halten:** Bei fehlendem oder bedeutungslosem verify (`echo`, `true`)
   ersetzt der Auto-Review den Projekt-Testbefehl — bei Ops-Plänen ist das falsch. Vorher
   einen echten Shell-Check eintragen (z.B. `systemctl is-active nginx`), sonst besteht der
   Plan eine Prüfung, die nichts prüft.
4. `plan_update` ist pro `tool_call` ein einzelner Aufruf. Lokale Plan-Tools nicht in einem
   Block bündeln; nur `connectors__`-Tools dürfen gebündelt werden.
   **`changes` ist verschachtelt:** `{"task_id": "T2", "changes": {"verify": "…"}}`, nicht
   `{"task_id": "T2", "verify": "…"}`. Das flache Formular bricht mit „missing required
   argument(s): changes" ab — das sieht nach einem fehlenden Schema-Feld aus, ist aber eine
   falsch gebaute Payload.
5. Verify-Befehle müssen fehlschlagen können. Scheinprüfungen wie `test -n "1"` immer
   verwerfen, sie bestehen immer und schützen nichts. Zwei Gegenproben sichern das ab:
   - **Kein Pipe am Ende.** `cmd | tail -3` liefert den Exit-Code von `tail`, nicht von
     pytest/bench — jeder rote Test wird grün. Ausgabe in eine Datei und den Code selbst
     weitergeben: `cmd > /tmp/v.log 2>&1; rc=$?; tail -3 /tmp/v.log; exit $rc`. Verkettete
     Prüfungen mit `test $rc1 -eq 0 -a $rc2 -eq 0` abschließen, nie mit `;` (das letzte
     Kommando gewinnt).
   - **Unter `set -o pipefail` wird `cmd | grep -q …` auch bei TREFFER rot**, sobald `cmd`
     selbst mit ≠0 endet (`hermes cron list`, `git log` mit Warnung, jeder Client mit
     Exit-Code). In einem Status-/Verify-Skript ist das ein Fehlalarm gegen die eigene
     Anlage: `grep` findet den Eintrag, `pipefail` gibt 1 zurück, und man sucht den Fehler
     im geprüften System statt im Skript. Output erst einsammeln, dann prüfen:
     `out="$(cmd 2>/dev/null || true)"; grep -qi muster <<<"$out"`. Gegenprobe vor dem
     Urteil: den Treffer künstlich herstellen und den Exit-Code des Skripts ansehen.
   - **Vor der Implementierung einmal laufen lassen.** Ein Verify, der schon jetzt grün ist,
     prüft nichts. Die `-k`-Filter auf Testnamen setzen, die es noch nicht gibt
     (`-k 'stats_cache or ranking_snapshot'`): pytest endet dann mit Exit 5 („no tests ran")
     und der Task ist bis zur Implementierung ehrlich rot. Diese Namen im Task-`name`
     festhalten, sonst heißen die Tests beim Umsetzen anders und der Verify bleibt für
     immer rot.
   - **Testzahl nicht an der Zusammenfassungszeile ablesen.** Steht im Projekt
     `addopts = "-q"` (pyproject/setup.cfg) und du hängst noch ein `-q` an, läuft pytest als
     `-qq` und druckt **gar keine** Zusammenfassung: „N passed" fehlt, `grep passed` findet
     nichts, und `--collect-only -q` zeigt nur Datei-Zähler (`tests/test_x.py: 83`) statt
     Testnamen (`grep -c '::'` → 0). Testzahl über `--collect-only` **ohne** Zusatz-`-q`
     holen, den Exit-Code prüfen und die Fortschrittspunkte als Plausibilitätscheck nehmen.
6. Danach `plan_validate(plan_id)` ausführen und den Plan dem User zur Freigabe zeigen.
   Erst nach expliziter Freigabe mit dem ersten Task beginnen.
7. **Wenn der Transport den Payload nicht durchbringt** (`tool_call` bricht mit „calls is not
   valid JSON" ab, schon bei wenigen KB und verschachtelten Task-Arrays): Plan-Datei direkt
   schreiben und per `plan_select` aktivieren. Das ist derselbe Speicherort, den die Tools
   nutzen, und `plan_validate` prüft danach die Struktur:
   - Pfad: `~/.hermes/plans/<plan_id>.json`
   - Top-Level-Keys: `plan_id`, `goal`, `created`, `plan_version` ("1"), `repo`,
     `current_task` (null), `tasks`, `tts_flags` (`{"task_completed": []}`)
   - `tasks` ist ein **DICT** (Key = Task-ID), kein Array. Jeder Task: `id`, `status`
     ("pending"), `name`, `files` (Liste), `verify` (String), `review_profile`
     ("none"…"full"), `review_result` (null), `depends_on` (Liste)
   - Reihenfolge: `plan_select(plan_id)` (kleiner Payload, geht durch) →
     `plan_validate(plan_id)` → `plan_status()`
   - In `verify` nur ASCII und einfache Anführungszeichen verwenden; mehrzeilige oder
     backslash-lastige Regex-Kommandos stattdessen in ein `scripts/`-Skript auslagern.
   - **Kein Python-Einzeiler mit Liste oder Comprehension im verify.** Die verschachtelten
     Quotes zerfallen beim Durchreichen: `python3 -c 'rows=[l for l in s.splitlines() …]'`
     kommt als `rows=` an, und der Verify scheitert an sich selbst statt am Code — die
     Fehlermeldung (`SyntaxError`, `AssertionError` ohne Inhalt) sieht nach einem
     Code-Problem aus. Dasselbe gilt für `assert all(x < 89 for x in y), [len(x) …]`, weil
     das Komma als Argumenttrenner gelesen wird. Solche Prüfungen als
     `scripts/check_x.py` ablegen und nur `python3 scripts/check_x.py` aufrufen; alles
     andere auf `grep`/`test`-Ketten beschränken.
8. **Was der Auto-Review beim Anlegen ablehnt** — `plan_create` endet dann mit
   `status=blocked` und schreibt nichts auf Disk:
   - `parallel_groups`-Tasks, die per `depends_on` auf einen Task **ausserhalb** der Gruppe
     zeigen → `critical`. Entweder die Abhängigkeit mit in die Gruppe nehmen oder die
     Gruppe weglassen. Der praktische Nutzen der Gruppe ist gering: Build und Download
     lassen sich im EXECUTE auch ohne Gruppendefinition gleichzeitig anstossen.
   - Tasks ohne `files`-Eintrag → `important`. Jeder Task braucht mindestens einen Pfad,
     auch reine Ops-Tasks — das Protokoll- oder Doku-File, das er schreibt, genügt.
     Ohne `files` funktionieren Drift-Check und Auto-Commit nicht.
   - **`depends_on`-Werte, die es in der `tasks`-Liste nicht gibt → `critical`, der Plan
     wird gar nicht geschrieben.** Wer Tasks ohne eigenes `id` übergibt, bekommt
     automatisch `1..N`; ein `depends_on: ["t2"]` aus der eigenen Gliederung zeigt dann
     ins Leere („Task '4' depends_on 't2' which does not exist in this plan"). Jedem Task
     ein **explizites `id`** geben (`store`, `provider`, `report` …) und in `depends_on`
     exakt diese Strings verwenden — dann bleibt die Gliederung lesbar, der Review findet
     die Knoten, und die ganze Tasks-Liste lässt sich in einem Rutsch nachbessern, statt
     die IDs der Autovergabe hinterherzuraten.
9. **Einen Task nachträglich einfügen** (neue Erkenntnis mitten in der Planung):
   `plan_update` ändert nur bestehende Tasks und kann keinen anlegen. Plan-JSON direkt
   editieren, Task-Dict einsetzen, die `depends_on` der Nachfolger umbiegen, Task-Keys in
   Laufreihenfolge neu sortieren, dann `plan_select(plan_id)` + `plan_validate(plan_id)`.
   Task-IDs müssen nicht numerisch fortlaufend sein — `P5G` zwischen `P5` und `P6` ist
   zulässig, die Laufreihenfolge steuert allein `depends_on`.
   **`plan_update` setzt Status (seit 0.6.7 auch im Schema).** Erlaubt sind `files`, `globs`,
   `verify`, `depends_on`, `name`, `kind`, `stage`, `status`, `review_profile` und
   `parallel_groups`; `status` ist einer von `pending`, `in_progress`, `aborted`, `blocked` —
   `completed` läuft ausschließlich über `plan_complete` (Review-Gate/Verify). `aborted` auf
   dem current Task rückt `current_task` weiter. `parallel_groups` ist planweit; `task_id`
   darf dafür fehlen. Ein versehentlich abgeschicktes `plan_complete` setzt `current_task`
   bereits weiter: `plan_update(task_id, {"status": "pending"})` holt nur den Task-Status
   zurück; um ihn wieder zum current Task zu machen, muss `current_task` in der Plan-JSON
   gesetzt werden (`tasks` ist ein Dict; `completed_at` entfernen). Danach `plan_current()`
   gegenprüfen — die TTS-Meldung „Aufgabe abgeschlossen“ kommt schon aus dem abgelehnten
   Aufruf und ist kein Beleg.
10. **Zwei Sessions, ein Index.** `plans_index.json` ist geteilt: eine parallele Session, die
    `plan_select`/`plan_create` aufruft, verschiebt den aktiven Plan. Dein `plan_complete`
    scheitert dann mit `P3 is not the current task (current: P5)` oder — wenn der fremde
    Index gerade auf einem abgeschlossenen Plan steht — mit `No active plan`, obwohl P3 in
    deiner Plan-Datei offen ist: die Plan-Dateien sind getrennt, nur der Index kollidiert.
    Beide Meldungen haben dieselbe Ursache. `plan_status()` zeigt, welcher Plan aktiv ist,
    `plan_select(<eigene plan_id>)` holt ihn zurück.
    **Task-IDs sind zwischen Plänen nicht unterscheidbar:** die Fehlermeldung nennt die fremde
    ID (`Aktuell: T5`), und ein `plan_complete('T5')` würde den fremden Task abschließen.
    Vor jedem Abschluss prüfen, dass `plan_current()` die **eigene `plan_id`** zeigt, und erst
    dann die eigene Task-ID senden. Bei minutenlanger Arbeit kann die andere Session
    zwischendurch erneut umschalten — die Prüfung gehört direkt vor den `plan_complete`,
    nicht an den Blockanfang. (Der Banner zeigt denselben fremden Plan; ein Banner-Task, den
    man nicht angelegt hat, ist ein Umschalt-Signal, kein Arbeitsauftrag.)
    `plan_select` vor jedem Block hilft nur bis zum nächsten Umschalten der anderen Session.
    Vorgehen: verify-Command einmal im Terminal laufen lassen, dann `status` und
    `current_task` direkt im eigenen Plan-JSON setzen (die fremde Session fasst nur den Index
    an, nie deine Datei). Am Ende gegenprüfen, dass alle Tasks `completed` sind.
    **Ein `plan_complete`, das mit `No active plan` abbricht, kann trotzdem geschrieben
    haben.** Der Fehler entsteht im Index-Lookup, nachdem der Task bereits auf `completed`
    gesetzt und der `current_task` weitergerückt wurde — im schlechtesten Fall sind dadurch
    auch nachfolgende Tasks abgeschlossen. Nach einem solchen Fehler **nicht** blind erneut
    abschließen, sondern `plan_status()` prüfen (bzw. die Plan-Datei lesen) und nur die
    Tasks nachziehen, die wirklich offen sind.
    **Warum es passiert** — prozessglobaler `STATE`, `os.environ` als Session-ID-Quelle und
    ein einziges `active_plan_id` im Index — plus die Umbauten, die es dauerhaft lösen:
    `references/cross-session-plan-state.md`.
    **Seit 0.5.38 behoben** (wirkt erst nach `hermes gateway restart` **von außen** — der
    Gateway hält das Python-Modul im Speicher): Session-ID kommt aus dem ContextVar des
    Gateways, `STATE` hält den aktiven Plan pro Session, und `_update_plans_index`
    überschreibt den Index nicht mehr, wenn der Anker einer anderen *lebenden* Session
    gehört (TTL 60 min; tote Sessions blockieren nicht, der eigene Plan geht nach
    `sessions.json`). `plan_current`/`plan_status` melden einen fremden Anker zusätzlich als
    `hinweis`. Grenzen: zwei Sessions am **selben** Plan brauchen weiter eine explizite
    Entscheidung, und auf einer Installation unter 0.5.38 läuft das alte Verhalten weiter.
    Die Prüfung „zeigt `plan_current` meine `plan_id`?" bleibt deshalb Pflicht, direkt vor
    dem `plan_complete` — sie kostet einen Call und fängt genau diesen Versionsfall.
    **Den Index nach der Arbeit zurückgeben.** Wer `plan_select(<eigene plan_id>)` nur benutzt
    hat, um die eigenen Tasks abzuschließen, stellt am Ende den vorher aktiven Plan der
    anderen Session wieder her. Sonst erbt sie deinen Plan und läuft in dieselbe Kette aus
    „not the current task" — du hast ihr den Anker genommen, den sie nicht mehr prüfen kann.
    Ein Satz im Abschlussbericht genügt.
    **Der `depends_on`-Verdacht des Auto-Reviews ist Heuristik, kein Befund.** Seit 0.5.44
    meldet er nur noch, wenn ein **früherer** Task im selben Dateibereich nach Vorarbeit klingt
    (setup/init/migrate/install/bootstrap/seed) und der eigene Task nach Verbrauch
    (use/run/test/deploy/build/update) — dann steht der Kandidat in der Meldung, die Severity
    ist `cosmetic` und der Vorschlag liegt in `suggestion` statt `fix`. Fehlt der Kandidat,
    kommt keine Meldung. Frühere Versionen matchten Substrings (`run` in „Änderungen") und
    meldeten `important` auch bei eigenständigen Tasks. In jedem Fall: nicht als Finding
    behandeln und die Gliederung nicht danach verbiegen — relevant ist er nur, wenn zwei Tasks
    dieselbe Datei anfassen (dann serialisiert `depends_on`, siehe `bug-hunt`
    Punkt 46).
11. **`auto_verify` läuft in einer Subprocess-Shell mit der Env des Hermes-Prozesses.**
    Verify-Strings mit Kommandosubstitution oder Pipes (`test $(find … | wc -l) -le 5`) können dort
    fehlschlagen, obwohl derselbe String im Terminal grün ist — dann bleibt der Task auf
    `pending` und der Plan sieht aus, als wäre die Arbeit nicht getan. Bei allem jenseits
    eines einzelnen einfachen Kommandos: erst im Terminal verifizieren, dann
    `plan_complete(auto_verify=false)`.
    - **Das Arbeitsverzeichnis ist die Session, nicht das Repo.** `auto_verify` läuft in der cwd
      des Hermes-Prozesses (z. B. `/home/jo`), auch wenn der Plan per `repo:` auf ein Projekt
      zeigt. `test -s REPORT.md` scheitert dann, obwohl die Datei im Projekt liegt, und der Task
      bleibt `pending` samt „Auto-verify failed“-Meldung ohne stdout/stderr. Verify-Befehle mit
      absoluten Pfaden schreiben (`test -s /pfad/REPORT.md`) oder `cd /pfad && …` voranstellen.
    - **Geerbter `PYTHONPATH` ist die häufigste Ursache.** Der Hermes-Prozess setzt
      `PYTHONPATH` auf Kernel-Scratch + eine fremde Runtime-venv; ein Verify, der `pytest`
      im Plugin-Repo startet, importiert dann fremde `site-packages` und liefert Dutzende
      Phantom-Failures (`ModuleNotFoundError`, ein Bruchteil der Tests wird überhaupt
      gesammelt). Fix: jeden Interpreter-Aufruf im Verify mit `env -u PYTHONPATH` prefixen
      (`env -u PYTHONPATH /path/to/venv/bin/python -m pytest …`). Im Terminal-Tool tritt das
      nicht auf — nur im `plan_complete`-Pfad, was die Diagnose verfälscht.
    - **Derselbe geerbte `PYTHONPATH` killt den Pre-Commit-Hook.** `git commit` startet den
      Hook, der Hook erbt die Env der Session, und sein `python3` (3.13) importiert die
      3.14-`site-packages` aus `PYTHONPATH`: `ModuleNotFoundError: hypothesis._native`, Commit
      abgelehnt, obwohl dieselbe Suite im Terminal grün läuft. Commit deshalb mit
      `env -u PYTHONPATH git commit …` — das gilt für JEDEN Repo-Commit aus einer
      Hermes-Session, nicht nur für Verifies. Weil der Hook danach in seiner eigenen
      Umgebung prüft, vorher `env -u PYTHONPATH /usr/bin/python3 -c "import pytest_cov"`
      verifizieren, BEVOR ein Coverage-Gate blockierend gestellt wird — sonst blockiert der
      Hook jeden Commit, auch den ersten nach der Änderung.
    - **`python3` im Verify ist nicht dein Terminal-`python3`.** Die Subprocess-Shell löst
      `python3` gegen die Hermes-Runtime auf, in der z. B. `pytest` fehlt (`No module named
      pytest`), obwohl derselbe Befehl im Terminal grün ist. Interpreter absolut angeben
      (`/usr/bin/python3 -m pytest tests -q`), nachdem du ihn einmal geprüft hast
      (`/usr/bin/python3 -c 'import pytest'`).
      **Seit 2026-11-30 nennt `auto_verify_task` die Ursache selbst:** endet der Verify mit
      `No module named pytest`, trägt das Ergebnis ein `hint`-Feld mit dem absoluten
      Interpreter-Vorschlag; bei unbekanntem Befehl (`Kommando nicht gefunden`) einen
      PATH-Hinweis. Das Urteil bleibt ausschließlich der Exit-Code — der Hinweis erklärt nur.
      **Bewährtes Muster:** die ganze Prüflogik in ein Script unter `~/.hermes/scripts/`
      legen, dort `PYTHON="${GATE_PYTHON:-/usr/bin/python3}"` setzen und im Task-`verify`
      nur `bash /home/jo/.hermes/scripts/verify_x.sh` aufrufen. Dann ist der Verify kurz
      (keine Quote-Verschachtelung), der Interpreter eindeutig und im Terminal identisch
      ausführbar — genau das trennt „grün im Terminal, rot im Gate“.
      **Für Pläne mit mehreren Artefakt-Tasks: EIN Skript mit `--phase <task_id>`.**
      Jede Phase prüft die harte Bedingung ihres Tasks (Datei existiert, Mindestzeilen,
      Store-Zustand, Pflichtfelder) und beendet mit dem Exit-Code der Prüfung. Vorteil
      gegen N Einzel-Verifies: ein Skript zu pflegen, alle Verify-Strings bleiben kurz
      (`python3 …/check.py --phase t3`), und ein Fehlschlag nennt den Grund im Klartext
      (`FAIL: nur 3 Proben-Zeilen, erwartet >= 8`). Die Bedingung muss aus den Daten
      kommen, nicht aus `echo` — sonst besteht der Plan eine Prüfung, die nie rot wird.
    - **Modul ≠ Binary.** `python3 -m ruff check .` scheitert mit `No module named ruff`,
      obwohl der `ruff`-Binary auf dem PATH liegt und derselbe Aufruf im Terminal grün ist.
      Die Hermes-Runtime hat die CLI als Binary, nicht als installiertes Paket. Für
      Lint-/Format-Tools den Binary-Pfad aufrufen (`/home/jo/.local/bin/ruff check .`),
      nie `-m` — gilt genauso für `black`, `eslint`, `prettier`. Die Modul-Form nur nehmen,
      wenn du sie in genau diesem Interpreter einmal erfolgreich geprüft hast.
    - **Laufzeit: der Verify muss ins Zeitfenster passen, nicht nur grün sein.** Eine Suite,
      die im Terminal 150 s braucht, endet im `auto_verify` mit `exit_code: None` (kein
      stdout, keine Meldung) — das sieht wie ein kaputter Verify aus, ist aber ein Abbruch
      nach Zeit. In den Task-`verify` gehört der schnelle, aussagekräftige Ausschnitt (die
      berührten Testdateien plus `version_check`), die Gesamtsuite bleibt beim
      Pre-Commit-Hook, der sie beim Release ohnehin fährt. Kommt `exit_code: None` ohne
      Ausgabe zurück, den Befehl im Terminal timen und kürzen — nicht am Test zweifeln.
    - **Verify gegen die echte Ausgabestruktur schreiben, nicht gegen die erwartete.** Ein
      JSON-Verify auf Keys, die das Skript anders benennt (`fts5_only` vs. `kcases.k4`),
      scheitert erst beim Abschließen. Nach dem ersten Lauf die Ausgabe ansehen und den
      Verify daran anpassen — oder ihn nur auf Exit-Code plus eine Zeile `OK` stützen.
    - **Versions-/Text-Greps gegen den Commit-Body**, nicht gegen die Subject-Zeile:
      `git log --format=%B -1 | grep -q 'VERSION 0.1.1'`. `git log --oneline -1` zeigt nur die
      erste Zeile und wird rot, obwohl der Commit stimmt.
    - **„Repo sauber" heißt `test -z "$(git status --short)"`.** `git status --short | grep -qv .`
      kippt die Logik (Exit 1 genau dann, wenn nichts zu committen ist).
    - **Ketten ohne `;`.** `a && b; c` führt `c` auch aus, wenn `b` scheitert, und der Task
      wird grün. Ausschließlich `&&` verketten.
    - **Vor dem Abschließen syntaktisch prüfen:** `bash -n -c "<verify>"` über alle Tasks.
      Ein Verify mit Syntaxfehler ist ein garantiert roter Task.
      **Dasselbe vor `plan_create`.** Der Auto-Peer-Review prueft die Verify-Strings mit
      `bash -n` und meldet einen Syntaxfehler als `verify_executable` (important) -- er kann
      ihn aber nicht reparieren, und der Plan wird trotzdem persistiert. Dann liegen Tasks
      mit unmoeglichem Verify auf Disk und muessen per `plan_update` nachgezogen werden.
      Mehrzeilige/verschachtelte Kommandos deshalb vorher einmal durch `bash -n -c` schicken
      oder in ein Skript unter `scripts/` auslagern.
    - **Remote-Vergleich nicht über lokale Refs.** `git rev-parse github/main` schlägt fehl,
      wenn der Ref lokal nie gefetcht wurde, obwohl der Push klappte. Stattdessen
      `test "$(git rev-parse HEAD)" = "$(git ls-remote <remote> refs/heads/main | cut -f1)"`.
      **Zwei Remotes in einem `git fetch a b` gehen nicht:** git liest den zweiten Namen als
      RefSpec und bricht mit Exit 128 ab (`Konnte Remote-Referenz <name> nicht finden`).
      Einzeln fetchen (`git fetch -q forgejo && git fetch -q github`) oder `git fetch --all`.
      Der Exit 128 sieht nach Netzwerk/SSH aus, ist aber ein Aufruffehler — wer am SSH-Key
      debuggt, sucht am falschen Ende.
    - **Kein `grep -q pattern && exit 1`-Muster** — das `||`/`&&`-Konstrukt feuert auch bei
      gefundenem Pattern falsch. `test -z "$(git status --porcelain)"` bzw.
      `if grep -q …; then exit 1; else echo ✅; fi` schreiben.
15. **Ein grep-Verify darf nicht auf den eigenen Erklärtext passen.** Verifiziert ein Task ein
    Dokument, das seine Regel selbst beschreibt, matcht das Suchmuster den Satz „keine mit
    Status: OFFEN" oder das Kleingeschriebene im Fließtext — der Task wird rot, obwohl die
    Arbeit stimmt. Muster an den Zeilenanfang binden (`^[[:space:]]*Status: OFFEN`),
    Flags nutzen (`test("dispatcher"; "i")` in jq) oder die Prüfung auf Code-Zeilen filtern
    (`line for line in src.splitlines() if not line.lstrip().startswith("#")`). Gilt auch für
    Source-Checks gegen Docstrings: Kommentare/Prosa, die das entfernte Muster nur erklären,
    müssen ausgenommen werden.
16. **Eine unbeantwortete Entscheidungsfrage blockiert die Ausführung nicht.** Läuft ein
    `clarify` in einen Timeout (oder antwortet der User nicht), nicht warten und nicht raten:
    den Teil der Arbeit erledigen, der unter **allen** Optionen identisch ist, und die
    Entscheidung ausdrücklich offen halten (im Plan-Task benannt, im Abschlussbericht
    genannt). Bei einer Weggabelung wie „Feature X behalten oder durch Config ersetzen“
    ist alles andere am Task unabhängig — Rückfrage später, Fortschritt jetzt.
12. **`plan_id` bleibt ASCII, und das `goal` enthält keinen Pfad.** Ein `goal` mit `+`, `&`,
    `/` oder Umlauten zerhackt die abgeleitete Plan-ID. Mit einem absoluten Pfad im Goal
    („Bug-Hunt auf /home/jo/projekt") bricht `plan_create` sogar sofort ab:
    `FileNotFoundError: …/plans/<id>/home/jo/.<id>.tmp` — die ID wird zum relativen Pfad, der
    Tempfile-Write scheitert, es entsteht kein Plan und keine Fehlermeldung, die auf die
    Ursache zeigt. Projektpfade gehören in `repo`; das `goal` beschreibt nur das Vorhaben.
    ID vorab selbst festlegen (Buchstaben, Ziffern, Bindestrich), Sonderzeichen im `goal`
    vermeiden — der Retry ohne Pfad geht durch.
    **Die Tool-Ausgabe kürzt die ID zusätzlich mit `…`** (`2026-11-18-plan_follow:-parallele…`).
    Eine solche Anzeige als `plan_select`-Argument schlägt mit „Plan not found" fehl.
    **Auch die selbst aus dem Goal gebaute ID trifft nicht.** Der Slug wird normalisiert und
    gekürzt (`2026-11-22-bug-hunt-runde-4-abarbeiten:-alle-22-bef`); wer
    `plan_select('2026-11-22-bug-hunt-runde-4-abarbeiten')` rät, bekommt „not found", obwohl
    der Plan existiert. Vollständige ID immer aus `plan_list()` kopieren (Tool-Ausgabe, nicht
    `ls | grep`), und dort `is_active`/`current_task` gegenprüfen: in einer geteilten
    Installation ist der aktive Plan oft ein FREMDER, und `plan_status()` zeigt dann dessen
    Tasks statt der eigenen.
13. **Bei Template-Plänen zuerst `p0` abschließen.** `plan_create` mit `template` stellt
    einen Peer-Review-Task `p0` voran; der ist der aktuelle Task. Ein `plan_complete` auf
    den ersten eigenen Task scheitert mit `Task 'X' is not the current task. Aktuell: p0`.
    Reihenfolge: `plan_complete('p0', skip_review=true)` (der automatische Review lief schon
    beim Anlegen) → dann der erste eigene Task. Wer keinen p0 braucht: `p0_review=false`
    oder eigene `tasks`-Liste übergeben.
14. **Verify prüft ein Artefakt, das beim Abschließen schon existieren muss.**
    `verify: test -s <reportdatei>` schlägt fehl, wenn der Report erst nach dem
    `plan_complete` geschrieben wird — und das kostet eine Runde. Artefakt zuerst schreiben,
    dann abschließen. Wer den Verify an eine Datei bindet, die ein *späterer* Task erzeugt,
    baut die Prüfung falsch herum.
    **Der Pfad im verify muss die Datei sein, die der Task wirklich schreibt — inklusive
    Repo.** Wird der Verify beim Planen auf einen Wunschnamen gesetzt und die Arbeit landet
    woanders (`<anderes-plugin>/tests/test_x.py` statt `<ziel-plugin>/tests/test_x.py`),
    meldet `auto_verify` nur `exit_code: 5` mit `no tests ran` — kein Hinweis auf den
    falschen Pfad. Nach dem Umsetzen mit `plan_update(task_id, {"verify": …, "files": […]})`
    auf den echten Ort nachziehen, sonst arbeitest du gegen eine Prüfung, die nie etwas
    prüfen kann. Exit 5 heißt immer „kein Test gesammelt“: entweder falscher Pfad oder
    `-k`-Filter ohne Treffer — beides ein Plan-Fehler, kein Testfehler.
    **Ein verify, der ein Repo-Skript aufruft, braucht einen Existenzbeleg.**
    `scripts/version_check.py && …` ist syntaktisch korrekt, wird vom Peer-Review
    durchgewinkt und faellt erst beim Abschluss auf (`can't open file … [Errno 2]`) —
    eine ganze Runde fuer einen Tippfehler im Skriptnamen. Vor dem Anlegen `test -f
    <skript>` laufen lassen; Skriptnamen wandern zwischen Projekten, ein Name, der im
    Nachbarprojekt existiert, ist kein Beleg fuer dieses.
17. **Einen erledigten Task sofort abschließen, nicht „später mitsammeln“.** Wer nach
    erledigter Arbeit direkt den nächsten Task beginnt, bekommt beim nächsten
    `plan_complete` die Meldung `Task 'X' is not the current task. Aktuell: <vorheriger>`
    und muss die Reihenfolge erst wieder sortieren. Reihenfolge: Arbeit → verify im
    Terminal → `plan_complete` → nächster Task.
    **Ein grünes Gate-Skript ist kein `plan_complete`.** Wird der Verify als eigenes
    Skript (`scout_hunt_check.py --phase t5`) von Hand aufgerufen, ist das nur die
    Messung: `OK: … exit=0` im Terminal ändert keinen Task-Status. Der Abschluss
    gehört unmittelbar danach, bevor der nächste Task auch nur begonnen wird — sonst
    arbeitet man unbemerkt am falschen aktuellen Task und der spätere Abschluss
    scheitert mit `Aktuell: t5`.
    Dasselbe gilt fürs **Vorgreifen**: einen späteren Task vorab zu erledigen (weil die
    Änderung gerade im offenen Editor liegt) ist in Ordnung, sein `plan_complete` nicht —
    erst alle früheren abschließen.
    **Parallele Tracks: der zuerst fertige muss der früheste offene Task sein.** Laufen mehrere
    Analysen gleichzeitig (`delegate_task` mit drei Children) und du arbeitest selbst am vierten
    Track, blockiert dessen Abschluss, bis die drei früheren durch sind — bei 20 Minuten
    Subagenten-Laufzeit heißt das warten, obwohl die Arbeit längst fertig ist
    (`Task 't4' is not the current task. Aktuell: t2`). Zwei Auswege: die eigene Arbeit als Task
    NACH die delegierten legen, oder alle parallelen Analysen in EINEN Task „Sammeln" bündeln und
    erst dessen Ergebnis in per-Fix-Tasks zerlegen. Die Task-Nummerierung ist eine Wettprognose
    auf die Fertigstellungsreihenfolge — bei ungleicher Laufzeit ist sie fast immer falsch. Schlägt es fehl, den vorgezogenen Task **nicht** als
    erledigt melden und den Status nicht raten: die Arbeit ist da, der Haken kommt später.
    Ein vorgezogener Task, der im Bericht als „fertig“ auftaucht, während der Plan ihn
    pending zeigt, ist ein Widerspruch, den die nächste Runde ausbaden muss.
18. **Programmatische Batch-Edits am Ziel prüfen, nicht am Skript.** Wenn mehrere
    Ersetzungen in einer Zelle gesammelt werden (Liste bauen, dann in einer Schleife
    `str.replace`, dann einmal schreiben), ist der stille Totalverlust der Normalfall: ein
    Tippfehler im Anker, eine Liste, die nie angewendet wird, und die Datei bleibt
    unverändert — während die Zelle „erfolgreich“ meldet. Nach jedem Batch die neuen Symbole
    im Ziel nachzählen (`grep -c 'def neue_funktion' <datei>` bzw. `assert name in inhalt`
    **vor** dem Schreiben) und bei mehreren Ankern `s.count(alt) == 1` je Ersetzung
    erzwingen. Ein „gepatcht“ ohne Gegenprobe ist keine Änderung.
19. **Hängt der Nutzen eines Features von einer Annahme über die Daten ab, ist der erste Task
    eine Messung mit Abbruchkriterium.** Bevor Schema, Migration oder Algorithmus gebaut
    werden: ein Task „Inventur/Messung“, der eine Zahl oder eine Datei liefert, plus die
    explizite Ansage im Plan, was gilt, wenn die Zahl die Annahme **nicht** stützt („dann
    wird der Umfang auf X verkleinert“). Beispiel aus der Praxis: ein
    Supersession-Feature für „widersprüchliche Fakten“ — die Inventur zeigte null echte
    Widersprüche (verschiedene Komponenten nennen verschiedene Ports, alle wahr) und
    verkleinerte den Plan auf den belegbaren Teil, statt Wissen zu löschen. Ohne diesen Task
    hätte der Plan ein Problem gelöst, das es nicht gibt, und dabei korrekte Daten
    überschrieben. Die Messung selbst gehört als Skript ins Repo, nicht als Einmal-Zelle:
    sie wird bei der nächsten Datenänderung wieder gebraucht.
