"""Latenz-Budget fuer den plan_follow-Turn-Banner (p3, 0.6.16).

Der Banner laeuft bei jedem pre_llm_call. Auf grossen Plaenen (200 Tasks) und
grossen Repos (500 Dateien) darf er pro Turn nicht in den Sekundenbereich
laufen: Budget avg <= 100 ms, p95 <= 150 ms (synthetische Fixture in tmp_path,
nie das echte Repo walken).

Verhaeltnis zu tests/plan_stage/test_plan_stage_hooks.py::..._under_5ms:
dort wird der Stage-Hook (plan_stage/hooks.on_pre_llm_call, kleiner State,
5 ms) gemessen. Der plan_follow-Banner (plan_hooks.on_pre_llm_call, 200-Task-
Plan, Snapshot-/Roadmap-/Due-/Review-/Health-Sektionen) ist ein anderer Pfad
mit anderem Budget — daher eine eigene Datei und ein eigenes Budget.

Zusaetzlich: der Observer-Refresh (_refresh_snapshots: git status + Drift ueber
500 Dateien) laeuft im post_tool_call, nicht im Renderpfad — er bekommt ein
eigenes Budget (avg <= 250 ms), damit er nie unbemerkt in Sekunden laeuft.
"""

from __future__ import annotations

import json
import math
import subprocess
import time
from pathlib import Path

import pytest
from plan_follow import coord_state, plan_hooks
from plan_follow.tools.base import _plan_path
from plan_follow.tools.state import STATE

PLAN_TASKS = 200
REPO_FILES = 500
RUNS = 20
AVG_BUDGET_MS = 100.0
P95_BUDGET_MS = 150.0
COLD_BUDGET_MS = 150.0
REFRESH_BUDGET_MS = 250.0


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    import plan_follow.tools.health as health

    monkeypatch.setattr(health, "_http_ok", lambda *a, **k: True)
    monkeypatch.setattr(health, "_mod_available", lambda *a, **k: True)


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "bigrepo"
    src = repo / "src"
    src.mkdir(parents=True)
    for i in range(REPO_FILES):
        (src / f"mod{i:03d}.py").write_text(f"VALUE = {i}\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo,
        check=True,
    )
    return repo


def _make_plan(plan_id: str, repo: str, n: int = PLAN_TASKS) -> dict:
    tasks = {}
    for i in range(1, n + 1):
        tid = f"t{i}"
        tasks[tid] = {
            "id": tid,
            "status": "pending",
            "name": f"Task {i}",
            "files": [f"src/mod{i % REPO_FILES:03d}.py"],
            "verify": "true",
            "depends_on": [],
            "review_profile": "none",
            "kind": "feature",
            "review_result": None,
        }
    return {
        "plan_id": plan_id,
        "goal": "Latency goal",
        "created": "2026-12-21T09:00:00+00:00",
        "current_task": "t1",
        "repo": repo,
        "tasks": tasks,
    }


def _write_plan(plan: dict) -> Path:
    path = _plan_path(plan["plan_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def _setup_big(tmp_path: Path, plan_id: str):
    repo = _make_repo(tmp_path)
    plan = _make_plan(plan_id, str(repo))
    _write_plan(plan)
    STATE.active_plan = plan
    STATE.active_plan_id = plan["plan_id"]
    STATE.active_plan_sig = None
    coord_state.register_session("s-lat", plan_id=plan["plan_id"], goal="lat")
    return plan


def _p95(values: list[float]) -> float:
    """Nearest-Rank-p95 (Index ceil(0.95*n)-1), robust fuer beliebiges n."""
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def test_banner_auf_grossem_plan_und_repo_bleibt_im_budget(tmp_path):
    _setup_big(tmp_path, "p-latency")

    t0 = time.perf_counter()
    cold = plan_hooks.on_pre_llm_call(session_id="s-lat")
    cold_ms = (time.perf_counter() - t0) * 1000
    assert cold and "CURRENT TASK: t1" in cold
    # Sektionen muessen wirklich gebaut sein (ein in _safe_section gefangener
    # Fehler wuerde sonst nur "Banner-Teil ... fehlgeschlagen" zaehlen):
    assert "🛠️" in cold and "Stand:" in cold
    assert cold_ms <= COLD_BUDGET_MS, f"erster Banner {cold_ms:.1f} ms ueber Budget"

    per_call: list[float] = []
    for _ in range(RUNS):
        # Vollen Banner erzwingen: das Frequenz-Gate (_BANNER_FULL_EVERY_N_TURNS=4)
        # wuerde sonst 3 von 4 Laeufen als None (~0 ms) zurueckgeben und die
        # Messung verwaessern.
        plan_hooks._last_task_key = ()
        plan_hooks._banner_turn_counter = 0
        t0 = time.perf_counter()
        out = plan_hooks.on_pre_llm_call(session_id="s-lat")
        per_call.append((time.perf_counter() - t0) * 1000)
        assert out

    avg_ms = sum(per_call) / len(per_call)
    p95_ms = _p95(per_call)
    assert avg_ms <= AVG_BUDGET_MS, f"Banner avg {avg_ms:.1f} ms > {AVG_BUDGET_MS} ms"
    assert p95_ms <= P95_BUDGET_MS, f"Banner p95 {p95_ms:.1f} ms > {P95_BUDGET_MS} ms"


def test_renderpfad_startet_keine_subprozesse(tmp_path, monkeypatch):
    """Invariante seit 0.5.33: git/drift kommen aus Snapshots, nicht aus dem Renderpfad."""
    _setup_big(tmp_path, "p-latency-noproc")

    def _boom(*args, **kwargs):
        raise AssertionError("pre_llm_call hat einen Subprozess gestartet")

    monkeypatch.setattr(subprocess, "run", _boom)
    monkeypatch.setattr(subprocess, "Popen", _boom)
    monkeypatch.setattr(plan_hooks, "_last_task_key", ())
    out = plan_hooks.on_pre_llm_call(session_id="s-lat")
    assert out and "CURRENT TASK: t1" in out


def test_observer_refresh_budget_auf_grossem_repo(tmp_path):
    _setup_big(tmp_path, "p-latency-refresh")
    per_refresh: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        plan_hooks._refresh_snapshots(force=True)
        per_refresh.append((time.perf_counter() - t0) * 1000)
    avg_ms = sum(per_refresh) / len(per_refresh)
    assert avg_ms <= REFRESH_BUDGET_MS, (
        f"_refresh_snapshots avg {avg_ms:.1f} ms > {REFRESH_BUDGET_MS} ms"
    )
