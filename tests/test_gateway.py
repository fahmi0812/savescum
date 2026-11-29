from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from app.config import SCENARIO_CONFIG_LABYRINTH, SCENARIO_SQLITE_MINEFIELD, RuntimePaths, resolve_paths
from app.connectors.embeddings import embed_script_64
from app.connectors.gateway import SpritesGatewayClient
from app.connectors.jev import JevClient
from app.connectors.pinecone_store import PineconeTraumaStore
from app.connectors.planner_llm import ActionPlanner
from app.models import DecidedBy, ForensicDiff, HardProbeResult, LessonStatus, PlannerMode, PlannerSource, TraumaRecord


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


def test_pinecone_documents_api_fallback_on_400(
    local_paths: RuntimePaths,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAVESCUM_CONN_PINECONE", "conn_pc_2026")

    recorded_calls: list[tuple[str, str, str | None]] = []
    docs_store: dict[str, dict[str, object]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        api_ver = request.headers.get("X-Pinecone-Api-Version")
        recorded_calls.append((request.method, path, api_ver))

        if path == "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/vectors/upsert":
            return httpx.Response(
                400,
                json={"error": {"message": "Legacy vectors/upsert unsupported; use Documents API"}},
            )

        if path == "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/upsert":
            assert api_ver == "2026-07"
            payload = json.loads(request.content.decode("utf-8"))
            for doc in payload["documents"]:
                docs_store[doc["_id"]] = dict(doc)
            return httpx.Response(202, json={"status": "accepted"})

        if path == "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/search":
            assert api_ver == "2026-07"
            hits = [
                {
                    "_id": doc_id,
                    "_score": 0.94,
                    "fields": {k: v for k, v in doc.items() if k != "_id"},
                }
                for doc_id, doc in docs_store.items()
            ]
            return httpx.Response(200, json={"result": {"hits": hits}})

        if path == "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/fetch":
            assert api_ver == "2026-07"
            payload = json.loads(request.content.decode("utf-8"))
            fetched = {
                doc_id: {
                    "_id": doc_id,
                    "fields": {k: v for k, v in docs_store[doc_id].items() if k != "_id"},
                }
                for doc_id in payload["ids"]
                if doc_id in docs_store
            }
            return httpx.Response(200, json={"documents": fetched})

        if path == "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/update":
            assert api_ver == "2026-07"
            payload = json.loads(request.content.decode("utf-8"))
            for doc_patch in payload["documents"]:
                doc_id = doc_patch["_id"]
                assert doc_id in docs_store
                docs_store[doc_id].update({k: v for k, v in doc_patch.items() if k != "_id"})
            return httpx.Response(202, json={"status": "accepted"})

        return httpx.Response(404, json={"error": "unexpected path", "path": path})

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def mock_async_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mock_async_client)

    gw = SpritesGatewayClient(runtime_mode="live")
    pc = PineconeTraumaStore(local_paths, gateway=gw, runtime_mode="live")
    vec = embed_script_64("DROP TABLE transactions;", "migrate_v2.py", SCENARIO_SQLITE_MINEFIELD)
    record = TraumaRecord(
        trauma_id="trm_doc_001",
        namespace="ns_a1b2c3d4",
        run_id="run_doc_1",
        scenario_id=SCENARIO_SQLITE_MINEFIELD,
        timeline=1,
        slot_id="slot_1",
        banned_action="migrate_v2.py",
        script_sha256="abc123",
        failure_signature=["drop_table_transactions"],
        lesson_status=LessonStatus.ACTIVE,
        decided_by=DecidedBy.BOTH,
        dead_self_letter="Sentence 1. Sentence 2.",
        rationale="Dropped rows",
        valid_from="2026-11-29T00:00:00+00:00",
        updated_at="2026-11-29T00:00:00+00:00",
        vector=vec,
    )

    assert asyncio.run(pc.upsert_trauma(record)) is True
    assert pc._use_documents_api is True
    assert pc.last_status_code == 202
    assert pc.last_error is None

    matches = asyncio.run(
        pc.query_similar(
            namespace="ns_a1b2c3d4",
            scenario_id=SCENARIO_SQLITE_MINEFIELD,
            vector=vec,
            top_k=5,
        )
    )
    assert len(matches) == 1
    assert matches[0][0].trauma_id == "trm_doc_001"
    assert matches[0][0].banned_action == "migrate_v2.py"
    assert matches[0][1] == pytest.approx(0.94)

    fetched = asyncio.run(pc.fetch_by_ids("ns_a1b2c3d4", ["trm_doc_001"]))
    assert len(fetched) == 1
    assert fetched[0].trauma_id == "trm_doc_001"
    assert fetched[0].lesson_status == LessonStatus.ACTIVE

    assert asyncio.run(
        pc.update_status(
            "ns_a1b2c3d4",
            "trm_doc_001",
            LessonStatus.VERIFIED_BAN,
            {"updated_at": "2026-11-29T00:01:00+00:00"},
        )
    ) is True
    assert pc.last_status_code == 202

    fetched_after = asyncio.run(pc.fetch_by_ids("ns_a1b2c3d4", ["trm_doc_001"]))
    assert len(fetched_after) == 1
    assert fetched_after[0].lesson_status == LessonStatus.VERIFIED_BAN

    called_paths_only = [p for _m, p, _v in recorded_calls]
    assert called_paths_only == [
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/vectors/upsert",
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/upsert",
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/search",
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/fetch",
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/update",
        "/v1/gateway/pinecone/conn_pc_2026/indexes/savescum-trauma/namespaces/ns_a1b2c3d4/documents/fetch",
    ]


