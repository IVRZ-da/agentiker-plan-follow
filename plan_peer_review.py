"""plan_peer_review.py — Peer-Review-Checks für Plan-Strukturen.

Prüft erstellte Pläne gegen die 8-Punkte-Checkliste aus dem plan-peer-review Skill.
Läuft automatisch nach plan_create() — kein Feature-Toggle, kein Parameter.

Checks:
① depends_on — Sind Abhängigkeiten zwischen Tasks korrekt?
② verify — Hat jeder Task einen verifizierbaren Erfolgs-Command?
③ files — Sind alle zu ändernden Dateien deklariert?
④ Reihenfolge — Liegen Tasks in korrekter Ordnung?
⑤ review_profile — Ist das passende Profil gesetzt?
⑥ parallel_groups — Greifen parallele Tasks auf unterschiedliche Dateien zu?
⑦ verify-Cmd korrekt — Funktioniert der verify-Command wirklich?
   (implementiert: bash -n + Fehlschlagbarkeit; Befund P1-8 aus dem Bug-Hunt
   2026-11-22 war, dass dieser Check nur im Docstring stand)
⑧ Template geprüft — NICHT implementiert: „passt eines der Templates?" ist
   nicht entscheidbar (jeder Plan ist ein Sonderfall). Die Nummer bleibt hier
   nur stehen, damit die Zählung zum plan-peer-review-Skill passt.
"""

from __future__ import annotations

import logging
import re
import subprocess
from typing import Any

logger = logging.getLogger("plan_follow")

# ─── Severity levels ──────────────────────────────────────────────────────────
CRITICAL = "critical"
IMPORTANT = "important"
COSMETIC = "cosmetic"

# ─── Check definitions ────────────────────────────────────────────────────────
PEER_REVIEW_CHECKS: list[dict[str, Any]] = [
    {
        "id": "depends_on",
        "name": "depends_on correctness",
        "severity": CRITICAL,
        "description": "Prüft ob Task-Abhängigkeiten korrekt gesetzt sind.",
    },
    {
        "id": "verify",
        "name": "verify command validity",
        "severity": CRITICAL,
        "description": "Prüft ob verify-Commands tatsächlich etwas verifizieren.",
    },
    {
        "id": "files",
        "name": "file declarations",
        "severity": IMPORTANT,
        "description": "Prüft ob alle zu ändernden Dateien deklariert sind.",
    },
    {
        "id": "ordering",
        "name": "task ordering",
        "severity": CRITICAL,
        "description": "Prüft ob Tasks in korrekter Reihenfolge liegen.",
    },
    {
        "id": "review_profile",
        "name": "review profile",
        "severity": IMPORTANT,
        "description": "Prüft ob das review_profile gültig ist.",
    },
    {
        "id": "parallel_groups",
        "name": "parallel groups file conflict",
        "severity": CRITICAL,
        "description": "Prüft ob parallele Tasks auf verschiedene Dateien zugreifen.",
    },
    {
        "id": "verify_executable",
        "name": "verify command executable",
        "severity": IMPORTANT,
        "description": (
            "Prüft ob der verify-Command syntaktisch gültig ist (bash -n) und "
            "überhaupt fehlschlagen kann ('|| echo', '|| true', '| cat', '; exit 0')."
        ),
    },
]

VALID_PROFILES = {"none", "unit-test", "api-route", "ui-component", "security", "code-intel", "full"}

# Patterns for meaningless verify commands
# A verify command MUST actually test something (exit code != 0 on failure).
# echo, #-comments, true, false, : as SOLE command are meaningless.
MEANINGLESS_VERIFY_PATTERNS = [
    re.compile(r"^\s*echo\s+.*$", re.IGNORECASE),        # echo '❌...' / echo '✅...' / echo 'done'
    re.compile(r"^\s*#\s+.*$"),                            # Shell comment-only
    re.compile(r"^\s*:\s*$"),                              # bash no-op (:)
    re.compile(r"^\s*true\s*$", re.IGNORECASE),            # literal true (always exit 0)
    re.compile(r"^\s*false\s*$", re.IGNORECASE),           # literal false (always exit 1)
]

# Dangerous patterns: grep without fallback
DANGEROUS_GREP_PATTERN = re.compile(
    r"(?:^|\s)grep\s+(?:-[qrl]\s+)?['\"]?[^'\"|&]+['\"]?\s+(?!.*&&)",
)

# Masking errors pattern: || true
OR_TRUE_PATTERN = re.compile(r"\|\|\s*true")

# Ein verify, der strukturell nie fehlschlagen kann: '|| echo …', '|| true',
# '| cat', '; exit 0'. Der schlimmste Fall ist das Template-Muster
# 'test -f x && echo ok || echo "⚠️ fehlt"' — Exit 0 in beiden Zweigen
# (Bughunt 2026-11-22, P1-8/B-1).
ALWAYS_GREEN_PATTERN = re.compile(
    r"\|\|\s*(?:echo|true|:)(?:\s|$)|\|\s*cat\b|;\s*exit\s+0\s*$",
    re.IGNORECASE,
)

# Review-Tasks (p0 aus dem Template bzw. selbst angelegte Peer-Review-Tasks) sind
# keine Code-Aufgaben: ihr "verify" ist per Definition ein Selbst-Check. Sie duerfen
# sich nicht gegenseitig als CRITICAL anmeckern (Plan blockiert sich selbst).
# Felder, deren automatische Korrektur unbedenklich ist (apply_findings).
APPLYABLE_FIX_KEYS = ("verify", "files", "review_profile", "depends_on")

# Nur die Review-HANDLUNG exempten — nicht Tasks, die Review-Ergebnisse abarbeiten
# ("Peer-Review-Kommentare einarbeiten", "Plan-Review-Findings umsetzen"). Die
# brauchen verify und files wie jeder andere Code-Task.
REVIEW_TASK_NAME_PATTERN = re.compile(
    r"^(peer[\s_-]?review|plan[\s_-]?review|plan\s*pr(ü|ue)fung|gegenpr(ü|ue)fung)"
    r"(\s|$|:)",
    re.IGNORECASE,
)
REVIEW_ACTION_EXCLUDE = re.compile(
    r"findings?|kommentar|kritik|ergebnis|umsetz|einarbeit|adressier|migrier|"
    r"beheb|fixen|migrier|\bcode\b|review\s+code",
    re.IGNORECASE,
)

# Namensmuster fuer die depends_on-Heuristik. Wortgrenzen sind Pflicht: die
# fruehere Variante war `word in name` und traf "because" (use), "runner" (run),
# "rebuild" (build) — quasi jeder Task wurde gemeldet (Bughunt 2026-11-22, P3-19).
SETUP_NAME_RE = re.compile(
    r"\b(set[\s-]?up|init|initiali[sz]e?|migrat\w*|install\w*|bootstrap|seed)\b",
    re.IGNORECASE,
)
CONSUME_NAME_RE = re.compile(
    r"\b(use|run|test|deploy|build|update)\w*\b",
    re.IGNORECASE,
)


def is_review_task(task: dict) -> bool:
    """True, wenn der Task ein Review-/Selbstpruef-Task ist (kein Code-Task).

    Drei Signale, absichtlich eng:
    1. ``kind: review`` — explizit markiert.
    2. Namensheuristik: Review-Handlung am Anfang, keine Abarbeitungs-Verben.
    3. ``id: p0`` **strukturell**: keine deklarierten Dateien UND kein echter
       verify-Command (Template-Review-Tasks pruefen den Plan, nicht Dateien).
       Eine blosse p0-ID genuegt nicht — sonst kauft sich ein echter Code-Task
       mit der ID 'p0' stillschweigend aus der verify-/files-Pruefung frei.
    """
    if not isinstance(task, dict):
        return False
    if str(task.get("kind", "")).lower() == "review":
        return True
    name = str(task.get("name", "") or "").strip()
    if not REVIEW_ACTION_EXCLUDE.search(name) and REVIEW_TASK_NAME_PATTERN.search(name):
        return True
    if str(task.get("id", "")).strip().lower() == "p0" and not (task.get("files") or []):
        verify = str(task.get("verify", "") or "").strip()
        return not verify or any(p.match(verify) for p in MEANINGLESS_VERIFY_PATTERNS)
    return False


def _plan_repo(plan: dict) -> str:
    """Repo-Pfad eines Plans — repos-Liste vor repo (wie tools/auto.py)."""
    if not isinstance(plan, dict):
        return ""
    repos = plan.get("repos")
    if isinstance(repos, list) and repos:
        return str(repos[0] or "")
    repo = plan.get("repo")
    if isinstance(repo, list) and repo:
        return str(repo[0] or "")
    return str(repo or "")


def _project_test_command(plan: dict) -> str:
    """Echter Projekt-Testbefehl oder '' wenn kein Code-Projekt erkannt wurde.

    Wichtig: Bei Ops-/Infra-Plaenen (kein package.json/pyproject/go.mod/...) wird
    KEIN pytest erfunden — ein falscher Verify ist schlimmer als ein fehlender.
    Ohne repo wird bewusst nicht auf das cwd zurueckgefallen: sonst erbt ein
    Ops-Plan den Testbefehl des Verzeichnisses, aus dem der Agent gerade laeuft.
    """
    repo = _plan_repo(plan)
    try:
        from .plan_templates import _auto_detect_project_defaults, detect_project_markers

        if not detect_project_markers(repo, fallback_cwd=False):
            return ""
        defaults = _auto_detect_project_defaults(repo or "") or {}
    except Exception:  # pragma: no cover - Import-Zyklen/fehlende Marker
        return ""
    return str(defaults.get("test_command", "") or "")



# ─── Core functions ───────────────────────────────────────────────────────────


def run_peer_review(plan: dict) -> list[dict[str, Any]]:
    """Run all peer review checks on a plan.

    Args:
        plan: Plan dict as returned by plan_core._get_active_plan().
              Expected structure: {
                  "plan_id": str,
                  "goal": str,
                  "tasks": {task_id: task_dict, ...},
                  "parallel_groups": {group_id: {"tasks": [id, ...]}, ...},
              }
              Each task_dict has: id, name, files, verify, depends_on,
              review_profile, status.

    Returns:
        List of findings, each with:
        - id: str (e.g., "F1")
        - severity: str ("critical", "important", "cosmetic")
        - check: str (check name)
        - description: str
        - task_id: str (optional)
        - fix: dict (optional, suggested changes for plan_update)
    """
    findings: list[dict[str, Any]] = []
    tasks = plan.get("tasks", {})
    if isinstance(tasks, list):
        tasks = {t.get("id", str(i)): t for i, t in enumerate(tasks)}
    task_list = list(tasks.values()) if isinstance(tasks, dict) else tasks

    finding_counter = [0]  # mutable counter for finding IDs

    def _add(
        check: str,
        severity: str,
        description: str,
        task_id: str = "",
        fix: dict | None = None,
        suggestion: dict | None = None,
    ):
        finding_counter[0] += 1
        finding = {
            "id": f"F{finding_counter[0]}",
            "severity": severity,
            "check": check,
            "description": description,
            "task_id": task_id,
            "fix": fix or {},
        }
        # ``suggestion`` ist bewusst KEIN ``fix``: apply_findings setzt nur
        # APPLYABLE_FIX_KEYS, ein Vorschlag ohne Gewissheit darf nichts schreiben.
        if suggestion:
            finding["suggestion"] = suggestion
        findings.append(finding)

    # Lookup tasks both as list and dict
    def get_task(tid: str) -> dict | None:
        if isinstance(tasks, dict):
            return tasks.get(tid)
        for t in tasks:
            if t.get("id") == tid:
                return t
        return None

    # ─── Check ①: depends_on ──────────────────────────────────────────────
    task_ids = set()
    if isinstance(tasks, dict):
        task_ids = set(tasks.keys())
    else:
        task_ids = {t.get("id", "") for t in tasks}

    for t in task_list:
        tid = t.get("id", "")
        deps = t.get("depends_on", []) or []

        # Check for references to non-existent tasks
        for dep in deps:
            if dep not in task_ids:
                _add(
                    "depends_on", CRITICAL,
                    f"Task '{tid}' depends_on '{dep}' which does not exist in this plan.",
                    task_id=tid,
                    fix={"depends_on": [d for d in deps if d != dep]},
                )

        # Heuristik: klingt der Name nach „setzt auf etwas auf" (use/run/test/…)
        # UND gibt es einen FRUEHEREN Task, der nach Vorarbeit klingt
        # (setup/init/migrate/install) und im selben Bereich arbeitet? Nur dann
        # gibt es eine Aussage. Wortgrenzen statt Substring, konkreter Kandidat
        # in der Meldung, Severity cosmetic, und KEIN fix/Platzhalter: die
        # Entscheidung gehoert dem Agenten (Bughunt 2026-11-22, P3-19).
        if not deps and len(task_list) > 1:
            t_name = str(t.get("name", "") or "")
            if CONSUME_NAME_RE.search(t_name):
                try:
                    pos = next(i for i, item in enumerate(task_list) if item is t)
                except StopIteration:
                    pos = len(task_list)
                t_files = set(t.get("files") or [])
                candidates = []
                for earlier in task_list[:pos]:
                    e_name = str(earlier.get("name", "") or "")
                    if not SETUP_NAME_RE.search(e_name):
                        continue
                    e_files = set(earlier.get("files") or [])
                    if t_files and e_files and not (t_files & e_files):
                        continue  # verschiedene Baustellen: kein Beleg
                    eid = earlier.get("id") or ""
                    if eid:
                        candidates.append(eid)
                if candidates:
                    _add(
                        "depends_on", COSMETIC,
                        f"Task '{tid}' ('{t_name}') hat kein depends_on, aber "
                        f"'{candidates[0]}' klingt nach Vorarbeit fuer denselben "
                        f"Bereich. Hinweis, kein Befund: depends_on setzen, wenn "
                        f"es inhaltlich stimmt.",
                        task_id=tid,
                        suggestion={"depends_on": candidates[:1]},
                    )

    # ─── Check ② + ⑦: verify command validity ─────────────────────────────
    # Review-Tasks ausgenommen (ihr verify ist ein Selbst-Check), und bei Plaenen
    # ohne erkennbares Code-Projekt wird KEIN pytest erfunden.
    project_test_command = _project_test_command(plan)

    for t in task_list:
        tid = t.get("id", "")
        if is_review_task(t):
            continue

        # verify kann aus JSON/YAML als None kommen (leeres Feld) — .strip() auf
        # None liess den ganzen Auto-Review mit AttributeError abbrechen, und
        # create_plan speicherte dann ohne Gate (Bughunt 2026-12-02, R13-07).
        verify = str(t.get("verify") or "").strip()

        if not verify or any(p.match(verify) for p in MEANINGLESS_VERIFY_PATTERNS):
            # Zwei verschiedene Faelle:
            #  - verify FEHLT: noch nicht ausgefuellt -> Hinweis, kein Blocker.
            #  - verify ist bewusst wertlos (echo/true/:): Scheinpruefung -> kritisch,
            #    denn das gaukelt eine Pruefung vor, die nichts prueft.
            # Ein Auto-Fix gibt es nur mit erkanntem Projekt-Testbefehl; sonst wird
            # bewusst KEIN pytest erfunden.
            is_fake = bool(verify) and any(p.match(verify) for p in MEANINGLESS_VERIFY_PATTERNS)
            severity = CRITICAL if is_fake else IMPORTANT
            if project_test_command:
                _add(
                    "verify", severity,
                    f"Task '{tid}' ('{t.get('name', '')}') hat keinen brauchbaren verify-Command "
                    f"('{verify or 'leer'}') — ersetzt durch '{project_test_command}'.",
                    task_id=tid,
                    fix={"verify": project_test_command},
                )
            else:
                _add(
                    "verify", severity,
                    f"Task '{tid}' ('{t.get('name', '')}') hat keinen brauchbaren verify-Command "
                    f"('{verify or 'leer'}'). Kein Code-Projekt erkannt (keine package.json/"
                    f"pyproject.toml/go.mod/Cargo.toml) — bewusst KEIN pytest eingesetzt. "
                    f"Trage einen echten Shell-Check ein, z.B. 'systemctl is-active <service>' "
                    f"oder 'grep -q <muster> <datei>'.",
                    task_id=tid,
                )
            continue

        # Ein blankes ``grep`` ist ein LEGITIMER Verify: Exit 1 bei fehlendem
        # Treffer ist genau das, was das Gate braucht. Bis 0.5.43 wurde es als
        # CRITICAL gemeldet und mit "&& echo '✅ found'" "gefixt" — funktional
        # identisch, nur lauter, und der Auto-Fix schrieb in fremde Verify-
        # Befehle (Bughunt 2026-11-22, P3-20).
        if DANGEROUS_GREP_PATTERN.search(verify) and "&&" not in verify:
            _add(
                "verify", COSMETIC,
                f"Task '{tid}' ('{t.get('name', '')}') verify nutzt grep ohne "
                f"Negation. Der Exit-Code entscheidet das Gate: rot bei fehlendem "
                f"Treffer. Soll ein Fehlen GRUEN sein, '! grep -q …' schreiben — "
                f"sonst ist hier nichts zu tun.",
                task_id=tid,
            )

        # Check for || true masking — unabhaengig vom grep-Fall (vorher lag dieser
        # Block eingerueckt im grep-if und griff bei "make test || true" nie).
        if OR_TRUE_PATTERN.search(verify):
            _add(
                "verify", IMPORTANT,
                f"Task '{tid}' ('{t.get('name', '')}') verify uses '|| true' — "
                f"this masks command failures.",
                task_id=tid,
                fix={"verify": verify},
            )

    # ─── Check ⑦: verify wirklich ausfuehrbar ─────────────────────────────
    # Stand bis 0.5.41 nur im Docstring (Bughunt 2026-11-22, P1-8): ein Plan mit
    # kaputtem verify erzeugte 0 Findings. Geprueft wird NICHT die Ausfuehrung
    # (der Plan ist noch nicht umgesetzt, verify MUSS rot sein), sondern ob der
    # Befehl lauffaehig ist und ueberhaupt fehlschlagen kann.
    for t in task_list:
        tid = t.get("id", "")
        if is_review_task(t):
            continue
        verify = (t.get("verify") or "").strip()
        if not verify:
            continue

        if ALWAYS_GREEN_PATTERN.search(verify) and not re.search(r"&&\s*exit\s+1", verify):
            # '&& exit 1 || echo …' ist die RED-Test-Form: der Fehlschlag ist
            # gewollt, der Befehl kann sehr wohl rot werden. Kein Schein-Check.
            _add(
                "verify_executable", IMPORTANT,
                f"Task '{tid}' ('{t.get('name', '')}') verify kann nie fehlschlagen "
                f"('|| echo' / '|| true' / '| cat' / '; exit 0') — der Exit-Code ist "
                f"in jedem Zweig 0. Nutze 'test -s <datei>' ohne Fallback.",
                task_id=tid,
            )

        try:
            proc = subprocess.run(
                ["bash", "-n", "-c", verify], capture_output=True, text=True, timeout=5
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("verify-Syntaxcheck fuer '%s' nicht moeglich: %s", tid, exc)
            continue
        if proc.returncode != 0:
            err = (proc.stderr or "").strip().splitlines()
            _add(
                "verify_executable", IMPORTANT,
                f"Task '{tid}' ('{t.get('name', '')}') verify ist syntaktisch kaputt "
                f"(bash -n): {err[-1] if err else 'unbekannter Fehler'}",
                task_id=tid,
            )

    # ─── Check ③: files declarations ──────────────────────────────────────
    for t in task_list:
        tid = t.get("id", "")
        if is_review_task(t):
            continue  # Review-Tasks pruefen den ganzen Plan, nicht einzelne Dateien
        files = t.get("files", []) or []
        if not files:
            _add(
                "files", IMPORTANT,
                f"Task '{tid}' ('{t.get('name', '')}') has no files declared. "
                f"Drift-Check and auto_commit won't work without files.",
                task_id=tid,
                fix={"files": []},  # placeholder
            )

    # ─── Check ④: ordering ─────────────────────────────────────────────────
    # Eine Abhaengigkeit ausserhalb der Gruppe ist nur dann ein Fehler, wenn
    # sie in der Task-Liste NICHT vor dem Gruppeneintritt steht. Bis 0.5.41
    # wurde jede solche Abhaengigkeit als ``critical`` gemeldet — der Normalfall
    # "Setup-Task T0 -> g1{T1,T2}" wurde damit abgelehnt, und die echte
    # Fehlstellung (Gruppe vor ihrem Prerequisite) erzeugte dasselbe Finding,
    # weil die Position nie geprueft wurde (Bughunt 2026-11-22, P1-7).
    parallel_groups = plan.get("parallel_groups", {}) or {}
    if parallel_groups:
        position = {t.get("id", ""): i for i, t in enumerate(task_list)}

        for gid, gdata in parallel_groups.items():
            if not isinstance(gdata, dict):
                continue
            members = [m for m in gdata.get("tasks", []) if m in position]
            if not members:
                continue
            group_start = min(position[m] for m in members)
            member_set = set(members)

            for tid in members:
                for dep in task_list[position[tid]].get("depends_on", []) or []:
                    if dep in member_set:
                        continue  # gleiche Gruppe: parallel oder intern geordnet
                    dep_pos = position.get(dep)
                    if dep_pos is None:
                        continue  # Check ① meldet unbekannte Abhaengigkeiten
                    if dep_pos >= group_start:
                        _add(
                            "ordering", CRITICAL,
                            f"Task '{tid}' (parallel group '{gid}') depends on "
                            f"'{dep}', but '{dep}' is not scheduled before the group. "
                            f"Move '{dep}' above the group's first task.",
                            task_id=tid,
                        )

    # ─── Check ⑤: review_profile validity ─────────────────────────────────
    for t in task_list:
        tid = t.get("id", "")
        if is_review_task(t):
            continue  # Review-Tasks haben kein Profil zu erfuellen
        profile = t.get("review_profile", "none")
        if profile not in VALID_PROFILES:
            _add(
                "review_profile", IMPORTANT,
                f"Task '{tid}' ('{t.get('name', '')}') has invalid "
                f"review_profile '{profile}'. Valid: {', '.join(sorted(VALID_PROFILES))}.",
                task_id=tid,
                fix={"review_profile": "none"},
            )

    # ─── Check ⑥: parallel_groups file conflicts ──────────────────────────
    for gid, gdata in parallel_groups.items():
        if not isinstance(gdata, dict):
            continue
        gtasks = gdata.get("tasks", [])
        if len(gtasks) < 2:
            continue

        # Collect files per task in this group
        task_files: dict[str, list[str]] = {}
        for gtid in gtasks:
            gt = get_task(gtid)
            if gt:
                task_files[gtid] = gt.get("files", []) or []

        # Check for overlapping files
        seen_files: dict[str, str] = {}  # file → first_task
        for gtid, files in task_files.items():
            for f in files:
                if f in seen_files and seen_files[f] != gtid:
                    _add(
                        "parallel_groups", CRITICAL,
                        f"Group '{gid}' has tasks '{seen_files[f]}' and "
                        f"'{gtid}' both editing '{f}' — merge conflict risk.",
                        task_id=gtid,
                    )
                elif f not in seen_files:
                    seen_files[f] = gtid

    return findings


def apply_findings(plan: dict, findings: list[dict[str, Any]]) -> dict:
    """Apply fix suggestions from findings to the plan.

    For findings with concrete fixes (e.g., dangerous grep → add fallback),
    applies them directly. For findings that need human judgment
    (e.g., missing depends_on), sets placeholder values.

    Args:
        plan: The plan dict to update.
        findings: List of findings from run_peer_review().

    Returns:
        Updated plan dict with fixes applied.
    """
    import copy

    updated = copy.deepcopy(plan)

    # Normalize tasks to dict form
    tasks = updated.get("tasks", {})
    if isinstance(tasks, list):
        tasks = {t.get("id", str(i)): t for i, t in enumerate(tasks)}
        updated["tasks"] = tasks

    # Ausgangsstand fuer Diff-Fixes (siehe unten) — unabhaengig von der
    # Normalisierung, weil `plan` unveraendert bleibt.
    plan_tasks = plan.get("tasks", {})
    if isinstance(plan_tasks, list):
        plan_tasks = {t.get("id", str(i)): t for i, t in enumerate(plan_tasks)}

    for finding in findings:
        tid = finding.get("task_id", "")
        fix = finding.get("fix", {})
        if not tid or not fix:
            continue

        task = tasks.get(tid)
        if not task:
            continue

        # Apply fix fields. Die fruehere Bedingung `if key in task` hat Fixes
        # still verworfen, wenn der Key noch gar nicht existierte (Task ohne
        # 'verify' -> auto-fix wurde nie angewandt -> Plan blockierte sich
        # selbst). Whitelist statt Existenzpruefung: nur Felder, deren
        # Auto-Korrektur unbedenklich ist.
        #
        # Listen-Felder (depends_on) werden als DIFF angewandt: alle Fixes eines
        # Laufs wurden gegen den Ausgangsstand berechnet, ein direktes Zuweisen
        # liess den letzten Fix die Korrekturen der anderen ueberschreiben —
        # bei zwei Phantom-Dependencies blieb eine stehen und der Plan blockte
        # erneut (Bughunt 2026-12-02, R13-08).
        for key, value in fix.items():
            if key not in APPLYABLE_FIX_KEYS:
                continue
            current = task.get(key)
            if isinstance(value, list) and isinstance(current, list):
                base = (plan_tasks.get(tid) or {}).get(key)
                if not isinstance(base, list):
                    base = current
                removed = [item for item in base if item not in value]
                task[key] = [item for item in current if item not in removed]
            else:
                task[key] = value

    return updated
