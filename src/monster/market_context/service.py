from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.market_context.models import (
    AggregatedCandle, AlignmentState, BreadthMetric, CandleStatus, ContextConfig,
    ContextHealth, ContextHealthState, ContextTimeframe, LeadershipState,
    MarketBreadthSnapshot, MarketContextSnapshot, MarketLeadershipSnapshot,
    MomentumState, MultiTimeframeSnapshot, ProvenanceMode, RelativeStrength,
    RelativeStrengthState, StablecoinHealthSnapshot, TimeframeContext, TrendState,
    VolatilityState,
)


ZERO = Decimal("0")


def _d(value: float | Decimal) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _ema(values: Sequence[float], period: int) -> float:
    result = statistics.fmean(values[:period])
    alpha = 2.0 / (period + 1.0)
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result


def timeframe_context(
    aggregates: Sequence[AggregatedCandle], *, symbol: Symbol,
    timeframe: ContextTimeframe, as_of: datetime, config: ContextConfig,
) -> TimeframeContext:
    current = as_of.astimezone(UTC)
    values = sorted(
        (
            item for item in aggregates
            if item.symbol is symbol and item.timeframe is timeframe
            and item.status is CandleStatus.COMPLETE
            and item.close_time <= current
            and item.observed_at is not None and item.observed_at <= current
        ),
        key=lambda item: item.open_time,
    )
    required = config.sma_short
    latest = values[-1] if values else None
    issues: list[str] = []
    if len(values) < required:
        issues.append("INSUFFICIENT_COMPLETE_CANDLES")
    closes = [float(item.close) for item in values]
    highs = [float(item.high) for item in values]
    lows = [float(item.low) for item in values]
    volumes = [float(item.volume) for item in values]
    candle_return = _d(closes[-1] / closes[-2] - 1) if len(closes) >= 2 else None
    sma20 = _d(statistics.fmean(closes[-config.sma_short:])) if len(closes) >= config.sma_short else None
    sma50 = _d(statistics.fmean(closes[-config.sma_long:])) if len(closes) >= config.sma_long else None
    ema20 = _d(_ema(closes, config.sma_short)) if len(closes) >= config.sma_short else None
    ema50 = _d(_ema(closes, config.sma_long)) if len(closes) >= config.sma_long else None
    rv = None
    if len(closes) >= config.volatility_lookback + 1:
        window = closes[-config.volatility_lookback - 1:]
        rv = _d(statistics.pstdev(math.log(b / a) for a, b in zip(window, window[1:])))
    atr_norm = None
    if len(closes) >= config.atr_lookback + 1:
        trs = [
            max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
            for i in range(1, len(closes))
        ]
        atr_norm = _d(statistics.fmean(trs[-config.atr_lookback:]) / closes[-1])
    range_position = None
    new_high = new_low = None
    if len(closes) >= config.range_lookback:
        recent_high, recent_low = max(highs[-config.range_lookback:]), min(lows[-config.range_lookback:])
        width = recent_high - recent_low
        range_position = _d((closes[-1] - recent_low) / width if width else 0.5)
        new_high = highs[-1] >= recent_high
        new_low = lows[-1] <= recent_low
    distance = _d(closes[-1] / float(sma20) - 1) if sma20 is not None else None
    distance50 = _d(closes[-1] / float(sma50) - 1) if sma50 is not None else None
    volume_relative = (
        _d(volumes[-1] / statistics.fmean(volumes[-config.volume_lookback:]))
        if len(volumes) >= config.volume_lookback and statistics.fmean(volumes[-config.volume_lookback:])
        else None
    )
    momentum = (
        _d(closes[-1] / closes[-config.momentum_lookback - 1] - 1)
        if len(closes) >= config.momentum_lookback + 1 else None
    )
    trend = classify_trend(candle_return, distance, config)
    volatility = classify_volatility(rv, config)
    momentum_state = classify_momentum(momentum, config)
    semantic = dict(
        symbol=symbol, timeframe=timeframe, as_of=current,
        candle_open_time=latest.open_time if latest else None,
        candle_close_time=latest.close_time if latest else None,
        candle_return=candle_return, sma20=sma20, sma50=sma50,
        ema20=ema20, ema50=ema50, realized_volatility=rv,
        atr_normalized=atr_norm, range_position=range_position,
        distance_from_sma20=distance, distance_from_sma50=distance50,
        volume_relative=volume_relative,
        momentum=momentum, trend_state=trend, volatility_state=volatility,
        momentum_state=momentum_state, new_local_high=new_high,
        new_local_low=new_low, valid_candles=len(values), required_candles=required,
        provenance=tuple(sorted({item.provenance for item in values}, key=lambda x: x.value)),
        quality_issues=tuple(issues),
        evidence_fingerprints=tuple(item.fingerprint for item in values),
    )
    return TimeframeContext(**semantic, fingerprint=fingerprint(semantic))


def classify_trend(candle_return, distance, config):
    if candle_return is None or distance is None:
        return TrendState.UNKNOWN
    score = (candle_return + distance) / Decimal("2")
    if score >= config.strong_trend_threshold: return TrendState.STRONG_UP
    if score > config.trend_threshold: return TrendState.UP
    if score <= -config.strong_trend_threshold: return TrendState.STRONG_DOWN
    if score < -config.trend_threshold: return TrendState.DOWN
    return TrendState.FLAT


def classify_volatility(value, config):
    if value is None: return VolatilityState.UNKNOWN
    if value < config.volatility_low: return VolatilityState.LOW
    if value < config.volatility_high: return VolatilityState.NORMAL
    if value < config.volatility_extreme: return VolatilityState.HIGH
    return VolatilityState.EXTREME


def classify_momentum(value, config):
    if value is None: return MomentumState.UNKNOWN
    if value > config.momentum_threshold: return MomentumState.POSITIVE
    if value < -config.momentum_threshold: return MomentumState.NEGATIVE
    return MomentumState.NEUTRAL


TREND_SCORE = {
    TrendState.STRONG_DOWN: Decimal("-2"), TrendState.DOWN: Decimal("-1"),
    TrendState.FLAT: ZERO, TrendState.UP: Decimal("1"),
    TrendState.STRONG_UP: Decimal("2"),
}


def multi_timeframe_snapshot(
    contexts: Mapping[ContextTimeframe, TimeframeContext], *, symbol: Symbol,
    as_of: datetime,
) -> MultiTimeframeSnapshot:
    current = as_of.astimezone(UTC)
    if any(
        item.as_of > current
        or (item.candle_close_time is not None and item.candle_close_time > current)
        for item in contexts.values()
    ):
        raise ValueError("future timeframe context forbidden")
    available = [item for item in contexts.values() if item.trend_state in TREND_SCORE]
    scores = [TREND_SCORE[item.trend_state] for item in available]
    score = sum(scores, ZERO) / len(scores) if scores else None
    if len(available) < 3:
        alignment = AlignmentState.INSUFFICIENT_DATA
    elif score >= Decimal("1.5") and all(value >= 0 for value in scores):
        alignment = AlignmentState.FULL_BULL_ALIGNMENT
    elif score >= Decimal("0.5"):
        alignment = AlignmentState.BULL_LEAN
    elif score <= Decimal("-1.5") and all(value <= 0 for value in scores):
        alignment = AlignmentState.FULL_BEAR_ALIGNMENT
    elif score <= Decimal("-0.5"):
        alignment = AlignmentState.BEAR_LEAN
    else:
        alignment = AlignmentState.MIXED
    dominant = (
        TrendState.UNKNOWN if score is None else TrendState.UP if score > Decimal("0.25")
        else TrendState.DOWN if score < Decimal("-0.25") else TrendState.FLAT
    )
    vol_states = [item.volatility_state for item in contexts.values() if item.volatility_state is not VolatilityState.UNKNOWN]
    vol_order = [VolatilityState.LOW, VolatilityState.NORMAL, VolatilityState.HIGH, VolatilityState.EXTREME]
    dominant_vol = max(vol_states, key=vol_order.index) if vol_states else VolatilityState.UNKNOWN
    signs = {1 if value > 0 else -1 if value < 0 else 0 for value in scores}
    disagreements = ("TIMEFRAME_DIRECTION_DISAGREEMENT",) if 1 in signs and -1 in signs else ()
    semantic = dict(
        symbol=symbol, as_of=as_of, contexts={key.value: value for key, value in contexts.items()},
        alignment_state=alignment, alignment_score=score,
        dominant_direction=dominant, dominant_volatility=dominant_vol,
        disagreements=disagreements, valid_timeframes=len(available),
        configured_timeframes=len(contexts),
        quality_issues=tuple(sorted({issue for item in contexts.values() for issue in item.quality_issues})),
    )
    return MultiTimeframeSnapshot(**semantic, fingerprint=fingerprint(semantic))


def breadth_snapshot(
    snapshots: Mapping[Symbol, MultiTimeframeSnapshot], *, as_of: datetime,
    configured_universe: int,
) -> MarketBreadthSnapshot:
    current = as_of.astimezone(UTC)
    if any(item.as_of > current for item in snapshots.values()):
        raise ValueError("future breadth evidence forbidden")
    metrics = {}
    for timeframe in ContextTimeframe:
        values = [item.contexts.get(timeframe.value) for item in snapshots.values()]
        valid = [item for item in values if item is not None and item.candle_return is not None]
        returns = [item.candle_return for item in valid]
        positive = sum(value > ZERO for value in returns)
        sma20_valid = [item for item in values if item is not None and item.distance_from_sma20 is not None]
        sma50_valid = [item for item in values if item is not None and item.distance_from_sma50 is not None]
        equal = sum(returns, ZERO) / len(returns) if returns else None
        metric = BreadthMetric(
            timeframe=timeframe, positive_symbols=positive, valid_symbols=len(valid),
            configured_universe=configured_universe,
            positive_ratio=Decimal(positive) / len(valid) if valid else None,
            above_sma20=sum(item.distance_from_sma20 > ZERO for item in sma20_valid),
            above_sma20_valid=len(sma20_valid),
            above_sma50=sum(item.distance_from_sma50 > ZERO for item in sma50_valid),
            above_sma50_valid=len(sma50_valid),
            new_local_highs=sum(item.new_local_high is True for item in values if item is not None),
            new_local_lows=sum(item.new_local_low is True for item in values if item is not None),
            median_return=_d(statistics.median(map(float, returns))) if returns else None,
            equal_weight_return=equal,
            dispersion=_d(statistics.pstdev(map(float, returns))) if len(returns) >= 2 else None,
        )
        metrics[timeframe.value] = metric
    issues = tuple(
        f"{key}_VALID_{value.valid_symbols}_OF_{configured_universe}"
        for key, value in metrics.items() if value.valid_symbols < configured_universe
    )
    semantic = dict(as_of=as_of, metrics=metrics, configured_universe=configured_universe, quality_issues=issues)
    return MarketBreadthSnapshot(**semantic, fingerprint=fingerprint(semantic))


def relative_strength(
    snapshots: Mapping[Symbol, MultiTimeframeSnapshot], breadth: MarketBreadthSnapshot,
    *, as_of: datetime, config: ContextConfig,
) -> tuple[RelativeStrength, ...]:
    current = as_of.astimezone(UTC)
    if breadth.as_of > current or any(item.as_of > current for item in snapshots.values()):
        raise ValueError("future benchmark evidence forbidden")
    result = []
    for timeframe in (ContextTimeframe.FIFTEEN_MINUTES, ContextTimeframe.ONE_HOUR,
                      ContextTimeframe.FOUR_HOURS, ContextTimeframe.ONE_DAY):
        btc = _return(snapshots, Symbol.BTC_USDT, timeframe)
        eth = _return(snapshots, Symbol.ETH_USDT, timeframe)
        metric = breadth.metrics[timeframe.value]
        market = metric.equal_weight_return
        for symbol in snapshots:
            value = _return(snapshots, symbol, timeframe)
            rel_market = value - market if value is not None and market is not None else None
            issues = tuple(filter(None, (
                "MISSING_ASSET_WINDOW" if value is None else "",
                "MISSING_BTC_BENCHMARK" if btc is None else "",
                "MISSING_ETH_BENCHMARK" if eth is None else "",
                "MISSING_MARKET_BENCHMARK" if market is None else "",
                "INSUFFICIENT_VALID_SYMBOLS"
                if metric.valid_symbols < metric.configured_universe else "",
            )))
            result.append(RelativeStrength(
                symbol=symbol, timeframe=timeframe, as_of=as_of, asset_return=value,
                btc_relative=value-btc if value is not None and btc is not None else None,
                eth_relative=value-eth if value is not None and eth is not None else None,
                market_relative=rel_market, state=classify_relative(rel_market, config),
                quality_issues=issues,
            ))
    return tuple(result)


def _return(snapshots, symbol, timeframe):
    value = snapshots.get(symbol)
    context = value.contexts.get(timeframe.value) if value else None
    return context.candle_return if context else None


def classify_relative(value, config):
    if value is None: return RelativeStrengthState.UNKNOWN
    if value >= config.relative_strength_very_strong: return RelativeStrengthState.VERY_STRONG
    if value >= config.relative_strength_strong: return RelativeStrengthState.STRONG
    if value <= -config.relative_strength_very_strong: return RelativeStrengthState.VERY_WEAK
    if value <= -config.relative_strength_strong: return RelativeStrengthState.WEAK
    return RelativeStrengthState.NEUTRAL


def leadership_snapshot(
    snapshots: Mapping[Symbol, MultiTimeframeSnapshot], breadth: MarketBreadthSnapshot,
    *, as_of: datetime, config: ContextConfig,
    timeframe: ContextTimeframe = ContextTimeframe.ONE_HOUR,
) -> MarketLeadershipSnapshot:
    btc, eth = _return(snapshots, Symbol.BTC_USDT, timeframe), _return(snapshots, Symbol.ETH_USDT, timeframe)
    alt = [
        _return(snapshots, symbol, timeframe) for symbol in snapshots
        if symbol not in {Symbol.BTC_USDT, Symbol.ETH_USDT}
    ]
    alt = [item for item in alt if item is not None]
    alt_mean = sum(alt, ZERO) / len(alt) if alt else None
    metric = breadth.metrics[timeframe.value]
    ratio = metric.positive_ratio
    reasons = []
    if btc is None or eth is None or alt_mean is None or ratio is None:
        state = LeadershipState.INSUFFICIENT_DATA
        reasons.append("LEADERSHIP_INPUTS_INSUFFICIENT")
    elif btc > ZERO and btc-alt_mean >= config.leadership_margin and ratio < config.narrow_participation:
        state = LeadershipState.NARROW_BTC_LED; reasons.append("BTC_OUTPERFORMS_WITH_NARROW_BREADTH")
    elif eth-max(btc, alt_mean) >= config.leadership_margin:
        state = LeadershipState.ETH_LED; reasons.append("ETH_OUTPERFORMS")
    elif alt_mean-btc >= config.leadership_margin and ratio >= config.broad_participation:
        state = LeadershipState.ALT_LED_RISK_ON; reasons.append("ALTS_OUTPERFORM_WITH_BROAD_BREADTH")
    elif ratio >= config.broad_participation:
        state = LeadershipState.BROAD_PARTICIPATION; reasons.append("BREADTH_IS_BROAD")
    elif btc < ZERO and eth < ZERO and alt_mean < ZERO:
        state = LeadershipState.RISK_OFF; reasons.append("BTC_ETH_ALTS_NEGATIVE")
    elif ratio < config.narrow_participation:
        state = LeadershipState.NARROW_MARKET; reasons.append("BREADTH_IS_NARROW")
    else:
        state = LeadershipState.MIXED; reasons.append("NO_DOMINANT_LEADERSHIP")
    return MarketLeadershipSnapshot(
        as_of=as_of, timeframe=timeframe, state=state, btc_return=btc,
        eth_return=eth, alt_equal_weight_return=alt_mean, positive_ratio=ratio,
        valid_symbols=metric.valid_symbols, configured_universe=metric.configured_universe,
        reason_codes=tuple(reasons),
    )


def approximate_usd_adjusted_return(pair_return, quote_usd_return):
    if pair_return is None or quote_usd_return is None:
        return None
    return (Decimal("1") + pair_return) * (Decimal("1") + quote_usd_return) - Decimal("1")


def market_context_snapshot(
    multi: Mapping[Symbol, MultiTimeframeSnapshot], stablecoins: StablecoinHealthSnapshot,
    *, as_of: datetime, config: ContextConfig,
) -> MarketContextSnapshot:
    breadth = breadth_snapshot(multi, as_of=as_of, configured_universe=len(Symbol))
    strength = relative_strength(multi, breadth, as_of=as_of, config=config)
    leadership = leadership_snapshot(multi, breadth, as_of=as_of, config=config)
    complete = sum(item.valid_timeframes == len(ContextTimeframe) for item in multi.values())
    stable_available = sum(value.observed_price_usd is not None for value in stablecoins.values.values())
    if not multi:
        health_state = ContextHealthState.UNAVAILABLE
    elif complete < len(Symbol) or stable_available < 2:
        health_state = ContextHealthState.PARTIAL
    else:
        health_state = ContextHealthState.HEALTHY
    health = ContextHealth(
        state=health_state, complete_snapshots=complete, configured_symbols=len(Symbol),
        stablecoin_sources_available=stable_available,
        warnings=tuple(filter(None, (
            "INCOMPLETE_TIMEFRAME_CONTEXT" if complete < len(Symbol) else "",
            "STABLECOIN_CONTEXT_PARTIAL" if stable_available < 2 else "",
        ))),
    )
    provenance = tuple(sorted({p for item in multi.values() for ctx in item.contexts.values() for p in ctx.provenance}, key=lambda x: x.value))
    semantic = dict(
        version="market-context-snapshot-v1", as_of=as_of,
        config_version=config.version, config_fingerprint=config.config_fingerprint,
        multi_timeframes={symbol.value: value for symbol, value in multi.items()},
        breadth=breadth, relative_strength=strength, leadership=leadership,
        stablecoins=stablecoins,
        quote_adjusted_returns={symbol.value: None for symbol in multi},
        health=health, provenance=provenance,
        quality_issues=tuple((*breadth.quality_issues, *stablecoins.quality_issues)),
    )
    return MarketContextSnapshot(**semantic, fingerprint=fingerprint(semantic))
