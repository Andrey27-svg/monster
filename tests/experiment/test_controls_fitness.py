from __future__ import annotations

from decimal import Decimal

from monster.decision.metrics import control_baselines
from monster.experiment.fitness import evaluate_fitness
from monster.experiment.metrics import aggregate_runs
from monster.experiment.models import (
    AggregateReport,
    IntegrityDisposition,
    IntegrityResult,
    SurvivalPolicy,
)
from monster.experiment.survival import evaluate_survival
from tests.experiment.helpers import make_experiment


def test_no_trade_and_equal_weight_buy_hold_controls_are_correct() -> None:
    spec, dataset, _ = make_experiment()
    controls = control_baselines(config=dataset.config, dataset=dataset)
    buy_hold, no_trade = controls
    first = dataset.latest_visible(
        spec.symbols[0], as_of=dataset.config.start_time
    )
    last = dataset.latest_visible(spec.symbols[0], as_of=dataset.config.end_time)
    assert first is not None and last is not None
    cost_rate = Decimal("10") / Decimal("10000")
    fee_rate = Decimal("10") / Decimal("10000")
    expected = (
        Decimal("1000")
        / (Decimal("1") + fee_rate)
        / (first.close * (Decimal("1") + cost_rate))
        * (last.close * (Decimal("1") - cost_rate))
        * (Decimal("1") - fee_rate)
    )

    assert buy_hold.ending_equity_rub == expected
    assert no_trade.ending_equity_rub == Decimal("1000")
    assert no_trade.net_pnl_rub == Decimal("0")


def test_fitness_is_not_final_profit_and_disqualifies_integrity_violation() -> None:
    report = aggregate_runs(())
    survival = evaluate_survival(Decimal("100000"), SurvivalPolicy())
    integrity = IntegrityResult(
        disposition=IntegrityDisposition.DISQUALIFIED,
        penalty=Decimal("100"),
    )

    result = evaluate_fitness(report, integrity, survival)

    assert result.total_score is None
    assert result.disqualified is True
    assert result.raw_metrics == report


def test_fitness_exposes_normalized_turnover_and_cost_components() -> None:
    report = AggregateReport(
        run_count=1,
        total_trades=1,
        average_return=Decimal("0.10"),
        worst_max_drawdown_pct=Decimal("0.02"),
        return_standard_deviation=Decimal("0.01"),
        turnover_ratio=Decimal("2"),
        cost_ratio=Decimal("0.005"),
    )
    survival = evaluate_survival(Decimal("100000"), SurvivalPolicy())
    integrity = IntegrityResult(disposition=IntegrityDisposition.VALID)

    result = evaluate_fitness(report, integrity, survival)

    assert result.turnover_penalty == Decimal("2")
    assert result.cost_penalty == Decimal("0.005")
    assert result.total_score is not None
