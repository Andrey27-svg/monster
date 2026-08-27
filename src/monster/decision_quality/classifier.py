from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.decision_quality.models import (
    DecisionProcessQuality,
    DecisionQualityAssessment,
    EntryDecisionEvidence,
    Outcome,
    ProcessOutcomeCell,
    QualityReason,
)


CLASSIFIER_VERSION = "entry-process-quality-v1.0.0"
_NAMESPACE = uuid.UUID("c891bfe3-2c1d-4e8e-af45-17ea71d87839")


class DecisionQualityClassifier:
    """Classifies only frozen entry-time evidence; outcome is appended afterwards."""

    def classify_process(self, value: EntryDecisionEvidence) -> tuple[DecisionProcessQuality, tuple[QualityReason, ...], str]:
        process_payload = value.model_dump(mode="python")
        process_fp = fingerprint(process_payload)
        confirmations = [
            value.momentum_confirmed, value.trend_confirmed,
            value.volume_confirmed, value.breakout_confirmed,
        ]
        missing_critical = (
            not value.features_available
            or value.scanner_seen is None
            or value.baseline_decision is None
            or value.risk_status is None
            or not value.market_context_available
            or not value.execution_estimate_available
            or all(item is None for item in confirmations)
        )
        if missing_critical or not value.market_fresh or value.data_quality not in {"GOOD", "ACCEPTABLE"}:
            limitations = [QualityReason.DATA_QUALITY_LIMITATION]
            if all(item is None for item in confirmations):
                limitations.append(QualityReason.SCANNER_CONFIRMATIONS_NOT_FROZEN)
            if not value.market_fresh:
                limitations.append(QualityReason.ENTRY_MARKET_FRESHNESS_NOT_PROVEN)
            if value.data_quality not in {"GOOD", "ACCEPTABLE"}:
                limitations.append(QualityReason.ENTRY_DATA_QUALITY_NOT_ACCEPTABLE)
            if not value.market_context_available:
                limitations.append(QualityReason.MARKET_CONTEXT_NOT_FROZEN)
            if not value.execution_estimate_available:
                limitations.append(QualityReason.EXECUTION_ESTIMATE_NOT_FROZEN)
            if value.baseline_decision is None:
                limitations.append(QualityReason.DECISION_EVIDENCE_NOT_FROZEN)
            if value.risk_status is None:
                limitations.append(QualityReason.RISK_EVIDENCE_NOT_FROZEN)
            return DecisionProcessQuality.UNKNOWN, tuple(limitations), process_fp

        reasons: list[QualityReason] = []
        severe = 0
        weak = 0
        if value.entry_lateness_seconds is not None and value.entry_lateness_seconds > 300:
            reasons.append(QualityReason.LATE_ENTRY); weak += 1
        if value.pump_state in {"STRONG_PUMP", "EXTREME_PUMP"} and (
            value.entry_lateness_seconds or 0
        ) > 180:
            reasons.append(QualityReason.CHASED_PUMP); severe += 1
        if value.overextension_fraction is not None and value.overextension_fraction > Decimal("0.025"):
            reasons.append(QualityReason.OVEREXTENDED_ENTRY); severe += 1
        if value.regime_compatible is False:
            reasons.append(QualityReason.REGIME_MISMATCH); severe += 1
        if value.shock_state not in {None, "NORMAL", "NONE"}:
            reasons.append(QualityReason.SHOCK_EVENT); severe += 1
        if sum(item is True for item in confirmations) < 2:
            reasons.append(QualityReason.WEAK_CONFIRMATION); weak += 1
        if value.expected_edge_after_costs_rub is not None and value.expected_edge_after_costs_rub <= 0:
            reasons.append(QualityReason.INSUFFICIENT_REWARD_AFTER_COSTS); severe += 1
            if value.estimated_costs_rub and value.estimated_costs_rub > 0:
                reasons.append(QualityReason.COSTS_DESTROYED_EDGE)
        if severe >= 1:
            quality = DecisionProcessQuality.BAD_PROCESS
        elif weak >= 1:
            quality = DecisionProcessQuality.WEAK_PROCESS
        elif sum(item is True for item in confirmations) >= 3 and value.regime_compatible is not False:
            quality = DecisionProcessQuality.GOOD_PROCESS
        else:
            quality = DecisionProcessQuality.ACCEPTABLE_PROCESS
        return quality, tuple(dict.fromkeys(reasons)), process_fp

    def assess(
        self,
        value: EntryDecisionEvidence,
        *,
        outcome: Outcome = Outcome.UNKNOWN,
        assessed_at: datetime | None = None,
    ) -> DecisionQualityAssessment:
        quality, reasons, process_fp = self.classify_process(value)
        outcome_reasons: list[QualityReason] = []
        if quality is DecisionProcessQuality.GOOD_PROCESS and outcome is Outcome.LOSS:
            outcome_reasons.extend((QualityReason.NORMAL_STATISTICAL_LOSS, QualityReason.GOOD_SETUP_BAD_OUTCOME))
        if quality is DecisionProcessQuality.BAD_PROCESS and outcome is Outcome.WIN:
            outcome_reasons.append(QualityReason.BAD_SETUP_GOOD_OUTCOME)
        cell_name = f"{quality.value}+{outcome.value}"
        cell = next((item for item in ProcessOutcomeCell if item.value == cell_name), ProcessOutcomeCell.UNRESOLVED)
        at = (assessed_at or datetime.now(UTC)).astimezone(UTC)
        body = {
            "classifier_version": CLASSIFIER_VERSION, "enrollment_id": value.enrollment_id,
            "trade_id": value.trade_id, "assessed_at": at, "evidence_as_of": value.as_of,
            "process_quality": quality, "process_reasons": reasons,
            "process_input_fingerprint": process_fp, "outcome": outcome,
            "outcome_reasons": tuple(dict.fromkeys(outcome_reasons)),
            "outcome_fingerprint": fingerprint({"trade_id": value.trade_id, "outcome": outcome.value}),
            "process_outcome_matrix": cell, "diagnostic_only": True,
        }
        assessment_id = str(uuid.uuid5(_NAMESPACE, fingerprint(body)))
        return DecisionQualityAssessment(
            assessment_id=assessment_id, **body,
            fingerprint=fingerprint({**body, "assessment_id": assessment_id}),
        )
