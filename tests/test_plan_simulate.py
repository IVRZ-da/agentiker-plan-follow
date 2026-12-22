"""Tests for plan_simulate module — critical path & parallelization simulation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure the parent package is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from plan_follow.plan_simulate import simulate_plan

# ─── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def sample_plan():
    """A typical 4-task plan with dependency chain."""
    return {
        "goal": "add payment feature",
        "tasks": {
            "t1": {"name": "Design", "depends_on": []},
            "t2": {"name": "Implementation", "depends_on": ["t1"]},
            "t3": {"name": "Tests", "depends_on": ["t2"]},
            "t4": {"name": "Docs", "depends_on": ["t3"]},
        },
    }


@pytest.fixture
def parallel_plan():
    """A plan with parallelizable tasks at the same depth level."""
    return {
        "goal": "refactor",
        "tasks": {
            "t1": {"name": "Analyse", "depends_on": []},
            "t2": {"name": "Refactor A", "depends_on": ["t1"]},
            "t3": {"name": "Refactor B", "depends_on": ["t1"]},
            "t4": {"name": "Refactor C", "depends_on": ["t1"]},
            "t5": {"name": "Verify", "depends_on": ["t2", "t3", "t4"]},
        },
    }


# ─── simulate_plan ────────────────────────────────────────────────────────────


class TestSimulatePlan:
    def test_empty_plan(self):
        """Plan with no tasks returns error."""
        result = simulate_plan({"tasks": {}})
        assert result["status"] == "error"
        assert "keine Tasks" in result["message"]

    def test_simple_chain(self, sample_plan):
        """Linear chain of 4 tasks has critical_path_length of 4."""
        result = simulate_plan(sample_plan)
        assert result["status"] == "ok"
        assert result["task_count"] == 4
        assert result["critical_path_length"] == 4
        assert "4 task-units" in result["sequential_estimate"]
        assert "4 task-units" in result["parallel_estimate"]
        assert not result["parallel_possible"]  # linear chain can't be parallelized

    def test_parallelizable_plan(self, parallel_plan):
        """Plan with parallel sibling tasks enables parallel execution."""
        result = simulate_plan(parallel_plan)
        assert result["status"] == "ok"
        assert result["task_count"] == 5
        # Critical path: t1 → t2 → t5 (depth 3) or t1 → t3 → t5, etc.
        assert result["critical_path_length"] == 3
        assert result["parallel_possible"]
        assert result["sequential_estimate"] == "5 task-units"
        assert "3 task-units" in result["parallel_estimate"]

    def test_parallel_suggestion(self, parallel_plan):
        """Parallel plan gets a suggestion with speedup estimate (note in German)."""
        result = simulate_plan(parallel_plan)
        assert result["suggestion"] is not None
        assert "Ausführung möglich" in result["suggestion"]["note"]
        assert "saved" in result["suggestion"]["estimated_speedup"]

    def test_parallel_groups_in_suggestion(self, parallel_plan):
        """Suggestion includes parallel_groups for same-depth tasks."""
        result = simulate_plan(parallel_plan)
        assert result["suggestion"] is not None
        assert len(result["suggestion"]["parallel_groups"]) >= 1
        # Tasks t2, t3, t4 at same depth should be in a group
        all_grouped = []
        for gid, group in result["suggestion"]["parallel_groups"].items():
            all_grouped.extend(group["tasks"])
        for tid in ("t2", "t3", "t4"):
            assert tid in all_grouped, f"{tid} should be in a parallel group"

    def test_critical_path_tasks(self, sample_plan):
        """Critical path lists all tasks in a linear chain."""
        result = simulate_plan(sample_plan)
        assert len(result["critical_path_tasks"]) == 1  # only last task has depth 4
        assert result["critical_path_tasks"][0] == "Docs"

    def test_depth_groups(self, parallel_plan):
        """Depth groups organize tasks by their dependency depth."""
        result = simulate_plan(parallel_plan)
        assert "depth_groups" in result
        # t1 should be depth 1, t2/t3/t4 depth 2, t5 depth 3
        assert "Analyse" in result["depth_groups"].get(1, [])
        assert "Verify" in result["depth_groups"].get(3, [])

    def test_with_parallel_groups_input(self):
        """When plan already has parallel_groups, they appear in output."""
        plan = {
            "tasks": {"t1": {"name": "A", "depends_on": []}, "t2": {"name": "B", "depends_on": []}},
            "parallel_groups": {"g1": {"tasks": ["t1", "t2"]}},
        }
        result = simulate_plan(plan)
        assert result["status"] == "ok"
        assert "current_parallel_groups" in result
        assert result["current_parallel_groups"]["g1"]["tasks"] == ["t1", "t2"]

    def test_cycle_protection(self):
        """Circular dependency doesn't crash simulation."""
        plan = {
            "tasks": {
                "t1": {"name": "A", "depends_on": ["t2"]},
                "t2": {"name": "B", "depends_on": ["t1"]},  # cycle!
            },
        }
        result = simulate_plan(plan)
        assert result["status"] == "ok"  # no crash
        assert result["task_count"] == 2

    def test_two_independent_chains(self):
        """Two parallel chains give correct critical path."""
        plan = {
            "tasks": {
                "t1": {"name": "Setup DB", "depends_on": []},
                "t2": {"name": "Setup API", "depends_on": []},
                "t3": {"name": "Config DB", "depends_on": ["t1"]},
                "t4": {"name": "Build Routes", "depends_on": ["t2"]},
                "t5": {"name": "Test All", "depends_on": ["t3", "t4"]},
            },
        }
        result = simulate_plan(plan)
        assert result["task_count"] == 5
        assert result["critical_path_length"] == 3
        assert result["parallel_possible"]

    def test_single_task_plan(self):
        """Single task plan has no parallelization opportunity."""
        plan = {
            "tasks": {"t1": {"name": "Only Task", "depends_on": []}},
        }
        result = simulate_plan(plan)
        assert result["task_count"] == 1
        assert result["critical_path_length"] == 1
        assert not result["parallel_possible"]
        assert result["suggestion"] is None
