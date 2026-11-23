"""Tests for plan_peer_review.py — Peer-Review-Checks für Plan-Strukturen.

Testing approach:
- Each check in PEER_REVIEW_CHECKS gets its own test class
- Tests create sample plans and verify that checks pass/fail correctly
- Uses plan_core functions to create plans (not raw dicts)

RED Phase: These tests define the expected behavior. They fail because
plan_peer_review.py doesn't exist yet — that's intentional TDD.
"""


import pytest

# ─── Helper: create a minimal plan dict ──────────────────────────────────────


def make_task(task_id: str, name: str = "", **overrides) -> dict:
    """Create a minimal task dict for testing."""
    task = {
        "id": task_id,
        "name": name or task_id,
        "files": [],
        "verify": "",
        "depends_on": [],
        "review_profile": "none",
        "status": "pending",
    }
    task.update(overrides)
    return task


def make_plan(tasks: list[dict], parallel_groups: dict | None = None) -> dict:
    """Create a minimal plan dict for testing."""
    return {
        "plan_id": "test-plan",
        "goal": "Test plan",
        "tasks": {t["id"]: t for t in tasks},
        "parallel_groups": parallel_groups or {},
        "active": True,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 🔴 These tests call run_peer_review() which doesn't exist yet → ImportError
# This is the RED phase — all tests should fail.
# ═══════════════════════════════════════════════════════════════════════════════


class TestRunPeerReviewImport:
    """Verify that plan_peer_review module exists and has required exports."""

    def test_module_exists(self):
        """run_peer_review should be importable from plan_peer_review."""
        try:
            from plan_follow.plan_peer_review import run_peer_review
            assert callable(run_peer_review)
        except ImportError:
            pytest.fail("plan_follow.plan_peer_review not importable (expected RED)")

    def test_apply_findings_exists(self):
        """apply_findings should be importable from plan_peer_review."""
        try:
            from plan_follow.plan_peer_review import apply_findings
            assert callable(apply_findings)
        except ImportError:
            pytest.fail("plan_follow.plan_peer_review.apply_findings not importable (expected RED)")

    def test_peer_review_checks_exported(self):
        """PEER_REVIEW_CHECKS should be a list of check definitions."""
        try:
            from plan_follow.plan_peer_review import PEER_REVIEW_CHECKS
            assert isinstance(PEER_REVIEW_CHECKS, list)
            assert len(PEER_REVIEW_CHECKS) > 0
        except ImportError:
            pytest.fail("plan_follow.plan_peer_review.PEER_REVIEW_CHECKS not importable (expected RED)")


class TestDependsOnCheck:
    """Check ①: depends_on — Are dependencies between tasks correct?"""

    def test_depends_on_present(self):
        """A task that depends on another should have depends_on set."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1"),
            make_task("p2", depends_on=["p1"]),
        ])
        findings = run_peer_review(plan)
        assert not any(f["check"] == "depends_on" for f in findings), \
            f"Unexpected depends_on finding: {findings}"

    def test_depends_on_missing(self):
        """A task that needs a prerequisite but has no depends_on should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        # P2 has no depends_on but needs P1's output
        plan = make_plan([
            make_task("p1", name="Setup DB"),
            make_task("p2", name="Run migration (needs DB setup)"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "depends_on" and f["task_id"] == "p2"
            for f in findings
        ), f"Expected depends_on finding for p2, got: {findings}"

    def test_referenced_task_does_not_exist(self):
        """depends_on referencing a non-existent task should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1"),
            make_task("p2", depends_on=["nonexistent"]),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "depends_on" and "nonexistent" in f.get("description", "")
            for f in findings
        ), f"Expected depends_on finding for missing task, got: {findings}"


class TestVerifyCheck:
    """Check ②: verify — Does each task have a verifiable success command?"""

    def test_verify_present_and_meaningful(self):
        """A good verify command should not flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="test -f output.txt && echo 'exists'"),
        ])
        findings = run_peer_review(plan)
        assert not any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Unexpected verify finding for good cmd: {findings}"

    def test_verify_echo_done_flags(self):
        """A verify command that just echoes 'done' should flag (no real check)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="echo 'done'"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for echo done, got: {findings}"

    def test_verify_empty_string(self):
        """An empty verify string should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify=""),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for empty verify, got: {findings}"

    def test_verify_grep_without_fallback_flags(self):
        """`grep -q 'pattern' file` ist ein korrekter Verify — nur ein Hinweis.

        Exit 1 bei fehlendem Treffer ist gewollt. Bis 0.5.43 kam dafuer ein
        CRITICAL mit Auto-Fix "&& echo '✅ found'", der den Befehl nur lauter
        machte (Bughunt 2026-11-22, P3-20).
        """
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="grep -q 'pattern' file.txt"),
        ])
        findings = [
            f for f in run_peer_review(plan)
            if f["check"] == "verify" and f["task_id"] == "p1"
        ]
        assert len(findings) == 1, findings
        assert findings[0]["severity"] == "cosmetic"
        assert findings[0]["fix"] == {}, "der Verify darf nicht umgeschrieben werden"
        assert "! grep" in findings[0]["description"], "Hinweis muss den Weg nennen"

    def test_verify_grep_with_fallback_ok(self):
        """`grep -q ... && echo '✅'` is safe — should not flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="grep -q 'pattern' file.txt && echo '✅ found'"),
        ])
        findings = run_peer_review(plan)
        assert not any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Unexpected verify finding for safe grep: {findings}"

    def test_verify_echo_x_emoji_flags(self):
        """"echo '❌ Test failed...'" should flag (fix template RED pattern)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="echo '❌ Test failed — Bug reproduziert'"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for ❌ echo, got: {findings}"

    def test_verify_emoji_checkmark_flags(self):
        """"echo '✅ Test passed'" should flag (fix template GREEN pattern)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="echo '✅ Test passed — Bug gefixt'"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for ✅ echo, got: {findings}"

    def test_verify_comment_only_flags(self):
        """"# TODO: something" as sole command should flag (no-op in shell)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="# TODO: Add a meaningful verify command"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for comment-only, got: {findings}"

    def test_verify_true_flags(self):
        """"true" as sole command should flag (always exit 0)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="true"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected verify finding for 'true', got: {findings}"

    def test_verify_real_test_not_flags(self):
        """Real test commands (npm test, pytest, go test) should NOT flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="npm test"),
            make_task("p2", verify="pytest tests/ -x -q"),
            make_task("p3", verify="go test ./..."),
            make_task("p4", verify="python3 -m pytest tests/ -v"),
            make_task("p5", verify="npx jest --passWithNoTests"),
            make_task("p6", verify="tsc --noEmit"),
        ])
        findings = run_peer_review(plan)
        meaningless_ids = {f["task_id"] for f in findings if f["check"] == "verify"}
        assert not meaningless_ids, \
            f"Real test commands should not flag, got: {meaningless_ids}"

    def test_verify_ends_with_or_true(self):
        """`cmd || true` masks errors — should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", verify="grep -q 'pattern' file.txt || true"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify" and "true" in f.get("description", "")
            for f in findings
        ), f"Expected verify finding for || true, got: {findings}"


class TestFilesCheck:
    """Check ③: files — Are all files to be changed declared?"""

    def test_files_non_empty_ok(self):
        """A task with files declared should not flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", files=["src/main.py", "src/utils.py"]),
        ])
        findings = run_peer_review(plan)
        assert not any(
            f["check"] == "files" and f["task_id"] == "p1"
            for f in findings
        ), f"Unexpected files finding: {findings}"

    def test_files_empty_flags(self):
        """An empty files list should flag (drift check ineffective without files)."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", name="Ändert Code", files=[]),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "files" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected files finding for empty files, got: {findings}"


class TestOrderingCheck:
    """Check ④: Reihenfolge — Are tasks in correct sequential/parallel order?"""

    def test_sequential_order_correct(self):
        """A plan in correct order should not flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1"),
            make_task("p2", depends_on=["p1"]),
            make_task("p3", depends_on=["p2"]),
        ])
        findings = run_peer_review(plan)
        assert not any(f["check"] == "ordering" for f in findings), \
            f"Unexpected ordering finding: {findings}"

    def test_parallel_group_before_prerequisite(self):
        """A parallel group that runs before its prerequisite should flag.

        Plan has p1 (prerequisite) and then g1:{p2,p3}. But p2 depends on p1,
        and g1 is listed before p1 in execution order.
        """
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p2", name="Child", depends_on=["p1"]),
                make_task("p1", name="Setup"),
                make_task("p3", name="Other"),
            ],
            parallel_groups={"g1": {"tasks": ["p2", "p3"]}},
        )
        findings = run_peer_review(plan)
        assert any(f["check"] == "ordering" for f in findings), \
            f"Expected ordering finding, got: {findings}"

    def test_parallel_group_after_prerequisite_is_fine(self):
        """Setup-Task vor der Gruppe ist legitim — kein Finding (Bughunt P1-7).

        Bis 0.5.41 flaggte Check ④ jede Abhaengigkeit ausserhalb der Gruppe als
        ``critical``, ohne die Position zu pruefen: der Normalfall
        "T0 -> g1{T1,T2}" wurde abgelehnt, waehrend die echte Fehlstellung
        (Gruppe vor ihrem Prerequisite) dasselbe Finding erzeugte.
        """
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p1", name="Setup"),
                make_task("p2", name="Child", depends_on=["p1"]),
                make_task("p3", name="Other"),
            ],
            parallel_groups={"g1": {"tasks": ["p2", "p3"]}},
        )
        findings = run_peer_review(plan)
        assert not any(f["check"] == "ordering" for f in findings), (
            f"Legitimer Plan (Setup vor Gruppe) wurde geflaggt: {findings}"
        )

    def test_dependency_inside_same_group_is_fine(self):
        """Abhaengigkeit innerhalb derselben Gruppe ist kein Reihenfolgefehler."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p1", name="Setup"),
                make_task("p2", name="A", depends_on=["p1"]),
                make_task("p3", name="B", depends_on=["p2"]),
            ],
            parallel_groups={"g1": {"tasks": ["p2", "p3"]}},
        )
        findings = run_peer_review(plan)
        assert not any(f["check"] == "ordering" for f in findings), findings


class TestReviewProfileCheck:
    """Check ⑤: review_profile — Is the right profile set?"""

    def test_profile_none_is_valid(self):
        """A 'none' profile is valid — not every task needs review."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", name="Quick fix", review_profile="none"),
        ])
        findings = run_peer_review(plan)
        assert not any(
            f["check"] == "review_profile" and f["task_id"] == "p1"
            for f in findings
        ), f"Unexpected profile finding: {findings}"

    def test_invalid_profile(self):
        """An invalid review_profile value should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p1", name="Something", review_profile="invalid_profile_name"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "review_profile" and f["task_id"] == "p1"
            for f in findings
        ), f"Expected profile finding for invalid profile, got: {findings}"


class TestParallelGroupsCheck:
    """Check ⑥: parallel_groups — Do parallel tasks touch different files?"""

    def test_parallel_same_file_flags(self):
        """Two parallel tasks editing the same file should flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p1", files=["src/main.py"]),
                make_task("p2", files=["src/main.py"]),
            ],
            parallel_groups={"g1": {"tasks": ["p1", "p2"]}},
        )
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "parallel_groups" for f in findings
        ), f"Expected parallel_groups finding for same file, got: {findings}"

    def test_parallel_different_files_ok(self):
        """Parallel tasks editing different files should not flag."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p1", files=["src/a.py"]),
                make_task("p2", files=["src/b.py"]),
            ],
            parallel_groups={"g1": {"tasks": ["p1", "p2"]}},
        )
        findings = run_peer_review(plan)
        assert not any(
            f["check"] == "parallel_groups" for f in findings
        ), f"Unexpected parallel_groups finding: {findings}"


class TestApplyFindings:
    """Test that apply_findings() correctly applies fix suggestions."""

    def test_apply_verify_fix(self, tmp_path):
        """apply_findings should replace meaningless echo with real verify (Code-Projekt)."""
        from plan_follow.plan_peer_review import apply_findings, run_peer_review

        (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        plan = make_plan([
            make_task("p1", verify="echo 'done'"),
        ])
        plan["repo"] = str(tmp_path)
        findings = run_peer_review(plan)
        updated = apply_findings(plan, findings)

        # After fix, p1's verify should be a real command (not echo, not FIXME)
        p1 = updated["tasks"]["p1"]
        assert p1["verify"] not in ("", "echo '✅'", "echo 'done'"), \
            f"Verify should be a real command, got: {p1['verify']}"
        assert "FIXME" not in p1["verify"], \
            f"Verify should not contain FIXME, got: {p1['verify']}"

    def test_apply_empty_files_fix(self):
        """apply_findings should set a default file list for empty files."""
        from plan_follow.plan_peer_review import apply_findings, run_peer_review

        plan = make_plan([
            make_task("p1", name="Fix something", files=[]),
        ])
        findings = run_peer_review(plan)
        updated = apply_findings(plan, findings)

        # Apply_findings might add a comment or placeholder
        p1 = updated["tasks"]["p1"]
        assert "files" in p1, f"Task should still have files key: {p1}"

    def test_apply_missing_depends_on(self):
        """apply_findings should add depends_on where needed."""
        from plan_follow.plan_peer_review import apply_findings, run_peer_review

        plan = make_plan([
            make_task("p1", name="Setup"),
            make_task("p2", name="Uses setup"),
        ])
        findings = run_peer_review(plan)
        updated = apply_findings(plan, findings)

        p2 = updated["tasks"]["p2"]
        assert "depends_on" in p2, f"Task should still have depends_on key: {p2}"

    def test_apply_findings_idempotent(self):
        """Running apply_findings twice on the same plan should not crash."""
        from plan_follow.plan_peer_review import apply_findings, run_peer_review

        plan = make_plan([
            make_task("p1", verify="echo 'done'"),
        ])
        findings = run_peer_review(plan)
        updated1 = apply_findings(plan, findings)
        updated2 = apply_findings(updated1, run_peer_review(updated1))
        assert isinstance(updated2, dict)
        assert "tasks" in updated2


class TestPerfectPlanNoFindings:
    """A well-structured plan should produce ZERO findings."""

    def test_perfect_plan(self):
        """A plan with all best practices should have no findings."""
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan(
            tasks=[
                make_task("p1", name="Setup DB", files=["db/init.sql"],
                          verify="test -f db/init.sql && echo 'ok'"),
                make_task("p2", name="Add migration", files=["db/migrate.sql"],
                          verify="grep -q 'CREATE TABLE' db/migrate.sql && echo '✅'",
                          depends_on=["p1"]),
                make_task("p3", name="Update API", files=["src/api.py"],
                          verify="python3 -c 'import api; print(\"ok\")'",
                          depends_on=["p2"]),
            ],
        )
        findings = run_peer_review(plan)
        critical = [f for f in findings if f.get("severity") == "critical"]
        assert len(critical) == 0, \
            f"Perfect plan should have 0 critical findings, got: {critical}"


# ═══════════════════════════════════════════════════════════════════════════════
# v0.5.34: Review-Tasks + Nicht-Code-Plaene (Plan blockiert sich nicht selbst)
# ═══════════════════════════════════════════════════════════════════════════════


class TestReviewTaskExemption:
    """p0/Review-Tasks sind Selbst-Checks und duerfen nicht als CRITICAL gelten."""

    def test_review_task_not_critical(self):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("p0", name="Peer Review: Plan pruefen", files=[],
                      verify="echo 'Plan review bestanden'"),
            make_task("p1", name="Pakete aktualisieren", files=["/etc/packages.list"],
                      verify="test -f /etc/packages.list", depends_on=["p0"]),
        ])
        findings = run_peer_review(plan)
        critical = [f for f in findings if f.get("severity") == "critical"]
        assert critical == [], f"Review-Task darf kein kritisches Finding erzeugen: {critical}"
        assert all(f.get("task_id") != "p0" for f in findings if f["check"] == "verify"), \
            "Review-Task darf nicht in der verify-Pruefung auftauchen"

    def test_review_task_recognised_by_kind(self):
        from plan_follow.plan_peer_review import is_review_task, run_peer_review

        task = make_task("r1", name="Irgendwas", kind="review", verify="echo 'ok'")
        assert is_review_task(task) is True
        plan = make_plan([task])
        findings = [f for f in run_peer_review(plan) if f["check"] == "verify"]
        assert findings == [], "kind=review muss von der verify-Pruefung ausgenommen sein"

    def test_regular_task_still_checked(self):
        from plan_follow.plan_peer_review import is_review_task

        assert is_review_task(make_task("t1", name="Fix login")) is False


class TestNonCodePlanVerify:
    """Ohne erkennbares Code-Projekt wird kein pytest erfunden."""

    def test_noncode_plan_no_pytest_fallback(self, tmp_path):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("t1", name="TLS-Zertifikat erneuern", files=["/etc/nginx/site.conf"],
                      verify=""),
        ])
        plan["repo"] = str(tmp_path)  # leerer Ordner: kein package.json/pyproject/go.mod
        findings = run_peer_review(plan)
        verify_findings = [f for f in findings if f["check"] == "verify"]
        assert verify_findings, "fehlender verify muss gemeldet werden"
        assert verify_findings[0]["severity"] == "important", \
            "leerer verify ohne Projekt-Marker ist ein Hinweis, kein Blocker"
        assert "verify" not in verify_findings[0].get("fix", {}), \
            "ohne Projekt-Marker darf kein verify automatisch gesetzt werden"
        assert "Shell-Check" in verify_findings[0]["description"]

    def test_fake_verify_is_critical_even_without_project(self, tmp_path):
        """echo/true ist eine Scheinpruefung: kritisch, auch ohne Projekt-Marker."""
        from plan_follow.plan_peer_review import run_peer_review

        for fake in ("echo 'done'", "true"):
            plan = make_plan([make_task("t1", name="Schritt", files=["a.txt"], verify=fake)])
            plan["repo"] = str(tmp_path)
            findings = [f for f in run_peer_review(plan) if f["check"] == "verify"]
            assert findings and findings[0]["severity"] == "critical", \
                f"{fake!r} muss kritisch sein (Scheinpruefung), war {findings}"
            assert "verify" not in findings[0].get("fix", {}), \
                "ohne Projekt-Marker darf kein pytest erfunden werden"

    def test_code_plan_gets_project_test_command(self, tmp_path):
        from plan_follow.plan_peer_review import run_peer_review

        (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        plan = make_plan([
            make_task("t1", name="Code aendern", files=["src/x.py"], verify="echo 'done'"),
        ])
        plan["repo"] = str(tmp_path)
        findings = run_peer_review(plan)
        verify_findings = [f for f in findings if f["check"] == "verify"]
        assert verify_findings[0]["severity"] == "critical"
        assert verify_findings[0]["fix"]["verify"] == "python3 -m pytest"


# ═══════════════════════════════════════════════════════════════════════════════
# v0.5.34 Review-Findings: Heuristik einengen, repos/cwd-Fallback, || true
# ═══════════════════════════════════════════════════════════════════════════════


class TestReviewHeuristicScope:
    """Nur die Review-HANDLUNG ist exempt — nicht das Abarbeiten von Reviews."""

    @pytest.mark.parametrize("name", [
        "Peer-Review-Kommentare einarbeiten",
        "Plan-Review-Findings umsetzen",
        "Review-Code des Kunden migrieren",
    ])
    def test_working_off_reviews_is_not_exempt(self, name):
        from plan_follow.plan_peer_review import is_review_task

        assert is_review_task(make_task("t1", name=name)) is False, \
            f"'{name}' arbeitet Reviews ab und braucht verify/files"

    @pytest.mark.parametrize("name", [
        "Peer Review: Plan prüfen",
        "Plan-Review der Migrationsschritte",
        "Gegenpruefung",
        "Gegenpruefung der Migrationsschritte durchfuehren",
    ])
    def test_review_action_is_exempt(self, name):
        from plan_follow.plan_peer_review import is_review_task

        assert is_review_task(make_task("r1", name=name)) is True

    def test_p0_with_files_is_not_exempt(self):
        """Ein echter Code-Task darf sich nicht per p0-ID freikaufen."""
        from plan_follow.plan_peer_review import is_review_task

        assert is_review_task(make_task("p0", name="Datenbank-Setup",
                                        files=["db/schema.sql"])) is False

    def test_p0_without_files_is_exempt(self):
        from plan_follow.plan_peer_review import is_review_task

        assert is_review_task(make_task("p0", name="Peer Review", files=[])) is True


class TestProjectTestCommandResolution:
    def test_uses_repos_list(self, tmp_path):
        from plan_follow.plan_peer_review import _project_test_command

        (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
        assert _project_test_command({"repos": [str(tmp_path)]}) == "python3 -m pytest"

    def test_no_cwd_fallback_without_repo(self, tmp_path, monkeypatch):
        """Ohne repo darf das Agenten-cwd nicht als Projekt gelten."""
        from plan_follow import plan_peer_review as pr

        code_dir = tmp_path / "code"
        code_dir.mkdir()
        (code_dir / "pyproject.toml").write_text("[project]\nname='x'\n")
        monkeypatch.chdir(code_dir)

        assert pr._project_test_command({}) == ""
        assert pr._project_test_command({"repo": ""}) == ""

    def test_expands_user_home(self, tmp_path, monkeypatch):
        from plan_follow.plan_peer_review import _project_test_command

        (tmp_path / "go.mod").write_text("module x\n")
        monkeypatch.setenv("HOME", str(tmp_path))
        assert _project_test_command({"repo": "~"}) == "go test ./..."

    def test_monorepo_subdir_marker(self, tmp_path):
        from plan_follow.plan_peer_review import _project_test_command

        (tmp_path / "backend").mkdir()
        (tmp_path / "backend" / "pyproject.toml").write_text("[project]\nname='x'\n")
        assert _project_test_command({"repo": str(tmp_path)}) == "python3 -m pytest"


class TestOrTrueMasking:
    def test_or_true_without_grep_is_reported(self, tmp_path):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("t1", name="Tests laufen lassen", files=["src/x.py"],
                      verify="make test || true"),
        ])
        plan["repo"] = str(tmp_path)
        findings = run_peer_review(plan)
        masking = [f for f in findings if "|| true" in f["description"]]
        assert masking, "|| true ohne grep muss als Maskierung gemeldet werden"
        assert masking[0]["severity"] == "important"


class TestVerifyExecutableCheck:
    """Check ⑦: verify ist syntaktisch gueltig und kann fehlschlagen.

    Stand bis 0.5.41 nur im Docstring — ein Plan mit kaputtem verify erzeugte
    null Findings (Bughunt 2026-11-22, P1-8).
    """

    def test_always_green_or_echo_is_flagged(self):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("t1", files=["docs/x.md"],
                      verify="test -f docs/x.md && echo '✅ da' || echo '⚠️ fehlt'"),
        ])
        findings = run_peer_review(plan)
        assert any(
            f["check"] == "verify_executable" and f["task_id"] == "t1" for f in findings
        ), f"nicht fehlschlagbarer verify unentdeckt: {findings}"

    def test_pipe_cat_and_exit_zero_are_flagged(self):
        from plan_follow.plan_peer_review import run_peer_review

        for cmd in ("pytest tests | cat", "make test; exit 0"):
            plan = make_plan([make_task("t1", files=["a.py"], verify=cmd)])
            findings = run_peer_review(plan)
            assert any(f["check"] == "verify_executable" for f in findings), (
                f"'{cmd}' wurde nicht geflaggt"
            )

    def test_broken_syntax_is_flagged(self):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("t1", files=["a.py"], verify="if [ -f a.py ]; then echo ok"),
        ])
        findings = run_peer_review(plan)
        assert any(f["check"] == "verify_executable" for f in findings), (
            f"Syntaxfehler unentdeckt: {findings}"
        )

    def test_sane_verify_is_not_flagged(self):
        from plan_follow.plan_peer_review import run_peer_review

        plan = make_plan([
            make_task("t1", files=["docs/x.md"], verify="test -s docs/x.md"),
            make_task("t2", files=["a.py"],
                      verify="grep -q 'def main' a.py && echo found"),
        ])
        findings = run_peer_review(plan)
        assert not any(f["check"] == "verify_executable" for f in findings), findings

    def test_check_is_registered(self):
        from plan_follow.plan_peer_review import PEER_REVIEW_CHECKS

        assert any(c["id"] == "verify_executable" for c in PEER_REVIEW_CHECKS)


class TestAppliedFixesCounting:
    """Ein Fix, der nichts aendert, ist keine Anwendung (P3-18)."""

    def test_noop_fix_is_not_counted(self, monkeypatch, tmp_path):
        from plan_follow import plan_peer_review
        from plan_follow.tools import task as task_mod

        calls = {"n": 0}

        def fake_review(plan):
            calls["n"] += 1
            if calls["n"] > 1:  # nach dem Auto-Fix ist alles sauber
                return []
            return [{
                "severity": "important", "check": "noop", "task_id": "t1",
                "description": "Fix ohne Wirkung",
                # t1 hat bereits depends_on=[] -> keine Aenderung
                "fix": {"depends_on": []},
            }]

        monkeypatch.setattr(plan_peer_review, "run_peer_review", fake_review)

        out = task_mod.create_plan(
            "Noop-Fix", [{"id": "t1", "name": "T1", "verify": "true",
                          "depends_on": []}],
        )
        text = str(out)
        assert "1 auto-fixes angewendet" not in text, (
            f"Fix ohne Wirkung wurde als angewandt gezaehlt: {text[:400]}"
        )
        assert "0 auto-fixes angewendet" in text or "auto-fixes" not in text, text[:400]


class TestDependsOnHeuristicNoise:
    """Die depends_on-Heuristik darf nicht bei jedem Task Alarm schlagen (P3-19).

    Bis 0.5.43 pruefte sie ``word in task_name`` gegen {use,run,test,deploy,
    migrate,update,build} und meldete damit jeden Task mit "Tests", "Runner"
    oder "because" — Severity IMPORTANT, mit einem Fix-Platzhalter
    ``{"depends_on": []}``, der nichts aenderte.
    """

    @staticmethod
    def _dep_findings(plan):
        from plan_follow.plan_peer_review import run_peer_review

        return [f for f in run_peer_review(plan) if f["check"] == "depends_on"]

    def test_substring_hits_do_not_fire(self):
        plan = make_plan([
            make_task("p1", name="Because of the cache",
                      files=["a.py"], verify="pytest"),
            make_task("p2", name="Add runner helper",
                      files=["a.py"], verify="pytest"),
            make_task("p3", name="Rebuild the index",
                      files=["a.py"], verify="pytest"),
        ])
        assert self._dep_findings(plan) == []

    def test_no_setup_task_means_no_finding(self):
        """Ohne Vorgaenger, auf den man sich beziehen koennte, gibt es nichts zu sagen."""
        plan = make_plan([
            make_task("p1", name="Use the API", files=["a.py"], verify="pytest"),
            make_task("p2", name="Test the client", files=["b.py"], verify="pytest"),
        ])
        assert self._dep_findings(plan) == []

    def test_setup_task_in_other_area_does_not_fire(self):
        plan = make_plan([
            make_task("p1", name="Setup database", files=["db.py"], verify="pytest"),
            make_task("p2", name="Use the API", files=["api.py"], verify="pytest"),
        ])
        assert self._dep_findings(plan) == [], (
            "verschiedene Dateibereiche sind kein Beleg fuer eine Abhaengigkeit"
        )

    def test_real_candidate_is_named_and_not_applied(self):
        plan = make_plan([
            make_task("p1", name="Setup DB", files=["db.py"], verify="pytest"),
            make_task("p2", name="Run migration", files=["db.py"], verify="pytest"),
        ])
        findings = self._dep_findings(plan)
        assert len(findings) == 1
        finding = findings[0]
        assert finding["task_id"] == "p2"
        assert "p1" in finding["description"], "Kandidat muss benannt sein"
        assert finding["severity"] == "cosmetic"
        assert finding["fix"] == {}, "kein Platzhalter-Fix, der nichts aendert"
        assert finding["suggestion"] == {"depends_on": ["p1"]}

    def test_suggestion_is_not_applied_by_apply_findings(self):
        from plan_follow.plan_peer_review import apply_findings

        plan = make_plan([
            make_task("p1", name="Setup DB", files=["db.py"], verify="pytest"),
            make_task("p2", name="Run migration", files=["db.py"], verify="pytest"),
        ])
        updated = apply_findings(plan, self._dep_findings(plan))
        assert updated["tasks"]["p2"]["depends_on"] == [], (
            "ein Hinweis darf die Abhaengigkeiten nicht setzen"
        )
