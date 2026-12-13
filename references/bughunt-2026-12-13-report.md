# Bug-Hunt Runde 16 — Report (2026-12-13)

## ABSCHLUSS — alle 33 Befunde gefixt (0.5.61 – 0.5.64)

| Welle | Version | Commit | Umfang |
|---|---|---|---|
| 1 | 0.5.61 | 8e91d8b | P1: Truthiness-Gate (B1), files-String + Pathspec-Injection (B2/B9) + 3 weitere Truthiness-Stellen |
| 2 | 0.5.62 | 2fddf56 | drift_detected, plan_git_status, pipefail, stalled-Reset, create_plan-Register, Register-Besitz |
| 3 | 0.5.63 | ec24fc2 | paralleles Task-Modell (B3, B4, B5, B7) — per Mutantenprobe abgesichert |
| 4 | 0.5.64 | caf0e90 | alle 20 P3 (Register-Härtung, Task/Auto, Hooks/Coord, Dashboard/MCP) |

Endstand: 2093 Tests grün, 7 skipped, Coverage 92,1 %. Jede Welle live deployt
(0.5.64, 39 Tools), getaggt, auf GitHub gespiegelt und als Release veröffentlicht.

**Muster der Runde:** Fast jeder Fix lag schon einmal vor — aber nur in EINEM von
mehreren Schreibpfaden (`plan_complete` vs `plan_update`, `update_task` vs `create_plan`,
`plan_git_push` vs `plan_git_status`, Disk-Scan/fts5 vs Register, Gruppen vs linear).
Die Lehre steht im Skill: Fixes an der Klasse ansetzen und alle Aufrufer suchen, nicht am
gemeldeten Aufruf.

## Ergebnis (Erststand)

Projekt: /home/jo/dev/plugins/plan_follow · HEAD 872879a · VERSION 0.5.60
Hunt-Session: fa007036-186 · Baseline: 2042 passed, 7 skipped (vor der Runde)
Diff-Basis: 0.5.54..HEAD (43 Dateien, +3720/−213) + Session-Register 0.5.60

## Ergebnis
33 Findings offen — **P1: 2, P2: 11, P3: 20**. Beide P1 selbst im Frischprozess verifiziert
(Skript `.hermes/cache/scratch/r16-planfollow/verify_p1`), P2-Stichproben im Code gegengelesen,
alle übrigen mit lauffähigem Repro (lane-a/b/c im Scratch).

## P1 — sofort
1. **R16-B1 task.py:1174** — `skip_review="false"` (String) ist truthy und öffnet das Review-Gate;
   `auto_verify`/`auto_commit` gleich. Gemessen: ohne Flag "⛔ Review verweigert", mit
   `skip_review="false"` "✅ completed". Die Klasse ist in R15-B13 für `p0_review` bereits mit
   `_as_bool` gefixt (task.py:944) — hier fehlt derselbe Fix.
   Fix: `_as_bool()` für alle vier Boolean-Flags; Test: `skip_review="false"` muss blocken.
2. **R16-B2 task.py:137** — `create_plan` speichert `files` verbatim. `files="src/a.py"` bleibt
   String, `for f in files` läuft über Zeichen, das "." staged den ganzen Worktree:
   gemessen committet `auto_commit` eine `.env` mit (c85a4e3). `update_task` hat den Fix
   (`_as_str_list`, :575), `create_plan`/`normalize_tasks` nicht.
   Fix: `_as_str_list` in create_plan/normalize_tasks (auch subtasks) + Defensive in
   `_commit_in_repo`; Pathspec-Magic (`*`, `:`) abweisen (deckt auch R16-B9).

## P2 — Gate-/Commit-Integrität zuerst
- R16-B9 auto.py:344 Pathspec-Injection (`files=["*"]` committet den Worktree)
- R16-B8 auto.py:225 `bash -c` ohne `pipefail` → jede Pipeline-Verify ist immer grün
- R16-C1 _fmt.py:190 `drift_detected` rendert grün (plan_verify meldet Success trotz Drift)
- R16-C2 tools/git.py:227 `plan_git_status` hardcodiert `status=ok` (Repos mit fatal = Success)
- R16-B6 task.py:564 `plan["status"]="stalled"` wird nie zurückgesetzt → letzte Task meldet
  Fehlschlag, Auto-Commit/Drift/TTS fallen still aus
- R16-A2 task.py:213 `create_plan` schreibt kein Register (häufigster Pfad fehlt in 0.5.60)
- R16-A1 base.py:955 Register-Adoption ohne Besitzprüfung (einziger Recovery-Zweig ohne Owner)

## P2 — Task-Zyklus (paralleles Modell)
- R16-B3 task.py:455 kein in_progress in einer Gruppe → current_task None bei offener Arbeit
- R16-B4 task.py:496 Gruppen-Aktivierung überschreibt aborted/completed auf in_progress
- R16-B5 task.py:546 open_tasks zählt Compound-Container, `blocked` fehlt
- R16-B7 task.py:290 `plan_update(status=aborted)` erzeugt den R13-22-Deadlock erneut

## P3 — 20 Stück nach Risiko
Session-Register: A3 (Thread ohne ContextVar), A4 (fester tmp-Name, ~40 % verlorene Writes),
A5 (forget_plan ohne Aufrufer), A6 (0664 + kein fsync).
Task/Auto: B10 (auto_retry-TypeError), B11 (plan_todo still), B12 (g10-Sortierung),
B13 (echo-verify), B14 (PlanConflictError am Rand).
Hooks/Coord/MCP/Dashboard: C3 (Write pro Modell-Call, 2,7 ms), C4 (Notifications nie gepruned),
C5 (TTS-Dedupe prozessweit), C6 (Review-Zustand `stale` fehlt im Banner), C7 (Lock-since),
C8 (Prefix-Fallback 200), C9 (Pfad-Leak), C10 (JSON-RPC id 0), C11 (stdio Parse-Fehler still),
C12 (Quarantäne sekundengenau), C13 (sha1-64-bit fail-open).

## Fix-Roadmap
1. **Welle 1 (P1 + Pathspec):** B1, B2, B9 — Hot-Path-Schemas, `_as_bool`/`_as_str_list` zentral;
   Tests: String-Booleans blocken, `files`-String wird Liste, `.env` bleibt außen vor.
2. **Welle 2 (Gate-Rendite + Commit):** B8, C1, C2, B6, A2, A1 — je ein Regressionstest.
3. **Welle 3 (paralleler Zyklus):** B3, B4, B5, B7 — gemeinsame Advance-Funktion,
   Status-Filter, blockierte Tasks in der offenen Menge.
4. **Welle 4 (P3):** Session-Register-Härtung (A3-A6), dann C3/C6 (sichtbarer Nutzen),
   Rest nach Aufwand. C13 mit FIPS-Fix mitnehmen (billig).
5. Nach jeder Welle: `env -u PYTHONPATH … pytest tests -q --no-cov`, Coverage ≥90 %,
   VERSION/CHANGELOG, Release-Gate.

## Verworfen
Scan-Fehlalarme (S022 HERMES_HOME, C007 Rich-Console, C022 Konfliktmarker, TODOs in Tests);
`_clear_plans_index` respektiert fremde Anker; `code-intel`-Profil konsistent.
