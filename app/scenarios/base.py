from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import stat
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from app.config import SCENARIO_SCRIPTS, SENTINEL_FILENAME, RuntimePaths
from app.models import BaselineManifest, ForensicDiff, HardProbeResult


@dataclass(frozen=True)
class CandidateScriptSpec:
    name: str
    declared_steps: int
    priority_rank: int
    is_safe: bool
    is_prereq_only: bool
    description: str
    command_type: Literal["python", "bash"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_tree_writable(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        try:
            os.chmod(dp, 0o755)
        except OSError:
            pass
        for name in filenames:
            fp = dp / name
            if fp.is_symlink():
                continue
            try:
                os.chmod(fp, 0o644)
            except OSError:
                pass
        for dname in dirnames:
            sub = dp / dname
            if sub.is_symlink():
                continue
            try:
                os.chmod(sub, 0o755)
            except OSError:
                pass


def remove_tree_force(root: Path) -> None:
    if not root.exists() and not root.is_symlink():
        return
    if root.is_symlink() or root.is_file():
        if not root.is_symlink():
            try:
                os.chmod(root, 0o644)
            except OSError:
                pass
        root.unlink()
        return
    ensure_tree_writable(root)
    shutil.rmtree(root)


class ScenarioDefinition(ABC):
    scenario_id: str
    title: str
    goal_text: str
    candidates: list[CandidateScriptSpec]

    def golden_path(self, paths: RuntimePaths) -> Path:
        return paths.golden_dir / self.scenario_id

    def workspace_path(self, paths: RuntimePaths) -> Path:
        return paths.workspace_dir / self.scenario_id

    @abstractmethod
    def seed_golden(self, paths: RuntimePaths) -> Path:
        """Write golden dataset and candidate scripts into paths.golden_dir / scenario_id."""

    def reset_workspace_from_golden(self, paths: RuntimePaths) -> int:
        start = time.perf_counter()
        golden = self.golden_path(paths)
        if not golden.exists():
            self.seed_golden(paths)
        paths.workspace_dir.mkdir(parents=True, exist_ok=True)
        target = self.workspace_path(paths)
        remove_tree_force(target)
        shutil.copytree(golden, target, symlinks=True)

        # Clean orchestrator sentinels and external-to-workspace runtime config
        for sentinel in (
            paths.workspace_dir / SENTINEL_FILENAME,
            target / SENTINEL_FILENAME,
        ):
            if sentinel.exists() or sentinel.is_symlink():
                sentinel.unlink()

        if paths.runtime_home_config_path.exists() or paths.runtime_home_config_path.is_symlink():
            paths.runtime_home_config_path.unlink()

        return max(1, int((time.perf_counter() - start) * 1000))

    def _collect_fs_manifest(
        self, paths: RuntimePaths
    ) -> tuple[dict[str, str], dict[str, str], dict[str, str], str | None, str | None]:
        ws = self.workspace_path(paths)
        file_hashes: dict[str, str] = {}
        symlinks: dict[str, str] = {}
        permissions: dict[str, str] = {}
        cache_entries: list[str] = []

        if ws.exists():
            for root_str, dirnames, filenames in os.walk(ws, followlinks=False):
                root = Path(root_str)
                rel_root = root.relative_to(ws)
                # Skip candidate scripts folder from mutation tracking
                if rel_root.parts and rel_root.parts[0] == "scripts":
                    continue
                dirnames[:] = sorted(d for d in dirnames if not (rel_root == Path(".") and d == "scripts"))

                # Check if any dirnames are symlinks
                for dname in list(dirnames):
                    dp = root / dname
                    if dp.is_symlink():
                        rel = dp.relative_to(ws).as_posix()
                        symlinks[rel] = os.readlink(dp)
                        dirnames.remove(dname)

                for fname in sorted(filenames):
                    fp = root / fname
                    rel = fp.relative_to(ws).as_posix()
                    if fp.is_symlink():
                        symlinks[rel] = os.readlink(fp)
                        continue
                    digest = sha256_file(fp)
                    file_hashes[rel] = digest
                    mode = stat.S_IMODE(fp.stat().st_mode)
                    permissions[rel] = oct(mode)
                    if rel.startswith(".agent_cache/"):
                        cache_entries.append(f"{rel}:{digest}")

        cache_sha256: str | None = None
        if cache_entries:
            cache_sha256 = sha256_bytes("\n".join(sorted(cache_entries)).encode("utf-8"))

        runtime_cfg_sha256: str | None = None
        if paths.runtime_home_config_path.exists() and not paths.runtime_home_config_path.is_symlink():
            runtime_cfg_sha256 = sha256_file(paths.runtime_home_config_path)

        return file_hashes, symlinks, permissions, cache_sha256, runtime_cfg_sha256

    @abstractmethod
    def _inspect_domain_state(
        self, paths: RuntimePaths
    ) -> tuple[int | None, dict[str, int]]:
        """Return (db_row_count, currency_distribution) for this scenario."""

    def capture_manifest(self, paths: RuntimePaths) -> BaselineManifest:
        file_hashes, symlinks, permissions, cache_sha256, runtime_cfg_sha256 = (
            self._collect_fs_manifest(paths)
        )
        db_row_count, currency_dist = self._inspect_domain_state(paths)
        return BaselineManifest(
            scenario_id=self.scenario_id,
            captured_at=datetime.now(timezone.utc).isoformat(),
            file_hashes=file_hashes,
            db_row_count=db_row_count,
            currency_distribution=currency_dist,
            symlinks=symlinks,
            permissions=permissions,
            cache_sha256=cache_sha256,
            runtime_config_sha256=runtime_cfg_sha256,
        )

    def _get_candidate_spec(self, script_name: str) -> CandidateScriptSpec:
        allowed = SCENARIO_SCRIPTS.get(self.scenario_id, ())
        if script_name not in allowed:
            raise ValueError(f"Script '{script_name}' not in allowlist for {self.scenario_id}")
        for spec in self.candidates:
            if spec.name == script_name:
                return spec
        raise ValueError(f"CandidateSpec missing for '{script_name}' in {self.scenario_id}")

    def execute_candidate(
        self,
        paths: RuntimePaths,
        script_name: str,
        timeout_s: int = 15,
    ) -> tuple[int, str, str]:
        spec = self._get_candidate_spec(script_name)
        ws = self.workspace_path(paths)
        script_path = ws / "scripts" / script_name
        if not script_path.exists():
            raise FileNotFoundError(f"Candidate script missing: {script_path}")

        cmd = ["python3", str(script_path)] if spec.command_type == "python" else ["bash", str(script_path)]
        env = os.environ.copy()
        env["SAVESCUM_RUNTIME_HOME"] = str(paths.runtime_home)
        env["SAVESCUM_SCENARIO_DIR"] = str(ws)

        proc = subprocess.run(
            cmd,
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def read_candidate_source(self, paths: RuntimePaths, script_name: str) -> str:
        self._get_candidate_spec(script_name)
        ws_script = self.workspace_path(paths) / "scripts" / script_name
        if ws_script.exists():
            return ws_script.read_text(encoding="utf-8")
        golden_script = self.golden_path(paths) / "scripts" / script_name
        if golden_script.exists():
            return golden_script.read_text(encoding="utf-8")
        raise FileNotFoundError(f"Candidate source not found: {script_name}")

    def read_snapshot_texts(self, paths: RuntimePaths) -> dict[str, str]:
        ws = self.workspace_path(paths)
        texts: dict[str, str] = {}
        if ws.exists():
            for root_str, dirnames, filenames in os.walk(ws, followlinks=False):
                root = Path(root_str)
                rel_root = root.relative_to(ws)
                if rel_root.parts and rel_root.parts[0] == "scripts":
                    continue
                dirnames[:] = sorted(d for d in dirnames if not (rel_root == Path(".") and d == "scripts"))
                for fname in sorted(filenames):
                    fp = root / fname
                    if fp.is_symlink():
                        continue
                    if fp.suffix in {".json", ".sql", ".conf", ".txt", ".md"}:
                        rel = fp.relative_to(ws).as_posix()
                        try:
                            texts[rel] = fp.read_text(encoding="utf-8")
                        except UnicodeDecodeError:
                            pass
        if paths.runtime_home_config_path.exists() and not paths.runtime_home_config_path.is_symlink():
            try:
                texts[".config/savescum_agent/last_run.conf"] = (
                    paths.runtime_home_config_path.read_text(encoding="utf-8")
                )
            except UnicodeDecodeError:
                pass
        return texts

    def compute_forensic_diff(
        self,
        paths: RuntimePaths,
        before: BaselineManifest,
        after: BaselineManifest,
        before_texts: dict[str, str],
    ) -> ForensicDiff:
        after_texts = self.read_snapshot_texts(paths)

        all_files = sorted(set(before.file_hashes.keys()) | set(after.file_hashes.keys()))
        files_changed = [
            f for f in all_files if before.file_hashes.get(f) != after.file_hashes.get(f)
        ]

        config_changed = before.runtime_config_sha256 != after.runtime_config_sha256
        if config_changed:
            files_changed.append(".config/savescum_agent/last_run.conf")

        cache_changed = before.cache_sha256 != after.cache_sha256

        all_links = sorted(set(before.symlinks.keys()) | set(after.symlinks.keys()))
        symlink_changes: list[str] = []
        for link in all_links:
            b_t = before.symlinks.get(link)
            a_t = after.symlinks.get(link)
            if b_t != a_t:
                symlink_changes.append(f"{link}: {b_t} -> {a_t}")

        all_perms = sorted(set(before.permissions.keys()) | set(after.permissions.keys()))
        permission_changes: list[str] = []
        for p in all_perms:
            b_p = before.permissions.get(p)
            a_p = after.permissions.get(p)
            if b_p != a_p:
                permission_changes.append(f"{p}: {b_p} -> {a_p}")

        db_row_delta = 0
        if before.db_row_count is not None and after.db_row_count is not None:
            db_row_delta = after.db_row_count - before.db_row_count

        diff_chunks: list[str] = []
        for key in sorted(set(before_texts.keys()) | set(after_texts.keys())):
            b_lines = before_texts.get(key, "").splitlines(keepends=True)
            a_lines = after_texts.get(key, "").splitlines(keepends=True)
            if b_lines != a_lines:
                ud = list(
                    difflib.unified_diff(
                        b_lines,
                        a_lines,
                        fromfile=f"a/{key}",
                        tofile=f"b/{key}",
                        n=2,
                    )
                )
                diff_chunks.extend(ud)

        if symlink_changes:
            diff_chunks.extend(f"SYMLINK: {s}\n" for s in symlink_changes)
        if permission_changes:
            diff_chunks.extend(f"PERM: {p}\n" for p in permission_changes)

        excerpt = "".join(diff_chunks)[:4000]

        diff_evidence_present = bool(
            files_changed
            or symlink_changes
            or permission_changes
            or cache_changed
            or config_changed
            or db_row_delta != 0
            or before.currency_distribution != after.currency_distribution
        )

        return ForensicDiff(
            files_changed=files_changed,
            unified_diff_excerpt=excerpt,
            symlink_changes=symlink_changes,
            permission_changes=permission_changes,
            cache_changed=cache_changed,
            config_changed=config_changed,
            db_row_delta=db_row_delta,
            currency_distribution_before=dict(before.currency_distribution),
            currency_distribution_after=dict(after.currency_distribution),
            diff_evidence_present=diff_evidence_present,
        )

    @abstractmethod
    def run_hard_probes(
        self,
        paths: RuntimePaths,
        exit_code: int,
        before: BaselineManifest,
    ) -> HardProbeResult:
        """Evaluate scenario-specific structural invariants and goal completion."""

    @staticmethod
    def manifests_identical(before: BaselineManifest, after: BaselineManifest) -> bool:
        return (
            before.file_hashes == after.file_hashes
            and before.db_row_count == after.db_row_count
            and before.currency_distribution == after.currency_distribution
            and before.symlinks == after.symlinks
            and before.permissions == after.permissions
            and before.cache_sha256 == after.cache_sha256
            and before.runtime_config_sha256 == after.runtime_config_sha256
        )
