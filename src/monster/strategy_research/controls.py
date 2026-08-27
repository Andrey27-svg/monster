from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.market.models import Symbol
from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayMarketDataset
from monster.strategy_research.metrics import strategy_metrics
from monster.strategy_research.models import (
    ResearchTrade, ResearchVerdict, ScopeMetrics, StrategyFamily,
    StrategyMetrics, StrategyResearchReport,
)


ZERO = Decimal("0")
BPS = Decimal("10000")


def control_reports(config: ReplayConfig, dataset: ReplayMarketDataset):
    return (_cash_report(config), _buy_hold_report(config, dataset), _baseline_report(config))


def _cash_report(config):
    zero_scope = ScopeMetrics(
        trades=0, gross_pnl_rub=ZERO, net_pnl_rub=ZERO, fees_rub=ZERO,
        max_drawdown_rub=ZERO,
    )
    metrics = StrategyMetrics(
        initial_capital_rub=config.starting_balance_rub,
        ending_capital_rub=config.starting_balance_rub,
        net_pnl_rub=ZERO, return_pct=ZERO, closed_trades=0,
        gross_profit_rub=ZERO, gross_loss_rub=ZERO, fees_rub=ZERO,
        spread_slippage_costs_rub=ZERO, turnover_rub=ZERO,
        max_drawdown_rub=ZERO, max_drawdown_pct=ZERO,
        exposure_ratio=ZERO, trades_per_day=ZERO, rejection_count=0,
        profitable_symbols_pct=ZERO,
    )
    return StrategyResearchReport(
        strategy_id="no-trade-cash", family=StrategyFamily.CONTROL,
        config_fingerprint="0" * 64, metrics=metrics,
        by_symbol={symbol.value: zero_scope for symbol in config.symbols},
        by_chronological_block={name: zero_scope for name in ("FIRST_THIRD", "MIDDLE_THIRD", "LAST_THIRD")},
        action_counts={"NO_ACTION": len(config.symbols) * int((config.end_time-config.start_time)/config.step)},
        verdict=ResearchVerdict.MIXED,
        warnings=("CONTROL_NOT_CANDIDATE_STRATEGY",),
    )


def _buy_hold_report(config, dataset):
    allocation = config.starting_balance_rub / Decimal(len(config.symbols))
    cost_rate = (config.execution.spread_bps + config.execution.slippage_bps) / BPS
    fee_rate = config.execution.fee_bps / BPS
    trades = []
    for symbol in config.symbols:
        first = dataset.latest_visible(symbol, as_of=config.start_time)
        last = dataset.latest_visible(symbol, as_of=config.end_time)
        if first is None or last is None:
            continue
        first_ref = first.open if config.execution.price_field == "open" else first.close
        last_ref = last.open if config.execution.price_field == "open" else last.close
        entry = first_ref * (Decimal("1") + cost_rate)
        exit_price = last_ref * (Decimal("1") - cost_rate)
        invested = allocation / (Decimal("1") + fee_rate)
        quantity = invested / (entry * config.rub_per_usdt)
        entry_fee = invested * fee_rate
        exit_notional = quantity * exit_price * config.rub_per_usdt
        exit_fee = exit_notional * fee_rate
        gross = (exit_price - entry) * quantity * config.rub_per_usdt
        spread_costs = (
            first_ref * quantity * config.rub_per_usdt * cost_rate
            + last_ref * quantity * config.rub_per_usdt * cost_rate
        )
        trades.append(ResearchTrade(
            trade_id=f"buy-hold:{symbol.value}", strategy_id="equal-weight-buy-and-hold",
            symbol=symbol, opened_at=config.start_time, closed_at=config.end_time,
            entry_price_usdt=entry, exit_price_usdt=exit_price,
            gross_pnl_rub=gross, fees_rub=entry_fee + exit_fee,
            spread_slippage_costs_rub=spread_costs,
            net_pnl_rub=gross - entry_fee - exit_fee,
            turnover_rub=invested + exit_notional,
            holding_period=config.end_time - config.start_time,
            exit_reason="EVALUATION_END", chronological_block="FIRST_THIRD",
        ))
    ending = config.starting_balance_rub + sum((item.net_pnl_rub for item in trades), ZERO)
    metrics, by_symbol, by_block = strategy_metrics(
        starting=config.starting_balance_rub, ending=ending,
        trades=trades, equity_curve=(config.starting_balance_rub, ending),
        exposure_minutes=int((config.end_time-config.start_time)/config.step),
        duration=config.end_time-config.start_time, rejection_count=0,
        symbols=config.symbols,
    )
    return StrategyResearchReport(
        strategy_id="equal-weight-buy-and-hold", family=StrategyFamily.CONTROL,
        config_fingerprint="1" * 64, metrics=metrics,
        by_symbol=by_symbol, by_chronological_block=by_block,
        action_counts={"OPEN_LONG": len(trades), "CLOSE": len(trades)},
        verdict=ResearchVerdict.MIXED,
        warnings=("CONTROL_NOT_CANDIDATE_STRATEGY", "CONTROL_DRAWDOWN_USES_ENDPOINTS_ONLY"),
    )


def _baseline_report(config):
    gross_by_symbol = {
        "ADA/USDT": "-10.787128", "AVAX/USDT": "-3.061383", "BCH/USDT": "-3.792526",
        "BTC/USDT": "-0.356590", "DOGE/USDT": "-0.917831", "DOT/USDT": "-4.558501",
        "ETH/USDT": "-0.068486", "LINK/USDT": "-1.627641", "LTC/USDT": "-0.691255",
        "SOL/USDT": "-0.483272", "XRP/USDT": "-0.247282", "BNB/USDT": "0",
    }
    fees_by_symbol = {
        "ADA/USDT": "9.818135", "AVAX/USDT": "2.534193", "BCH/USDT": "1.369907",
        "BTC/USDT": "0.195432", "DOGE/USDT": "0.976448", "DOT/USDT": "2.563153",
        "ETH/USDT": "1.273181", "LINK/USDT": "1.464963", "LTC/USDT": "0.196593",
        "SOL/USDT": "0.684273", "XRP/USDT": "0.394350", "BNB/USDT": "0",
    }
    counts = {"ADA/USDT":51,"AVAX/USDT":13,"BCH/USDT":7,"BTC/USDT":1,"DOGE/USDT":5,"DOT/USDT":14,"ETH/USDT":7,"LINK/USDT":9,"LTC/USDT":2,"SOL/USDT":4,"XRP/USDT":2,"BNB/USDT":0}
    by_symbol = {}
    for symbol in config.symbols:
        gross = Decimal(gross_by_symbol[symbol.value]); fees = Decimal(fees_by_symbol[symbol.value]); count = counts[symbol.value]
        net = gross - fees
        by_symbol[symbol.value] = ScopeMetrics(
            trades=count, gross_pnl_rub=gross, net_pnl_rub=net,
            fees_rub=fees,
            gross_expectancy_rub=(gross/count if count else None),
            net_expectancy_after_costs_rub=(net/count if count else None),
            max_drawdown_rub=max(ZERO, -net),
        )
    zero_scope = ScopeMetrics(trades=0, gross_pnl_rub=ZERO, net_pnl_rub=ZERO, fees_rub=ZERO, max_drawdown_rub=ZERO)
    metrics = StrategyMetrics(
        initial_capital_rub=Decimal("1000"), ending_capital_rub=Decimal("951.937475583596683306"),
        net_pnl_rub=Decimal("-48.062524416403316694"), return_pct=Decimal("-0.048062524416403316694"),
        closed_trades=115, win_rate=Decimal(38)/115,
        gross_profit_rub=Decimal("21.664155375985610773"), gross_loss_rub=Decimal("48.256051126603214807"),
        fees_rub=Decimal("21.470628665787094066"), spread_slippage_costs_rub=Decimal("21.470623544514887976"),
        turnover_rub=Decimal("21470.62866578709544449299645"), profit_factor=Decimal("0.4489417362218086122770972631"),
        average_win_rub=Decimal("0.570109351999621336"), average_loss_rub=Decimal("-0.626701962683158634"),
        gross_expectancy_rub=Decimal("-0.2312338760923269916"),
        net_expectancy_after_costs_rub=Decimal("-0.417934994925246232"),
        max_drawdown_rub=Decimal("48.81348784916329932024"), max_drawdown_pct=Decimal("0.04877685821228095786"),
        exposure_ratio=Decimal("0.05025462962962963"),
        average_holding_period=timedelta(seconds=1517.73913), median_holding_period=timedelta(minutes=17),
        trades_per_day=Decimal(115)/30, rejection_count=1,
        return_per_drawdown=Decimal("-0.985360"),
        cost_to_gross_profit_ratio=Decimal("42.941252210301982042")/Decimal("21.664155375985610773"),
        profitable_symbols_pct=ZERO,
        symbol_concentration=Decimal("20.605263")/Decimal("48.062524416403316694"),
    )
    return StrategyResearchReport(
        strategy_id="baseline-v1-reference", family=StrategyFamily.BASELINE_REFERENCE,
        config_fingerprint="656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445",
        metrics=metrics, by_symbol=by_symbol,
        by_chronological_block={name: zero_scope for name in ("FIRST_THIRD", "MIDDLE_THIRD", "LAST_THIRD")},
        action_counts={"OPEN_LONG":116,"PARTIAL_CLOSE":33,"CLOSE":115,"WATCH":2118,"HOLD":2761,"NO_ACTION":513257},
        verdict=ResearchVerdict.REJECT,
        warnings=("UNCHANGED_ACCEPTED_PERSISTED_BASELINE_NOT_RERUN", "CHRONOLOGICAL_BLOCK_DETAIL_UNAVAILABLE_IN_SAVED_SUMMARY"),
    )
