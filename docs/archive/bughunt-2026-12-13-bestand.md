# Bug-Hunt Runde 16 — Bestand (2026-12-13)

## Stand
- Repo: /home/jo/dev/plugins/plan_follow, HEAD 872879a (0.5.60), Arbeitsbaum sauber
- Baseline-Suite: `2042 passed, 7 skipped` (rc=0, 53,8 s, `env -u PYTHONPATH hermes-agent/venv/bin/python -m pytest tests -q --no-cov`)
- Vorrunde 15: 30 Findings, **0 offen** (Session 722f9d7a-adb, alle mit Fixwelle/Commit/Testzahl belegt)

## Diff seit 0.5.54 (7df0a89..HEAD): 43 Dateien, +3720/−213
Grob nach Fläche:
- tools/task.py +272, tools/base.py +176, tools/session_register.py +164 (neu), tools/auto.py +107,
  coord_state.py +101, plan_decompose.py +71, plan_sync.py +72, mcp_server.py +65, plan_todo.py +60,
  dashboard/plugin_api.py +56, plan_hooks.py +55, plan_review.py +52, tools/review.py +52,
  tools/git.py +48, tools/status.py +34, tools/plan_mgmt.py +21, plan_roadmap.py +18, tools/state.py +13
- Neue Tests: test_r15_welle1..5 (1754 Zeilen) + test_r16_session_register (184 Zeilen)

## Fokus dieser Runde
1. **0.5.60 Session-Register** (frisch, nur 184 Testzeilen): tools/session_register.py + Recovery-Reihenfolge in tools/base.py
2. **Runde-15-Fixwellen**: Diff-first, weil dort am meisten neuer Code ohne Zweitblick liegt
   (task.py, base.py, auto.py, coord_state.py, hooks)
3. **Nebenflächen der Fixwellen**: gibt es einen zweiten Schreibpfad, der einen gefixten Pfad umgeht?

## Scan-Befund (bughunt preset python-backend, scan_status=partial)
3745 auto-Treffer, davon 3683 aus tests/ (Fixture-Regel). Manuell zu prüfen:
- S022 Path Traversal __init__.py:198 (`Path(_os.environ...)`) — Env-Pfad, wahrscheinlich gewollt
- S023 Command Injection tools/auto.py:169 (`subprocess.run`, shell=True?) — muss gelesen werden
- S024 Weak Crypto tools/review.py:37 (hashlib.sha1) — Review-Signatur, Kollisionsrisiko
- C009 31× `except ...: pass` in Production-Code
- C022 7 Merge-Konflikt-Marker → `search_files` findet 0 echte Marker, vermutlich Teststrings (Fehlalarm)
- C007 print() in _fmt.py = Rich-Console (Fehlalarm)
- C021 Duplicate-Code: Timeout, übersprungen

## Arbeitsregeln für die Lanes
- Nur lesen. Keine Änderung im Repo, kein Commit, kein Stash.
- Repro in /home/jo/.hermes/cache/scratch/r16-planfollow/<lane>/
- Env: `env -u PYTHONPATH PYTHONPATH=/home/jo/dev/plugins PLAN_FOLLOW_PLANS_DIR=<scratch>/plans PLAN_FOLLOW_MEMORY_SYNC=0`
- Interpreter: /home/jo/.hermes/hermes-agent/venv/bin/python
- Jeder Kandidat braucht Beleg: Datei:Zeile + Repro-Ausgabe oder Codezitat
