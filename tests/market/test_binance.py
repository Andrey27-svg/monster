from datetime import UTC, datetime
from decimal import Decimal

import pytest

import httpx

from monster.market.binance import (
    BinanceMarketDataProvider,
    normalize_kline,
    normalize_trade,
)
from monster.market.models import Symbol, Timeframe


def test_normalize_binance_trade() -> None:
    received_at = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    payload = {
        "stream": "btcusdt@trade",
        "data": {
            "e": "trade",
            "E": 1786276799000,
            "s": "BTCUSDT",
            "t": 12345,
            "p": "61234.50000000",
            "q": "0.01000000",
            "T": 1786276799000,
            "m": True,
        },
    }

    update = normalize_trade(payload, received_at=received_at)

    assert update.provider == "binance"
    assert update.symbol is Symbol.BTC_USDT
    assert update.price == Decimal("61234.50000000")
    assert update.quantity == Decimal("0.01000000")
    assert update.trade_id == 12345
    assert update.received_at == received_at
    assert update.event_time == datetime.fromtimestamp(1786276799, tz=UTC)


def test_rejects_unsupported_symbol() -> None:
    payload = {
        "e": "trade",
        "E": 1786276799000,
        "s": "PEPEUSDT",
        "t": 1,
        "p": "1",
        "q": "1",
        "T": 1786276799000,
    }

    with pytest.raises(ValueError, match="Unsupported Binance symbol"):
        normalize_trade(payload)


def test_binance_trade_id_is_preserved_exactly() -> None:
    payload = {
        "e": "trade",
        "E": 1786276799000,
        "s": "SOLUSDT",
        "t": 9876543210123,
        "p": "100",
        "q": "2",
        "T": 1786276799000,
    }

    update = normalize_trade(payload)

    assert update.trade_id == 9876543210123


def test_normalize_binance_kline() -> None:
    received_at = datetime(2026, 8, 9, 12, 1, tzinfo=UTC)
    payload = {
        "stream": "ethusdt@kline_1m",
        "data": {
            "e": "kline",
            "E": 1786276860000,
            "s": "ETHUSDT",
            "k": {
                "t": 1786276800000,
                "T": 1786276859999,
                "s": "ETHUSDT",
                "i": "1m",
                "o": "1900.1",
                "c": "1902.2",
                "h": "1903.3",
                "l": "1899.9",
                "v": "20.5",
                "n": 88,
                "x": True,
                "q": "39000.25",
            },
        },
    }

    candle = normalize_kline(payload, received_at=received_at)

    assert candle.symbol is Symbol.ETH_USDT
    assert candle.timeframe is Timeframe.ONE_MINUTE
    assert candle.close == Decimal("1902.2")
    assert candle.quote_volume == Decimal("39000.25")
    assert candle.number_of_trades == 88
    assert candle.is_closed is True


async def test_rest_kline_backfill_uses_public_bounded_request() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["symbol"] == "SOLUSDT"
        assert request.url.params["interval"] == "1m"
        assert request.url.params["limit"] == "2"
        return httpx.Response(
            200,
            json=[
                [1786276800000, "100", "105", "95", "101", "10", 1786276859999, "1000", 20],
                [1786276860000, "101", "106", "100", "102", "11", 1786276919999, "1100", 21],
            ],
        )

    provider = BinanceMarketDataProvider(
        "wss://example.test/stream",
        "https://example.test",
        http_transport=httpx.MockTransport(handler),
    )

    candles = await provider.fetch_candles(
        Symbol.SOL_USDT, Timeframe.ONE_MINUTE, limit=2
    )

    assert [candle.open_time for candle in candles] == sorted(
        candle.open_time for candle in candles
    )
    assert all(candle.symbol is Symbol.SOL_USDT for candle in candles)
