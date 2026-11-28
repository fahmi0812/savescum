from __future__ import annotations

import json
import os
import shutil
import stat
import uuid
from pathlib import Path
from typing import Literal

from app.config import RuntimePaths, resolve_paths
from app.runtime.base import CheckpointSlot, RestoreResult, SpriteRuntime, utc_now_iso


def rmtree_force_writable(path: Path, allowed_root: Path | None = None) -> None:
    if not path.exists() and not path.is_symlink():
        return

    if allowed_root is not None:
        resolved_allowed = allowed_root.resolve()
        resolved_parent = path.parent.resolve()
        resolved_target = path.resolve() if not path.is_symlink() else (resolved_parent / path.name)
        if resolved_target == resolved_allowed or not resolved_target.is_relative_to(resolved_allowed):
            raise ValueError(f"Refusing to remove path outside allowed root: {path}")

    if path.is_symlink() or path.is_file():
        if not path.is_symlink():
            mode = stat.S_IMODE(os.lstat(path).st_mode)
            os.chmod(path, mode | stat.S_IWUSR | stat.S_IRUSR)
        path.unlink(missing_ok=True)
        return

    # Ensure root directory and all subdirectories/files (excluding symlinks) are writable
    root_mode = stat.S_IMODE(os.lstat(path).st_mode)
    os.chmod(path, root_mode | stat.S_IRWXU)

    for dirpath, dirnames, filenames in os.walk(path, topdown=True, followlinks=False):
        dp = Path(dirpath)
        for dname in dirnames:
            dpath = dp / dname
            if not dpath.is_symlink():
                dmode = stat.S_IMODE(os.lstat(dpath).st_mode)
                os.chmod(dpath, dmode | stat.S_IRWXU)
        for fname in filenames:
            fpath = dp / fname
            if not fpath.is_symlink():
                fmode = stat.S_IMODE(os.lstat(fpath).st_mode)
                os.chmod(fpath, fmode | stat.S_IWUSR | stat.S_IRUSR)

    shutil.rmtree(path)


class LocalSnapshotRuntime(SpriteRuntime):
    runtime_mode: Literal["local", "live"] = "local"

    def __init__(self, paths: RuntimePaths | None = None) -> None:
        resolved = paths or resolve_paths(runtime_mode="local")
        super().__init__(resolved)
        self.paths.slots_dir.mkdir(parents=True, exist_ok=True)
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.paths.workspace_dir.mkdir(parents=True, exist_ok=True)

    @property
    def registry_path(self) -> Path:
        return self.paths.slots_dir / "registry.json"

    @property
    def dot_config_dir(self) -> Path:
        return self.paths.runtime_home / ".config"

    def _load_registry(self) -> list[CheckpointSlot]:
        if not self.registry_path.exists():
            return []
        try:
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []
        slots: list[CheckpointSlot] = []
        for item in raw:
            if isinstance(item, dict):
                try:
                    slots.append(CheckpointSlot.model_validate(item))
                except Exception:
                    continue
        return slots

    def _save_registry(self, slots: list[CheckpointSlot]) -> None:
        self.paths.slots_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.registry_path.with_suffix(".json.tmp")
        payload = json.dumps([s.model_dump() for s in slots], indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.registry_path)

    def _slot_dir(self, slot_id: str) -> Path:
        return self.paths.slots_dir / slot_id

    def create_checkpoint(
        self,
        label: str,
        scenario_id: str,
        reuse_clean: bool = True,
    ) -> CheckpointSlot:
        slots = self._load_registry()

        if reuse_clean:
            for existing in reversed(slots):
                if (
                    existing.scenario_id == scenario_id
                    and existing.clean_golden
                    and self._slot_dir(existing.slot_id).is_dir()
                ):
                    return existing.model_copy(update={"reused": True})

        slot_id = f"cp_{uuid.uuid4().hex[:10]}"
        slot_dir = self._slot_dir(slot_id)
        if slot_dir.exists():
            rmtree_force_writable(slot_dir, self.paths.local_root)
        slot_dir.mkdir(parents=True, exist_ok=True)

        workspace_snap = slot_dir / "workspace"
        if self.paths.workspace_dir.exists():
            shutil.copytree(
                self.paths.workspace_dir,
                workspace_snap,
                symlinks=True,
                copy_function=shutil.copy2,
            )
        else:
            workspace_snap.mkdir(parents=True, exist_ok=True)

        if self.dot_config_dir.exists():
            config_snap = slot_dir / "dot_config"
            shutil.copytree(
                self.dot_config_dir,
                config_snap,
                symlinks=True,
                copy_function=shutil.copy2,
            )

        slot = CheckpointSlot(
            slot_id=slot_id,
            label=label,
            created_at=utc_now_iso(),
            scenario_id=scenario_id,
            clean_golden=True,
            reused=False,
        )
        slots.append(slot)
        self._save_registry(slots)
        return slot

    def list_checkpoints(self) -> list[CheckpointSlot]:
        slots = self._load_registry()
        return [s for s in slots if self._slot_dir(s.slot_id).is_dir()]

    def verify_checkpoint_exists(self, slot_id: str) -> bool:
        return any(s.slot_id == slot_id for s in self.list_checkpoints())

    def trigger_restore(self, slot_id: str) -> RestoreResult:
        if not self.verify_checkpoint_exists(slot_id):
            return RestoreResult(
                accepted=False,
                slot_id=slot_id,
                mode="local",
                restored_immediately=False,
                message=f"Checkpoint slot {slot_id!r} not found",
            )

        slot_dir = self._slot_dir(slot_id)
        workspace_snap = slot_dir / "workspace"
        config_snap = slot_dir / "dot_config"

        # Restore workspace_dir cleanly (handling 0o444 files / symlinks)
        if self.paths.workspace_dir.exists() or self.paths.workspace_dir.is_symlink():
            rmtree_force_writable(self.paths.workspace_dir, self.paths.local_root)
        if workspace_snap.exists():
            shutil.copytree(
                workspace_snap,
                self.paths.workspace_dir,
                symlinks=True,
                copy_function=shutil.copy2,
            )
        else:
            self.paths.workspace_dir.mkdir(parents=True, exist_ok=True)

        # Restore <runtime_home>/.config cleanly (removing post-snapshot files like last_run.conf)
        if self.dot_config_dir.exists() or self.dot_config_dir.is_symlink():
            rmtree_force_writable(self.dot_config_dir, self.paths.local_root)
        if config_snap.exists():
            shutil.copytree(
                config_snap,
                self.dot_config_dir,
                symlinks=True,
                copy_function=shutil.copy2,
            )

        self.rotate_service_boot_id()
        return RestoreResult(
            accepted=True,
            slot_id=slot_id,
            mode="local",
            restored_immediately=True,
            message=f"Local snapshot restored from {slot_id}",
        )
