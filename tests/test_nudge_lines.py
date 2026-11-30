"""Der Nudge muss den Aufruf nennen, der im jeweiligen Zustand funktioniert.

Hintergrund: Hermes deferrt Plugin-Tools hinter die ``tool_call``-Bridge, sobald
``tools.tool_search.enabled`` nicht ``off`` ist. Ein Hinweis auf den direkten
Tool-Namen ist dort ein toter Verweis, ein Hinweis auf ``tool_call(name=...)``
ist kein gueltiger Aufruf (der Sanitizer repariert ihn nur manchmal, siehe
#135762). Der Hinweis ist deshalb zustandsabhaengig: direkter Name ohne Bridge,
fertiger ``{"calls":[{"name":...,"arguments":...}]}``-Block mit Bridge.
"""

import pytest
from plan_follow import plan_hooks


@pytest.fixture(autouse=True)
def _fresh_nudge_state(monkeypatch):
    """Modulglobaler Nudge-State muss pro Test leer sein, sonst schweigt er."""
    monkeypatch.setattr(plan_hooks, "_NUDGE_SESSIONS", set())
    monkeypatch.setattr(plan_hooks, "_nudge_turns", {})
    monkeypatch.setattr(plan_hooks, "_NUDGE_ENABLED", True)
    monkeypatch.delenv("HERMES_DELEGATED_CHILD_CONTEXT", raising=False)


def _trigger(session="nudge-test", platform="cli"):
    """Der Nudge schweigt die ersten ``_NUDGE_AFTER_TURNS`` Aufrufe."""
    lines = []
    for _ in range(plan_hooks._NUDGE_AFTER_TURNS):
        lines = plan_hooks._nudge_lines(session, platform)
    return lines


def test_direct_path_names_the_tool(monkeypatch):
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: False)

    lines = _trigger()

    assert lines, "Nudge muss nach den ersten Turns erscheinen"
    joined = " ".join(lines)
    assert "plan_create" in joined
    assert "tool_call" not in joined, "ohne Bridge ist tool_call ein toter Tool-Name"


def test_bridge_path_gives_the_copyable_block(monkeypatch):
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: True)

    lines = _trigger()

    joined = " ".join(lines)
    assert '"calls"' in joined, "tool_call braucht das calls-Array"
    assert '"name":"plan_create"' in joined
    assert '"arguments"' in joined
    assert "direkt aufrufbar" not in joined, "mit Bridge ist der direkte Name ein toter Verweis"
    assert "tool_call(name=" not in joined, "das alte Format ist kein gueltiger Aufruf"


def test_bridge_block_has_balanced_braces(monkeypatch):
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: True)

    lines = _trigger()

    block = "\n".join(lines[1:])
    assert block.count("(") == block.count(")"), block
    assert block.count("{") == block.count("}"), block
    assert block.count("[") == block.count("]"), block


@pytest.mark.parametrize("bridge", [True, False])
def test_lines_stay_under_banner_cut(monkeypatch, bridge):
    """_build_banner schneidet bei 96 Zeichen hart ab — der Aufrufweg muss davor enden."""
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: bridge)

    lines = _trigger()

    assert lines
    too_long = [line for line in lines if len(line) >= 89]
    assert not too_long, too_long


def test_fires_once_per_session(monkeypatch):
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: False)

    first = _trigger(session="once")
    second = plan_hooks._nudge_lines("once", "cli")

    assert first, "erster Trigger muss liefern"
    assert second == [], "zweiter Trigger derselben Session muss schweigen"


@pytest.mark.parametrize("platform", ["cron", "webhook", "headless", "kanban", "api"])
def test_skips_unattended_platforms(monkeypatch, platform):
    monkeypatch.setattr(plan_hooks, "_tool_search_active", lambda: False)

    assert _trigger(session=f"skip-{platform}", platform=platform) == []


def test_disabled_by_env(monkeypatch):
    monkeypatch.setattr(plan_hooks, "_NUDGE_ENABLED", False)

    assert _trigger(session="disabled") == []
