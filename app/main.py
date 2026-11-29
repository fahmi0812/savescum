from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Body, FastAPI, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import APP_ROOT, RuntimePaths, resolve_paths
from app.connectors.box_store import BoxLedgerStore
from app.connectors.gateway import SpritesGatewayClient
from app.connectors.jev import JevClient
from app.connectors.pinecone_store import PineconeTraumaStore
from app.connectors.planner_llm import ActionPlanner
from app.connectors.trauma_memory import TraumaMemoryService
from app.engine.orchestrator import SavescumOrchestrator
from app.engine.scorer import CompositeScorer
from app.models import (
    ActiveRunResponse,
    BoxLedgerResponse,
    ContinueRunRequest,
    ContinueRunResponse,
    HealthResponse,
    HumanOverrideRequest,
    HumanOverrideResponse,
    MissionStartRequest,
    MissionStartResponse,
    NewNamespaceRequest,
    NewNamespaceResponse,
    Probe403Request,
    Probe403Response,
    TelemetryResponse,
    WorkspaceResetRequest,
    WorkspaceResetResponse,
    ZeroSecretResponse,
)
from app.runtime import MissionLockManager, StartRateLimiter, create_runtime


def _bad_namespace_response() -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "error": "INVALID_NAMESPACE",
            "pattern": "^ns_[0-9a-f]{8}$",
        },
    )


def create_app(
    paths: RuntimePaths | None = None,
    runtime_mode: Literal["live", "local"] | None = None,
) -> FastAPI:
    resolved_paths = paths or resolve_paths(runtime_mode=runtime_mode)
    mode = resolved_paths.runtime_mode

    runtime = create_runtime(resolved_paths)
    lock_manager = MissionLockManager(
        lock_path=resolved_paths.mission_lock_path,
        service_boot_id=runtime.service_boot_id,
    )
    rate_limiter = StartRateLimiter()
    gateway = SpritesGatewayClient(runtime_mode=mode)
    jev_client = JevClient(gateway=gateway)
    pinecone_store = PineconeTraumaStore(
        paths=resolved_paths,
        gateway=gateway,
        runtime_mode=mode,
    )
    box_store = BoxLedgerStore(
        paths=resolved_paths,
        gateway=gateway,
        runtime_mode=mode,
    )
    memory = TraumaMemoryService(
        paths=resolved_paths,
        pinecone_store=pinecone_store,
        box_store=box_store,
    )
    planner = ActionPlanner()
    scorer = CompositeScorer()
    orchestrator = SavescumOrchestrator(
        paths=resolved_paths,
        runtime=runtime,
        lock_manager=lock_manager,
        rate_limiter=rate_limiter,
        gateway=gateway,
        jev_client=jev_client,
        memory=memory,
        planner=planner,
        scorer=scorer,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Strictly read-only startup: never trigger restore on boot.
        yield

    fastapi_app = FastAPI(
        title="SAVESCUM",
        version="1.0.0",
        lifespan=lifespan,
    )
    fastapi_app.state.paths = resolved_paths
    fastapi_app.state.runtime = runtime
    fastapi_app.state.lock_manager = lock_manager
    fastapi_app.state.rate_limiter = rate_limiter
    fastapi_app.state.gateway = gateway
    fastapi_app.state.jev_client = jev_client
    fastapi_app.state.pinecone_store = pinecone_store
    fastapi_app.state.box_store = box_store
    fastapi_app.state.memory = memory
    fastapi_app.state.planner = planner
    fastapi_app.state.scorer = scorer
    fastapi_app.state.orchestrator = orchestrator

    static_dir = APP_ROOT / "static"
    if static_dir.is_dir():
        fastapi_app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @fastapi_app.get("/", include_in_schema=False)
    async def root_index() -> Any:
        index_file = static_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return HTMLResponse(
            "<!doctype html><html><head><title>SAVESCUM</title></head>"
            "<body><h1>SAVESCUM</h1><p>API online.</p></body></html>"
        )

    @fastapi_app.get("/api/health", response_model=HealthResponse)
    @fastapi_app.get("/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        return await orchestrator.get_health()

    @fastapi_app.get("/api/telemetry", response_model=TelemetryResponse)
    async def get_telemetry(namespace: str | None = Query(default=None)) -> Any:
        try:
            return await orchestrator.get_telemetry(namespace=namespace)
        except ValueError:
            return _bad_namespace_response()

    @fastapi_app.get("/api/runs/active", response_model=ActiveRunResponse)
    async def get_active_run() -> ActiveRunResponse:
        return await orchestrator.get_active_run()

    @fastapi_app.post("/api/missions/start", response_model=MissionStartResponse)
    async def start_mission(req: MissionStartRequest, request: Request) -> Any:
        client_key = request.client.host if request.client else "global"
        status_code, payload = await orchestrator.start_mission(req, client_key=client_key)
        if isinstance(payload, MissionStartResponse):
            return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))
        return JSONResponse(status_code=status_code, content=payload)

    @fastapi_app.post("/api/runs/{run_id}/continue", response_model=ContinueRunResponse)
    async def continue_run(
        run_id: str,
        _body: ContinueRunRequest | None = Body(default=None),
    ) -> Any:
        status_code, payload = await orchestrator.continue_run(run_id)
        if isinstance(payload, ContinueRunResponse):
            return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))
        return JSONResponse(status_code=status_code, content=payload)

    @fastapi_app.post("/api/workspace/reset", response_model=WorkspaceResetResponse)
    async def reset_workspace_endpoint(
        req: WorkspaceResetRequest | None = Body(default=None),
    ) -> Any:
        scenario_id = req.scenario_id if req is not None else "ALL"
        status_code, payload = await orchestrator.reset_workspace_api(scenario_id=scenario_id)
        if isinstance(payload, WorkspaceResetResponse):
            return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))
        return JSONResponse(status_code=status_code, content=payload)

    @fastapi_app.post("/api/sessions/new-namespace", response_model=NewNamespaceResponse)
    @fastapi_app.post("/api/memory/namespace/new", response_model=NewNamespaceResponse)
    async def new_namespace(
        _req: NewNamespaceRequest | None = Body(default=None),
    ) -> NewNamespaceResponse:
        return await orchestrator.new_namespace()

    @fastapi_app.get("/api/memory/box-ledger", response_model=BoxLedgerResponse)
    async def get_box_ledger(namespace: str = Query(default="")) -> Any:
        try:
            return await orchestrator.get_box_ledger(namespace=namespace)
        except ValueError:
            return _bad_namespace_response()

    @fastapi_app.post("/api/memory/human-override", response_model=HumanOverrideResponse)
    async def apply_human_override(req: HumanOverrideRequest) -> Any:
        try:
            return await orchestrator.apply_human_override(req)
        except ValueError as exc:
            err = str(exc)
            if err == "INVALID_NAMESPACE":
                return _bad_namespace_response()
            return JSONResponse(
                status_code=400,
                content={
                    "error": err,
                    "script_name": req.script_name,
                    "scenario_id": req.scenario_id,
                },
            )

    @fastapi_app.get("/api/security/zero-secret", response_model=ZeroSecretResponse)
    async def get_zero_secret() -> ZeroSecretResponse:
        return await orchestrator.get_zero_secret()

    @fastapi_app.post("/api/security/probe-403", response_model=Probe403Response)
    async def run_probe_403(req: Probe403Request | None = Body(default=None)) -> Probe403Response:
        return await orchestrator.run_probe_403(req or Probe403Request())

    return fastapi_app


app: FastAPI = create_app()
