from __future__ import annotations

from datetime import UTC, datetime

from monster.features.models import (
    BollingerFeatures,
    DataQuality,
    FeatureSnapshot,
    FeatureState,
    FeatureValues,
    MarketStructureFeatures,
    MomentumFeatures,
    MovingAverageFeatures,
    ReturnFeatures,
    VolatilityFeatures,
    VolumeFeatures,
)
from monster.market.models import Symbol, Timeframe


def make_snapshot(
    symbol: Symbol = Symbol.BTC_USDT,
    *,
    state: FeatureState = FeatureState.READY,
    fresh: bool = True,
) -> FeatureSnapshot:
    now = datetime.now(UTC)
    features = None
    if state is FeatureState.READY:
        features = FeatureValues(
            returns=ReturnFeatures(
                return_1m=0.0,
                return_5m=0.0,
                return_15m=0.0,
                return_60m=0.0,
            ),
            moving_averages=MovingAverageFeatures(
                sma_20=100.0,
                sma_50=100.0,
                ema_20=100.0,
                ema_50=100.0,
            ),
            rsi_14=50.0,
            bollinger=BollingerFeatures(
                middle=100.0,
                upper=102.0,
                lower=98.0,
                bandwidth=0.01,
                position=0.5,
            ),
            volatility=VolatilityFeatures(
                realized_15m=0.0001,
                realized_60m=0.0001,
                atr_14=0.1,
            ),
            momentum=MomentumFeatures(
                momentum_5m=0.0,
                momentum_15m=0.0,
                momentum_60m=0.0,
            ),
            volume=VolumeFeatures(
                average_volume_20=100.0,
                volume_ratio=1.0,
                volume_zscore=0.0,
                average_quote_volume_20=10_000.0,
                quote_volume_ratio=1.0,
                quote_volume_zscore=0.0,
            ),
            market_structure=MarketStructureFeatures(
                distance_from_sma_20=0.0,
                distance_from_sma_50=0.0,
                ema_20_vs_ema_50=0.0,
                current_close=100.0,
                recent_20_high=101.0,
                recent_20_low=99.0,
                recent_20_range=2.0,
                recent_20_range_pct=0.02,
                distance_from_recent_20_high=-0.01,
                distance_from_recent_20_low=100 / 99 - 1,
            ),
        )
    return FeatureSnapshot(
        symbol=symbol,
        timeframe=Timeframe.ONE_MINUTE,
        timestamp=now,
        calculated_at=now,
        source_candle_open_time=now,
        source_candle_close_time=now,
        data_quality=DataQuality(
            state=state,
            candle_count=61 if state is FeatureState.READY else 10,
            required_candle_count=61,
            missing_candle_count=0 if state is FeatureState.READY else 51,
            is_fresh=fresh,
            age_seconds=0.0 if fresh else 300.0,
            is_contiguous=True,
            closed_candles_only=True,
            issues=() if state is FeatureState.READY else (state.value,),
        ),
        features=features,
    )


def update_feature_group(snapshot: FeatureSnapshot, group: str, **values) -> FeatureSnapshot:
    assert snapshot.features is not None
    current_group = getattr(snapshot.features, group)
    updated_group = current_group.model_copy(update=values)
    features = snapshot.features.model_copy(update={group: updated_group})
    return snapshot.model_copy(update={"features": features})
