from __future__ import annotations

from app.config import RuntimePaths, resolve_paths
from app.runtime.base import (
    CheckpointSlot,
    RestoreResult,
    SpriteRuntime,
    read_process_rss_mb,
    utc_now_iso,
)
from app.runtime.live_sprite import LiveSpriteRuntime
from app.runtime.local_sim import LocalSnapshotRuntime, rmtree_force_writable
from app.runtime.lock import ACTIVE_LOCK_PHASES, MissionLockManager, StartRateLimiter


def create_runtime(paths: RuntimePaths | None = None) -> SpriteRuntime:
    resolved = paths or resolve_paths()
    if resolved.runtime_mode == "live":
        return LiveSpriteRuntime(resolved)
    return LocalSnapshotRuntime(resolved)


__all__ = [
    "ACTIVE_LOCK_PHASES",
    "CheckpointSlot",
    "LiveSpriteRuntime",
    "LocalSnapshotRuntime",
    "MissionLockManager",
    "RestoreResult",
    "SpriteRuntime",
    "StartRateLimiter",
    "create_runtime",
    "read_process_rss_mb",
    "rmtree_force_writable",
    "utc_now_iso",
]
