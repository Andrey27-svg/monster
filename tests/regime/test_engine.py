from __future__ import annotations

from decimal import Decimal
from datetime import timedelta

import pytest

from monster.market.models import Symbol
from monster.regime.engine import MarketRegimeEngine
from monster.regime.models import DataAvailability, RegimeState
from tests.regime.helpers import make_market, one_alt_crash, volatility_spike


def calculate(market):
    as_of = market[Symbol.BTC_USDT][-1].close_time
    return MarketRegimeEngine().calculate(market, as_of=as_of)


def test_trend_breadth_correlation_dispersion_and_anchors_are_deterministic() -> None:
    market = make_market()
    first = calculate(market)
    second = calculate(market)

    assert first == second
    assert first.regime is RegimeState.BULL_TREND
    assert first.trend_score > 0
    assert first.breadth_score > 0
    assert first.breadth is not None and first.breadth.positive_15m == 1
    assert first.correlation is not None and first.correlation.pairs_available == 66
    assert first.dispersion is not None
    assert first.btc_state.return_5m is not None
    assert first.eth_state.return_60m is not None


def test_single_alt_crash_is_dispersion_not_market_bear_regime() -> None:
    snapshot = calculate(make_market(return_fn=one_alt_crash))

    assert snapshot.regime not in {RegimeState.BEAR_TREND, RegimeState.UNCERTAIN}
    assert snapshot.dispersion_score > 0
    assert snapshot.breadth is not None
    assert snapshot.breadth.positive_15m > 0.75


def test_volatility_spike_is_high_volatility_with_mixed_breadth() -> None:
    snapshot = calculate(make_market(return_fn=volatility_spike))

    assert snapshot.regime is RegimeState.HIGH_VOLATILITY
    assert snapshot.volatility_score >= 0.65
    assert snapshot.breadth is not None
    assert 0.25 <= snapshot.breadth.positive_15m <= 0.75


def test_insufficient_warmup_and_missing_anchor_are_uncertain() -> None:
    market = make_market(count=60)
    market.pop(Symbol.ETH_USDT)
    snapshot = calculate(market)

    assert snapshot.regime is RegimeState.UNCERTAIN
    assert snapshot.symbols_available == 0
    assert snapshot.availability["anchors"] is DataAvailability.MISSING


def test_malformed_or_missing_symbol_degrades_quality() -> None:
    market = make_market()
    del market[Symbol.SOL_USDT][50]
    market.pop(Symbol.BCH_USDT)
    snapshot = calculate(market)

    assert snapshot.symbols_available == 10
    assert snapshot.data_quality_score < 1
    assert snapshot.availability["ohlcv"] is DataAvailability.DEGRADED


def test_stale_symbols_are_not_treated_as_available() -> None:
    market = make_market()
    as_of = market[Symbol.BTC_USDT][-1].close_time + timedelta(minutes=5)
    snapshot = MarketRegimeEngine().calculate(market, as_of=as_of)

    assert snapshot.regime is RegimeState.UNCERTAIN
    assert snapshot.symbols_available == 0
    assert snapshot.availability["ohlcv"] is DataAvailability.STALE


def test_future_candle_mutation_does_not_change_historical_snapshot() -> None:
    market = make_market(count=182)
    cutoff = market[Symbol.BTC_USDT][-2].close_time
    engine = MarketRegimeEngine()
    original = engine.calculate(market, as_of=cutoff)
    future = market[Symbol.ADA_USDT][-1]
    market[Symbol.ADA_USDT][-1] = future.model_copy(
        update={
            "open": Decimal("900"),
            "high": Decimal("1100"),
            "low": Decimal("800"),
            "close": Decimal("1000"),
        }
    )
    changed = engine.calculate(market, as_of=cutoff)

    assert original == changed


def test_historical_liquidity_is_not_fabricated() -> None:
    snapshot = calculate(make_market())

    assert snapshot.liquidity_score is None
    assert snapshot.availability["liquidity"] is DataAvailability.NOT_APPLICABLE
