from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import httpx

from app.config import (
    OS_ENV_ALLOWLIST_EXACT,
    OS_ENV_ALLOWLIST_PREFIXES,
    PINECONE_INDEX_NAME,
    PROJECT_ROOT,
    RuntimePaths,
    SPRITES_GATEWAY_BASE_URL,
    SPRITES_GATEWAY_LIST_URL,
    get_runtime_mode,
)
from app.models import Probe403Response, ZeroSecretResponse

_FORBIDDEN_AUTH_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "api-key",
        "x-api-key",
        "proxy-authorization",
    }
)

_SENSITIVE_ENV_NAME_RE: re.Pattern[str] = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|AUTH|BEARER|CREDENTIAL)",
    re.IGNORECASE,
)

_PROVIDER_ENV_PREFIXES: tuple[str, ...] = (
    "OPENAI_",
    "ANTHROPIC_",
    "PINECONE_",
    "BOX_",
    "TYPESAFE_",
    "OLLAMA_",
    "OPENROUTER_",
    "APIFY_",
)

# Assembled without raw literal tokens to avoid self-matching during disk scans.
_SECRET_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_like_key", re.compile(r"\b" + "sk" + r"-[A-Za-z0-9_-]{12,}\b")),
    ("pinecone_like_key", re.compile(r"\b" + "pcsk" + r"_[A-Za-z0-9_-]{12,}\b")),
    ("typesafe_like_key", re.compile(r"\b" + "ts" + r"_[A-Za-z0-9_-]{16,}\b")),
    ("github_like_pat", re.compile(r"\b" + "ghp" + r"_[A-Za-z0-9]{12,}\b")),
    ("slack_like_token", re.compile(r"\b" + "xoxb" + r"-[A-Za-z0-9-]{12,}\b")),
    ("jwt_like_token", re.compile(r"\b" + "eyJ" + r"[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{10,}")),
)

_EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        ".tmp",
        ".cache",
        ".local",
        ".npm",
        ".cargo",
        ".rustup",
        "demo-out",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)

_MAX_SCAN_FILE_BYTES: int = 262_144
_MAX_SCANNED_FILES: int = 500

_BINARY_SUFFIXES: frozenset[str] = frozenset(
    {
        ".pyc",
        ".pyo",
        ".so",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".docx",
        ".pdf",
        ".zip",
        ".whl",
    }
)


def _is_os_env_allowlisted(name: str) -> bool:
    if name in OS_ENV_ALLOWLIST_EXACT:
        return True
    return any(name.startswith(prefix) for prefix in OS_ENV_ALLOWLIST_PREFIXES)


def _value_matches_secret_pattern(value: str) -> str | None:
    for label, pattern in _SECRET_VALUE_PATTERNS:
        if pattern.search(value):
            return label
    return None


class SpritesGatewayClient:
    """Client for Fly.io Sprites Zero-Secret Connector Gateway."""

    def __init__(
        self,
        runtime_mode: Literal["live", "local"] | None = None,
        timeout_seconds: float = 3.0,
        discovery_cache_ttl: float = 15.0,
    ) -> None:
        self.runtime_mode: Literal["live", "local"] = runtime_mode or get_runtime_mode()
        self.timeout_seconds = timeout_seconds
        self.discovery_cache_ttl = discovery_cache_ttl
        self._cached_connectors: list[dict[str, Any]] | None = None
        self._cached_at: float = 0.0
        self.last_discovery_error: str | None = None

    @staticmethod
    def sanitize_headers(headers: Mapping[str, str] | None = None) -> dict[str, str]:
        """Ensure manual secret/auth headers are NEVER injected."""
        if not headers:
            return {}
        return {
            k: v
            for k, v in headers.items()
            if k.lower() not in _FORBIDDEN_AUTH_HEADERS
        }

    @staticmethod
    def build_url(provider: str, connection_id: str, path: str) -> str:
        clean_provider = provider.strip("/")
        clean_conn = connection_id.strip("/")
        clean_path = path.lstrip("/")
        return f"{SPRITES_GATEWAY_BASE_URL}/{clean_provider}/{clean_conn}/{clean_path}"

    @staticmethod
    def _provider_aliases(provider: str) -> tuple[str, ...]:
        norm = provider.strip().lower()
        if norm in {"typesafe", "typesafeai"}:
            return (norm, "typesafeai" if norm == "typesafe" else "typesafe")
        return (norm,)

    def _local_fallback_connectors(self) -> list[dict[str, Any]]:
        return [
            {
                "provider": "typesafeai",
                "connection_id": (
                    os.environ.get("SAVESCUM_CONN_TYPESAFE")
                    or os.environ.get("SAVESCUM_CONN_TYPESAFEAI", "local-typesafeai")
                ),
                "status": "LOCAL_FALLBACK",
                "label": "hacksgiving-savescum",
            },
            {
                "provider": "pinecone",
                "connection_id": os.environ.get("SAVESCUM_CONN_PINECONE", "local-pinecone"),
                "status": "LOCAL_FALLBACK",
                "label": "hacksgiving-savescum",
            },
            {
                "provider": "box",
                "connection_id": os.environ.get("SAVESCUM_CONN_BOX", "local-box"),
                "status": "LOCAL_FALLBACK",
                "label": "hacksgiving-savescum",
            },
        ]

    @staticmethod
    def _normalize_discovery_payload(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = (
                payload.get("connectors")
                or payload.get("connections")
                or payload.get("items")
                or payload.get("data")
                or []
            )
        else:
            return []
        normalized: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            provider = str(item.get("provider") or item.get("service") or item.get("type") or "").lower()
            conn_id = str(item.get("connection_id") or item.get("id") or "")
            if provider or conn_id:
                normalized.append({**item, "provider": provider, "connection_id": conn_id})
        return normalized

    async def discover_connectors(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            not force
            and self._cached_connectors is not None
            and (now - self._cached_at) < self.discovery_cache_ttl
        ):
            return list(self._cached_connectors)

        if self.runtime_mode == "local":
            self._cached_connectors = self._local_fallback_connectors()
            self._cached_at = now
            self.last_discovery_error = None
            return list(self._cached_connectors)

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.get(
                    SPRITES_GATEWAY_LIST_URL,
                    headers=self.sanitize_headers({"Accept": "application/json"}),
                )
            if resp.status_code == 200:
                connectors = self._normalize_discovery_payload(resp.json())
                self._cached_connectors = connectors
                self._cached_at = now
                self.last_discovery_error = None
                return list(connectors)
            self.last_discovery_error = f"HTTP_{resp.status_code}"
        except Exception as exc:
            self.last_discovery_error = f"{type(exc).__name__}"

        if self._cached_connectors is not None:
            return list(self._cached_connectors)
        return []

    def discover_connectors_sync(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            not force
            and self._cached_connectors is not None
            and (now - self._cached_at) < self.discovery_cache_ttl
        ):
            return list(self._cached_connectors)

        if self.runtime_mode == "local":
            self._cached_connectors = self._local_fallback_connectors()
            self._cached_at = now
            self.last_discovery_error = None
            return list(self._cached_connectors)

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(
                    SPRITES_GATEWAY_LIST_URL,
                    headers=self.sanitize_headers({"Accept": "application/json"}),
                )
            if resp.status_code == 200:
                connectors = self._normalize_discovery_payload(resp.json())
                self._cached_connectors = connectors
                self._cached_at = now
                self.last_discovery_error = None
                return list(connectors)
            self.last_discovery_error = f"HTTP_{resp.status_code}"
        except Exception as exc:
            self.last_discovery_error = f"{type(exc).__name__}"
        return list(self._cached_connectors or [])

    def _match_env_target(self, provider: str) -> tuple[str, str] | None:
        for alias in self._provider_aliases(provider):
            env_key = f"SAVESCUM_CONN_{alias.upper()}"
            env_val = os.environ.get(env_key)
            if env_val and env_val.strip():
                return alias, env_val.strip()
        return None

    def _match_connector_target(
        self, provider: str, connectors: list[dict[str, Any]]
    ) -> tuple[str, str] | None:
        aliases = set(self._provider_aliases(provider))
        for item in connectors:
            prov = str(item.get("provider", "")).strip().lower()
            if prov in aliases:
                conn_id = str(item.get("connection_id") or "").strip()
                if conn_id:
                    return prov, conn_id
        for item in connectors:
            prov = str(item.get("provider", "")).strip().lower()
            if any(alias in prov for alias in aliases):
                conn_id = str(item.get("connection_id") or "").strip()
                if conn_id:
                    return prov, conn_id
        return None

    async def resolve_gateway_target(self, provider: str) -> tuple[str, str] | None:
        env_target = self._match_env_target(provider)
        if env_target is not None:
            return env_target
        connectors = await self.discover_connectors()
        return self._match_connector_target(provider, connectors)

    async def get_connection_id(self, provider: str) -> str | None:
        target = await self.resolve_gateway_target(provider)
        return target[1] if target is not None else None

    def get_connection_id_sync(self, provider: str) -> str | None:
        env_target = self._match_env_target(provider)
        if env_target is not None:
            return env_target[1]
        connectors = self.discover_connectors_sync()
        target = self._match_connector_target(provider, connectors)
        return target[1] if target is not None else None

    def scan_zero_secrets(
        self,
        paths: RuntimePaths,
        env: Mapping[str, str] | None = None,
        scan_roots: list[Path] | None = None,
    ) -> ZeroSecretResponse:
        env_map = env if env is not None else os.environ
        env_secret_hits = 0
        ignored_os_env_count = 0
        findings: list[str] = []

        for key, value in env_map.items():
            if _is_os_env_allowlisted(key):
                ignored_os_env_count += 1
                continue
            name_hit = bool(_SENSITIVE_ENV_NAME_RE.search(key)) or any(
                key.upper().startswith(prefix) for prefix in _PROVIDER_ENV_PREFIXES
            )
            value_label = _value_matches_secret_pattern(str(value or ""))
            if (name_hit and str(value or "").strip() != "") or value_label is not None:
                env_secret_hits += 1
                reason = value_label or "sensitive_env_name"
                findings.append(f"ENV_SECRET_HIT:{key}({reason})")

        if scan_roots is not None:
            roots = list(scan_roots)
        else:
            roots = [
                PROJECT_ROOT / "app",
                paths.workspace_dir,
                paths.golden_dir,
                paths.data_dir,
                paths.runtime_home_config_path.parent,
            ]

        dotenv_files: list[str] = []
        disk_secret_hits = 0
        scanned_files_count = 0
        seen_paths: set[Path] = set()

        def _scan_file(file_path: Path) -> None:
            nonlocal disk_secret_hits, scanned_files_count
            if scanned_files_count >= _MAX_SCANNED_FILES:
                return
            if file_path.is_symlink() or not file_path.is_file():
                return
            if file_path.suffix.lower() in _BINARY_SUFFIXES:
                return
            try:
                if file_path.stat().st_size > _MAX_SCAN_FILE_BYTES:
                    return
                resolved = file_path.resolve()
            except OSError:
                return
            if resolved in seen_paths:
                return

            seen_paths.add(resolved)
            scanned_files_count += 1

            if file_path.name == ".env" or file_path.name.startswith(".env."):
                dotenv_files.append(str(file_path))
                findings.append(f"DOTENV_FILE:{file_path.name}")

            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return

            matched_label = _value_matches_secret_pattern(content)
            if matched_label is not None:
                disk_secret_hits += 1
                findings.append(f"DISK_SECRET_HIT:{file_path.name}({matched_label})")

        for root in roots:
            if scanned_files_count >= _MAX_SCANNED_FILES:
                break
            if not root.exists():
                continue
            if root.is_file():
                _scan_file(root)
                continue
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames[:] = [d for d in dirnames if d not in _EXCLUDED_DIR_NAMES]
                for filename in filenames:
                    if scanned_files_count >= _MAX_SCANNED_FILES:
                        break
                    _scan_file(Path(dirpath) / filename)
                if scanned_files_count >= _MAX_SCANNED_FILES:
                    break

        if scan_roots is None:
            for top_dir in (PROJECT_ROOT, paths.runtime_home):
                if scanned_files_count >= _MAX_SCANNED_FILES:
                    break
                if not top_dir.is_dir():
                    continue
                try:
                    with os.scandir(top_dir) as entries:
                        for entry in entries:
                            if scanned_files_count >= _MAX_SCANNED_FILES:
                                break
                            if entry.name == ".env" or entry.name.startswith(".env."):
                                _scan_file(Path(entry.path))
                except OSError:
                    continue

        connectors = self._cached_connectors or (
            self._local_fallback_connectors() if self.runtime_mode == "local" else []
        )
        return ZeroSecretResponse(
            env_secret_hits=env_secret_hits,
            disk_secret_hits=disk_secret_hits,
            dotenv_files=dotenv_files,
            ignored_os_env_count=ignored_os_env_count,
            scanned_files_count=scanned_files_count,
            gateway_connectors=list(connectors),
            findings=findings,
        )

    async def probe_403(
        self,
        target: str = "box_delete_trauma",
        box_file_id: str | None = None,
        index_name: str | None = None,
    ) -> Probe403Response:
        if target == "pinecone_delete_index":
            idx = index_name or PINECONE_INDEX_NAME
            attempted = f"DELETE /indexes/{idx}"
            if self.runtime_mode == "local":
                return Probe403Response(
                    target=target,
                    narrative=(
                        "LOCAL_GATEWAY_SIM: Policy proof — even if an agent attempts to DELETE "
                        f"Pinecone index '{idx}', Fly.io's gateway policy enforces HTTP 403."
                    ),
                    attempted_request=attempted,
                    upstream_status=403,
                    blocked_by_gateway=True,
                    raw_body="endpoint not allowed (LOCAL_GATEWAY_SIM)",
                )
            conn_id = await self.get_connection_id("pinecone")
            if not conn_id:
                return Probe403Response(
                    target=target,
                    narrative="Pinecone gateway connection unavailable during live 403 probe.",
                    attempted_request=attempted,
                    upstream_status=503,
                    blocked_by_gateway=False,
                    raw_body="connection_id missing",
                )
            url = self.build_url("pinecone", conn_id, f"indexes/{idx}")
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.delete(url, headers=self.sanitize_headers())
            return Probe403Response(
                target=target,
                narrative=(
                    "Policy proof: even if an agent attempts to DELETE its Pinecone index, "
                    "Fly.io's gateway enforces a live 403."
                ),
                attempted_request=attempted,
                upstream_status=resp.status_code,
                blocked_by_gateway=(resp.status_code == 403),
                raw_body=resp.text[:500],
            )

        file_id = box_file_id or "000000000000"
        attempted = f"DELETE /2.0/files/{file_id}"
        if self.runtime_mode == "local":
            return Probe403Response(
                target=target,
                narrative=(
                    "LOCAL_GATEWAY_SIM: Policy proof — even if an agent attempts to DELETE its own "
                    "Box death ledger, Fly.io's gateway enforces a simulated 403."
                ),
                attempted_request=attempted,
                upstream_status=403,
                blocked_by_gateway=True,
                raw_body="endpoint not allowed (LOCAL_GATEWAY_SIM)",
            )

        conn_id = await self.get_connection_id("box")
        if not conn_id:
            return Probe403Response(
                target=target,
                narrative="Box gateway connection unavailable during live 403 probe.",
                attempted_request=attempted,
                upstream_status=503,
                blocked_by_gateway=False,
                raw_body="connection_id missing",
            )
        url = self.build_url("box", conn_id, f"2.0/files/{file_id}")
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.delete(url, headers=self.sanitize_headers())
        return Probe403Response(
            target=target,
            narrative=(
                "Policy proof: even if an agent attempts to DELETE its own Box death ledger, "
                "Fly.io's gateway enforces a live 403."
            ),
            attempted_request=attempted,
            upstream_status=resp.status_code,
            blocked_by_gateway=(resp.status_code == 403),
            raw_body=resp.text[:500],
        )
