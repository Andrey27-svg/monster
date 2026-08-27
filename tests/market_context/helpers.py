from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Symbol
from monster.market_context.models import (
    AggregatedCandle, CandleStatus, ContextTimeframe, MomentumState,
    ProvenanceMode, TimeframeContext, TrendState, VolatilityState,
)


NOW = datetime(2026, 8, 18, 12, tzinfo=UTC)


def minutes(count: int, *, symbol=Symbol.BTC_USDT, start=None, step=Decimal("0.1"),
            provenance_delay=timedelta(seconds=1)):
    start = start or NOW - timedelta(minutes=count)
    result = []
    for index in range(count):
        open_time = start + timedelta(minutes=index)
        price = Decimal("100") + step * index
        result.append(Candle(
            symbol=symbol, open_time=open_time,
            close_time=open_time + timedelta(minutes=1) - timedelta(milliseconds=1),
            open=price, high=price+1, low=price-1, close=price+Decimal("0.5"),
            volume=Decimal("10")+index, quote_volume=Decimal("1000")+index,
            number_of_trades=5, is_closed=True, source="binance",
            event_time=open_time+timedelta(minutes=1),
            received_at=open_time+timedelta(minutes=1)+provenance_delay,
        ))
    return result


def aggregate(index: int, *, symbol=Symbol.BTC_USDT,
              timeframe=ContextTimeframe.FIVE_MINUTES,
              step=Decimal("1"), provenance=ProvenanceMode.LIVE_OBSERVED):
    open_time = NOW - timedelta(minutes=timeframe.minutes * (60-index))
    price = Decimal("100") + step * index
    semantic = dict(
        symbol=symbol, timeframe=timeframe, open_time=open_time,
        close_time=open_time+timeframe.duration-timedelta(milliseconds=1),
        open=price, high=price+1, low=price-1, close=price+Decimal("0.5"),
        volume=Decimal("100")+index, quote_volume=Decimal("10000")+index,
        observed_at=open_time+timeframe.duration,
        status=CandleStatus.COMPLETE, expected_minutes=timeframe.minutes,
        actual_minutes=timeframe.minutes, source="aggregated:binance",
        provenance=provenance, provenance_breakdown={provenance.value: timeframe.minutes},
        quality_issues=(), evidence_fingerprints=(fingerprint({"index": index}),),
    )
    return AggregatedCandle(**semantic, fingerprint=fingerprint(semantic))


def context(*, symbol=Symbol.BTC_USDT, timeframe=ContextTimeframe.ONE_HOUR,
            trend=TrendState.UP, return_value=Decimal("0.01"),
            volatility=VolatilityState.NORMAL,
            provenance=(ProvenanceMode.LIVE_OBSERVED,), as_of=NOW):
    semantic = dict(
        symbol=symbol, timeframe=timeframe, as_of=as_of,
        candle_open_time=as_of-timeframe.duration,
        candle_close_time=as_of-timedelta(milliseconds=1),
        candle_return=return_value, sma20=Decimal("100"), sma50=Decimal("99"),
        ema20=Decimal("101"), ema50=Decimal("100"),
        realized_volatility=Decimal("0.005"), atr_normalized=Decimal("0.01"),
        range_position=Decimal("0.8"), distance_from_sma20=Decimal("0.01"),
        distance_from_sma50=Decimal("0.02"), volume_relative=Decimal("1.2"),
        momentum=return_value, trend_state=trend, volatility_state=volatility,
        momentum_state=(MomentumState.POSITIVE if return_value > 0 else MomentumState.NEGATIVE),
        new_local_high=return_value > 0, new_local_low=return_value < 0,
        valid_candles=60, required_candles=20, provenance=provenance,
        quality_issues=(), evidence_fingerprints=(fingerprint({"symbol": symbol, "tf": timeframe}),),
    )
    return TimeframeContext(**semantic, fingerprint=fingerprint(semantic))
