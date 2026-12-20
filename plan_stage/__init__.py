"""agentiker-stage — Stage-Gate Single-Agent (Stufen-State, Gates, Briefing, warn-Hooks)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes_cli.plugins import PluginContext

logger = logging.getLogger("stage")


def register(ctx: PluginContext) -> None:
    """Plugin entry point: ein Dispatcher-Tool + drei Hooks (warn-Modus)."""
    try:
        from .tool import STAGE_SCHEMA, stage_tool
        ctx.register_tool(
            "stage", "stage", STAGE_SCHEMA, stage_tool,
            description="Stage-Gate fuer Code-Aufgaben: Stufen-State, Gates, Briefing, Evidence",
        )
    except Exception as exc:
        logger.warning("stage: Tool nicht registrierbar: %s", exc)

    try:
        from . import hooks
        ctx.register_hook("pre_llm_call", hooks.on_pre_llm_call)
        ctx.register_hook("pre_verify", hooks.on_pre_verify)
        ctx.register_hook("post_tool_call", hooks.on_post_tool_call)
        ctx.register_hook("subagent_stop", hooks.on_subagent_stop)
    except Exception as exc:
        logger.warning("stage: Hooks nicht registrierbar: %s", exc)
