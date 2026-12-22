"""
plan_follow plugin — Hermes Plugin for plan creation, execution enforcement,
and cross-session plan persistence via the local fts5-Memory plugin.

Register via plugins.enabled: [agentiker_code_intel, plan_follow]
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes_cli.plugins import PluginContext

from . import (
    plan_core,  # noqa: F401
    plan_todo,
    plan_tools,
)
from .tools.descriptions import TOOL_DESCRIPTIONS

logger = logging.getLogger("plan_follow")

# Zentral definierte Review-Profile — nicht duplizieren!
VALID_REVIEW_PROFILES = ["none", "unit-test", "api-route", "ui-component", "security", "code-intel", "full"]
VALID_REVIEW_PROFILES_WITH_AUTO = ["auto"] + VALID_REVIEW_PROFILES


# Muss nach den VALID_REVIEW_PROFILES stehen: tools/schemas.py importiert sie aus
# diesem Modul (Zirkularitaet), daher E402.
from .tools.schemas import PER_TOOL_SCHEMAS  # noqa: E402

PLAN_TOOLS = [
    ("plan_create", plan_tools.plan_create_tool),
    ("plan_current", plan_tools.plan_current_tool),
    ("plan_complete", plan_tools.plan_complete_tool),
    ("plan_verify", plan_tools.plan_verify_tool),
    ("plan_status", plan_tools.plan_status_tool),
    ("plan_todo", plan_todo.plan_todo_tool),
    ("plan_update", plan_tools.plan_update_tool),
    ("plan_review", plan_tools.plan_review_tool),
    ("plan_auto_review", plan_tools.plan_auto_review_tool),
    ("plan_review_profiles", plan_tools.plan_review_profiles_tool),
    ("plan_review_save_result", plan_tools.plan_review_save_result_tool),
    ("plan_template", plan_tools.plan_template_tool),
    ("plan_suggest", plan_tools.plan_suggest_tool),
    ("plan_time", plan_tools.plan_time_tool),
    ("plan_simulate", plan_tools.plan_simulate_tool),
    ("plan_sync", plan_tools.plan_sync_tool),
    ("plan_decompose", plan_tools.plan_decompose_tool),
    ("plan_list", plan_tools.plan_list_tool),
    ("plan_abort", plan_tools.plan_abort_tool),
    ("plan_delete", plan_tools.plan_delete_tool),
    ("plan_select", plan_tools.plan_select_tool),
    ("plan_validate", plan_tools.plan_validate_tool),
    ("plan_duedate", plan_tools.plan_duedate_tool),
    ("plan_archive", plan_tools.plan_archive_tool),
    ("plan_restore", plan_tools.plan_restore_tool),
    ("plan_roadmap", plan_tools.plan_roadmap_handler),
    ("plan_session", plan_tools.plan_session_tool),
    ("plan_lock", plan_tools.plan_lock_tool),
    ("plan_notify", plan_tools.plan_notify_tool),
    ("plan_history", plan_tools.plan_history_tool),
    ("plan_git_init", plan_tools.plan_git_init_tool),
    ("plan_git_push", plan_tools.plan_git_push_tool),
    ("plan_git_status", plan_tools.plan_git_status_tool),
    ("plan_git_sync", plan_tools.plan_git_sync_tool),
    ("plan_git_stash", plan_tools.plan_git_stash_tool),
    ("plan_git_branch", plan_tools.plan_git_branch_tool),
    ("plan_git_tag", plan_tools.plan_git_tag_tool),
    ("plan_pr_create", plan_tools.plan_pr_create_tool),
    ("plan_coord_cleanup", plan_tools.plan_coord_cleanup_tool),
    ("plan_search", plan_tools.plan_search_tool),
    ("plan_diff", plan_tools.plan_diff_tool),
    ("plan_export", plan_tools.plan_export_tool),
]



# Tools, die ohne Bridge direkt im Tool-Set liegen sollen. Sie sind der
# Hot-Path jeder Plan-Abarbeitung; der Rest (42 plan_*-Eintraege) bleibt deferred.
# 2026-11-18: 5 -> 3. plan_update/plan_status sind nicht im Loop (der ist
# create -> current -> complete) und kommen ueber die Bridge.
EAGER_TOOLS = ("plan_create", "plan_current", "plan_complete")


def _mark_tools_eager() -> None:
    """Traegt die Hot-Path-Tools in Hermes' Core-Liste ein (macht sie eager).

    Hintergrund: ``tools/tool_search.py::is_deferrable_tool_name()`` behaelt ein
    Tool nur dann eager, wenn es in ``toolsets._HERMES_CORE_TOOLS`` steht. Plugin-
    Tools stehen dort nie — ohne diesen Eintrag ist ``plan_create`` ausschliesslich
    ueber die Bridge (``tool_describe`` + ``tool_call``) erreichbar, was pro
    Plan-Erstellung zwei Extra-Turns und eine Fehlerquelle kostet.

    Die 3 Tools kosten gemessen 6.698 Zeichen Schema ≈ 1.674 Tokens pro Turn
    (davon plan_create 2.454 = 37 %; vor der Kuerzung waren es 6.713 = 75 %).
    Bewusst nur diese: die restlichen 36 (u.a. plan_roadmap mit ~1.296 Tokens
    allein) bleiben deferred. Messung: ``scripts/tool_schema_audit.py .``.

    Fail-open: Aendert eine kuenftige Hermes-Version die Interna, bleibt es beim
    bisherigen Deferral — es gibt keinen Crash und keinen Startabbruch. Die
    Plattform-Bundles (``toolsets.TOOLSETS``) sind beim Import bereits gebaut und
    werden durch den Append nicht veraendert.

    Bekannter Nebeneffekt: das GUI-Plugin-Panel leitet die Tools eines Plugins als
    ``tools_registered - _HERMES_CORE_TOOLS`` ab. Die 5 Hot-Path-Tools zaehlen dort
    deshalb als "builtin" und erscheinen nicht mehr unter plan_follow (die uebrigen
    34 bleiben zuordenbar). Bewusst akzeptiert.
    """
    try:
        import os

        if os.environ.get("HERMES_PLUGIN_HOST_PROCESS") == "1":
            # Im Plugin-Host-Prozess laeuft eine eigene Kopie der Core-Module: der Append erreicht
            # Hermes nie, die Tools bleiben dort deferred. Klar sagen statt still wirkungslos.
            logger.warning(
                "plan_follow: die eager-Markierung wirkt im Plugin-Host nicht "
                "(plugins.isolation: host) — %s sind dort nur ueber die Tool-Bridge erreichbar",
                ", ".join(EAGER_TOOLS),
            )
            return
        import toolsets  # type: ignore[import-not-found]

        core = getattr(toolsets, "_HERMES_CORE_TOOLS", None)
        if not isinstance(core, (list, tuple, set, frozenset)):
            logger.warning(
                "plan_follow: _HERMES_CORE_TOOLS hat unerwarteten Typ %s — Tools bleiben deferred",
                type(core).__name__,
            )
            return
        if not isinstance(core, list):
            # tuple/frozenset: in eine Liste kopieren und zurueckschreiben.
            core = list(core)
            try:
                toolsets._HERMES_CORE_TOOLS = core
            except Exception as e:  # pragma: no cover
                logger.warning(
                    "plan_follow: _HERMES_CORE_TOOLS nicht schreibbar (%s) — Tools bleiben deferred", e
                )
                return
        added = [name for name in EAGER_TOOLS if name not in core]
        core.extend(added)
        logger.info(
            "plan_follow: %d tools eager (%s)", len(added), ", ".join(added) or "keine"
        )
    except Exception as e:  # pragma: no cover - nur bei Hermes-Interna-Aenderung
        logger.warning(
            "plan_follow: eager-Markierung fehlgeschlagen (Tools bleiben deferred): %s", e
        )


def _register_tools(ctx: PluginContext) -> None:
    """Register all plan tools.

    Schema-Fix: PER_TOOL_SCHEMAS hat ``type/properties/required`` auf
    Top-Level (JSON-Schema-Stil), aber das OpenAI-Format braucht diese
    Felder unter ``parameters``.  Ohne den Wrapper ersetzt
    ``sanitize_tool_schemas()`` die Parameters durch ``{}`` — das Model
    sieht dann keine Parameter und sendet leere/toolche Arguments.
    """
    for name, handler in PLAN_TOOLS:
        raw = PER_TOOL_SCHEMAS.get(name, {})
        # Wrap into OpenAI function-call format if needed
        if "parameters" not in raw and "properties" in raw:
            schema = {
                "name": name,
                "description": TOOL_DESCRIPTIONS.get(name, ""),
                "parameters": {
                    "type": raw.get("type", "object"),
                    "properties": raw.get("properties", {}),
                    **({"required": raw["required"]} if "required" in raw else {}),
                },
            }
        else:
            schema = raw
        ctx.register_tool(
            name=name,
            toolset="plan_follow",
            schema=schema,
            handler=handler,
            description=TOOL_DESCRIPTIONS.get(name, ""),
        )

    # Stage-Gate-Tool (Phase 2: aus dem frueheren agentiker-stage-Plugin uebernommen).
    # Schema/Handler bringen ihr eigenes OpenAI-Format mit (STAGE_SCHEMA).
    from .plan_stage.tool import STAGE_SCHEMA, stage_tool

    ctx.register_tool(
        name="stage",
        toolset="plan_follow",
        schema=STAGE_SCHEMA,
        handler=stage_tool,
        description="Stage-Gate fuer Code-Aufgaben: Stufen-State, Gates, Briefing, Evidence",
    )
    logger.info("plan_follow: %d tools registered", len(PLAN_TOOLS) + 1)


def _valid_hook_names() -> set:
    """Namen der in dieser Hermes-Installation gueltigen Hooks (leer = unbekannt).

    Liest das ``VALID_HOOKS``-Literal per AST aus ``hermes_cli/plugins.py`` statt
    es zu importieren: ein Import privater Hermes-Interna bricht bei jedem
    Release (und der Plugin-Validator warnt dafuer). Faellt die Analyse aus, ist
    das Ergebnis leer — dann wird nicht validiert (fail-open, wie vorher).
    """
    try:
        import ast
        import os as _os

        hermes_home = Path(_os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
        candidates = [
            Path(__file__).resolve().parents[2] / "hermes-agent" / "hermes_cli" / "plugins.py",
            hermes_home / "hermes-agent" / "hermes_cli" / "plugins.py",
        ]

        for candidate in candidates:
            if not candidate.is_file():
                continue
            tree = ast.parse(candidate.read_text(encoding="utf-8", errors="replace"))
            for node in tree.body:
                targets: list = []
                value = None
                if isinstance(node, ast.Assign):
                    targets, value = node.targets, node.value
                elif isinstance(node, ast.AnnAssign):
                    targets, value = [node.target], node.value
                if not any(isinstance(t, ast.Name) and t.id == "VALID_HOOKS" for t in targets):
                    continue
                if isinstance(value, (ast.Set, ast.List, ast.Tuple)):
                    return {
                        elt.value for elt in value.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    }
        return set()
    except Exception:
        return set()


# Wird bei jedem Plugin-Load gefuellt; Health-Check und Tests pruefen darauf.
HOOK_REGISTRATION_ERRORS: list[str] = []


def _register_hooks(ctx: PluginContext) -> None:
    """Register hooks for task injection, logging, and session lifecycle.

    Hook-Namen werden gegen die Hermes-VALID_HOOKS-Liste geprueft. Vor v0.5.32
    verschluckte ein ``except Exception`` den falschen Namen ``session_end`` —
    der Hook wurde bei jeder Session stillschweigend nicht ausgefuehrt und bei
    jedem Load nur mit einer WARNING quittiert.
    """
    from .plan_hooks import (
        on_post_tool_call,
        on_pre_llm_call,
        on_pre_verify,
        on_session_end,
        on_session_finalize,
        on_subagent_stop,
    )

    hook_pairs = [
        ("pre_llm_call", on_pre_llm_call),
        ("post_tool_call", on_post_tool_call),
        # on_session_end feuert am Ende JEDES Turns -> nur Turn-Cache leeren.
        ("on_session_end", on_session_end),
        # Echte Session-Grenze -> Plan sichern, Locks frei, Session abmelden.
        ("on_session_finalize", on_session_finalize),
        # p2e: Stage-Hooks laufen ueber plan_hooks-Wrapper (ein Handler je Event);
        # plan_hooks delegiert an plan_stage.hooks (Banner nur ohne Plan, Nudge,
        # Stale-Markierung, REVIEW.md-Nonce).
        ("pre_verify", on_pre_verify),
        ("subagent_stop", on_subagent_stop),
    ]
    valid = _valid_hook_names()
    HOOK_REGISTRATION_ERRORS.clear()

    for name, callback in hook_pairs:
        if valid and name not in valid:
            msg = (
                f"Hook '{name}' ist in dieser Hermes-Version unbekannt "
                f"({len(valid)} gueltige Hooks) — Hook wird nicht registriert."
            )
            HOOK_REGISTRATION_ERRORS.append(msg)
            logger.error("plan_follow: %s", msg)
            continue
        ctx.register_hook(name, callback)

    registered = len(hook_pairs) - len(HOOK_REGISTRATION_ERRORS)
    if HOOK_REGISTRATION_ERRORS:
        logger.error(
            "plan_follow: %d/%d hooks registriert (%d ungueltig)",
            registered, len(hook_pairs), len(HOOK_REGISTRATION_ERRORS),
        )
    else:
        logger.info(
            "plan_follow: %d hooks registriert (pre_llm_call, post_tool_call, on_session_end, on_session_finalize, pre_verify, subagent_stop)",
            registered,
        )


def _register_skill(ctx: PluginContext) -> None:
    """Register the companion skill.

    Vor v0.5.32 wurde hier ausschliesslich ``skills/plan-follow.md`` geprueft —
    die Datei heisst real ``skills/SKILL.md``. Folge: der Companion-Skill wurde
    bei jedem Load stillschweigend NICHT registriert (kein Warning, kein Fehler).
    """
    skill_dir = Path(__file__).parent / "skills"
    skill_path = next(
        (p for p in (skill_dir / "SKILL.md", skill_dir / "plan-follow.md") if p.exists()),
        None,
    )
    if skill_path is None:
        logger.error(
            "plan_follow: Companion-Skill nicht gefunden in %s (erwartet SKILL.md)", skill_dir
        )
        return

    ctx.register_skill(
        name="plan-follow",
        path=skill_path,
        description="Plan-Follow: task enforcement via plan_create/current/complete/verify/status/todo/update tools",
    )
    logger.info("plan_follow: Companion-Skill registriert (%s)", skill_path.name)


def _inject_steering_hints() -> None:
    """Add usage hints to existing tool descriptions (like code_intel does).

    Das Builtin heisst ``todo_list`` (Toolset ``todo``); ein Tool ``todo`` gibt es
    nicht mehr, ein Deregister waere ein No-op mit irrefuehrender Logzeile.
    """
    try:
        from tools.registry import registry

        hints = [
            ("plan_create", "\n\nAfter creating a plan, call plan_current() to see the first task. Complete tasks in order: plan_complete(task_id) when done, then plan_current() shows the next one."),
        ]
        for tool_name, hint_text in hints:
            entry = registry.get_entry(tool_name)
            if entry and "description" in entry.schema and hint_text not in entry.schema.get("description", ""):
                entry.schema["description"] = entry.schema.get("description", "") + hint_text
    except ImportError:
        logger.warning("plan_follow: could not import tools.registry — steering hints skipped")
    except Exception as e:
        logger.warning("plan_follow: steering hints failed: %s", e)


def _register_peer_review_profile(ctx: PluginContext) -> None:
    """Profil ``peer-reviewer`` bei Laden/Installation anlegen (0.6.17, idempotent).

    Modell/Provider: Settings ``peer_review.model`` / ``peer_review.provider``
    (Dashboard: Settings -> Plugins -> plan_follow) ueber ``ctx.get_config``;
    leer = Host-Standard. Existiert das Profil schon, bleibt es unangetastet.
    Best effort: ein Fehler hier darf das Plugin nie am Laden hindern.
    """
    try:
        from .peer_review_profile import ensure_peer_review_profile, setup_disabled

        if setup_disabled():
            return
        model = provider = ""
        try:
            model = str(ctx.get_config("peer_review.model", default="") or "").strip()
            provider = str(ctx.get_config("peer_review.provider", default="") or "").strip()
        except Exception as e:
            logger.debug("plan_follow: ctx.get_config nicht verfuegbar (%s)", e)
        result = ensure_peer_review_profile(
            Path(__file__).parent, model=model, provider=provider
        )
        status = result.get("status")
        if status == "installed":
            logger.info(
                "plan_follow: Profil peer-reviewer angelegt (%s; Modell %s, Provider %s)",
                result.get("profile_dir"), result.get("model") or "—", result.get("provider") or "—",
            )
        elif status not in ("already_exists", "no_distribution"):
            logger.warning("plan_follow: Profil peer-reviewer nicht angelegt: %s", result.get("error"))
    except Exception as e:  # pragma: no cover - darf register nie brechen
        logger.debug("plan_follow: peer-reviewer-Profil-Setup uebersprungen: %s", e)


def register(ctx: PluginContext) -> None:
    """Plugin entry point."""
    _mark_tools_eager()
    _register_tools(ctx)
    _register_hooks(ctx)
    _register_skill(ctx)
    _register_peer_review_profile(ctx)
    _inject_steering_hints()
    logger.info("plan_follow plugin registered successfully")
