from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from monster.market.bybit import (
    BybitMarketDataProvider,
    BybitOrderBookState,
    normalize_bybit_kline,
    normalize_bybit_rest_klines,
    normalize_bybit_trades,
)
from monster.market.models import Symbol, Timeframe
from monster.market.venue import ExchangeVenue, TradeSide, canonical_symbol, symbol_mapping


NOW = datetime(2026, 8, 11, 5, 0, tzinfo=UTC)


def test_explicit_symbol_mapping_round_trip() -> None:
    for symbol in Symbol:
        mapping = symbol_mapping(ExchangeVenue.BYBIT, symbol)
        assert canonical_symbol(ExchangeVenue.BYBIT, mapping.native_symbol) is symbol
        assert mapping.native_symbol == symbol.value.replace("/", "")


def test_bybit_trade_normalization_preserves_id_precision_and_side() -> None:
    result = normalize_bybit_trades(
        {
            "topic": "publicTrade.BTCUSDT",
            "ts": 1786424400123,
            "data": [{"T": 1786424400100, "s": "BTCUSDT", "S": "Buy", "v": "0.00123000", "p": "119999.12345678", "i": "2290000000000001234"}],
        },
        received_at=NOW,
    )
    trade = result[0]
    assert trade.trade_id == "2290000000000001234"
    assert trade.price == Decimal("119999.12345678")
    assert trade.quantity == Decimal("0.00123000")
    assert trade.taker_side is TradeSide.BUY
    assert trade.identity == (ExchangeVenue.BYBIT, Symbol.BTC_USDT, trade.trade_id)


def test_bybit_kline_normalization_preserves_open_close_and_confirm() -> None:
    candle = normalize_bybit_kline(
        {
            "topic": "kline.1.ETHUSDT",
            "ts": 1786424460001,
            "data": [{"start": 1786424400000, "end": 1786424459999, "interval": "1", "open": "4000.01", "close": "4001.02", "high": "4002", "low": "3999", "volume": "12.30", "turnover": "49201.23", "confirm": True, "timestamp": 1786424459999}],
        },
        received_at=NOW,
    )[0]
    assert candle.canonical_symbol is Symbol.ETH_USDT
    assert candle.closed is True
    assert candle.quote_volume == Decimal("49201.23")
    assert candle.close_time.microsecond == 999000


def test_bybit_rest_klines_are_chronological() -> None:
    payload = {
        "retCode": 0,
        "result": {
            "category": "spot",
            "symbol": "SOLUSDT",
            "list": [
                ["1786424460000", "101", "103", "100", "102", "2", "204"],
                ["1786424400000", "100", "102", "99", "101", "1", "101"],
            ],
        },
    }
    candles = normalize_bybit_rest_klines(
        payload, symbol=Symbol.SOL_USDT, timeframe=Timeframe.ONE_MINUTE, received_at=NOW
    )
    assert [item.open for item in candles] == [Decimal("100"), Decimal("101")]
    assert all(item.source == "bybit" for item in candles)


def test_bybit_orderbook_snapshot_delta_delete_duplicate_and_reset() -> None:
    state = BybitOrderBookState(Symbol.BTC_USDT, depth=2)
    first = state.apply({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1786424400000, "data": {"s": "BTCUSDT", "b": [["100", "2"], ["99", "3"]], "a": [["101", "4"], ["102", "5"]], "u": 10, "seq": 20, "cts": 1786424400000}}, received_at=NOW)
    changed = state.apply({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1786424400100, "data": {"s": "BTCUSDT", "b": [["100", "0"], ["100.5", "1"]], "a": [["101", "2"]], "u": 11, "seq": 21, "cts": 1786424400100}}, received_at=NOW)
    duplicate = state.apply({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1786424400100, "data": {"s": "BTCUSDT", "b": [], "a": [], "u": 11, "seq": 21, "cts": 1786424400100}}, received_at=NOW)
    reset = state.apply({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1786424400200, "data": {"s": "BTCUSDT", "b": [["90", "1"]], "a": [["91", "1"]], "u": 1, "seq": 1, "cts": 1786424400200}}, received_at=NOW)
    assert first.best_bid == Decimal("100")
    assert changed.best_bid == Decimal("100.5")
    assert duplicate is changed
    assert reset.best_bid == Decimal("90")
    assert len(reset.bids) == len(reset.asks) == 1


def test_bybit_orderbook_rejects_delta_before_snapshot_and_regression() -> None:
    state = BybitOrderBookState(Symbol.BTC_USDT)
    delta = {"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1786424400000, "data": {"s": "BTCUSDT", "b": [], "a": [], "u": 2, "seq": 2, "cts": 1786424400000}}
    with pytest.raises(ValueError, match="before snapshot"):
        state.apply(delta, received_at=NOW)
    snapshot = {**delta, "type": "snapshot", "data": {**delta["data"], "b": [["100", "1"]], "a": [["101", "1"]], "u": 10, "seq": 10}}
    state.apply(snapshot, received_at=NOW)
    with pytest.raises(ValueError, match="regression"):
        state.apply({**delta, "data": {**delta["data"], "u": 9, "seq": 9}}, received_at=NOW)


async def test_bybit_rate_limit_retry_is_bounded() -> None:
    calls = 0
    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"retCode": 10006, "retMsg": "limit"})
        return httpx.Response(200, json={"retCode": 0, "result": {"category": "spot", "symbol": "BTCUSDT", "list": []}})
    provider = BybitMarketDataProvider(http_transport=httpx.MockTransport(handler), max_retries=1, retry_initial_seconds=0)
    assert await provider.historical_klines(Symbol.BTC_USDT, Timeframe.ONE_MINUTE, limit=1) == []
    assert calls == 2
    assert provider.rate_limit_count == 1


async def test_bybit_rest_projects_exclusive_end_to_inclusive_millisecond() -> None:
    observed_end = None
    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal observed_end
        observed_end = request.url.params.get("end")
        return httpx.Response(200, json={"retCode": 0, "result": {"category": "spot", "symbol": "BTCUSDT", "list": []}})
    provider = BybitMarketDataProvider(http_transport=httpx.MockTransport(handler))
    await provider.historical_klines(
        Symbol.BTC_USDT,
        Timeframe.ONE_MINUTE,
        limit=1000,
        start_time=NOW,
        end_time=NOW.replace(hour=6),
    )
    assert observed_end == str(int(NOW.replace(hour=6).timestamp() * 1000) - 1)
