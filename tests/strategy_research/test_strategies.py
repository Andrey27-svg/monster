from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from monster.features.models import (
    BollingerFeatures, DataQuality, FeatureSnapshot, FeatureState,
    FeatureValues, MarketStructureFeatures, MomentumFeatures,
    MovingAverageFeatures, ReturnFeatures, VolatilityFeatures, VolumeFeatures,
)
from monster.market.models import Symbol, Timeframe
from monster.strategy_research.configs import preregistered_strategies
from monster.strategy_research.models import (
    BenchmarkReturns, ResearchAction, ResearchMarketState,
)


T0 = datetime(2026, 1, 1, tzinfo=UTC)


def state(**changes):
    values = dict(
        return_5m=0.003, return_15m=0.004, return_60m=0.008,
        ema_spread=0.002, distance20=0.01, distance50=0.02,
        volume_ratio=1.5, realized15=0.003, realized60=0.01,
        atr=0.3, rsi=60.0, bollinger=0.7,
        close=100.0, prior_high=99.9, prior_range=0.01,
        previous_vol15=0.001, benchmark15=0.0005, benchmark60=0.001,
        closed=True, feature_time=T0, benchmark_time=T0,
    )
    values.update(changes)
    quality = DataQuality(
        state=FeatureState.READY, candle_count=500, required_candle_count=61,
        missing_candle_count=0, is_fresh=True, age_seconds=0,
        is_contiguous=True, closed_candles_only=values["closed"], issues=(),
    )
    snapshot = FeatureSnapshot(
        symbol=Symbol.SOL_USDT, timeframe=Timeframe.ONE_MINUTE,
        timestamp=values["feature_time"], calculated_at=values["feature_time"],
        source_candle_open_time=values["feature_time"] - timedelta(minutes=1),
        source_candle_close_time=values["feature_time"], data_quality=quality,
        features=FeatureValues(
            returns=ReturnFeatures(
                return_1m=0.001, return_5m=values["return_5m"],
                return_15m=values["return_15m"], return_60m=values["return_60m"],
            ),
            moving_averages=MovingAverageFeatures(sma_20=99, sma_50=98, ema_20=99.5, ema_50=98.5),
            rsi_14=values["rsi"],
            bollinger=BollingerFeatures(middle=99, upper=101, lower=97, bandwidth=.04, position=values["bollinger"]),
            volatility=VolatilityFeatures(realized_15m=values["realized15"], realized_60m=values["realized60"], atr_14=values["atr"]),
            momentum=MomentumFeatures(momentum_5m=0.3, momentum_15m=0.4, momentum_60m=0.8),
            volume=VolumeFeatures(average_volume_20=100, volume_ratio=values["volume_ratio"], volume_zscore=1, average_quote_volume_20=None, quote_volume_ratio=None, quote_volume_zscore=None),
            market_structure=MarketStructureFeatures(
                distance_from_sma_20=values["distance20"], distance_from_sma_50=values["distance50"],
                ema_20_vs_ema_50=values["ema_spread"], current_close=values["close"],
                recent_20_high=101, recent_20_low=97, recent_20_range=4,
                recent_20_range_pct=.04, distance_from_recent_20_high=-.01,
                distance_from_recent_20_low=.03,
            ),
        ),
    )
    benchmark = BenchmarkReturns(
        as_of=values["benchmark_time"], return_5m=0,
        return_15m=values["benchmark15"], return_60m=values["benchmark60"],
        source_symbols=(Symbol.BTC_USDT, Symbol.ETH_USDT),
    )
    return ResearchMarketState(
        symbol=Symbol.SOL_USDT, as_of=T0, feature_snapshot=snapshot,
        benchmark=benchmark, prior_20_high=values["prior_high"],
        prior_20_low=98, prior_20_range_pct=values["prior_range"],
        previous_realized_15m=values["previous_vol15"],
    )


def strategies():
    return {item.spec.family.value: item for item in preregistered_strategies()}


def test_same_input_is_deterministic():
    strategy = strategies()["TREND_FOLLOWING"]
    assert strategy.decide(state()) == strategy.decide(state())


def test_trend_signal():
    assert strategies()["TREND_FOLLOWING"].decide(state()).action is ResearchAction.OPEN_LONG


def test_trend_no_signal():
    assert strategies()["TREND_FOLLOWING"].decide(state(return_60m=-.01)).action is ResearchAction.WATCH


def test_breakout_signal():
    assert strategies()["BREAKOUT"].decide(state()).action is ResearchAction.OPEN_LONG


def test_false_breakout_is_watch():
    assert strategies()["BREAKOUT"].decide(state(volume_ratio=.8)).action is ResearchAction.WATCH


def test_mean_reversion_signal():
    value = state(return_5m=-.004, return_15m=-.01, return_60m=-.02,
                  distance20=-.02, rsi=25, bollinger=-.1, volume_ratio=1,
                  ema_spread=-.01)
    assert strategies()["MEAN_REVERSION"].decide(value).action is ResearchAction.OPEN_LONG


def test_mean_reversion_no_signal():
    assert strategies()["MEAN_REVERSION"].decide(state()).action is ResearchAction.WATCH


def test_volatility_expansion_signal_has_direction():
    assert strategies()["VOLATILITY_EXPANSION"].decide(state()).action is ResearchAction.OPEN_LONG


def test_volatility_without_positive_direction_is_no_signal():
    assert strategies()["VOLATILITY_EXPANSION"].decide(state(return_5m=-.01)).action is ResearchAction.WATCH


def test_relative_strength_signal():
    assert strategies()["RELATIVE_STRENGTH"].decide(state()).action is ResearchAction.OPEN_LONG


def test_relative_strength_requires_benchmark():
    strategy = strategies()["RELATIVE_STRENGTH"]
    assert strategy.decide(state().model_copy(update={"benchmark": None})).action is ResearchAction.NO_ACTION


def test_multi_horizon_momentum_signal():
    assert strategies()["MULTI_HORIZON_MOMENTUM"].decide(state()).action is ResearchAction.OPEN_LONG


def test_multi_horizon_disagreement_is_watch():
    assert strategies()["MULTI_HORIZON_MOMENTUM"].decide(state(return_60m=-.01)).action is ResearchAction.WATCH


def test_forming_candle_is_blocked():
    with pytest.raises(ValidationError, match="forming candle"):
        state(closed=False)


def test_future_feature_is_blocked():
    with pytest.raises(ValidationError, match="future feature"):
        state(feature_time=T0 + timedelta(minutes=1))


def test_future_benchmark_is_blocked():
    with pytest.raises(ValidationError, match="future benchmark"):
        state(benchmark_time=T0 + timedelta(minutes=1))


def test_config_fingerprints_stable_and_unique():
    first = preregistered_strategies(); second = preregistered_strategies()
    assert [x.spec.config_fingerprint for x in first] == [x.spec.config_fingerprint for x in second]
    assert len({x.spec.config_fingerprint for x in first}) == 6


def test_all_strategies_share_spot_1m_and_warmup_contract():
    for strategy in preregistered_strategies():
        assert [value.value for value in strategy.spec.supported_market_types] == ["SPOT"]
        assert strategy.spec.supported_timeframes == (Timeframe.ONE_MINUTE,)
        assert strategy.spec.warmup_candles == 500
