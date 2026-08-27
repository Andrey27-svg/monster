from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from websockets.asyncio.client import connect

from monster.market.models import Candle, MarketEvent, MarketUpdate, Symbol, Timeframe
from monster.market.provider import MarketDataProvider
from monster.market.websocket_runtime import WebSocketRuntimeDiagnostics


logger = logging.getLogger(__name__)

_BINANCE_TO_SYMBOL = {
    "BTCUSDT": Symbol.BTC_USDT,
    "ETHUSDT": Symbol.ETH_USDT,
    "SOLUSDT": Symbol.SOL_USDT,
    "BNBUSDT": Symbol.BNB_USDT,
    "XRPUSDT": Symbol.XRP_USDT,
    "DOGEUSDT": Symbol.DOGE_USDT,
    "ADAUSDT": Symbol.ADA_USDT,
    "AVAXUSDT": Symbol.AVAX_USDT,
    "LINKUSDT": Symbol.LINK_USDT,
    "DOTUSDT": Symbol.DOT_USDT,
    "LTCUSDT": Symbol.LTC_USDT,
    "BCHUSDT": Symbol.BCH_USDT,
}
_SYMBOL_TO_BINANCE = {symbol: code for code, symbol in _BINANCE_TO_SYMBOL.items()}


class BinanceTradePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_type: str = Field(alias="e")
    symbol: str = Field(alias="s")
    trade_id: int = Field(alias="t", ge=0)
    price: Decimal = Field(alias="p", gt=0)
    quantity: Decimal = Field(alias="q", gt=0)
    trade_time_ms: int = Field(alias="T", ge=0)


class BinanceKlineData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    open_time_ms: int = Field(alias="t", ge=0)
    close_time_ms: int = Field(alias="T", ge=0)
    symbol: str = Field(alias="s")
    interval: str = Field(alias="i")
    open: Decimal = Field(alias="o", gt=0)
    close: Decimal = Field(alias="c", gt=0)
    high: Decimal = Field(alias="h", gt=0)
    low: Decimal = Field(alias="l", gt=0)
    volume: Decimal = Field(alias="v", ge=0)
    number_of_trades: int = Field(alias="n", ge=0)
    is_closed: bool = Field(alias="x")
    quote_volume: Decimal = Field(alias="q", ge=0)


class BinanceKlinePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_type: str = Field(alias="e")
    event_time_ms: int = Field(alias="E", ge=0)
    kline: BinanceKlineData = Field(alias="k")


def _symbol(value: str) -> Symbol:
    try:
        return _BINANCE_TO_SYMBOL[value]
    except KeyError as exc:
        raise ValueError(f"Unsupported Binance symbol: {value}") from exc


def _utc_from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def normalize_trade(
    message: Mapping[str, Any], *, received_at: datetime | None = None
) -> MarketUpdate:
    raw = message.get("data", message)
    if not isinstance(raw, Mapping):
        raise ValueError("Binance message data must be an object")
    payload = BinanceTradePayload.model_validate(raw)
    if payload.event_type != "trade":
        raise ValueError(f"Unexpected Binance event type: {payload.event_type}")
    return MarketUpdate(
        provider="binance",
        symbol=_symbol(payload.symbol),
        price=payload.price,
        quantity=payload.quantity,
        trade_id=payload.trade_id,
        event_time=_utc_from_ms(payload.trade_time_ms),
        received_at=received_at or datetime.now(UTC),
    )


def normalize_kline(
    message: Mapping[str, Any], *, received_at: datetime | None = None
) -> Candle:
    raw = message.get("data", message)
    if not isinstance(raw, Mapping):
        raise ValueError("Binance message data must be an object")
    payload = BinanceKlinePayload.model_validate(raw)
    if payload.event_type != "kline":
        raise ValueError(f"Unexpected Binance event type: {payload.event_type}")
    if payload.kline.interval != Timeframe.ONE_MINUTE.value:
        raise ValueError(f"Unsupported Binance timeframe: {payload.kline.interval}")
    return Candle(
        symbol=_symbol(payload.kline.symbol),
        timeframe=Timeframe.ONE_MINUTE,
        open_time=_utc_from_ms(payload.kline.open_time_ms),
        close_time=_utc_from_ms(payload.kline.close_time_ms),
        open=payload.kline.open,
        high=payload.kline.high,
        low=payload.kline.low,
        close=payload.kline.close,
        volume=payload.kline.volume,
        quote_volume=payload.kline.quote_volume,
        number_of_trades=payload.kline.number_of_trades,
        is_closed=payload.kline.is_closed,
        source="binance",
        event_time=_utc_from_ms(payload.event_time_ms),
        received_at=received_at or datetime.now(UTC),
    )


def normalize_rest_kline(
    raw: Sequence[Any],
    *,
    symbol: Symbol,
    timeframe: Timeframe,
    received_at: datetime | None = None,
    source: str = "binance",
) -> Candle:
    if len(raw) < 9:
        raise ValueError("Binance REST kline must contain at least 9 fields")
    now = received_at or datetime.now(UTC)
    close_time = _utc_from_ms(int(raw[6]))
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        open_time=_utc_from_ms(int(raw[0])),
        close_time=close_time,
        open=Decimal(str(raw[1])),
        high=Decimal(str(raw[2])),
        low=Decimal(str(raw[3])),
        close=Decimal(str(raw[4])),
        volume=Decimal(str(raw[5])),
        quote_volume=Decimal(str(raw[7])),
        number_of_trades=int(raw[8]),
        is_closed=close_time < now,
        source=source,
        event_time=now,
        received_at=now,
    )


class BinanceMarketDataProvider(MarketDataProvider):
    def __init__(
        self,
        websocket_url: str,
        rest_url: str = "https://data-api.binance.vision",
        *,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._websocket_url = websocket_url.rstrip("/")
        self._rest_url = rest_url.rstrip("/")
        self._reconnect_initial_seconds = reconnect_initial_seconds
        self._reconnect_max_seconds = reconnect_max_seconds
        self._http_transport = http_transport
        self.connected = False
        self.reconnect_count = 0
        self.error_count = 0
        self.websocket_diagnostics = WebSocketRuntimeDiagnostics(
            provider="binance",
            endpoint=self._websocket_url,
            endpoint_category="public_spot_combined_stream",
        )

    def _stream_url(self, symbols: Sequence[Symbol]) -> str:
        streams = []
        for symbol in symbols:
            code = _SYMBOL_TO_BINANCE[symbol].lower()
            streams.extend((f"{code}@trade", f"{code}@kline_1m"))
        return f"{self._websocket_url}?streams={'/'.join(streams)}"

    async def stream(self, symbols: Sequence[Symbol]) -> AsyncIterator[MarketEvent]:
        if not symbols:
            raise ValueError("At least one symbol is required")
        unsupported = set(symbols) - set(_SYMBOL_TO_BINANCE)
        if unsupported:
            raise ValueError(f"Unsupported symbols: {sorted(unsupported)}")

        url = self._stream_url(symbols)
        delay = self._reconnect_initial_seconds
        self.websocket_diagnostics.mark_task_started()
        try:
            while True:
                was_connected = False
                try:
                    self.websocket_diagnostics.mark_connect_attempt()
                    logger.info("Connecting to market data", extra={"provider": "binance"})
                    async with connect(url, ping_interval=20, ping_timeout=60) as websocket:
                        was_connected = True
                        self.websocket_diagnostics.mark_connected()
                        # Binance combined streams encode subscription in the URL.
                        self.websocket_diagnostics.mark_subscription_sent()
                        self.connected = True
                        logger.info("Market data connected", extra={"provider": "binance"})
                        delay = self._reconnect_initial_seconds
                        try:
                            async for raw_message in websocket:
                                self.websocket_diagnostics.mark_first_message()
                                try:
                                    message = json.loads(raw_message)
                                    data = message.get("data", message)
                                    event_type = data.get("e") if isinstance(data, dict) else None
                                    if event_type == "trade":
                                        yield normalize_trade(message)
                                    elif event_type == "kline":
                                        yield normalize_kline(message)
                                    else:
                                        raise ValueError(f"Unexpected Binance event: {event_type}")
                                except (json.JSONDecodeError, ValidationError, ValueError):
                                    self.error_count += 1
                                    logger.warning(
                                        "Invalid market data message",
                                        extra={"provider": "binance"},
                                        exc_info=True,
                                    )
                        finally:
                            self.connected = False
                    raise ConnectionError("Binance market stream ended")
                except asyncio.CancelledError:
                    self.connected = False
                    raise
                except Exception as exc:
                    self.connected = False
                    self.websocket_diagnostics.mark_failure(
                        exc,
                        stage=("stream" if was_connected else "handshake"),
                        connected=was_connected,
                    )
                    self.reconnect_count += 1
                    self.error_count += 1
                    self.websocket_diagnostics.mark_reconnect_scheduled(delay)
                    logger.warning(
                        "Market data connection lost; reconnecting",
                        extra={"provider": "binance", "retry_in_seconds": delay},
                        exc_info=True,
                    )
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, self._reconnect_max_seconds)
        finally:
            self.connected = False
            self.websocket_diagnostics.mark_task_finished()

    async def fetch_candles(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        limit: int,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[Candle]:
        if not 1 <= limit <= 1000:
            raise ValueError("Binance kline limit must be between 1 and 1000")
        params: dict[str, str | int] = {
            "symbol": _SYMBOL_TO_BINANCE[symbol],
            "interval": timeframe.value,
            "limit": limit,
        }
        if start_time is not None:
            params["startTime"] = int(start_time.timestamp() * 1000)
        if end_time is not None:
            # Provider contract uses an exclusive end; Binance REST endTime is inclusive.
            params["endTime"] = int(end_time.timestamp() * 1000) - 1
        received_at = datetime.now(UTC)
        async with httpx.AsyncClient(
            base_url=self._rest_url, timeout=10, transport=self._http_transport
        ) as client:
            response = await client.get("/api/v3/klines", params=params)
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, list):
            raise ValueError("Binance REST kline response must be a list")
        return [
            normalize_rest_kline(
                item,
                symbol=symbol,
                timeframe=timeframe,
                received_at=received_at,
            )
            for item in payload
        ]
