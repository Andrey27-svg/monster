from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.models import Candle, Symbol, Timeframe


def make_feature_candles(
    count: int,
    *,
    symbol: Symbol = Symbol.BTC_USDT,
    start: datetime | None = None,
) -> list[Candle]:
    first = start or (
        datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=count)
    )
    candles: list[Candle] = []
    for index in range(count):
        opened = first + timedelta(minutes=index)
        close = Decimal(100 + index)
        volume = Decimal(index + 1)
        observed = opened + timedelta(minutes=1)
        candles.append(
            Candle(
                symbol=symbol,
                timeframe=Timeframe.ONE_MINUTE,
                open_time=opened,
                close_time=opened + timedelta(minutes=1) - timedelta(milliseconds=1),
                open=close - Decimal("0.5"),
                high=close + Decimal("1"),
                low=close - Decimal("1"),
                close=close,
                volume=volume,
                quote_volume=volume * close,
                number_of_trades=index + 10,
                is_closed=True,
                source="test",
                event_time=observed,
                received_at=observed,
            )
        )
    return candles
