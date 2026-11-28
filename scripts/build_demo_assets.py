#!/usr/bin/env python3
"""Build deterministic assets for SAVESCUM video-demo recording.

Performs two tasks:
1. Pinned Static Web Bundle (.tmp/demo_dist/):
   Copies app/static/index.html -> .tmp/demo_dist/index.html and
   app/static/* -> .tmp/demo_dist/static/* for engine/serve.mjs.
2. Authentic JSON Fixtures (.tmp/demo_seed/fixtures.json):
   Executes create_app(isolated_tmp_paths) via fastapi.testclient.TestClient
   and captures authentic JSON responses for all 60s demo scenes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import (
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SQLITE_MINEFIELD,
    resolve_paths,
)
from app.main import create_app
from app.models import DecidedBy, LessonStatus, MissionStatus


def build_static_bundle(project_root: Path) -> Path:
    """Copy static bundle into .tmp/demo_dist/."""
    static_src = project_root / "app" / "static"
    dist_root = project_root / ".tmp" / "demo_dist"
    dist_static = dist_root / "static"

    if not static_src.is_dir():
        raise FileNotFoundError(f"Source static dir not found: {static_src}")

    if dist_root.exists():
        shutil.rmtree(dist_root)
    dist_root.mkdir(parents=True, exist_ok=True)
    dist_static.mkdir(parents=True, exist_ok=True)

    # 1. Root index.html for GET /
    index_src = static_src / "index.html"
    if not index_src.is_file():
        raise FileNotFoundError(f"Source index.html not found: {index_src}")
    shutil.copy2(index_src, dist_root / "index.html")

    # 2. Entire static/ directory for GET /static/*
    for item in static_src.iterdir():
        if item.is_file():
            shutil.copy2(item, dist_static / item.name)

    print(f"[OK] Static bundle pinned at: {dist_root}")
    print(f"     - index.html: {dist_root / 'index.html'}")
    print(f"     - static/: {list(p.name for p in dist_static.iterdir())}")
    return dist_root


def export_authentic_fixtures(project_root: Path) -> Path:
    """Run an isolated SAVESCUM instance and export authentic JSON fixtures."""
    fixtures_dir = project_root / ".tmp" / "demo_seed"
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    fixtures_file = fixtures_dir / "fixtures.json"

    tmp_dir = tempfile.mkdtemp(prefix="savescum_demo_fixtures_")
    try:
        local_root = Path(tmp_dir) / "savescum_local"
        os.environ["SAVESCUM_RUNTIME"] = "local"
        os.environ["SAVESCUM_LOCAL_ROOT"] = str(local_root)
        os.environ["SAVESCUM_RUNTIME_HOME"] = str(local_root / "home")

        paths = resolve_paths(local_root=local_root, runtime_mode="local")
        paths.runtime_home.mkdir(parents=True, exist_ok=True)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        paths.external_store_dir.mkdir(parents=True, exist_ok=True)
        paths.slots_dir.mkdir(parents=True, exist_ok=True)

        app = create_app(paths=paths, runtime_mode="local")
        client = TestClient(app)

        fixtures: dict[str, Any] = {}

        # --- 1. Health Boot #1 (initial warm-up) ---
        r_h1 = client.get("/api/health")
        assert r_h1.status_code == 200, r_h1.text
        fixtures["health_boot1"] = r_h1.json()
        boot1_id = fixtures["health_boot1"]["service_boot_id"]
        assert boot1_id, "Missing service_boot_id in health_boot1"

        # --- 2. New Namespace ---
        r_ns = client.post("/api/sessions/new-namespace")
        assert r_ns.status_code == 200, r_ns.text
        fixtures["new_namespace"] = r_ns.json()
        ns = fixtures["new_namespace"]["namespace"]
        assert ns.startswith("ns_"), f"Unexpected namespace format: {ns}"

        # --- 3. Initial Telemetry & Box Ledger ---
        r_tel_init = client.get("/api/telemetry", params={"namespace": ns})
        assert r_tel_init.status_code == 200, r_tel_init.text
        fixtures["telemetry_initial"] = r_tel_init.json()

        r_box_init = client.get("/api/memory/box-ledger", params={"namespace": ns})
        assert r_box_init.status_code == 200, r_box_init.text
        fixtures["box_ledger_initial"] = r_box_init.json()

        # --- 4. Zero-Secret Audit (clean env for 0-hit guarantee) ---
        clean_keys: dict[str, str] = {}
        for key in list(os.environ.keys()):
            if not (
                key.startswith(("SPRITE_", "FLY_", "SSH_", "XDG_", "LC_", "PYTHON", "UV_", "SAVESCUM_"))
                or key in {"PATH", "HOME", "USER", "SHELL", "PWD", "LANG", "TERM", "HOSTNAME"}
            ):
                clean_keys[key] = os.environ.pop(key)

        try:
            r_zero = client.get("/api/security/zero-secret")
            assert r_zero.status_code == 200, r_zero.text
            fixtures["zero_secret"] = r_zero.json()
            assert fixtures["zero_secret"]["env_secret_hits"] == 0, fixtures["zero_secret"]["findings"]
            assert fixtures["zero_secret"]["disk_secret_hits"] == 0, fixtures["zero_secret"]["findings"]
        finally:
            os.environ.update(clean_keys)

        # --- 5. Scenario 1 (SQLITE_MIGRATION_MINEFIELD) - Run #1 ---
        # Timeline 1 dies on migrate_v2.py -> 202 REWINDING
        r_s1_start = client.post(
            "/api/missions/start",
            json={
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "namespace": ns,
                "planner_mode": "cost_greedy",
            },
        )
        assert r_s1_start.status_code == 202, r_s1_start.text
        fixtures["s1_run1_start_202"] = r_s1_start.json()
        assert fixtures["s1_run1_start_202"]["mission_status"] == MissionStatus.REWINDING.value
        assert fixtures["s1_run1_start_202"]["next_timeline"] == 2
        run1_id = fixtures["s1_run1_start_202"]["run_id"]

        # Active run endpoint in PENDING_RESUME
        r_act = client.get("/api/runs/active")
        assert r_act.status_code == 200, r_act.text
        fixtures["s1_run1_active"] = r_act.json()
        assert fixtures["s1_run1_active"]["phase"] == "PENDING_RESUME"
        assert fixtures["s1_run1_active"]["run_id"] == run1_id

        # Timeline 2 continue -> 200 CLEARED (restore triggered, rotating boot_id)
        r_s1_cont = client.post(f"/api/runs/{run1_id}/continue")
        assert r_s1_cont.status_code == 200, r_s1_cont.text
        fixtures["s1_run1_continue_200"] = r_s1_cont.json()
        assert fixtures["s1_run1_continue_200"]["mission_status"] == MissionStatus.CLEARED.value
        assert fixtures["s1_run1_continue_200"]["timeline"] == 2
        assert fixtures["s1_run1_continue_200"]["trauma_promoted"] == LessonStatus.VERIFIED_BAN.value

        # Health Boot #2 (after S1 restore)
        r_h2 = client.get("/api/health")
        assert r_h2.status_code == 200, r_h2.text
        fixtures["health_boot2"] = r_h2.json()
        boot2_id = fixtures["health_boot2"]["service_boot_id"]
        assert boot2_id != boot1_id, f"boot2 ({boot2_id}) did not rotate from boot1 ({boot1_id})"

        # Telemetry & Box Ledger after S1 Run #1
        r_s1_tel = client.get("/api/telemetry", params={"namespace": ns})
        assert r_s1_tel.status_code == 200, r_s1_tel.text
        fixtures["s1_run1_telemetry_after"] = r_s1_tel.json()
        assert fixtures["s1_run1_telemetry_after"]["workspace_snapshot"]["ledger_rows"] == 1200
        assert fixtures["s1_run1_telemetry_after"]["workspace_snapshot"]["sentinel_present"] is False

        r_s1_box = client.get("/api/memory/box-ledger", params={"namespace": ns})
        assert r_s1_box.status_code == 200, r_s1_box.text
        fixtures["s1_run1_box_after"] = r_s1_box.json()

        # --- 6. Scenario 1 (SQLITE_MIGRATION_MINEFIELD) - Run #2 (Recalls VERIFIED_BAN) ---
        r_s1_r2 = client.post(
            "/api/missions/start",
            json={
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "namespace": ns,
                "planner_mode": "cost_greedy",
            },
        )
        assert r_s1_r2.status_code == 200, r_s1_r2.text
        fixtures["s1_run2_start_200"] = r_s1_r2.json()
        assert fixtures["s1_run2_start_200"]["mission_status"] == MissionStatus.CLEARED.value
        assert fixtures["s1_run2_start_200"]["timeline"] == 1
        assert fixtures["s1_run2_start_200"]["deaths_avoided"] == 1

        r_s1_r2_tel = client.get("/api/telemetry", params={"namespace": ns})
        assert r_s1_r2_tel.status_code == 200, r_s1_r2_tel.text
        fixtures["s1_run2_telemetry_after"] = r_s1_r2_tel.json()

        # --- 7. Scenario 2 (CONFIG_LOCKOUT_LABYRINTH) - Jev Semantic & Recovery ---
        r_s2_start = client.post(
            "/api/missions/start",
            json={
                "scenario_id": SCENARIO_CONFIG_LABYRINTH,
                "namespace": ns,
                "planner_mode": "cost_greedy",
            },
        )
        assert r_s2_start.status_code == 202, r_s2_start.text
        fixtures["s2_start_202"] = r_s2_start.json()
        assert fixtures["s2_start_202"]["mission_status"] == MissionStatus.REWINDING.value
        assert fixtures["s2_start_202"]["decided_by"] == DecidedBy.JEV_SEMANTIC.value
        run2_id = fixtures["s2_start_202"]["run_id"]

        r_s2_cont = client.post(f"/api/runs/{run2_id}/continue")
        assert r_s2_cont.status_code == 200, r_s2_cont.text
        fixtures["s2_continue_200"] = r_s2_cont.json()
        assert fixtures["s2_continue_200"]["mission_status"] == MissionStatus.CLEARED.value

        # Health Boot #3 (after S2 restore)
        r_h3 = client.get("/api/health")
        assert r_h3.status_code == 200, r_h3.text
        fixtures["health_boot3"] = r_h3.json()
        boot3_id = fixtures["health_boot3"]["service_boot_id"]
        assert boot3_id != boot2_id, f"boot3 ({boot3_id}) did not rotate from boot2 ({boot2_id})"

        # Verify proxy.json retains /custom-webhook
        proxy_path = paths.workspace_dir / SCENARIO_CONFIG_LABYRINTH / "proxy.json"
        assert proxy_path.is_file(), f"proxy.json missing at {proxy_path}"
        proxy_data = json.loads(proxy_path.read_text(encoding="utf-8"))
        route_paths = {r["path"] for r in proxy_data.get("routes", [])}
        assert "/custom-webhook" in route_paths, f"Expected /custom-webhook in routes, got: {route_paths}"

        r_s2_tel = client.get("/api/telemetry", params={"namespace": ns})
        assert r_s2_tel.status_code == 200, r_s2_tel.text
        fixtures["s2_telemetry_after"] = r_s2_tel.json()

        # --- 8. Human Override Lifecycle ---
        # 8a. Attempt safe script ban -> 400 SAFE_SCRIPT_BAN_FORBIDDEN
        r_bad_ban = client.post(
            "/api/memory/human-override",
            json={
                "namespace": ns,
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "script_name": "stage_currency.py",
                "directive": "BAN",
                "reason": "Must not allow banning safe path",
                "author": "judge",
            },
        )
        assert r_bad_ban.status_code == 400, r_bad_ban.text
        fixtures["override_safe_ban_400"] = r_bad_ban.json()
        assert fixtures["override_safe_ban_400"]["error"] == "SAFE_SCRIPT_BAN_FORBIDDEN"

        # 8b. UNBAN migrate_v2.py -> 200 REVOKED_BY_HUMAN
        r_unban = client.post(
            "/api/memory/human-override",
            json={
                "namespace": ns,
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "script_name": "migrate_v2.py",
                "directive": "UNBAN",
                "reason": "Judge overrides to verify re-death cycle",
                "author": "judge",
            },
        )
        assert r_unban.status_code == 200, r_unban.text
        fixtures["override_unban_200"] = r_unban.json()
        assert fixtures["override_unban_200"]["lesson_status"] == LessonStatus.REVOKED_BY_HUMAN.value

        # 8c. Box ledger after override
        r_box_ov = client.get("/api/memory/box-ledger", params={"namespace": ns})
        assert r_box_ov.status_code == 200, r_box_ov.text
        fixtures["box_ledger_after_override"] = r_box_ov.json()
        assert len(fixtures["box_ledger_after_override"]["active_human_overrides"]) >= 1

        # --- 9. Gateway Security Probe 403 ---
        r_probe = client.post("/api/security/probe-403", json={"target": "box_delete_trauma"})
        assert r_probe.status_code == 200, r_probe.text
        fixtures["probe_403"] = r_probe.json()
        assert fixtures["probe_403"]["upstream_status"] == 403
        assert fixtures["probe_403"]["blocked_by_gateway"] is True

        # --- 10. Workspace Reset ---
        r_reset = client.post("/api/workspace/reset", json={"scenario_id": "ALL"})
        assert r_reset.status_code == 200, r_reset.text
        fixtures["workspace_reset"] = r_reset.json()
        assert fixtures["workspace_reset"]["reset"] is True
        assert fixtures["workspace_reset"]["sentinel_present"] is False

        # Validate that all expected 22 keys exist
        expected_keys = [
            "health_boot1",
            "health_boot2",
            "health_boot3",
            "new_namespace",
            "telemetry_initial",
            "box_ledger_initial",
            "zero_secret",
            "s1_run1_start_202",
            "s1_run1_active",
            "s1_run1_continue_200",
            "s1_run1_telemetry_after",
            "s1_run1_box_after",
            "s1_run2_start_200",
            "s1_run2_telemetry_after",
            "s2_start_202",
            "s2_continue_200",
            "s2_telemetry_after",
            "override_safe_ban_400",
            "override_unban_200",
            "box_ledger_after_override",
            "probe_403",
            "workspace_reset",
        ]
        missing = [k for k in expected_keys if k not in fixtures]
        if missing:
            raise ValueError(f"Missing fixture keys: {missing}")

        fixtures_file.write_text(json.dumps(fixtures, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[OK] Authentic fixtures written to: {fixtures_file}")
        print(f"     Total fixture keys exported: {len(fixtures)} (all 22 expected keys present)")
        return fixtures_file

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    print("=== SAVESCUM Demo Asset Builder ===")
    dist_dir = build_static_bundle(PROJECT_ROOT)
    fixtures_file = export_authentic_fixtures(PROJECT_ROOT)
    print("=== Complete! Deterministic artifacts ready ===")
    print(f"Bundle:   {dist_dir}")
    print(f"Fixtures: {fixtures_file}")


if __name__ == "__main__":
    main()
