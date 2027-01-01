# Review-Workflow

<!-- Ausgelagert aus skills/SKILL.md (0.6.13). Lazy: skill_view(name="plan-follow", file_path="references/review-workflow.md") -->


1. Task mit `review_profile` anlegen
2. Task bearbeiten
3. `plan_review(task_id)` → Checks anzeigen
4. `delegate_task` mit `build_review_prompt()` → Reviewer prüft
5. `plan_review_save_result(task_id, status=…, summary=…, issues=…)` persistieren.
   Das Tool liegt **deferred** (nicht eager wie `plan_create`/`plan_complete`):
   `tool_call({"calls": [{"name": "plan_review_save_result", "arguments": {…}}]})`.
   Ohne diesen Schritt blockiert `plan_complete` mit `Review verweigert` /
   `review_state: in_review` — und die Meldung nennt nicht, dass der Save fehlt.
   Liefert der Reviewer `passed=false`, erst die Issues beheben und die Suite laufen
   lassen, DANN mit `status="passed"` speichern (Summary nennt, was behoben wurde und
   welche Grenzen offen bleiben). `skip_review` ist keine Abkürzung dafür.
   **`status: "passed"` allein oeffnet das Gate nicht — die Issues zaehlen mit.** Ein
   gespeicherter Eintrag mit `severity: "error"` haelt `plan_complete` weiter zu
   (`Review verweigert`, `review_state: failed`), auch wenn `status` „passed" ist und
   der Fix laengst im Code steht. Nach der Nacharbeit den Review **neu** speichern und
   die behobenen Errors als `suggestion` fuehren (oder aus `issues` nehmen und die
   Nacharbeit in die `summary` schreiben) — sonst dokumentiert der Plan eine Ablehnung,
   die er selbst schon behoben hat. `status` und die schwerste Issue-Severity sind zwei
   getrennte Gates; nur beide gruen lassen den Task durch.
6. `plan_complete(task_id)` → Review-Gate gibt frei
7. Bei Fail: Issues fixen → erneut reviewen
8. **Ein fehlgeschlagener `auto_verify` verwirft das gespeicherte Review**
   (`review_invalidated` mit `reason: verify_failed` seit 0.8.8), auch wenn der Fehler
   im Verify-Befehl lag und nicht im Code. Nach dem Korrigieren des Verify (`plan_update`
   mit dem neuen `verify`) muss das Review **erneut** per `plan_review_save_result`
   gesetzt werden — sonst blockiert `plan_complete` mit `Review verweigert`, obwohl der
   Code unverändert richtig ist. Die `summary` nennt dann, warum neu gespeichert wurde
   (Verify gekürzt, Suite extern belegt). Ein neues `passed` loescht `review_invalidated`
   und `review_waived`. `skip_review=true` auf einem review-pflichtigen Task ohne
   bestandenen Review schreibt `review_waived={at, session, reason}` an den Task —
   `skip_review_reason` **ist Pflicht** (seit 0.8.33): `skip_review=true` ohne Begruendung
   wird abgelehnt; am Plan-Ende verlangt `plan_complete` zusaetzlich `final_review`
   (Ergebnis des Gesamt-Diff-Reviews), wenn Tasks waived oder invalidiert sind
   (`plan_status` → `review: waived`).

**Zwei Gates scheitern an der Umgebung, nicht am Code — beide haben einen legalen Ausweg,
der den Review trotzdem stattfinden lässt:**

- **`review_files_missing`** („keine der Task-Dateien hat lesbaren Inhalt"): `task.files`
  werden gegen das **cwd der Session** aufgelöst, nicht gegen `repo:` am Plan. Ein Task mit
  `files: ["plan_hooks.py"]` in einem Plan über `~/.hermes/plugins/plan_follow` findet
  nichts, obwohl die Datei existiert. Fix: `plan_update(task_id, {"files": [absolute
  Pfade]})` — danach prüft der Reviewer wirklich den Quelltext.
  **`~` gilt dabei nicht als absolut:** das Tool expandiert die Tilde nicht, ein Pfad wie
  `~/.hermes/plugins/x/__init__.py` landet wörtlich und findet nichts (wieder
  `review_files_missing`). Immer `/home/<user>/…` schreiben — der Fehler sieht wie ein
  fehlendes File aus, ist aber ein Auflösungsproblem.
- **`coverage_failed` mit „pytest-cov nicht installiert"**: `plan_auto_review` misst mit dem
  *System*-Python, nicht mit dem Projekt-venv. Hat der Pre-Commit-Hook dieselbe Schwelle
  eben erst bestanden (`TOTAL … 90.57%`), ist die Messung vorhanden — nur am falschen
  Interpreter. Dann `plan_review(task_id, profile=…)` statt `plan_auto_review` nehmen, den
  Reviewer per `delegate_task` selbst starten und mit `plan_review_save_result` setzen —
  **oder die Coverage direkt im Projekt-Interpreter messen**
  (`/usr/bin/python3 -m pytest -q --cov=. --cov-report=term`) und das belegte Ergebnis mit
  `plan_review_save_result(task_id, status='passed', summary='<Quote, Statement-Zahl, was
  gedeckt ist>`) setzen. Ein delegierter Reviewer ist dafür nicht nötig; die Zahl zählt,
  nicht den Umweg. `skip_review=true` ist **keine** Lösung: es ersetzt den Review, statt ihn
  zu verlegen.
- **`skip_review=true` ist für Tasks OHNE Prüfgegenstand der richtige Weg.** Reine Analyse-,
  Mess- und Doku-Tasks (kein Diff, nichts zu lesen) haben keinen Review — das Gate blockiert
  sie trotzdem mit `Review not passed` / `review_state: in_review`, weil der Task aus einem
  Code-Template mit `review_profile: unit-test` stammt. Dann `plan_complete(task_id,
  skip_review=true)`; der Absatz oben betrifft Code-Tasks, deren Review an der UMGEBUNG
  scheitert. Vorher `plan_status()` ansehen, welches Profil der Task wirklich trägt — es ist
  das Template-Profil, nicht das eigene.
- **Der Gate-Grund steht im Ergebnis, nicht im Task.** Die Meldung nennt nur „Review not
  passed"; ob Dateien fehlen, Coverage fehlt oder schlicht kein Review lief, sagt
  `plan_review(task_id)` bzw. `plan_status()` → `review_result`. Ohne diesen Blick wird
  `skip_review` zum Reflex und überspringt auch die Code-Tasks, die ihn brauchen.

**Ein Review-Prompt an einen Subagenten braucht Befehle, nicht Behauptungen.** Nenne Repo,
Commit, den erwarteten Teststand (Befehl plus erwartete Testzahl aus dem letzten echten
Lauf — nicht raten) und was er **nicht** tun darf: nichts ändern, nicht committen, nicht
stashen, keine Doku- oder Skill-Dateien anfassen. Ohne diese Verbote probiert der Reviewer
`git stash` aus oder schreibt eigene Notizen in eine Datei des Repos — dann prüfst du einen
anderen Stand als den, der ins Release geht.

**Nach jedem Review-Lauf `git status --porcelain` gegen den Commit prüfen, bevor getaggt
oder gepusht wird.** Ein sauberer Arbeitsbaum ist Teil des Ergebnisses: hat der Reviewer
geschrieben, die Änderung entweder bewusst als eigenen Commit übernehmen oder verwerfen —
nie unbemerkt in einen Release-Tag laufen lassen.
