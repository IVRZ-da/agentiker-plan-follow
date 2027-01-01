# Bug-Hunt Runde 19 — Report (2026-12-31, plan_follow)

Projekt: /home/jo/dev/plugins/plan_follow · HEAD cde1be4 · VERSION 0.8.26
Hunt-Session: 6ee51d98-9cb (27 Findings offen) · Baseline: Suite gruen (rc=0, 0.8.26)
Diff-Basis: v0.8.22..HEAD (0.8.23–0.8.26, 40 Dateien, 4912+/425−; Quellcode +1839 in
`__init__.py`, `policy.py`, `plan_hooks.py`, `plan_stage/state.py`, `plan_stage/tool.py`,
`dashboard/plugin_api.py`, `scripts/adoption_report.py`, `tools/descriptions.py`) + Peripherie
Methodik: drei Lanes (A policy.py/Edit-Guard, B Dashboard/Prompt/Adoption, C Hooks/Stage-Sync/
R18-Regression) + eigene Probes (Parent); jeder P1/P2 im Frischprozess reproduziert.
Probes: `~/.hermes/cache/scratch/r19-planfollow/probes-{a,b,c,parent}/`
Lane-Reports: `~/.hermes/cache/scratch/r19-planfollow/lane-{a,b,c}.md`

## Ergebnis

27 Findings — **P1: 1, P2: 9, P3: 17**. Alle reproduziert (kein Spekulatives).
R18 bleibt übernommen; die R18-Spotchecks (B1/B2, `_stage_detail`, Fehler-JSON) sind gruen.
Schwerpunkt der Runde ist der neue `policy.py`-Edit-Guard (0.8.23/0.8.24): er greift in der
Praxis zu oft nicht (Quotes, Flat-Mode-code_*-Tools, V4A-Patch, completed-Plan), und der neue
Stage-Sync (0.8.26) oeffnet zwei Gate-Integritaetsluecken.

## P1 — sofort

1. **R19-C2 plan_stage/state.py:634-637** — `apply_update(by="sync")` wirft bei geaendertem
   `task.verify` nur `gates["verify"]` weg; spaetere Gates (`review`/`release`) bleiben auf
   `pass` und `stale=False`. `stage(op=advance)` prueft nur `gates[state.stage]` → Task
   springt auf `done`, obwohl das neue verify nie lief und kein verify-Gate existiert.
   Repro: `probes-c/probe-sync-downstream` (gates `[review, verify]`, stage=review →
   `plan_update` → gates `[review]` → advance ok, status=done).
   Fix: beim Verwerfen von verify alle Gates ab Stufe verify entfernen (analog `_op_back`)
   und/oder advance verlangt `gates["verify"].status == "pass"` fuer Stufen > verify.

## P2 — Integritaet

- **R19-A1 policy.py:358** — Terminal-Edit-Guard strippt `_QUOTED_RE` vor der Pruefung:
  `echo hi > "src/x.py"`, `cp /tmp/x "/pfad/x.py"`, `cat > "x" <<EOF`, `bash -c '… > x'`,
  `python3 -c "open(...)"` → PASSTHROUGH (unquoted blockt).
  Repro: `probes-parent/probe_guard_quotes`, `probes-a/probe01`.
- **R19-A3 policy.py:283 (+311-319, 540-542)** — `_EDIT_TOOLS` kennt nur `code_edit`; die
  Default-Toolflaeche ist aber Flat-Mode (`code_replace_body`, `code_rename`, `code_refactor`,
  `code_batch_refactor`, `code_move`, `code_safe_delete`, `code_insert_before/after`,
  `code_migration`, `code_format`) → alle umgehen den Guard (auch `dry_run=False`).
  Repro: `probes-parent/probe_guard_bypass`, `probes-a/probe03`.
- **R19-A4 policy.py:246 (+tools/base.py:1117)** — `_active_plan_exists()` prueft nur
  `plan_id`; der STATE-Cache (`_get_active_plan(recover=False)`) liefert auch
  `status=completed/current_task=None`. Nach `plan_complete` bleibt der Edit-Guard im laufenden
  Prozess fuer alle Folge-Edits aus (Frischprozess blockt wieder).
  Repro: `probes-a/probe05-completed-plan`.
- **R19-A5 policy.py:260/320/464** — `patch(mode="patch")` (V4A, `patch`-Text, kein `path`)
  ist fuer alle drei Guards blind: (a) mit aktivem Plan schreibt ein V4A-Patch
  `state.json` direkt, (b) V4A-Patch nach `/tmp` wird ohne Plan faelschlich blockiert
  (`patch('<pfad>')`), (c) Markdown-Plan-Guard greift nicht.
  Repro: `probes-a/probe04-v4a-patch`, `probe14-stage-v4a-patch`.
- **R19-A7 policy.py:195-205** — `_terminal_is_plan_read` prueft nur Substring (Pfad + `.json`
  + Lese-Wort) auf dem Roh-String: `git commit -m "fix: grep ~/.hermes/plans/plans_index.json"`
  wird durch `plan_list` ersetzt, der Commit laeuft still nicht.
  Repro: `probes-a/probe07-planread-false-positive`.
- **R19-B1 dashboard/app.js:201 (+plugin_api.py:694-711)** — PlanDetail haengt
  `?scope=archived` an, wenn der Listenfilter „Archiviert“ aktiv ist; Overview-Panels listen
  aktive Plaene unabhaengig vom Filter → Klick = 404 (`Plan not found`).
  Repro: `probes-b/p1_scope_archived_detail`.
- **R19-C1 plan_stage/state.py:638-640** — `apply_update(by="sync")` setzt `stale=False`,
  `stale_reason=None`, `gate_fingerprint=None` unbedingt. `stale=True` kann aus Datei-Edits
  nach gruenem Gate stammen → Evidenz geloescht, `advance` setzt `done` trotz geaenderter
  Dateien. Repro: `probes-c/probe-sync-stale`.
- **R19-C3 plan_stage/state.py:623-629 (+tool.py:855-861)** — leeres/entferntes `task.verify`
  kommt weder per Sync an (Gate faehrt geloeschten Befehl, `gate=pass`, advance) noch per
  Restart (`_plan_verify_for(...) or state.get("verify")` belebt alten Befehl).
  Repro: `probes-c/probe-sync-empty-verify`.
- **R19-C4 plan_hooks.py:1610 (+2084-2090)** — `_on_pre_llm_call_impl` liefert im planlosen
  Zweig jetzt einen truthy Hint-String; der Wrapper `on_pre_llm_call` bricht bei `if out:`
  ab und ueberspringt `_stage_hook("on_pre_llm_call")` → `[STAGE i/n]`-Banner manueller
  States fehlt, sobald ein Hint regex-trifft (haeufig: `\bstatus\b`).
  Repro: `probes-c/probe-hint-suppresses-stage-banner`.

## P3 — Robustheit (17)

Policy/Edit-Guard: A2 (`_REDIRECT_RE`-Lookbehind uebersieht `1>`/`2>`/`1>>`/`>|`/`&>`,
policy.py:340), A6 (`/`-Token-Heuristik: `/tmp`-Exemption → FP bei `/etc`-Lesen UND Bypass
`cp /tmp/x rel.py`, :365), A8 (`${HOME}` fehlt, Stage-Marker ohne Pfad-Kontext, :200),
A9 (Plan-Store-Schreibzugriffe mit aktivem Plan frei, :533), A10 (`search_files` auf
`plans/templates` ersetzt, :173), A11 (`execute_code`/`skill_manage` umgehen alles, :518),
A12 (`_bool_setting` YAML-int `0` = AN, :48), A13 (`_WRITE_CMD_RE`-Luecken: git
apply/restore/checkout, `find -delete`, xargs/env-Wrapper, :334).
Dashboard/Adoption: B2 (app.js `parallel_groups[g].tasks` nicht-Array → `ids.map is not a
function`, :284), B3 (`/overview` liest Stages 3x, `/stats` 2x je Task, plugin_api.py:529),
B4 (`completion_rate` ohne blocked, :602), B5 (`q` matcht nur aktuellen Task, :548),
B6 (Label `1/2 Tasks` vs 100% bei aborted, app.js:111), B7 (`review_open` zaehlt aborted,
:463), B8 (`scripts/adoption_report.py:54` → 291/1940 = 15% `?`, Bridge/Dedupe),
B9 (tote/uralte Sessions gelten als „laeuft“, plugin_api.py:268).
Hooks: C5 (Intent-Hints ignorieren `_NUDGE_SKIP_PLATFORMS` cron/webhook/headless/api,
plan_hooks.py:1547).

## Fix-Roadmap (Vorschlag)

1. **Welle 1 (P1 + Stage-Sync-Integritaet):** C2 (alle Gates ab verify invalidieren),
   C1 (stale nur loeschen wenn verify-bezogen), C3 (verify `''` per Sync leeren, Restart
   None vs `''`), B1 (PlanDetail ohne scope), C4 (Stage-Banner + Hint kombinieren).
2. **Welle 2 (Edit-Guard wirksam):** A1 (shlex/Quote-aware), A3 (Flat-Mode-code_* +
   `execute_code`-Hinweis), A4 (Status/Gate-Filter in `_active_plan_exists`), A5 (V4A-Pfade
   extrahieren), A7 (Struktur statt Substring).
3. **Welle 3 (P3 Policy):** A2, A6, A8–A13 (+ Tests, die die neuen Faelle festnageln).
4. **Welle 4 (P3 Dashboard/Report/Hooks):** B2–B9, C5.
   Je Welle: Tests, VERSION/CHANGELOG, Pre-Commit, Tag, Push, Release, Deploy, Findings
   in `6ee51d98-9cb` auf fixed.

## Muster der Runde

- **Guard gegen Regex-Realitaet:** A1, A2, A6, A7, A8, A13 — der Terminal-Guard arbeitet auf
  einem gequoteten String mit Substring-Heuristik statt auf geparsten Kommandos; Quotes,
  fd-Redirects, `${HOME}`, Wrapper und Textnemungen brechen beides Richtung FP und Bypass.
- **Toolflaeche auseinander gelaufen:** A3 — Guard und code_intel-Realitaet (Flat-Mode)
  kennen verschiedene Namen.
- **Prozess-Cache ueberlebt Statuswechsel:** A4 — `completed` bleibt im STATE-Cache aktiv.
- **Sync ist zu optimistisch:** C1/C2/C3 — der verify-Sync verwirft Evidenz (stale) und
  Downstream-Gates nicht korrekt und kann leeres verify nicht darstellen.
- **Zwei Rueckgabekanaele im selben Hook:** C4 — Hint truthy unterdrueckt Stage-Banner.

## Fix-Status

| Welle | Version | Findings | Status |
|---|---|---|---|
| 1 | 0.8.27 | C2, C1, C3, B1, C4 | fixed (Commits 514e096, ef9bc3e, 1d234ac, 69ee6af + Release) |
| 2 | 0.8.28/0.8.29 | A1, A3, A4, A5, A7 | fixed (Commits 7d22909, 4608ec7, 325f970, 1ff8379 + Release 0.8.28/0.8.29) |
| 3 | 0.8.30 | A2, A6, A8–A13 | fixed (Commits 690950b, b02f7a8, cd900f9 + Release 0.8.30) |
| 4 | 0.8.31 | B2–B9, C5 | fixed (Commits b2bb5da, 1d69d3c + Release 0.8.31) |

Welle 1: 10 neue Tests in `tests/test_bughunt_r19_welle1.py`, volle Suite gruen.
