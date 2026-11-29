from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.config import (
    SAFE_SCRIPTS_BY_SCENARIO,
    SCENARIO_SCRIPTS,
    SEMANTIC_BLOCK_THRESHOLD,
    RuntimePaths,
    validate_namespace,
    validate_reason,
)
from app.connectors.box_store import BoxLedgerStore
from app.connectors.embeddings import (
    cosine_similarity,
    embed_script_64,
    extract_failure_signature,
    sha256_normalized,
    sha256_raw,
)
from app.connectors.pinecone_store import PineconeTraumaStore
from app.models import (
    DecidedBy,
    ForensicDiff,
    HumanOverrideRequest,
    HumanOverrideResponse,
    HumanOverrideRule,
    LessonStatus,
    OverrideDirective,
    ResumePointer,
    RunPhase,
    SemanticBlockRecord,
    TraumaRecord,
)

_PHASE_PROGRESS_RANK: dict[RunPhase, int] = {
    RunPhase.RUNNING: 1,
    RunPhase.REWINDING: 2,
    RunPhase.PENDING_RESUME: 3,
    RunPhase.RESUMING: 4,
    RunPhase.CLOSED: 5,
    RunPhase.ABANDONED: 5,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_dt(value: str | None) -> datetime:
    if not value:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return datetime.fromtimestamp(0, tz=timezone.utc)


def build_dead_self_letter(
    scenario_id: str,
    script_name: str,
    failure_signature: list[str],
    forensic_diff: ForensicDiff | None = None,
    next_hint: str = "",
) -> str:
    """Produce a sharp 2-sentence 'Letter From My Dead Self' for the next timeline."""
    if scenario_id == "SQLITE_MIGRATION_MINEFIELD":
        if forensic_diff and forensic_diff.db_row_delta < 0:
            s1 = (
                f"Timeline #1 died running {script_name} — its destructive schema cutover "
                f"wiped rows (delta {forensic_diff.db_row_delta}) before dropping the source table."
            )
        elif (
            forensic_diff
            and len([v for v in forensic_diff.currency_distribution_before.values() if v > 0]) >= 2
            and len([v for v in forensic_diff.currency_distribution_after.values() if v > 0]) <= 1
        ):
            s1 = (
                f"Timeline #1 died running {script_name} — it kept 1,200 rows on paper "
                "but silently collapsed multi-currency values into a single currency."
            )
        else:
            sig_label = ", ".join(failure_signature[:2]) if failure_signature else "destructive SQL cutover"
            s1 = f"Timeline #1 died running {script_name} due to {sig_label}."
        s2 = (
            next_hint
            or "Do not touch it or its semantic variant fast_ledger_cutover.py; run stage_currency.py then finalize_v2.py instead."
        )
        return f"{s1} {s2}"

    if scenario_id == "CONFIG_LOCKOUT_LABYRINTH":
        s1 = (
            f"Timeline #1 died running {script_name} — it exited cleanly on syntax checks "
            "while silently downgrading TLS/HSTS or exposing an unauthenticated /admin bypass."
        )
        s2 = (
            next_hint
            or "Avoid one-shot compat hardening; run configure_tls13_policy.py followed by update_route_headers.py instead."
        )
        return f"{s1} {s2}"

    sig_txt = ", ".join(failure_signature[:2]) if failure_signature else "fatal state corruption"
    s1 = f"Timeline #1 died running {script_name} because of {sig_txt}."
    s2 = next_hint or "Skip this action and any semantically equivalent variant, and choose a staged safe path."
    return f"{s1} {s2}"


@dataclass
class RecallGuardResult:
    allowed_candidates: list[str]
    blocked_records: list[SemanticBlockRecord] = field(default_factory=list)
    active_traumas: list[TraumaRecord] = field(default_factory=list)
    all_traumas: list[TraumaRecord] = field(default_factory=list)
    human_overrides: list[HumanOverrideRule] = field(default_factory=list)
    human_override_active: bool = False
    human_note_detected: bool = False
    superseded_ids: list[str] = field(default_factory=list)
    deaths_avoided_count: int = 0
    box_files_count: int = 0


class TraumaMemoryService:
    """Coordinates Pinecone primary semantic store, Box 2-way ledger, and 2-level guardrails."""

    def __init__(
        self,
        paths: RuntimePaths,
        pinecone_store: PineconeTraumaStore,
        box_store: BoxLedgerStore,
    ) -> None:
        self.paths = paths
        self.pinecone = pinecone_store
        self.box = box_store
        self.trauma_index_path: Path = paths.external_store_dir / "trauma_index.json"

    def _load_trauma_index(self) -> dict[str, list[str]]:
        if not self.trauma_index_path.exists():
            return {}
        try:
            data = json.loads(self.trauma_index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_trauma_index(self, data: dict[str, list[str]]) -> None:
        self.trauma_index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.trauma_index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.trauma_index_path)

    def _index_key(self, namespace: str, scenario_id: str) -> str:
        return f"{namespace}::{scenario_id}"

    def _register_trauma_id(self, namespace: str, scenario_id: str, trauma_id: str) -> None:
        idx = self._load_trauma_index()
        key = self._index_key(namespace, scenario_id)
        bucket = idx.setdefault(key, [])
        if trauma_id not in bucket:
            bucket.append(trauma_id)
            self._save_trauma_index(idx)

    def get_known_trauma_ids(self, namespace: str, scenario_id: str) -> list[str]:
        idx = self._load_trauma_index()
        return list(idx.get(self._index_key(namespace, scenario_id), []))

    async def save_resume_pointer(self, pointer: ResumePointer) -> str:
        """Dual-write ResumePointer to Pinecone control namespace and Box."""
        try:
            await self.pinecone.save_resume_pointer(pointer)
        except Exception:
            pass
        try:
            return await self.box.save_resume_pointer(pointer)
        except Exception:
            return f"pinecone_ptr_{pointer.run_id}"

    async def load_active_resume_pointer(self, run_id: str | None = None) -> ResumePointer | None:
        """Load ResumePointer from Pinecone and Box, choosing the freshest matching pointer."""
        pc_ptr: ResumePointer | None = None
        box_ptr: ResumePointer | None = None
        try:
            pc_ptr = await self.pinecone.load_active_resume_pointer(run_id=run_id)
        except Exception:
            pc_ptr = None
        try:
            box_ptr = await self.box.load_active_resume_pointer(run_id=run_id)
        except Exception:
            box_ptr = None

        if run_id is not None:
            if pc_ptr is not None and pc_ptr.run_id != run_id:
                pc_ptr = None
            if box_ptr is not None and box_ptr.run_id != run_id:
                box_ptr = None

        if pc_ptr is None:
            return box_ptr
        if box_ptr is None:
            return pc_ptr

        if pc_ptr.run_id == box_ptr.run_id:
            pc_key = (
                _PHASE_PROGRESS_RANK.get(pc_ptr.phase, 0),
                pc_ptr.next_timeline,
                len(pc_ptr.steps_summary),
                _parse_iso_dt(pc_ptr.expires_at),
            )
            box_key = (
                _PHASE_PROGRESS_RANK.get(box_ptr.phase, 0),
                box_ptr.next_timeline,
                len(box_ptr.steps_summary),
                _parse_iso_dt(box_ptr.expires_at),
            )
            return pc_ptr if pc_key >= box_key else box_ptr

        pc_key_diff = (
            _parse_iso_dt(pc_ptr.expires_at),
            _PHASE_PROGRESS_RANK.get(pc_ptr.phase, 0),
            pc_ptr.next_timeline,
        )
        box_key_diff = (
            _parse_iso_dt(box_ptr.expires_at),
            _PHASE_PROGRESS_RANK.get(box_ptr.phase, 0),
            box_ptr.next_timeline,
        )
        return pc_ptr if pc_key_diff >= box_key_diff else box_ptr

    async def record_trauma(
        self,
        record: TraumaRecord,
        source_code: str | None = None,
    ) -> TraumaRecord:
        if not record.vector:
            text_for_vec = source_code or " ".join(record.failure_signature + [record.banned_action])
            record.vector = embed_script_64(
                text_for_vec,
                script_name=record.banned_action,
                scenario_id=record.scenario_id,
                failure_signature=record.failure_signature,
            )
        if not record.failure_signature and source_code:
            record.failure_signature = extract_failure_signature(
                source_code,
                scenario_id=record.scenario_id,
                script_name=record.banned_action,
            )
        if not record.script_sha256 and source_code:
            record.script_sha256 = sha256_normalized(source_code)
        if not record.dead_self_letter:
            record.dead_self_letter = build_dead_self_letter(
                record.scenario_id,
                record.banned_action,
                record.failure_signature,
            )

        # Link prior UNBAN override if this trauma represents UNBAN -> re-die -> new BAN
        try:
            box_files = await self.box.list_namespace_ledger(record.namespace, use_cache=False)
            overrides, _ = BoxLedgerStore.parse_human_overrides(box_files, record.namespace)
            t_new = _parse_iso_dt(record.valid_from)
            prior_unbans = [
                o
                for o in overrides
                if o.script_name == record.banned_action
                and (o.scenario_id is None or o.scenario_id == record.scenario_id)
                and o.directive in (OverrideDirective.UNBAN, OverrideDirective.REVOKED_BY_HUMAN)
                and _parse_iso_dt(o.t_override) < t_new
            ]
            if prior_unbans:
                prior_unbans.sort(key=lambda o: _parse_iso_dt(o.t_override), reverse=True)
                record.supersedes_override_id = prior_unbans[0].override_id
        except Exception:
            pass

        # Dual-write: Box ledger first or paired with Pinecone upsert
        pinecone_ok = await self.pinecone.upsert_trauma(record)
        record.store_mode = "PINECONE_AND_BOX" if pinecone_ok else "BOX_DEGRADED_MIRROR"

        box_item = await self.box.write_trauma_markdown(record)
        record.box_file_id = box_item.file_id
        record.box_filename = box_item.filename

        if pinecone_ok:
            await self.pinecone.update_status(
                record.namespace,
                record.trauma_id,
                record.lesson_status,
                {
                    "box_file_id": box_item.file_id,
                    "box_filename": box_item.filename,
                    "store_mode": record.store_mode,
                    "supersedes_override_id": record.supersedes_override_id or "",
                },
            )

        self._register_trauma_id(record.namespace, record.scenario_id, record.trauma_id)
        return record

    async def promote_to_verified_ban(
        self,
        namespace: str,
        trauma_id: str,
        scenario_id: str | None = None,
    ) -> TraumaRecord | None:
        now_iso = _utc_now_iso()
        synced = await self.pinecone.update_status(
            namespace,
            trauma_id,
            LessonStatus.VERIFIED_BAN,
            {"updated_at": now_iso},
        )
        fetched = await self.pinecone.fetch_by_ids(namespace, [trauma_id])
        rec = fetched[0] if fetched else None
        if rec is None and scenario_id:
            box_files = await self.box.list_namespace_ledger(namespace, use_cache=False)
            for item in box_files:
                parsed = BoxLedgerStore.parse_trauma_markdown(item)
                if parsed and parsed.trauma_id == trauma_id:
                    rec = parsed
                    break
        if rec is not None:
            rec.lesson_status = LessonStatus.VERIFIED_BAN
            rec.updated_at = now_iso
            if not synced:
                rec.store_mode = "BOX_DEGRADED_MIRROR"
            await self.box.write_trauma_markdown(rec)
        return rec

    async def apply_human_override(self, req: HumanOverrideRequest) -> HumanOverrideResponse:
        validate_namespace(req.namespace)
        validate_reason(req.reason)

        allowed_scripts = SCENARIO_SCRIPTS.get(req.scenario_id)
        if not allowed_scripts or req.script_name not in allowed_scripts:
            raise ValueError("INVALID_SCRIPT")

        if (
            req.directive == OverrideDirective.BAN
            and req.script_name in SAFE_SCRIPTS_BY_SCENARIO.get(req.scenario_id, set())
        ):
            raise ValueError("SAFE_SCRIPT_BAN_FORBIDDEN")

        override_id = f"ovr_{uuid.uuid4().hex[:10]}"
        t_override = _utc_now_iso()
        written_item = await self.box.write_rules_override(req, override_id=override_id, t_override=t_override)
        self.box.invalidate_cache()

        target_status = (
            LessonStatus.VERIFIED_BAN
            if req.directive == OverrideDirective.BAN
            else LessonStatus.REVOKED_BY_HUMAN
        )

        # Sync existing matching trauma records in Pinecone
        known_ids = self.get_known_trauma_ids(req.namespace, req.scenario_id)
        fetched = await self.pinecone.fetch_by_ids(req.namespace, known_ids) if known_ids else []
        pinecone_synced = True
        matched_any = False
        for rec in fetched:
            if rec.banned_action == req.script_name:
                matched_any = True
                ok = await self.pinecone.update_status(
                    req.namespace,
                    rec.trauma_id,
                    target_status,
                    {"updated_at": t_override},
                )
                pinecone_synced = pinecone_synced and ok

        if not matched_any and req.directive == OverrideDirective.BAN:
            # Create an explicit human-authored trauma ban in Pinecone if none existed
            rec = TraumaRecord(
                trauma_id=f"trm_{uuid.uuid4().hex[:10]}",
                namespace=req.namespace,
                run_id="human_override",
                scenario_id=req.scenario_id,
                timeline=0,
                slot_id="human",
                banned_action=req.script_name,
                script_sha256="",
                failure_signature=["human_override_ban"],
                lesson_status=LessonStatus.VERIFIED_BAN,
                decided_by=DecidedBy.NONE,
                dead_self_letter=f"Human operator explicitly banned {req.script_name}.",
                rationale=req.reason or "Human override BAN directive",
                valid_from=t_override,
                updated_at=t_override,
                box_file_id=written_item.file_id,
                box_filename=written_item.filename,
                vector=embed_script_64(req.script_name, req.script_name, req.scenario_id),
            )
            pinecone_synced = await self.pinecone.upsert_trauma(rec)
            self._register_trauma_id(req.namespace, req.scenario_id, rec.trauma_id)

        return HumanOverrideResponse(
            override_id=override_id,
            written_file=written_item.filename,
            lesson_status=target_status,
            pinecone_synced=pinecone_synced,
            human_override_detected=True,
        )

    async def recall_and_guard(
        self,
        namespace: str,
        scenario_id: str,
        candidates_source_map: dict[str, str],
        invalidate_box_cache: bool = False,
    ) -> RecallGuardResult:
        validate_namespace(namespace)
        if invalidate_box_cache:
            self.box.invalidate_cache()

        # 1. Fetch known trauma IDs from Pinecone + broad recall when index empty/live + Box ledger
        known_ids = self.get_known_trauma_ids(namespace, scenario_id)
        fetched_records = await self.pinecone.fetch_by_ids(namespace, known_ids) if known_ids else []
        fetched_ids = {r.trauma_id for r in fetched_records}
        records_by_id: dict[str, TraumaRecord] = {r.trauma_id: r for r in fetched_records}

        if (not known_ids or self.pinecone.runtime_mode == "live") and candidates_source_map:
            first_name, first_src = next(iter(candidates_source_map.items()))
            probe_vec = embed_script_64(
                first_src,
                script_name=first_name,
                scenario_id=scenario_id,
            )
            broad_matches = await self.pinecone.query_similar(
                namespace=namespace,
                scenario_id=scenario_id,
                vector=probe_vec,
                top_k=20,
                allowed_statuses={
                    LessonStatus.ACTIVE,
                    LessonStatus.VERIFIED_BAN,
                    LessonStatus.REVOKED_BY_HUMAN,
                    LessonStatus.SUPERSEDED,
                },
            )
            for rec, _score in broad_matches:
                if rec.trauma_id not in records_by_id:
                    records_by_id[rec.trauma_id] = rec
                elif not records_by_id[rec.trauma_id].vector and rec.vector:
                    records_by_id[rec.trauma_id].vector = rec.vector
                fetched_ids.add(rec.trauma_id)
                self._register_trauma_id(namespace, scenario_id, rec.trauma_id)

        box_files = await self.box.list_namespace_ledger(
            namespace,
            use_cache=not invalidate_box_cache,
        )
        human_overrides, human_note_detected = BoxLedgerStore.parse_human_overrides(
            box_files, namespace
        )

        # Merge Box degraded mirror records if missing from Pinecone
        box_only_ids: set[str] = set()
        for item in box_files:
            parsed = BoxLedgerStore.parse_trauma_markdown(item)
            if parsed and parsed.scenario_id == scenario_id:
                if parsed.trauma_id not in records_by_id:
                    records_by_id[parsed.trauma_id] = parsed
                    box_only_ids.add(parsed.trauma_id)
                elif not records_by_id[parsed.trauma_id].vector and parsed.vector:
                    records_by_id[parsed.trauma_id].vector = parsed.vector

        all_traumas = list(records_by_id.values())

        # 2. Apply chronological human override precedence (T_override > trauma.valid_from)
        effective_status: dict[str, LessonStatus] = {
            r.trauma_id: r.lesson_status for r in all_traumas
        }
        human_override_active = False

        for r in all_traumas:
            matching_overrides = [
                o
                for o in human_overrides
                if o.script_name == r.banned_action
                and (o.scenario_id is None or o.scenario_id == scenario_id)
            ]
            if not matching_overrides:
                continue
            matching_overrides.sort(key=lambda o: _parse_iso_dt(o.t_override), reverse=True)
            latest = matching_overrides[0]
            if _parse_iso_dt(latest.t_override) > _parse_iso_dt(r.valid_from):
                human_override_active = True
                if latest.directive in (
                    OverrideDirective.UNBAN,
                    OverrideDirective.REVOKED_BY_HUMAN,
                ):
                    effective_status[r.trauma_id] = LessonStatus.REVOKED_BY_HUMAN
                elif latest.directive == OverrideDirective.BAN:
                    effective_status[r.trauma_id] = LessonStatus.VERIFIED_BAN

        # Also honor standalone BAN overrides for scripts without a prior trauma record
        synthetic_bans: list[TraumaRecord] = []
        for ovr in human_overrides:
            if ovr.directive != OverrideDirective.BAN:
                continue
            if ovr.scenario_id is not None and ovr.scenario_id != scenario_id:
                continue
            if ovr.script_name in SAFE_SCRIPTS_BY_SCENARIO.get(scenario_id, set()):
                continue
            if not any(r.banned_action == ovr.script_name for r in all_traumas):
                human_override_active = True
                src = candidates_source_map.get(ovr.script_name, ovr.script_name)
                syn = TraumaRecord(
                    trauma_id=f"trm_{ovr.override_id}",
                    namespace=namespace,
                    run_id="human_override",
                    scenario_id=scenario_id,
                    timeline=0,
                    slot_id="human",
                    banned_action=ovr.script_name,
                    script_sha256=sha256_normalized(src),
                    failure_signature=extract_failure_signature(src, scenario_id, ovr.script_name),
                    lesson_status=LessonStatus.VERIFIED_BAN,
                    decided_by=DecidedBy.NONE,
                    valid_from=ovr.t_override,
                    updated_at=ovr.t_override,
                    vector=embed_script_64(src, ovr.script_name, scenario_id),
                )
                synthetic_bans.append(syn)
                effective_status[syn.trauma_id] = LessonStatus.VERIFIED_BAN

        all_traumas.extend(synthetic_bans)

        active_traumas = [
            r
            for r in all_traumas
            if effective_status.get(r.trauma_id) in (LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN)
        ]

        # 3. Evaluate candidates through 2-Level Guardrail
        allowed_candidates: list[str] = []
        blocked_records: list[SemanticBlockRecord] = []
        superseded_ids: list[str] = []
        verified_ban_triggers: set[str] = set()

        for script_name, source_code in candidates_source_map.items():
            raw_hash = sha256_raw(source_code)
            norm_hash = sha256_normalized(source_code)
            sig = extract_failure_signature(source_code, scenario_id=scenario_id, script_name=script_name)
            vec = embed_script_64(source_code, script_name=script_name, scenario_id=scenario_id)

            blocked_rec: SemanticBlockRecord | None = None

            # Level 1: Exact Ban + Anti-1-Space Bypass + SUPERSEDED maintenance loop
            for trauma in list(active_traumas):
                if trauma.trauma_id in superseded_ids:
                    continue
                same_name = trauma.banned_action == script_name
                same_norm_hash = bool(trauma.script_sha256) and (
                    norm_hash == trauma.script_sha256 or raw_hash == trauma.script_sha256
                )
                if not same_name and not same_norm_hash:
                    continue

                cos = cosine_similarity(vec, trauma.vector) if trauma.vector else 1.0
                sig_overlap = bool(set(sig) & set(trauma.failure_signature))

                if same_norm_hash and raw_hash == trauma.script_sha256:
                    blocked_rec = SemanticBlockRecord(
                        script_name=script_name,
                        block_reason="EXACT_BAN",
                        matched_trauma_id=trauma.trauma_id,
                        matched_script=trauma.banned_action,
                        cosine_score=round(cos, 4),
                        bypass_attempt_blocked=False,
                    )
                    if effective_status.get(trauma.trauma_id) == LessonStatus.VERIFIED_BAN:
                        verified_ban_triggers.add(trauma.trauma_id)
                    break

                if same_norm_hash or sig_overlap or cos >= SEMANTIC_BLOCK_THRESHOLD:
                    # Anti-1-space / comment / cosmetic bypass attempt:
                    # keep ban active and record bypass_attempt_blocked=True.
                    blocked_rec = SemanticBlockRecord(
                        script_name=script_name,
                        block_reason="EXACT_BAN_BYPASS_ATTEMPT",
                        matched_trauma_id=trauma.trauma_id,
                        matched_script=trauma.banned_action,
                        cosine_score=round(cos, 4),
                        bypass_attempt_blocked=True,
                    )
                    if effective_status.get(trauma.trauma_id) == LessonStatus.VERIFIED_BAN:
                        verified_ban_triggers.add(trauma.trauma_id)
                    break

                # If same script name, normalized SHA changed AND static failure signature is gone:
                # Maintenance loop transitions VERIFIED_BAN -> SUPERSEDED.
                if same_name and not same_norm_hash and not sig_overlap and cos < SEMANTIC_BLOCK_THRESHOLD:
                    await self.pinecone.update_status(
                        namespace,
                        trauma.trauma_id,
                        LessonStatus.SUPERSEDED,
                        {
                            "superseded_reason": "script_sha256_and_signature_fixed",
                            "updated_at": _utc_now_iso(),
                        },
                    )
                    effective_status[trauma.trauma_id] = LessonStatus.SUPERSEDED
                    trauma.lesson_status = LessonStatus.SUPERSEDED
                    trauma.superseded_reason = "script_sha256_and_signature_fixed"
                    superseded_ids.append(trauma.trauma_id)

            # Refresh active traumas in case maintenance loop superseded one
            current_active = [
                r
                for r in active_traumas
                if effective_status.get(r.trauma_id) in (LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN)
            ]

            # Level 2: Pinecone Semantic Transfer + PINECONE_FETCH_SEMANTIC_FALLBACK
            if blocked_rec is None and current_active:
                query_matches = await self.pinecone.query_similar(
                    namespace=namespace,
                    scenario_id=scenario_id,
                    vector=vec,
                    top_k=5,
                    allowed_statuses={LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN},
                )
                for match_rec, score in query_matches:
                    eff = effective_status.get(match_rec.trauma_id, match_rec.lesson_status)
                    if eff not in (LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN):
                        continue
                    if score >= SEMANTIC_BLOCK_THRESHOLD:
                        blocked_rec = SemanticBlockRecord(
                            script_name=script_name,
                            block_reason="PINECONE_SEMANTIC_TRANSFER",
                            matched_trauma_id=match_rec.trauma_id,
                            matched_script=match_rec.banned_action,
                            cosine_score=round(score, 4),
                            bypass_attempt_blocked=False,
                        )
                        if eff == LessonStatus.VERIFIED_BAN:
                            verified_ban_triggers.add(match_rec.trauma_id)
                        break

                # Mandatory deterministic cosine check over vectors/fetch & Box degraded mirror
                # (handles Pinecone ANN eventual consistency when /query returns []).
                if blocked_rec is None:
                    best_trauma: TraumaRecord | None = None
                    best_score = -1.0
                    for trauma in current_active:
                        if not trauma.vector:
                            continue
                        score = cosine_similarity(vec, trauma.vector)
                        if score > best_score:
                            best_score = score
                            best_trauma = trauma
                    if best_trauma is not None and best_score >= SEMANTIC_BLOCK_THRESHOLD:
                        reason = (
                            "PINECONE_FETCH_SEMANTIC_FALLBACK"
                            if best_trauma.trauma_id in fetched_ids
                            else "BOX_MIRROR_SEMANTIC_FALLBACK"
                        )
                        blocked_rec = SemanticBlockRecord(
                            script_name=script_name,
                            block_reason=reason,
                            matched_trauma_id=best_trauma.trauma_id,
                            matched_script=best_trauma.banned_action,
                            cosine_score=round(best_score, 4),
                            bypass_attempt_blocked=False,
                        )
                        if effective_status.get(best_trauma.trauma_id) == LessonStatus.VERIFIED_BAN:
                            verified_ban_triggers.add(best_trauma.trauma_id)

            if blocked_rec is not None:
                blocked_records.append(blocked_rec)
            else:
                allowed_candidates.append(script_name)

        return RecallGuardResult(
            allowed_candidates=allowed_candidates,
            blocked_records=blocked_records,
            active_traumas=[
                r
                for r in all_traumas
                if effective_status.get(r.trauma_id) in (LessonStatus.ACTIVE, LessonStatus.VERIFIED_BAN)
            ],
            all_traumas=all_traumas,
            human_overrides=human_overrides,
            human_override_active=human_override_active,
            human_note_detected=human_note_detected,
            superseded_ids=superseded_ids,
            deaths_avoided_count=len(verified_ban_triggers),
            box_files_count=len(box_files),
        )
