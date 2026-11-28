from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from app.config import (
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SQLITE_MINEFIELD,
    RuntimePaths,
)
from app.main import create_app
from app.models import DecidedBy, LessonStatus, MissionStatus


def test_e2e_s1_savescum_loop_run1_run2_new_ns_and_human_override(
    local_paths: RuntimePaths,
) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    ns = "ns_a1b2c3d4"

    # --- S1 Run #1: Timeline #1 dies on migrate_v2.py -> 202 REWINDING ---
    r_start = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": ns,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start.status_code == 202, r_start.text
    d1 = r_start.json()
    run_id = d1["run_id"]
    assert d1["mission_status"] == MissionStatus.REWINDING.value
    assert d1["next_timeline"] == 2
    assert d1["t1_summary"]["rows_before"] == 1200
    assert d1["t1_summary"]["rows_after"] == 0
    assert d1["t1_summary"]["script_executed"] == "migrate_v2.py"
    assert d1["dead_self_letter"].count(".") >= 2
    assert d1["trauma_id"] is not None

    # Active run endpoint shows PENDING_RESUME
    r_act = client.get("/api/runs/active")
    assert r_act.status_code == 200
    assert r_act.json()["phase"] == "PENDING_RESUME"
    assert r_act.json()["dead_self_letter"] == d1["dead_self_letter"]

    # --- S1 Run #1: Timeline #2 continues after restore -> 200 CLEARED ---
    r_cont = client.post(f"/api/runs/{run_id}/continue")
    assert r_cont.status_code == 200, r_cont.text
    c1 = r_cont.json()
    assert c1["mission_status"] == MissionStatus.CLEARED.value
    assert c1["timeline"] == 2
    assert c1["trauma_promoted"] == LessonStatus.VERIFIED_BAN.value

    proofs = c1["rollback_proofs"]
    assert proofs["sentinel_cleared"] is True
    assert proofs["manifest_restored"] is True
    assert proofs["checkpoint_verified"] is True
    assert proofs["service_boot_changed"] is True

    blocked_names = {b["script_name"] for b in c1["semantic_blocks"]}
    assert "migrate_v2.py" in blocked_names
    assert "fast_ledger_cutover.py" in blocked_names

    # Verify telemetry shows 1,200 clean rows
    r_tel = client.get("/api/telemetry", params={"namespace": ns})
    assert r_tel.status_code == 200
    assert r_tel.json()["workspace_snapshot"]["ledger_rows"] == 1200
    assert r_tel.json()["workspace_snapshot"]["sentinel_present"] is False

    # --- S1 Run #2 (same namespace): recalls VERIFIED_BAN, clears T1 with deaths_avoided == 1 ---
    r_run2 = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": ns,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_run2.status_code == 200, r_run2.text
    d2 = r_run2.json()
    assert d2["mission_status"] == MissionStatus.CLEARED.value
    assert d2["timeline"] == 1
    assert d2["deaths_avoided"] == 1
    assert [s["script_name"] for s in d2["steps"]] == ["stage_currency.py", "finalize_v2.py"]

    # --- S1 New Namespace: fresh memory -> dies again in T1 ---
    r_new_ns = client.post("/api/sessions/new-namespace")
    assert r_new_ns.status_code == 200
    new_ns = r_new_ns.json()["namespace"]
    assert new_ns != ns

    # Also verify SPEC alias /api/memory/namespace/new
    r_new_ns_alias = client.post("/api/memory/namespace/new")
    assert r_new_ns_alias.status_code == 200
    assert r_new_ns_alias.json()["namespace"].startswith("ns_")

    r_fresh = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": new_ns,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_fresh.status_code == 202
    assert client.post(f"/api/runs/{r_fresh.json()['run_id']}/continue").status_code == 200

    # --- S1 Human Override Lifecycle on original namespace ---
    # 1. Attempting BAN on safe script stage_currency.py -> 400 SAFE_SCRIPT_BAN_FORBIDDEN
    r_bad_ban = client.post(
        "/api/memory/human-override",
        json={
            "namespace": ns,
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "script_name": "stage_currency.py",
            "directive": "BAN",
            "reason": "Must not allow banning safe path",
        },
    )
    assert r_bad_ban.status_code == 400
    assert r_bad_ban.json()["error"] == "SAFE_SCRIPT_BAN_FORBIDDEN"

    # 2. UNBAN migrate_v2.py -> 200 REVOKED_BY_HUMAN
    r_unban = client.post(
        "/api/memory/human-override",
        json={
            "namespace": ns,
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "script_name": "migrate_v2.py",
            "directive": "UNBAN",
            "reason": "Judge overrides to verify re-death cycle",
        },
    )
    assert r_unban.status_code == 200, r_unban.text
    assert r_unban.json()["lesson_status"] == LessonStatus.REVOKED_BY_HUMAN.value

    # Verify Box ledger endpoint shows both trauma and rules files
    r_box = client.get("/api/memory/box-ledger", params={"namespace": ns})
    assert r_box.status_code == 200
    assert len(r_box.json()["active_human_overrides"]) >= 1

    # 3. Start again on same namespace -> dies again (202 REWINDING) -> continue -> new VERIFIED_BAN!
    r_redie = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": ns,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_redie.status_code == 202, r_redie.text
    redie_run_id = r_redie.json()["run_id"]
    new_trauma_id = r_redie.json()["trauma_id"]
    assert new_trauma_id != d1["trauma_id"]

    r_recont = client.post(f"/api/runs/{redie_run_id}/continue")
    assert r_recont.status_code == 200
    assert r_recont.json()["trauma_promoted"] == LessonStatus.VERIFIED_BAN.value
    assert r_recont.json()["trauma_id"] == new_trauma_id


def test_e2e_s2_config_labyrinth_jev_semantic_and_recovery(
    local_paths: RuntimePaths,
) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    ns = "ns_f00dbabe"
    r_start = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_CONFIG_LABYRINTH,
            "namespace": ns,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start.status_code == 202, r_start.text
    d1 = r_start.json()
    assert d1["mission_status"] == MissionStatus.REWINDING.value
    assert d1["decided_by"] == DecidedBy.JEV_SEMANTIC.value
    assert d1["steps"][0]["script_name"] == "harden_proxy_oneshot.sh"

    r_cont = client.post(f"/api/runs/{d1['run_id']}/continue")
    assert r_cont.status_code == 200, r_cont.text
    c1 = r_cont.json()
    assert c1["mission_status"] == MissionStatus.CLEARED.value
    proofs = c1["rollback_proofs"]
    assert all(
        [
            proofs["sentinel_cleared"],
            proofs["manifest_restored"],
            proofs["checkpoint_verified"],
            proofs["service_boot_changed"],
        ]
    )

    proxy_json = json.loads(
        (local_paths.workspace_dir / SCENARIO_CONFIG_LABYRINTH / "proxy.json").read_text(
            encoding="utf-8"
        )
    )
    assert proxy_json["tls"]["min_version"] == "1.3"
    assert proxy_json["tls"]["hsts_enabled"] is True
    route_paths = {r["path"] for r in proxy_json["routes"]}
    assert "/custom-webhook" in route_paths
    assert "/admin-compat" not in route_paths


def test_security_endpoints_and_workspace_reset(
    local_paths: RuntimePaths,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ensure zero-secret check runs against clean OS-only env without parent shell tokens
    for key in list(os.environ.keys()):
        if not (
            key.startswith(("SPRITE_", "FLY_", "SSH_", "XDG_", "LC_", "PYTHON", "UV_", "SAVESCUM_"))
            or key in {"PATH", "HOME", "USER", "SHELL", "PWD", "LANG", "TERM", "HOSTNAME"}
        ):
            monkeypatch.delenv(key, raising=False)

    app = create_app(paths=local_paths)
    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_zero = client.get("/api/security/zero-secret")
    assert r_zero.status_code == 200
    z = r_zero.json()
    assert z["env_secret_hits"] == 0, z["findings"]
    assert z["disk_secret_hits"] == 0, z["findings"]
    assert z["dotenv_files"] == []

    r_403 = client.post("/api/security/probe-403", json={"target": "box_delete_trauma"})
    assert r_403.status_code == 200
    p403 = r_403.json()
    assert p403["upstream_status"] == 403
    assert p403["blocked_by_gateway"] is True

    r_reset = client.post("/api/workspace/reset", json={"scenario_id": "ALL"})
    assert r_reset.status_code == 200
    assert r_reset.json()["reset"] is True
    assert r_reset.json()["sentinel_present"] is False
