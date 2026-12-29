"""mcp_server.py — MCP Server für plan_follow Plugin.

Ermöglicht externen Tools (Cursor, Claude Code, etc.) Zugriff auf
plan_follow Pläne via Model Context Protocol (MCP).

Usage (Bughunt R15-C16: der Aufrufweg in der Doku war nicht copy-paste-fähig):
    # direkt — funktioniert immer, ohne PYTHONPATH/cwd-Tricks
    python3 "$HOME/.hermes/plugins/plan_follow/mcp_server.py" --transport stdio

    # als Modul, wenn das Plugin-Verzeichnis im Importpfad liegt
    PYTHONPATH="$HOME/.hermes/plugins" python3 -m plan_follow.mcp_server

    # Oder via systemd: systemctl --user start plan-mcp.service

Tools:
    - list_plans: Alle Pläne auflisten
    - get_plan: Details eines Plans abrufen (inkl. stage/gates/stale des current_task)
    - get_active_plan: Aktiven Plan mit aktuellem Task abrufen (inkl. Stage)
    - stage_status: Stage-Fortschritt (Stufe, Gate, stale) je Task
    - create_plan_from_mcp: Neuen Plan erstellen (minimal)
    - set_plan_status: Task-Status setzen

Protokoll (Bughunt 2026-11-22, P2-6/P3-4): Die Methodennamen sind
``tools/list`` und ``tools/call`` nach MCP-Spec, jede Antwort trägt
``"jsonrpc": "2.0"``, und **beide Transporte** nutzen dieselbe
Tool-Liste und denselben Dispatcher — bis 0.5.42 listete stdio 5 Tools,
HTTP nur 3, und beide antworteten nur auf die Nicht-Spec-Namen
``list_tools``/``call_tool`` (ein echter Client sah 0 Tools). Die alten
Namen bleiben als Alias akzeptiert.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(name)s [%(levelname)s] %(message)s")
logger = logging.getLogger("plan-mcp")

MCP_PROTOCOL_VERSION = "2025-03-26"

# Nicht-Spec-Namen aus <= 0.5.42 weiter bedienen, damit bestehende Clients
# nicht mit einem Schlag nichts mehr sehen.
METHOD_ALIASES = {
    "list_tools": "tools/list",
    "call_tool": "tools/call",
}


def _get_core():
    """Lazy import plan_core to avoid circular imports on plugin load."""
    from . import plan_core  # noqa: F811
    return plan_core


def _restore_index_anchor(base_mod, plan_id, goal, since) -> None:
    """plans_index-Anker auf den vorherigen Stand zuruecksetzen (R18-B3, best effort)."""
    try:
        with base_mod.plans_index_lock():
            idx = base_mod._load_plans_index()
            if (
                str(idx.get("active_plan_id") or "") == str(plan_id)
                and idx.get("active_goal") == goal
                and idx.get("active_since") == since
            ):
                return
            idx["active_plan_id"] = plan_id
            idx["active_goal"] = goal
            idx["active_since"] = since
            base_mod._write_json_atomic(base_mod.resolve_plans_index(), idx)
    except Exception:  # noqa: BLE001 — Anzeige-/Recovery-Anker, best effort
        logger.debug("plans_index-Anker nicht wiederherstellbar", exc_info=True)


def _save_plan_keeping_active(pc, plan: dict, expected_sig, plan_id: str) -> None:
    """Plan schreiben, ohne den aktiven Plan des Prozesses umzubiegen (R18-B3).

    Ein Statuswechsel in einem FREMDEN Plan ist ein Update, kein plan_select:
    ``_save_plan`` setzt sonst STATE.active_plan* und den plans_index-Anker auf
    den geschriebenen Plan (dieselbe Regel wie mutate_task seit 0.6.9).
    """
    from .tools import base as _base
    from .tools.state import STATE

    fremd = bool(plan_id) and str(plan_id) != str(STATE.active_plan_id or "")
    vor_state = (
        (STATE.active_plan, STATE.active_plan_id, STATE.active_plan_sig) if fremd else None
    )
    vor_anker = None
    if fremd:
        try:
            idx = _base._load_plans_index()
            if str(idx.get("active_plan_id") or "") == str(STATE.active_plan_id or ""):
                vor_anker = (
                    idx.get("active_plan_id"),
                    idx.get("active_goal"),
                    idx.get("active_since"),
                )
        except Exception:  # noqa: BLE001 — Anker-Restore ist best effort
            vor_anker = None
    try:
        pc._save_plan(plan, expected_sig=expected_sig)
    finally:
        if vor_state is not None:
            STATE.active_plan, STATE.active_plan_id, STATE.active_plan_sig = vor_state
        if vor_anker is not None:
            _restore_index_anchor(_base, *vor_anker)


# Statuswerte fuer set_plan_status. ``completed`` und ``aborted`` haben eigene
# Zweige; alles andere muss hier stehen, sonst schreibt das Tool beliebige
# Strings in die Plan-Datei (Bughunt R15-C10).
_MCP_TASK_STATUSES = {"pending", "in_progress", "blocked", "cancelled"}


def _plugin_version() -> str:
    """Version aus der VERSION-Datei — kein hartkodierter Drift zum Plugin."""
    try:
        return (Path(__file__).resolve().parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


# ─── MCP Tool Implementations ─────────────────────────────────────────────────


def _stage_detail(plan_id: str | None, task_id: str) -> tuple[dict | None, str | None]:
    """(Stage-Summary, Fehlertext) eines Tasks.

    Summary = stage_summary + ``gates`` (Status je Stufe) + ``next``. Fehlertext
    ist gesetzt, wenn ein Stage-State existiert, aber nicht lesbar/gueltig ist
    (StageBridgeError) — Programmfehler propagieren bewusst.
    """
    try:
        from . import plan_stage_bridge as bridge
    except Exception as exc:  # kein Stage-Modul im Prozess
        logger.warning("stage: plan_stage_bridge nicht importierbar: %s", exc)
        return None, None
    try:
        state = bridge.read_stage_state(plan_id or None, task_id)
    except (bridge.StageBridgeError, ValueError) as exc:  # ValueError inkl. UnicodeDecodeError
        logger.warning("stage: State %s/%s nicht lesbar: %s", plan_id, task_id, exc)
        return None, str(exc)
    if not state:
        return None, None
    try:
        summary = dict(bridge.stage_summary(state))
        gates = state.get("gates") or {}
        if not isinstance(gates, dict):
            raise ValueError(f"gates ist kein Objekt ({type(gates).__name__})")
        summary["gates"] = {
            str(name): (entry.get("status") if isinstance(entry, dict) else None)
            for name, entry in gates.items()
        }
        summary["next"] = bridge.next_step(state)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        logger.warning("stage: State %s/%s semantisch kaputt: %s", plan_id, task_id, exc)
        return None, f"State semantisch kaputt: {exc}"
    return summary, None


def _stage_summary_for(plan_id: str | None, task_id: str) -> dict | None:
    """Kompakte Stage-Auswertung eines Tasks (None ohne State oder bei Korruption)."""
    return _stage_detail(plan_id, task_id)[0]


def stage_status(plan_id: str = "", task_id: str = "") -> str:
    """Stage-Fortschritt (Stufe, Gate, stale) fuer Tasks eines Plans.

    Ohne task_id: alle Tasks des Plans, die einen Stage-State haben.
    """
    try:
        pc = _get_core()
        plan = pc._load_plan(plan_id) if plan_id else pc._get_active_plan()
        if not plan:
            return json.dumps({"success": False, "error": "Plan not found"})
        pid = str(plan.get("plan_id") or plan_id or "")
        tasks = plan.get("tasks", {}) or {}
        if task_id:
            if task_id not in tasks:
                return json.dumps({"success": False, "error": f"Task '{task_id}' not found in plan"})
            ids = [task_id]
        else:
            ids = list(tasks.keys())
        out: dict[str, dict] = {}
        errors: dict[str, str] = {}
        for tid in ids:
            info, err = _stage_detail(pid or None, str(tid))
            if err:
                errors[str(tid)] = err
            elif info is not None:
                out[str(tid)] = info
        payload: dict = {
            "success": True,
            "plan_id": pid,
            "current_task": plan.get("current_task"),
            "stage": out,
        }
        if errors:
            payload["errors"] = errors
        return json.dumps(payload, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def list_plans(include_archived: bool = False) -> str:
    """List all plans.

    Args:
        include_archived: Whether to include archived plans.

    Returns:
        JSON string with plan list.
    """
    try:
        pc = _get_core()
        plans = pc.list_plans(include_archived=include_archived)
        return json.dumps({"success": True, "plans": plans}, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def get_plan(plan_id: str) -> str:
    """Get a plan by ID.

    Args:
        plan_id: The plan ID to retrieve.

    Returns:
        JSON string with plan details.
    """
    try:
        pc = _get_core()
        plan = pc._load_plan(plan_id)
        if not plan:
            return json.dumps({"success": False, "error": f"Plan '{plan_id}' not found"})
        # Sanitize: remove full task bodies for token efficiency
        summary = {
            "plan_id": plan["plan_id"],
            "goal": plan.get("goal", ""),
            "created": plan.get("created", ""),
            "current_task": plan.get("current_task"),
            "task_count": len(plan.get("tasks", {})),
            "status_summary": _summarize_status(plan.get("tasks", {})),
        }
        current_id = plan.get("current_task")
        summary["stage"] = (
            _stage_summary_for(plan["plan_id"], str(current_id)) if current_id else None
        )
        return json.dumps({"success": True, "plan": summary}, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def get_active_plan() -> str:
    """Get the currently active plan with current task.

    Returns:
        JSON string with active plan details and current task info.
    """
    try:
        pc = _get_core()
        plan = pc._get_active_plan()
        if not plan:
            return json.dumps({"success": False, "error": "No active plan"})
        current = pc.get_current_task()
        result = {
            "plan_id": plan["plan_id"],
            "goal": plan.get("goal", ""),
            "current_task": current,
            "task_count": len(plan.get("tasks", {})),
            "status_summary": _summarize_status(plan.get("tasks", {})),
        }
        current_id = plan.get("current_task")
        result["stage"] = (
            _stage_summary_for(plan["plan_id"], str(current_id)) if current_id else None
        )
        return json.dumps({"success": True, "plan": result}, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def create_plan_from_mcp(goal: str, template: str = "fix", tasks: list = None) -> str:
    """Create a new plan via MCP.

    Args:
        goal: The plan goal.
        template: Template name (default: fix).
        tasks: Optional custom task list (for multi template).

    Returns:
        JSON string with created plan info.

    ``plan_create_tool`` liefert einen gerenderten String; bis 0.5.54 wurde
    daraus unbesehen ``success: True`` — auch bei Template-Fehler oder
    blockiertem Peer-Review (Bughunt R15-C10). Erfolg wird jetzt am Zustand
    gemessen (neuer Plan auf Platte), nicht an der Existenz eines Strings.
    """
    try:
        from .plan_tools import plan_create_tool

        pc = _get_core()
        before = {
            str(p.get("plan_id")) for p in (pc.list_plans(include_archived=False) or [])
            if isinstance(p, dict) and p.get("plan_id")
        }
        args = {"goal": goal, "template": template}
        if tasks:
            args["params"] = {"tasks": tasks}
            args["template"] = "multi"
        result = plan_create_tool(args)
        after = {
            str(p.get("plan_id")) for p in (pc.list_plans(include_archived=False) or [])
            if isinstance(p, dict) and p.get("plan_id")
        }
        created = sorted(after - before)
        if not created:
            return json.dumps({
                "success": False,
                "error": "Plan wurde nicht erstellt (Template-Fehler, Kollision oder "
                         "blockiertes Peer-Review).",
                "result": str(result),
            }, indent=2)
        return json.dumps({
            "success": True,
            "plan_id": created[0],
            "result": str(result),
        }, indent=2)
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def set_plan_status(task_id: str, status: str, plan_id: str = "") -> str:
    """Set a task's status.

    Mit ``plan_id`` wird in GENAU diesem Plan gearbeitet (Bughunt 2026-11-22,
    P2-7): bis 0.5.42 prüfte der Aufruf den genannten Plan, rief aber
    ``complete_task`` auf dem aktiven — der falsche Plan wurde vollendet. Der
    genannte Plan wird dafür aktiviert.

    Args:
        task_id: Task ID.
        status: New status (completed, aborted, pending).
        plan_id: Plan ID (defaults to active plan).

    Returns:
        JSON string with result.
    """
    try:
        pc = _get_core()
        sig_vor = None
        if plan_id:
            # R17-C1: Vergleichsbasis VOR dem Laden. Ohne expected_sig saehe
            # _save_plan_locked nur STATE.active_plan_id (ein anderer Plan) und
            # ueberschriebe fremde Parallel-Updates ohne Konfliktpruefung.
            from .tools.base import _plan_disk_signature

            sig_vor = _plan_disk_signature(str(plan_id))
        plan = pc._load_plan(plan_id) if plan_id else pc._get_active_plan()
        if not plan:
            return json.dumps({"success": False, "error": "Plan not found"})
        if task_id not in plan.get("tasks", {}):
            return json.dumps({"success": False, "error": f"Task '{task_id}' not found in plan"})

        if status == "completed":
            if plan_id:
                active = pc._get_active_plan()
                if not active or str(active.get("plan_id")) != str(plan.get("plan_id")):
                    if not pc.set_active_plan(plan_id):
                        return json.dumps({
                            "success": False,
                            "error": f"Plan '{plan_id}' konnte nicht aktiviert werden",
                        })
            result = pc.complete_task(task_id)
            # complete_task liefert dict mit status/message; ein Fehlschlag
            # (falscher Task, Gate) darf nicht als success:true gehen
            # (Bughunt R15-C10).
            ok = isinstance(result, dict) and str(result.get("status")) in (
                "completed", "already_completed")
            if not ok:
                return json.dumps({
                    "success": False,
                    "plan_id": plan.get("plan_id"),
                    "status": (result or {}).get("status") if isinstance(result, dict) else None,
                    "error": ((result or {}).get("message") if isinstance(result, dict) else None)
                             or "complete_task fehlgeschlagen",
                    "result": str(result),
                }, indent=2)
            return json.dumps({
                "success": True,
                "plan_id": plan.get("plan_id"),
                "result": str(result),
            }, indent=2)
        elif status == "aborted":
            plan["tasks"][task_id]["status"] = "aborted"
            _save_plan_keeping_active(pc, plan, sig_vor, plan_id)
            return json.dumps({"success": True, "plan_id": plan.get("plan_id"),
                               "result": f"Task '{task_id}' aborted"})
        elif status in _MCP_TASK_STATUSES:
            plan["tasks"][task_id]["status"] = status
            _save_plan_keeping_active(pc, plan, sig_vor, plan_id)
            return json.dumps({"success": True, "plan_id": plan.get("plan_id"),
                               "result": f"Task '{task_id}' set to '{status}'"})
        else:
            return json.dumps({
                "success": False,
                "error": f"Unbekannter Status '{status}'. Erlaubt: "
                         + ", ".join(sorted(_MCP_TASK_STATUSES | {"aborted", "completed"})),
            })
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})


def _summarize_status(tasks: dict) -> dict:
    """Summarize task status counts."""
    counts = {}
    for tid, t in tasks.items():
        s = t.get("status", "unknown")
        counts[s] = counts.get(s, 0) + 1
    return counts


# ─── Protocol layer (ein Dispatcher für beide Transporte) ─────────────────────


def tool_definitions() -> list[dict]:
    """Die EINE Tool-Liste für stdio und HTTP."""
    return [
        {
            "name": "list_plans",
            "description": "List all plans",
            "inputSchema": {
                "type": "object",
                "properties": {"include_archived": {"type": "boolean", "default": False}},
            },
        },
        {
            "name": "get_plan",
            "description": "Get plan details by ID",
            "inputSchema": {
                "type": "object",
                "properties": {"plan_id": {"type": "string"}},
                "required": ["plan_id"],
            },
        },
        {
            "name": "get_active_plan",
            "description": "Get active plan with current task",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "stage_status",
            "description": "Stage progress (stage, gate, stale) of a plan's tasks",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "plan_id": {"type": "string"},
                    "task_id": {"type": "string"},
                },
            },
        },
        {
            "name": "create_plan_from_mcp",
            "description": "Create a new plan",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "template": {"type": "string", "default": "fix"},
                    "tasks": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["goal"],
            },
        },
        {
            "name": "set_plan_status",
            "description": "Set a task's status (completed, aborted, pending)",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["completed", "aborted", "pending"]},
                    "plan_id": {"type": "string"},
                },
                "required": ["task_id", "status"],
            },
        },
    ]


_TOOL_HANDLERS = {
    "list_plans": lambda a: list_plans(**a),
    "get_plan": lambda a: get_plan(**a),
    "get_active_plan": lambda a: get_active_plan(),
    "stage_status": lambda a: stage_status(**a),
    "create_plan_from_mcp": lambda a: create_plan_from_mcp(**a),
    "set_plan_status": lambda a: set_plan_status(**a),
}


def handle_request(request: dict | list) -> dict | list | None:
    """JSON-RPC-Dispatch für beide Transporte.

    Antwortet auf ``initialize``, ``tools/list``, ``tools/call`` (Spec-Namen)
    und — als Alias — auf ``list_tools``/``call_tool``. Jede Antwort trägt
    ``jsonrpc: "2.0"``; ein Client, der das Feld nicht findet, wertet die
    Antwort sonst als ungültig und sieht 0 Tools.

    R18-B7: JSON-RPC-Batch (Array) wird elementweise dispatcht; Antworten auf
    Notifications (None) entfallen, ein leerer Batch ist -32600. Nicht-dict/list
    (z.B. Zahl/String) ist -32600 statt AttributeError.
    """
    if isinstance(request, list):
        if not request:
            return {
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request: empty batch"},
            }
        responses: list = []
        for item in request:
            if not isinstance(item, dict):
                responses.append({
                    "jsonrpc": "2.0", "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                })
                continue
            resp = handle_request(item)
            if resp is not None:
                responses.append(resp)
        return responses or None
    if not isinstance(request, dict):
        return {
            "jsonrpc": "2.0", "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    method = str(request.get("method", "") or "")
    method = METHOD_ALIASES.get(method, method)
    params = request.get("params") or {}
    # JSON-RPC 2.0: fehlt ``id``, ist die Nachricht eine Notification — darauf
    # wird nicht geantwortet. ``request.get("id", 0)`` erzeugte eine Antwort mit
    # id 0, die strikte MCP-Clients verwerfen (Bughunt R16-C10).
    is_notification = "id" not in request
    req_id = request.get("id")

    def _error_response(code: int, message: str):
        # R17-C11: JSON-RPC-Notifications (kein id) duerfen NICHT beantwortet
        # werden — auch Fehler nicht (sonst verwirft der Client sie).
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        result = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "plan-follow-mcp", "version": _plugin_version()},
        }
    elif method == "tools/list":
        result = {"tools": tool_definitions()}
    elif method == "tools/call":
        tool_name = str(params.get("name", "") or "")
        tool_args = params.get("arguments") or {}
        handler = _TOOL_HANDLERS.get(tool_name)
        if handler is None:
            return _error_response(-32602, f"Unknown tool: {tool_name}")
        if not isinstance(tool_args, dict):
            return _error_response(
                -32602, f"Invalid arguments for {tool_name}: object expected"
            )
        # Die Handler sind ``lambda a: fn(**a)`` — ein unbekanntes oder falsch
        # typisiertes Argument wuerde als TypeError entweichen und den
        # stdio-Server toeten (Bughunt R14, P1). Der HTTP-Zweig fing das schon
        # ab, der stdio-Zweig nicht: pro Aufruf eine JSON-RPC-Fehlerantwort.
        try:
            text = handler(tool_args)
        except TypeError as e:
            return _error_response(-32602, f"Invalid arguments for {tool_name}: {e}")
        except Exception as e:  # noqa: BLE001 — Fehler gehoert in die Antwort, nicht in den Prozess
            logger.exception("plan-mcp: tool %s failed", tool_name)
            return _error_response(-32603, f"{tool_name} failed: {e}")
        result = {"content": [{"type": "text", "text": text}]}
    elif method in ("notifications/initialized", "initialized", "ping"):
        result = {}
    else:
        return _error_response(-32601, f"Method not found: {method}")

    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


# ─── CLI / MCP Entry Point ────────────────────────────────────────────────────
# Der Server kann entweder via CLI (stdio MCP) oder als HTTP-Server laufen.


def run_stdio():
    """Run MCP server via stdio transport."""

    logger.info("plan-mcp: Starting stdio MCP server...")
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                break
            request = json.loads(line)
            response = handle_request(request)
            if response is not None:
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()
        except json.JSONDecodeError:
            # Parse-Fehler gehoert als -32700 zurueck: der HTTP-Zweig antwortet
            # so, stdio schwieg und ein Client wartete auf die Antwort
            # (Bughunt R16-C11).
            try:
                sys.stdout.write(json.dumps({
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }) + "\n")
                sys.stdout.flush()
            except Exception:
                pass
            continue
        except UnicodeDecodeError:
            continue
        except EOFError:
            break
        except KeyboardInterrupt:
            break
        except Exception as e:  # noqa: BLE001 — ein Aufruf darf den Server nie beenden
            logger.exception("plan-mcp: request failed")
            try:
                sys.stdout.write(json.dumps({
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32603, "message": f"Internal error: {e}"},
                }) + "\n")
                sys.stdout.flush()
            except Exception:
                pass
            continue

    logger.info("plan-mcp: Server stopped.")


def _handler_class():
    """HTTP-Handler-Klasse (Modul-Ebene statt Nested).

    Bis 0.5.42 war die Klasse lokal in ``run_http`` definiert; die Tests
    extrahierten sie per Zeilen-Slicing aus dem Quelltext — ein Test, der bei
    jeder Verschiebung bricht (Bughunt 2026-11-22, P3-4).
    """
    from http.server import BaseHTTPRequestHandler

    class MCPHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            status = 200
            try:
                response = handle_request(json.loads(body))
            except json.JSONDecodeError as e:
                response = {
                    "jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {e}"},
                }
            except Exception as e:  # noqa: BLE001 — Server darf nie abstürzen
                status = 500
                response = {
                    "jsonrpc": "2.0", "id": None,
                    "error": {"code": -32603, "message": f"Internal error: {e}"},
                }
            if response is None:
                # R18-B6: JSON-RPC-Notification (kein id) — Streamable HTTP
                # antwortet 202 Accepted ohne Body (vorher 200 + "null").
                self.send_response(202)
                self.end_headers()
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

        def log_message(self, format, *args):
            logger.debug("HTTP %s", format % args)

    return MCPHandler


def run_http(host: str = "127.0.0.1", port: int = 8123):
    """Run MCP server via HTTP transport (JSON-RPC over HTTP).

    Args:
        host: Bind address.
        port: Port number.
    """
    from http.server import HTTPServer

    server = HTTPServer((host, port), _handler_class())
    logger.info("plan-mcp: HTTP server on http://%s:%d", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("plan-mcp: HTTP server stopped.")
        server.server_close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="plan_follow MCP Server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                        help="Transport protocol (default: stdio)")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address")
    parser.add_argument("--port", type=int, default=8123, help="HTTP port")
    args = parser.parse_args()

    if args.transport == "http":
        run_http(args.host, args.port)
    else:
        run_stdio()
