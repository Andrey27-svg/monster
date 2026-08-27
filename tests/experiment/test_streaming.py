from __future__ import annotations

from decimal import Decimal

from monster.decision.replay import DecisionReplayRunner
from monster.decision.repository import InMemoryDecisionRepository
from monster.experiment.diagnostics import calculate_gate_diagnostics
from monster.experiment.metrics import calculate_experiment_metrics
from monster.experiment.streaming import (
    StreamingGateAccumulator,
    StreamingMetricsAccumulator,
)
from tests.decision.test_replay import replay_decision_policy
from tests.replay.helpers import make_replay_config, make_replay_session
from tests.risk.helpers import liberal_policy


async def test_streaming_metrics_and_gates_equal_materialized_legacy_path() -> None:
    config = make_replay_config(minutes=6, seed=606)
    replay = await make_replay_session(
        config, session_id="00000000-0000-0000-0000-000000000606"
    )
    decisions = InMemoryDecisionRepository()
    policy = replay_decision_policy()
    runner = await DecisionReplayRunner.create(
        replay,
        decision_policy=policy,
        risk_policy=liberal_policy(),
        decision_repository=decisions,
        requested_open_notional_rub=Decimal("100"),
    )
    await runner.run()
    records = await decisions.list_decisions(replay.replay_session_id)
    fills = await replay.repository.list_fills()
    account = await replay.account()
    legacy_metrics = calculate_experiment_metrics(
        starting_equity=config.starting_balance_rub,
        ending_equity=account.equity,
        equity_curve=replay.equity_curve,
        fills=fills,
        records=records,
        evaluation_duration=config.end_time - config.start_time,
        exposure_time=replay.exposure_time,
        step=config.step,
    )

    metrics = StreamingMetricsAccumulator.create(config.starting_balance_rub)
    for equity in replay.equity_curve:
        metrics.observe_equity(equity)
    fills_by_transaction = {fill.transaction_id: fill for fill in fills}
    gates = StreamingGateAccumulator(policy.config)
    for record in records:
        metrics.observe_record(
            record,
            fills_by_transaction.get(record.paper_transaction_id or ""),
        )
        gates.observe(record)
    metrics.set_exposure(replay.exposure_time)

    streaming_metrics = metrics.result(
        ending_equity=account.equity,
        evaluation_duration=config.end_time - config.start_time,
        step=config.step,
    )
    assert {
        key: (getattr(streaming_metrics, key), getattr(legacy_metrics, key))
        for key in type(streaming_metrics).model_fields
        if getattr(streaming_metrics, key) != getattr(legacy_metrics, key)
    } == {}
    assert gates.result() == calculate_gate_diagnostics(records, policy.config)


def test_streaming_accumulators_do_not_retain_decision_audit_objects() -> None:
    metrics = StreamingMetricsAccumulator.create(Decimal("1000"))
    gates = StreamingGateAccumulator(replay_decision_policy().config)

    assert "records" not in type(metrics.state).model_fields
    assert "decisions" not in type(metrics.state).model_fields
    assert "records" not in type(gates.state).model_fields
    assert "decisions" not in type(gates.state).model_fields
