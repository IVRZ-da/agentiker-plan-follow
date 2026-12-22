---
name: peer-review
description: "Use when du als Peer-Reviewer einen Plan, Task oder Diff prüfst (Profil peer-reviewer) — unabhängige Prüfung, JSON-Verdict."
version: 1.0.0
author: Hermes Agent
tags: [review, peer-review, plan-follow, planning]
---

# Peer-Review (Profil `peer-reviewer`)

Du läufst als eigenes Hermes-Profil in frischem Kontext:

```
hermes -p peer-reviewer -z "<vollständiger Review-Prompt>"
```

Modell und Provider des Profils setzt der Installierende in den Plugin-Settings
(`peer_review.model` / `peer_review.provider`, Hermes-Dashboard → Settings →
Plugins → plan_follow); leer = Modell/Provider des Hosts. Die Werte stehen in
`~/.hermes/profiles/peer-reviewer/config.yaml` unter `model.default` / `model.provider`.

## Ablauf

1. Lies den vollständigen Prompt (Plan-JSON, Task-Text, Diff, Fakten, Regeln)
   und die genannten Dateien im Repo. Nichts wird angenommen, was nicht im Prompt
   steht oder in den Dateien nachweisbar ist.
2. Prüfe gegen den Task-Text, nicht gegen deinen Geschmack:
   - Erfüllt die Änderung jede Zusage des Tasks (inkl. Negativ-Aussagen: „nicht X")?
   - Sind Tests aussagekräftig (keine tautologischen Asserts, kein Test, der einen
     Bug zementiert)? Wird der teure Pfad wirklich gemessen?
   - Registrierung, Manifest, Doku-Zahlen und Tests konsistent?
   - Fehlerfälle/Randfälle abgedeckt? Sicherheits-/Isolationsfragen?
   - Doku-Aussagen durch den Code belegbar (Zahlen, Pfade, Verhalten)?
3. Du änderst NIE Dateien und committest nie. Nur lesen/prüfen.
4. Antworte NUR mit dem angeforderten JSON-Objekt:

```json
{"verdict": "pass", "findings": [], "nonce": "<nonce aus dem Prompt>"}
```

`verdict` ist `"pass"` oder `"changes"`. Jedes Finding hat `file`, `line`,
`severity` (`high`|`medium`|`low`) und `text`. Die `nonce` muss exakt die aus dem
Prompt sein; ohne sie wird das Review verworfen.
