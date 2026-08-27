from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from monster.decision.models import (
    ControlBaseline,
    DecisionAction,
    DecisionAuditRecord,
    DecisionCounts,
    DecisionPerformanceReport,
)
from monster.paper.models import PaperAction, PaperFill
from monster.replay.models import ReplayConfig, ReplayMetrics
from monster.replay.source import ReplayMarketDataset


ZERO = Decimal("0")
BPS = Decimal("10000")


def calculate_decision_performance(
    *,
    decision_version: str,
    records: list[DecisionAuditRecord],
    fills: list[PaperFill],
    replay_metrics: ReplayMetrics,
    config: ReplayConfig,
    dataset: ReplayDataset,
) -> DecisionPerformanceReport:
    counts = Counter(record.decision.action for record in records)
    exits = [
        fill
        for fill in fills
        if fill.action in {PaperAction.PARTIAL_CLOSE, PaperAction.CLOSE}
        and fill.filled_quantity is not None
        and fill.filled_quantity > ZERO
    ]
    pnl_by_position: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    opened_at = {}
    closed_at = {}
    for fill in fills:
        if fill.position_id is None:
            continue
        if fill.action is PaperAction.OPEN_LONG and fill.filled_quantity:
            opened_at.setdefault(fill.position_id, fill.timestamp)
        elif fill.action in {PaperAction.PARTIAL_CLOSE, PaperAction.CLOSE}:
            pnl_by_position[fill.position_id] += fill.realized_pnl_rub
            if fill.action is PaperAction.CLOSE and fill.filled_quantity:
                closed_at[fill.position_id] = fill.timestamp
    completed_pnls = [
        pnl_by_position[position_id]
        for position_id in closed_at
        if position_id in opened_at
    ]
    wins = [value for value in completed_pnls if value > ZERO]
    losses = [value for value in completed_pnls if value < ZERO]
    holding_times = [
        closed_at[position_id] - opened_at[position_id]
        for position_id in closed_at
        if position_id in opened_at
    ]
    evaluation_duration = config.end_time - config.start_time
    exposure_ratio = (
        Decimal(str(replay_metrics.exposure_time.total_seconds()))
        / Decimal(str(evaluation_duration.total_seconds()))
        if evaluation_duration > timedelta(0)
        else ZERO
    )
    gross_pnl = sum((fill.realized_pnl_rub for fill in exits), ZERO)
    gross_profit = sum(wins, ZERO)
    gross_loss = abs(sum(losses, ZERO))
    controls = control_baselines(config=config, dataset=dataset)
    completed = len(completed_pnls)
    return DecisionPerformanceReport(
        decision_version=decision_version,
        decisions=DecisionCounts(
            total=len(records),
            watch=counts[DecisionAction.WATCH],
            open_long=counts[DecisionAction.OPEN_LONG],
            hold=counts[DecisionAction.HOLD],
            partial_close=counts[DecisionAction.PARTIAL_CLOSE],
            close=counts[DecisionAction.CLOSE],
            no_action=counts[DecisionAction.NO_ACTION],
        ),
        rejected_by_risk=sum(
            record.execution_status == "RISK_REJECTED" for record in records
        ),
        executed_trades=completed,
        win_rate=(Decimal(len(wins)) / Decimal(completed) if completed else None),
        gross_pnl_rub=gross_pnl,
        net_pnl_after_fees_rub=replay_metrics.net_pnl,
        total_fees_rub=replay_metrics.fees,
        max_drawdown_rub=replay_metrics.max_drawdown,
        average_trade_pnl_rub=(
            sum(completed_pnls, ZERO) / Decimal(completed) if completed else None
        ),
        average_holding_time=(
            sum(holding_times, timedelta(0)) / len(holding_times)
            if holding_times
            else None
        ),
        exposure_ratio=min(Decimal("1"), max(ZERO, exposure_ratio)),
        profit_factor=(gross_profit / gross_loss if gross_loss > ZERO else None),
        largest_win_rub=max(wins) if wins else None,
        largest_loss_rub=min(losses) if losses else None,
        controls=controls,
        audit_records=len(records),
        metadata={
            "gross_pnl_excludes_fees": True,
            "win_rate_is_per_completed_position": True,
            "buy_and_hold_is_equal_weight": True,
        },
    )


def control_baselines(
    *, config: ReplayConfig, dataset: ReplayMarketDataset
) -> tuple[ControlBaseline, ...]:
    starting = config.starting_balance_rub
    allocation = starting / Decimal(len(config.symbols))
    cost_rate = (
        config.execution.spread_bps + config.execution.slippage_bps
    ) / BPS
    fee_rate = config.execution.fee_bps / BPS
    ending = ZERO
    for symbol in config.symbols:
        first = dataset.latest_visible(symbol, as_of=config.start_time)
        last = dataset.latest_visible(symbol, as_of=config.end_time)
        if first is None or last is None:
            ending += allocation
            continue
        entry_reference = first.open if config.execution.price_field == "open" else first.close
        exit_reference = last.open if config.execution.price_field == "open" else last.close
        entry_price = entry_reference * (Decimal("1") + cost_rate)
        exit_price = exit_reference * (Decimal("1") - cost_rate)
        invested = allocation / (Decimal("1") + fee_rate)
        quantity = invested / entry_price
        gross_exit = quantity * exit_price
        ending += gross_exit * (Decimal("1") - fee_rate)
    buy_hold_pnl = ending - starting
    buy_hold = ControlBaseline(
        name="equal_weight_buy_and_hold",
        starting_equity_rub=starting,
        ending_equity_rub=ending,
        net_pnl_rub=buy_hold_pnl,
        return_pct=buy_hold_pnl / starting,
        assumptions=(
            "equal_weight_across_configured_symbols",
            "entry_at_first_visible_reference",
            "exit_at_final_visible_reference",
            "configured_spread_slippage_and_fees_applied",
        ),
    )
    no_trade = ControlBaseline(
        name="no_trade",
        starting_equity_rub=starting,
        ending_equity_rub=starting,
        net_pnl_rub=ZERO,
        return_pct=ZERO,
        assumptions=("cash_held_constant",),
    )
    return (buy_hold, no_trade)
