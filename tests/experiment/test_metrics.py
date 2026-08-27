from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.decision.models import DecisionCounts
from monster.experiment.metrics import aggregate_runs, calculate_experiment_metrics
from monster.experiment.models import (
    ExperimentMetrics,
    ExperimentRunResult,
    IntegrityDisposition,
    IntegrityResult,
    RunStatus,
)
from tests.experiment.helpers import make_experiment


ZERO_COUNTS = DecisionCounts(
    total=0,
    watch=0,
    open_long=0,
    hold=0,
    partial_close=0,
    close=0,
    no_action=0,
)


def test_no_trade_metrics_preserve_na_values() -> None:
    metrics = calculate_experiment_metrics(
        starting_equity=Decimal("1000"),
        ending_equity=Decimal("1000"),
        equity_curve=(Decimal("1000"), Decimal("1000")),
        fills=[],
        records=[],
        evaluation_duration=timedelta(days=1),
        exposure_time=timedelta(0),
        step=timedelta(minutes=1),
    )

    assert metrics.percentage_return == Decimal("0")
    assert metrics.win_rate is None
    assert metrics.gross_expectancy_rub is None
    assert metrics.net_expectancy_after_fees_rub is None
    assert metrics.average_win_rub is None
    assert metrics.average_loss_rub is None
    assert metrics.profit_factor is None
    assert metrics.average_holding_time is None
    assert metrics.median_holding_time is None


def test_aggregate_report_keeps_each_period_and_exposes_dispersion() -> None:
    spec, _, _ = make_experiment()
    first = _result(spec, "first", Decimal("0.10"), Decimal("0.05"), 3)
    second = _result(spec, "second", Decimal("-0.20"), Decimal("0.25"), 1)

    report = aggregate_runs((first, second))

    assert report.run_count == 2
    assert report.average_return == Decimal("-0.05")
    assert report.median_return == Decimal("-0.05")
    assert report.best_period_id == "first"
    assert report.worst_period_id == "second"
    assert report.worst_max_drawdown_pct == Decimal("0.25")
    assert report.profitable_periods_pct == Decimal("0.5")
    assert report.losing_periods_pct == Decimal("0.5")
    assert report.total_trades == 4
    assert report.total_turnover_rub == Decimal("200")
    assert report.turnover_ratio == Decimal("0.1")
    assert report.cost_ratio == Decimal("0")
    assert report.aggregate_gross_expectancy_rub == Decimal("-25")
    assert report.aggregate_net_expectancy_after_fees_rub == Decimal("-25")
    assert len(report.runs) == 2
    assert report.return_standard_deviation is not None


def test_expectancy_names_distinguish_gross_from_net_and_read_legacy_payload() -> None:
    spec, _, _ = make_experiment()
    metrics = _result(spec, "semantics", Decimal("-0.10"), Decimal("0.10"), 2).metrics
    assert metrics is not None
    payload = metrics.model_dump(mode="python")
    payload.update(
        {
            "gross_pnl_rub": Decimal("-10"),
            "net_pnl_rub": Decimal("-30"),
            "gross_expectancy_rub": None,
            "net_expectancy_after_fees_rub": None,
        }
    )

    explicit = ExperimentMetrics.model_validate(payload)

    assert explicit.gross_expectancy_rub == Decimal("-5")
    assert explicit.net_expectancy_after_fees_rub == Decimal("-15")
    assert "expectancy_rub" not in explicit.model_dump(mode="json")

    legacy_payload = dict(payload)
    legacy_payload.pop("gross_expectancy_rub")
    legacy_payload.pop("net_expectancy_after_fees_rub")
    legacy_payload["expectancy_rub"] = Decimal("-5")

    legacy = ExperimentMetrics.model_validate(legacy_payload)

    assert legacy.gross_expectancy_rub == Decimal("-5")
    assert legacy.net_expectancy_after_fees_rub == Decimal("-15")
    assert "expectancy_rub" not in legacy.model_dump(mode="json")


def _result(spec, period_id, return_pct, drawdown, trades):
    period = spec.periods[0].model_copy(update={"period_id": period_id})
    start = Decimal("1000")
    end = start * (Decimal("1") + return_pct)
    metrics = ExperimentMetrics(
        starting_equity_rub=start,
        ending_equity_rub=end,
        absolute_return_rub=end - start,
        percentage_return=return_pct,
        gross_pnl_rub=end - start,
        gross_profit_rub=max(Decimal("0"), end - start),
        gross_loss_rub=abs(min(Decimal("0"), end - start)),
        net_pnl_rub=end - start,
        fees_rub=Decimal("0"),
        spread_slippage_costs_rub=Decimal("0"),
        trade_count=trades,
        win_count=trades if return_pct > 0 else 0,
        loss_count=trades if return_pct < 0 else 0,
        win_rate=(Decimal("1") if return_pct > 0 else Decimal("0")),
        gross_expectancy_rub=(end - start) / trades,
        net_expectancy_after_fees_rub=(end - start) / trades,
        average_win_rub=(end - start) / trades if return_pct > 0 else None,
        average_loss_rub=(end - start) / trades if return_pct < 0 else None,
        largest_win_rub=end - start if return_pct > 0 else None,
        largest_loss_rub=end - start if return_pct < 0 else None,
        profit_factor=None,
        max_drawdown_rub=start * drawdown,
        max_drawdown_pct=drawdown,
        average_drawdown_rub=Decimal("1"),
        recovery_time=None,
        exposure_ratio=Decimal("0.5"),
        turnover_rub=Decimal("100"),
        average_holding_time=timedelta(minutes=1),
        median_holding_time=timedelta(minutes=1),
        decisions=ZERO_COUNTS,
        risk_approved=0,
        risk_reduced=0,
        risk_rejected=0,
    )
    return ExperimentRunResult(
        run_id=period_id,
        experiment_id=spec.experiment_id,
        monster_id="monster-a",
        replay_session_id=None,
        period=period,
        status=RunStatus.COMPLETED,
        metrics=metrics,
        integrity=IntegrityResult(disposition=IntegrityDisposition.VALID),
        result_fingerprint="a" * 64,
    )
