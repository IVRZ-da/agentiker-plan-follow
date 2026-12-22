#!/usr/bin/env python3
"""README auto-generator for plan_follow — uses shared generate_readme_base.py.

Usage:
    python3 scripts/generate_readme.py          # update README.md in place
    python3 scripts/generate_readme.py --check  # exit 1 if README is stale
    python3 scripts/generate_readme.py --verbose  # show debug info
"""

import re
import sys
from pathlib import Path

BASE = Path.home() / ".hermes" / "scripts" / "generate_readme_base.py"
sys.path.insert(0, str(BASE.parent))
from generate_readme_base import ReadmeGenerator  # noqa: E402

PLUGIN_DIR = Path(__file__).resolve().parent.parent

# Tool categories based on __init__.py PLAN_TOOLS structure
TOOL_CATEGORIES = {
    "plan_lifecycle": "Plan Lifecycle — Create & Complete",
    "plan_status": "Status & Review — Track & Verify",
    "plan_management": "Plan Management — List, Select, Archive",
    "plan_validation": "Validation & Deadlines",
    "plan_roadmap": "Roadmap — Strategic Phases",
    "plan_git": "Git Integration — Branch, Commit, PR",
    "plan_cross_session": "Cross-Session — Locks, Notifications",
    "plan_sim": "Simulation — Critical Path & Parallel Groups",
    # stage wird nicht in PLAN_TOOLS registriert (plan_stage/tool.py, eigener
    # Handler), fehlte deshalb in der generierten Tabelle -> 42 statt 43.
    "plan_stage": "Plan Stage — Stage-Gate",
}

# Tools, die nicht in PLAN_TOOLS stehen (eigener Handler, eigene Registrierung).
EXTRA_TOOLS = ("stage",)

TOOL_CATEGORY_MAP = {
    # Lifecycle
    "plan_create": "plan_lifecycle",
    "plan_current": "plan_lifecycle",
    "plan_complete": "plan_lifecycle",
    "plan_abort": "plan_lifecycle",
    # Status & Review
    "plan_status": "plan_status",
    "plan_verify": "plan_status",
    "plan_update": "plan_status",
    "plan_review": "plan_status",
    "plan_auto_review": "plan_status",
    "plan_review_profiles": "plan_status",
    "plan_review_save_result": "plan_status",
    # Management
    "plan_list": "plan_management",
    "plan_search": "plan_management",
    "plan_admin": "plan_management",
    "plan_select": "plan_management",
    "plan_delete": "plan_management",
    "plan_archive": "plan_management",
    "plan_restore": "plan_management",
    # Validation
    "plan_validate": "plan_validation",
    "plan_duedate": "plan_validation",
    # Roadmap
    "plan_roadmap": "plan_roadmap",
    # Git
    "plan_git": "plan_git",
    # Cross-Session
    "plan_session": "plan_cross_session",
    "plan_lock": "plan_cross_session",
    "plan_notify": "plan_cross_session",
    "plan_coord_cleanup": "plan_cross_session",
    # Time & Sim
    "plan_simulate": "plan_sim",
    # Stage
    "stage": "plan_stage",
}


class PlanFollowReadmeGenerator(ReadmeGenerator):
    MCP_START = "<!-- PLAN_FOLLOW_MCP -->"
    MCP_END = "<!-- END PLAN_FOLLOW_MCP -->"
    MCP_SECTION = """<!-- PLAN_FOLLOW_MCP -->
## MCP-Server (optional, manuell)

Der Plugin enthaelt einen MCP-Server mit 6 Tools (`list_plans`, `get_plan`,
`get_active_plan`, `stage_status`, `create_plan_from_mcp`, `set_plan_status`).
Er wird **nicht** automatisch gestartet und ist in `~/.hermes/config.yaml` unter
`mcp_servers` nicht eingetragen.

```bash
# stdio (Default) — fuer Cursor / Claude Code / eigene MCP-Clients
python3 "$HOME/.hermes/plugins/plan_follow/mcp_server.py" --transport stdio

# HTTP (JSON-RPC, 127.0.0.1:8123)
python3 "$HOME/.hermes/plugins/plan_follow/mcp_server.py" --transport http --host 127.0.0.1 --port 8123
```

**Keine Authentifizierung** — der HTTP-Transport bindet nur an `127.0.0.1` und darf
nie oeffentlich exponiert werden. Die Tool-Flaeche ist bewusst klein (Lesen +
Plan anlegen + Task-Status setzen); Erweiterung erst bei konkretem Client-Bedarf.
<!-- END PLAN_FOLLOW_MCP -->"""

    def get_test_count(self) -> str:
        """Testzahl robust gegen die addopts (-n auto/xdist aendert die collect-Ausgabe).

        Seit 0.6.18 steht `-q -n auto --dist loadscope` in pyproject addopts. Die
        Basis-Methode ruft `pytest --collect-only -q` und parst "N tests collected" —
        mit xdist faellt diese Zeile weg und die README bekam "Tests: ?". Hier ohne
        addopts/xdist sammeln.
        """
        import os
        import subprocess

        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env["PYTHONPATH"] = str(self.plugin_dir.parent)
        try:
            r = subprocess.run(
                [sys.executable, "-m", "pytest", "tests/", "--collect-only", "-q",
                 "-p", "no:xdist", "-o", "addopts="],
                capture_output=True, text=True, timeout=120,
                cwd=str(self.plugin_dir), env=env,
            )
        except Exception:
            return "?"
        for line in (r.stdout or "").strip().splitlines():
            m = re.search(r"(\d+)\s+(?:tests?\s+)?(?:collected|selected)", line)
            if m:
                return m.group(1) + " tests"
        return "?"

    def update_readme(self) -> bool:
        """AUTO-Block + Kopfzeile (Zeile 5, Version/Tests-Badge) pflegen.

        Der Basis-Generator schreibt nur zwischen den README_AUTO-Markern; die
        Kopfzeile stand ausserhalb und driftete bei jedem Release (0.6.18-Release:
        noch "2699 tests · 0.6.17", von Hand nachgezogen).
        """
        changed = super().update_readme()
        header_changed = self._sync_header()
        mcp_changed = self._ensure_mcp_section()
        return changed or header_changed or mcp_changed

    def _ensure_mcp_section(self) -> bool:
        """MCP-Abschnitt idempotent hinter dem AUTO-Block pflegen.

        Marker nur als eigenstaendige Zeile zaehlen: der Changelog-Auszug im
        AUTO-Block zitiert ``<!-- PLAN_FOLLOW_MCP -->`` als Inline-Code. Ein
        naives ``text.index()`` traf dieses Zitat und zerschnitt den AUTO-Block
        (END-Marker + halber Changelog verloren, 0.8.7 -> 0.8.8 repariert).
        """
        path = self.readme_path
        text = path.read_text(encoding="utf-8")
        start_m = re.search(r"^" + re.escape(self.MCP_START) + r"[ \t]*$", text, re.MULTILINE)
        end_m = re.search(r"^" + re.escape(self.MCP_END) + r"[ \t]*$", text, re.MULTILINE)
        if start_m and end_m and end_m.start() > start_m.start():
            start, end = start_m.start(), end_m.end()
            if text[start:end] == self.MCP_SECTION:
                return False
            new_text = text[:start] + self.MCP_SECTION + text[end:]
        else:
            new_text = text.rstrip("\n") + "\n\n" + self.MCP_SECTION + "\n"
        path.write_text(new_text, encoding="utf-8")
        return True

    def _sync_header(self) -> bool:
        """Kopfzeile vor MARKER_START an Manifest/Templates/VERSION angleichen."""
        path = self.readme_path
        text = path.read_text(encoding="utf-8")
        idx = text.find(self.MARKER_START)
        head = text if idx < 0 else text[:idx]
        tools = len(self.get_tools())
        hooks = self._hook_count()
        templates = self._template_count()
        tests = self.get_test_count()
        version = self.get_version()
        new_head = re.sub(
            r"^> \d+ tools · \d+ hooks · \d+ templates · .*$",
            f"> {tools} tools · {hooks} hooks · {templates} templates · {tests} · {version}",
            head, count=1, flags=re.MULTILINE,
        )
        new_head = re.sub(
            r"version-[0-9A-Za-z.+-]+-blue\.svg", f"version-{version}-blue.svg", new_head
        )
        new_head = re.sub(
            r"tests-[^)\]\s]+-green\.svg",
            f"tests-{tests.replace(' ', '%20')}-green.svg",
            new_head,
        )
        if new_head == head:
            return False
        path.write_text(new_head + text[len(head):], encoding="utf-8")
        return True

    def _hook_count(self) -> int:
        """Anzahl Hooks aus plugin.yaml (provides_hooks = Wahrheit)."""
        try:
            import yaml

            manifest = yaml.safe_load((self.plugin_dir / "plugin.yaml").read_text(encoding="utf-8"))
            return len((manifest or {}).get("provides_hooks") or [])
        except Exception:
            return 0

    def _template_count(self) -> int:
        try:
            sys.path.insert(0, str(self.plugin_dir.parent))
            from plan_follow.plan_templates import BUILTIN_TEMPLATES

            return len(BUILTIN_TEMPLATES)
        except Exception:
            return 0

    def get_tools(self) -> list[dict]:
        """Extract tools from __init__.py PLAN_TOOLS + descriptions."""
        tools = []

        # Read descriptions from the separate descriptions module
        descs = self._read_descriptions()

        # Extract tool names from __init__.py PLAN_TOOLS list
        init_file = self.plugin_dir / "__init__.py"
        if init_file.exists():
            text = init_file.read_text("utf-8")
            # Find all tool names in the PLAN_TOOLS list (not imports)
            # Match only "plan_xxx" inside the PLAN_TOOLS = [...] definition
            plan_tools_match = re.search(r'PLAN_TOOLS\s*=\s*\[(.*?)\]', text, re.DOTALL)
            tool_names = re.findall(r'"plan_\w+"', plan_tools_match.group(1) if plan_tools_match else "")
            tool_names += [f'"{n}"' for n in EXTRA_TOOLS]

            for name in sorted(set(tool_names)):
                name = name.strip('"')
                cat_key = TOOL_CATEGORY_MAP.get(name, "plan_lifecycle")
                category = TOOL_CATEGORIES.get(cat_key, "Other")
                desc = descs.get(name) or self._extra_description(name)
                # Shorten descriptions: first sentence only, strip "Parameters:..."
                if "Parameters:" in desc:
                    desc = desc.split("Parameters:")[0].strip()
                if desc.endswith("."):
                    desc = desc
                else:
                    # Take first sentence
                    first_sent = desc.split(". ")[0] if ". " in desc else desc.split("\n")[0]
                    desc = (first_sent + ".") if not first_sent.endswith(".") else first_sent
                if len(desc) > 150:
                    desc = desc[:147] + "..."
                tools.append({"name": name, "description": desc, "category": category})

        return tools

    def _extra_description(self, name: str) -> str:
        """Beschreibung fuer Tools ohne Eintrag in tools/descriptions.py (z.B. stage)."""
        if name == "stage":
            try:
                sys.path.insert(0, str(self.plugin_dir.parent))
                from plan_follow.plan_stage.tool import STAGE_SCHEMA

                return str(STAGE_SCHEMA.get("description") or "—")
            except Exception:
                return "—"
        return "—"

    def _read_descriptions(self) -> dict[str, str]:
        """Read descriptions from tools/descriptions.py."""
        import ast

        descs_path = self.plugin_dir / "tools" / "descriptions.py"
        if not descs_path.exists():
            return {}

        # Try to import the descriptions module directly
        try:
            sys.path.insert(0, str(self.plugin_dir.parent))
            from plan_follow.tools.descriptions import TOOL_DESCRIPTIONS
            result = {}
            for k, v in TOOL_DESCRIPTIONS.items():
                result[k] = v if isinstance(v, str) else str(v)
            return result
        except Exception:
            # Fallback: parse via AST
            try:
                tree = ast.parse(descs_path.read_text("utf-8"))
                result = {}
                for node in ast.walk(tree):
                    if isinstance(node, ast.Assign) and hasattr(node.targets[0], 'id') and node.targets[0].id == 'TOOL_DESCRIPTIONS':
                        if isinstance(node.value, ast.Dict):
                            for k, v in zip(node.value.keys, node.value.values):
                                if isinstance(k, ast.Constant) and isinstance(v, (ast.Constant, ast.JoinedStr)):
                                    result[k.value] = ast.literal_eval(v) if isinstance(v, ast.Constant) else str(v)
                return result
            except Exception:
                return {}

    def get_profiles(self) -> list[dict]:
        """Return review profiles."""
        return [
            {"name": "none", "tool_count": "—", "description": "Kein Review (Default)"},
            {"name": "unit-test", "tool_count": "—", "description": "Tests + Coverage + Edge-Cases"},
            {"name": "api-route", "tool_count": "—", "description": "API-Routen: Validierung + Error-Handling + Security"},
            {"name": "ui-component", "tool_count": "—", "description": "React/UI: A11y + SSR + State + Forms + Mobile"},
            {"name": "security", "tool_count": "—", "description": "Secrets + Injection + XSS + Auth"},
            {"name": "full", "tool_count": "—", "description": "Alle Checks kombiniert"},
        ]

    def get_languages(self) -> list[str]:
        return []


if __name__ == "__main__":
    gen = PlanFollowReadmeGenerator(PLUGIN_DIR)
    sys.exit(gen.run())
