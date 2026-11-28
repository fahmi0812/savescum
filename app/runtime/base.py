from __future__ import annotations

import resource
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.config import RuntimePaths, SENTINEL_FILENAME


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_process_rss_mb() -> float:
    status_path = Path("/proc/self/status")
    try:
        for line in status_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2:
                    kb = float(parts[1])
                    return round(kb / 1024.0, 2)
    except OSError:
        pass
    rss_kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return round(rss_kb / 1024.0, 2)


class CheckpointSlot(BaseModel):
    slot_id: str
    label: str
    created_at: str
    scenario_id: str
    clean_golden: bool = True
    reused: bool = False


@dataclass
class RestoreResult:
    accepted: bool
    slot_id: str
    mode: Literal["local", "live"]
    restored_immediately: bool
    message: str


class SpriteRuntime(ABC):
    runtime_mode: Literal["local", "live"]
    service_boot_id: str
    paths: RuntimePaths

    def __init__(self, paths: RuntimePaths) -> None:
        self.paths = paths
        self.service_boot_id = uuid.uuid4().hex[:12]

    @property
    def sentinel_path(self) -> Path:
        return self.paths.workspace_dir / SENTINEL_FILENAME

    def ensure_sentinel(self, scenario_id: str | None = None) -> Path:
        self.paths.workspace_dir.mkdir(parents=True, exist_ok=True)
        path = self.sentinel_path
        payload = (
            f"scenario_id={scenario_id or ''}\n"
            f"created_at={utc_now_iso()}\n"
            f"service_boot_id={self.service_boot_id}\n"
        )
        path.write_text(payload, encoding="utf-8")
        return path

    def has_sentinel(self) -> bool:
        return self.sentinel_path.exists() or self.sentinel_path.is_symlink()

    def clear_sentinel(self) -> None:
        self.sentinel_path.unlink(missing_ok=True)

    @abstractmethod
    def create_checkpoint(
        self,
        label: str,
        scenario_id: str,
        reuse_clean: bool = True,
    ) -> CheckpointSlot:
        ...

    @abstractmethod
    def list_checkpoints(self) -> list[CheckpointSlot]:
        ...

    @abstractmethod
    def verify_checkpoint_exists(self, slot_id: str) -> bool:
        ...

    @abstractmethod
    def trigger_restore(self, slot_id: str) -> RestoreResult:
        ...

    def rotate_service_boot_id(self) -> str:
        self.service_boot_id = uuid.uuid4().hex[:12]
        return self.service_boot_id

    def get_rss_mb(self) -> float:
        return read_process_rss_mb()
