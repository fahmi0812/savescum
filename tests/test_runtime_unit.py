from __future__ import annotations

import json
import os
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.config import (
    APP_ROOT,
    RATE_LIMIT_STARTS_PER_MIN,
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SQLITE_MINEFIELD,
    resolve_paths,
)
from app.models import ResumePointer, RunPhase
from app.runtime import (
    CheckpointSlot,
    LiveSpriteRuntime,
    LocalSnapshotRuntime,
    MissionLockManager,
    StartRateLimiter,
    rmtree_force_writable,
)


def test_local_snapshot_restore_sentinel_symlink_perms_and_dot_config(tmp_path: Path) -> None:
    paths = resolve_paths(local_root=tmp_path, runtime_mode="local")
    rt = LocalSnapshotRuntime(paths)

    ledger_dir = paths.workspace_dir / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    target_v1 = ledger_dir / "v1.sql"
    target_v2 = ledger_dir / "v2.sql"
    target_v1.write_text("-- schema v1\n", encoding="utf-8")
    target_v2.write_text("-- schema v2\n", encoding="utf-8")

    schema_meta = ledger_dir / "schema_meta.json"
    schema_meta.write_text('{"version": 1}\n', encoding="utf-8")
    os.chmod(schema_meta, 0o644)

    active_link = ledger_dir / "active_schema.link"
    active_link.symlink_to("v1.sql")

    # Pre-existing unrelated file in .config should survive restore
    existing_cfg = paths.runtime_home / ".config" / "savescum_agent" / "existing.conf"
    existing_cfg.parent.mkdir(parents=True, exist_ok=True)
    existing_cfg.write_text("keep=true\n", encoding="utf-8")

    # Take SLOT 1 snapshot BEFORE sentinel and BEFORE destructive mutations
    slot = rt.create_checkpoint(
        label="savescum:ns_1234abcd:run_1:slot1",
        scenario_id=SCENARIO_SQLITE_MINEFIELD,
    )
    assert slot.reused is False
    assert rt.verify_checkpoint_exists(slot.slot_id) is True

    # Write orchestrator sentinel AFTER snapshot
    sentinel_path = rt.ensure_sentinel(SCENARIO_SQLITE_MINEFIELD)
    assert sentinel_path.exists()
    assert rt.has_sentinel() is True

    # Mutate workspace: overwrite file, chmod 0o444, flip symlink, write last_run.conf
    schema_meta.write_text('{"version": 2, "corrupted": true}\n', encoding="utf-8")
    os.chmod(schema_meta, 0o444)
    active_link.unlink()
    active_link.symlink_to("v2.sql")

    last_run_conf = paths.runtime_home_config_path
    last_run_conf.parent.mkdir(parents=True, exist_ok=True)
    last_run_conf.write_text("last_script=migrate_v2.py\n", encoding="utf-8")

    old_boot_id = rt.service_boot_id
    res = rt.trigger_restore(slot.slot_id)

    assert res.accepted is True
    assert res.mode == "local"
    assert res.restored_immediately is True
    assert rt.has_sentinel() is False
    assert not sentinel_path.exists()

    # Restored file content, 0o644 permission, and symlink target
    assert schema_meta.read_text(encoding="utf-8") == '{"version": 1}\n'
    restored_mode = stat.S_IMODE(os.stat(schema_meta).st_mode)
    assert restored_mode == 0o644
    assert active_link.is_symlink()
    assert os.readlink(active_link) == "v1.sql"

    # Surface #4 (.config/savescum_agent/last_run.conf) vanished, pre-existing kept
    assert not last_run_conf.exists()
    assert existing_cfg.read_text(encoding="utf-8") == "keep=true\n"

    # Service boot ID rotated
    assert rt.service_boot_id != old_boot_id
    assert rt.get_rss_mb() > 0.0


def test_local_snapshot_restore_removes_dot_config_when_absent_at_snapshot(tmp_path: Path) -> None:
    paths = resolve_paths(local_root=tmp_path, runtime_mode="local")
    rt = LocalSnapshotRuntime(paths)

    (paths.workspace_dir / "state.txt").write_text("clean", encoding="utf-8")
    assert not (paths.runtime_home / ".config").exists()

    slot = rt.create_checkpoint("slot1", SCENARIO_CONFIG_LABYRINTH)
    rt.ensure_sentinel(SCENARIO_CONFIG_LABYRINTH)

    paths.runtime_home_config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.runtime_home_config_path.write_text("dirty=1\n", encoding="utf-8")

    res = rt.trigger_restore(slot.slot_id)
    assert res.accepted is True
    assert rt.has_sentinel() is False
    assert not paths.runtime_home_config_path.exists()
    assert not (paths.runtime_home / ".config").exists()


def test_local_snapshot_reuse_clean_slot(tmp_path: Path) -> None:
    paths = resolve_paths(local_root=tmp_path, runtime_mode="local")
    rt = LocalSnapshotRuntime(paths)

    s1 = rt.create_checkpoint("run1-slot1", SCENARIO_SQLITE_MINEFIELD, reuse_clean=True)
    assert s1.reused is False

    s1_reused = rt.create_checkpoint("run2-slot1", SCENARIO_SQLITE_MINEFIELD, reuse_clean=True)
    assert s1_reused.reused is True
    assert s1_reused.slot_id == s1.slot_id

    # Different scenario must NOT reuse S1's slot
    s2 = rt.create_checkpoint("run1-s2-slot1", SCENARIO_CONFIG_LABYRINTH, reuse_clean=True)
    assert s2.reused is False
    assert s2.slot_id != s1.slot_id

    # reuse_clean=False forces new checkpoint
    s1_fresh = rt.create_checkpoint("run3-slot1", SCENARIO_SQLITE_MINEFIELD, reuse_clean=False)
    assert s1_fresh.reused is False
    assert s1_fresh.slot_id != s1.slot_id

    assert len(rt.list_checkpoints()) == 3


def test_rmtree_force_writable_rejects_outside_allowed_root(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(ValueError):
        rmtree_force_writable(outside, allowed_root=allowed)
    with pytest.raises(ValueError):
        rmtree_force_writable(allowed, allowed_root=allowed)


def test_mission_lock_lapis1_ttl_and_lapis2_resume_pointer(tmp_path: Path) -> None:
    clock = [datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)]
    lock_path = tmp_path / "data" / "mission.lock"
    mgr = MissionLockManager(lock_path=lock_path, ttl_seconds=90, now_fn=lambda: clock[0])

    # Run A acquires lock
    ok_a, status_a = mgr.acquire("run_A", "ns_1111aaaa", SCENARIO_SQLITE_MINEFIELD, RunPhase.RUNNING)
    assert ok_a is True
    assert status_a.locked is True
    assert status_a.owner_run_id == "run_A"
    assert status_a.phase == RunPhase.RUNNING

    # Run B is rejected while Run A is active
    ok_b, status_b = mgr.acquire("run_B", "ns_2222bbbb", SCENARIO_SQLITE_MINEFIELD, RunPhase.RUNNING)
    assert ok_b is False
    assert status_b.locked is True
    assert status_b.owner_run_id == "run_A"

    # Run A updates phase to REWINDING and extends TTL
    clock[0] += timedelta(seconds=30)
    updated = mgr.update_phase("run_A", RunPhase.REWINDING, extend_ttl=True)
    assert updated.locked is True
    assert updated.phase == RunPhase.REWINDING

    # Still locked at +89s from update
    clock[0] += timedelta(seconds=89)
    assert mgr.check_active_lock().locked is True

    # Past 90s TTL -> auto-reclaim -> Run B succeeds
    clock[0] += timedelta(seconds=2)
    assert mgr.check_active_lock().locked is False
    ok_b2, status_b2 = mgr.acquire("run_B", "ns_2222bbbb", SCENARIO_SQLITE_MINEFIELD, RunPhase.RUNNING)
    assert ok_b2 is True
    assert status_b2.owner_run_id == "run_B"

    # Run A cannot release Run B's lock; Run B can release its own
    assert mgr.release("run_A") is False
    assert mgr.release("run_B") is True
    assert mgr.check_active_lock().locked is False

    # Lapis 2: External ResumePointer protects during rewind even without local mission.lock
    active_ptr = ResumePointer(
        run_id="run_C",
        namespace="ns_3333cccc",
        scenario_id=SCENARIO_SQLITE_MINEFIELD,
        slot_id="cp_12345",
        next_timeline=2,
        phase=RunPhase.REWINDING,
        expires_at=(clock[0] + timedelta(seconds=60)).isoformat(),
        prev_service_boot_id="boot_1",
    )
    status_l2 = mgr.check_active_lock(active_pointer=active_ptr)
    assert status_l2.locked is True
    assert status_l2.owner_run_id == "run_C"

    ok_d, status_d = mgr.acquire(
        "run_D",
        "ns_4444dddd",
        SCENARIO_SQLITE_MINEFIELD,
        active_pointer=active_ptr,
    )
    assert ok_d is False
    assert status_d.owner_run_id == "run_C"

    # Same run_C can resume/re-acquire against its own pointer
    ok_c, status_c = mgr.acquire(
        "run_C",
        "ns_3333cccc",
        SCENARIO_SQLITE_MINEFIELD,
        phase=RunPhase.RESUMING,
        active_pointer=active_ptr,
    )
    assert ok_c is True
    assert status_c.owner_run_id == "run_C"
    mgr.release("run_C")

    # Closed pointer does not block
    closed_ptr = active_ptr.model_copy(update={"phase": RunPhase.CLOSED})
    ok_d2, _ = mgr.acquire(
        "run_D",
        "ns_4444dddd",
        SCENARIO_SQLITE_MINEFIELD,
        active_pointer=closed_ptr,
    )
    assert ok_d2 is True


def test_start_rate_limiter_20_per_minute() -> None:
    now = [1000.0]
    limiter = StartRateLimiter(max_requests=RATE_LIMIT_STARTS_PER_MIN, window_seconds=60.0, clock_fn=lambda: now[0])

    for i in range(20):
        assert limiter.allow("demo") is True, f"Request {i + 1} should be allowed"

    assert limiter.allow("demo") is False
    # Other key still has its own bucket
    assert limiter.allow("other") is True

    # Advance past 60s window -> allowed again
    now[0] += 60.1
    assert limiter.allow("demo") is True


def test_live_sprite_runtime_static_no_delete_and_mocked_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_file = APP_ROOT / "runtime" / "live_sprite.py"
    source = live_file.read_text(encoding="utf-8")
    assert "checkpoints delete" not in source

    monkeypatch.setenv("SAVESCUM_RUNTIME_HOME", str(tmp_path / "sprite_home"))
    paths = resolve_paths(local_root=tmp_path, runtime_mode="live")
    rt = LiveSpriteRuntime(paths)

    create_proc = MagicMock(returncode=0, stdout=json.dumps({"id": "v12"}), stderr="")
    list_proc = MagicMock(
        returncode=0,
        stdout=json.dumps([{"id": "v12", "comment": "slot1", "created_at": "2026-11-28T00:00:00Z"}]),
        stderr="",
    )

    with patch("app.runtime.live_sprite.subprocess.run", side_effect=[create_proc, list_proc]) as mock_run:
        slot = rt.create_checkpoint("slot1", SCENARIO_SQLITE_MINEFIELD, reuse_clean=True)
        assert slot == CheckpointSlot(
            slot_id="v12",
            label="slot1",
            created_at=slot.created_at,
            scenario_id=SCENARIO_SQLITE_MINEFIELD,
            clean_golden=True,
            reused=False,
        )
        # Second call reuses cached slot after verifying via list
        reused_slot = rt.create_checkpoint("slot1", SCENARIO_SQLITE_MINEFIELD, reuse_clean=True)
        assert reused_slot.slot_id == "v12"
        assert reused_slot.reused is True
        assert mock_run.call_count == 2

    with patch("app.runtime.live_sprite.subprocess.Popen") as mock_popen:
        res = rt.trigger_restore("v12")
        assert res.accepted is True
        assert res.mode == "live"
        assert res.restored_immediately is False
        assert res.slot_id == "v12"
        mock_popen.assert_called_once()
        popen_args = mock_popen.call_args.args[0]
        assert popen_args[:2] == ["sh", "-c"]
        assert "sleep 1 && sprite-env checkpoints restore v12" in popen_args[2]
        assert mock_popen.call_args.kwargs["start_new_session"] is True
        assert mock_popen.call_args.kwargs["stdin"] is subprocess.DEVNULL
        assert mock_popen.call_args.kwargs["stdout"] is subprocess.DEVNULL
        assert mock_popen.call_args.kwargs["stderr"] is subprocess.DEVNULL


def test_lock_manager_clears_stale_lock_after_boot_id_change(tmp_path: Path) -> None:
    clock = [datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)]
    lock_path = tmp_path / "data" / "mission.lock"

    mgr_old = MissionLockManager(
        lock_path=lock_path,
        ttl_seconds=90,
        now_fn=lambda: clock[0],
        service_boot_id="boot_old",
    )
    ok_old, status_old = mgr_old.acquire(
        "run_old",
        "ns_1111aaaa",
        SCENARIO_SQLITE_MINEFIELD,
        RunPhase.RUNNING,
    )
    assert ok_old is True
    assert status_old.locked is True
    assert lock_path.exists()
    assert json.loads(lock_path.read_text(encoding="utf-8"))["service_boot_id"] == "boot_old"

    # Simulate service restart / post-restore new boot ID with unexpired stale mission.lock on ext4
    mgr_new = MissionLockManager(
        lock_path=lock_path,
        ttl_seconds=90,
        now_fn=lambda: clock[0],
        service_boot_id="boot_new",
    )
    status_new = mgr_new.check_active_lock()
    assert status_new.locked is False
    assert status_new.owner_run_id is None
    assert not lock_path.exists()

    # Without an external ResumePointer, a fresh mission can acquire cleanly under boot_new
    ok_new, acquired_new = mgr_new.acquire(
        "run_new",
        "ns_2222bbbb",
        SCENARIO_SQLITE_MINEFIELD,
        RunPhase.RUNNING,
    )
    assert ok_new is True
    assert acquired_new.locked is True
    assert acquired_new.owner_run_id == "run_new"
    assert json.loads(lock_path.read_text(encoding="utf-8"))["service_boot_id"] == "boot_new"

