# Tool-Fusion-Analyse (plan_follow) — 2026-12-22

> **Stand 0.7.0: umgesetzt.** `plan_git(op=...)` ersetzt die 9 Git-Tools;
> Tool-Fläche 43 → 35, `plan_git`-Schema 3.875 Zeichen (Audit-Payload, Budget 4.000),
> Katalog eine Zeile statt 9. Die Analyse unten bleibt als Begruendung stehen.
> **0.8.0:** zusaetzlich entfernt: plan_time, plan_decompose, plan_sync (32 Tools).

Frage: lohnt sich eine Fusion der Git-Tools (`plan_git_*`, 9 Tools) zu einem Dispatcher
(`plan_git(op=...)`) und was passiert mit den nie genutzten Plan-Tools?

## Datengrundlage

- Groessen: `scripts/tool_schema_audit.py . --json` (Payload = Schema + Description,
  wie Hermes rechnet: Zeichen / 4 = Tokens; deferred Tools kosten nur eine
  Katalogzeile, `_short_desc` kappt bei 80 Zeichen).
- Nutzung: `~/.hermes/plans/.session-logs/tool-calls.log` — 48.362 geloggte
  Tool-Calls (2026-11-10 bis 2026-12-22), gezaehlt per Tool-Name.

## Befund A: `plan_git_*` — 9 Tools, 0 Aufrufe

| Tool | Schema-Zeichen | Aufrufe | Katalogzeile (Zeichen) |
|---|---:|---:|---:|
| plan_pr_create | 1.634 | 0 | 81 |
| plan_git_branch | 1.102 | 0 | 59 |
| plan_git_tag | 1.091 | 0 | 69 |
| plan_git_sync | 1.073 | 0 | 84 |
| plan_git_stash | 931 | 0 | 75 |
| plan_git_push | 889 | 0 | 75 |
| plan_history | 865 | 0 | 52 |
| plan_git_init | 762 | 0 | 85 |
| plan_git_status | 423 | 0 | 74 |
| **Summe** | **8.770** | **0** | **654 ≈ 163 Tokens/Turn** |

- Kein Tool ist eager (`EAGER_TOOLS` = create/current/complete + stage) → Schema-Zeichen
  kosten aktuell **keine** Turn-Tokens; die 9 Katalogzeilen stehen aber in JEDEM Turn
  im Tool-Katalog (654 Zeichen ≈ 163 Tokens).
- Sieben Handler stehen in `tools/git.py` (486 Zeilen), `plan_history` und
  `plan_pr_create` ebenfalls (dort nachgezaehlt: 9 Handler), 9 Eintraege in
  `tools/schemas.py` + `tools/descriptions.py`, 18 Referenzen in `__init__.py`,
  `tests/test_git_tools.py` (764 Zeilen, 79 Referenzen) + 6 weitere Testdateien
  (test_coord_state, test_coverage_final, test_bughunt_r13_welle3, test_r15_welle1,
  test_r16_welle2, test_init), 10 in `skills/SKILL.md`, je 9 in
  `scripts/generate_readme.py` (TOOL_CATEGORY_MAP), `plugin.yaml`, README (generiert).
- `mcp_server.py` exponiert sie nicht; Dashboard/JSON-Schemas: keine Referenzen.
- Die Git-Tools wirken seit ihrer Einfuehrung (0.6.x, Anfang Nov) vollstaendig ungenutzt:
  die Session-Logs reichen bis 2026-11-10, dem Tag nach der Einfuehrung.

## Befund B: weitere ungenutzte Tools

| Tool | Schema-Zeichen | Aufrufe |
|---|---:|---:|
| plan_decompose | 1.546 | 0 |
| plan_sync | 1.247 | 0 |
| plan_duedate | 1.002 | 0 |
| plan_time | 885 | 0 |
| plan_simulate | 869 | 1 |
| plan_roadmap | 5.186 | 22 |

- `plan_duedate` — die Due-Anzeige im Banner liest due_date; ohne Tool gibt es keinen
  Weg, es zu setzen (die Funktion waere dann toter als tot).
- `plan_roadmap` ist mit 22 Calls der einzige genutzte aus dieser Gruppe (aber das
  groesste Schema ueberhaupt: 5.186 Zeichen — deferred, also kein Turn-Kosten).

## Optionen

A) **Nichts tun.** Kosten: 9 Katalogzeilen (163 Tokens/Turn) + 8.770 Schema-Zeichen im
   Tool-Katalog; Nachteil: 9 nie genutzte Tools im Katalog, Herumraten bei der
   Tool-Wahl ist moeglich.
B) **Fusion `plan_git(op=...)`** — 9 Tools → 1 Dispatcher (Konvention wie `code_*`
   oder `stage`): op = init|push|status|sync|stash|branch|tag|pr|history.
   Gewinn: 8 Katalogzeilen weniger (~570 Zeichen ≈ 140 Tokens/Turn), Schema-Budget
   gegen EIN Schema statt 9 (Ziel <= 4.000 Zeichen, audit --max-chars), ein Tool
   weniger, das das Modell verwechseln kann. Aufwand: 1 mittlerer Task (planbar in einer Welle) —
   Handler bleiben unveraendert (Dispatcher ruft sie), Registrierung/Descriptions/
   Schema neu, test_git_tools.py auf Dispatcher-Aufrufe umstellen (mechanisch),
   generate_readme-Kategorie "Git Integration" bleibt.
   Risiko: breaking API — **kein Nutzer hat die Tools je aufgerufen** (0/48.362), also
   kein Bruch in der Praxis; Aliasse waeren toter Ballast (Entscheidung: keine).
C) **Fusion + Entfernen der ungenutzten Plan-Tools** (Option B plus plan_time,
   plan_simulate, plan_decompose, plan_sync, plan_duedate): 43 → 30 Tools.
   Spart 4 weitere Katalogzeilen (z.B. plan_simulate/plan_time ~120 Zeichen).
   Risiko: diese Tools sind in SKILL.md/Tests/CHANGELOG dokumentiert und koennten
   bewusst als "Feature fuer spaeter" gedacht sein (Due/Time tracking ist im Banner
   sichtbar). Entfernen ist eine Produktentscheidung, keine technische.
D) **Alle Git-Tools entfernen** statt fusioniren: simplester Weg (weniger Code,
   486 Zeilen + 764 Testzeilen weg), aber verliert die einzige Plan-Versionierung.
   Nur sinnvoll, wenn plan_git nie wieder benutzt werden soll.

## Empfehlung

1. **Option B, in 0.7.0 (breaking)**: die 9 Git-Tools zu `plan_git(op=...)` fusionieren.
   - Gewinn: 8 Katalogzeilen ≈ 140 Tokens/Turn, ein einziges Schema <= 4.000 Zeichen
     statt 9 (8.770), Konvention `op=` wie im Rest der Tool-Flaeche.
   - Keine Aliasse (0 Nutzung in 48.362 Calls); CHANGELOG nennt die Fusion unter
     "Breaking" und die Ersatz-Aufrufe.
   - Dispatcher-Design: `op` Pflicht-Enum (9 Werte), gemeinsame Felder
     (`action`, `branch`, `tag_name`, `title`, `body`, `remote`, `message`, `repo`)
     mit Typ/Doku in der `op`-Beschreibung — Detail-Schemas je op entfallen
     (Muster `stage`), Schema-Budget-Test mit 4.000 Zeichen.
2. **Option C erst nach Rueckfrage** (Johannes): plan_time, plan_simulate,
   plan_decompose, plan_sync, plan_duedate entfernen oder behalten — das ist eine
   Produktentscheidung (Doku/Banner-Features), keine technische. Wenn ja:
   gleicher Release, gleiche Doku-Drift-Tests.
3. Nicht empfohlen: Option A (laeuft plan_git-Blaehung weiter) und Option D
   (verschenkt die Plan-Versionierung ohne Not).

Akzeptanz fuer den Folge-Task (Option B):
- `tool_schema_audit . --max-chars plan_git=4000` exit 0, `provides_tools` = 35
  (43 - 9 + 1), Katalog-Ausgabe zeigt eine Zeile statt 9;
- `tests/test_git_tools.py` gruen auf Dispatcher umgestellt, keine Tool-Namen
  `plan_git_init` etc. mehr in `provides_tools`, README/SKILL-Doku nachgezogen;
- `scripts/gen_manifest_capabilities.py --check` und `test_doc_tool_drift.py` gruen.
