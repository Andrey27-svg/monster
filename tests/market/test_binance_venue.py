from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.binance_venue import binance_venue_event
from monster.market.models import Candle, MarketUpdate, Symbol, Timeframe
from monster.market.venue import ExchangeVenue


def test_binance_trade_round_trip_preserves_legacy_semantics() -> None:
    now = datetime(2026, 8, 11, tzinfo=UTC)
    legacy = MarketUpdate(provider="binance", symbol=Symbol.BTC_USDT, price=Decimal("123.456789"), quantity=Decimal("0.001"), trade_id=123456789, event_time=now, received_at=now)
    venue = binance_venue_event(legacy)
    assert venue.venue is ExchangeVenue.BINANCE
    assert venue.to_legacy().model_dump() == legacy.model_dump()


def test_binance_candle_round_trip_preserves_legacy_semantics() -> None:
    now = datetime(2026, 8, 11, tzinfo=UTC)
    legacy = Candle(symbol=Symbol.ETH_USDT, timeframe=Timeframe.ONE_MINUTE, open_time=now, close_time=now + timedelta(minutes=1) - timedelta(milliseconds=1), open=Decimal("10"), high=Decimal("12"), low=Decimal("9"), close=Decimal("11"), volume=Decimal("2"), quote_volume=Decimal("22"), number_of_trades=5, is_closed=True, source="binance", event_time=now, received_at=now)
    assert binance_venue_event(legacy).to_legacy().model_dump() == legacy.model_dump()
