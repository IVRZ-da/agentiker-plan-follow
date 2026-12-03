# Bug-Hunt Runde 13 — plan_follow (Abschluss-Report)

- **Session:** `28d76c8a-44f` (closed)
- **Projekt:** `/home/jo/.hermes/plugins/plan_follow`
- **Scope:** comprehensive (alle Module, 39 Tools, 14,3 kLOC)
- **Laufzeit:** 2026-12-02, Baseline 1805 Tests / 4 skipped, Coverage 96,0 %
- **Ergebnis:** 32 Findings — 3×P1, 17×P2, 10×P3, 2×INFO
- **Stand:** 31 gefixt, 1 widerlegt, 0 offen

## Summary

Alle Befunde wurden vor dem Fix im Frischprozess reproduziert; Subagenten-Befunde
galten nur nach eigener Gegenprobe. R13-32 (PlanConflictError zwischen Sessions) ist
widerlegt: `STATE.active_plan_sig` liegt über `scope_key()` im Session-ContextVar, der
Subagenten-Repro lief ohne Session-Kontext.

Alle Fixes sind in **0.5.49**, Commit `5108c7a`, Tag `v0.5.49` (git.agentiker.de).
57 Regressionstests in `tests/test_bughunt_r13_welle1..5.py`, Gesamt 1862 Tests grün,
Coverage 95,98 % (Hook-Gate 90,55 %), Pre-Commit 13/13.

- Repro-Pfade und Root-Cause je Befund: `references/bughunt-2026-12-02.md`
- Fix-Details je Befund: `CHANGELOG.md` unter `[0.5.49]`
- Repro-Skripte: `/home/jo/.hermes/cache/scratch/repro_*.py`

## P1 (3)

| ID | Titel | Fundort | Status |
|---|---|---|---|
| R13-01 | Path-Traversal via Template-Name (save/delete) | `plan_templates.py:443` | fixed |
| R13-02 | coord_state: Sessions/Notifications ohne `_state_lock` (Lost Updates) | `coord_state.py:167` | fixed |
| R13-20 | plan_id ungeprüft als Pfadanteil (Löschen außerhalb PLANS_DIR + Crash) | `tools/base.py:386` | fixed |

## P2 (17)

| ID | Titel | Fundort | Status |
|---|---|---|---|
| R13-03 | save_user_template: YAML per f-String zerstört Templates | `plan_templates.py:426` | fixed |
| R13-04 | collapse_task ohne expand markiert Compound als completed | `plan_decompose.py:128` | fixed |
| R13-05 | collapse_task hinterlässt dangling depends_on (Plan hängt) | `plan_decompose.py:143` | fixed |
| R13-06 | expand_task: KeyError `subtasks_expanded` (create_plan verwarf subtasks) | `plan_decompose.py:65` | fixed |
| R13-07 | run_peer_review: `verify=None` bricht Auto-Review ab (Gate fällt aus) | `plan_peer_review.py:338` | fixed |
| R13-08 | apply_findings: Fixes überschreiben sich (Phantom-Dep bleibt) | `plan_peer_review.py:553` | fixed |
| R13-09 | import_from_markdown verliert blocked-Tasks und files/verify | `plan_sync.py:243` | fixed |
| R13-10 | measure_coverage: TOTAL-Regex matcht nie (Fallback blind) | `plan_coverage.py:208` | fixed |
| R13-11 | measure_coverage: `os.chdir` ist prozessweit (parallele Sessions) | `plan_coverage.py:236` | fixed |
| R13-12 | plan_suggest liefert Tasks, die das eigene Peer-Review blockt | `plan_suggest.py:173` | fixed |
| R13-13 | simulate_plan: ValueError bei Phantom-Dependency | `plan_suggest.py:328` | fixed |
| R13-21 | auto_commit ignoriert git-add-Fehler und committet fremdgestagte Dateien | `tools/auto.py:274` | fixed |
| R13-22 | abort_plan auf aktuellem Task lässt Plan unfortsetzbar zurück | `tools/task.py:365` | fixed |
| R13-23 | auto_push pusht für Repo 2..n den Branch von Repo 1 | `tools/auto.py:408` | fixed |
| R13-24 | auto_verify_task: UnicodeDecodeError entkommt aus dem Tool | `tools/auto.py:198` | fixed |
| R13-27 | coord-Snapshot-Cache ist session-blind (fremde Session/Nachrichten) | `plan_hooks.py:541` | fixed |
| R13-28 | Banner-Frequenz nur auf task_id geschlüsselt (kein Startbanner) | `plan_hooks.py:1132` | fixed |

## P3 (10)

| ID | Titel | Fundort | Status |
|---|---|---|---|
| R13-14 | plan_core.`__setattr__` ist toter Code (Modul-Proxy wirkt nicht) | `plan_core.py:203` | fixed |
| R13-15 | expand_template: p0_review-String + p0-Abhängigkeit bei skip_refactor | `plan_templates.py:547` | fixed |
| R13-16 | plan_validate: `code-intel` fehlt in valid_profiles | `tools/validation.py:49` | fixed |
| R13-17 | sync_to_github: AttributeError bei leerem gh-stdout | `plan_sync.py:88` | fixed |
| R13-18 | time_track: ValueError bei kaputtem Startwert + nicht-atomares Schreiben | `plan_suggest.py:264` | fixed |
| R13-25 | Worktree-Repos werden still übersprungen (`.git` muss Verzeichnis sein) | `tools/auto.py:269` | fixed |
| R13-26 | plan_pr_create: PR für Repo 2..n mit Head-Branch von Repo 1 | `tools/git.py:351` | fixed |
| R13-29 | _build_task_header ungeschützt: `files=null` killt den ganzen Banner | `plan_hooks.py:1153` | fixed |
| R13-30 | tts_queue._read_unlocked: ValueError bei falschem Typ | `tools/tts_queue.py:132` | fixed |
| R13-32 | REFUTED: falscher PlanConflictError zwischen Sessions | `tools/state.py:81` | false_positive |

## INFO (2)

| ID | Titel | Fundort | Status |
|---|---|---|---|
| R13-19 | tote blocked-Zählung + aborted fällt in plan_todo auf pending | `tools/status.py:27` | fixed |
| R13-31 | Banner-Padding mit `len()` statt Zellbreite (Rahmen schief bei Emoji) | `plan_hooks.py:348` | fixed |

## Nacharbeiten (nicht Teil der Findings)

0. **Nachtrag R13-33 (beim Aufräumen gefunden, in 0.5.50 gefixt):**
   `plan_coord_cleanup(dry_run=true)` meldete 32 freigebbare Locks, der echte Lauf
   entfernte 0 — dry_run zählte nur nach Alter, der Cleanup verlangt zusätzlich eine
   tote Besitzer-Session und löscht vorher die stale Sessions. Beide nutzen jetzt
   `_stale_session_ids()` / `_stale_lock_paths()` gemeinsam.
1. ~~GitHub-Mirror `github/main` steht auf 0.5.46~~ — nachgezogen (0.5.49/0.5.50, Tag gepusht).
2. ~~Per-Modul-Coverage unter 90 %~~ — in 0.5.50 behoben, keine Produktionsdatei mehr
   unter 90 % (TOTAL 96,91 %); Details im CHANGELOG.
3. Laufender Gateway hält die alten Module im Cache — nach dem Neustart greift 0.5.50.
