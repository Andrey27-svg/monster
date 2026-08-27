from __future__ import annotations

from datetime import UTC, datetime
from statistics import median
from collections.abc import Mapping, Sequence

from monster.common.fingerprint import fingerprint
from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureSnapshot, FeatureState
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.venue import ConsensusState, CrossExchangeSnapshot, ExchangeVenue
from monster.regime.config import RegimeConfig
from monster.regime.indicators import (
    clamp,
    mad,
    minute_returns,
    pearson,
    percentile,
    robust_zscore,
    rolling_volatilities,
    safe_return,
    signed_tanh,
)
from monster.regime.models import (
    BreadthMetrics,
    CorrelationMetrics,
    DataAvailability,
    DispersionMetrics,
    MarketRegimeSnapshot,
    RegimeState,
    SystemicAnchor,
    VolatilityMetrics,
)


class MarketRegimeEngine:
    """Pure multi-asset classifier over closed normalized OHLCV available at T."""

    def __init__(self, config: RegimeConfig | None = None) -> None:
        self.config = config or RegimeConfig()
        self._features = FeatureCalculator(max_age_seconds=120.0)

    def calculate(
        self,
        candles: Mapping[Symbol, Sequence[Candle]],
        *,
        as_of: datetime,
        cross_exchange: Mapping[Symbol, CrossExchangeSnapshot] | None = None,
    ) -> MarketRegimeSnapshot:
        cutoff = _utc(as_of)
        eligible: dict[Symbol, list[Candle]] = {
            symbol: [item for item in values if item.close_time <= cutoff]
            for symbol, values in candles.items()
        }
        feature_snapshots: dict[Symbol, FeatureSnapshot] = {}
        source_fingerprints: dict[str, str] = {}
        for symbol, values in eligible.items():
            bounded = values[-self.config.required_candles :]
            source_fingerprints[symbol.value] = fingerprint(
                {
                    "count": len(bounded),
                    "first": _candle_identity(bounded[0]) if bounded else None,
                    "last": _candle_identity(bounded[-1]) if bounded else None,
                }
            )
            feature_snapshots[symbol] = self._features.calculate(
                bounded,
                symbol=symbol,
                timeframe=Timeframe.ONE_MINUTE,
                as_of=cutoff,
                now=cutoff,
            )
        ready = {
            symbol: snapshot
            for symbol, snapshot in feature_snapshots.items()
            if snapshot.data_quality.state is FeatureState.READY
            and snapshot.features is not None
            and snapshot.data_quality.is_fresh
        }
        stale = {
            symbol
            for symbol, snapshot in feature_snapshots.items()
            if snapshot.data_quality.state is FeatureState.READY
            and snapshot.features is not None
            and not snapshot.data_quality.is_fresh
        }
        availability: dict[str, DataAvailability] = {
            "ohlcv": (
                DataAvailability.AVAILABLE
                if len(ready) == len(candles) and ready
                else DataAvailability.DEGRADED
                if ready
                else DataAvailability.STALE
                if stale
                else DataAvailability.MISSING
            )
        }
        breadth = self._breadth(tuple(ready.values())) if ready else None
        breadth_score = self._breadth_score(breadth)
        availability["breadth"] = (
            DataAvailability.AVAILABLE
            if len(ready) >= self.config.minimum_symbols
            else DataAvailability.DEGRADED
            if ready
            else DataAvailability.MISSING
        )
        trends = {
            symbol: self._symbol_trend(snapshot)
            for symbol, snapshot in ready.items()
        }
        trend_score = self._aggregate_trend(trends)
        btc_anchor = self._anchor(Symbol.BTC_USDT, ready, trends)
        eth_anchor = self._anchor(Symbol.ETH_USDT, ready, trends)
        availability["anchors"] = (
            DataAvailability.AVAILABLE
            if btc_anchor.availability is DataAvailability.AVAILABLE
            and eth_anchor.availability is DataAvailability.AVAILABLE
            else DataAvailability.MISSING
        )
        return_series = {
            symbol: _return_series(eligible[symbol], self.config.correlation_window)
            for symbol in ready
        }
        correlation = self._correlation(return_series)
        correlation_score = (
            clamp(max(0.0, correlation.median_pairwise or 0.0))
            if correlation is not None
            else 0.0
        )
        availability["correlation"] = (
            DataAvailability.AVAILABLE
            if correlation and correlation.pairs_available > 0
            else DataAvailability.MISSING
        )
        volatility = self._volatility(eligible, tuple(ready))
        volatility_score = self._volatility_score(volatility)
        availability["volatility"] = (
            DataAvailability.AVAILABLE
            if volatility and volatility.ratio is not None
            else DataAvailability.MISSING
        )
        dispersion = self._dispersion(tuple(ready.values())) if ready else None
        dispersion_score = (
            clamp(
                max(
                    (dispersion.mad_return_15m or 0.0) / 0.015,
                    (dispersion.max_absolute_deviation or 0.0) / 0.10,
                )
            )
            if dispersion is not None
            else 0.0
        )
        availability["dispersion"] = (
            DataAvailability.AVAILABLE if dispersion else DataAvailability.MISSING
        )
        cross_score, liquidity_score, cross_availability, liquidity_availability = (
            self._cross_exchange(cross_exchange or {}, cutoff)
        )
        availability["cross_exchange"] = cross_availability
        availability["liquidity"] = liquidity_availability
        available_required = sum(
            availability[name] is DataAvailability.AVAILABLE
            for name in (
                "ohlcv",
                "breadth",
                "anchors",
                "correlation",
                "volatility",
                "dispersion",
            )
        )
        data_quality_score = available_required / 6.0
        uncertain = (
            len(ready) < self.config.minimum_symbols
            or availability["anchors"] is not DataAvailability.AVAILABLE
            or data_quality_score < 0.75
        )
        regime = self._classify(
            trend_score=trend_score,
            breadth_score=breadth_score,
            volatility_score=volatility_score,
            uncertain=uncertain,
        )
        reasons = self._reasons(
            regime,
            trend_score,
            breadth,
            volatility,
            correlation,
            cross_availability,
        )
        cross_fingerprints = {
            symbol.value: item.snapshot_fingerprint
            for symbol, item in sorted(
                (cross_exchange or {}).items(), key=lambda pair: pair[0].value
            )
            if item.as_of <= cutoff
        }
        source_fingerprints.update(
            {f"cross:{key}": value for key, value in cross_fingerprints.items()}
        )
        semantic_input = {
            "as_of": cutoff,
            "sources": source_fingerprints,
            "symbols": tuple(symbol.value for symbol in sorted(ready, key=lambda x: x.value)),
            "features": {
                symbol.value: snapshot.features
                for symbol, snapshot in sorted(ready.items(), key=lambda pair: pair[0].value)
            },
        }
        input_fingerprint = fingerprint(semantic_input)
        values = {
            "as_of": cutoff,
            "regime": regime,
            "trend_score": trend_score,
            "breadth_score": breadth_score,
            "volatility_score": volatility_score,
            "correlation_score": correlation_score,
            "dispersion_score": dispersion_score,
            "liquidity_score": liquidity_score,
            "cross_exchange_score": cross_score,
            "data_quality_score": data_quality_score,
            "breadth": breadth,
            "correlation": correlation,
            "volatility": volatility,
            "dispersion": dispersion,
            "btc_state": btc_anchor,
            "eth_state": eth_anchor,
            "symbols_available": len(ready),
            "symbols_total": max(1, len(candles)),
            "availability": availability,
            "version": self.config.regime_version,
            "config_fingerprint": self.config.config_fingerprint,
            "input_fingerprint": input_fingerprint,
            "source_fingerprints": source_fingerprints,
            "reason_codes": reasons,
        }
        return MarketRegimeSnapshot(
            **values,
            snapshot_fingerprint=fingerprint(values),
        )

    @staticmethod
    def _symbol_trend(snapshot: FeatureSnapshot) -> float:
        assert snapshot.features is not None
        values = snapshot.features
        current = values.market_structure.current_close
        ema20_distance = current / values.moving_averages.ema_20 - 1.0
        components = (
            signed_tanh(values.returns.return_15m, 0.015),
            signed_tanh(values.returns.return_60m, 0.03),
            signed_tanh(ema20_distance, 0.015),
            signed_tanh(values.market_structure.ema_20_vs_ema_50, 0.02),
        )
        return clamp(sum(components) / len(components), -1.0, 1.0)

    @staticmethod
    def _aggregate_trend(trends: Mapping[Symbol, float]) -> float:
        if not trends:
            return 0.0
        universe = median(trends.values())
        btc = trends.get(Symbol.BTC_USDT, universe)
        eth = trends.get(Symbol.ETH_USDT, universe)
        return clamp(0.30 * btc + 0.20 * eth + 0.50 * universe, -1.0, 1.0)

    def _anchor(
        self,
        symbol: Symbol,
        ready: Mapping[Symbol, FeatureSnapshot],
        trends: Mapping[Symbol, float],
    ) -> SystemicAnchor:
        snapshot = ready.get(symbol)
        if snapshot is None or snapshot.features is None:
            return SystemicAnchor(symbol=symbol, availability=DataAvailability.MISSING)
        returns = snapshot.features.returns
        return SystemicAnchor(
            symbol=symbol,
            availability=DataAvailability.AVAILABLE,
            return_1m=returns.return_1m,
            return_5m=returns.return_5m,
            return_15m=returns.return_15m,
            return_60m=returns.return_60m,
            trend_score=trends[symbol],
        )

    def _breadth(self, snapshots: Sequence[FeatureSnapshot]) -> BreadthMetrics:
        values = [item.features for item in snapshots if item.features is not None]
        total = len(values)
        returns15 = [item.returns.return_15m for item in values]
        return BreadthMetrics(
            positive_5m=sum(item.returns.return_5m > 0 for item in values) / total,
            positive_15m=sum(item.returns.return_15m > 0 for item in values) / total,
            positive_60m=sum(item.returns.return_60m > 0 for item in values) / total,
            below_ema20=sum(
                item.market_structure.current_close < item.moving_averages.ema_20
                for item in values
            ) / total,
            below_ema50=sum(
                item.market_structure.current_close < item.moving_averages.ema_50
                for item in values
            ) / total,
            strong_negative_momentum=sum(
                item.momentum.momentum_15m <= -self.config.strong_momentum
                for item in values
            ) / total,
            strong_positive_momentum=sum(
                item.momentum.momentum_15m >= self.config.strong_momentum
                for item in values
            ) / total,
            median_return_15m=median(returns15),
        )

    @staticmethod
    def _breadth_score(value: BreadthMetrics | None) -> float:
        if value is None:
            return 0.0
        direction = (
            (2 * value.positive_5m - 1)
            + (2 * value.positive_15m - 1)
            + (2 * value.positive_60m - 1)
            + (1 - 2 * value.below_ema20)
            + (1 - 2 * value.below_ema50)
            + (value.strong_positive_momentum - value.strong_negative_momentum)
        ) / 6.0
        return clamp(direction, -1.0, 1.0)

    def _correlation(
        self,
        series: Mapping[Symbol, tuple[tuple[datetime, ...], tuple[float, ...]]],
    ) -> CorrelationMetrics | None:
        btc = series.get(Symbol.BTC_USDT)
        if not btc:
            return None
        btc_values = []
        pairwise = []
        symbols = sorted(series, key=lambda item: item.value)
        for symbol in symbols:
            if symbol is Symbol.BTC_USDT:
                continue
            value = _correlate_indexed(btc, series[symbol])
            if value is not None:
                btc_values.append(value)
        for index, left in enumerate(symbols):
            for right in symbols[index + 1 :]:
                value = _correlate_indexed(series[left], series[right])
                if value is not None:
                    pairwise.append(value)
        if not pairwise and not btc_values:
            return None
        return CorrelationMetrics(
            median_to_btc=median(btc_values) if btc_values else None,
            median_pairwise=median(pairwise) if pairwise else None,
            pairs_available=len(pairwise),
        )

    def _volatility(
        self,
        candles: Mapping[Symbol, Sequence[Candle]],
        symbols: Sequence[Symbol],
    ) -> VolatilityMetrics | None:
        current_values = []
        baselines = []
        for symbol in symbols:
            closes = [float(item.close) for item in candles[symbol]][
                -self.config.required_candles :
            ]
            values = rolling_volatilities(
                minute_returns(closes), self.config.volatility_window
            )
            if not values:
                continue
            current_values.append(values[-1])
            baselines.extend(values[-self.config.volatility_baseline_window - 1 : -1])
        if not current_values or not baselines:
            return None
        current = median(current_values)
        center, deviation, zscore = robust_zscore(current, baselines)
        ratio = current / center if center and center > 0 else None
        return VolatilityMetrics(
            current_median=current,
            past_median=center,
            past_mad=deviation,
            ratio=ratio,
            robust_zscore=zscore,
        )

    @staticmethod
    def _volatility_score(value: VolatilityMetrics | None) -> float:
        if value is None or value.ratio is None:
            return 0.0
        return clamp((value.ratio - 1.0) / 2.0)

    @staticmethod
    def _dispersion(snapshots: Sequence[FeatureSnapshot]) -> DispersionMetrics:
        values = sorted(
            item.features.returns.return_15m
            for item in snapshots
            if item.features is not None
        )
        return DispersionMetrics(
            median_return_15m=median(values),
            mad_return_15m=mad(values),
            iqr_return_15m=(percentile(values, 0.75) or 0.0)
            - (percentile(values, 0.25) or 0.0),
            max_absolute_deviation=max(abs(item - median(values)) for item in values),
        )

    def _cross_exchange(
        self,
        snapshots: Mapping[Symbol, CrossExchangeSnapshot],
        as_of: datetime,
    ) -> tuple[float | None, float | None, DataAvailability, DataAvailability]:
        visible = [item for item in snapshots.values() if item.as_of <= as_of]
        if not visible:
            return None, None, DataAvailability.MISSING, DataAvailability.NOT_APPLICABLE
        agreement = []
        liquidity = []
        degraded = False
        for item in visible:
            if item.venue_count < 2 or item.consensus_state in {
                ConsensusState.INSUFFICIENT_DATA,
                ConsensusState.STALE,
                ConsensusState.DEGRADED,
            }:
                degraded = True
            if item.price_divergence_bps is not None:
                agreement.append(
                    1.0
                    - clamp(
                        float(item.price_divergence_bps)
                        / self.config.cross_exchange_significant_bps
                    )
                )
            for observation in item.venues.values():
                if observation.spread_bps is not None:
                    liquidity.append(1.0 - clamp(float(observation.spread_bps) / 20.0))
        cross_state = (
            DataAvailability.DEGRADED
            if degraded or not agreement
            else DataAvailability.AVAILABLE
        )
        liquidity_state = (
            DataAvailability.AVAILABLE
            if liquidity
            else DataAvailability.NOT_APPLICABLE
        )
        return (
            sum(agreement) / len(agreement) if agreement else None,
            sum(liquidity) / len(liquidity) if liquidity else None,
            cross_state,
            liquidity_state,
        )

    def _classify(
        self,
        *,
        trend_score: float,
        breadth_score: float,
        volatility_score: float,
        uncertain: bool,
    ) -> RegimeState:
        if uncertain:
            return RegimeState.UNCERTAIN
        if volatility_score >= self.config.high_volatility_score:
            return RegimeState.HIGH_VOLATILITY
        if (
            trend_score >= self.config.trend_threshold
            and breadth_score >= self.config.sideways_threshold
        ):
            return RegimeState.BULL_TREND
        if (
            trend_score <= -self.config.trend_threshold
            and breadth_score <= -self.config.sideways_threshold
        ):
            return RegimeState.BEAR_TREND
        if (
            abs(trend_score) <= self.config.sideways_threshold
            and abs(breadth_score) <= self.config.trend_threshold
        ):
            return RegimeState.SIDEWAYS
        return RegimeState.TRANSITION

    @staticmethod
    def _reasons(
        regime: RegimeState,
        trend: float,
        breadth: BreadthMetrics | None,
        volatility: VolatilityMetrics | None,
        correlation: CorrelationMetrics | None,
        cross_state: DataAvailability,
    ) -> tuple[str, ...]:
        reasons = [f"REGIME_{regime.value}"]
        if trend >= 0.22:
            reasons.append("TREND_POSITIVE")
        elif trend <= -0.22:
            reasons.append("TREND_NEGATIVE")
        if breadth:
            if breadth.positive_15m >= 0.75:
                reasons.append("BREADTH_POSITIVE")
            elif breadth.positive_15m <= 0.25:
                reasons.append("BREADTH_NEGATIVE")
        if volatility and volatility.ratio and volatility.ratio >= 2.0:
            reasons.append("VOLATILITY_SPIKE")
        if correlation and (correlation.median_pairwise or 0.0) >= 0.75:
            reasons.append("CORRELATION_ELEVATED")
        if cross_state is DataAvailability.DEGRADED:
            reasons.append("VENUE_DIVERGENCE_OR_MISSING")
        return tuple(reasons)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(UTC)


def _candle_identity(candle: Candle) -> dict[str, object]:
    return {
        "symbol": candle.symbol,
        "timeframe": candle.timeframe,
        "open_time": candle.open_time,
        "close_time": candle.close_time,
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
        "quote_volume": candle.quote_volume,
        "closed": candle.is_closed,
        "source": candle.source,
    }


def _return_series(
    candles: Sequence[Candle], window: int
) -> tuple[tuple[datetime, ...], tuple[float, ...]]:
    values = list(candles)[-window - 1 :]
    return (
        tuple(current.close_time for current in values[1:]),
        tuple(
            float(current.close / previous.close - 1)
            for previous, current in zip(values, values[1:])
        ),
    )


def _correlate_indexed(
    left: tuple[tuple[datetime, ...], tuple[float, ...]],
    right: tuple[tuple[datetime, ...], tuple[float, ...]],
) -> float | None:
    if left[0] == right[0]:
        return pearson(left[1], right[1])
    left_map = dict(zip(*left))
    right_map = dict(zip(*right))
    common = sorted(set(left_map).intersection(right_map))
    return pearson(
        [left_map[item] for item in common],
        [right_map[item] for item in common],
    )
