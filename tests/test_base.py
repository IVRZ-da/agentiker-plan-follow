"""Coverage tests for plan_follow/tools/base.py — push coverage from 85% to 90%."""

import pytest

# ═══════════════════════════════════════════════════════════════════════════════
# Line 31: get_session_id fallback (uuid4 when no env var)
# ═══════════════════════════════════════════════════════════════════════════════


class TestGetSessionIdFallback:
    def test_no_env_var_generates_uuid(self, monkeypatch):
        """Line 31: No HERMES_SESSION_ID/SESSION_ID → uuid4 fallback."""
        monkeypatch.delenv("HERMES_SESSION_ID", raising=False)
        monkeypatch.delenv("SESSION_ID", raising=False)
        from plan_follow.tools.base import get_session_id, reset_session_id

        reset_session_id()
        sid = get_session_id()
        assert sid is not None
        assert len(sid) == 36  # uuid4 format
        assert sid.count("-") == 4


# ═══════════════════════════════════════════════════════════════════════════════
# Lines 101-102, 109-110: _update_plans_index error handling
# ═══════════════════════════════════════════════════════════════════════════════


class TestUpdatePlansIndexErrors:
    def test_corrupt_index_json(self, monkeypatch, tmp_path):
        """Line 101-102: Corrupt plans_index.json → graceful handling."""
        from plan_follow.tools import resolver
        monkeypatch.setattr(resolver, "resolve_plans_index", lambda: tmp_path / "plans_index.json")
        monkeypatch.setattr(resolver, "resolve_plans_dir", lambda: tmp_path / "plans")
        monkeypatch.setattr(resolver, "resolve_roadmaps_dir", lambda: tmp_path / "roadmaps")

        # Create corrupt index
        corrupt = tmp_path / "plans_index.json"
        corrupt.write_text("{{{bad json")
        from plan_follow.tools.base import _ensure_dirs, _update_plans_index

        _ensure_dirs()
        # Should not raise (catches JSONDecodeError)
        _update_plans_index({"plan_id": "test-1", "goal": "test"})
        assert corrupt.exists()

    def test_unwritable_index(self, monkeypatch, tmp_path):
        """Line 109-110: OSError on write → warning logged."""
        from plan_follow.tools import resolver
        monkeypatch.setattr(resolver, "resolve_plans_index", lambda: tmp_path / "plans_index.json")
        monkeypatch.setattr(resolver, "resolve_plans_dir", lambda: tmp_path / "plans")
        monkeypatch.setattr(resolver, "resolve_roadmaps_dir", lambda: tmp_path / "roadmaps")

        from plan_follow.tools.base import _ensure_dirs, _update_plans_index

        _ensure_dirs()
        # Make index path a directory → write raises OSError
        idx_path = tmp_path / "plans_index.json"
        idx_path.mkdir(parents=True, exist_ok=True)
        # Should not raise (catches OSError)
        _update_plans_index({"plan_id": "test-2", "goal": "test"})


# ═══════════════════════════════════════════════════════════════════════════════
# Lines 119-120, 127-128: _clear_plans_index error handling
# ═══════════════════════════════════════════════════════════════════════════════


class TestClearPlansIndexErrors:
    def test_clear_corrupt_index(self, monkeypatch, tmp_path):
        """Line 119-120: Corrupt index → graceful handling."""
        from plan_follow.tools import resolver
        monkeypatch.setattr(resolver, "resolve_plans_index", lambda: tmp_path / "plans_index.json")

        corrupt = tmp_path / "plans_index.json"
        corrupt.write_text("{{{bad json")
        from plan_follow.tools.base import _clear_plans_index

        _clear_plans_index()
        assert corrupt.exists()

    def test_clear_unwritable(self, monkeypatch, tmp_path):
        """Line 127-128: OSError on clear write."""
        from plan_follow.tools import resolver
        monkeypatch.setattr(resolver, "resolve_plans_index", lambda: tmp_path / "plans_index.json")

        idx_path = tmp_path / "plans_index.json"
        idx_path.mkdir(parents=True, exist_ok=True)
        from plan_follow.tools.base import _clear_plans_index

        _clear_plans_index()


# ═══════════════════════════════════════════════════════════════════════════════
# Lines 150-151, 167-168: _recover_plan_from_disk error handling
# ═══════════════════════════════════════════════════════════════════════════════


class TestRecoverFromDiskErrors:
    def test_corrupt_index_in_recover(self, monkeypatch, tmp_path):
        """Line 150-151: corrupt index → fall through to file scan."""
        from plan_follow.tools import base as _base_mod

        monkeypatch.setattr(_base_mod, "resolve_plans_index", lambda: tmp_path / "plans_index.json")
        monkeypatch.setattr(_base_mod, "resolve_plans_dir", lambda: tmp_path)
        monkeypatch.setattr(_base_mod, "resolve_roadmaps_dir", lambda: tmp_path / "roadmaps")

        corrupt = tmp_path / "plans_index.json"
        corrupt.write_text("{{{bad json")
        # Ensure no valid plan files exist in tmp_path
        result = _base_mod._recover_plan_from_disk()
        assert result is None  # no valid plan found

    def test_corrupt_plan_file(self, monkeypatch, tmp_path):
        """Line 167-168: corrupt plan .json → skip."""
        from plan_follow.tools import base as _base_mod

        monkeypatch.setattr(_base_mod, "resolve_plans_index", lambda: tmp_path / "plans_index.json")
        monkeypatch.setattr(_base_mod, "resolve_plans_dir", lambda: tmp_path)
        monkeypatch.setattr(_base_mod, "resolve_roadmaps_dir", lambda: tmp_path / "roadmaps")

        # No index, but a corrupt plan file
        bad_plan = tmp_path / "some-plan.json"
        bad_plan.write_text("{{{bad json")
        result = _base_mod._recover_plan_from_disk()
        assert result is None


# ═══════════════════════════════════════════════════════════════════════════════
# Lines 258, 260, 262, 264, 266: __getattr__ backward compat
# ═══════════════════════════════════════════════════════════════════════════════


class TestModuleGetattr:
    def test_backward_compat_attrs_all(self):
        """Lines 258-266: __getattr__ returns STATE attributes."""
        import plan_follow.tools.base as base_mod

        # Before accessing, ensure STATE values are set
        from plan_follow.tools.state import STATE

        STATE.active_plan = {"test": "plan"}
        STATE.active_plan_id = "test-123"
        STATE.tool_metrics = {}
        STATE.drift_warnings = ["warn1"]
        STATE.session_id = "sess-abc"

        assert base_mod._active_plan == {"test": "plan"}
        assert base_mod._active_plan_id == "test-123"
        assert base_mod._tool_metrics == {}
        assert base_mod._drift_warnings == ["warn1"]
        assert base_mod._SESSION_ID == "sess-abc"

    def test_getattr_raises_attribute_error(self):
        """Line 267: unknown attr → AttributeError."""
        import plan_follow.tools.base as base_mod

        with pytest.raises(AttributeError):
            _ = base_mod.nonexistent_attr


# ═══════════════════════════════════════════════════════════════════════════════
# _get_active_plan: fts5-Memory-Recovery (best-effort) — ersetzt Honcho seit 0.5.47
# ═══════════════════════════════════════════════════════════════════════════════


class TestGetActivePlanMemoryRecovery:
    def _base_state(self, monkeypatch):
        import types

        from plan_follow.tools import base as _base_mod

        ns = types.SimpleNamespace(active_plan=None, active_plan_id=None)
        monkeypatch.setattr(_base_mod, "STATE", ns)
        monkeypatch.setattr(_base_mod, "_recover_plan_from_disk", lambda: None)
        return _base_mod, ns

    def test_memory_error_returns_none(self, monkeypatch):
        """Recovery-Exception → None, kein Crash."""
        _base_mod, _ = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: (_ for _ in ()).throw(RuntimeError("Memory down")),
        )
        assert _base_mod._get_active_plan() is None

    def test_missing_plan_file_is_not_adopted(self, monkeypatch):
        """Memory kennt eine plan_id, die Datei fehlt → keine Adoption."""
        _base_mod, _ = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: {"plan_id": "weg", "status": "active"},
        )
        monkeypatch.setattr(_base_mod, "_load_plan", lambda pid: None)
        assert _base_mod._get_active_plan() is None

    def test_done_status_is_not_adopted(self, monkeypatch):
        """Abgeschlossener Plan (status=done) wird nicht wieder aktiviert."""
        _base_mod, _ = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: {"plan_id": "p1", "status": "done"},
        )
        monkeypatch.setattr(_base_mod, "_load_plan", lambda pid: {"plan_id": pid})
        assert _base_mod._get_active_plan() is None

    def test_plan_without_current_task_is_not_adopted(self, monkeypatch):
        """Abgebrochen/fertig: Datei liegt noch da, current_task ist None."""
        _base_mod, _ = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: {"plan_id": "p1", "status": "active"},
        )
        monkeypatch.setattr(
            _base_mod, "_load_plan",
            lambda pid: {"plan_id": pid, "current_task": None, "tasks": {}},
        )
        assert _base_mod._get_active_plan() is None

    def test_path_traversal_plan_id_is_rejected(self, monkeypatch):
        """Eine manipulative plan_id darf nicht aus PLANS_DIR herausfuehren."""
        _base_mod, _ = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: {"plan_id": "../outside", "status": "active"},
        )
        called = []
        monkeypatch.setattr(_base_mod, "_load_plan", lambda pid: called.append(pid))
        assert _base_mod._get_active_plan() is None
        assert called == [], "_load_plan darf fuer ungueltige IDs nie laufen"

    def test_active_plan_is_adopted(self, monkeypatch):
        """Aktiver Plan mit existierender Datei wird adoptiert."""
        _base_mod, ns = self._base_state(monkeypatch)
        import plan_follow.tools.coordination as _coord
        import plan_follow.tools.task as _task

        monkeypatch.setattr(
            _coord, "_memory_recent_state",
            lambda: {"plan_id": "p1", "status": "in_progress"},
        )
        plan = {"plan_id": "p1", "current_task": "T1", "tasks": {}}
        monkeypatch.setattr(_base_mod, "_load_plan", lambda pid: plan)

        def _set(pid):
            ns.active_plan = plan
            ns.active_plan_id = pid
            return True

        monkeypatch.setattr(_task, "set_active_plan", _set)
        assert _base_mod._get_active_plan() == plan


# ═══════════════════════════════════════════════════════════════════════════════
# v0.5.32: plans_index-Timestamps immer UTC-aware (vorher naiv/lokal gemischt)
# ═══════════════════════════════════════════════════════════════════════════════

class TestSafePlanId:
    """Die Traversal-Huerde darf echte (auch Legacy-)Plan-IDs nicht blockieren."""

    @pytest.mark.parametrize("pid", [
        "../outside", "a/b", "a\\b", ".hidden", "a..b", "", "x" * 201,
    ])
    def test_rejects_path_parts(self, pid):
        from plan_follow.tools.base import _safe_plan_id

        assert _safe_plan_id(pid) is False

    @pytest.mark.parametrize("pid", [
        "2026-12-02-bug-hunt-plan-follow-plugin-honcho-bezug",
        "2026-11-18-analyse-&-plan:-code-verständnis-des-agenten",
    ])
    def test_accepts_legacy_ids(self, pid):
        from plan_follow.tools.base import _safe_plan_id

        assert _safe_plan_id(pid) is True


class TestIndexTimestamps:
    def test_naive_value_is_normalized_to_utc(self):
        from plan_follow.tools.base import _to_utc_iso
        out = _to_utc_iso("2026-11-10T18:16:44")
        assert out.endswith("+00:00"), out

    def test_aware_value_kept_as_utc(self):
        from plan_follow.tools.base import _to_utc_iso
        out = _to_utc_iso("2026-11-10T18:16:44+02:00")
        assert out.endswith("+00:00")
        assert "16:16:44" in out  # 18:16+02:00 = 16:16 UTC

    def test_empty_and_garbage(self):
        from plan_follow.tools.base import _to_utc_iso
        assert _to_utc_iso("") == ""
        assert _to_utc_iso(None) == ""
        assert _to_utc_iso("kein-datum") == "kein-datum"

    def test_index_fields_are_comparable(self):
        """last_updated - active_since darf nicht am tz-Mix scheitern."""
        import json
        from datetime import datetime, timezone

        from plan_follow import plan_core
        from plan_follow.tools.base import _update_plans_index

        plan = {
            "plan_id": "ts-test-plan",
            "goal": "Timestamp-Test",
            "created": "2026-11-10T18:16:44",  # naiv, wie ein Legacy-Plan
            "current_task": "t1",
            "tasks": {"t1": {"id": "t1", "status": "pending"}},
        }
        _update_plans_index(plan)
        index = json.loads(
            (plan_core.PLANS_DIR / "plans_index.json").read_text(encoding="utf-8")
        )
        since = datetime.fromisoformat(index["active_since"])
        updated = datetime.fromisoformat(index["last_updated"])
        assert since.tzinfo is not None and updated.tzinfo is not None
        assert updated >= since
        assert (updated - since).total_seconds() >= 0
        assert since.astimezone(timezone.utc).isoformat() == index["active_since"]

    def test_completed_plan_is_not_indexed_as_active(self):
        """Ein Plan ohne current_task darf nicht als aktiv im Index stehen."""
        import json

        from plan_follow import plan_core
        from plan_follow.tools.base import _update_plans_index

        plan = {
            "plan_id": "done-plan",
            "goal": "Fertig",
            "created": "2026-11-11T09:00:00+00:00",
            "current_task": None,
            "tasks": {"t1": {"id": "t1", "status": "completed"}},
        }
        _update_plans_index(plan)
        index = json.loads(
            (plan_core.PLANS_DIR / "plans_index.json").read_text(encoding="utf-8")
        )
        assert "active_plan_id" not in index
        assert "active_since" not in index
        assert "last_updated" in index
