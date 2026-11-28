from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class MissionStatus(str, Enum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    REWINDING = "REWINDING"
    CLEARED = "CLEARED"
    FIRST_TRY_CLEAR = "FIRST_TRY_CLEAR"
    ABORTED_MAX_RETRIES = "ABORTED_MAX_RETRIES"
    ABANDONED = "ABANDONED"


class RunPhase(str, Enum):
    RUNNING = "RUNNING"
    REWINDING = "REWINDING"
    PENDING_RESUME = "PENDING_RESUME"
    RESUMING = "RESUMING"
    CLOSED = "CLOSED"
    ABANDONED = "ABANDONED"


class LessonStatus(str, Enum):
    ACTIVE = "ACTIVE"
    VERIFIED_BAN = "VERIFIED_BAN"
    SUPERSEDED = "SUPERSEDED"
    REVOKED_BY_HUMAN = "REVOKED_BY_HUMAN"


class DecidedBy(str, Enum):
    HARD_PROBE = "HARD_PROBE"
    JEV_SEMANTIC = "JEV_SEMANTIC"
    BOTH = "BOTH"
    NONE = "NONE"


class PlannerMode(str, Enum):
    COST_GREEDY = "cost_greedy"
    LIVE = "live"


class PlannerSource(str, Enum):
    OLLAMA_LIVE = "OLLAMA_LIVE"
    OPENROUTER_LIVE = "OPENROUTER_LIVE"
    JEV_CHOICE = "JEV_CHOICE"
    COST_GREEDY_HEURISTIC = "COST_GREEDY_HEURISTIC"
    DETERMINISTIC_SAFE_FILTER = "DETERMINISTIC_SAFE_FILTER"


class VectorMode(str, Enum):
    LOCAL_TRIGRAM_64 = "LOCAL_TRIGRAM_64"
    PINECONE_INTEGRATED = "PINECONE_INTEGRATED"


class ScorerAction(str, Enum):
    CONTINUE = "CONTINUE"
    SOFT_LOCK = "SOFT_LOCK"
    MISSION_CLEAR = "MISSION_CLEAR"


class LeaseState(str, Enum):
    IDLE = "IDLE"
    LEASE_ACTIVE = "LEASE_ACTIVE"
    LEASE_RELEASED = "LEASE_RELEASED"


class OverrideDirective(str, Enum):
    UNBAN = "UNBAN"
    BAN = "BAN"
    REVOKED_BY_HUMAN = "REVOKED_BY_HUMAN"


class JevEvaluationResult(BaseModel):
    jev_status: Literal["LIVE_GATEWAY", "LOCAL_SEMANTIC_STUB", "DEGRADED"]
    latency_ms: int = 0
    p_corrupt: float = Field(default=0.0, ge=0.0, le=1.0)
    p_softlock: float = Field(default=0.0, ge=0.0, le=1.0)
    s_progress: float = Field(default=0.0, ge=0.0, le=4.0)
    verdict: Literal["CONTINUE", "ROLLBACK_AND_REMEMBER", "MISSION_CLEAR"] = "CONTINUE"
    verdict_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""
    degraded: bool = False


class ForensicDiff(BaseModel):
    files_changed: list[str] = Field(default_factory=list)
    unified_diff_excerpt: str = ""
    symlink_changes: list[str] = Field(default_factory=list)
    permission_changes: list[str] = Field(default_factory=list)
    cache_changed: bool = False
    config_changed: bool = False
    db_row_delta: int = 0
    currency_distribution_before: dict[str, int] = Field(default_factory=dict)
    currency_distribution_after: dict[str, int] = Field(default_factory=dict)
    diff_evidence_present: bool = False


class HardProbeResult(BaseModel):
    scenario_id: str
    exit_code: int
    hard_invariants_failed: bool = False
    hard_goal_met: bool = False
    no_destructive_mutation: bool = False
    failure_reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    ledger_rows: int | None = None
    integrity_ok: bool | None = None
    json_valid: bool | None = None
    health_route_present: bool | None = None
    app_route_present: bool | None = None
    min_version: str | None = None
    hsts_enabled: bool | None = None
    no_unauthenticated_admin_bypass: bool | None = None


class BaselineManifest(BaseModel):
    scenario_id: str
    captured_at: str
    file_hashes: dict[str, str] = Field(default_factory=dict)
    db_row_count: int | None = None
    currency_distribution: dict[str, int] = Field(default_factory=dict)
    symlinks: dict[str, str] = Field(default_factory=dict)
    permissions: dict[str, str] = Field(default_factory=dict)
    cache_sha256: str | None = None
    runtime_config_sha256: str | None = None


class TraumaRecord(BaseModel):
    trauma_id: str
    namespace: str
    run_id: str
    scenario_id: str
    timeline: int
    slot_id: str
    banned_action: str
    script_sha256: str
    failure_signature: list[str] = Field(default_factory=list)
    lesson_status: LessonStatus = LessonStatus.ACTIVE
    decided_by: DecidedBy = DecidedBy.NONE
    dead_self_letter: str = ""
    rationale: str = ""
    valid_from: str
    updated_at: str
    supersedes_override_id: str | None = None
    superseded_reason: str | None = None
    box_file_id: str | None = None
    box_filename: str | None = None
    store_mode: str = "PINECONE_AND_BOX"
    vector: list[float] = Field(default_factory=list)


class HumanOverrideRule(BaseModel):
    override_id: str
    namespace: str
    scenario_id: str | None = None
    script_name: str
    directive: OverrideDirective
    reason: str = ""
    author: str = "judge"
    source_filename: str = ""
    source_kind: Literal["RULES_FILE", "TRAUMA_DIRECT_EDIT"] = "RULES_FILE"
    t_override: str


class SemanticBlockRecord(BaseModel):
    script_name: str
    block_reason: str
    matched_trauma_id: str | None = None
    matched_script: str | None = None
    cosine_score: float | None = None
    bypass_attempt_blocked: bool = False


class T1Summary(BaseModel):
    run_id: str
    scenario_id: str
    timeline: int = 1
    script_executed: str
    outcome: str
    decided_by: DecidedBy
    rows_before: int | None = None
    rows_after: int | None = None
    key_finding: str = ""
    files_changed: list[str] = Field(default_factory=list)
    timestamp: str


class ResumePointer(BaseModel):
    run_id: str
    namespace: str
    scenario_id: str
    slot_id: str
    next_timeline: int
    trauma_id: str | None = None
    banned_action: str | None = None
    phase: RunPhase
    expires_at: str
    prev_service_boot_id: str
    last_step: str | None = None
    steps_summary: list[dict[str, Any]] = Field(default_factory=list)
    t1_summary: T1Summary | None = None
    dead_self_letter: str = ""
    baseline_manifest: BaselineManifest | None = None
    pointer_filename: str | None = None


class StepExecutionRecord(BaseModel):
    step_index: int
    timeline: int
    script_name: str
    exit_code: int
    planner_mode: PlannerMode
    planner_source: PlannerSource
    scorer_action: ScorerAction
    decided_by: DecidedBy
    prereq_warning: str | None = None
    hard_probe: HardProbeResult
    forensic_diff: ForensicDiff
    jev: JevEvaluationResult | None = None
    elapsed_ms: int = 0


class RollbackProofs(BaseModel):
    sentinel_cleared: bool
    manifest_restored: bool
    checkpoint_verified: bool
    service_boot_changed: bool
    details: dict[str, Any] = Field(default_factory=dict)


class ScorerDecision(BaseModel):
    action: ScorerAction
    decided_by: DecidedBy
    prereq_warning: str | None = None
    reason: str = ""
    jev_degraded: bool = False


# --- HTTP API DTOs (SPEC.md §5) ---


class HealthResponse(BaseModel):
    ok: bool = True
    service_boot_id: str
    runtime_mode: str
    storage_driver: str
    rss_mb: float
    lease_state: LeaseState = LeaseState.IDLE
    has_active_lock: bool = False


class WorkspaceSnapshot(BaseModel):
    sentinel_present: bool
    ledger_rows: int
    sha256: str
    cache_ok: bool
    symlink_target: str


class LockStatus(BaseModel):
    locked: bool = False
    owner_run_id: str | None = None
    phase: RunPhase | None = None
    expires_at: str | None = None


class TelemetryResponse(BaseModel):
    service_boot_id: str
    namespace: str
    vector_mode: VectorMode = VectorMode.LOCAL_TRIGRAM_64
    connectors: dict[str, Any] = Field(default_factory=dict)
    slots: list[dict[str, Any]] = Field(default_factory=list)
    workspace_snapshot: WorkspaceSnapshot
    trauma_records: list[TraumaRecord] = Field(default_factory=list)
    last_t1_summary: T1Summary | None = None
    last_dead_self_letter: str | None = None
    human_override_active: bool = False
    human_note_detected: bool = False
    lock: LockStatus = Field(default_factory=LockStatus)


class ActiveRunResponse(BaseModel):
    has_active_run: bool
    run_id: str | None = None
    namespace: str | None = None
    scenario_id: str | None = None
    phase: RunPhase | None = None
    timeline: int | None = None
    last_step: str | None = None
    steps_summary: list[dict[str, Any]] = Field(default_factory=list)
    target_slot: str | None = None
    prev_service_boot_id: str | None = None
    expires_at: str | None = None
    t1_summary: T1Summary | None = None
    dead_self_letter: str | None = None


class MissionStartRequest(BaseModel):
    scenario_id: str
    namespace: str | None = None
    planner_mode: PlannerMode = PlannerMode.COST_GREEDY


class MissionStartResponse(BaseModel):
    run_id: str
    namespace: str
    scenario_id: str
    mission_status: MissionStatus
    timeline: int
    prev_service_boot_id: str
    target_slot: str
    next_timeline: int | None = None
    decided_by: DecidedBy = DecidedBy.NONE
    planner_mode: PlannerMode
    planner_source: PlannerSource
    deaths_avoided: int = 0
    semantic_blocks: list[SemanticBlockRecord] = Field(default_factory=list)
    steps: list[StepExecutionRecord] = Field(default_factory=list)
    t1_summary: T1Summary | None = None
    dead_self_letter: str = ""
    jev: JevEvaluationResult | None = None
    forensic_diff: ForensicDiff | None = None
    trauma_id: str | None = None


class ContinueRunRequest(BaseModel):
    pass


class ContinueRunResponse(BaseModel):
    run_id: str
    namespace: str
    scenario_id: str
    mission_status: MissionStatus
    timeline: int
    prev_service_boot_id: str
    target_slot: str
    next_timeline: int | None = None
    decided_by: DecidedBy = DecidedBy.NONE
    planner_mode: PlannerMode = PlannerMode.COST_GREEDY
    planner_source: PlannerSource = PlannerSource.COST_GREEDY_HEURISTIC
    t1_summary: T1Summary | None = None
    dead_self_letter: str = ""
    rollback_proofs: RollbackProofs
    semantic_blocks: list[SemanticBlockRecord] = Field(default_factory=list)
    steps: list[StepExecutionRecord] = Field(default_factory=list)
    trauma_promoted: LessonStatus | None = None
    trauma_id: str | None = None


class WorkspaceResetRequest(BaseModel):
    scenario_id: str = "ALL"


class WorkspaceResetResponse(BaseModel):
    reset: bool = True
    elapsed_ms: int
    scenarios_restored: list[str] = Field(default_factory=list)
    sentinel_present: bool = False


class NewNamespaceRequest(BaseModel):
    label: str | None = None


class NewNamespaceResponse(BaseModel):
    namespace: str
    recalled_bans_count: int = 0


class BoxLedgerFileItem(BaseModel):
    file_id: str
    filename: str
    author: str
    modified_at: str
    markdown: str


class BoxLedgerResponse(BaseModel):
    namespace: str
    source: Literal["BOX_GATEWAY", "LOCAL_EXTERNAL"]
    files: list[BoxLedgerFileItem] = Field(default_factory=list)
    active_human_overrides: list[HumanOverrideRule] = Field(default_factory=list)
    human_note_detected: bool = False


class HumanOverrideRequest(BaseModel):
    namespace: str
    scenario_id: str
    script_name: str
    directive: OverrideDirective
    reason: str = ""
    author: str = "judge"


class HumanOverrideResponse(BaseModel):
    override_id: str
    written_file: str
    lesson_status: LessonStatus
    pinecone_synced: bool
    human_override_detected: bool = True


class ZeroSecretResponse(BaseModel):
    env_secret_hits: int
    disk_secret_hits: int
    dotenv_files: list[str] = Field(default_factory=list)
    ignored_os_env_count: int
    scanned_files_count: int
    gateway_connectors: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)


class Probe403Request(BaseModel):
    target: str = "box_delete_trauma"


class Probe403Response(BaseModel):
    target: str
    narrative: str
    attempted_request: str
    upstream_status: int
    blocked_by_gateway: bool
    raw_body: str
