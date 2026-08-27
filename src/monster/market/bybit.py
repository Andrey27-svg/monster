from __future__ import annotations

import asyncio
import json
import logging
import random
from contextlib import suppress
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from websockets.asyncio.client import connect

from monster.market.models import Symbol, Timeframe
from monster.market.provider import PublicMarketDataProvider
from monster.market.websocket_runtime import WebSocketRuntimeDiagnostics
from monster.market.venue import (
    ExchangeVenue,
    TradeSide,
    VenueCandle,
    VenueMarketEvent,
    VenueOrderBookLevel,
    VenueOrderBookSnapshot,
    VenueTrade,
    canonical_symbol,
    symbol_mapping,
)


logger = logging.getLogger(__name__)


def _utc_from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, tz=UTC)


class BybitTradeItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trade_time_ms: int = Field(alias="T", ge=0)
    native_symbol: str = Field(alias="s")
    side: str = Field(alias="S")
    quantity: Decimal = Field(alias="v", gt=0)
    price: Decimal = Field(alias="p", gt=0)
    trade_id: str = Field(alias="i", min_length=1)


class BybitKlineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_ms: int = Field(alias="start", ge=0)
    end_ms: int = Field(alias="end", ge=0)
    interval: str
    open: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)
    turnover: Decimal = Field(ge=0)
    confirm: bool
    timestamp_ms: int = Field(alias="timestamp", ge=0)


def normalize_bybit_trades(
    message: Mapping[str, Any], *, received_at: datetime | None = None
) -> tuple[VenueTrade, ...]:
    topic = message.get("topic")
    data = message.get("data")
    if not isinstance(topic, str) or not topic.startswith("publicTrade."):
        raise ValueError("Unexpected Bybit trade topic")
    if not isinstance(data, list):
        raise ValueError("Bybit trade data must be a list")
    received = received_at or datetime.now(UTC)
    event_time = _utc_from_ms(int(message["ts"]))
    result: list[VenueTrade] = []
    for raw in data:
        item = BybitTradeItem.model_validate(raw)
        symbol = canonical_symbol(ExchangeVenue.BYBIT, item.native_symbol)
        side = TradeSide(item.side.upper())
        result.append(
            VenueTrade(
                venue=ExchangeVenue.BYBIT,
                canonical_symbol=symbol,
                native_symbol=item.native_symbol,
                trade_id=item.trade_id,
                price=item.price,
                quantity=item.quantity,
                quote_quantity=item.price * item.quantity,
                event_time=event_time,
                trade_time=_utc_from_ms(item.trade_time_ms),
                received_time=received,
                taker_side=side,
                source="bybit_ws_public_trade",
            )
        )
    return tuple(result)


def normalize_bybit_kline(
    message: Mapping[str, Any], *, received_at: datetime | None = None
) -> tuple[VenueCandle, ...]:
    topic = message.get("topic")
    data = message.get("data")
    if not isinstance(topic, str) or not topic.startswith("kline.1."):
        raise ValueError("Unexpected Bybit kline topic")
    if not isinstance(data, list):
        raise ValueError("Bybit kline data must be a list")
    native_symbol = topic.rsplit(".", 1)[-1]
    symbol = canonical_symbol(ExchangeVenue.BYBIT, native_symbol)
    received = received_at or datetime.now(UTC)
    event_time = _utc_from_ms(int(message["ts"]))
    candles: list[VenueCandle] = []
    for raw in data:
        item = BybitKlineItem.model_validate(raw)
        if item.interval != "1":
            raise ValueError("Only Bybit 1m klines are supported")
        candles.append(
            VenueCandle(
                venue=ExchangeVenue.BYBIT,
                canonical_symbol=symbol,
                native_symbol=native_symbol,
                timeframe=Timeframe.ONE_MINUTE,
                open_time=_utc_from_ms(item.start_ms),
                close_time=_utc_from_ms(item.end_ms),
                open=item.open,
                high=item.high,
                low=item.low,
                close=item.close,
                base_volume=item.volume,
                quote_volume=item.turnover,
                number_of_trades=None,
                closed=item.confirm,
                source="bybit_ws_kline",
                event_time=event_time,
                received_time=received,
            )
        )
    return tuple(candles)


def normalize_bybit_rest_klines(
    payload: Mapping[str, Any],
    *,
    symbol: Symbol,
    timeframe: Timeframe,
    received_at: datetime | None = None,
) -> list[VenueCandle]:
    if int(payload.get("retCode", -1)) != 0:
        raise ValueError(f"Bybit REST error: {payload.get('retMsg', 'unknown')}")
    result = payload.get("result")
    if not isinstance(result, Mapping) or result.get("category") != "spot":
        raise ValueError("Bybit REST kline response must be category=spot")
    mapping = symbol_mapping(ExchangeVenue.BYBIT, symbol)
    if result.get("symbol") != mapping.native_symbol:
        raise ValueError("Bybit REST kline symbol mismatch")
    rows = result.get("list")
    if not isinstance(rows, list):
        raise ValueError("Bybit REST kline list is missing")
    if timeframe is not Timeframe.ONE_MINUTE:
        raise ValueError("Only Bybit 1m klines are supported")
    received = received_at or datetime.now(UTC)
    candles: list[VenueCandle] = []
    for raw in rows:
        if not isinstance(raw, list) or len(raw) < 7:
            raise ValueError("Malformed Bybit REST kline")
        open_time = _utc_from_ms(int(raw[0]))
        close_time = open_time + timeframe.duration - timedelta(milliseconds=1)
        candles.append(
            VenueCandle(
                venue=ExchangeVenue.BYBIT,
                canonical_symbol=symbol,
                native_symbol=mapping.native_symbol,
                timeframe=timeframe,
                open_time=open_time,
                close_time=close_time,
                open=Decimal(str(raw[1])),
                high=Decimal(str(raw[2])),
                low=Decimal(str(raw[3])),
                close=Decimal(str(raw[4])),
                base_volume=Decimal(str(raw[5])),
                quote_volume=Decimal(str(raw[6])),
                number_of_trades=None,
                closed=close_time < received,
                source="bybit",
                event_time=received,
                received_time=received,
            )
        )
    return sorted(candles, key=lambda item: item.open_time)


class BybitOrderBookState:
    """Bounded local book following Bybit's documented snapshot/delta rules."""

    def __init__(self, symbol: Symbol, *, depth: int = 50) -> None:
        if not 1 <= depth <= 200:
            raise ValueError("Bybit orderbook depth must be between 1 and 200")
        self.symbol = symbol
        self.depth = depth
        self._bids: dict[Decimal, Decimal] = {}
        self._asks: dict[Decimal, Decimal] = {}
        self.update_id: int | None = None
        self.sequence: int | None = None
        self.snapshot: VenueOrderBookSnapshot | None = None

    def apply(
        self, message: Mapping[str, Any], *, received_at: datetime | None = None
    ) -> VenueOrderBookSnapshot:
        topic = message.get("topic")
        data = message.get("data")
        kind = message.get("type")
        if not isinstance(topic, str) or not topic.startswith("orderbook."):
            raise ValueError("Unexpected Bybit orderbook topic")
        if kind not in {"snapshot", "delta"} or not isinstance(data, Mapping):
            raise ValueError("Malformed Bybit orderbook message")
        mapping = symbol_mapping(ExchangeVenue.BYBIT, self.symbol)
        if data.get("s") != mapping.native_symbol:
            raise ValueError("Bybit orderbook symbol mismatch")
        update_id = int(data["u"])
        sequence = int(data["seq"]) if data.get("seq") is not None else None
        reset = kind == "snapshot" or update_id == 1
        if not reset and self.update_id is None:
            raise ValueError("Bybit orderbook delta received before snapshot")
        if not reset and self.update_id is not None:
            if update_id == self.update_id:
                if self.snapshot is None:
                    raise ValueError("duplicate delta without snapshot")
                return self.snapshot
            if update_id < self.update_id:
                raise ValueError("Bybit orderbook update ID regression")
            if self.sequence is not None and sequence is not None and sequence < self.sequence:
                raise ValueError("Bybit orderbook sequence regression")
        if reset:
            self._bids.clear()
            self._asks.clear()
        self._apply_side(self._bids, data.get("b"))
        self._apply_side(self._asks, data.get("a"))
        self._trim()
        self.update_id = update_id
        self.sequence = sequence
        received = received_at or datetime.now(UTC)
        exchange_ms = int(data.get("cts") or message.get("ts"))
        self.snapshot = VenueOrderBookSnapshot(
            venue=ExchangeVenue.BYBIT,
            canonical_symbol=self.symbol,
            native_symbol=mapping.native_symbol,
            bids=tuple(
                VenueOrderBookLevel(price=price, quantity=quantity)
                for price, quantity in sorted(self._bids.items(), reverse=True)
            ),
            asks=tuple(
                VenueOrderBookLevel(price=price, quantity=quantity)
                for price, quantity in sorted(self._asks.items())
            ),
            update_id=update_id,
            sequence=sequence,
            exchange_time=_utc_from_ms(exchange_ms),
            received_time=received,
            source="bybit_ws_orderbook",
        )
        return self.snapshot

    @staticmethod
    def _apply_side(book: dict[Decimal, Decimal], raw: object) -> None:
        if raw is None:
            return
        if not isinstance(raw, list):
            raise ValueError("Bybit orderbook levels must be a list")
        for item in raw:
            if not isinstance(item, list) or len(item) < 2:
                raise ValueError("Malformed Bybit orderbook level")
            price = Decimal(str(item[0]))
            quantity = Decimal(str(item[1]))
            if price <= 0 or quantity < 0:
                raise ValueError("Invalid Bybit orderbook price or quantity")
            if quantity == 0:
                book.pop(price, None)
            else:
                book[price] = quantity

    def _trim(self) -> None:
        self._bids = dict(sorted(self._bids.items(), reverse=True)[: self.depth])
        self._asks = dict(sorted(self._asks.items())[: self.depth])


class BybitMarketDataProvider(PublicMarketDataProvider):
    venue = ExchangeVenue.BYBIT

    def __init__(
        self,
        websocket_url: str = "wss://stream.bybit.com/v5/public/spot",
        rest_url: str = "https://api.bybit.com",
        *,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        max_retries: int = 4,
        retry_initial_seconds: float = 0.5,
        orderbook_depth: int = 50,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._websocket_url = websocket_url
        self._rest_url = rest_url.rstrip("/")
        self._reconnect_initial_seconds = reconnect_initial_seconds
        self._reconnect_max_seconds = reconnect_max_seconds
        self._max_retries = max_retries
        self._retry_initial_seconds = retry_initial_seconds
        self._orderbook_depth = orderbook_depth
        self._http_transport = http_transport
        self.connected = False
        self.reconnect_count = 0
        self.error_count = 0
        self.rest_request_count = 0
        self.rate_limit_count = 0
        self._books: dict[Symbol, BybitOrderBookState] = {}
        self.latest_orderbooks: dict[Symbol, VenueOrderBookSnapshot] = {}
        self.websocket_diagnostics = WebSocketRuntimeDiagnostics(
            provider="bybit",
            endpoint=self._websocket_url,
            endpoint_category="public_spot_topic_stream",
        )

    async def historical_klines(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[VenueCandle]:
        if not 1 <= limit <= 1000:
            raise ValueError("Bybit kline limit must be between 1 and 1000")
        if timeframe is not Timeframe.ONE_MINUTE:
            raise ValueError("Only Bybit 1m klines are supported")
        mapping = symbol_mapping(self.venue, symbol)
        params: dict[str, str | int] = {
            "category": "spot",
            "symbol": mapping.native_symbol,
            "interval": "1",
            "limit": limit,
        }
        if start_time is not None:
            params["start"] = int(start_time.timestamp() * 1000)
        if end_time is not None:
            # The normalized provider contract uses an exclusive end. Bybit's
            # V5 end parameter is inclusive and results are newest-first; passing
            # the next candle boundary would otherwise evict the oldest row when
            # the page is exactly full.
            params["end"] = int(end_time.timestamp() * 1000) - 1
        received = datetime.now(UTC)
        payload = await self._get_json("/v5/market/kline", params)
        return normalize_bybit_rest_klines(
            payload,
            symbol=symbol,
            timeframe=timeframe,
            received_at=received,
        )

    async def get_orderbook_snapshot(
        self, symbol: Symbol, *, depth: int
    ) -> VenueOrderBookSnapshot:
        if not 1 <= depth <= 200:
            raise ValueError("Bybit bounded depth must be between 1 and 200")
        mapping = symbol_mapping(self.venue, symbol)
        received = datetime.now(UTC)
        payload = await self._get_json(
            "/v5/market/orderbook",
            {"category": "spot", "symbol": mapping.native_symbol, "limit": depth},
        )
        if int(payload.get("retCode", -1)) != 0:
            raise ValueError(f"Bybit REST error: {payload.get('retMsg', 'unknown')}")
        result = payload.get("result")
        if not isinstance(result, Mapping) or result.get("s") != mapping.native_symbol:
            raise ValueError("Bybit REST orderbook symbol mismatch")
        return VenueOrderBookSnapshot(
            venue=self.venue,
            canonical_symbol=symbol,
            native_symbol=mapping.native_symbol,
            bids=_book_levels(result.get("b"), reverse=True, limit=depth),
            asks=_book_levels(result.get("a"), reverse=False, limit=depth),
            update_id=int(result["u"]),
            sequence=int(result["seq"]) if result.get("seq") is not None else None,
            exchange_time=_utc_from_ms(int(result.get("cts") or result["ts"])),
            received_time=received,
            source="bybit_rest_orderbook",
        )

    async def _get_json(
        self, path: str, params: Mapping[str, str | int]
    ) -> Mapping[str, Any]:
        delay = self._retry_initial_seconds
        for attempt in range(self._max_retries + 1):
            self.rest_request_count += 1
            try:
                async with httpx.AsyncClient(
                    base_url=self._rest_url,
                    timeout=10.0,
                    transport=self._http_transport,
                ) as client:
                    response = await client.get(path, params=params)
                if response.status_code >= 500:
                    raise _RetryableBybitError(delay, "Bybit server error")
                payload = response.json()
                limited = response.status_code == 429 or (
                    isinstance(payload, Mapping) and payload.get("retCode") == 10006
                )
                if limited:
                    self.rate_limit_count += 1
                    retry_after = response.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after else delay
                    raise _RetryableBybitError(wait, "Bybit rate limited")
                response.raise_for_status()
                if not isinstance(payload, Mapping):
                    raise ValueError("Bybit response must be an object")
                return payload
            except _RetryableBybitError as exc:
                if attempt >= self._max_retries:
                    self.error_count += 1
                    raise RuntimeError(str(exc)) from exc
                await asyncio.sleep(exc.retry_after + random.uniform(0, delay / 4))
                delay = min(delay * 2, 30.0)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= self._max_retries:
                    self.error_count += 1
                    raise
                await asyncio.sleep(delay + random.uniform(0, delay / 4))
                delay = min(delay * 2, 30.0)
        raise RuntimeError("unreachable Bybit retry state")

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[VenueMarketEvent]:
        if not symbols:
            raise ValueError("At least one symbol is required")
        topics = [
            topic
            for symbol in symbols
            for topic in self._topics(symbol)
        ]
        delay = self._reconnect_initial_seconds
        self.websocket_diagnostics.mark_task_started()
        try:
            while True:
                was_connected = False
                failure_stage = "handshake"
                try:
                    self.websocket_diagnostics.mark_connect_attempt()
                    logger.info("Connecting to Bybit public Spot market data")
                    async with connect(self._websocket_url, ping_interval=None) as websocket:
                        was_connected = True
                        self.websocket_diagnostics.mark_connected()
                        failure_stage = "subscription"
                        for index in range(0, len(topics), 10):
                            await websocket.send(
                                json.dumps(
                                    {
                                        "op": "subscribe",
                                        "req_id": f"monster-{index // 10}",
                                        "args": topics[index : index + 10],
                                    }
                                )
                            )
                        self.websocket_diagnostics.mark_subscription_sent()
                        failure_stage = "stream"
                        heartbeat = asyncio.create_task(self._heartbeat(websocket))
                        self.connected = True
                        delay = self._reconnect_initial_seconds
                        try:
                            async for raw_message in websocket:
                                self.websocket_diagnostics.mark_first_message()
                                message = json.loads(raw_message)
                                if message.get("op") in {"subscribe", "ping", "pong"}:
                                    continue
                                for event in self._parse_ws_message(message):
                                    yield event
                        finally:
                            heartbeat.cancel()
                            with suppress(asyncio.CancelledError):
                                await heartbeat
                            self.connected = False
                    raise ConnectionError("Bybit public Spot stream ended")
                except asyncio.CancelledError:
                    self.connected = False
                    raise
                except Exception as exc:
                    self.connected = False
                    self.websocket_diagnostics.mark_failure(
                        exc,
                        stage=failure_stage,
                        connected=was_connected,
                    )
                    self.reconnect_count += 1
                    self.error_count += 1
                    wait = min(
                        delay + random.uniform(0, delay / 4),
                        self._reconnect_max_seconds,
                    )
                    self.websocket_diagnostics.mark_reconnect_scheduled(wait)
                    logger.warning(
                        "Bybit public stream lost; reconnecting",
                        extra={"retry_in_seconds": wait},
                        exc_info=True,
                    )
                    await asyncio.sleep(wait)
                    delay = min(delay * 2, self._reconnect_max_seconds)
        finally:
            self.connected = False
            self.websocket_diagnostics.mark_task_finished()

    def _parse_ws_message(self, message: Mapping[str, Any]) -> tuple[VenueMarketEvent, ...]:
        topic = message.get("topic")
        if not isinstance(topic, str):
            raise ValueError("Bybit market message has no topic")
        if topic.startswith("publicTrade."):
            return normalize_bybit_trades(message)
        if topic.startswith("kline.1."):
            return normalize_bybit_kline(message)
        if topic.startswith("orderbook."):
            native = topic.rsplit(".", 1)[-1]
            symbol = canonical_symbol(self.venue, native)
            state = self._books.setdefault(
                symbol, BybitOrderBookState(symbol, depth=self._orderbook_depth)
            )
            snapshot = state.apply(message)
            self.latest_orderbooks[symbol] = snapshot
            return (snapshot,)
        raise ValueError(f"Unexpected Bybit public topic: {topic}")

    async def _heartbeat(self, websocket: Any) -> None:
        while True:
            await asyncio.sleep(20)
            await websocket.send(json.dumps({"op": "ping"}))

    def _topics(self, symbol: Symbol) -> tuple[str, str, str]:
        native = symbol_mapping(self.venue, symbol).native_symbol
        return (
            f"publicTrade.{native}",
            f"kline.1.{native}",
            f"orderbook.{self._orderbook_depth}.{native}",
        )


class _RetryableBybitError(RuntimeError):
    def __init__(self, retry_after: float, message: str) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _book_levels(
    raw: object, *, reverse: bool, limit: int
) -> tuple[VenueOrderBookLevel, ...]:
    if not isinstance(raw, list):
        raise ValueError("Bybit orderbook levels must be a list")
    levels = [
        VenueOrderBookLevel(price=Decimal(str(item[0])), quantity=Decimal(str(item[1])))
        for item in raw
    ]
    return tuple(sorted(levels, key=lambda item: item.price, reverse=reverse)[:limit])
