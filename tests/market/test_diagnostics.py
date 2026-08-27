from datetime import UTC, datetime
from decimal import Decimal

from monster.market.diagnostics import TradeDiagnostics
from monster.market.models import MarketUpdate, Symbol


def make_update(symbol: Symbol, trade_id: int) -> MarketUpdate:
    now = datetime.now(UTC)
    return MarketUpdate(
        provider="binance",
        symbol=symbol,
        price=Decimal("1"),
        quantity=Decimal("1"),
        trade_id=trade_id,
        event_time=now,
        received_at=now,
    )


def test_trade_identity_is_scoped_by_symbol() -> None:
    diagnostics = TradeDiagnostics()

    diagnostics.record(make_update(Symbol.BTC_USDT, 10))
    diagnostics.record(make_update(Symbol.ETH_USDT, 10))

    assert diagnostics.snapshot() == {
        "total_trade_events": 2,
        "unique_trade_ids": 2,
        "duplicate_trade_ids": 0,
    }
