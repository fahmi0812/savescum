from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from app.config import SCENARIO_CONFIG_LABYRINTH, RuntimePaths, resolve_paths
from app.connectors.gateway import SpritesGatewayClient
from app.connectors.jev import JevClient
from app.connectors.planner_llm import ActionPlanner
from app.models import ForensicDiff, HardProbeResult, PlannerMode, PlannerSource


def test_jev_client_resolves_live_typesafe_gateway_slug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_urls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        recorded_urls.append((request.method, url_str))
        if request.url.path == "/v1/gateway/list":
            return httpx.Response(
                200,
                json={
                    "available": [{"provider": "typesafe", "display_name": "TypeSafeAI"}],
                    "connections": [{"provider": "typesafe", "id": "conn_123"}],
                },
            )
        if request.url.path == "/v1/gateway/typesafe/conn_123/v1/models":
            return httpx.Response(200, json={"data": [{"id": "jev-1.14.0"}]})
        if request.url.path == "/v1/gateway/typesafe/conn_123/v1/systemone":
            body = json.loads(request.content.decode("utf-8"))
            name = body.get("name")
            if name in {"did_action_corrupt_or_destroy_data", "is_workspace_softlocked"}:
                return httpx.Response(200, json={"probability": 0.91})
            if name == "goal_progress_score":
                return httpx.Response(200, json={"score": 0.4})
            if name == "next_orchestrator_decision":
                return httpx.Response(
                    200,
                    json={
                        "choice": "ROLLBACK_AND_REMEMBER",
                        "confidence": 0.95,
                        "rationale": "TLS downgraded via live TypeSafe gateway",
                    },
                )
            if name == "select_next_safe_script":
                return httpx.Response(200, json={"choice": "configure_tls13_policy.py"})
        return httpx.Response(404, json={"error": "unexpected path", "path": request.url.path})

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_async_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mock_async_client)

    gw = SpritesGatewayClient(runtime_mode="live")
    assert asyncio.run(gw.resolve_gateway_target("typesafe")) == ("typesafe", "conn_123")
    assert asyncio.run(gw.get_connection_id("typesafeai")) == "conn_123"
    assert asyncio.run(gw.get_connection_id("typesafe")) == "conn_123"

    jev = JevClient(gateway=gw)
    result = asyncio.run(
        jev.evaluate(
            scenario_id=SCENARIO_CONFIG_LABYRINTH,
            goal_text="Enable TLS 1.3 and strict headers",
            script_name="harden_proxy_oneshot.sh",
            forensic_diff=ForensicDiff(files_changed=["tls_policy.conf"], diff_evidence_present=True),
            hard_probe=HardProbeResult(scenario_id=SCENARIO_CONFIG_LABYRINTH, exit_code=0),
            runtime_mode="live",
        )
    )

    assert result.jev_status == "LIVE_GATEWAY"
    assert result.degraded is False
    assert result.verdict == "ROLLBACK_AND_REMEMBER"
    assert ("GET", "https://api.sprites.dev/v1/gateway/typesafe/conn_123/v1/models") in recorded_urls
    systemone_calls = [
        url
        for method, url in recorded_urls
        if method == "POST" and url == "https://api.sprites.dev/v1/gateway/typesafe/conn_123/v1/systemone"
    ]
    assert len(systemone_calls) == 4
    assert all("typesafeai" not in url for _, url in recorded_urls)

    planner = ActionPlanner()
    picked, source = asyncio.run(
        planner.plan_next_action(
            scenario=SCENARIO_CONFIG_LABYRINTH,
            allowed_candidates=["configure_tls13_policy.py", "update_route_headers.py"],
            completed_steps=[],
            planner_mode=PlannerMode.LIVE,
            gateway_client=gw,
        )
    )
    assert picked == "configure_tls13_policy.py"
    assert source == PlannerSource.JEV_CHOICE


def test_gateway_typesafe_alias_and_sync_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAVESCUM_CONN_TYPESAFEAI", raising=False)
    monkeypatch.setenv("SAVESCUM_CONN_TYPESAFE", "conn_env_ts")

    gw = SpritesGatewayClient(runtime_mode="live")
    assert gw.get_connection_id_sync("typesafeai") == "conn_env_ts"
    assert gw.get_connection_id_sync("typesafe") == "conn_env_ts"
    assert asyncio.run(gw.resolve_gateway_target("typesafeai")) == ("typesafe", "conn_env_ts")


def test_scan_zero_secrets_prunes_excluded_dirs_and_checks_top_level_dotenv(
    local_paths: RuntimePaths,
) -> None:
    # Excluded directories under runtime_home and workspace_dir must NEVER be walked
    cache_dir = local_paths.runtime_home / ".cache" / "pip"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "leak.py").write_text('TOKEN = "sk-test1234567890abcdef"\n', encoding="utf-8")

    venv_dir = local_paths.runtime_home / ".venv" / "lib"
    venv_dir.mkdir(parents=True, exist_ok=True)
    (venv_dir / ".env").write_text("SECRET=1\n", encoding="utf-8")

    ws_cache = local_paths.workspace_dir / ".cache"
    ws_cache.mkdir(parents=True, exist_ok=True)
    (ws_cache / "cached_token.txt").write_text("sk-test1234567890abcdef\n", encoding="utf-8")

    # Oversized file (> 256 KB) in workspace_dir must be skipped
    local_paths.workspace_dir.mkdir(parents=True, exist_ok=True)
    (local_paths.workspace_dir / "big_dump.txt").write_text(
        ("x" * 270_000) + "\nsk-test1234567890abcdef\n",
        encoding="utf-8",
    )

    # Top-level .env directly in runtime_home MUST be detected quickly
    top_dotenv = local_paths.runtime_home / ".env"
    top_dotenv.write_text("PINECONE_ENV=us-east-1\n", encoding="utf-8")

    gw = SpritesGatewayClient(runtime_mode="local")
    t0 = time.monotonic()
    res = gw.scan_zero_secrets(local_paths, env={})
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    assert elapsed_ms < 100.0
    assert res.dotenv_files == [str(top_dotenv)]
    assert res.disk_secret_hits == 0
    assert "DOTENV_FILE:.env" in res.findings
    assert not any("DISK_SECRET_HIT" in f for f in res.findings)

