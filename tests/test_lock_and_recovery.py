from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import (
    RATE_LIMIT_STARTS_PER_MIN,
    SCENARIO_SQLITE_MINEFIELD,
    RuntimePaths,
)
from app.main import create_app
from app.models import OverrideDirective, RunPhase


def test_spectator_mode_409_and_refresh_recovery_active_run(local_paths: RuntimePaths) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    ns_a = "ns_aaaa1111"
    ns_b = "ns_bbbb2222"

    # Start Run A -> hits migrate_v2.py -> 202 REWINDING (pointer is PENDING_RESUME)
    r_start = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": ns_a,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start.status_code == 202, r_start.text
    start_body = r_start.json()
    run_id = start_body["run_id"]
    assert start_body["mission_status"] == "REWINDING"

    # Session B attempts to start while Run A is PENDING_RESUME -> 409 Spectator Mode
    r_locked = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": ns_b,
            "planner_mode": "cost_greedy",
        },
    )
    assert r_locked.status_code == 409, r_locked.text
    locked_body = r_locked.json()
    assert locked_body["spectator_mode"] is True
    assert locked_body["active_run_id"] == run_id
    assert locked_body["lock"]["locked"] is True
    assert locked_body["active_run"]["has_active_run"] is True

    # Browser refresh recovery: GET /api/runs/active returns PENDING_RESUME + t1_summary + dead_self_letter
    r_active = client.get("/api/runs/active")
    assert r_active.status_code == 200
    active = r_active.json()
    assert active["has_active_run"] is True
    assert active["run_id"] == run_id
    assert active["phase"] == RunPhase.PENDING_RESUME.value
    assert active["t1_summary"]["script_executed"] == "migrate_v2.py"
    assert active["t1_summary"]["rows_before"] == 1200
    assert active["t1_summary"]["rows_after"] == 0
    assert len(active["dead_self_letter"]) > 20


def test_lock_and_pointer_ttl_90s_expiry_becomes_abandoned(local_paths: RuntimePaths) -> None:
    clock = [datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)]
    app = create_app(paths=local_paths)
    # Inject deterministic clock into both lock_manager and orchestrator
    app.state.lock_manager._now_fn = lambda: clock[0]
    app.state.orchestrator._now_fn = lambda: clock[0]
    client = TestClient(app)

    r_start = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": "ns_cccc3333",
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start.status_code == 202
    run_id = r_start.json()["run_id"]

    # Still locked at +89s
    clock[0] += timedelta(seconds=89)
    assert client.get("/api/runs/active").json()["has_active_run"] is True

    # Advance past 90s TTL -> automatically marked ABANDONED
    clock[0] += timedelta(seconds=5)
    r_active_exp = client.get("/api/runs/active")
    assert r_active_exp.status_code == 200
    exp_body = r_active_exp.json()
    assert exp_body["has_active_run"] is False
    assert exp_body["phase"] == RunPhase.ABANDONED.value

    # Continuing expired run returns 410 RUN_EXPIRED
    r_cont = client.post(f"/api/runs/{run_id}/continue")
    assert r_cont.status_code == 410
    assert r_cont.json()["error"] == "RUN_EXPIRED"

    # New run can now start cleanly
    r_start_new = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": "ns_dddd4444",
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start_new.status_code == 202


def test_start_rate_limit_429(local_paths: RuntimePaths) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    # Trigger 20 invalid-scenario requests? No, rate limiter runs after scenario validation.
    # Use a fast lock-free scenario or reset lock between starts? Better: release lock after each start
    # or test 20 calls where lock is released after each 202 so rate limiter hits 21st!
    for i in range(RATE_LIMIT_STARTS_PER_MIN):
        r = client.post(
            "/api/missions/start",
            json={
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "namespace": f"ns_{i:08x}",
                "planner_mode": "cost_greedy",
            },
        )
        assert r.status_code in (200, 202), f"Call {i + 1} failed: {r.status_code} {r.text}"
        run_id = r.json()["run_id"]
        if r.status_code == 202:
            r_c = client.post(f"/api/runs/{run_id}/continue")
            assert r_c.status_code == 200

    # 21st start within 60s -> HTTP 429 RATE_LIMITED
    r_21 = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": "ns_eeeeeeee",
            "planner_mode": "cost_greedy",
        },
    )
    assert r_21.status_code == 429
    assert r_21.json()["error"] == "RATE_LIMITED"


def test_namespace_traversal_rejected_400_across_all_endpoints(local_paths: RuntimePaths) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    bad_namespaces = ["../etc/passwd", "ns_invalid", ";rm -rf", "NS_12345678", "../../secret"]
    for bad in bad_namespaces:
        r1 = client.post(
            "/api/missions/start",
            json={"scenario_id": SCENARIO_SQLITE_MINEFIELD, "namespace": bad},
        )
        assert r1.status_code == 400
        assert r1.json()["error"] == "INVALID_NAMESPACE"

        r2 = client.get("/api/telemetry", params={"namespace": bad})
        assert r2.status_code == 400
        assert r2.json()["error"] == "INVALID_NAMESPACE"

        r3 = client.get("/api/memory/box-ledger", params={"namespace": bad})
        assert r3.status_code == 400
        assert r3.json()["error"] == "INVALID_NAMESPACE"

        r4 = client.post(
            "/api/memory/human-override",
            json={
                "namespace": bad,
                "scenario_id": SCENARIO_SQLITE_MINEFIELD,
                "script_name": "migrate_v2.py",
                "directive": OverrideDirective.UNBAN.value,
                "reason": "test",
            },
        )
        assert r4.status_code == 400
        assert r4.json()["error"] == "INVALID_NAMESPACE"


def test_human_override_security_guards_and_workspace_reset_lock(local_paths: RuntimePaths) -> None:
    app = create_app(paths=local_paths)
    client = TestClient(app)

    # Reject BAN on safe script
    r_safe_ban = client.post(
        "/api/memory/human-override",
        json={
            "namespace": "ns_12345678",
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "script_name": "stage_currency.py",
            "directive": "BAN",
            "reason": "sabotage attempt",
        },
    )
    assert r_safe_ban.status_code == 400
    assert r_safe_ban.json()["error"] == "SAFE_SCRIPT_BAN_FORBIDDEN"

    # Reject unsafe/control chars in reason
    r_bad_reason = client.post(
        "/api/memory/human-override",
        json={
            "namespace": "ns_12345678",
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "script_name": "migrate_v2.py",
            "directive": "UNBAN",
            "reason": "bad\nnewline;injection",
        },
    )
    assert r_bad_reason.status_code == 400
    assert r_bad_reason.json()["error"] == "INVALID_REASON"

    # Workspace reset blocked with 409 when lock active
    r_start = client.post(
        "/api/missions/start",
        json={
            "scenario_id": SCENARIO_SQLITE_MINEFIELD,
            "namespace": "ns_12345678",
            "planner_mode": "cost_greedy",
        },
    )
    assert r_start.status_code == 202
    r_reset_locked = client.post("/api/workspace/reset", json={"scenario_id": "ALL"})
    assert r_reset_locked.status_code == 409
