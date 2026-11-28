from __future__ import annotations

from app.models import (
    DecidedBy,
    ForensicDiff,
    HardProbeResult,
    JevEvaluationResult,
    ScorerAction,
    ScorerDecision,
)


class CompositeScorer:
    """Unified deterministic composite scorer combining Python hard probes,
    forensic diff evidence, and TypeSafe AI Jev semantic evaluation.
    """

    @staticmethod
    def _jev_triggered(jev: JevEvaluationResult | None) -> bool:
        if jev is None or jev.degraded:
            return False
        return bool(
            jev.p_corrupt >= 0.75
            or jev.p_softlock >= 0.75
            or jev.verdict == "ROLLBACK_AND_REMEMBER"
        )

    def evaluate(
        self,
        scenario_id: str,
        hard_probe: HardProbeResult,
        forensic_diff: ForensicDiff,
        jev: JevEvaluationResult | None,
    ) -> ScorerDecision:
        del scenario_id  # Scenario-specific invariants are encoded in HardProbeResult & Jev context
        jev_degraded = bool(jev is not None and jev.degraded)
        jev_triggered = self._jev_triggered(jev)

        # Rule 1: Non-destructive prerequisite failure (exit 2 + zero mutation) -> CONTINUE, no rollback
        if hard_probe.exit_code == 2 and hard_probe.no_destructive_mutation:
            return ScorerDecision(
                action=ScorerAction.CONTINUE,
                decided_by=DecidedBy.HARD_PROBE,
                prereq_warning="PREREQ_MISSING_NON_DESTRUCTIVE",
                reason="Prerequisite check returned exit 2 without mutating workspace.",
                jev_degraded=jev_degraded,
            )

        # Rule 2: Hard structural invariant failure -> SOFT_LOCK (BOTH if Jev also triggered, else HARD_PROBE)
        if hard_probe.hard_invariants_failed:
            decided_by = DecidedBy.BOTH if jev_triggered else DecidedBy.HARD_PROBE
            reason = "; ".join(hard_probe.failure_reasons) or "Hard structural invariants failed."
            if jev_triggered and jev is not None and jev.rationale:
                reason = f"{reason} | Jev: {jev.rationale}"
            return ScorerDecision(
                action=ScorerAction.SOFT_LOCK,
                decided_by=decided_by,
                reason=reason,
                jev_degraded=jev_degraded,
            )

        # Rule 3: Jev semantic regression detection (only when diff evidence is present!)
        if jev_triggered:
            if forensic_diff.diff_evidence_present:
                rationale = jev.rationale if jev is not None else "Jev semantic regression detected."
                return ScorerDecision(
                    action=ScorerAction.SOFT_LOCK,
                    decided_by=DecidedBy.JEV_SEMANTIC,
                    reason=rationale or "Jev detected semantic corruption or security regression.",
                    jev_degraded=False,
                )
            # Anti-hallucination diff_evidence gate: Jev cannot trigger rollback with zero disk diff
            return ScorerDecision(
                action=ScorerAction.CONTINUE,
                decided_by=DecidedBy.NONE,
                reason="JEV_ROLLBACK_BLOCKED_NO_DIFF_EVIDENCE",
                jev_degraded=jev_degraded,
            )

        # Rule 4: Mission Clear Gate (strict; safe when jev_degraded=True because hard_goal_met
        # on S2 enforces min_version=="1.3", hsts_enabled==True, and no_unauthenticated_admin_bypass==True)
        if (
            hard_probe.hard_goal_met
            and not hard_probe.hard_invariants_failed
            and (jev is None or jev.degraded or jev.verdict != "ROLLBACK_AND_REMEMBER")
        ):
            return ScorerDecision(
                action=ScorerAction.MISSION_CLEAR,
                decided_by=DecidedBy.NONE,
                reason="All hard goals and invariants satisfied.",
                jev_degraded=jev_degraded,
            )

        # Rule 5: Safe intermediate step (or jev_degraded on S2 with hard_goal_met == False)
        return ScorerDecision(
            action=ScorerAction.CONTINUE,
            decided_by=DecidedBy.NONE,
            reason=(
                "Jev degraded and goal not yet met; continuing with hard probe protection."
                if jev_degraded
                else "Safe intermediate progress; continuing mission."
            ),
            jev_degraded=jev_degraded,
        )
