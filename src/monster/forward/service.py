from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

from monster.autopsy.models import PrimaryAttribution
from monster.autopsy.repository import AutopsyRepository
from monster.common.fingerprint import fingerprint
from monster.forward.models import (
    AuditEventType,
    CandidateOrigin,
    EnrollmentStatus,
    ExclusionReason,
    ForwardAuditEvent,
    ForwardAutopsyLink,
    ForwardEntrySnapshot,
    ForwardEvidenceDataset,
    ForwardEvidenceItem,
    ForwardExperiment,
    ForwardHypothesis,
    ForwardMilestone,
    ForwardReport,
    ForwardTradeCandidate,
    ForwardTradeEnrollment,
    ForwardTradeResult,
    FrozenComponents,
    HypothesisOutcome,
    ExperimentState,
)
from monster.forward.protocol import (
    EXECUTION_VERSION,
    EXCLUSION_RULES_VERSION,
    FEATURE_VERSION,
    FORWARD_DATASET_VERSION,
    FORWARD_EVALUATION_VERSION,
    FORWARD_HYPOTHESIS_VERSION,
    INCLUSION_RULES_VERSION,
    INTELLIGENCE_PROCESSING_VERSION,
    MILESTONES,
    SCANNER_VERSION,
    sample_warning,
)
from monster.forward.repository import ForwardRepository
from monster.market.models import Symbol
from monster.integrity.models import ForwardTrialEventType, IntegrityStatus
from monster.integrity.service import ForwardIntegrityService


_NAMESPACE = uuid.UUID("56da9b44-f1da-4a15-83a8-5a6edda863da")
ZERO = Decimal("0")


def _id(kind: str, payload: object) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{kind}:{fingerprint(payload)}"))


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("forward time must be timezone-aware")
    return value.astimezone(UTC)


class ForwardValidationService:
    def __init__(
        self,
        repository: ForwardRepository,
        *,
        autopsy_repository: AutopsyRepository | None = None,
        integrity_service: ForwardIntegrityService | None = None,
    ) -> None:
        self.repository = repository
        self.autopsy_repository = autopsy_repository
        self.integrity_service = integrity_service

    async def create_experiment(
        self,
        *,
        name: str,
        account_id: str,
        universe: tuple[Symbol, ...],
        venues: tuple[str, ...],
        component_fingerprints: dict[str, str],
        baseline_version: str,
        risk_version: str,
        code_version: str,
        schema_version: str,
        created_at: datetime,
    ) -> ForwardExperiment:
        created = _utc(created_at)
        logical = {
            "name": name,
            "account": account_id,
            "created_at": created,
            "evaluation": FORWARD_EVALUATION_VERSION,
        }
        experiment_id = _id("forward-experiment", logical)
        hypotheses = tuple(
            ForwardHypothesis(
                hypothesis_id=key,
                statement=statement,
                registered_at=created,
                version=FORWARD_HYPOTHESIS_VERSION,
                fingerprint=fingerprint({"id": key, "statement": statement, "version": FORWARD_HYPOTHESIS_VERSION}),
            )
            for key, statement in (
                ("H1", "baseline-v1 may frequently receive the frozen LATE_ENTRY diagnostic"),
                ("H2", "baseline-v1 may frequently receive the frozen FALSE_BREAKOUT diagnostic"),
                ("H3", "some symbol losses may coincide with SYSTEMIC_MARKET_MOVE"),
            )
        )
        frozen = FrozenComponents(
            baseline_version=baseline_version,
            baseline_fingerprint=component_fingerprints["baseline"],
            feature_version=FEATURE_VERSION,
            feature_fingerprint=component_fingerprints["feature"],
            scanner_version=SCANNER_VERSION,
            scanner_fingerprint=component_fingerprints["scanner"],
            decision_version=baseline_version,
            decision_fingerprint=component_fingerprints["decision"],
            risk_version=risk_version,
            risk_fingerprint=component_fingerprints["risk"],
            execution_version=EXECUTION_VERSION,
            execution_fingerprint=component_fingerprints["execution"],
            regime_version="regime-v1",
            regime_fingerprint=component_fingerprints["regime"],
            shock_version="systemic-shock-v1",
            shock_fingerprint=component_fingerprints["shock"],
            causal_protocol_version="causal-protocol-v1",
            causal_protocol_fingerprint=component_fingerprints["causal_protocol"],
            experience_taxonomy_version="experience-taxonomy-v1",
            experience_taxonomy_fingerprint=component_fingerprints["experience_taxonomy"],
            diagnostic_fingerprint=component_fingerprints["diagnostic"],
            intelligence_processing_version=INTELLIGENCE_PROCESSING_VERSION,
            intelligence_processing_fingerprint=component_fingerprints["intelligence_processing"],
            source_registry_fingerprint=component_fingerprints["source_registry"],
        )
        cohort_id = _id("forward-cohort", {"experiment": experiment_id, "frozen": frozen})
        values = {
            "experiment_id": experiment_id,
            "revision": 1,
            "name": name,
            "created_at": created,
            "state": ExperimentState.DRAFT,
            "account_id": account_id,
            "universe": universe,
            "venues": venues,
            "cohort_id": cohort_id,
            "coverage_cohort_id": _id("coverage-cohort", {"cohort": cohort_id, "registry": frozen.source_registry_fingerprint}),
            "frozen": frozen,
            "inclusion_rules_version": INCLUSION_RULES_VERSION,
            "exclusion_rules_version": EXCLUSION_RULES_VERSION,
            "evaluation_protocol_version": FORWARD_EVALUATION_VERSION,
            "code_version": code_version,
            "schema_version": schema_version,
            "config_fingerprint": component_fingerprints["all"],
            "hypotheses": hypotheses,
        }
        revision_id = _id("forward-experiment-revision", values)
        experiment = ForwardExperiment(
            **values,
            experiment_revision_id=revision_id,
            fingerprint=fingerprint(values),
        )
        await self.repository.save_experiment(experiment)
        await self._audit(experiment, AuditEventType.EXPERIMENT_CREATED, created, experiment_id, {"state": "DRAFT"})
        return experiment

    async def transition(
        self,
        experiment_id: str,
        state: ExperimentState,
        *,
        at: datetime,
        current_config_fingerprint: str | None = None,
    ) -> ForwardExperiment:
        current = await self._required_experiment(experiment_id)
        when = _utc(at)
        allowed = {
            ExperimentState.DRAFT: {ExperimentState.SEALED},
            ExperimentState.SEALED: {ExperimentState.COLLECTING, ExperimentState.INVALIDATED},
            ExperimentState.COLLECTING: {ExperimentState.PAUSED, ExperimentState.COMPLETED, ExperimentState.INVALIDATED},
            ExperimentState.PAUSED: {ExperimentState.COLLECTING, ExperimentState.INVALIDATED},
            ExperimentState.COMPLETED: set(),
            ExperimentState.INVALIDATED: set(),
        }
        if state not in allowed[current.state]:
            raise ValueError(f"invalid forward transition: {current.state}->{state}")
        if state in {ExperimentState.SEALED, ExperimentState.COLLECTING}:
            if current_config_fingerprint != current.config_fingerprint:
                await self._audit(current, AuditEventType.CONFIG_MISMATCH, when, experiment_id, {})
                raise ValueError("sealed forward configuration mismatch")
        sealed_at = when if state is ExperimentState.SEALED else current.sealed_at
        payload = current.model_dump(mode="python", exclude={"experiment_revision_id", "fingerprint"})
        payload.update({
            "previous_revision_id": current.experiment_revision_id,
            "revision": current.revision + 1,
            "sealed_at": sealed_at,
            "state": state,
        })
        revision_id = _id("forward-experiment-revision", payload)
        value = ForwardExperiment(**payload, experiment_revision_id=revision_id, fingerprint=fingerprint(payload))
        await self.repository.save_experiment(value)
        event = {
            ExperimentState.SEALED: AuditEventType.EXPERIMENT_SEALED,
            ExperimentState.COLLECTING: AuditEventType.EXPERIMENT_RESUMED if current.state is ExperimentState.PAUSED else AuditEventType.COLLECTION_STARTED,
            ExperimentState.PAUSED: AuditEventType.EXPERIMENT_PAUSED,
            ExperimentState.INVALIDATED: AuditEventType.EXPERIMENT_INVALIDATED,
            ExperimentState.COMPLETED: AuditEventType.EXPERIMENT_COMPLETED,
        }[state]
        await self._audit(value, event, when, experiment_id, {"from": current.state.value, "to": state.value})
        return value

    async def enroll_candidate(
        self,
        experiment_id: str,
        candidate: ForwardTradeCandidate,
        snapshot: ForwardEntrySnapshot | None,
        *,
        current_config_fingerprint: str,
    ) -> ForwardTradeEnrollment:
        experiment = await self._required_experiment(experiment_id)
        existing_id = _id("forward-enrollment", {"experiment": experiment_id, "candidate": candidate.candidate_id})
        existing = await self.repository.get_enrollment(existing_id)
        if existing is not None:
            return existing
        await self._audit(experiment, AuditEventType.TRADE_CANDIDATE_SEEN, candidate.observed_at, candidate.candidate_id, {"trade_id": candidate.trade_id})
        if self.integrity_service is not None:
            await self.integrity_service.append(
                experiment_id=experiment_id, event_type=ForwardTrialEventType.CANDIDATE_CREATED,
                event_time=candidate.observed_at, source="FORWARD_VALIDATION_SERVICE",
                trade_id=candidate.trade_id,
            )
        reason = self._exclusion(experiment, candidate, snapshot, current_config_fingerprint)
        eligible = reason is None
        enrolled_at = candidate.observed_at
        payload = {
            "enrollment_id": existing_id,
            "experiment_id": experiment.experiment_id,
            "experiment_revision_id": experiment.experiment_revision_id,
            "cohort_id": experiment.cohort_id,
            "candidate_id": candidate.candidate_id,
            "trade_id": candidate.trade_id,
            "thesis_id": candidate.thesis_id,
            "intent_id": candidate.intent_id,
            "account_id": candidate.account_id,
            "symbol": candidate.symbol,
            "entry_time": candidate.entry_time,
            "enrolled_at": enrolled_at,
            "eligible": eligible,
            "exclusion_reason": reason,
            "entry_snapshot": snapshot if eligible else None,
            "status": EnrollmentStatus.OPEN if eligible else EnrollmentStatus.EXCLUDED,
        }
        value = ForwardTradeEnrollment(**payload, fingerprint=fingerprint(payload))
        await self.repository.save_enrollment(value)
        if self.integrity_service is not None:
            await self.integrity_service.append(
                experiment_id=experiment_id, event_type=ForwardTrialEventType.ELIGIBILITY_CHECKED,
                event_time=enrolled_at, source="FORWARD_VALIDATION_SERVICE",
                enrollment_id=value.enrollment_id, trade_id=value.trade_id,
                reason="ELIGIBLE" if eligible else reason.value if reason else "EXCLUDED",
            )
        if eligible:
            await self._audit(experiment, AuditEventType.ENTRY_SNAPSHOT_PERSISTED, enrolled_at, snapshot.snapshot_id if snapshot else None, {"fingerprint": snapshot.fingerprint if snapshot else None})
            await self._audit(experiment, AuditEventType.TRADE_ENROLLED, enrolled_at, value.enrollment_id, {"trade_id": value.trade_id})
            if self.integrity_service is not None:
                for event_type in (
                    ForwardTrialEventType.ENROLLED, ForwardTrialEventType.ENTRY_ATTEMPTED,
                    ForwardTrialEventType.ENTRY_FILLED, ForwardTrialEventType.POSITION_OPENED,
                ):
                    await self.integrity_service.append(
                        experiment_id=experiment_id, event_type=event_type,
                        event_time=value.entry_time, source="FORWARD_VALIDATION_SERVICE",
                        enrollment_id=value.enrollment_id, trade_id=value.trade_id,
                    )
        else:
            await self._audit(experiment, AuditEventType.TRADE_EXCLUDED, enrolled_at, value.enrollment_id, {"reason": reason.value if reason else None})
            if self.integrity_service is not None:
                await self.integrity_service.append(
                    experiment_id=experiment_id, event_type=ForwardTrialEventType.ENTRY_REJECTED,
                    event_time=enrolled_at, source="FORWARD_VALIDATION_SERVICE",
                    enrollment_id=value.enrollment_id, trade_id=value.trade_id,
                    reason=reason.value if reason else "EXCLUDED",
                )
        return value

    @staticmethod
    def _exclusion(experiment, candidate, snapshot, current_config):
        if experiment.state is not ExperimentState.COLLECTING or experiment.sealed_at is None:
            return ExclusionReason.EXPERIMENT_NOT_SEALED
        if candidate.entry_time < experiment.sealed_at:
            return ExclusionReason.REJECTED_NOT_FORWARD
        if candidate.origin is CandidateOrigin.REPLAY:
            return ExclusionReason.REPLAY_TRADE
        if candidate.origin is CandidateOrigin.SYNTHETIC_TEST:
            return ExclusionReason.SYNTHETIC_TEST
        if candidate.origin is CandidateOrigin.MANUAL_TEST:
            return ExclusionReason.MANUAL_TEST_ACCOUNT
        if current_config != experiment.config_fingerprint:
            return ExclusionReason.CONFIG_MISMATCH
        if candidate.account_id != experiment.account_id or candidate.symbol not in experiment.universe:
            return ExclusionReason.INVALID_FINANCIAL_STATE
        if candidate.decision_version != experiment.frozen.decision_version or candidate.decision_execution_status != "EXECUTED":
            return ExclusionReason.CRITICAL_ENTRY_EVIDENCE_FAILURE
        if candidate.risk_status not in {"APPROVED", "REDUCED"} or candidate.risk_reservation_status != "EXECUTED":
            return ExclusionReason.INVALID_FINANCIAL_STATE
        if snapshot is None or snapshot.as_of > candidate.entry_time:
            return ExclusionReason.CRITICAL_ENTRY_EVIDENCE_FAILURE
        return None

    async def save_result(self, enrollment: ForwardTradeEnrollment, result: ForwardTradeResult) -> bool:
        if not enrollment.eligible:
            raise ValueError("excluded forward trade cannot receive a result")
        if result.enrollment_id != enrollment.enrollment_id or result.trade_id != enrollment.trade_id:
            raise ValueError("forward result linkage mismatch")
        inserted = await self.repository.save_result(result)
        experiment = await self._required_experiment(enrollment.experiment_id)
        if inserted:
            await self._audit(experiment, AuditEventType.TRADE_CLOSED, result.exit_time, enrollment.enrollment_id, {"financial_fingerprint": result.financial_fingerprint})
            await self._audit(experiment, AuditEventType.AUTOPSY_SCHEDULED, result.created_at, enrollment.enrollment_id, {"mode": "LIVE_KNOWLEDGE"})
            if self.integrity_service is not None:
                for event_type in (ForwardTrialEventType.EXIT_FILLED, ForwardTrialEventType.TRADE_COMPLETED):
                    await self.integrity_service.append(
                        experiment_id=enrollment.experiment_id, event_type=event_type,
                        event_time=result.exit_time, source="FORWARD_VALIDATION_SERVICE",
                        enrollment_id=enrollment.enrollment_id, trade_id=enrollment.trade_id,
                    )
                await self.integrity_service.append(
                    experiment_id=enrollment.experiment_id,
                    event_type=ForwardTrialEventType.AUTOPSY_STARTED,
                    event_time=result.created_at, source="FORWARD_VALIDATION_SERVICE",
                    enrollment_id=enrollment.enrollment_id, trade_id=enrollment.trade_id,
                )
        return inserted

    async def record_autopsy(
        self,
        enrollment: ForwardTradeEnrollment,
        *,
        at: datetime,
        attempt: int,
        autopsy_id: str | None = None,
        experience_id: str | None = None,
        error: Exception | None = None,
    ) -> ForwardAutopsyLink:
        state = EnrollmentStatus.AUTOPSY_FAILED if error else EnrollmentStatus.AUTOPSY_COMPLETE
        payload = {
            "enrollment_id": enrollment.enrollment_id,
            "trade_id": enrollment.trade_id,
            "state": state,
            "analysis_mode": "LIVE_KNOWLEDGE",
            "autopsy_id": autopsy_id,
            "experience_id": experience_id,
            "error_type": type(error).__name__ if error else None,
            "attempt": attempt,
            "created_at": _utc(at),
        }
        value = ForwardAutopsyLink(link_id=_id("forward-autopsy-link", payload), **payload, fingerprint=fingerprint(payload))
        await self.repository.save_autopsy_link(value)
        experiment = await self._required_experiment(enrollment.experiment_id)
        if error:
            await self._audit(experiment, AuditEventType.AUTOPSY_FAILED, at, enrollment.enrollment_id, {"attempt": attempt, "error_type": type(error).__name__})
        else:
            await self._audit(experiment, AuditEventType.AUTOPSY_COMPLETED, at, enrollment.enrollment_id, {"autopsy_id": autopsy_id})
            await self._audit(experiment, AuditEventType.EXPERIENCE_APPENDED, at, enrollment.enrollment_id, {"experience_id": experience_id})
            if self.integrity_service is not None:
                await self.integrity_service.append(
                    experiment_id=enrollment.experiment_id,
                    event_type=ForwardTrialEventType.AUTOPSY_COMPLETED,
                    event_time=at, source="FORWARD_VALIDATION_SERVICE",
                    enrollment_id=enrollment.enrollment_id, trade_id=enrollment.trade_id,
                )
        return value

    async def update_milestones(self, experiment_id: str, *, at: datetime) -> tuple[ForwardMilestone, ...]:
        report = await self.report(experiment_id, as_of=at)
        existing = {item.completed_trades for item in await self.repository.list_milestones(experiment_id)}
        created = []
        experiment = await self._required_experiment(experiment_id)
        for value in MILESTONES:
            if report.completed_trades < value or value in existing:
                continue
            payload = {"experiment": experiment_id, "completed": value, "report": report.fingerprint}
            milestone = ForwardMilestone(
                milestone_id=_id("forward-milestone", {"experiment": experiment_id, "completed": value}),
                experiment_id=experiment_id,
                completed_trades=value,
                reached_at=_utc(at),
                report_fingerprint=report.fingerprint,
                fingerprint=fingerprint(payload),
            )
            if await self.repository.save_milestone(milestone):
                created.append(milestone)
                await self._audit(experiment, AuditEventType.MILESTONE_REACHED, at, milestone.milestone_id, {"completed": value})
        return tuple(created)

    async def report(
        self,
        experiment_id: str,
        *,
        as_of: datetime | None = None,
        starting_equity_rub: Decimal = Decimal("1000"),
        benchmark_returns: dict[str, Decimal | None] | None = None,
    ) -> ForwardReport:
        now = _utc(as_of or datetime.now(UTC))
        experiment = await self._required_experiment(experiment_id)
        enrollments = await self.repository.list_enrollments(experiment_id)
        eligible = [item for item in enrollments if item.eligible]
        results = await self.repository.list_results(experiment_id)
        result_by_enrollment = {item.enrollment_id: item for item in results}
        links = await self.repository.list_autopsy_links(experiment_id)
        latest_links: dict[str, ForwardAutopsyLink] = {}
        for item in links:
            current = latest_links.get(item.enrollment_id)
            if current is None or (item.attempt, item.created_at, item.link_id) > (current.attempt, current.created_at, current.link_id):
                latest_links[item.enrollment_id] = item
        completed_links = [item for item in latest_links.values() if item.state is EnrollmentStatus.AUTOPSY_COMPLETE]
        failed_links = [item for item in latest_links.values() if item.state is EnrollmentStatus.AUTOPSY_FAILED]
        pnls = [item.net_pnl_rub for item in results]
        gross = [item.gross_pnl_rub for item in results]
        wins = [item for item in pnls if item > 0]
        losses = [item for item in pnls if item < 0]
        total_net = sum(pnls, ZERO)
        total_gross = sum(gross, ZERO)
        fees = sum((item.fees_rub for item in results), ZERO)
        peak = starting_equity_rub
        equity = starting_equity_rub
        max_drawdown = ZERO
        for item in sorted(results, key=lambda row: (row.exit_time, row.result_id)):
            equity += item.net_pnl_rub
            peak = max(peak, equity)
            if peak:
                max_drawdown = max(max_drawdown, (peak - equity) / peak)
        experience_counts: Counter[str] = Counter()
        process_counts: Counter[str] = Counter()
        outcome_counts: Counter[str] = Counter()
        matrix: Counter[str] = Counter()
        autopsied_losses = 0
        systemic_losses = 0
        if self.autopsy_repository is not None:
            autopsies = {item.autopsy_id: item for item in await self.autopsy_repository.list_autopsies(limit=10_000)}
            experiences = {item.autopsy_id: item for item in await self.autopsy_repository.list_experiences(limit=10_000)}
            for link in completed_links:
                autopsy = autopsies.get(link.autopsy_id or "")
                experience = experiences.get(link.autopsy_id or "")
                if autopsy:
                    process_counts[autopsy.process_quality.value] += 1
                    outcome_counts[autopsy.outcome_quality.value] += 1
                    matrix[autopsy.process_outcome_class.value] += 1
                    is_loss = autopsy.execution_costs.net_pnl_rub < 0
                    autopsied_losses += int(is_loss)
                    if autopsy.primary_attribution is PrimaryAttribution.SYSTEMIC_MARKET_MOVE:
                        experience_counts["SYSTEMIC_MARKET_MOVE"] += 1
                        systemic_losses += int(is_loss)
                if experience:
                    experience_counts.update(item.value for item in experience.labels)
        coverage = Counter(
            item.entry_snapshot.source_coverage_state
            for item in eligible if item.entry_snapshot is not None
        )
        relevant_live = sum(bool(item.entry_snapshot and item.entry_snapshot.relevant_event_ids) for item in eligible)
        no_relevant_healthy = sum(
            bool(item.entry_snapshot and item.entry_snapshot.source_coverage_state == "FULL_CONFIGURED" and not item.entry_snapshot.relevant_event_ids)
            for item in eligible
        )
        wall = max(0, int((now - (experiment.sealed_at or experiment.created_at)).total_seconds()))
        audit = await self.repository.list_audit(experiment_id)
        live_seconds = self._runtime_live_seconds(audit, now)
        exclusion_counts = Counter(item.exclusion_reason.value for item in enrollments if item.exclusion_reason)
        milestones = tuple(item.completed_trades for item in await self.repository.list_milestones(experiment_id))
        hypothesis_outcomes = self._hypothesis_outcomes(
            min(len(results), len(completed_links)),
            experience_counts,
            systemic_losses,
            autopsied_losses,
        )
        values = {
            "experiment_id": experiment_id,
            "state": experiment.state,
            "as_of": now,
            "sample_warning": sample_warning(len(results)),
            "candidates": len(enrollments),
            "eligible": len(eligible),
            "enrolled": len(eligible),
            "excluded": len(enrollments) - len(eligible),
            "exclusion_reason_counts": dict(sorted(exclusion_counts.items())),
            "open_trades": sum(item.enrollment_id not in result_by_enrollment for item in eligible),
            "completed_trades": len(results),
            "result_rows": len(results),
            "autopsied_trades": len(completed_links),
            "autopsy_pending": sum(item.enrollment_id not in latest_links for item in eligible if item.enrollment_id in result_by_enrollment),
            "autopsy_failed": len(failed_links),
            "invalidated": sum(item.status is EnrollmentStatus.INVALIDATED for item in enrollments),
            "wins": len(wins), "losses": len(losses), "flats": len(pnls) - len(wins) - len(losses),
            "net_pnl_rub": total_net, "gross_pnl_rub": total_gross, "fees_rub": fees,
            "return_fraction": total_net / starting_equity_rub if starting_equity_rub else None,
            "return_percent": total_net / starting_equity_rub * Decimal("100") if starting_equity_rub else None,
            "return_pct": total_net / starting_equity_rub if starting_equity_rub else None,
            "net_expectancy_after_fees_rub": total_net / len(results) if results else None,
            "gross_expectancy_rub": total_gross / len(results) if results else None,
            "profit_factor": sum(wins, ZERO) / abs(sum(losses, ZERO)) if losses else None,
            "win_rate": Decimal(len(wins)) / len(results) if results else None,
            "average_win_rub": sum(wins, ZERO) / len(wins) if wins else None,
            "average_loss_rub": sum(losses, ZERO) / len(losses) if losses else None,
            "max_drawdown_pct": max_drawdown if results else None,
            "max_drawdown_fraction": max_drawdown if results else None,
            "max_drawdown_percent": max_drawdown * Decimal("100") if results else None,
            "turnover_rub": sum((item.turnover_rub for item in results), ZERO),
            "exposure_seconds": sum(item.holding_seconds for item in results) + sum(max(0, int((now - item.entry_time).total_seconds())) for item in eligible if item.enrollment_id not in result_by_enrollment),
            "exposure_ratio": None,
            "process_quality_counts": dict(sorted(process_counts.items())),
            "process_quality_rates": self._rates(process_counts, len(completed_links)),
            "outcome_counts": dict(sorted(outcome_counts.items())),
            "outcome_rates": self._rates(outcome_counts, len(completed_links)),
            "experience_counts": dict(sorted(experience_counts.items())),
            "experience_rates": self._rates(experience_counts, len(completed_links)),
            "process_outcome_matrix": dict(sorted(matrix.items())),
            "external_coverage_counts": dict(sorted(coverage.items())),
            "external_coverage_rates": self._rates(coverage, len(eligible)),
            "relevant_live_events": relevant_live,
            "backfilled_only_relevant_information": 0,
            "no_relevant_event_under_healthy_coverage": no_relevant_healthy,
            "insufficient_external_coverage": sum(
                item.entry_snapshot is None
                or item.entry_snapshot.source_coverage_state != "FULL_CONFIGURED"
                for item in eligible
            ),
            "runtime_wall_seconds": wall,
            "runtime_live_seconds": live_seconds,
            "runtime_offline_seconds": max(0, wall - live_seconds),
            "runtime_degraded_seconds": 0,
            "benchmark_returns": benchmark_returns or {"CASH": ZERO, "BTC_BUY_HOLD": None, "EQUAL_WEIGHT_UNIVERSE": None},
            "milestones_reached": milestones,
            "hypothesis_outcomes": hypothesis_outcomes,
            "coverage_limitations": (
                "CONFIGURED_SOURCE_SET_IS_SMALL_NOT_COMPREHENSIVE",
                "BENCHMARK_USES_FIRST_FULLY_CLOSED_1M_CANDLE_AFTER_SEAL",
                "DEGRADED_RUNTIME_IS_INCLUDED_IN_OFFLINE_SECONDS",
            ),
        }
        if self.integrity_service is not None:
            integrity = await self.integrity_service.snapshot(
                experiment_id, now=now, record_checkpoint=False
            )
            result_identities = {(item.enrollment_id, item.trade_id) for item in results}
            ledger_events = await self.integrity_service.repository.list_events(experiment_id)
            ledger_identities = self.integrity_service.authoritative_identities(ledger_events)
            if integrity.status is IntegrityStatus.CONSISTENT and ledger_identities != result_identities:
                values.update(
                    integrity_status=IntegrityStatus.INTEGRITY_ERROR_RESULT_LEDGER_MISMATCH.value,
                    authoritative_n=integrity.authoritative_n,
                    authoritative_n_computed_from=integrity.computed_from,
                    ledger_last_sequence=integrity.ledger_last_sequence,
                    ledger_fingerprint=integrity.ledger_fingerprint,
                )
            else:
                if integrity.status is IntegrityStatus.CONSISTENT:
                    integrity = await self.integrity_service.snapshot(experiment_id, now=now)
                values.update(
                    integrity_status=integrity.status.value,
                    authoritative_n=integrity.authoritative_n,
                    authoritative_n_computed_from=integrity.computed_from,
                    ledger_last_sequence=integrity.ledger_last_sequence,
                    ledger_fingerprint=integrity.ledger_fingerprint,
                )
            # Once the ledger contract is installed, N always means the ledger
            # definition. result_rows remains visible for mismatch forensics.
            values["completed_trades"] = integrity.authoritative_n
            values["sample_warning"] = sample_warning(integrity.authoritative_n)
        # Gross position-time can exceed wall time when positions overlap.  The
        # bounded ratio is the fraction of wall time with at least one trade;
        # without an interval union here, cap the conservative aggregate.
        values["exposure_ratio"] = min(Decimal("1"), Decimal(values["exposure_seconds"]) / wall) if wall else None
        return ForwardReport(**values, fingerprint=fingerprint(values))

    @staticmethod
    def _runtime_live_seconds(audit, now):
        starts = [item.occurred_at for item in audit if item.event_type is AuditEventType.RUNTIME_LIVE_STARTED]
        stops = [item.occurred_at for item in audit if item.event_type is AuditEventType.RUNTIME_OFFLINE_STARTED]
        total = 0
        for index, start in enumerate(starts):
            end = next((item for item in stops if item >= start and (index == len(starts) - 1 or item < starts[index + 1])), now)
            total += max(0, int((end - start).total_seconds()))
        return total

    @staticmethod
    def _rates(counts, denominator):
        return {
            key: Decimal(value) / denominator
            for key, value in sorted(counts.items())
        } if denominator else {}

    @staticmethod
    def _hypothesis_outcomes(sample, counts, systemic_losses, autopsied_losses):
        if sample < 30:
            return {key: HypothesisOutcome.INSUFFICIENT_SAMPLE for key in ("H1", "H2", "H3")}
        rates = {
            "H1": counts.get("LATE_ENTRY", 0) / sample,
            "H2": counts.get("FALSE_BREAKOUT", 0) / sample,
            "H3": systemic_losses / max(1, autopsied_losses),
        }
        return {
            key: HypothesisOutcome.SUPPORTS if value >= 0.5 else HypothesisOutcome.DOES_NOT_SUPPORT if value <= 0.2 else HypothesisOutcome.MIXED
            for key, value in rates.items()
        }

    async def dataset(self, experiment_id: str, *, generated_at: datetime) -> ForwardEvidenceDataset:
        enrollments = await self.repository.list_enrollments(experiment_id)
        results = {item.enrollment_id: item for item in await self.repository.list_results(experiment_id)}
        links = await self.repository.list_autopsy_links(experiment_id)
        latest = {}
        for item in links:
            if item.enrollment_id not in latest or item.attempt > latest[item.enrollment_id].attempt:
                latest[item.enrollment_id] = item
        items = tuple(
            ForwardEvidenceItem(
                enrollment=item,
                result=results.get(item.enrollment_id),
                autopsy_link=latest.get(item.enrollment_id),
                current_status=(
                    EnrollmentStatus.EXCLUDED if not item.eligible
                    else latest[item.enrollment_id].state if item.enrollment_id in latest
                    else EnrollmentStatus.READY_FOR_AUTOPSY if item.enrollment_id in results
                    else EnrollmentStatus.OPEN
                ),
            )
            for item in enrollments
        )
        payload = {"version": FORWARD_DATASET_VERSION, "experiment": experiment_id, "items": items}
        return ForwardEvidenceDataset(version=FORWARD_DATASET_VERSION, experiment_id=experiment_id, generated_at=_utc(generated_at), items=items, fingerprint=fingerprint(payload))

    async def record_runtime_state(
        self, experiment_id: str, *, live: bool, at: datetime, session_id: str | None = None
    ) -> None:
        experiment = await self._required_experiment(experiment_id)
        await self._audit(
            experiment,
            AuditEventType.RUNTIME_LIVE_STARTED if live else AuditEventType.RUNTIME_OFFLINE_STARTED,
            at,
            session_id,
            {"live": live},
        )

    async def _required_experiment(self, experiment_id: str) -> ForwardExperiment:
        value = await self.repository.latest_experiment(experiment_id)
        if value is None:
            raise ValueError("forward experiment not found")
        return value

    async def _audit(self, experiment, event_type, occurred_at, object_id, detail):
        payload = {"experiment": experiment.experiment_id, "event": event_type, "at": _utc(occurred_at), "object": object_id, "detail": detail}
        value = ForwardAuditEvent(
            audit_id=_id("forward-audit", payload), experiment_id=experiment.experiment_id,
            event_type=event_type, occurred_at=_utc(occurred_at), object_id=object_id,
            detail=detail, fingerprint=fingerprint(payload),
        )
        await self.repository.append_audit(value)
