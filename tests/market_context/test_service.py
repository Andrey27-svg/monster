from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.market_context.models import (
    AlignmentState, ContextConfig, ContextTimeframe, LeadershipState,
    MomentumState, StablecoinHealthSnapshot, TrendState, VolatilityState,
)
from monster.market_context.service import (
    approximate_usd_adjusted_return, breadth_snapshot, leadership_snapshot,
    market_context_snapshot, multi_timeframe_snapshot, relative_strength,
    timeframe_context,
)
from monster.market_context.stablecoins import stablecoin_snapshot
from tests.market_context.helpers import NOW, aggregate, context


CONFIG = ContextConfig()


def make_multi(symbol, *, returns=None, trends=None, as_of=NOW):
    returns = returns or {}
    trends = trends or {}
    contexts = {
        timeframe: context(
            symbol=symbol, timeframe=timeframe,
            return_value=returns.get(timeframe, Decimal("0.01")),
            trend=trends.get(timeframe, TrendState.UP), as_of=as_of,
        )
        for timeframe in ContextTimeframe
    }
    return multi_timeframe_snapshot(contexts, symbol=symbol, as_of=as_of)


def test_timeframe_feature_calculation_and_trend_state():
    values = [aggregate(index) for index in range(60)]
    result = timeframe_context(values, symbol=Symbol.BTC_USDT,
                               timeframe=ContextTimeframe.FIVE_MINUTES,
                               as_of=NOW, config=CONFIG)
    assert result.sma20 is not None and result.sma50 is not None
    assert result.atr_normalized is not None and result.range_position is not None
    assert result.trend_state in {TrendState.UP, TrendState.STRONG_UP}
    assert result.momentum_state is MomentumState.POSITIVE


def test_down_trend_state():
    values = [aggregate(index, step=Decimal("-1")) for index in range(60)]
    result = timeframe_context(values, symbol=Symbol.BTC_USDT,
                               timeframe=ContextTimeframe.FIVE_MINUTES,
                               as_of=NOW, config=CONFIG)
    assert result.trend_state in {TrendState.DOWN, TrendState.STRONG_DOWN}


def test_volatility_state_low_and_extreme():
    flat = [aggregate(index, step=Decimal("0.0001")) for index in range(60)]
    low = timeframe_context(flat, symbol=Symbol.BTC_USDT,
                            timeframe=ContextTimeframe.FIVE_MINUTES, as_of=NOW, config=CONFIG)
    assert low.volatility_state is VolatilityState.LOW
    volatile = []
    for index in range(60):
        value = aggregate(index)
        price = Decimal("100") if index % 2 else Decimal("200")
        semantic = value.model_dump(mode="python", exclude={"fingerprint"})
        semantic.update(open=price, high=price+1, low=price-1, close=price)
        from monster.common.fingerprint import fingerprint
        volatile.append(type(value)(**semantic, fingerprint=fingerprint(semantic)))
    high = timeframe_context(volatile, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES, as_of=NOW, config=CONFIG)
    assert high.volatility_state is VolatilityState.EXTREME


def test_full_bull_alignment():
    value = make_multi(Symbol.BTC_USDT)
    assert value.alignment_state is AlignmentState.BULL_LEAN
    strong = {tf: TrendState.STRONG_UP for tf in ContextTimeframe}
    assert make_multi(Symbol.BTC_USDT, trends=strong).alignment_state is AlignmentState.FULL_BULL_ALIGNMENT


def test_mixed_alignment_and_disagreement():
    trends = {tf: (TrendState.UP if index % 2 else TrendState.DOWN) for index, tf in enumerate(ContextTimeframe)}
    value = make_multi(Symbol.BTC_USDT, trends=trends)
    assert value.alignment_state is AlignmentState.MIXED
    assert value.disagreements


def test_insufficient_timeframe_data():
    contexts = {ContextTimeframe.FIVE_MINUTES: context(timeframe=ContextTimeframe.FIVE_MINUTES)}
    value = multi_timeframe_snapshot(contexts, symbol=Symbol.BTC_USDT, as_of=NOW)
    assert value.alignment_state is AlignmentState.INSUFFICIENT_DATA


def test_breadth_denominator_all_twelve():
    values = {symbol: make_multi(symbol) for symbol in Symbol}
    breadth = breadth_snapshot(values, as_of=NOW, configured_universe=12)
    metric = breadth.metrics["1h"]
    assert metric.positive_symbols == metric.valid_symbols == 12
    assert metric.positive_ratio == Decimal("1")


def test_breadth_denominator_with_missing_symbols_is_explicit():
    values = {symbol: make_multi(symbol) for symbol in tuple(Symbol)[:9]}
    breadth = breadth_snapshot(values, as_of=NOW, configured_universe=12)
    metric = breadth.metrics["1h"]
    assert metric.valid_symbols == 9 and metric.configured_universe == 12
    assert metric.positive_ratio == Decimal("1")


def test_breadth_equal_weight_median_dispersion_and_sma_counts():
    values = {}
    for index, symbol in enumerate(tuple(Symbol)[:3]):
        values[symbol] = make_multi(symbol, returns={ContextTimeframe.ONE_HOUR: Decimal(index-1)/100})
    metric = breadth_snapshot(values, as_of=NOW, configured_universe=12).metrics["1h"]
    assert metric.equal_weight_return == 0 and metric.median_return == 0
    assert metric.dispersion is not None
    assert metric.above_sma20_valid == 3 and metric.above_sma50_valid == 3


def test_relative_strength_against_btc():
    values = {
        Symbol.BTC_USDT: make_multi(Symbol.BTC_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.01")}),
        Symbol.ETH_USDT: make_multi(Symbol.ETH_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.02")}),
    }
    breadth = breadth_snapshot(values, as_of=NOW, configured_universe=12)
    rows = relative_strength(values, breadth, as_of=NOW, config=CONFIG)
    eth = next(item for item in rows if item.symbol is Symbol.ETH_USDT and item.timeframe is ContextTimeframe.ONE_HOUR)
    assert eth.btc_relative == Decimal("0.01")


def test_relative_strength_against_eth():
    values = {
        Symbol.BTC_USDT: make_multi(Symbol.BTC_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.03")}),
        Symbol.ETH_USDT: make_multi(Symbol.ETH_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.01")}),
    }
    breadth = breadth_snapshot(values, as_of=NOW, configured_universe=12)
    btc = next(item for item in relative_strength(values, breadth, as_of=NOW, config=CONFIG)
               if item.symbol is Symbol.BTC_USDT and item.timeframe is ContextTimeframe.ONE_HOUR)
    assert btc.eth_relative == Decimal("0.02")


def test_relative_strength_equal_weight_benchmark():
    values = {
        Symbol.BTC_USDT: make_multi(Symbol.BTC_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0")}),
        Symbol.ETH_USDT: make_multi(Symbol.ETH_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.02")}),
    }
    breadth = breadth_snapshot(values, as_of=NOW, configured_universe=12)
    rows = relative_strength(values, breadth, as_of=NOW, config=CONFIG)
    eth = next(item for item in rows if item.symbol is Symbol.ETH_USDT and item.timeframe is ContextTimeframe.ONE_HOUR)
    assert eth.market_relative == Decimal("0.01")


def test_future_benchmark_is_blocked():
    values = {Symbol.BTC_USDT: make_multi(Symbol.BTC_USDT, as_of=NOW+timedelta(minutes=1))}
    with pytest.raises(ValueError, match="future breadth"):
        breadth_snapshot(values, as_of=NOW, configured_universe=12)


def test_future_timeframe_context_is_blocked():
    future = context(as_of=NOW+timedelta(hours=1))
    with pytest.raises(ValueError, match="future timeframe"):
        multi_timeframe_snapshot({ContextTimeframe.ONE_HOUR: future}, symbol=Symbol.BTC_USDT, as_of=NOW)


def test_market_leadership_btc_led():
    returns = {ContextTimeframe.ONE_HOUR: Decimal("-0.01")}
    values = {symbol: make_multi(symbol, returns=returns) for symbol in Symbol}
    values[Symbol.BTC_USDT] = make_multi(Symbol.BTC_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.02")})
    leadership = leadership_snapshot(values, breadth_snapshot(values, as_of=NOW, configured_universe=12), as_of=NOW, config=CONFIG)
    assert leadership.state is LeadershipState.NARROW_BTC_LED


def test_market_leadership_alt_led():
    values = {symbol: make_multi(symbol, returns={ContextTimeframe.ONE_HOUR: Decimal("0.02")}) for symbol in Symbol}
    values[Symbol.BTC_USDT] = make_multi(Symbol.BTC_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0")})
    values[Symbol.ETH_USDT] = make_multi(Symbol.ETH_USDT, returns={ContextTimeframe.ONE_HOUR: Decimal("0.005")})
    leadership = leadership_snapshot(values, breadth_snapshot(values, as_of=NOW, configured_universe=12), as_of=NOW, config=CONFIG)
    assert leadership.state is LeadershipState.ALT_LED_RISK_ON


def test_market_leadership_narrow_participation():
    values = {}
    for index, symbol in enumerate(Symbol):
        value = Decimal("0.001") if index < 3 else Decimal("-0.001")
        values[symbol] = make_multi(symbol, returns={ContextTimeframe.ONE_HOUR: value})
    leadership = leadership_snapshot(values, breadth_snapshot(values, as_of=NOW, configured_universe=12), as_of=NOW, config=CONFIG)
    assert leadership.state in {LeadershipState.NARROW_MARKET, LeadershipState.RISK_OFF}


def test_quote_adjusted_return_formula():
    assert approximate_usd_adjusted_return(Decimal("0.10"), Decimal("-0.01")) == Decimal("0.0890")
    assert approximate_usd_adjusted_return(None, Decimal("0")) is None


def test_market_context_snapshot_is_deterministic_and_immutable():
    values = {symbol: make_multi(symbol) for symbol in Symbol}
    stable = stablecoin_snapshot([], as_of=NOW, config=CONFIG)
    first = market_context_snapshot(values, stable, as_of=NOW, config=CONFIG)
    second = market_context_snapshot(values, stable, as_of=NOW, config=CONFIG)
    assert first.fingerprint == second.fingerprint and first == second
    with pytest.raises(Exception):
        first.quality_issues = ()


def test_point_in_time_timeframe_excludes_future_aggregate():
    values = [aggregate(index) for index in range(60)]
    future = aggregate(60).model_copy(update={"observed_at": NOW+timedelta(minutes=1)})
    # The copied fingerprint is invalid only if revalidated; selection must ignore it first.
    result = timeframe_context([*values, future], symbol=Symbol.BTC_USDT,
                               timeframe=ContextTimeframe.FIVE_MINUTES,
                               as_of=NOW, config=CONFIG)
    assert future.fingerprint not in result.evidence_fingerprints


def test_context_outage_is_nonfinancial_and_unavailable_or_partial():
    stable = stablecoin_snapshot([], as_of=NOW, config=CONFIG)
    result = market_context_snapshot({}, stable, as_of=NOW, config=CONFIG)
    assert result.health.affects_financial_readiness is False
    assert result.health.state.value == "UNAVAILABLE"


def test_missing_long_timeframes_make_context_health_partial():
    contexts = {
        timeframe: context(symbol=Symbol.BTC_USDT, timeframe=timeframe)
        for timeframe in (ContextTimeframe.ONE_MINUTE, ContextTimeframe.FIVE_MINUTES,
                          ContextTimeframe.FIFTEEN_MINUTES)
    }
    partial = {Symbol.BTC_USDT: multi_timeframe_snapshot(contexts, symbol=Symbol.BTC_USDT, as_of=NOW)}
    stable = stablecoin_snapshot([ ], as_of=NOW, config=CONFIG)
    result = market_context_snapshot(partial, stable, as_of=NOW, config=CONFIG)
    assert result.health.state.value == "PARTIAL"
    assert result.health.affects_financial_readiness is False
