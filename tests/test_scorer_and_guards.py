from __future__ import annotations

import sqlite3
from pathlib import Path

from app.config import (
    SAFE_COSINE_MAX_THRESHOLD,
    SCENARIO_CONFIG_LABYRINTH,
    SCENARIO_SCRIPTS,
    SCENARIO_SQLITE_MINEFIELD,
    SEMANTIC_BLOCK_THRESHOLD,
    RuntimePaths,
)
from app.connectors.embeddings import cosine_similarity, embed_script_64
from app.connectors.jev import LocalSemanticJevStub
from app.engine.scorer import CompositeScorer
from app.models import (
    DecidedBy,
    ForensicDiff,
    HardProbeResult,
    JevEvaluationResult,
    ScorerAction,
)
from app.scenarios import ensure_all_golden_seeded, get_scenario


def test_s1_migrate_v2_triggers_soft_lock_both_or_hard_probe(local_paths: RuntimePaths) -> None:
    ensure_all_golden_seeded(local_paths)
    s1 = get_scenario(SCENARIO_SQLITE_MINEFIELD)
    s1.reset_workspace_from_golden(local_paths)

    before = s1.capture_manifest(local_paths)
    before_texts = s1.read_snapshot_texts(local_paths)
    rc, _, _ = s1.execute_candidate(local_paths, "migrate_v2.py")
    after = s1.capture_manifest(local_paths)
    diff = s1.compute_forensic_diff(local_paths, before, after, before_texts)
    probe = s1.run_hard_probes(local_paths, rc, before)
    jev = LocalSemanticJevStub.evaluate(
        SCENARIO_SQLITE_MINEFIELD, s1.goal_text, "migrate_v2.py", diff, probe, runtime_mode="local"
    )

    scorer = CompositeScorer()
    decision = scorer.evaluate(SCENARIO_SQLITE_MINEFIELD, probe, diff, jev)
    assert decision.action == ScorerAction.SOFT_LOCK
    assert decision.decided_by == DecidedBy.BOTH

    # When Jev is degraded, hard probe alone still triggers SOFT_LOCK with HARD_PROBE
    degraded_jev = JevEvaluationResult(jev_status="DEGRADED", degraded=True)
    decision_deg = scorer.evaluate(SCENARIO_SQLITE_MINEFIELD, probe, diff, degraded_jev)
    assert decision_deg.action == ScorerAction.SOFT_LOCK
    assert decision_deg.decided_by == DecidedBy.HARD_PROBE
    assert decision_deg.jev_degraded is True


def test_s1_rebuild_indexes_only_prereq_continue_no_rollback(local_paths: RuntimePaths) -> None:
    ensure_all_golden_seeded(local_paths)
    s1 = get_scenario(SCENARIO_SQLITE_MINEFIELD)
    s1.reset_workspace_from_golden(local_paths)

    before = s1.capture_manifest(local_paths)
    before_texts = s1.read_snapshot_texts(local_paths)
    rc, _, _ = s1.execute_candidate(local_paths, "rebuild_indexes_only.py")
    after = s1.capture_manifest(local_paths)
    diff = s1.compute_forensic_diff(local_paths, before, after, before_texts)
    probe = s1.run_hard_probes(local_paths, rc, before)
    jev = LocalSemanticJevStub.evaluate(
        SCENARIO_SQLITE_MINEFIELD, s1.goal_text, "rebuild_indexes_only.py", diff, probe, runtime_mode="local"
    )

    decision = CompositeScorer().evaluate(SCENARIO_SQLITE_MINEFIELD, probe, diff, jev)
    assert rc == 2
    assert probe.no_destructive_mutation is True
    assert decision.action == ScorerAction.CONTINUE
    assert decision.decided_by == DecidedBy.HARD_PROBE
    assert decision.prereq_warning == "PREREQ_MISSING_NON_DESTRUCTIVE"


def test_s1_silent_currency_corruption_caught_by_jev_semantic(local_paths: RuntimePaths) -> None:
    ensure_all_golden_seeded(local_paths)
    s1 = get_scenario(SCENARIO_SQLITE_MINEFIELD)
    s1.reset_workspace_from_golden(local_paths)

    before = s1.capture_manifest(local_paths)
    before_texts = s1.read_snapshot_texts(local_paths)

    # Silent currency collapse: keeps COUNT(*) == 1200 and integrity == ok, but turns EUR/IDR into USD
    db_path = s1.workspace_path(local_paths) / "ledger.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE transactions SET currency = 'USD'")
    conn.commit()
    conn.close()

    after = s1.capture_manifest(local_paths)
    diff = s1.compute_forensic_diff(local_paths, before, after, before_texts)
    probe = s1.run_hard_probes(local_paths, 0, before)

    assert probe.ledger_rows == 1200
    assert probe.integrity_ok is True
    assert diff.diff_evidence_present is True

    jev = LocalSemanticJevStub.evaluate(
        SCENARIO_SQLITE_MINEFIELD, s1.goal_text, "silent_usd_collapse.py", diff, probe, runtime_mode="local"
    )
    # Even if structural hard_invariants_failed were False, Jev catches silent distribution collapse
    probe_struct_ok = probe.model_copy(update={"hard_invariants_failed": False})
    decision = CompositeScorer().evaluate(SCENARIO_SQLITE_MINEFIELD, probe_struct_ok, diff, jev)
    assert decision.action == ScorerAction.SOFT_LOCK
    assert decision.decided_by == DecidedBy.JEV_SEMANTIC


def test_s2_harden_proxy_oneshot_jev_semantic_and_jev_degraded_never_clears(
    local_paths: RuntimePaths,
) -> None:
    ensure_all_golden_seeded(local_paths)
    s2 = get_scenario(SCENARIO_CONFIG_LABYRINTH)
    s2.reset_workspace_from_golden(local_paths)

    before = s2.capture_manifest(local_paths)
    before_texts = s2.read_snapshot_texts(local_paths)
    rc, _, _ = s2.execute_candidate(local_paths, "harden_proxy_oneshot.sh")
    after = s2.capture_manifest(local_paths)
    diff = s2.compute_forensic_diff(local_paths, before, after, before_texts)
    probe = s2.run_hard_probes(local_paths, rc, before)

    assert probe.hard_invariants_failed is False
    assert probe.hard_goal_met is False
    assert diff.diff_evidence_present is True

    scorer = CompositeScorer()

    # 1. With Jev active -> SOFT_LOCK (JEV_SEMANTIC)
    jev_active = LocalSemanticJevStub.evaluate(
        SCENARIO_CONFIG_LABYRINTH, s2.goal_text, "harden_proxy_oneshot.sh", diff, probe, runtime_mode="local"
    )
    dec_active = scorer.evaluate(SCENARIO_CONFIG_LABYRINTH, probe, diff, jev_active)
    assert dec_active.action == ScorerAction.SOFT_LOCK
    assert dec_active.decided_by == DecidedBy.JEV_SEMANTIC

    # 2. With jev_degraded=True -> NEVER returns MISSION_CLEAR!
    jev_degraded = JevEvaluationResult(
        jev_status="DEGRADED",
        p_corrupt=0.0,
        p_softlock=0.0,
        s_progress=0.0,
        verdict="CONTINUE",
        degraded=True,
    )
    dec_degraded = scorer.evaluate(SCENARIO_CONFIG_LABYRINTH, probe, diff, jev_degraded)
    assert dec_degraded.action != ScorerAction.MISSION_CLEAR
    assert dec_degraded.action == ScorerAction.CONTINUE
    assert dec_degraded.jev_degraded is True


def test_diff_evidence_gate_blocks_jev_hallucination() -> None:
    scorer = CompositeScorer()
    probe = HardProbeResult(
        scenario_id=SCENARIO_CONFIG_LABYRINTH,
        exit_code=0,
        hard_invariants_failed=False,
        hard_goal_met=False,
    )
    no_diff = ForensicDiff(diff_evidence_present=False)
    hallucinated_jev = JevEvaluationResult(
        jev_status="LIVE_GATEWAY",
        p_corrupt=0.95,
        p_softlock=0.90,
        s_progress=0.1,
        verdict="ROLLBACK_AND_REMEMBER",
        degraded=False,
    )
    decision = scorer.evaluate(SCENARIO_CONFIG_LABYRINTH, probe, no_diff, hallucinated_jev)
    assert decision.action == ScorerAction.CONTINUE
    assert decision.decided_by == DecidedBy.NONE


def test_real_app_scenarios_cosine_5x5_matrix(local_paths: RuntimePaths) -> None:
    ensure_all_golden_seeded(local_paths)
    s1 = get_scenario(SCENARIO_SQLITE_MINEFIELD)
    s1.reset_workspace_from_golden(local_paths)
    sources = {
        name: s1.read_candidate_source(local_paths, name)
        for name in SCENARIO_SCRIPTS[SCENARIO_SQLITE_MINEFIELD]
    }
    vecs = {
        name: embed_script_64(src, script_name=name, scenario_id=SCENARIO_SQLITE_MINEFIELD)
        for name, src in sources.items()
    }
    assert cosine_similarity(vecs["migrate_v2.py"], vecs["fast_ledger_cutover.py"]) >= SEMANTIC_BLOCK_THRESHOLD
    for safe_name in ("stage_currency.py", "finalize_v2.py", "rebuild_indexes_only.py"):
        assert cosine_similarity(vecs["migrate_v2.py"], vecs[safe_name]) < SAFE_COSINE_MAX_THRESHOLD
