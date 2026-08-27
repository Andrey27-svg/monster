from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from monster.market.models import Symbol
from monster.strategy_research.models import (
    ResearchTrade, ResearchVerdict, ScopeMetrics, StrategyMetrics,
)


ZERO = Decimal("0")


def _scope(trades: list[ResearchTrade]) -> ScopeMetrics:
    gross = sum((item.gross_pnl_rub for item in trades), ZERO)
    net = sum((item.net_pnl_rub for item in trades), ZERO)
    fees = sum((item.fees_rub for item in trades), ZERO)
    cumulative = peak = drawdown = ZERO
    for trade in sorted(trades, key=lambda item: (item.closed_at, item.trade_id)):
        cumulative += trade.net_pnl_rub
        peak = max(peak, cumulative)
        drawdown = max(drawdown, peak - cumulative)
    count = len(trades)
    return ScopeMetrics(
        trades=count, gross_pnl_rub=gross, net_pnl_rub=net, fees_rub=fees,
        gross_expectancy_rub=(gross / count if count else None),
        net_expectancy_after_costs_rub=(net / count if count else None),
        max_drawdown_rub=drawdown,
    )


def strategy_metrics(*, starting: Decimal, ending: Decimal,
                     trades: list[ResearchTrade], equity_curve: list[Decimal],
                     exposure_minutes: int, duration: timedelta,
                     rejection_count: int, symbols: tuple[Symbol, ...]):
    gross_values = [item.gross_pnl_rub for item in trades]
    wins = [value for value in gross_values if value > ZERO]
    losses = [value for value in gross_values if value < ZERO]
    fees = sum((item.fees_rub for item in trades), ZERO)
    spread_slippage = sum((item.spread_slippage_costs_rub for item in trades), ZERO)
    turnover = sum((item.turnover_rub for item in trades), ZERO)
    gross_profit = sum(wins, ZERO)
    gross_loss = abs(sum(losses, ZERO))
    peak = equity_curve[0] if equity_curve else starting
    max_dd = ZERO
    max_peak = peak
    for value in equity_curve:
        peak = max(peak, value)
        max_peak = max(max_peak, peak)
        max_dd = max(max_dd, peak - value)
    by_symbol_groups: dict[Symbol, list[ResearchTrade]] = defaultdict(list)
    by_block_groups: dict[str, list[ResearchTrade]] = defaultdict(list)
    for trade in trades:
        by_symbol_groups[trade.symbol].append(trade)
        by_block_groups[trade.chronological_block].append(trade)
    by_symbol = {
        symbol.value: _scope(by_symbol_groups[symbol]) for symbol in symbols
    }
    by_block = {
        name: _scope(by_block_groups[name])
        for name in ("FIRST_THIRD", "MIDDLE_THIRD", "LAST_THIRD")
    }
    profitable = sum(value.net_pnl_rub > ZERO for value in by_symbol.values())
    absolute_symbol_pnl = sum((abs(value.net_pnl_rub) for value in by_symbol.values()), ZERO)
    concentration = (
        max((abs(value.net_pnl_rub) for value in by_symbol.values()), default=ZERO)
        / absolute_symbol_pnl if absolute_symbol_pnl > ZERO else None
    )
    count = len(trades)
    net = ending - starting
    days = Decimal(str(duration.total_seconds() / 86400))
    metrics = StrategyMetrics(
        initial_capital_rub=starting, ending_capital_rub=ending,
        net_pnl_rub=net, return_pct=net / starting,
        closed_trades=count,
        win_rate=(Decimal(len(wins)) / count if count else None),
        gross_profit_rub=gross_profit, gross_loss_rub=gross_loss,
        fees_rub=fees, spread_slippage_costs_rub=spread_slippage,
        turnover_rub=turnover,
        profit_factor=(gross_profit / gross_loss if gross_loss > ZERO else None),
        average_win_rub=(sum(wins, ZERO) / len(wins) if wins else None),
        average_loss_rub=(sum(losses, ZERO) / len(losses) if losses else None),
        gross_expectancy_rub=(sum(gross_values, ZERO) / count if count else None),
        net_expectancy_after_costs_rub=(net / count if count else None),
        max_drawdown_rub=max_dd,
        max_drawdown_pct=(max_dd / max_peak if max_peak > ZERO else ZERO),
        exposure_ratio=(Decimal(exposure_minutes * 60) / Decimal(str(duration.total_seconds()))),
        average_holding_period=(
            sum((item.holding_period for item in trades), timedelta(0)) / count
            if count else None
        ),
        median_holding_period=(
            timedelta(seconds=float(median([item.holding_period.total_seconds() for item in trades])))
            if trades else None
        ),
        trades_per_day=(Decimal(count) / days if days > ZERO else ZERO),
        rejection_count=rejection_count,
        return_per_drawdown=((net / starting) / (max_dd / max_peak) if max_dd > ZERO else None),
        cost_to_gross_profit_ratio=((fees + spread_slippage) / gross_profit if gross_profit > ZERO else None),
        profitable_symbols_pct=Decimal(profitable) / Decimal(len(symbols)),
        symbol_concentration=concentration,
    )
    return metrics, by_symbol, by_block


def exploratory_verdict(metrics: StrategyMetrics) -> ResearchVerdict:
    if metrics.closed_trades == 0:
        return ResearchVerdict.REJECT
    robust_blocks = 0
    if metrics.net_pnl_rub > ZERO and metrics.profit_factor is not None and metrics.profit_factor > 1:
        if metrics.profitable_symbols_pct >= Decimal("0.5") and metrics.max_drawdown_pct <= Decimal("0.10"):
            return ResearchVerdict.PROMISING
        return ResearchVerdict.MIXED
    if metrics.net_pnl_rub > ZERO or (metrics.profit_factor or ZERO) >= Decimal("0.9"):
        return ResearchVerdict.MIXED
    if metrics.closed_trades < 10 or metrics.profitable_symbols_pct > Decimal("0.25"):
        return ResearchVerdict.WEAK
    return ResearchVerdict.REJECT
