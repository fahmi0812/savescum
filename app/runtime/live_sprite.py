from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Literal

from app.config import RuntimePaths, resolve_paths
from app.runtime.base import CheckpointSlot, RestoreResult, SpriteRuntime, utc_now_iso

_ID_PATTERN = re.compile(
    r"\b(v\d+|cp_[A-Za-z0-9_-]+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\b"
)


class LiveSpriteRuntime(SpriteRuntime):
    """Fly.io Sprites runtime backed by sprite-env checkpoint commands.

    Note: By design this runtime only creates, lists, and restores checkpoints;
    it never invokes any checkpoint removal subcommand.
    """

    runtime_mode: Literal["local", "live"] = "live"

    def __init__(self, paths: RuntimePaths | None = None) -> None:
        resolved = paths or resolve_paths(runtime_mode="live")
        super().__init__(resolved)
        self.paths.external_store_dir.mkdir(parents=True, exist_ok=True)

    @property
    def clean_slots_cache_path(self) -> Path:
        return self.paths.external_store_dir / "live_clean_slots.json"

    def _load_clean_slots_cache(self) -> dict[str, dict[str, Any]]:
        if not self.clean_slots_cache_path.exists():
            return {}
        try:
            raw = json.loads(self.clean_slots_cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _save_clean_slots_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        self.paths.external_store_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.clean_slots_cache_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.clean_slots_cache_path)

    def _parse_created_slot_id(self, stdout: str, expected_label: str) -> str | None:
        text = stdout.strip()
        if text:
            # Stage 1: JSON output
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    for key in ("id", "checkpoint_id", "slot_id", "name"):
                        val = parsed.get(key)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
            except json.JSONDecodeError:
                pass

            # Stage 2: Regex extraction (vN, cp_..., UUID)
            match = _ID_PATTERN.search(text)
            if match:
                return match.group(1)

        # Stage 3: List checkpoints and match exact --comment label
        for cp in reversed(self.list_checkpoints()):
            if cp.label == expected_label and cp.slot_id:
                return cp.slot_id

        return None

    def create_checkpoint(
        self,
        label: str,
        scenario_id: str,
        reuse_clean: bool = True,
    ) -> CheckpointSlot:
        cache = self._load_clean_slots_cache()

        if reuse_clean and scenario_id in cache:
            cached_entry = cache[scenario_id]
            cached_slot_id = cached_entry.get("slot_id")
            if isinstance(cached_slot_id, str) and cached_slot_id:
                live_slots = self.list_checkpoints()
                for cp in live_slots:
                    if cp.slot_id == cached_slot_id:
                        return CheckpointSlot(
                            slot_id=cached_slot_id,
                            label=str(cached_entry.get("label") or cp.label or label),
                            created_at=str(cached_entry.get("created_at") or cp.created_at or utc_now_iso()),
                            scenario_id=scenario_id,
                            clean_golden=True,
                            reused=True,
                        )

        proc = subprocess.run(
            ["sprite-env", "checkpoints", "create", "--comment", label],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"sprite-env checkpoints create failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )

        slot_id = self._parse_created_slot_id(proc.stdout, label)
        if not slot_id:
            raise RuntimeError(
                f"Unable to parse checkpoint slot_id from sprite-env output: {proc.stdout!r}"
            )

        created_at = utc_now_iso()
        slot = CheckpointSlot(
            slot_id=slot_id,
            label=label,
            created_at=created_at,
            scenario_id=scenario_id,
            clean_golden=True,
            reused=False,
        )
        cache[scenario_id] = slot.model_dump()
        self._save_clean_slots_cache(cache)
        return slot

    def list_checkpoints(self) -> list[CheckpointSlot]:
        try:
            proc = subprocess.run(
                ["sprite-env", "checkpoints", "list"],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return []

        if proc.returncode != 0:
            return []

        stdout = proc.stdout.strip()
        if not stdout:
            return []

        cache = self._load_clean_slots_cache()
        scenario_by_slot: dict[str, str] = {}
        for scen_id, entry in cache.items():
            if isinstance(entry, dict) and isinstance(entry.get("slot_id"), str):
                scenario_by_slot[entry["slot_id"]] = scen_id

        # Try JSON format first
        try:
            parsed = json.loads(stdout)
            items: list[Any] = []
            if isinstance(parsed, list):
                items = parsed
            elif isinstance(parsed, dict):
                for key in ("checkpoints", "items", "data", "slots"):
                    if isinstance(parsed.get(key), list):
                        items = parsed[key]
                        break
            if items or isinstance(parsed, list):
                results: list[CheckpointSlot] = []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    slot_id = str(
                        item.get("id")
                        or item.get("checkpoint_id")
                        or item.get("slot_id")
                        or item.get("name")
                        or ""
                    ).strip()
                    if not slot_id:
                        continue
                    label = str(item.get("comment") or item.get("label") or "").strip()
                    created_at = str(item.get("created_at") or item.get("timestamp") or "").strip()
                    scenario_id = str(
                        item.get("scenario_id") or scenario_by_slot.get(slot_id, "")
                    )
                    results.append(
                        CheckpointSlot(
                            slot_id=slot_id,
                            label=label,
                            created_at=created_at,
                            scenario_id=scenario_id,
                            clean_golden=True,
                            reused=False,
                        )
                    )
                return results
        except json.JSONDecodeError:
            pass

        # Fallback line-based / table output parser
        results = []
        for raw_line in stdout.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(("-", "=")):
                continue
            lower = line.lower()
            if lower.startswith("id ") or lower.startswith("id\t") or "created" in lower and "comment" in lower:
                continue
            id_match = _ID_PATTERN.search(line)
            if not id_match:
                parts = line.split()
                if not parts:
                    continue
                slot_id = parts[0]
                rest = line[len(slot_id):].strip()
            else:
                slot_id = id_match.group(1)
                rest = (line[:id_match.start()] + " " + line[id_match.end():]).strip()

            results.append(
                CheckpointSlot(
                    slot_id=slot_id,
                    label=rest,
                    created_at="",
                    scenario_id=scenario_by_slot.get(slot_id, ""),
                    clean_golden=True,
                    reused=False,
                )
            )
        return results

    def verify_checkpoint_exists(self, slot_id: str) -> bool:
        return any(cp.slot_id == slot_id for cp in self.list_checkpoints())

    def trigger_restore(self, slot_id: str) -> RestoreResult:
        cmd = f"sleep 1 && sprite-env checkpoints restore {shlex.quote(slot_id)}"
        subprocess.Popen(
            ["sh", "-c", cmd],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return RestoreResult(
            accepted=True,
            slot_id=slot_id,
            mode="live",
            restored_immediately=False,
            message="Async checkpoint restore scheduled (1s grace)",
        )
