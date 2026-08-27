from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median, pstdev

from monster.decision.models import DecisionAction, DecisionAuditRecord, DecisionCounts
from monster.experiment.models import AggregateReport, ExperimentMetrics, ExperimentRunResult
from monster.paper.models import PaperAction, PaperFill
from monster.risk.models import RiskDecisionStatus


ZERO = Decimal("0")


def calculate_experiment_metrics(
    *,
    starting_equity: Decimal,
    ending_equity: Decimal,
    equity_curve: tuple[Decimal, ...],
    fills: list[PaperFill],
    records: list[DecisionAuditRecord],
    evaluation_duration: timedelta,
    exposure_time: timedelta,
    step: timedelta,
) -> ExperimentMetrics:
    pnl_by_position: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    opened_at = {}
    closed_at = {}
    for fill in fills:
        if fill.position_id is None:
            continue
        if fill.action is PaperAction.OPEN_LONG and _filled(fill):
            opened_at.setdefault(fill.position_id, fill.timestamp)
        elif fill.action in {PaperAction.PARTIAL_CLOSE, PaperAction.CLOSE} and _filled(fill):
            pnl_by_position[fill.position_id] += fill.realized_pnl_rub
            if fill.action is PaperAction.CLOSE:
                closed_at[fill.position_id] = fill.timestamp

    completed_pnls = [
        pnl_by_position[position_id]
        for position_id in closed_at
        if position_id in opened_at
    ]
    holding_times = [
        closed_at[position_id] - opened_at[position_id]
        for position_id in closed_at
        if position_id in opened_at
    ]
    wins = [value for value in completed_pnls if value > ZERO]
    losses = [value for value in completed_pnls if value < ZERO]
    gross_profit = sum(wins, ZERO)
    gross_loss = abs(sum(losses, ZERO))
    gross_pnl = sum(completed_pnls, ZERO)
    fees = sum((fill.fee_rub for fill in fills), ZERO)
    costs = sum(
        (fill.spread_cost_rub + fill.slippage_cost_rub for fill in fills), ZERO
    )
    turnover = sum(
        (
            fill.execution_price_usdt
            * (fill.filled_quantity or ZERO)
            * fill.rub_per_usdt
            for fill in fills
            if _filled(fill)
        ),
        ZERO,
    )
    max_drawdown, average_drawdown, recovery = _drawdowns(equity_curve, step)
    peak = max(equity_curve, default=starting_equity)
    max_drawdown_pct = max_drawdown / peak if peak > ZERO else ZERO
    counts = Counter(record.decision.action for record in records)
    risk = Counter(record.risk_status for record in records if record.risk_status)
    trade_count = len(completed_pnls)
    return ExperimentMetrics(
        starting_equity_rub=starting_equity,
        ending_equity_rub=ending_equity,
        absolute_return_rub=ending_equity - starting_equity,
        percentage_return=(ending_equity - starting_equity) / starting_equity,
        gross_pnl_rub=gross_pnl,
        gross_profit_rub=gross_profit,
        gross_loss_rub=gross_loss,
        net_pnl_rub=ending_equity - starting_equity,
        fees_rub=fees,
        spread_slippage_costs_rub=costs,
        trade_count=trade_count,
        win_count=len(wins),
        loss_count=len(losses),
        win_rate=(Decimal(len(wins)) / Decimal(trade_count) if trade_count else None),
        gross_expectancy_rub=(gross_pnl / trade_count if trade_count else None),
        net_expectancy_after_fees_rub=(
            (ending_equity - starting_equity) / trade_count if trade_count else None
        ),
        average_win_rub=(gross_profit / len(wins) if wins else None),
        average_loss_rub=(sum(losses, ZERO) / len(losses) if losses else None),
        largest_win_rub=max(wins) if wins else None,
        largest_loss_rub=min(losses) if losses else None,
        profit_factor=(gross_profit / gross_loss if gross_loss > ZERO else None),
        max_drawdown_rub=max_drawdown,
        max_drawdown_pct=max_drawdown_pct,
        average_drawdown_rub=average_drawdown,
        recovery_time=recovery,
        exposure_ratio=(
            min(
                Decimal("1"),
                Decimal(str(exposure_time.total_seconds()))
                / Decimal(str(evaluation_duration.total_seconds())),
            )
            if evaluation_duration > timedelta(0)
            else ZERO
        ),
        turnover_rub=turnover,
        average_holding_time=(
            sum(holding_times, timedelta(0)) / len(holding_times)
            if holding_times
            else None
        ),
        median_holding_time=(
            timedelta(seconds=median(item.total_seconds() for item in holding_times))
            if holding_times
            else None
        ),
        decisions=DecisionCounts(
            total=len(records),
            watch=counts[DecisionAction.WATCH],
            open_long=counts[DecisionAction.OPEN_LONG],
            hold=counts[DecisionAction.HOLD],
            partial_close=counts[DecisionAction.PARTIAL_CLOSE],
            close=counts[DecisionAction.CLOSE],
            no_action=counts[DecisionAction.NO_ACTION],
        ),
        risk_approved=risk[RiskDecisionStatus.APPROVED.value],
        risk_reduced=risk[RiskDecisionStatus.REDUCED.value],
        risk_rejected=risk[RiskDecisionStatus.REJECTED.value],
    )


def aggregate_runs(runs: tuple[ExperimentRunResult, ...]) -> AggregateReport:
    completed = [item for item in runs if item.metrics is not None]
    if not completed:
        return AggregateReport(run_count=0, total_trades=0, runs=runs)
    returns = [item.metrics.percentage_return for item in completed if item.metrics]
    drawdowns = [item.metrics.max_drawdown_pct for item in completed if item.metrics]
    best = max(completed, key=lambda item: item.metrics.percentage_return)  # type: ignore[union-attr]
    worst = min(completed, key=lambda item: item.metrics.percentage_return)  # type: ignore[union-attr]
    trade_counts = [item.metrics.trade_count for item in completed if item.metrics]
    total_trades = sum(trade_counts)
    aggregate_gross_expectancy = (
        sum(
            (
                item.metrics.gross_expectancy_rub * item.metrics.trade_count
                for item in completed
                if item.metrics
                and item.metrics.gross_expectancy_rub is not None
                and item.metrics.trade_count
            ),
            ZERO,
        )
        / total_trades
        if total_trades
        else None
    )
    aggregate_net_expectancy = (
        sum(
            (item.metrics.net_pnl_rub for item in completed if item.metrics), ZERO
        )
        / total_trades
        if total_trades
        else None
    )
    positive_profit = sum(
        (item.metrics.gross_profit_rub for item in completed if item.metrics),
        ZERO,
    )
    negative_profit = sum(
        (item.metrics.gross_loss_rub for item in completed if item.metrics),
        ZERO,
    )
    total_turnover = sum(
        (item.metrics.turnover_rub for item in completed if item.metrics), ZERO
    )
    total_costs = sum(
        (
            item.metrics.fees_rub + item.metrics.spread_slippage_costs_rub
            for item in completed
            if item.metrics
        ),
        ZERO,
    )
    total_starting_equity = sum(
        (item.metrics.starting_equity_rub for item in completed if item.metrics), ZERO
    )
    return AggregateReport(
        run_count=len(completed),
        median_return=Decimal(str(median(returns))),
        average_return=sum(returns, ZERO) / len(returns),
        worst_period_id=worst.period.period_id,
        best_period_id=best.period.period_id,
        median_max_drawdown_pct=Decimal(str(median(drawdowns))),
        worst_max_drawdown_pct=max(drawdowns),
        profitable_periods_pct=Decimal(sum(value > ZERO for value in returns))
        / Decimal(len(returns)),
        losing_periods_pct=Decimal(sum(value < ZERO for value in returns))
        / Decimal(len(returns)),
        total_trades=total_trades,
        median_trades_per_run=Decimal(str(median(trade_counts))),
        aggregate_gross_expectancy_rub=aggregate_gross_expectancy,
        aggregate_net_expectancy_after_fees_rub=aggregate_net_expectancy,
        aggregate_profit_factor=(
            positive_profit / negative_profit if negative_profit > ZERO else None
        ),
        return_standard_deviation=(
            Decimal(str(pstdev(returns))) if len(returns) > 1 else Decimal("0")
        ),
        return_range=max(returns) - min(returns),
        total_turnover_rub=total_turnover,
        total_costs_rub=total_costs,
        turnover_ratio=(
            total_turnover / total_starting_equity
            if total_starting_equity > ZERO
            else None
        ),
        cost_ratio=(
            total_costs / total_starting_equity
            if total_starting_equity > ZERO
            else None
        ),
        runs=runs,
    )


def _filled(fill: PaperFill) -> bool:
    return fill.filled_quantity is not None and fill.filled_quantity > ZERO


def _drawdowns(
    equity_curve: tuple[Decimal, ...], step: timedelta
) -> tuple[Decimal, Decimal, timedelta | None]:
    if not equity_curve:
        return ZERO, ZERO, None
    peak = equity_curve[0]
    drawdowns = []
    current_start: int | None = None
    recoveries: list[timedelta] = []
    for index, equity in enumerate(equity_curve):
        if equity >= peak:
            peak = equity
            if current_start is not None:
                recoveries.append(step * (index - current_start))
                current_start = None
        else:
            if current_start is None:
                current_start = index
        drawdowns.append(peak - equity)
    return (
        max(drawdowns, default=ZERO),
        sum(drawdowns, ZERO) / len(drawdowns),
        max(recoveries) if recoveries else None,
    )
