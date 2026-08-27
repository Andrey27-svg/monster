from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.decision.policy import BaselineDecisionPolicy, DecisionPolicyConfig
from monster.decision.replay import DecisionReplayRunner
from monster.decision.repository import InMemoryDecisionRepository
from tests.replay.helpers import make_replay_config, make_replay_session
from tests.risk.helpers import liberal_policy


def replay_decision_policy() -> BaselineDecisionPolicy:
    return BaselineDecisionPolicy(
        DecisionPolicyConfig(
            minimum_confirmations=4,
            maximum_rsi=Decimal("101"),
            maximum_bollinger_position=Decimal("2"),
            maximum_realized_volatility_60m=Decimal("0.10"),
            maximum_atr_pct=Decimal("0.10"),
            max_holding_period=timedelta(minutes=2),
        )
    )


async def run_baseline(session_id: str):
    replay = await make_replay_session(
        make_replay_config(minutes=6, seed=42),
        session_id=session_id,
    )
    decisions = InMemoryDecisionRepository()
    runner = await DecisionReplayRunner.create(
        replay,
        decision_policy=replay_decision_policy(),
        risk_policy=liberal_policy(),
        decision_repository=decisions,
        requested_open_notional_rub=Decimal("100"),
    )
    result = await runner.run()
    records = await decisions.list_decisions(session_id)
    return result, records


async def test_automatic_replay_runs_decision_risk_and_paper_end_to_end() -> None:
    result, records = await run_baseline(
        "00000000-0000-0000-0000-000000000061"
    )

    assert result.performance.decisions.total == 6
    assert result.performance.decisions.open_long >= 1
    assert result.performance.decisions.hold >= 1
    assert result.performance.decisions.close >= 1
    assert result.performance.executed_trades >= 1
    assert result.performance.audit_records == len(records)
    assert {control.name for control in result.performance.controls} == {
        "equal_weight_buy_and_hold",
        "no_trade",
    }
    assert result.performance.controls[1].net_pnl_rub == Decimal("0")
    assert all(
        record.decision.input_snapshot.feature_snapshot.timestamp
        <= record.decision.as_of
        for record in records
    )


async def test_two_identical_replays_have_same_decisions_and_financial_result() -> None:
    first, first_records = await run_baseline(
        "00000000-0000-0000-0000-000000000062"
    )
    second, second_records = await run_baseline(
        "00000000-0000-0000-0000-000000000063"
    )

    first_sequence = [
        (
            record.decision.decision_id,
            record.decision.action,
            record.decision.reason_codes,
            record.decision.input_fingerprint,
        )
        for record in first_records
    ]
    second_sequence = [
        (
            record.decision.decision_id,
            record.decision.action,
            record.decision.reason_codes,
            record.decision.input_fingerprint,
        )
        for record in second_records
    ]

    assert second_sequence == first_sequence
    assert second.performance == first.performance
    assert second.replay.metrics == first.replay.metrics
