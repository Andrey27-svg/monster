from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.decision.repository import DecisionRepository
from monster.forward.models import (
    CandidateOrigin,
    EnrollmentStatus,
    ExperimentState,
    ForwardEntrySnapshot,
    ForwardTradeCandidate,
    ForwardTradeEnrollment,
    ForwardTradeResult,
    SourceCoverageItem,
)
from monster.forward.service import ForwardValidationService
from monster.intelligence.models import HistoricalMode, SourceHealthState
from monster.intelligence.service import IntelligenceService
from monster.paper.models import PaperAction, PaperFill, PositionState, PositionStatus
from monster.paper.repository import PaperRepository
from monster.regime.repository import RegimeShockRepository
from monster.risk.service import RiskRepository
from monster.runtime.models import RuntimeState
from monster.runtime.service import RuntimeLifecycleService


logger = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("ca59b47f-0358-42da-8d4e-73a948e7c5cb")
ZERO = Decimal("0")


def _id(kind: str, value: object) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{kind}:{fingerprint(value)}"))


def _origin(fill: PaperFill, environment: str) -> CandidateOrigin:
    source = fill.execution_data_source.upper()
    if "HISTORICAL" in source or "REPLAY" in source:
        return CandidateOrigin.REPLAY
    if environment.lower() == "test":
        return CandidateOrigin.MANUAL_TEST
    return CandidateOrigin.LIVE_RUNTIME


class ForwardEntrySnapshotFactory:
    """Builds an entry-known-only snapshot from immutable upstream records."""

    def __init__(
        self,
        decisions: DecisionRepository,
        risks: RiskRepository,
        *,
        component_fingerprints: dict[str, str],
        runtime: RuntimeLifecycleService | None = None,
        regime: RegimeShockRepository | None = None,
        cross_repository=None,
        intelligence: IntelligenceService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.decisions = decisions
        self.risks = risks
        self.component_fingerprints = component_fingerprints
        self.runtime = runtime
        self.regime = regime
        self.cross_repository = cross_repository
        self.intelligence = intelligence
        self.clock = clock or (lambda: datetime.now(UTC))

    async def candidate(
        self,
        fill: PaperFill,
        *,
        environment: str,
        observed_at: datetime | None = None,
    ) -> tuple[ForwardTradeCandidate, ForwardEntrySnapshot | None]:
        observed = (observed_at or self.clock()).astimezone(UTC)
        decision_record = await self.decisions.get(fill.account_id, fill.command_id)
        decision = decision_record.decision if decision_record is not None else None
        risk = await self.risks.get_by_intent(fill.account_id, fill.command_id)
        payload = {
            "account": fill.account_id,
            "transaction": fill.transaction_id,
            "command": fill.command_id,
            "position": fill.position_id,
        }
        candidate = ForwardTradeCandidate(
            candidate_id=_id("candidate", payload),
            account_id=fill.account_id,
            trade_id=fill.position_id or f"rejected:{fill.transaction_id}",
            thesis_id=(decision.thesis_id if decision is not None else None),
            intent_id=(risk.intent_id if risk is not None else fill.command_id),
            command_id=fill.command_id,
            transaction_id=fill.transaction_id,
            symbol=fill.symbol,
            entry_time=fill.timestamp,
            origin=_origin(fill, environment),
            execution_data_source=fill.execution_data_source,
            decision_version=(decision.decision_version if decision is not None else None),
            decision_execution_status=(decision_record.execution_status if decision_record is not None else None),
            risk_status=(risk.status.value if risk is not None else None),
            risk_reservation_status=(risk.reservation_status.value if risk is not None else None),
            observed_at=observed,
            fingerprint=fingerprint(payload),
        )
        if decision is None or decision_record is None or risk is None or fill.position_id is None:
            return candidate, None
        snapshot = await self._snapshot(fill, decision_record, risk, observed)
        return candidate, snapshot

    async def _snapshot(self, fill, decision_record, risk, captured_at):
        decision = decision_record.decision
        # Decision input is immutable and was materialized before execution.
        # Its as_of is therefore the strict no-look-ahead boundary.
        as_of = decision.as_of.astimezone(UTC)
        quality_issues: list[str] = []
        regime_observation = None
        if self.regime is not None:
            try:
                values = await self.regime.history(
                    start_time=as_of - timedelta(days=1), end_time=as_of, limit=1000
                )
                regime_observation = values[-1] if values else None
            except Exception as exc:
                quality_issues.append(f"REGIME_UNAVAILABLE:{type(exc).__name__}")
        cross = None
        if self.cross_repository is not None:
            try:
                values = await self.cross_repository.history(
                    symbol=fill.symbol,
                    start_time=as_of - timedelta(days=1),
                    end_time=as_of,
                    limit=1000,
                )
                cross = values[-1] if values else None
            except Exception as exc:
                quality_issues.append(f"CROSS_EXCHANGE_UNAVAILABLE:{type(exc).__name__}")
        intelligence_fingerprint = None
        known_event_ids: tuple[str, ...] = ()
        relevant_event_ids: tuple[str, ...] = ()
        known_claim_ids: tuple[str, ...] = ()
        coverage: tuple[SourceCoverageItem, ...] = ()
        coverage_state = "UNAVAILABLE"
        if self.intelligence is not None:
            try:
                intelligence = await self.intelligence.snapshot(
                    as_of=as_of, mode=HistoricalMode.MONSTER_KNOWN_AT_TIME
                )
                intelligence_fingerprint = intelligence.fingerprint
                known_event_ids = tuple(sorted(item.event_id for item in intelligence.events))
                base_asset = fill.symbol.value.split("/", 1)[0]
                relevant_event_ids = tuple(sorted(
                    item.event_id for item in intelligence.events
                    if (
                        fill.symbol.value in getattr(item, "affected_symbols", ())
                        or base_asset in getattr(item, "affected_symbols", ())
                        or getattr(getattr(item, "affected_scope", None), "value", None)
                        in {"MARKET_WIDE", "MACRO", "EXCHANGE"}
                    )
                ))
                known_claim_ids = tuple(sorted(item.claim_id for item in intelligence.claims))
                # Collector health is mutable operational state.  On recovery only
                # a row whose own check time was already known by the fill boundary
                # is admissible; a current post-entry health row must not be
                # back-projected into the entry snapshot.
                admissible_health = tuple(
                    item for item in intelligence.source_health
                    if item.checked_at <= fill.timestamp
                )
                coverage = tuple(
                    SourceCoverageItem(
                        source_id=item.source_id,
                        state=item.state.value,
                        checked_at=item.checked_at,
                        last_successful_poll=(
                            item.last_successful_poll
                            if item.last_successful_poll is None or item.last_successful_poll <= fill.timestamp
                            else None
                        ),
                    )
                    for item in sorted(admissible_health, key=lambda row: row.source_id)
                )
                registry = getattr(self.intelligence, "registry", None)
                expected_sources = (
                    len(registry.list(enabled_only=True)) if registry is not None else len(coverage)
                )
                if coverage and len(coverage) == expected_sources:
                    coverage_state = (
                        "FULL_CONFIGURED"
                        if all(item.state == SourceHealthState.HEALTHY.value for item in coverage)
                        else "DEGRADED"
                    )
                elif intelligence.source_health:
                    quality_issues.append("HISTORICAL_SOURCE_HEALTH_INCOMPLETE")
            except Exception as exc:
                quality_issues.append(f"INTELLIGENCE_UNAVAILABLE:{type(exc).__name__}")
        regime_fp = regime_observation.observation_fingerprint if regime_observation else None
        cross_fp = cross.snapshot_fingerprint if cross else None
        identity = {
            "trade_id": fill.position_id,
            "as_of": as_of,
            "decision_input": decision.input_fingerprint,
            "risk": risk.risk_decision_id,
            "regime": regime_fp,
            "cross": cross_fp,
            "intelligence": intelligence_fingerprint,
            "components": self.component_fingerprints,
        }
        return ForwardEntrySnapshot(
            snapshot_id=_id("entry-snapshot", identity),
            as_of=as_of,
            captured_at=captured_at,
            recovered_after_entry=captured_at > fill.timestamp + timedelta(seconds=1),
            symbol=fill.symbol,
            entry_price=fill.execution_price_usdt,
            feature_snapshot=decision.input_snapshot.feature_snapshot.model_dump(mode="json"),
            scanner_snapshot=decision.input_snapshot.scan_result.model_dump(mode="json"),
            decision_id=decision.decision_id,
            decision_version=decision.decision_version,
            decision_input_fingerprint=decision.input_fingerprint,
            decision_reasons=decision.reason_codes,
            risk_decision_id=risk.risk_decision_id,
            risk_version=risk.policy_version,
            risk_status=risk.status.value,
            approved_notional_rub=risk.approved_notional_rub,
            regime_state=(regime_observation.regime.regime.value if regime_observation else None),
            shock_state=(regime_observation.shock.state.value if regime_observation else None),
            regime_observation_fingerprint=regime_fp,
            cross_exchange_fingerprint=cross_fp,
            cross_exchange_state=(cross.consensus_state.value if cross else None),
            intelligence_snapshot_fingerprint=intelligence_fingerprint,
            known_event_ids=known_event_ids,
            relevant_event_ids=relevant_event_ids,
            known_claim_ids=known_claim_ids,
            source_coverage=coverage,
            source_coverage_state=coverage_state,
            data_quality={
                "feature": decision.input_snapshot.feature_snapshot.data_quality.model_dump(mode="json"),
                "decision_created_at": decision_record.created_at.isoformat(),
                "entry_fill_status": fill.fill_status,
                "capture_runtime_state": self.runtime.state.value if self.runtime else "UNKNOWN",
                "issues": tuple(quality_issues),
            },
            # A risk-controlled live fill can only be authorized while the
            # durable runtime gate is LIVE. Recovery may capture this snapshot
            # later while the current process is RECONCILING; do not rewrite
            # the historical entry state with that recovery state.
            runtime_state="LIVE",
            component_fingerprints=dict(sorted(self.component_fingerprints.items())),
            fingerprint=fingerprint(identity),
        )


AutopsyRunner = Callable[[ForwardTradeEnrollment, PositionState, datetime], Awaitable[tuple[str, str]]]


class ForwardCollectionCoordinator:
    """Bounded observational reconciler; it cannot place or close orders."""

    def __init__(
        self,
        service: ForwardValidationService,
        paper: PaperRepository,
        snapshots: ForwardEntrySnapshotFactory,
        *,
        current_config_fingerprint: Callable[[], str],
        environment: str,
        poll_interval_seconds: float = 5.0,
        scan_limit: int = 1000,
        autopsy_runner: AutopsyRunner | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.service = service
        self.paper = paper
        self.snapshots = snapshots
        self.current_config_fingerprint = current_config_fingerprint
        self.environment = environment
        self.poll_interval_seconds = poll_interval_seconds
        self.scan_limit = scan_limit
        self.autopsy_runner = autopsy_runner
        self.clock = clock or (lambda: datetime.now(UTC))
        self._stop = asyncio.Event()
        self._runtime_states: dict[str, bool] = {}

    async def scan_once(self) -> dict[str, int]:
        counts = {"experiments": 0, "candidates": 0, "enrolled": 0, "closed": 0, "autopsied": 0, "failures": 0}
        experiments = [
            item for item in await self.service.repository.list_experiments()
            if item.state is ExperimentState.COLLECTING
        ]
        fills = (await self.paper.list_fills())[-self.scan_limit :]
        positions = {item.position_id: item for item in await self.paper.list_positions()}
        now = self.clock().astimezone(UTC)
        for experiment in experiments:
            counts["experiments"] += 1
            runtime_live = bool(
                self.snapshots.runtime
                and self.snapshots.runtime.state is RuntimeState.LIVE
            )
            if self._runtime_states.get(experiment.experiment_id) is not runtime_live:
                await self.service.record_runtime_state(
                    experiment.experiment_id,
                    live=runtime_live,
                    at=now,
                    session_id=(self.snapshots.runtime.session_id if self.snapshots.runtime else None),
                )
                self._runtime_states[experiment.experiment_id] = runtime_live
            current = self.current_config_fingerprint()
            if current != experiment.config_fingerprint:
                await self.service.transition(experiment.experiment_id, ExperimentState.PAUSED, at=now)
                counts["failures"] += 1
                continue
            for fill in fills:
                if fill.action is not PaperAction.OPEN_LONG or fill.timestamp < experiment.created_at:
                    continue
                counts["candidates"] += 1
                candidate, snapshot = await self.snapshots.candidate(
                    fill, environment=self.environment, observed_at=now
                )
                enrollment = await self.service.enroll_candidate(
                    experiment.experiment_id,
                    candidate,
                    snapshot,
                    current_config_fingerprint=current,
                )
                if enrollment.eligible:
                    counts["enrolled"] += 1
            enrollments = await self.service.repository.list_enrollments(experiment.experiment_id)
            links = await self.service.repository.list_autopsy_links(experiment.experiment_id)
            latest_links = {}
            for link in links:
                if link.enrollment_id not in latest_links or link.attempt > latest_links[link.enrollment_id].attempt:
                    latest_links[link.enrollment_id] = link
            for enrollment in (item for item in enrollments if item.eligible):
                position = positions.get(enrollment.trade_id)
                if position is None or position.status is not PositionStatus.CLOSED:
                    continue
                result = await self.service.repository.get_result(enrollment.enrollment_id)
                if result is None:
                    result = self._result(enrollment, position, fills, now)
                    await self.service.save_result(enrollment, result)
                    counts["closed"] += 1
                prior = latest_links.get(enrollment.enrollment_id)
                if prior is not None and prior.state is EnrollmentStatus.AUTOPSY_COMPLETE:
                    continue
                if self.autopsy_runner is None:
                    continue
                attempt = (prior.attempt if prior else 0) + 1
                try:
                    autopsy_id, experience_id = await self.autopsy_runner(enrollment, position, now)
                    await self.service.record_autopsy(
                        enrollment, at=now, attempt=attempt,
                        autopsy_id=autopsy_id, experience_id=experience_id,
                    )
                    counts["autopsied"] += 1
                except Exception as exc:  # evidence failure is auditable and retryable
                    logger.exception("Forward trade autopsy failed", extra={"trade_id": enrollment.trade_id})
                    await self.service.record_autopsy(enrollment, at=now, attempt=attempt, error=exc)
                    counts["failures"] += 1
            await self.service.update_milestones(experiment.experiment_id, at=now)
        return counts

    @staticmethod
    def _result(enrollment, position, all_fills, created_at):
        fills = tuple(item for item in all_fills if item.position_id == position.position_id)
        closing = tuple(item for item in fills if item.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE})
        exit_time = max((item.timestamp for item in closing), default=position.closed_at)
        if exit_time is None:
            raise ValueError("closed paper position has no exit time")
        open_fill = min((item for item in fills if item.action is PaperAction.OPEN_LONG), key=lambda item: item.timestamp)
        fees = sum((item.fee_rub for item in fills), ZERO)
        gross = position.realized_pnl
        turnover = sum((item.execution_price_usdt * item.quantity * item.rub_per_usdt for item in fills), ZERO)
        financial = {
            "gross": gross, "fees": fees, "net": gross - fees,
            "fills": tuple(item.transaction_id for item in fills),
        }
        position_payload = position.model_dump(mode="python")
        payload = {
            "enrollment": enrollment.enrollment_id,
            "trade": position.position_id,
            "exit": exit_time,
            "financial": financial,
        }
        return ForwardTradeResult(
            result_id=_id("result", payload),
            enrollment_id=enrollment.enrollment_id,
            experiment_id=enrollment.experiment_id,
            trade_id=position.position_id,
            exit_time=exit_time,
            exit_reason=closing[-1].action.value if closing else "CLOSED",
            fill_transaction_ids=tuple(item.transaction_id for item in fills),
            gross_pnl_rub=gross,
            fees_rub=fees,
            net_pnl_rub=gross - fees,
            holding_seconds=max(0, int((exit_time - open_fill.timestamp).total_seconds())),
            initial_notional_rub=position.initial_notional,
            turnover_rub=turnover,
            financial_fingerprint=fingerprint(financial),
            position_fingerprint=fingerprint(position_payload),
            created_at=created_at,
            fingerprint=fingerprint(payload),
        )

    async def run(self) -> None:
        self._stop.clear()
        while not self._stop.is_set():
            try:
                await self.scan_once()
            except Exception:
                logger.exception("Forward collection reconciliation failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval_seconds)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()
