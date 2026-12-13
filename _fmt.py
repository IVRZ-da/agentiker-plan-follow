"""_fmt.py — Rich-basierte Formatierungs-Helper für plan_follow.

Nutzt `rich` (global installiert) für farbige, strukturierte Terminal-Ausgaben.
Design-System: siehe plugin-terminal-formatting Skill.

Verwendung in Tool-Handlern:
    from ._fmt import fmt_ok, fmt_err, fmt_table, fmt_banner

    def my_tool(args, **kwargs) -> str:
        return fmt_ok({"result": "data"})
        return fmt_err("Something went wrong")
"""

import json
import re
from typing import Any, Optional

try:  # pragma: no cover - rich ist in Hermes vorhanden, Fallback fuer schlanke Umgebungen
    from rich import box as rich_box
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.syntax import Syntax
    from rich.table import Table
    from rich.tree import Tree

    HAS_RICH = True
except ImportError:  # Fallback: reine Text-Ausgabe ohne rich
    HAS_RICH = False

    _MARKUP_RE = re.compile(r"\[/?[a-zA-Z0-9 _#.,\-]+\]")

    def _strip_markup(text: Any) -> str:
        return _MARKUP_RE.sub("", str(text))

    class _Box:
        ROUNDED = ""
        HEAVY = ""
        SIMPLE = ""
        MINIMAL = ""

    rich_box = _Box()  # type: ignore[assignment]

    class _PlainCapture:
        def __init__(self) -> None:
            self._parts: list[str] = []

        def get(self) -> str:
            return "\n".join(self._parts)

    class Console:  # noqa: D101 - Shim
        def capture(self):
            capture = _PlainCapture()
            self._active_capture = capture

            class _Ctx:
                def __enter__(self_inner):
                    return capture

                def __exit__(self_inner, *exc):
                    return False

            return _Ctx()

        def print(self, renderable=None, **kwargs):
            capture = getattr(self, "_active_capture", None)
            text = "" if renderable is None else str(renderable)
            if capture is not None:
                capture._parts.append(text)

    class Panel:  # noqa: D101 - Shim
        def __init__(self, content, title=None, border_style=None, box=None, **kw):
            self.content = content
            self.title = title

        def __str__(self) -> str:
            body = self.content if isinstance(self.content, str) else str(self.content)
            header = f"== {_strip_markup(self.title)} ==" if self.title else ""
            return "\n".join(part for part in (header, body) if part)

    class Table:  # noqa: D101 - Shim
        def __init__(self, title=None, box=None, header_style=None,
                     show_header=True, **kw):
            self.title = title
            self.show_header = show_header
            self.columns: list[str] = []
            self.rows: list[list[str]] = []

        def add_column(self, name, **kw):
            self.columns.append(str(name))

        def add_row(self, *cells):
            self.rows.append([_strip_markup(cell) for cell in cells])

        def __str__(self) -> str:
            lines = []
            if self.title:
                lines.append(f"== {_strip_markup(self.title)} ==")
            widths = [len(c) for c in self.columns] or [0]
            for row in self.rows:
                for idx, cell in enumerate(row):
                    if idx < len(widths):
                        widths[idx] = max(widths[idx], len(cell))
            if self.show_header and self.columns:
                lines.append("  ".join(c.ljust(widths[i]) for i, c in enumerate(self.columns)))
                lines.append("  ".join("-" * widths[i] for i in range(len(self.columns))))
            for row in self.rows:
                lines.append("  ".join(cell.ljust(widths[i]) if i < len(widths) else cell
                                       for i, cell in enumerate(row)))
            return "\n".join(lines)

    class Tree:  # noqa: D101 - Shim
        def __init__(self, label, guide_style=None, **kw):
            self.label = _strip_markup(label)
            self.children: list["Tree"] = []

        def add(self, label):
            child = Tree(label)
            self.children.append(child)
            return child

        def __str__(self) -> str:
            out = [self.label]
            for child in self.children:
                for line in str(child).splitlines():
                    out.append("  " + line)
            return "\n".join(out)

    class Markdown:  # noqa: D101 - Shim
        def __init__(self, text):
            self.text = text

        def __str__(self) -> str:
            return str(self.text)

    class Syntax:  # noqa: D101 - Shim
        def __init__(self, code, lang="", theme="", line_numbers=False, **kw):
            self.code = code
            self.lang = lang
            self.line_numbers = line_numbers

        def __str__(self) -> str:
            if not self.line_numbers:
                return str(self.code)
            return "\n".join(f"{i:4d} {line}"
                             for i, line in enumerate(str(self.code).splitlines(), 1))

    class Rule:  # noqa: D101 - Shim
        def __init__(self, title=None, style=None, **kw):
            self.title = title

        def __str__(self) -> str:
            if self.title:
                return f"--- {_strip_markup(self.title)} ---"
            return "---"

# ─── Globale Console (erkennt Terminal-Breite automatisch) ──────
_console = Console()

# ─── Theme-Farben ─────────────────────────────────────────────────
STYLE_TITLE     = "bold cyan"
STYLE_OK        = "green"
STYLE_WARN      = "yellow"
STYLE_ERROR     = "bold red"
STYLE_INFO      = "blue"
STYLE_DIM       = "dim white"
STYLE_HIGHLIGHT = "magenta"
STYLE_PATH      = "italic cyan"
STYLE_LINE      = "yellow"
STYLE_ACTIVE    = "bright_green"
STYLE_PENDING   = "bright_black"


# ═══════════════════════════════════════════════════════════════════
# Basis: _capture() — rendert rich und gibt ANSI-String zurück
# ═══════════════════════════════════════════════════════════════════

def _capture(renderable) -> str:
    """Render a rich object and return the ANSI-formatted string."""
    with _console.capture() as capture:
        _console.print(renderable)
    return capture.get()


# ═══════════════════════════════════════════════════════════════════
# Standard-Responses: fmt_ok / fmt_err
# ═══════════════════════════════════════════════════════════════════

_FAILURE_STATUS = {
    "error", "failed", "failure", "aborted", "cancelled", "blocked", "partial",
    # Bis 0.5.54 fehlten diese Werte: plan_time(status) mit not_found und
    # plan_lock(unlock) mit not_holder rendeten ein gruenes "Success"-Panel
    # (Bughunt R15-C8). Die Liste deckt alle Statuswerte ab, die die
    # Produktion tatsaechlich zurueckgibt (Erhebung: siehe R15-FINDINGS).
    "not_found", "not_holder", "not_locked", "invalid_status",
    "review_files_missing", "coverage_failed", "coverage_unmeasured",
    "degraded", "timeout", "denied", "missing", "expired", "unchecked",
    # Offene Tasks ohne freigebbaren Nachfolger (dangling depends_on, Zyklus):
    # ein solcher Plan ist nicht fertig, nur blockiert (R15-B5).
    "stalled",
    # plan_verify meldet ungeplante Aenderungen als status=drift_detected —
    # ohne diesen Eintrag rendert fmt_ok ein gruenes "Success" trotz Drift
    # (Bughunt R16-C1).
    "drift_detected",
}


def _payload_failed(data: dict) -> bool:
    """True, wenn der Payload einen Fehlschlag beschreibt.

    Bis 0.5.50 rendert ``fmt_ok({"status": "error"})`` ein gruenes
    "✅ Success"-Panel — die Tool-Ausgabe widersprach dem Inhalt (Bughunt R14).
    """
    if not isinstance(data, dict):
        return False
    if str(data.get("status") or "").strip().lower() in _FAILURE_STATUS:
        return True
    if data.get("success") is False or data.get("ok") is False:
        return True
    for key in ("failed", "failed_count", "errors"):
        val = data.get(key)
        if isinstance(val, int) and val > 0:
            return True
        if isinstance(val, (list, tuple)) and len(val) > 0:
            return True
    return False


def fmt_ok(data: dict, title: str = "✅ Success") -> str:
    """Format success response as green ROUNDED Panel.

    Argumente:
        data: Dict mit Schlüssel-Wert-Paaren (wird als Tabelle dargestellt)
        title: Panel-Titel (default: "✅ Success")

    Returns:
        ANSI-formatted String für Terminal-Ausgabe
    """
    if title == "✅ Success" and _payload_failed(data):
        return _capture(Panel(
            _dict_to_table(data, title=""),
            title="⚠️ Fehlgeschlagen",
            border_style=STYLE_ERROR,
            box=rich_box.ROUNDED,
        ))
    return _capture(Panel(
        _dict_to_table(data, title=""),
        title=title,
        border_style=STYLE_OK,
        box=rich_box.ROUNDED,
    ))


def fmt_err(msg: str, title: str = "❌ Error") -> str:
    """Format error response as red ROUNDED Panel.

    Argumente:
        msg: Fehlermeldung (plain text oder rich-markup)
        title: Panel-Titel (default: "❌ Error")

    Returns:
        ANSI-formatted String für Terminal-Ausgabe
    """
    return _capture(Panel(
        msg,
        title=title,
        border_style=STYLE_ERROR,
        box=rich_box.ROUNDED,
    ))


def fmt_warn(msg: str, title: str = "⚠️ Warning") -> str:
    """Format warning response as yellow ROUNDED Panel."""
    return _capture(Panel(
        msg,
        title=title,
        border_style=STYLE_WARN,
        box=rich_box.ROUNDED,
    ))


def fmt_info(msg: str, title: str = "📝 Info") -> str:
    """Format info response as blue ROUNDED Panel."""
    return _capture(Panel(
        msg,
        title=title,
        border_style=STYLE_INFO,
        box=rich_box.ROUNDED,
    ))


# ═══════════════════════════════════════════════════════════════════
# Tabellen
# ═══════════════════════════════════════════════════════════════════

def fmt_table(rows: list[dict],
              columns: Optional[list[str]] = None,
              title: str = "",
              header_style: str = STYLE_TITLE) -> str:
    """Format a list of dicts as a rich Table.

    Argumente:
        rows: List of dicts (jeder dict = eine Zeile)
        columns: Spalten-Namen (default: keys aus erstem row)
        title: Optionaler Tabellen-Titel
        header_style: Style für Kopfzeile

    Returns:
        ANSI-formatted Tabellen-String
    """
    if not rows:
        return _capture(Panel("[dim]Keine Daten[/dim]", border_style=STYLE_DIM))

    cols = columns or list(rows[0].keys())
    table = Table(title=title or None, box=rich_box.ROUNDED,
                  header_style=header_style)

    for col in cols:
        table.add_column(col)

    for row in rows:
        table.add_row(*[str(row.get(col, "")) for col in cols])

    return _capture(table)


def fmt_table_simple(rows: list,
                     columns: list[str],
                     title: str = "") -> str:
    """Kompakte Tabelle ohne Rahmen (SIMPLE box)."""
    table = Table(title=title or None, box=rich_box.SIMPLE,
                  header_style=STYLE_TITLE)
    for col in columns:
        table.add_column(col)
    for row in rows:
        table.add_row(*[str(c) for c in row])
    return _capture(table)


# ═══════════════════════════════════════════════════════════════════
# Bäume (Hierarchien)
# ═══════════════════════════════════════════════════════════════════

def fmt_tree(label: str, symbols: list[dict],
             kind_style: str = "cyan",
             name_style: str = "bold") -> str:
    """Format a symbol tree as rich Tree.

    Argumente:
        label: Root-Label (z.B. "📄 main.py")
        symbols: Liste von Symbol-Dicts mit name, kind, line, children
        kind_style: Style für die Kind-Art (function, class etc.)
        name_style: Style für den Symbol-Namen

    Returns:
        ANSI-formatted Baum-String
    """
    tree = Tree(label, guide_style=STYLE_DIM)
    for sym in symbols:
        _add_symbol_node(tree, sym, kind_style, name_style)
    return _capture(tree)


def _add_symbol_node(parent, sym: dict,
                     kind_style: str, name_style: str) -> None:
    """Rekursiv: Füge Symbol-Knoten zum Baum hinzu."""
    icon = {"function": "ƒ", "method": "ƒ", "class": "⊞",
            "interface": "⊟", "struct": "⊡", "enum": "⊡",
            "type": "τ", "variable": "v", "constant": "c",
            "module": "⊟", "trait": "τ"}.get(sym.get("kind", ""), "•")
    line_info = f"L{sym['line']}" + (f"-{sym['end_line']}"
                                      if sym.get('end_line') and sym['end_line'] != sym['line']
                                      else "")

    label = (f"[{kind_style}]{icon} {sym['kind']}[/] "
             f"[{name_style}]{sym['name']}[/] "
             f"[{STYLE_DIM}]({line_info})[/]")
    node = parent.add(label)

    for child in sym.get("children", []):
        _add_symbol_node(node, child, kind_style, name_style)


# ═══════════════════════════════════════════════════════════════════
# Banner (für Hook-Output)
# ═══════════════════════════════════════════════════════════════════

def fmt_banner(lines: list[str],
               border_style: str = "cyan",
               prefix: str = "[PLAN]") -> str:
    """Format hook output as HEAVY box banner.

    Argumente:
        lines: Liste von Text-Zeilen
        border_style: Border-Farbe (default: cyan)
        prefix: Prefix für jede Zeile (default: "[PLAN]")

    Returns:
        ANSI-formatted Banner-String mit Prefix
    """
    banner = _capture(Panel(
        "\n".join(lines),
        box=rich_box.HEAVY,
        border_style=border_style,
    ))
    if prefix:
        return f"{prefix} {banner}".replace("\n", f"\n{prefix} ")
    return banner


# ═══════════════════════════════════════════════════════════════════
# Code / Syntax
# ═══════════════════════════════════════════════════════════════════

def fmt_code(code: str, lang: str = "python",
             line_numbers: bool = True,
             theme: str = "monokai") -> str:
    """Format code with Syntax highlighting.

    Argumente:
        code: Quellcode als String
        lang: Sprache (default: python)
        line_numbers: Zeilennummern anzeigen?
        theme: pygments Theme (default: monokai)

    Returns:
        ANSI-formatted Code-String
    """
    return _capture(Syntax(
        code, lang, theme=theme, line_numbers=line_numbers,
    ))


# ═══════════════════════════════════════════════════════════════════
# Markdown
# ═══════════════════════════════════════════════════════════════════

def fmt_markdown(md: str) -> str:
    """Render Markdown string via rich.

    Argumente:
        md: Markdown-Text

    Returns:
        ANSI-formatted Markdown-String
    """
    try:
        return _capture(Markdown(md))
    except Exception:
        # Fallback: Plain-Text wenn Markdown-Parsing fehlschlägt
        return md


# ═══════════════════════════════════════════════════════════════════
# Trenner
# ═══════════════════════════════════════════════════════════════════

def fmt_rule(title: str = "", style: str = STYLE_DIM) -> str:
    """Format a horizontal rule / separator."""
    return _capture(Rule(title=title or None, style=style))


# ═══════════════════════════════════════════════════════════════════
# Hilfsfunktionen
# ═══════════════════════════════════════════════════════════════════

def _dict_to_table(data: dict, title: str = "") -> Table:
    """Convert a dict to a two-column Table (MINIMAL box)."""
    table = Table(title=title or None, box=rich_box.MINIMAL,
                  show_header=False)
    table.add_column("Key", style=STYLE_TITLE)
    table.add_column("Value")
    for key, value in data.items():
        table.add_row(str(key), str(value))
    return table


def fmt_json(data: Any) -> str:
    """Format JSON data with Syntax highlighting."""
    return fmt_code(
        json.dumps(data, indent=2, ensure_ascii=False),
        lang="json", line_numbers=False,
    )


def _strip_ansi(text: str) -> str:
    """Remove ANSI codes from formatted output (für Tests).

    Beispiel:
        plain = _strip_ansi(fmt_ok({"a": 1}))
        assert "a" in plain and "1" in plain
    """
    if not HAS_RICH:
        return re.sub(r"\x1b\[[0-9;]*m", "", text)
    from rich.ansi import AnsiDecoder
    decoder = AnsiDecoder()
    return "".join(segment.plain for segment in decoder.decode(text))
