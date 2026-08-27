from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.decision.policy import BaselineDecisionPolicy
from monster.observability.models import FunnelDecisionEvent
from monster.observability.repository import InMemoryFunnelEventRepository
from monster.observability.service import DecisionFunnelService
from tests.decision.helpers import make_context
from tests.forward.test_service import (
    candidate,
    collecting_service,
    result,
    snapshot as entry_snapshot,
)


NOW = datetime(2026, 8, 11, 16, 0, tzinfo=UTC)
CONFIRMED = (
    "momentum_confirmed",
    "trend_confirmed",
    "volume_confirmed",
    "volatility_acceptable",
    "rsi_acceptable",
    "entry_structure_acceptable",
)


def event(
    age_minutes: int = 1,
    *,
    symbol: str = "BTC/USDT",
    action: str = "NO_ACTION",
    reasons: tuple[str, ...] = ("scanner_below_entry_state",),
    risk: str | None = None,
    execution: str = "NOT_EXECUTABLE",
    paper: str | None = None,
) -> FunnelDecisionEvent:
    timestamp = NOW - timedelta(minutes=age_minutes)
    return FunnelDecisionEvent(
        timestamp=timestamp,
        symbol=symbol,
        action=action,
        confidence=Decimal("0.5"),
        reason_codes=reasons,
        risk_status=risk,
        execution_status=execution,
        paper_transaction_id=paper,
        outcome_at=timestamp + timedelta(seconds=1) if risk else None,
    )


async def service_with(*events):
    _, forward, _ = await collecting_service()
    return DecisionFunnelService(InMemoryFunnelEventRepository(tuple(events)), forward)


@pytest.mark.asyncio
async def test_active_pipeline_with_zero_candidates_and_scanner_produces_nothing():
    service = await service_with(event())
    value = await service.snapshot(
        now=NOW,
        runtime_started_at=NOW - timedelta(hours=2),
    )
    window = value.windows["last_6h"]
    assert window.decision_evaluations.value == 1
    assert window.scanner_interesting.value == 0
    assert window.open_long_candidates.value == 0
    assert value.last_decision_evaluation_at == NOW - timedelta(minutes=1)


@pytest.mark.asyncio
async def test_active_pipeline_candidate_risk_and_paper_open():
    value = await (await service_with(event(
        action="OPEN_LONG",
        reasons=("scanner_candidate", *CONFIRMED, "open_baseline_long"),
        risk="APPROVED",
        execution="EXECUTED",
        paper="paper-1",
    ))).snapshot(now=NOW, runtime_started_at=NOW - timedelta(hours=2))
    window = value.windows["last_6h"]
    assert window.open_long_candidates.value == 1
    assert window.risk_evaluated.value == window.risk_approved.value == 1
    assert window.paper_order_attempts.value == window.paper_opened.value == 1
    assert value.last_candidate_at is not None


@pytest.mark.asyncio
async def test_near_miss_is_exactly_four_of_six_existing_confirmations():
    service = await service_with(
        event(action="WATCH", reasons=("scanner_candidate", *CONFIRMED[:4], "insufficient_confirmations")),
        event(2, action="WATCH", reasons=("scanner_candidate", *CONFIRMED[:3], "insufficient_confirmations")),
        event(3, action="OPEN_LONG", reasons=("scanner_candidate", *CONFIRMED[:4])),
    )
    value = await service.snapshot(now=NOW, runtime_started_at=NOW - timedelta(hours=2))
    assert value.windows["last_6h"].near_misses.value == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", (
    "feature_data_unavailable", "feature_data_stale", "scanner_unavailable",
    "market_data_stale", "final_step_no_entry", "scanner_below_entry_state",
    "momentum_not_confirmed", "negative_direction", "trend_not_confirmed",
    "volume_not_confirmed", "volatility_too_high", "rsi_extreme",
    "entry_structure_poor", "insufficient_confirmations", "invalid_market_stop",
))
async def test_each_existing_baseline_rejection_reason_is_counted(reason):
    value = await (await service_with(event(reasons=(reason,)))).snapshot(
        now=NOW, runtime_started_at=NOW - timedelta(hours=1)
    )
    metrics = value.windows["last_6h"].top_rejection_reasons
    assert [(item.reason_code, item.count) for item in metrics] == [(reason, 1)]
    assert metrics[0].percentage_of_evaluations == 100.0


@pytest.mark.asyncio
async def test_risk_rejection_is_a_separate_real_reason():
    value = await (await service_with(event(
        action="OPEN_LONG", reasons=("scanner_candidate",), risk="REJECTED",
        execution="RISK_REJECTED",
    ))).snapshot(now=NOW, runtime_started_at=NOW - timedelta(hours=1))
    window = value.windows["last_6h"]
    assert window.risk_rejected.value == 1
    assert window.top_rejection_reasons[0].reason_code == "risk_rejected"


@pytest.mark.asyncio
async def test_forward_enrollment_and_completed_trade_are_counted():
    forward_service, forward, experiment = await collecting_service()
    enrollment = await forward_service.enroll_candidate(
        experiment.experiment_id,
        candidate(entry=NOW - timedelta(minutes=10)),
        entry_snapshot(as_of=NOW - timedelta(minutes=10)).model_copy(
            update={"captured_at": NOW - timedelta(minutes=10)}
        ),
        current_config_fingerprint="0" * 64,
    )
    completed = result(enrollment).model_copy(
        update={
            "exit_time": NOW - timedelta(minutes=5),
            "created_at": NOW - timedelta(minutes=5),
        }
    )
    await forward_service.save_result(enrollment, completed)
    service = DecisionFunnelService(InMemoryFunnelEventRepository(), forward)
    value = await service.snapshot(now=NOW, runtime_started_at=NOW - timedelta(hours=1))
    window = value.windows["last_6h"]
    assert window.forward_eligible.value == window.forward_enrolled.value == 1
    assert window.completed.value == 1
    assert value.experiment_completed_trades == 1


@pytest.mark.asyncio
async def test_current_session_and_rolling_windows_are_exact():
    service = await service_with(
        event(30), event(120), event(480), event(1380), event(1500)
    )
    value = await service.snapshot(
        now=NOW,
        runtime_started_at=NOW - timedelta(hours=3),
    )
    assert value.windows["last_1h"].decision_evaluations.value == 1
    assert value.windows["current_session"].decision_evaluations.value == 2
    assert value.windows["last_6h"].decision_evaluations.value == 2
    assert value.windows["last_24h"].decision_evaluations.value == 4


@pytest.mark.asyncio
async def test_missing_current_session_history_is_explicit_not_available():
    value = await (await service_with(event())).snapshot(
        now=NOW, runtime_started_at=None, selected_window="current_session"
    )
    metric = value.windows["current_session"].decision_evaluations
    assert metric.value is None and metric.availability.value == "NOT_AVAILABLE"


@pytest.mark.asyncio
async def test_future_events_do_not_leak_into_historical_snapshot():
    future = FunnelDecisionEvent(
        timestamp=NOW + timedelta(minutes=1), symbol="BTC/USDT", action="OPEN_LONG",
        confidence=Decimal("1"), reason_codes=("scanner_candidate", *CONFIRMED),
        execution_status="PENDING",
    )
    value = await (await service_with(event(), future)).snapshot(
        now=NOW, runtime_started_at=NOW - timedelta(hours=1)
    )
    assert value.windows["last_1h"].decision_evaluations.value == 1
    assert value.windows["last_1h"].open_long_candidates.value == 0


@pytest.mark.asyncio
async def test_future_downstream_outcome_does_not_leak_into_historical_snapshot():
    decision = event(
        action="OPEN_LONG", reasons=("scanner_candidate",), risk="APPROVED",
        execution="EXECUTED", paper="paper-future",
    ).model_copy(update={"outcome_at": NOW + timedelta(minutes=1)})
    value = await (await service_with(decision)).snapshot(
        now=NOW, runtime_started_at=NOW - timedelta(hours=1)
    )
    window = value.windows["last_1h"]
    assert window.open_long_candidates.value == 1
    assert window.risk_evaluated.value == 0
    assert window.paper_opened.value == 0


@pytest.mark.asyncio
async def test_diagnostics_failure_is_fail_open_and_does_not_change_policy_decision():
    _, forward, _ = await collecting_service()
    repository = InMemoryFunnelEventRepository()
    repository.fail = True
    policy = BaselineDecisionPolicy()
    before = policy.decide(make_context())
    value = await DecisionFunnelService(repository, forward).snapshot(
        now=NOW, runtime_started_at=NOW - timedelta(hours=1)
    )
    after = policy.decide(make_context())
    assert before == after
    assert not value.diagnostics_available
    assert "diagnostics_unavailable:decision_audit" in value.warnings


def test_funnel_repository_is_read_only_by_contract():
    repository = InMemoryFunnelEventRepository()
    assert hasattr(repository, "list_events")
    assert not hasattr(repository, "save")
    assert not hasattr(repository, "delete")
