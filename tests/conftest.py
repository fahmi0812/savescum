from __future__ import annotations

from pathlib import Path

import pytest

from app.config import RuntimePaths, resolve_paths


@pytest.fixture
def local_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuntimePaths:
    local_root = tmp_path / "savescum_local"
    monkeypatch.setenv("SAVESCUM_RUNTIME", "local")
    monkeypatch.setenv("SAVESCUM_LOCAL_ROOT", str(local_root))
    monkeypatch.setenv("SAVESCUM_RUNTIME_HOME", str(local_root / "home"))
    paths = resolve_paths(local_root=local_root, runtime_mode="local")
    paths.runtime_home.mkdir(parents=True, exist_ok=True)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    paths.external_store_dir.mkdir(parents=True, exist_ok=True)
    paths.slots_dir.mkdir(parents=True, exist_ok=True)
    return paths
