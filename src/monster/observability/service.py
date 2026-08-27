from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from monster.forward.models import ExperimentState
from monster.forward.repository import ForwardRepository
from monster.observability.models import (
    FunnelDecisionEvent,
    FunnelSnapshot,
    FunnelWindow,
    MetricAvailability,
    PipelineVerdict,
    RejectionReasonMetric,
    StageMetric,
    SymbolRejections,
    WatchdogInput,
    WatchdogSnapshot,
)
from monster.observability.repository import FunnelEventRepository


logger = logging.getLogger(__name__)

WINDOWS = {
    "last_1h": timedelta(hours=1),
    "last_6h": timedelta(hours=6),
    "last_24h": timedelta(hours=24),
}

CONFIRMATION_REASONS = frozenset({
    "momentum_confirmed",
    "trend_confirmed",
    "volume_confirmed",
    "volatility_acceptable",
    "rsi_acceptable",
    "entry_structure_acceptable",
})
REJECTION_REASONS = frozenset({
    "feature_data_unavailable",
    "feature_data_stale",
    "scanner_unavailable",
    "market_data_stale",
    "final_step_no_entry",
    "scanner_below_entry_state",
    "momentum_not_confirmed",
    "negative_direction",
    "trend_not_confirmed",
    "volume_not_confirmed",
    "volatility_too_high",
    "rsi_extreme",
    "entry_structure_poor",
    "insufficient_confirmations",
    "invalid_market_stop",
    "risk_rejected",
    "execution_failed",
})


def _available(value: int, source: str) -> StageMetric:
    return StageMetric(
        value=value,
        availability=MetricAvailability.AVAILABLE,
        source=source,
    )


def _unavailable(source: str) -> StageMetric:
    return StageMetric(
        value=None,
        availability=MetricAvailability.NOT_AVAILABLE,
        source=source,
    )


def _near_miss(event: FunnelDecisionEvent) -> bool:
    """Exactly 4/6 existing baseline-v1 confirmations, diagnostics only."""
    if "scanner_candidate" not in event.reason_codes or event.action == "OPEN_LONG":
        return False
    return len(CONFIRMATION_REASONS.intersection(event.reason_codes)) == 4


def _reason_metrics(
    events: tuple[FunnelDecisionEvent, ...],
) -> tuple[tuple[RejectionReasonMetric, ...], tuple[SymbolRejections, ...]]:
    total = len(events)
    counts: Counter[str] = Counter()
    by_symbol: dict[str, Counter[str]] = defaultdict(Counter)
    symbol_totals: Counter[str] = Counter()
    for event in events:
        symbol_totals[event.symbol] += 1
        reasons = REJECTION_REASONS.intersection(event.reason_codes)
        if event.risk_status == "REJECTED":
            reasons = set(reasons) | {"risk_rejected"}
        if event.execution_status == "EXECUTION_FAILED":
            reasons = set(reasons) | {"execution_failed"}
        for reason in reasons:
            counts[reason] += 1
            by_symbol[event.symbol][reason] += 1

    def values(counter: Counter[str], denominator: int):
        return tuple(
            RejectionReasonMetric(
                reason_code=reason,
                count=count,
                percentage_of_evaluations=(count * 100.0 / denominator if denominator else 0.0),
            )
            for reason, count in sorted(
                counter.items(), key=lambda item: (-item[1], item[0])
            )
        )

    return values(counts, total), tuple(
        SymbolRejections(
            symbol=symbol,
            evaluated=symbol_totals[symbol],
            reasons=values(by_symbol[symbol], symbol_totals[symbol]),
        )
        for symbol in sorted(symbol_totals)
    )


class DecisionFunnelService:
    """Read-only aggregation over financial audit and forward evidence."""

    def __init__(
        self,
        events: FunnelEventRepository,
        forward: ForwardRepository,
    ) -> None:
        self.events = events
        self.forward = forward

    async def snapshot(
        self,
        *,
        now: datetime,
        runtime_started_at: datetime | None,
        selected_window: str = "last_6h",
    ) -> FunnelSnapshot:
        now = now.astimezone(UTC)
        if selected_window not in {"current_session", *WINDOWS}:
            raise ValueError(f"unsupported funnel window: {selected_window}")
        warnings: list[str] = []
        experiments = []
        try:
            experiments = await self.forward.list_experiments()
        except Exception:
            logger.warning("Forward diagnostics unavailable", exc_info=True)
            warnings.append("diagnostics_unavailable:forward_repository")
        active = [
            item for item in experiments
            if item.state in {
                ExperimentState.SEALED,
                ExperimentState.COLLECTING,
                ExperimentState.PAUSED,
            }
        ]
        experiment = max(
            active or experiments,
            key=lambda item: (item.created_at, item.experiment_id),
            default=None,
        )
        account_id = experiment.account_id if experiment else None
        start_candidates = [now - timedelta(hours=24)]
        if runtime_started_at is not None:
            start_candidates.append(runtime_started_at.astimezone(UTC))
        query_start = min(start_candidates)
        event_values: tuple[FunnelDecisionEvent, ...] | None = None
        if account_id is not None:
            try:
                event_values = await self.events.list_events(
                    account_id,
                    start_at=query_start,
                    end_at=now,
                )
                # A repository may expose an outcome that was appended after a
                # historical diagnostic `now`. Strip it at the projection boundary.
                event_values = tuple(
                    item.model_copy(
                        update={
                            "risk_status": None,
                            "paper_transaction_id": None,
                            "outcome_at": None,
                            "execution_status": (
                                "PENDING" if item.action == "OPEN_LONG"
                                else item.execution_status
                            ),
                        }
                    )
                    if item.outcome_at is not None and item.outcome_at > now
                    else item
                    for item in event_values
                )
            except Exception:
                logger.warning("Decision funnel diagnostics unavailable", exc_info=True)
                warnings.append("diagnostics_unavailable:decision_audit")

        enrollments = results = None
        if experiment is not None:
            try:
                enrollments = await self.forward.list_enrollments(experiment.experiment_id)
                results = await self.forward.list_results(experiment.experiment_id)
            except Exception:
                logger.warning("Forward funnel diagnostics unavailable", exc_info=True)
                warnings.append("diagnostics_unavailable:forward_events")

        bounds: dict[str, datetime | None] = {
            "current_session": (
                runtime_started_at.astimezone(UTC)
                if runtime_started_at is not None else None
            ),
            **{name: now - delta for name, delta in WINDOWS.items()},
        }
        windows = {
            name: self._window(
                name=name,
                start_at=start_at,
                end_at=now,
                events=event_values,
                enrollments=enrollments,
                results=results,
            )
            for name, start_at in bounds.items()
        }
        all_events = event_values or ()
        eligible = [item for item in (enrollments or ()) if item.eligible]
        diagnostics_available = event_values is not None and enrollments is not None
        return FunnelSnapshot(
            generated_at=now,
            experiment_id=experiment.experiment_id if experiment else None,
            experiment_state=experiment.state.value if experiment else None,
            account_id=account_id,
            experiment_completed_trades=(len(results) if results is not None else None),
            selected_window=selected_window,
            windows=windows,
            last_market_evaluation_at=max(
                (item.timestamp for item in all_events), default=None
            ),
            last_scanner_evaluation_at=max(
                (item.timestamp for item in all_events), default=None
            ),
            last_decision_evaluation_at=max(
                (item.timestamp for item in all_events), default=None
            ),
            last_risk_evaluation_at=max(
                (item.outcome_at or item.timestamp for item in all_events if item.risk_status),
                default=None,
            ),
            last_candidate_at=max(
                (item.timestamp for item in all_events if item.action == "OPEN_LONG"),
                default=None,
            ),
            last_paper_open_at=max(
                (item.outcome_at or item.timestamp for item in all_events if item.paper_transaction_id),
                default=None,
            ),
            last_forward_enrollment_at=max(
                (item.enrolled_at for item in eligible), default=None
            ),
            last_completed_forward_trade_at=max(
                (item.exit_time for item in (results or ())), default=None
            ),
            diagnostics_available=diagnostics_available,
            warnings=tuple(dict.fromkeys(warnings)),
        )

    @staticmethod
    def _window(
        *,
        name: str,
        start_at: datetime | None,
        end_at: datetime,
        events: tuple[FunnelDecisionEvent, ...] | None,
        enrollments,
        results,
    ) -> FunnelWindow:
        unavailable = start_at is None or events is None
        selected = tuple(
            item for item in (events or ())
            if start_at is not None and start_at <= item.timestamp <= end_at
        )
        source = "decision_audits+decision_audit_outcomes"
        if unavailable:
            event_metric = lambda _value: _unavailable(source)
        else:
            event_metric = lambda value: _available(value, source)
        scanner_candidates = [
            item for item in selected if "scanner_candidate" in item.reason_codes
        ]
        open_candidates = [item for item in selected if item.action == "OPEN_LONG"]
        risk = [item for item in selected if item.risk_status is not None]
        attempts = [
            item for item in open_candidates
            if item.risk_status in {"APPROVED", "REDUCED"}
        ]
        opened = [item for item in open_candidates if item.paper_transaction_id]
        top, symbols = _reason_metrics(selected)

        forward_available = start_at is not None and enrollments is not None
        selected_enrollments = [
            item for item in (enrollments or ())
            if start_at is not None and start_at <= item.enrolled_at <= end_at
        ]
        eligible = [item for item in selected_enrollments if item.eligible]
        result_available = start_at is not None and results is not None
        selected_results = [
            item for item in (results or ())
            if start_at is not None and start_at <= item.exit_time <= end_at
        ]
        return FunnelWindow(
            name=name,
            start_at=start_at,
            end_at=end_at,
            # Each persisted decision has an immutable normalized market input and scan.
            # These are audited observations, not a count of every Feature/Scanner API call.
            market_evaluations=event_metric(len(selected)),
            scanner_evaluations=event_metric(len(selected)),
            scanner_interesting=event_metric(len(scanner_candidates)),
            decision_evaluations=event_metric(len(selected)),
            near_misses=event_metric(sum(_near_miss(item) for item in selected)),
            open_long_candidates=event_metric(len(open_candidates)),
            risk_evaluated=event_metric(len(risk)),
            risk_approved=event_metric(sum(item.risk_status == "APPROVED" for item in risk)),
            risk_reduced=event_metric(sum(item.risk_status == "REDUCED" for item in risk)),
            risk_rejected=event_metric(sum(item.risk_status == "REJECTED" for item in risk)),
            paper_order_attempts=event_metric(len(attempts)),
            paper_opened=event_metric(len(opened)),
            forward_eligible=(
                _available(len(eligible), "forward_trade_enrollments")
                if forward_available else _unavailable("forward_trade_enrollments")
            ),
            forward_enrolled=(
                _available(len(eligible), "forward_trade_enrollments")
                if forward_available else _unavailable("forward_trade_enrollments")
            ),
            completed=(
                _available(len(selected_results), "forward_trade_results")
                if result_available else _unavailable("forward_trade_results")
            ),
            top_rejection_reasons=top if not unavailable else (),
            rejection_reasons_by_symbol=symbols if not unavailable else (),
        )


def build_watchdog(
    funnel: FunnelSnapshot,
    health: WatchdogInput,
) -> WatchdogSnapshot:
    """Deterministic technical-liveness verdict; absence of signals is not a stall."""
    now = health.now.astimezone(UTC)
    selected = funnel.windows[funnel.selected_window]
    completed = funnel.experiment_completed_trades
    last_decision = funnel.last_decision_evaluation_at
    uptime = (
        (now - health.runtime_started_at.astimezone(UTC)).total_seconds()
        if health.runtime_started_at is not None else None
    )
    decision_age = (
        (now - last_decision).total_seconds() if last_decision is not None else None
    )

    statuses = {
        "runtime": health.runtime_state or "UNKNOWN",
        "database": "OK" if health.database_healthy is True else "FAIL" if health.database_healthy is False else "UNKNOWN",
        "market": "ACTIVE" if health.market_connected is True else "DISCONNECTED" if health.market_connected is False else "UNKNOWN",
        "candles": "FRESH" if health.candles_fresh is True else "STALE" if health.candles_fresh is False else "UNKNOWN",
        "features": "FRESH" if health.features_fresh is True else "STALE" if health.features_fresh is False else "UNKNOWN",
        "scanner": "ACTIVE" if last_decision is not None else "AVAILABLE" if health.scanner_available else "UNKNOWN",
        "decision_engine": (
            "STOPPED"
            if health.decision_component_running is False
            else "ACTIVE"
            if decision_age is not None and decision_age <= health.decision_stall_seconds
            else "IDLE"
        ),
        "risk_engine": "ACTIVE" if funnel.last_risk_evaluation_at is not None else "IDLE" if health.risk_reachable else "UNAVAILABLE",
        "forward_enrollment": "AVAILABLE" if health.forward_enrollment_available else "UNAVAILABLE",
    }

    missing = any(value is None for value in (
        health.database_healthy,
        health.market_connected,
        health.candles_fresh,
        health.features_fresh,
        health.runtime_started_at,
    ))
    degraded_reasons = []
    if health.runtime_state != "LIVE":
        degraded_reasons.append(f"runtime_not_live:{health.runtime_state or 'UNKNOWN'}")
    if health.database_healthy is False:
        degraded_reasons.append("database_unavailable")
    if health.market_connected is False:
        degraded_reasons.append("market_disconnected")
    if health.candles_fresh is False:
        degraded_reasons.append("stale_candles")
    if health.features_fresh is False:
        degraded_reasons.append("stale_features")
    if funnel.experiment_state != "COLLECTING":
        degraded_reasons.append(
            f"experiment_not_collecting:{funnel.experiment_state or 'UNKNOWN'}"
        )
    degraded_reasons.extend(health.blocking_warnings)

    if missing or not funnel.diagnostics_available:
        verdict = PipelineVerdict.INSUFFICIENT_DATA
        code = "DIAGNOSTIC_INPUT_INCOMPLETE"
        explanation = "Insufficient durable health or audit evidence to classify pipeline liveness."
    elif degraded_reasons:
        verdict = PipelineVerdict.DEGRADED
        code = "BLOCKING_DEPENDENCY_DEGRADED"
        explanation = "One or more dependencies required for analytical operation are degraded."
    elif health.decision_component_wired is False:
        if uptime is not None and uptime > health.startup_grace_seconds:
            verdict = PipelineVerdict.PIPELINE_STALLED
            code = "DECISION_RUNTIME_NOT_WIRED"
            explanation = (
                "Market analytics are healthy, but no live Decision coordinator is wired into "
                "the runtime; the absence of candidates is technical, not evidence that the "
                "baseline rejected current conditions."
            )
        else:
            verdict = PipelineVerdict.INSUFFICIENT_DATA
            code = "STARTUP_GRACE"
            explanation = "Runtime is still within the liveness startup grace period."
    elif health.decision_component_running is False:
        verdict = PipelineVerdict.PIPELINE_STALLED
        code = "DECISION_RUNTIME_STOPPED"
        explanation = "The configured live Decision coordinator is not running."
    elif health.scanner_available is False:
        verdict = PipelineVerdict.PIPELINE_STALLED
        code = "SCANNER_UNAVAILABLE"
        explanation = "Scanner is unavailable while upstream market analytics are healthy."
    elif last_decision is None:
        if uptime is not None and uptime > health.startup_grace_seconds:
            verdict = PipelineVerdict.PIPELINE_STALLED
            code = "NO_DECISION_EVALUATIONS"
            explanation = "No Decision evaluation was audited after the startup grace period."
        else:
            verdict = PipelineVerdict.PIPELINE_IDLE_EXPECTED
            code = "STARTUP_IDLE"
            explanation = "No Decision evaluation yet; runtime remains inside startup grace."
    elif decision_age is not None and decision_age > health.decision_stall_seconds:
        verdict = PipelineVerdict.PIPELINE_STALLED
        code = "DECISION_EVALUATION_STALE"
        explanation = (
            f"Decision Engine has not evaluated the account for {decision_age:.0f} seconds "
            "while market and features are fresh."
        )
    else:
        verdict = PipelineVerdict.PIPELINE_ACTIVE
        if funnel.last_candidate_at is None:
            code = "NO_ENTRY_CONDITIONS"
            explanation = (
                "Monster is evaluating the market normally; no OPEN_LONG candidate has "
                "passed the existing baseline rules."
            )
        else:
            code = "CANDIDATE_FLOW_OBSERVED"
            explanation = "Recent Decision activity and at least one OPEN_LONG candidate are observed."

    return WatchdogSnapshot(
        generated_at=now,
        experiment_state=funnel.experiment_state,
        completed_trades=completed,
        runtime=statuses["runtime"],
        database=statuses["database"],
        market=statuses["market"],
        candles=statuses["candles"],
        features=statuses["features"],
        scanner=statuses["scanner"],
        decision_engine=statuses["decision_engine"],
        risk_engine=statuses["risk_engine"],
        forward_enrollment=statuses["forward_enrollment"],
        verdict=verdict,
        explanation=explanation,
        diagnosis_code=code,
        last_decision_evaluation_at=last_decision,
        last_candidate_at=funnel.last_candidate_at,
        blocking_warnings=tuple(degraded_reasons),
        diagnostics_warnings=funnel.warnings,
    )
