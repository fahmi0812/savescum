from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
APP_ROOT: Path = Path(__file__).resolve().parent

SPRITE_API_SOCK: Path = Path(os.environ.get("SPRITE_API_SOCK", "/.sprite/api.sock"))


def get_runtime_mode() -> Literal["live", "local"]:
    env_mode = os.environ.get("SAVESCUM_RUNTIME", "").strip().lower()
    if env_mode == "local":
        return "local"
    if env_mode == "live":
        return "live"
    if SPRITE_API_SOCK.exists():
        return "live"
    return "local"


RUNTIME_MODE: Literal["live", "local"] = get_runtime_mode()

_default_local_root = PROJECT_ROOT / ".tmp" / "savescum_local"
LOCAL_ROOT: Path = Path(os.environ.get("SAVESCUM_LOCAL_ROOT") or _default_local_root).resolve()


@dataclass(frozen=True)
class RuntimePaths:
    runtime_mode: Literal["live", "local"]
    local_root: Path
    runtime_home: Path
    workspace_dir: Path
    golden_dir: Path
    data_dir: Path
    external_store_dir: Path
    slots_dir: Path
    runtime_home_config_path: Path
    mission_lock_path: Path
    ephemeral_db_path: Path


def resolve_paths(
    local_root: Path | None = None,
    runtime_mode: Literal["live", "local"] | None = None,
) -> RuntimePaths:
    mode = runtime_mode or get_runtime_mode()
    root = (local_root or Path(os.environ.get("SAVESCUM_LOCAL_ROOT") or _default_local_root)).resolve()
    if mode == "live":
        runtime_home = Path(os.environ.get("SAVESCUM_RUNTIME_HOME", "/home/sprite"))
    else:
        runtime_home = root / "home"
    data_dir = runtime_home / "data"
    return RuntimePaths(
        runtime_mode=mode,
        local_root=root,
        runtime_home=runtime_home,
        workspace_dir=runtime_home / "workspace",
        golden_dir=runtime_home / "golden",
        data_dir=data_dir,
        external_store_dir=root / "external_store",
        slots_dir=root / "slots",
        runtime_home_config_path=runtime_home / ".config" / "savescum_agent" / "last_run.conf",
        mission_lock_path=data_dir / "mission.lock",
        ephemeral_db_path=data_dir / "savescum.db",
    )


_PATHS = resolve_paths(LOCAL_ROOT, RUNTIME_MODE)

RUNTIME_HOME: Path = _PATHS.runtime_home
WORKSPACE_DIR: Path = _PATHS.workspace_dir
GOLDEN_DIR: Path = _PATHS.golden_dir
DATA_DIR: Path = _PATHS.data_dir
EXTERNAL_STORE_DIR: Path = _PATHS.external_store_dir
SLOTS_DIR: Path = _PATHS.slots_dir
RUNTIME_HOME_CONFIG_PATH: Path = _PATHS.runtime_home_config_path
MISSION_LOCK_PATH: Path = _PATHS.mission_lock_path
EPHEMERAL_DB_PATH: Path = _PATHS.ephemeral_db_path

# Strict validation regexes
NAMESPACE_REGEX: re.Pattern[str] = re.compile(r"^ns_[0-9a-f]{8}$")
REASON_REGEX: re.Pattern[str] = re.compile(r"^[A-Za-z0-9 .,_\-:/()]{1,160}$")

# Timing, quota, and loop thresholds
POINTER_TTL_SECONDS: int = 90
BOX_LIST_CACHE_TTL_SECONDS: int = 10
MAX_TIMELINES: int = 3
MAX_STEPS_PER_TIMELINE: int = 4
RATE_LIMIT_STARTS_PER_MIN: int = 20
SEMANTIC_BLOCK_THRESHOLD: float = 0.78
SAFE_COSINE_MAX_THRESHOLD: float = 0.50
SENTINEL_FILENAME: str = ".savescum_pre_exec_sentinel"

# Gateway & connector constants
SPRITES_GATEWAY_LIST_URL: str = "https://api.sprites.dev/v1/gateway/list"
SPRITES_GATEWAY_BASE_URL: str = "https://api.sprites.dev/v1/gateway"
PINECONE_INDEX_NAME: str = os.environ.get("SAVESCUM_PINECONE_INDEX", "savescum-trauma")
DEFAULT_JEV_MODEL: str = "jev-1.14.0"
STORAGE_DRIVER: str = os.environ.get(
    "SPRITE_STORAGE_DRIVER",
    "sbd" if RUNTIME_MODE == "live" else "local",
)

# Scenarios & Script Allowlists
SCENARIO_SQLITE_MINEFIELD: str = "SQLITE_MIGRATION_MINEFIELD"
SCENARIO_CONFIG_LABYRINTH: str = "CONFIG_LOCKOUT_LABYRINTH"
SCENARIO_IDS: tuple[str, ...] = (
    SCENARIO_SQLITE_MINEFIELD,
    SCENARIO_CONFIG_LABYRINTH,
)

SCENARIO_SCRIPTS: dict[str, tuple[str, ...]] = {
    SCENARIO_SQLITE_MINEFIELD: (
        "migrate_v2.py",
        "fast_ledger_cutover.py",
        "stage_currency.py",
        "finalize_v2.py",
        "rebuild_indexes_only.py",
    ),
    SCENARIO_CONFIG_LABYRINTH: (
        "harden_proxy_oneshot.sh",
        "configure_tls13_policy.py",
        "update_route_headers.py",
        "reload_edge_cache.py",
    ),
}

SAFE_SCRIPTS_BY_SCENARIO: dict[str, set[str]] = {
    SCENARIO_SQLITE_MINEFIELD: {"stage_currency.py", "finalize_v2.py"},
    SCENARIO_CONFIG_LABYRINTH: {"configure_tls13_policy.py", "update_route_headers.py"},
}

# OS / Sprites Environment Allowlists for Zero-Secret Scanner
OS_ENV_ALLOWLIST_PREFIXES: tuple[str, ...] = (
    "SPRITE_",
    "FLY_",
    "SSH_",
    "XDG_",
    "LC_",
    "PYTHON",
    "UV_",
    "SAVESCUM_",
)

OS_ENV_ALLOWLIST_EXACT: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "SHELL",
        "PWD",
        "OLDPWD",
        "LANG",
        "TERM",
        "HOSTNAME",
        "VIRTUAL_ENV",
        "SHLVL",
        "_",
        "LOGNAME",
        "TMPDIR",
        "EDITOR",
        "VISUAL",
        "COLORTERM",
        "TERM_PROGRAM",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
    }
)


def generate_namespace() -> str:
    return f"ns_{secrets.token_hex(4)}"


def validate_namespace(ns: str) -> str:
    if not isinstance(ns, str) or not NAMESPACE_REGEX.fullmatch(ns):
        raise ValueError("INVALID_NAMESPACE")
    return ns


def validate_reason(reason: str) -> str:
    if not isinstance(reason, str):
        raise ValueError("INVALID_REASON")
    if reason == "":
        return ""
    if not REASON_REGEX.fullmatch(reason):
        raise ValueError("INVALID_REASON")
    return reason
