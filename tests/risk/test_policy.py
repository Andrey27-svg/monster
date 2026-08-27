from __future__ import annotations

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.risk.models import PolicyState, RiskAction, RiskDecisionStatus
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.reasons import RiskReason
from monster.risk.sizing import calculate_risk_sized_notional
from tests.risk.helpers import (
    NOW,
    liberal_policy,
    make_portfolio,
    make_position,
    make_request,
    make_service,
)


def test_stop_based_sizing_includes_execution_costs_with_decimal_precision() -> None:
    result = calculate_risk_sized_notional(
        equity=Decimal("1000.00"),
        risk_per_thesis_pct=Decimal("0.005"),
        entry_price=Decimal("100"),
        stop_price=Decimal("90"),
        estimated_execution_cost_bps=Decimal("30"),
        existing_thesis_risk_rub=Decimal("0"),
    )

    assert result.allowed_loss_rub == Decimal("5.00000")
    assert result.price_risk_fraction == Decimal("0.1")
    assert result.total_risk_fraction == Decimal("0.103")
    assert result.risk_sized_notional_rub == Decimal("5.00000") / Decimal("0.103")


async def test_missing_or_invalid_stop_is_rejected_transparently() -> None:
    service, _, _ = await make_service(make_portfolio())

    missing = await service.evaluate(make_request(stop=None))
    invalid = await service.evaluate(make_request(intent_id="invalid", stop="100"))

    assert missing.status is RiskDecisionStatus.REJECTED
    assert missing.reason_codes == (RiskReason.STOP_REQUIRED.value,)
    assert invalid.status is RiskDecisionStatus.REJECTED
    assert invalid.reason_codes == (RiskReason.INVALID_LONG_STOP.value,)


async def test_position_notional_cap_reduces_approved_amount() -> None:
    service, _, _ = await make_service(
        make_portfolio(),
        policy=liberal_policy(max_notional_per_position_pct=Decimal("0.10")),
    )
    decision = await service.evaluate(make_request(requested="500", stop="99"))

    assert decision.status is RiskDecisionStatus.REDUCED
    assert decision.approved_notional_rub == Decimal("100.00")
    assert RiskReason.POSITION_NOTIONAL_LIMIT.value in decision.violated_limits


@pytest.mark.parametrize(
    ("policy_updates", "positions", "cash", "expected", "reason"),
    [
        (
            {"max_symbol_exposure_pct": Decimal("0.10")},
            (make_position(symbol=Symbol.SOL_USDT, notional="80"),),
            "920",
            Decimal("20.00"),
            RiskReason.SYMBOL_EXPOSURE_LIMIT,
        ),
        (
            {"max_total_exposure_pct": Decimal("0.40")},
            (make_position(symbol=Symbol.BTC_USDT, notional="350"),),
            "650",
            Decimal("50.00"),
            RiskReason.TOTAL_EXPOSURE_LIMIT,
        ),
        (
            {"max_correlated_cluster_exposure_pct": Decimal("0.30")},
            (make_position(symbol=Symbol.BTC_USDT, notional="250"),),
            "750",
            Decimal("50.00"),
            RiskReason.CLUSTER_EXPOSURE_LIMIT,
        ),
        (
            {"minimum_cash_reserve_pct": Decimal("0.20")},
            (),
            "250",
            Decimal("50.00"),
            RiskReason.CASH_RESERVE_LIMIT,
        ),
    ],
)
async def test_exposure_and_cash_caps(
    policy_updates, positions, cash, expected, reason
) -> None:
    service, _, _ = await make_service(
        make_portfolio(cash=cash, positions=positions),
        policy=liberal_policy(**policy_updates),
    )

    decision = await service.evaluate(make_request(requested="500", stop="99"))

    assert decision.status is RiskDecisionStatus.REDUCED
    assert decision.approved_notional_rub == expected
    assert reason.value in decision.violated_limits


async def test_max_open_positions_counts_unresolved_reservations() -> None:
    service, _, _ = await make_service(
        make_portfolio(), policy=liberal_policy(max_open_positions=1)
    )
    first = await service.reserve(make_request(), paper_command_id="paper-1")
    second = await service.reserve(
        make_request(intent_id="intent-2", thesis_id="thesis-2"),
        paper_command_id="paper-2",
    )

    assert first.decision.status is not RiskDecisionStatus.REJECTED
    assert second.decision.status is RiskDecisionStatus.REJECTED
    assert second.decision.reason_codes == (RiskReason.MAX_OPEN_POSITIONS.value,)


async def test_same_thesis_requested_twenty_times_cannot_bypass_limit() -> None:
    policy = liberal_policy(max_risk_per_thesis_pct=Decimal("0.0025"))
    service, _, _ = await make_service(make_portfolio(), policy=policy)

    decisions = []
    for index in range(20):
        result = await service.reserve(
            make_request(
                intent_id=f"intent-{index}",
                thesis_id="SOL-LONG-X",
                requested="100",
                stop="50",
            ),
            paper_command_id=f"command-{index}",
        )
        decisions.append(result.decision)

    assert decisions[0].approved_notional_rub == Decimal("5.0000")
    assert sum((item.approved_notional_rub for item in decisions), Decimal("0")) == Decimal(
        "5.0000"
    )
    assert all(item.status is RiskDecisionStatus.REJECTED for item in decisions[1:])
    assert all(
        RiskReason.THESIS_RISK_LIMIT.value in item.reason_codes
        for item in decisions[1:]
    )


async def test_two_simultaneous_requests_share_one_atomic_capacity() -> None:
    policy = liberal_policy(max_risk_per_thesis_pct=Decimal("0.0025"))
    service, _, _ = await make_service(make_portfolio(), policy=policy)

    results = await asyncio.gather(
        service.reserve(
            make_request(intent_id="concurrent-a", thesis_id="one-thesis", stop="50"),
            paper_command_id="command-a",
        ),
        service.reserve(
            make_request(intent_id="concurrent-b", thesis_id="one-thesis", stop="50"),
            paper_command_id="command-b",
        ),
    )

    assert sorted(item.decision.approved_notional_rub for item in results) == [
        Decimal("0"),
        Decimal("5.0000"),
    ]


async def test_daily_loss_halts_opens_but_allows_full_and_partial_close() -> None:
    position = make_position(symbol=Symbol.SOL_USDT, notional="100", quantity="2")
    service, _, _ = await make_service(
        make_portfolio(
            equity="975", cash="875", daily_net_pnl="-25", positions=(position,)
        ),
        policy=liberal_policy(max_daily_loss_pct=Decimal("0.02")),
    )

    opened = await service.evaluate(make_request())
    closed = await service.evaluate(
        make_request(
            intent_id="close",
            requested="100",
            action=RiskAction.CLOSE,
            position_id=position.position_id,
            stop=None,
        )
    )
    partial = await service.evaluate(
        make_request(
            intent_id="partial",
            requested="25",
            action=RiskAction.PARTIAL_CLOSE,
            position_id=position.position_id,
            stop=None,
        )
    )

    assert opened.status is RiskDecisionStatus.REJECTED
    assert opened.policy_state is PolicyState.HALTED
    assert opened.reason_codes == (RiskReason.DAILY_LOSS_LIMIT.value,)
    assert closed.status is RiskDecisionStatus.APPROVED
    assert partial.status is RiskDecisionStatus.APPROVED
    assert partial.calculated_position_size == Decimal("0.5")


async def test_drawdown_transitions_normal_reduced_halted_and_hwm_survives_day_rollover() -> None:
    policy = RiskPolicy(
        RiskPolicyConfig(
            reduced_drawdown_pct=Decimal("0.05"),
            max_drawdown_pct=Decimal("0.10"),
            estimated_execution_cost_bps=Decimal("0"),
            minimum_cash_reserve_pct=Decimal("0"),
        )
    )
    service, provider, _ = await make_service(make_portfolio(), policy=policy)
    assert (await service.status()).policy_state is PolicyState.NORMAL

    provider.portfolio = make_portfolio(equity="940", cash="940")
    reduced_status = await service.status()
    reduced = await service.evaluate(make_request(requested="20"))
    assert reduced_status.policy_state is PolicyState.REDUCED
    assert reduced.approved_notional_rub <= Decimal("10")

    provider.portfolio = make_portfolio(equity="890", cash="890")
    halted = await service.status()
    rejected = await service.evaluate(make_request(intent_id="halted"))
    assert halted.policy_state is PolicyState.HALTED
    assert rejected.status is RiskDecisionStatus.REJECTED

    next_day = NOW + timedelta(days=1)
    service._time_provider = lambda: next_day
    provider.portfolio = make_portfolio(equity="900", cash="900", as_of=next_day)
    next_status = await service.status()
    assert next_status.high_water_mark == Decimal("1000")
    assert next_status.policy_state is PolicyState.HALTED


async def test_stale_account_and_future_intent_fail_safe() -> None:
    service, _, _ = await make_service(
        make_portfolio(as_of=NOW - timedelta(seconds=6)),
        policy=liberal_policy(account_snapshot_max_age_seconds=Decimal("5")),
    )
    stale = await service.evaluate(make_request())
    assert stale.reason_codes == (RiskReason.STALE_ACCOUNT_STATE.value,)

    fresh, _, _ = await make_service(make_portfolio())
    future = await fresh.evaluate(
        make_request(intent_id="future", created_at=NOW + timedelta(seconds=1))
    )
    assert future.reason_codes == (RiskReason.FUTURE_INTENT.value,)
