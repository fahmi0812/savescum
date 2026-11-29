from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

from app.config import (
    MAX_STEPS_PER_TIMELINE,
    MAX_TIMELINES,
    PINECONE_INDEX_NAME,
    POINTER_TTL_SECONDS,
    SCENARIO_IDS,
    SCENARIO_SQLITE_MINEFIELD,
    SPRITE_API_SOCK,
    STORAGE_DRIVER,
    RuntimePaths,
    generate_namespace,
    validate_namespace,
)
from app.connectors.embeddings import extract_failure_signature, sha256_normalized
from app.connectors.gateway import SpritesGatewayClient
from app.connectors.jev import JevClient
from app.connectors.planner_llm import ActionPlanner
from app.connectors.trauma_memory import TraumaMemoryService, build_dead_self_letter
from app.engine.scorer import CompositeScorer
from app.models import (
    ActiveRunResponse,
    BoxLedgerFileItem,
    BoxLedgerResponse,
    ContinueRunResponse,
    DecidedBy,
    ForensicDiff,
    HardProbeResult,
    HealthResponse,
    HumanOverrideRequest,
    HumanOverrideResponse,
    JevEvaluationResult,
    LeaseState,
    LessonStatus,
    LockStatus,
    MissionStartRequest,
    MissionStartResponse,
    MissionStatus,
    NewNamespaceResponse,
    PlannerMode,
    PlannerSource,
    Probe403Request,
    Probe403Response,
    ResumePointer,
    RollbackProofs,
    RunPhase,
    ScorerAction,
    SemanticBlockRecord,
    StepExecutionRecord,
    T1Summary,
    TelemetryResponse,
    TraumaRecord,
    VectorMode,
    WorkspaceResetResponse,
    WorkspaceSnapshot,
    ZeroSecretResponse,
)
from app.runtime.base import CheckpointSlot, SpriteRuntime
from app.runtime.lock import ACTIVE_LOCK_PHASES, MissionLockManager, StartRateLimiter
from app.scenarios.registry import ensure_all_golden_seeded, get_scenario, list_scenarios, reset_workspace


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


class TaskLeaseManager:
    """Manages Fly.io Sprites Tasks API lease (`/.sprite/api.sock`) with strict try/finally release."""

    def __init__(
        self,
        runtime_mode: str = "local",
        socket_path: Path = SPRITE_API_SOCK,
    ) -> None:
        self.runtime_mode = runtime_mode
        self.socket_path = socket_path
        self.lease_state: LeaseState = LeaseState.IDLE

    async def _put_lease(self, name: str, expire: str) -> None:
        if self.runtime_mode != "live" or not self.socket_path.exists():
            return
        try:
            transport = httpx.AsyncHTTPTransport(uds=str(self.socket_path))
            async with httpx.AsyncClient(transport=transport, timeout=2.0) as client:
                await client.put(
                    f"http://localhost/v1/tasks/{name}",
                    json={"expire": expire},
                )
        except Exception:
            pass

    async def _delete_lease(self, name: str) -> None:
        if self.runtime_mode != "live" or not self.socket_path.exists():
            return
        try:
            transport = httpx.AsyncHTTPTransport(uds=str(self.socket_path))
            async with httpx.AsyncClient(transport=transport, timeout=2.0) as client:
                await client.delete(f"http://localhost/v1/tasks/{name}")
        except Exception:
            pass

    @asynccontextmanager
    async def acquire(self, name: str = "savescum-step", expire: str = "3m") -> AsyncIterator[None]:
        await self._put_lease(name, expire)
        self.lease_state = LeaseState.LEASE_ACTIVE
        try:
            yield
        finally:
            try:
                await self._delete_lease(name)
            finally:
                self.lease_state = LeaseState.LEASE_RELEASED


class SavescumOrchestrator:
    """Transactional save-scumming orchestrator coordinating runtime, memory, planner, and scorer."""

    def __init__(
        self,
        paths: RuntimePaths,
        runtime: SpriteRuntime,
        lock_manager: MissionLockManager,
        rate_limiter: StartRateLimiter,
        gateway: SpritesGatewayClient,
        jev_client: JevClient,
        memory: TraumaMemoryService,
        planner: ActionPlanner,
        scorer: CompositeScorer,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.paths = paths
        self.runtime = runtime
        self.lock_manager = lock_manager
        self.rate_limiter = rate_limiter
        self.gateway = gateway
        self.jev_client = jev_client
        self.memory = memory
        self.planner = planner
        self.scorer = scorer
        self._now_fn: Callable[[], datetime] = now_fn or lock_manager._now_fn
        self.task_lease_manager = TaskLeaseManager(runtime_mode=paths.runtime_mode)
        if self.lock_manager.service_boot_id is None:
            self.lock_manager.service_boot_id = self.runtime.service_boot_id
        self._resuming_runs: set[str] = set()

        # Read-only golden seeding & initial workspace bootstrap (never calls trigger_restore)
        ensure_all_golden_seeded(self.paths)
        for scen in list_scenarios():
            if not scen.workspace_path(self.paths).exists():
                scen.reset_workspace_from_golden(self.paths)

    def _now(self) -> datetime:
        dt = self._now_fn()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _is_pointer_expired(self, pointer: ResumePointer) -> bool:
        exp = _parse_iso_utc(pointer.expires_at)
        if exp is None:
            return True
        return self._now() >= exp

    async def _load_and_reconcile_pointer(self, run_id: str | None = None) -> ResumePointer | None:
        pointer = await self.memory.load_active_resume_pointer(run_id=run_id)
        if pointer is None:
            return None
        if pointer.phase in ACTIVE_LOCK_PHASES and self._is_pointer_expired(pointer):
            pointer.phase = RunPhase.ABANDONED
            await self.memory.save_resume_pointer(pointer)
            self.lock_manager.release(pointer.run_id)
        return pointer

    @staticmethod
    def _build_t1_summary(
        run_id: str,
        scenario_id: str,
        timeline: int,
        script_name: str,
        decided_by: DecidedBy,
        before_manifest: Any,
        after_manifest: Any,
        forensic_diff: ForensicDiff,
        hard_probe: HardProbeResult,
        jev: JevEvaluationResult | None,
        decision_reason: str,
        timestamp: str,
    ) -> T1Summary:
        key_finding = (
            jev.rationale
            if jev is not None and not jev.degraded and jev.rationale
            else ("; ".join(hard_probe.failure_reasons) or decision_reason)
        )
        return T1Summary(
            run_id=run_id,
            scenario_id=scenario_id,
            timeline=timeline,
            script_executed=script_name,
            outcome="SOFT_LOCK",
            decided_by=decided_by,
            rows_before=before_manifest.db_row_count,
            rows_after=after_manifest.db_row_count,
            key_finding=key_finding,
            files_changed=list(forensic_diff.files_changed),
            timestamp=timestamp,
        )

    @staticmethod
    def _steps_summary(steps: list[StepExecutionRecord]) -> list[dict[str, Any]]:
        return [
            {
                "step_index": s.step_index,
                "timeline": s.timeline,
                "script_name": s.script_name,
                "exit_code": s.exit_code,
                "planner_mode": s.planner_mode.value,
                "planner_source": s.planner_source.value,
                "scorer_action": s.scorer_action.value,
                "decided_by": s.decided_by.value,
                "prereq_warning": s.prereq_warning,
            }
            for s in steps
        ]

    async def _run_timeline_loop(
        self,
        *,
        run_id: str,
        namespace: str,
        scenario_id: str,
        timeline: int,
        slot: CheckpointSlot,
        baseline_manifest: Any,
        planner_mode: PlannerMode,
        prior_t1_summary: T1Summary | None = None,
        prior_dead_self_letter: str = "",
    ) -> dict[str, Any]:
        scenario = get_scenario(scenario_id)
        source_map = {
            c.name: scenario.read_candidate_source(self.paths, c.name)
            for c in scenario.candidates
        }

        recall = await self.memory.recall_and_guard(
            namespace=namespace,
            scenario_id=scenario_id,
            candidates_source_map=source_map,
            invalidate_box_cache=True,
        )
        deaths_avoided = recall.deaths_avoided_count if timeline == 1 else 0
        allowed_candidates = list(recall.allowed_candidates)
        semantic_blocks = list(recall.blocked_records)

        steps: list[StepExecutionRecord] = []
        completed_steps: list[str] = []
        last_source = (
            PlannerSource.COST_GREEDY_HEURISTIC
            if planner_mode == PlannerMode.COST_GREEDY
            else PlannerSource.DETERMINISTIC_SAFE_FILTER
        )
        last_jev: JevEvaluationResult | None = None
        last_diff: ForensicDiff | None = None

        async with self.task_lease_manager.acquire(name="savescum-step", expire="3m"):
            for step_idx in range(1, MAX_STEPS_PER_TIMELINE + 1):
                remaining = [c for c in allowed_candidates if c not in completed_steps]
                if not remaining:
                    break

                script_name, planner_source = await self.planner.plan_next_action(
                    scenario=scenario,
                    allowed_candidates=remaining,
                    completed_steps=completed_steps,
                    planner_mode=planner_mode,
                    trauma_records=recall.active_traumas,
                    human_notes=None,
                    gateway_client=self.gateway,
                )
                last_source = planner_source

                t0 = time.perf_counter()
                before_texts = scenario.read_snapshot_texts(self.paths)
                before_manifest = scenario.capture_manifest(self.paths)
                exit_code, _stdout, _stderr = scenario.execute_candidate(self.paths, script_name)
                after_manifest = scenario.capture_manifest(self.paths)
                forensic_diff = scenario.compute_forensic_diff(
                    self.paths, before_manifest, after_manifest, before_texts
                )
                hard_probe = scenario.run_hard_probes(self.paths, exit_code, before_manifest)
                jev = await self.jev_client.evaluate(
                    scenario_id=scenario_id,
                    goal_text=scenario.goal_text,
                    script_name=script_name,
                    forensic_diff=forensic_diff,
                    hard_probe=hard_probe,
                    runtime_mode=self.paths.runtime_mode,
                )
                decision = self.scorer.evaluate(scenario_id, hard_probe, forensic_diff, jev)
                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))

                last_jev = jev
                last_diff = forensic_diff
                completed_steps.append(script_name)

                steps.append(
                    StepExecutionRecord(
                        step_index=step_idx,
                        timeline=timeline,
                        script_name=script_name,
                        exit_code=exit_code,
                        planner_mode=planner_mode,
                        planner_source=planner_source,
                        scorer_action=decision.action,
                        decided_by=decision.decided_by,
                        prereq_warning=decision.prereq_warning,
                        hard_probe=hard_probe,
                        forensic_diff=forensic_diff,
                        jev=jev,
                        elapsed_ms=elapsed_ms,
                    )
                )

                if decision.action == ScorerAction.MISSION_CLEAR:
                    return {
                        "outcome": "MISSION_CLEAR",
                        "deaths_avoided": deaths_avoided,
                        "semantic_blocks": semantic_blocks,
                        "steps": steps,
                        "planner_source": last_source,
                        "decided_by": decision.decided_by,
                        "jev": last_jev,
                        "forensic_diff": last_diff,
                    }

                if decision.action == ScorerAction.SOFT_LOCK:
                    now_dt = self._now()
                    now_iso = now_dt.isoformat()
                    src = source_map[script_name]
                    sig = extract_failure_signature(src, scenario_id=scenario_id, script_name=script_name)
                    letter = prior_dead_self_letter or build_dead_self_letter(
                        scenario_id=scenario_id,
                        script_name=script_name,
                        failure_signature=sig,
                        forensic_diff=forensic_diff,
                    )
                    if timeline > 1:
                        letter = build_dead_self_letter(
                            scenario_id=scenario_id,
                            script_name=script_name,
                            failure_signature=sig,
                            forensic_diff=forensic_diff,
                        )
                    t1_sum = prior_t1_summary or self._build_t1_summary(
                        run_id=run_id,
                        scenario_id=scenario_id,
                        timeline=timeline,
                        script_name=script_name,
                        decided_by=decision.decided_by,
                        before_manifest=baseline_manifest,
                        after_manifest=after_manifest,
                        forensic_diff=forensic_diff,
                        hard_probe=hard_probe,
                        jev=jev,
                        decision_reason=decision.reason,
                        timestamp=now_iso,
                    )
                    trauma_rec = TraumaRecord(
                        trauma_id=f"trm_{uuid.uuid4().hex[:10]}",
                        namespace=namespace,
                        run_id=run_id,
                        scenario_id=scenario_id,
                        timeline=timeline,
                        slot_id=slot.slot_id,
                        banned_action=script_name,
                        script_sha256=sha256_normalized(src),
                        failure_signature=sig,
                        lesson_status=LessonStatus.ACTIVE,
                        decided_by=decision.decided_by,
                        dead_self_letter=letter,
                        rationale=decision.reason,
                        valid_from=now_iso,
                        updated_at=now_iso,
                    )
                    saved_trauma = await self.memory.record_trauma(trauma_rec, source_code=src)
                    return {
                        "outcome": "SOFT_LOCK",
                        "deaths_avoided": deaths_avoided,
                        "semantic_blocks": semantic_blocks,
                        "steps": steps,
                        "planner_source": last_source,
                        "decided_by": decision.decided_by,
                        "jev": last_jev,
                        "forensic_diff": last_diff,
                        "trauma": saved_trauma,
                        "t1_summary": t1_sum,
                        "dead_self_letter": letter,
                    }

        return {
            "outcome": "ABORTED_MAX_RETRIES",
            "deaths_avoided": deaths_avoided,
            "semantic_blocks": semantic_blocks,
            "steps": steps,
            "planner_source": last_source,
            "decided_by": DecidedBy.NONE,
            "jev": last_jev,
            "forensic_diff": last_diff,
        }

    async def start_mission(
        self,
        req: MissionStartRequest,
        client_key: str = "global",
    ) -> tuple[int, dict[str, Any] | MissionStartResponse]:
        if req.scenario_id not in SCENARIO_IDS:
            return 400, {
                "error": "INVALID_SCENARIO",
                "allowed": list(SCENARIO_IDS),
            }

        if req.namespace is not None:
            try:
                namespace = validate_namespace(req.namespace)
            except ValueError:
                return 400, {
                    "error": "INVALID_NAMESPACE",
                    "pattern": "^ns_[0-9a-f]{8}$",
                }
        else:
            namespace = generate_namespace()

        if not self.rate_limiter.allow(client_key):
            return 429, {
                "error": "RATE_LIMITED",
                "detail": "Too many mission starts",
            }

        active_pointer = await self._load_and_reconcile_pointer()
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        acquired, lock_status = self.lock_manager.acquire(
            run_id=run_id,
            namespace=namespace,
            scenario_id=req.scenario_id,
            phase=RunPhase.RUNNING,
            active_pointer=active_pointer,
        )
        if not acquired:
            active_run = await self.get_active_run()
            return 409, {
                "error": "MISSION_IN_PROGRESS",
                "code": "MISSION_LOCKED",
                "spectator_mode": True,
                "active_run_id": lock_status.owner_run_id,
                "scenario_id": active_run.scenario_id or req.scenario_id,
                "phase": lock_status.phase.value if lock_status.phase else None,
                "timeline": active_run.timeline or 1,
                "lock_expires_at": lock_status.expires_at,
                "lock": lock_status.model_dump(mode="json"),
                "active_run": active_run.model_dump(mode="json"),
            }

        try:
            scenario = get_scenario(req.scenario_id)
            scenario.reset_workspace_from_golden(self.paths)
            slot = self.runtime.create_checkpoint(
                label=f"savescum:{namespace}:{run_id}:slot1",
                scenario_id=req.scenario_id,
                reuse_clean=True,
            )
            baseline_manifest = scenario.capture_manifest(self.paths)
            # Orchestrator writes sentinel AFTER SLOT 1 checkpoint is created
            self.runtime.ensure_sentinel(req.scenario_id)

            loop_res = await self._run_timeline_loop(
                run_id=run_id,
                namespace=namespace,
                scenario_id=req.scenario_id,
                timeline=1,
                slot=slot,
                baseline_manifest=baseline_manifest,
                planner_mode=req.planner_mode,
            )

            outcome = loop_res["outcome"]
            deaths_avoided = int(loop_res["deaths_avoided"])
            semantic_blocks: list[SemanticBlockRecord] = loop_res["semantic_blocks"]
            steps: list[StepExecutionRecord] = loop_res["steps"]
            planner_source: PlannerSource = loop_res["planner_source"]
            decided_by: DecidedBy = loop_res["decided_by"]
            jev: JevEvaluationResult | None = loop_res["jev"]
            forensic_diff: ForensicDiff | None = loop_res["forensic_diff"]

            if outcome == "SOFT_LOCK":
                trauma: TraumaRecord = loop_res["trauma"]
                t1_summary: T1Summary = loop_res["t1_summary"]
                dead_self_letter: str = loop_res["dead_self_letter"]
                prev_boot_id = self.runtime.service_boot_id
                expires_at = (self._now() + timedelta(seconds=POINTER_TTL_SECONDS)).isoformat()

                pointer = ResumePointer(
                    run_id=run_id,
                    namespace=namespace,
                    scenario_id=req.scenario_id,
                    slot_id=slot.slot_id,
                    next_timeline=2,
                    trauma_id=trauma.trauma_id,
                    banned_action=trauma.banned_action,
                    phase=RunPhase.PENDING_RESUME,
                    expires_at=expires_at,
                    prev_service_boot_id=prev_boot_id,
                    last_step=steps[-1].script_name if steps else None,
                    steps_summary=self._steps_summary(steps),
                    t1_summary=t1_summary,
                    dead_self_letter=dead_self_letter,
                    baseline_manifest=baseline_manifest,
                )
                ptr_filename = await self.memory.save_resume_pointer(pointer)
                pointer.pointer_filename = ptr_filename
                self.lock_manager.update_phase(run_id, RunPhase.PENDING_RESUME, extend_ttl=True)

                # Trigger disk rewind AFTER task lease released & pointer saved
                self.runtime.trigger_restore(slot.slot_id)

                return 202, MissionStartResponse(
                    run_id=run_id,
                    namespace=namespace,
                    scenario_id=req.scenario_id,
                    mission_status=MissionStatus.REWINDING,
                    timeline=1,
                    prev_service_boot_id=prev_boot_id,
                    target_slot=slot.slot_id,
                    next_timeline=2,
                    decided_by=decided_by,
                    planner_mode=req.planner_mode,
                    planner_source=planner_source,
                    deaths_avoided=deaths_avoided,
                    semantic_blocks=semantic_blocks,
                    steps=steps,
                    t1_summary=t1_summary,
                    dead_self_letter=dead_self_letter,
                    jev=jev,
                    forensic_diff=forensic_diff,
                    trauma_id=trauma.trauma_id,
                )

            if outcome == "MISSION_CLEAR":
                await self.memory.box.write_victory_report(
                    namespace=namespace,
                    run_id=run_id,
                    scenario_id=req.scenario_id,
                    timeline=1,
                    steps=[s.script_name for s in steps],
                    deaths_avoided=deaths_avoided,
                )
                mission_status = (
                    MissionStatus.FIRST_TRY_CLEAR
                    if deaths_avoided == 0
                    else MissionStatus.CLEARED
                )
                closed_pointer = ResumePointer(
                    run_id=run_id,
                    namespace=namespace,
                    scenario_id=req.scenario_id,
                    slot_id=slot.slot_id,
                    next_timeline=1,
                    phase=RunPhase.CLOSED,
                    expires_at=self._now().isoformat(),
                    prev_service_boot_id=self.runtime.service_boot_id,
                    last_step=steps[-1].script_name if steps else None,
                    steps_summary=self._steps_summary(steps),
                )
                await self.memory.save_resume_pointer(closed_pointer)
                self.lock_manager.release(run_id)
                return 200, MissionStartResponse(
                    run_id=run_id,
                    namespace=namespace,
                    scenario_id=req.scenario_id,
                    mission_status=mission_status,
                    timeline=1,
                    prev_service_boot_id=self.runtime.service_boot_id,
                    target_slot=slot.slot_id,
                    next_timeline=None,
                    decided_by=decided_by,
                    planner_mode=req.planner_mode,
                    planner_source=planner_source,
                    deaths_avoided=deaths_avoided,
                    semantic_blocks=semantic_blocks,
                    steps=steps,
                    t1_summary=None,
                    dead_self_letter="",
                    jev=jev,
                    forensic_diff=forensic_diff,
                    trauma_id=None,
                )

            # Aborted max retries
            self.lock_manager.release(run_id)
            return 200, MissionStartResponse(
                run_id=run_id,
                namespace=namespace,
                scenario_id=req.scenario_id,
                mission_status=MissionStatus.ABORTED_MAX_RETRIES,
                timeline=1,
                prev_service_boot_id=self.runtime.service_boot_id,
                target_slot=slot.slot_id,
                next_timeline=None,
                decided_by=decided_by,
                planner_mode=req.planner_mode,
                planner_source=planner_source,
                deaths_avoided=deaths_avoided,
                semantic_blocks=semantic_blocks,
                steps=steps,
                jev=jev,
                forensic_diff=forensic_diff,
            )
        except Exception:
            self.lock_manager.release(run_id)
            raise

    async def continue_run(
        self,
        run_id: str,
    ) -> tuple[int, dict[str, Any] | ContinueRunResponse]:
        pointer = await self.memory.load_active_resume_pointer()
        if pointer is None or pointer.run_id != run_id:
            return 404, {"error": "RUN_NOT_FOUND", "run_id": run_id}

        if self._is_pointer_expired(pointer) or pointer.phase == RunPhase.ABANDONED:
            if pointer.phase != RunPhase.ABANDONED:
                pointer.phase = RunPhase.ABANDONED
                await self.memory.save_resume_pointer(pointer)
            self.lock_manager.release(run_id)
            return 410, {
                "error": "RUN_EXPIRED",
                "phase": RunPhase.ABANDONED.value,
                "run_id": run_id,
            }

        if pointer.phase not in (
            RunPhase.PENDING_RESUME,
            RunPhase.REWINDING,
            RunPhase.RESUMING,
        ):
            return 409, {
                "error": "RUN_NOT_RESUMABLE",
                "phase": pointer.phase.value,
                "run_id": run_id,
            }

        if run_id in self._resuming_runs:
            return 409, {
                "error": "ALREADY_RESUMING",
                "phase": RunPhase.RESUMING.value,
                "run_id": run_id,
            }

        self._resuming_runs.add(run_id)
        try:
            scenario = get_scenario(pointer.scenario_id)
            sentinel_cleared = not self.runtime.has_sentinel()
            after_restore_manifest = scenario.capture_manifest(self.paths)
            manifest_restored = bool(
                pointer.baseline_manifest is not None
                and scenario.manifests_identical(pointer.baseline_manifest, after_restore_manifest)
            )
            checkpoint_verified = self.runtime.verify_checkpoint_exists(pointer.slot_id)
            service_boot_changed = self.runtime.service_boot_id != pointer.prev_service_boot_id

            rollback_proofs = RollbackProofs(
                sentinel_cleared=sentinel_cleared,
                manifest_restored=manifest_restored,
                checkpoint_verified=checkpoint_verified,
                service_boot_changed=service_boot_changed,
                details={
                    "slot_id": pointer.slot_id,
                    "prev_service_boot_id": pointer.prev_service_boot_id,
                    "current_service_boot_id": self.runtime.service_boot_id,
                    "db_row_count_restored": after_restore_manifest.db_row_count,
                },
            )

            # Ensure lock reflects RESUMING phase
            self.lock_manager.acquire(
                run_id=run_id,
                namespace=pointer.namespace,
                scenario_id=pointer.scenario_id,
                phase=RunPhase.RESUMING,
                active_pointer=pointer,
            )
            pointer.phase = RunPhase.RESUMING
            await self.memory.save_resume_pointer(pointer)

            raw_mode = (
                pointer.steps_summary[-1].get("planner_mode")
                if pointer.steps_summary
                else PlannerMode.COST_GREEDY.value
            )
            try:
                planner_mode = PlannerMode(str(raw_mode))
            except ValueError:
                planner_mode = PlannerMode.COST_GREEDY

            timeline = pointer.next_timeline
            slot = CheckpointSlot(
                slot_id=pointer.slot_id,
                label="SLOT 1",
                created_at=pointer.baseline_manifest.captured_at if pointer.baseline_manifest else self._now().isoformat(),
                scenario_id=pointer.scenario_id,
                clean_golden=True,
                reused=True,
            )

            loop_res = await self._run_timeline_loop(
                run_id=run_id,
                namespace=pointer.namespace,
                scenario_id=pointer.scenario_id,
                timeline=timeline,
                slot=slot,
                baseline_manifest=pointer.baseline_manifest or after_restore_manifest,
                planner_mode=planner_mode,
                prior_t1_summary=pointer.t1_summary,
                prior_dead_self_letter=pointer.dead_self_letter,
            )

            outcome = loop_res["outcome"]
            semantic_blocks: list[SemanticBlockRecord] = loop_res["semantic_blocks"]
            steps: list[StepExecutionRecord] = loop_res["steps"]
            planner_source: PlannerSource = loop_res["planner_source"]
            decided_by: DecidedBy = loop_res["decided_by"]

            if outcome == "MISSION_CLEAR":
                promoted_status: LessonStatus | None = None
                if pointer.trauma_id:
                    promoted_rec = await self.memory.promote_to_verified_ban(
                        namespace=pointer.namespace,
                        trauma_id=pointer.trauma_id,
                        scenario_id=pointer.scenario_id,
                    )
                    promoted_status = (
                        promoted_rec.lesson_status
                        if promoted_rec is not None
                        else LessonStatus.VERIFIED_BAN
                    )

                await self.memory.box.write_victory_report(
                    namespace=pointer.namespace,
                    run_id=run_id,
                    scenario_id=pointer.scenario_id,
                    timeline=timeline,
                    steps=[s.script_name for s in steps],
                    deaths_avoided=0,
                )

                pointer.phase = RunPhase.CLOSED
                pointer.last_step = steps[-1].script_name if steps else pointer.last_step
                pointer.steps_summary = pointer.steps_summary + self._steps_summary(steps)
                await self.memory.save_resume_pointer(pointer)
                self.lock_manager.release(run_id)

                return 200, ContinueRunResponse(
                    run_id=run_id,
                    namespace=pointer.namespace,
                    scenario_id=pointer.scenario_id,
                    mission_status=MissionStatus.CLEARED,
                    timeline=timeline,
                    prev_service_boot_id=pointer.prev_service_boot_id,
                    target_slot=pointer.slot_id,
                    next_timeline=None,
                    decided_by=decided_by,
                    planner_mode=planner_mode,
                    planner_source=planner_source,
                    t1_summary=pointer.t1_summary,
                    dead_self_letter=pointer.dead_self_letter,
                    rollback_proofs=rollback_proofs,
                    semantic_blocks=semantic_blocks,
                    steps=steps,
                    trauma_promoted=promoted_status,
                    trauma_id=pointer.trauma_id,
                )

            if outcome == "SOFT_LOCK" and timeline < MAX_TIMELINES:
                new_trauma: TraumaRecord = loop_res["trauma"]
                new_letter: str = loop_res["dead_self_letter"]
                prev_boot_id = self.runtime.service_boot_id
                next_tl = timeline + 1
                next_pointer = ResumePointer(
                    run_id=run_id,
                    namespace=pointer.namespace,
                    scenario_id=pointer.scenario_id,
                    slot_id=pointer.slot_id,
                    next_timeline=next_tl,
                    trauma_id=new_trauma.trauma_id,
                    banned_action=new_trauma.banned_action,
                    phase=RunPhase.PENDING_RESUME,
                    expires_at=(self._now() + timedelta(seconds=POINTER_TTL_SECONDS)).isoformat(),
                    prev_service_boot_id=prev_boot_id,
                    last_step=steps[-1].script_name if steps else pointer.last_step,
                    steps_summary=pointer.steps_summary + self._steps_summary(steps),
                    t1_summary=pointer.t1_summary or loop_res["t1_summary"],
                    dead_self_letter=new_letter,
                    baseline_manifest=pointer.baseline_manifest or after_restore_manifest,
                )
                await self.memory.save_resume_pointer(next_pointer)
                self.lock_manager.update_phase(run_id, RunPhase.PENDING_RESUME, extend_ttl=True)
                self.runtime.trigger_restore(pointer.slot_id)

                return 202, ContinueRunResponse(
                    run_id=run_id,
                    namespace=pointer.namespace,
                    scenario_id=pointer.scenario_id,
                    mission_status=MissionStatus.REWINDING,
                    timeline=timeline,
                    prev_service_boot_id=prev_boot_id,
                    target_slot=pointer.slot_id,
                    next_timeline=next_tl,
                    decided_by=decided_by,
                    planner_mode=planner_mode,
                    planner_source=planner_source,
                    t1_summary=next_pointer.t1_summary,
                    dead_self_letter=new_letter,
                    rollback_proofs=rollback_proofs,
                    semantic_blocks=semantic_blocks,
                    steps=steps,
                    trauma_promoted=None,
                    trauma_id=new_trauma.trauma_id,
                )

            # Hard cap MAX_TIMELINES reached or no remaining steps
            pointer.phase = RunPhase.CLOSED
            pointer.last_step = steps[-1].script_name if steps else pointer.last_step
            pointer.steps_summary = pointer.steps_summary + self._steps_summary(steps)
            await self.memory.save_resume_pointer(pointer)
            self.lock_manager.release(run_id)

            return 200, ContinueRunResponse(
                run_id=run_id,
                namespace=pointer.namespace,
                scenario_id=pointer.scenario_id,
                mission_status=MissionStatus.ABORTED_MAX_RETRIES,
                timeline=timeline,
                prev_service_boot_id=pointer.prev_service_boot_id,
                target_slot=pointer.slot_id,
                next_timeline=None,
                decided_by=decided_by,
                planner_mode=planner_mode,
                planner_source=planner_source,
                t1_summary=pointer.t1_summary,
                dead_self_letter=pointer.dead_self_letter,
                rollback_proofs=rollback_proofs,
                semantic_blocks=semantic_blocks,
                steps=steps,
                trauma_promoted=None,
                trauma_id=pointer.trauma_id,
            )
        finally:
            self._resuming_runs.discard(run_id)

    async def get_health(self) -> HealthResponse:
        pointer = await self._load_and_reconcile_pointer()
        lock_status = self.lock_manager.check_active_lock(active_pointer=pointer)
        driver = "local" if self.paths.runtime_mode == "local" else STORAGE_DRIVER
        return HealthResponse(
            ok=True,
            service_boot_id=self.runtime.service_boot_id,
            runtime_mode=self.paths.runtime_mode,
            storage_driver=driver,
            rss_mb=self.runtime.get_rss_mb(),
            lease_state=self.task_lease_manager.lease_state,
            has_active_lock=lock_status.locked,
        )

    async def get_active_run(self) -> ActiveRunResponse:
        pointer = await self._load_and_reconcile_pointer()
        if pointer is not None and pointer.phase in ACTIVE_LOCK_PHASES:
            return ActiveRunResponse(
                has_active_run=True,
                run_id=pointer.run_id,
                namespace=pointer.namespace,
                scenario_id=pointer.scenario_id,
                phase=pointer.phase,
                timeline=pointer.next_timeline,
                last_step=pointer.last_step,
                steps_summary=pointer.steps_summary,
                target_slot=pointer.slot_id,
                prev_service_boot_id=pointer.prev_service_boot_id,
                expires_at=pointer.expires_at,
                t1_summary=pointer.t1_summary,
                dead_self_letter=pointer.dead_self_letter,
            )

        lease_meta = self.lock_manager.get_lease_metadata()
        if lease_meta:
            raw_phase = lease_meta.get("phase")
            try:
                phase = RunPhase(raw_phase) if raw_phase else RunPhase.RUNNING
            except ValueError:
                phase = RunPhase.RUNNING
            return ActiveRunResponse(
                has_active_run=True,
                run_id=str(lease_meta.get("run_id") or ""),
                namespace=str(lease_meta.get("namespace") or ""),
                scenario_id=str(lease_meta.get("scenario_id") or ""),
                phase=phase,
                timeline=1,
                expires_at=str(lease_meta.get("expires_at") or ""),
            )

        if pointer is not None and pointer.phase == RunPhase.ABANDONED:
            return ActiveRunResponse(
                has_active_run=False,
                run_id=pointer.run_id,
                namespace=pointer.namespace,
                scenario_id=pointer.scenario_id,
                phase=RunPhase.ABANDONED,
                timeline=pointer.next_timeline,
                expires_at=pointer.expires_at,
            )

        return ActiveRunResponse(has_active_run=False)

    async def get_telemetry(self, namespace: str | None = None) -> TelemetryResponse:
        if namespace is not None and namespace != "":
            ns = validate_namespace(namespace)
        else:
            ns = generate_namespace()

        pointer = await self._load_and_reconcile_pointer()
        lock_status = self.lock_manager.get_status(active_pointer=pointer)

        # Collect trauma records across all scenarios for this namespace
        all_traumas: list[TraumaRecord] = []
        human_override_active = False
        human_note_detected = False
        for scen in list_scenarios():
            source_map = {
                c.name: scen.read_candidate_source(self.paths, c.name)
                for c in scen.candidates
            }
            recall = await self.memory.recall_and_guard(
                namespace=ns,
                scenario_id=scen.scenario_id,
                candidates_source_map=source_map,
                invalidate_box_cache=False,
            )
            all_traumas.extend(recall.all_traumas)
            human_override_active = human_override_active or recall.human_override_active
            human_note_detected = human_note_detected or recall.human_note_detected

        # Deduplicate traumas by trauma_id
        dedup_traumas = list({t.trauma_id: t for t in all_traumas}.values())

        # Inspect S1 workspace snapshot for hero telemetry
        s1 = get_scenario(SCENARIO_SQLITE_MINEFIELD)
        if not s1.workspace_path(self.paths).exists():
            s1.reset_workspace_from_golden(self.paths)
        manifest = s1.capture_manifest(self.paths)
        cache_file = s1.workspace_path(self.paths) / ".agent_cache" / "migration_state.json"
        cache_ok = True
        if cache_file.exists():
            try:
                cdata = json.loads(cache_file.read_text(encoding="utf-8"))
                cache_ok = cdata.get("status") != "migrated_v2_dirty"
            except Exception:
                cache_ok = False

        workspace_snapshot = WorkspaceSnapshot(
            sentinel_present=self.runtime.has_sentinel(),
            ledger_rows=manifest.db_row_count or 0,
            sha256=manifest.file_hashes.get("ledger.db", ""),
            cache_ok=cache_ok,
            symlink_target=manifest.symlinks.get("active_schema.sql", ""),
        )

        last_t1_summary: T1Summary | None = None
        last_dead_self_letter: str | None = None
        if pointer is not None and pointer.namespace == ns:
            last_t1_summary = pointer.t1_summary
            last_dead_self_letter = pointer.dead_self_letter or None
        elif dedup_traumas:
            latest_trm = sorted(dedup_traumas, key=lambda t: t.valid_from)[-1]
            last_dead_self_letter = latest_trm.dead_self_letter or None

        connectors_list = await self.gateway.discover_connectors()
        connectors_info = {
            "jev": {
                "mode": self.paths.runtime_mode,
                "model": self.jev_client.model,
                "status": "LOCAL_SEMANTIC_STUB" if self.paths.runtime_mode == "local" else "LIVE_GATEWAY",
            },
            "pinecone": {
                "index_name": PINECONE_INDEX_NAME,
                "last_error": self.memory.pinecone.last_error,
                "last_status_code": self.memory.pinecone.last_status_code,
                "documents_api": self.memory.pinecone._use_documents_api,
            },
            "box": {
                "list_cache_ttl_s": 10,
                "list_api_calls": self.memory.box.list_api_calls,
                "list_cache_hits": self.memory.box.list_cache_hits,
                "last_error": self.memory.box.last_error,
            },
            "planner": {
                "active": (
                    "OLLAMA_OR_OPENROUTER"
                    if self.paths.runtime_mode == "live"
                    else "COST_GREEDY_HEURISTIC"
                ),
                "fallback_chain": [
                    "OLLAMA_LIVE",
                    "OPENROUTER_LIVE",
                    "JEV_CHOICE",
                    "DETERMINISTIC_SAFE_FILTER",
                ],
            },
            "discovered": connectors_list,
        }

        slots = [s.model_dump(mode="json") for s in self.runtime.list_checkpoints()]

        return TelemetryResponse(
            service_boot_id=self.runtime.service_boot_id,
            namespace=ns,
            vector_mode=VectorMode.LOCAL_TRIGRAM_64,
            connectors=connectors_info,
            slots=slots,
            workspace_snapshot=workspace_snapshot,
            trauma_records=dedup_traumas,
            last_t1_summary=last_t1_summary,
            last_dead_self_letter=last_dead_self_letter,
            human_override_active=human_override_active,
            human_note_detected=human_note_detected,
            lock=lock_status,
        )

    async def reset_workspace_api(
        self,
        scenario_id: str = "ALL",
    ) -> tuple[int, dict[str, Any] | WorkspaceResetResponse]:
        if scenario_id != "ALL" and scenario_id not in SCENARIO_IDS:
            return 400, {
                "error": "INVALID_SCENARIO",
                "allowed": ["ALL", *SCENARIO_IDS],
            }

        pointer = await self._load_and_reconcile_pointer()
        lock_status = self.lock_manager.check_active_lock(active_pointer=pointer)
        if lock_status.locked:
            return 409, {
                "error": "MISSION_IN_PROGRESS",
                "code": "MISSION_LOCKED",
                "active_run_id": lock_status.owner_run_id,
                "phase": lock_status.phase.value if lock_status.phase else None,
                "lock_expires_at": lock_status.expires_at,
            }

        restored, elapsed_ms = reset_workspace(self.paths, scenario_id)
        return 200, WorkspaceResetResponse(
            reset=True,
            elapsed_ms=elapsed_ms,
            scenarios_restored=restored,
            sentinel_present=self.runtime.has_sentinel(),
        )

    async def new_namespace(self) -> NewNamespaceResponse:
        return NewNamespaceResponse(
            namespace=generate_namespace(),
            recalled_bans_count=0,
        )

    async def get_box_ledger(self, namespace: str) -> BoxLedgerResponse:
        ns = validate_namespace(namespace)
        items: list[BoxLedgerFileItem] = await self.memory.box.list_namespace_ledger(
            ns, use_cache=True
        )
        overrides, human_note_detected = self.memory.box.parse_human_overrides(items, ns)
        source = "LOCAL_EXTERNAL" if self.paths.runtime_mode == "local" else "BOX_GATEWAY"
        return BoxLedgerResponse(
            namespace=ns,
            source=source,
            files=items,
            active_human_overrides=overrides,
            human_note_detected=human_note_detected,
        )

    async def apply_human_override(self, req: HumanOverrideRequest) -> HumanOverrideResponse:
        return await self.memory.apply_human_override(req)

    async def get_zero_secret(self) -> ZeroSecretResponse:
        await self.gateway.discover_connectors()
        return await asyncio.to_thread(self.gateway.scan_zero_secrets, self.paths)

    async def run_probe_403(self, req: Probe403Request) -> Probe403Response:
        box_file_id: str | None = None
        if req.target == "box_delete_trauma":
            try:
                all_files = await self.memory.box.list_all_files(use_cache=True)
                trauma_files = [
                    f for f in all_files if f.filename.startswith("savescum_trauma_")
                ]
                if trauma_files:
                    trauma_files.sort(key=lambda f: f.modified_at, reverse=True)
                    box_file_id = trauma_files[0].file_id
            except Exception:
                box_file_id = None
        return await self.gateway.probe_403(target=req.target, box_file_id=box_file_id)
