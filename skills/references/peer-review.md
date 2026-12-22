# Externer Peer Review

<!-- Ausgelagert aus skills/SKILL.md (0.6.13). Lazy: skill_view(name="plan-follow", file_path="references/peer-review.md") -->


Johannes will vor der EXECUTE-Freigabe einen kritischen Zweitblick. Dafuer
liefert das Plugin die Profil-Distribution `profiles/peer-reviewer/` (Profil
`peer-reviewer` mit SOUL.md und Skill `peer-review`); beim Laden/Anlegen wird
es idempotent installiert (`scripts/setup_peer_review_profile.py`). Das Modell
steht NICHT fest im Plugin: Dashboard-Feld `peer_review` (JSON
`{"model": "", "provider": ""}`, Settings → Plugins → plan_follow; gespeichert
unter `plugins.entries.agentiker-plan-follow.settings.peer_review.*`, Alt-Bestand
`plan_follow` wird gelesen), leer = Modell/Provider des Hosts. Ein gesetzter Wert
wird nie ueberschrieben; leere Modell-/Provider-Felder ergaenzt das Plugin beim
Laden (eigene Werte manuell in `<profil>/config.yaml` aendern oder Profil
loeschen und neu anlegen).

```
hermes -p peer-reviewer -z "<vollstaendiger Review-Prompt>"
scripts/setup_peer_review_profile.py --json        # Profil anlegen/pruefen (idempotent)
```

Ad-hoc auf dem Host bleibt `~/bin/peer-review` (Host-Skript, nicht Teil des
Plugins) verfuegbar:

```
peer-review                          # aktiver plan_follow-Plan
peer-review <plan.json>              # konkreter Plan
peer-review --file konzept.md        # freier Text (Konzept, Patch, Doku)
peer-review --context fakten.txt <plan.json>
```

Ablauf, der sich bewährt hat:

1. **Fakten ins `--context`-File legen**, nicht in den Chat: verifizierte Beobachtungen
   (Tool-Output, Messwerte, Quellcode-Stellen mit Datei:Zeile), das eigentliche Ziel des
   Users und was der Plan bewusst **nicht** tut. Ohne diesen Kontext erfindet der Reviewer
   Risiken, die an deinem Plan vorbeigehen.
2. **Findings in eine Datei schreiben**, je Finding eine Zeile `- F<n> <severity>` plus
   `Status: FIXED — <Maßnahme>` oder `Status: REJECTED — <Begründung>`. Kein Finding ohne
   Entscheidung; „offen" ist keine gültige Endlage.
3. **Plan überarbeiten**, nicht nur zur Kenntnis nehmen: neue Tasks einfügen, `verify`
   schärfen, Abhängigkeiten/A-Reihenfolge korrigieren, und dem User die Änderungen nennen.
4. `p0` („Peer Review + Korrekturen einarbeiten") erst abschließen, wenn die Findings-Datei
   vollständig entschieden ist (`test -f … && test $(grep -c '^- F' …) -ge N && ! grep -qE '^[[:space:]]*Status: OFFEN' …`).

Pitfalls:

- **Cloudflare 403 statt Auth-Fehler.** `opencode.ai` antwortet ohne `User-Agent`-Header mit
  `HTTP 403 / error code: 1010` (Browser Integrity Check) — das sieht wie ein Key-Problem aus,
  ist keins. Immer `User-Agent: HermesAgent/...` mitsenden.
- **`max_tokens` ≥ 16000.** Das Modell ist ein Reasoning-Modell: mit einem kleinen Budget
  frisst das Thinking alles, `content` kommt leer oder mitten im Satz abgeschnitten zurück.
- **Der Reviewer sieht nur, was du ihm gibst.** Abgeschnittene `verify`-Strings im Prompt
  (z.B. `t["verify"][:400]`) führt garantiert zu falschen Findings über „truncated commands".
  Immer das vollständige Plan-JSON zustellen.
- **Findings sind Vorschläge, nicht Wahrheit.** Manche Befunde beruhen auf Annahmen über
  APIs, die du schon geprüft hast (z.B. „P5 ist nicht umsetzbar") — dann mit Nachweis
  ablehnen und das im Status-File dokumentieren, statt den Plan zu verbiegen.

### Mehrere Artefakte auf einmal reviewen

Für einen Plan, der aus mehreren Dokumenten besteht (Analyse, Inventar, Recherchen,
Roadmap), jedes Artefakt einzeln reviewen — `peer-review --file X.md > review-X.md 2>
review-X.err`. Was dabei schiefgeht und wie man es erkennt:

1. **Eine 0-Byte-Reviewdatei heißt „Lauf gescheitert", nicht „keine Befunde".** Der Aufruf
   endet dann mit Exit ≠ 0 (Timeout, `max_tokens`, Provider-Fehler) und schreibt die leere
   Datei trotzdem an. Vor dem Auswerten `test -s review-*.md` für jede Datei — und die
   `.err`-Datei mitlesen. Ein fehlender Review ist eine Lücke im Review, keine Freigabe.
2. **Severities zählen, nicht schätzen.** Die Marker `🔴/🟡/🟢` pro Datei per Python zählen
   (`re.findall`) und die Summe in den Abschlussbericht schreiben. Eine „14 rote, 18 gelbe"
   Prosa-Zahl, die niemand nachgezählt hat, steht später falsch in den Dokumenten.
3. **Triage-Datei mit Status je Befund anlegen** (`peer-review-triage.md`, eine Zeile pro
   rotem Befund: Quelle, Kurzbefund, `eingearbeitet` mit Fundstelle oder `offen` mit Grund).
   „Offen" ist eine gültige Endlage — aber nur dokumentiert; unentschiedene Findings dürfen
   nicht stillschweigend verschwinden.
4. **Prüfen, was schon eingearbeitet ist, bevor du patcht.** Findings nennen Abschnitts-
   nummern des Rohtexts (§7.1, §5.4), nicht die des Zieldokuments — nach einem früheren
   Durchlauf ist ein Teil bereits erledigt. Erst mit `search_files` die Kernaussage im
   Zieldokument suchen, dann patchen; sonst entstehen Duplikate und widersprüchliche Zahlen.
5. **Die Zahlen im Dokument gegen die Roadmap abgleichen.** Zwei Dokumente, die dasselbe
   beschreiben (Analyse + Roadmap), driften zwangsläufig: Task-Zahl (27 vs. 28), Aufwand
   (12,5 vs. 18 JD), Schwellen. Nach dem Einarbeiten beide Seiten gegeneinander prüfen und
   **eine** Quelle als Single Source of Truth benennen (die Roadmap), die andere verweist.
