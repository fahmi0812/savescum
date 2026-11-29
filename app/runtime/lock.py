from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from app.config import (
    MISSION_LOCK_PATH,
    POINTER_TTL_SECONDS,
    RATE_LIMIT_STARTS_PER_MIN,
)
from app.models import LockStatus, ResumePointer, RunPhase

ACTIVE_LOCK_PHASES: frozenset[RunPhase] = frozenset(
    {
        RunPhase.RUNNING,
        RunPhase.REWINDING,
        RunPhase.PENDING_RESUME,
        RunPhase.RESUMING,
    }
)


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


class MissionLockManager:
    """Two-layer mission lock:
    - Layer 1: in-process RLock + fcntl.flock + atomic JSON lease at <data_dir>/mission.lock
    - Layer 2: External ResumePointer phase + expires_at awareness across disk rewind
    """

    def __init__(
        self,
        lock_path: Path | None = None,
        ttl_seconds: int = POINTER_TTL_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
        service_boot_id: str | None = None,
    ) -> None:
        self.lock_path: Path = lock_path or MISSION_LOCK_PATH
        self.flock_path: Path = self.lock_path.with_name(f"{self.lock_path.name}.flock")
        self.ttl_seconds: int = ttl_seconds
        self._now_fn: Callable[[], datetime] = now_fn or (lambda: datetime.now(timezone.utc))
        self.service_boot_id: str | None = service_boot_id
        self._thread_lock = threading.RLock()

    def _now(self) -> datetime:
        dt = self._now_fn()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    @contextmanager
    def _locked_file(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self._thread_lock:
            with open(self.flock_path, "a+", encoding="utf-8") as flock_fh:
                fcntl.flock(flock_fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(flock_fh.fileno(), fcntl.LOCK_UN)

    def _read_local_lease_unlocked(self) -> dict[str, Any] | None:
        if not self.lock_path.exists():
            return None
        try:
            raw = json.loads(self.lock_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return raw if isinstance(raw, dict) else None

    def _write_local_lease_unlocked(self, payload: dict[str, Any]) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.lock_path.with_name(f"{self.lock_path.name}.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.lock_path)

    def _clear_local_lease_unlocked(self) -> None:
        self.lock_path.unlink(missing_ok=True)

    def _local_lock_status_unlocked(self, now: datetime) -> LockStatus:
        data = self._read_local_lease_unlocked()
        if not data:
            return LockStatus(locked=False)

        lease_boot_id = data.get("service_boot_id")
        if self.service_boot_id and lease_boot_id and lease_boot_id != self.service_boot_id:
            # Stale ext4 lock from a prior boot / pre-restore checkpoint -> clear so Layer 2 pointer governs
            self._clear_local_lease_unlocked()
            return LockStatus(locked=False)

        run_id = data.get("run_id")
        raw_phase = data.get("phase")
        expires_at_str = data.get("expires_at")
        expires_dt = _parse_iso_utc(expires_at_str)

        try:
            phase = RunPhase(raw_phase) if raw_phase else None
        except ValueError:
            phase = None

        if not run_id or phase not in ACTIVE_LOCK_PHASES or expires_dt is None or expires_dt <= now:
            # Expired or terminal/corrupt lease -> reclaim automatically
            self._clear_local_lease_unlocked()
            return LockStatus(locked=False)

        return LockStatus(
            locked=True,
            owner_run_id=str(run_id),
            phase=phase,
            expires_at=expires_at_str,
        )

    def _pointer_lock_status(
        self,
        active_pointer: ResumePointer | None,
        now: datetime,
    ) -> LockStatus:
        if active_pointer is None:
            return LockStatus(locked=False)
        if active_pointer.phase not in ACTIVE_LOCK_PHASES:
            return LockStatus(locked=False)
        expires_dt = _parse_iso_utc(active_pointer.expires_at)
        if expires_dt is None or expires_dt <= now:
            return LockStatus(locked=False)
        return LockStatus(
            locked=True,
            owner_run_id=active_pointer.run_id,
            phase=active_pointer.phase,
            expires_at=active_pointer.expires_at,
        )

    def check_active_lock(
        self,
        active_pointer: ResumePointer | None = None,
    ) -> LockStatus:
        with self._locked_file():
            now = self._now()
            local_status = self._local_lock_status_unlocked(now)
            if local_status.locked:
                return local_status
            return self._pointer_lock_status(active_pointer, now)

    def get_status(
        self,
        active_pointer: ResumePointer | None = None,
    ) -> LockStatus:
        return self.check_active_lock(active_pointer=active_pointer)

    def get_lease_metadata(self) -> dict[str, Any] | None:
        with self._locked_file():
            now = self._now()
            status = self._local_lock_status_unlocked(now)
            if not status.locked:
                return None
            return self._read_local_lease_unlocked()

    def acquire(
        self,
        run_id: str,
        namespace: str,
        scenario_id: str,
        phase: RunPhase | str = RunPhase.RUNNING,
        active_pointer: ResumePointer | None = None,
    ) -> tuple[bool, LockStatus]:
        target_phase = phase if isinstance(phase, RunPhase) else RunPhase(phase)
        with self._locked_file():
            now = self._now()
            local_status = self._local_lock_status_unlocked(now)
            if local_status.locked and local_status.owner_run_id != run_id:
                return False, local_status

            pointer_status = self._pointer_lock_status(active_pointer, now)
            if pointer_status.locked and pointer_status.owner_run_id != run_id:
                return False, pointer_status

            expires_at = (now + timedelta(seconds=self.ttl_seconds)).isoformat()
            acquired_at = now.isoformat()
            payload = {
                "run_id": run_id,
                "namespace": namespace,
                "scenario_id": scenario_id,
                "phase": target_phase.value,
                "acquired_at": acquired_at,
                "expires_at": expires_at,
            }
            if self.service_boot_id is not None:
                payload["service_boot_id"] = self.service_boot_id
            self._write_local_lease_unlocked(payload)
            return True, LockStatus(
                locked=True,
                owner_run_id=run_id,
                phase=target_phase,
                expires_at=expires_at,
            )

    def update_phase(
        self,
        run_id: str,
        phase: RunPhase | str,
        extend_ttl: bool = True,
    ) -> LockStatus:
        target_phase = phase if isinstance(phase, RunPhase) else RunPhase(phase)
        with self._locked_file():
            now = self._now()
            data = self._read_local_lease_unlocked()
            if not data or data.get("run_id") != run_id:
                return LockStatus(locked=False)

            if target_phase not in ACTIVE_LOCK_PHASES:
                self._clear_local_lease_unlocked()
                return LockStatus(locked=False)

            expires_at = data.get("expires_at")
            if extend_ttl or not expires_at:
                expires_at = (now + timedelta(seconds=self.ttl_seconds)).isoformat()

            data["phase"] = target_phase.value
            data["expires_at"] = expires_at
            self._write_local_lease_unlocked(data)
            return LockStatus(
                locked=True,
                owner_run_id=run_id,
                phase=target_phase,
                expires_at=expires_at,
            )

    def release(self, run_id: str | None = None) -> bool:
        with self._locked_file():
            data = self._read_local_lease_unlocked()
            if not data:
                return False
            if run_id is not None and data.get("run_id") != run_id:
                now = self._now()
                status = self._local_lock_status_unlocked(now)
                if status.locked:
                    return False
                return False
            self._clear_local_lease_unlocked()
            return True


class StartRateLimiter:
    """Sliding-window in-memory rate limiter (default 20 requests / 60s)."""

    def __init__(
        self,
        max_requests: int = RATE_LIMIT_STARTS_PER_MIN,
        window_seconds: float = 60.0,
        clock_fn: Callable[[], float] | None = None,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock_fn: Callable[[], float] = clock_fn or time.monotonic
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str = "global") -> bool:
        now = self._clock_fn()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(key, None)
