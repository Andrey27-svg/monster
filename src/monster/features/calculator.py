from __future__ import annotations

from datetime import UTC, datetime
import hashlib

from monster.features.indicators import (
    atr,
    bollinger_bands,
    ema,
    price_momentum,
    realized_volatility,
    rolling_mean_ratio_zscore,
    rsi_wilder,
    simple_return,
    sma,
)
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
from monster.market.models import Candle, Symbol, Timeframe


class FeatureCalculator:
    REQUIRED_CANDLES = 61

    def __init__(self, *, max_age_seconds: float = 120.0) -> None:
        self._max_age_seconds = max_age_seconds

    @property
    def config_fingerprint(self) -> str:
        payload = f"features-v1:{self.REQUIRED_CANDLES}:{self._max_age_seconds}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def calculate(
        self,
        candles: list[Candle],
        *,
        symbol: Symbol,
        timeframe: Timeframe,
        as_of: datetime | None = None,
        now: datetime | None = None,
    ) -> FeatureSnapshot:
        calculation_time = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff = as_of.astimezone(UTC) if as_of is not None else None
        eligible = [
            candle
            for candle in candles
            if cutoff is None or candle.close_time <= cutoff
        ]
        issues = self._sequence_issues(eligible, symbol, timeframe)
        last = max(eligible, key=lambda candle: candle.open_time) if eligible else None
        age_seconds = (
            max(0.0, (calculation_time - last.close_time).total_seconds())
            if last is not None
            else None
        )
        is_fresh = age_seconds is not None and age_seconds <= self._max_age_seconds
        common = {
            "symbol": symbol,
            "timeframe": timeframe,
            "timestamp": last.close_time if last is not None else None,
            "calculated_at": calculation_time,
            "source_candle_open_time": last.open_time if last is not None else None,
            "source_candle_close_time": last.close_time if last is not None else None,
        }
        if issues:
            return FeatureSnapshot(
                **common,
                data_quality=DataQuality(
                    state=FeatureState.INVALID_DATA,
                    candle_count=len(eligible),
                    required_candle_count=self.REQUIRED_CANDLES,
                    missing_candle_count=max(0, self.REQUIRED_CANDLES - len(eligible)),
                    is_fresh=is_fresh,
                    age_seconds=age_seconds,
                    is_contiguous="candle_gap" not in issues
                    and "non_monotonic_sequence" not in issues,
                    closed_candles_only="forming_candle_present" not in issues,
                    issues=tuple(issues),
                ),
                features=None,
            )
        if len(eligible) < self.REQUIRED_CANDLES:
            return FeatureSnapshot(
                **common,
                data_quality=DataQuality(
                    state=FeatureState.INSUFFICIENT_DATA,
                    candle_count=len(eligible),
                    required_candle_count=self.REQUIRED_CANDLES,
                    missing_candle_count=self.REQUIRED_CANDLES - len(eligible),
                    is_fresh=is_fresh,
                    age_seconds=age_seconds,
                    is_contiguous=True,
                    closed_candles_only=True,
                    issues=("insufficient_history",),
                ),
                features=None,
            )

        closes = [float(candle.close) for candle in eligible]
        highs = [float(candle.high) for candle in eligible]
        lows = [float(candle.low) for candle in eligible]
        volumes = [float(candle.volume) for candle in eligible]
        sma_20 = sma(closes, 20)
        sma_50 = sma(closes, 50)
        ema_20 = ema(closes, 20)
        ema_50 = ema(closes, 50)
        middle, upper, lower, bandwidth, band_position = bollinger_bands(closes)
        average_volume, volume_ratio, volume_zscore = rolling_mean_ratio_zscore(volumes)
        recent_high = max(highs[-20:])
        recent_low = min(lows[-20:])
        current_close = closes[-1]

        quote_values: list[float] | None = None
        if all(candle.quote_volume is not None for candle in eligible[-20:]):
            quote_values = [float(candle.quote_volume) for candle in eligible]
        if quote_values is not None:
            quote_average, quote_ratio, quote_zscore = rolling_mean_ratio_zscore(
                quote_values
            )
            quality_issues: tuple[str, ...] = ()
        else:
            quote_average = quote_ratio = quote_zscore = None
            quality_issues = ("quote_volume_unavailable",)

        features = FeatureValues(
            returns=ReturnFeatures(
                return_1m=simple_return(closes, 1),
                return_5m=simple_return(closes, 5),
                return_15m=simple_return(closes, 15),
                return_60m=simple_return(closes, 60),
            ),
            moving_averages=MovingAverageFeatures(
                sma_20=sma_20,
                sma_50=sma_50,
                ema_20=ema_20,
                ema_50=ema_50,
            ),
            rsi_14=rsi_wilder(closes, 14),
            bollinger=BollingerFeatures(
                middle=middle,
                upper=upper,
                lower=lower,
                bandwidth=bandwidth,
                position=band_position,
            ),
            volatility=VolatilityFeatures(
                realized_15m=realized_volatility(closes, 15),
                realized_60m=realized_volatility(closes, 60),
                atr_14=atr(highs, lows, closes, 14),
            ),
            momentum=MomentumFeatures(
                momentum_5m=price_momentum(closes, 5),
                momentum_15m=price_momentum(closes, 15),
                momentum_60m=price_momentum(closes, 60),
            ),
            volume=VolumeFeatures(
                average_volume_20=average_volume,
                volume_ratio=volume_ratio,
                volume_zscore=volume_zscore,
                average_quote_volume_20=quote_average,
                quote_volume_ratio=quote_ratio,
                quote_volume_zscore=quote_zscore,
            ),
            market_structure=MarketStructureFeatures(
                distance_from_sma_20=current_close / sma_20 - 1.0,
                distance_from_sma_50=current_close / sma_50 - 1.0,
                ema_20_vs_ema_50=ema_20 / ema_50 - 1.0,
                current_close=current_close,
                recent_20_high=recent_high,
                recent_20_low=recent_low,
                recent_20_range=recent_high - recent_low,
                recent_20_range_pct=(recent_high - recent_low) / current_close,
                distance_from_recent_20_high=current_close / recent_high - 1.0,
                distance_from_recent_20_low=current_close / recent_low - 1.0,
            ),
        )
        return FeatureSnapshot(
            **common,
            data_quality=DataQuality(
                state=FeatureState.READY,
                candle_count=len(eligible),
                required_candle_count=self.REQUIRED_CANDLES,
                missing_candle_count=0,
                is_fresh=is_fresh,
                age_seconds=age_seconds,
                is_contiguous=True,
                closed_candles_only=True,
                issues=quality_issues,
            ),
            features=features,
        )

    @staticmethod
    def _sequence_issues(
        candles: list[Candle], symbol: Symbol, timeframe: Timeframe
    ) -> list[str]:
        issues: list[str] = []
        if any(candle.symbol != symbol for candle in candles):
            issues.append("mixed_symbols")
        if any(candle.timeframe != timeframe for candle in candles):
            issues.append("mixed_timeframes")
        if any(not candle.is_closed for candle in candles):
            issues.append("forming_candle_present")
        for previous, current in zip(candles, candles[1:]):
            if current.open_time <= previous.open_time:
                if "non_monotonic_sequence" not in issues:
                    issues.append("non_monotonic_sequence")
            elif current.open_time - previous.open_time != timeframe.duration:
                if "candle_gap" not in issues:
                    issues.append("candle_gap")
        return issues
