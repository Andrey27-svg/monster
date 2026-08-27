from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, MarketUpdate, Symbol, Timeframe


ZERO = Decimal("0")
TEN_THOUSAND = Decimal("10000")


class ExchangeVenue(StrEnum):
    BINANCE = "BINANCE"
    BYBIT = "BYBIT"


class TradeSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    UNKNOWN = "UNKNOWN"


class VenueHealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    DISCONNECTED = "DISCONNECTED"
    RECOVERING = "RECOVERING"
    UNAVAILABLE = "UNAVAILABLE"


class ConsensusState(StrEnum):
    NORMAL = "NORMAL"
    MINOR_DIVERGENCE = "MINOR_DIVERGENCE"
    SIGNIFICANT_DIVERGENCE = "SIGNIFICANT_DIVERGENCE"
    VENUE_SPECIFIC_ANOMALY = "VENUE_SPECIFIC_ANOMALY"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    STALE = "STALE"
    DEGRADED = "DEGRADED"


class AnomalyState(StrEnum):
    NONE = "NONE"
    PRICE_SANITY_FAILURE = "PRICE_SANITY_FAILURE"
    CROSSED_BOOK = "CROSSED_BOOK"
    STALE_VENUE = "STALE_VENUE"
    MISSING_VENUE = "MISSING_VENUE"


class ExchangeSymbolMapping(BaseModel):
    model_config = ConfigDict(frozen=True)

    canonical_symbol: Symbol
    venue: ExchangeVenue
    native_symbol: str = Field(min_length=3, max_length=40)


_MAPPINGS = tuple(
    ExchangeSymbolMapping(
        canonical_symbol=symbol,
        venue=venue,
        native_symbol=symbol.value.replace("/", ""),
    )
    for venue in ExchangeVenue
    for symbol in Symbol
)
_BY_CANONICAL = {(item.venue, item.canonical_symbol): item for item in _MAPPINGS}
_BY_NATIVE = {(item.venue, item.native_symbol): item for item in _MAPPINGS}


def symbol_mapping(venue: ExchangeVenue, symbol: Symbol) -> ExchangeSymbolMapping:
    try:
        return _BY_CANONICAL[(venue, symbol)]
    except KeyError as exc:
        raise ValueError(f"Unsupported {venue.value} symbol: {symbol.value}") from exc


def canonical_symbol(venue: ExchangeVenue, native_symbol: str) -> Symbol:
    try:
        return _BY_NATIVE[(venue, native_symbol.upper())].canonical_symbol
    except KeyError as exc:
        raise ValueError(
            f"Unsupported {venue.value} native symbol: {native_symbol}"
        ) from exc


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


class VenueTrade(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    canonical_symbol: Symbol
    native_symbol: str
    trade_id: str = Field(min_length=1, max_length=200)
    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)
    quote_quantity: Decimal | None = Field(default=None, ge=0)
    event_time: datetime
    trade_time: datetime
    received_time: datetime
    taker_side: TradeSide = TradeSide.UNKNOWN
    source: str

    @field_validator("event_time", "trade_time", "received_time")
    @classmethod
    def timestamps_are_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def native_symbol_matches_mapping(self) -> "VenueTrade":
        if canonical_symbol(self.venue, self.native_symbol) is not self.canonical_symbol:
            raise ValueError("native symbol does not match canonical symbol")
        return self

    @property
    def identity(self) -> tuple[ExchangeVenue, Symbol, str]:
        return self.venue, self.canonical_symbol, self.trade_id

    def to_legacy(self) -> MarketUpdate:
        trade_id = int(self.trade_id) if self.trade_id.isdecimal() else _stable_trade_id(self)
        return MarketUpdate(
            provider=self.venue.value.lower(),
            symbol=self.canonical_symbol,
            price=self.price,
            quantity=self.quantity,
            trade_id=trade_id,
            event_time=self.trade_time,
            received_at=self.received_time,
        )


def _stable_trade_id(trade: VenueTrade) -> int:
    # Legacy MarketUpdate requires an integer. This deterministic projection is
    # never used as the venue-aware identity, which remains the original string.
    return int(fingerprint(trade.identity)[:15], 16)


class VenueCandle(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    canonical_symbol: Symbol
    native_symbol: str
    timeframe: Timeframe = Timeframe.ONE_MINUTE
    open_time: datetime
    close_time: datetime
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    base_volume: Decimal = Field(ge=0)
    quote_volume: Decimal | None = Field(default=None, ge=0)
    number_of_trades: int | None = Field(default=None, ge=0)
    closed: bool
    source: str
    event_time: datetime
    received_time: datetime

    @field_validator("open_time", "close_time", "event_time", "received_time")
    @classmethod
    def timestamps_are_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def valid_candle(self) -> "VenueCandle":
        if canonical_symbol(self.venue, self.native_symbol) is not self.canonical_symbol:
            raise ValueError("native symbol does not match canonical symbol")
        if self.open_time >= self.close_time:
            raise ValueError("open_time must be before close_time")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must cover OHLC")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must cover OHLC")
        return self

    @property
    def identity(self) -> tuple[ExchangeVenue, Symbol, Timeframe, datetime, str]:
        return (
            self.venue,
            self.canonical_symbol,
            self.timeframe,
            self.open_time,
            self.source,
        )

    def to_legacy(self) -> Candle:
        return Candle(
            symbol=self.canonical_symbol,
            timeframe=self.timeframe,
            open_time=self.open_time,
            close_time=self.close_time,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.base_volume,
            quote_volume=self.quote_volume,
            number_of_trades=self.number_of_trades,
            is_closed=self.closed,
            source=self.venue.value.lower(),
            event_time=self.event_time,
            received_at=self.received_time,
        )

    @classmethod
    def from_legacy(cls, candle: Candle, venue: ExchangeVenue) -> "VenueCandle":
        mapping = symbol_mapping(venue, candle.symbol)
        return cls(
            venue=venue,
            canonical_symbol=candle.symbol,
            native_symbol=mapping.native_symbol,
            timeframe=candle.timeframe,
            open_time=candle.open_time,
            close_time=candle.close_time,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            base_volume=candle.volume,
            quote_volume=candle.quote_volume,
            number_of_trades=candle.number_of_trades,
            closed=candle.is_closed,
            source=candle.source,
            event_time=candle.event_time,
            received_time=candle.received_at,
        )


class VenueOrderBookLevel(BaseModel):
    model_config = ConfigDict(frozen=True)

    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)


class VenueOrderBookSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    canonical_symbol: Symbol
    native_symbol: str
    bids: tuple[VenueOrderBookLevel, ...]
    asks: tuple[VenueOrderBookLevel, ...]
    update_id: int = Field(ge=0)
    sequence: int | None = Field(default=None, ge=0)
    exchange_time: datetime
    received_time: datetime
    source: str

    @field_validator("exchange_time", "received_time")
    @classmethod
    def timestamps_are_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def valid_book(self) -> "VenueOrderBookSnapshot":
        if canonical_symbol(self.venue, self.native_symbol) is not self.canonical_symbol:
            raise ValueError("native symbol does not match canonical symbol")
        if any(a.price <= b.price for a, b in zip(self.bids, self.bids[1:])):
            raise ValueError("bids must be strictly descending")
        if any(a.price >= b.price for a, b in zip(self.asks, self.asks[1:])):
            raise ValueError("asks must be strictly ascending")
        if self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            raise ValueError("orderbook is crossed")
        return self

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    @property
    def mid(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / Decimal("2")

    @property
    def spread(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def spread_bps(self) -> Decimal | None:
        return self.spread / self.mid * TEN_THOUSAND if self.spread and self.mid else None

    @property
    def bid_depth_quote(self) -> Decimal:
        return sum((level.price * level.quantity for level in self.bids), ZERO)

    @property
    def ask_depth_quote(self) -> Decimal:
        return sum((level.price * level.quantity for level in self.asks), ZERO)

    @property
    def total_depth_quote(self) -> Decimal:
        return self.bid_depth_quote + self.ask_depth_quote

    @property
    def imbalance(self) -> Decimal | None:
        total = self.total_depth_quote
        return (self.bid_depth_quote - self.ask_depth_quote) / total if total else None

    def is_stale(self, *, as_of: datetime, max_age_seconds: float) -> bool:
        return _utc(as_of) - self.exchange_time > timedelta(seconds=max_age_seconds)


VenueMarketEvent = VenueTrade | VenueCandle | VenueOrderBookSnapshot


class VenueHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    state: VenueHealthState
    connected: bool
    last_trade_time: datetime | None = None
    last_closed_candle_time: datetime | None = None
    last_orderbook_time: datetime | None = None
    rest_errors: int = Field(default=0, ge=0)
    websocket_reconnects: int = Field(default=0, ge=0)
    continuity_gaps: int = Field(default=0, ge=0)
    rate_limit_events: int = Field(default=0, ge=0)
    clock_anomalies: int = Field(default=0, ge=0)
    active_continuity_gap: bool = False
    last_rest_error_at: datetime | None = None
    last_rate_limit_at: datetime | None = None
    recent_rest_error: bool = False
    recent_rate_limit: bool = False
    recent_error_window_seconds: int = Field(default=120, ge=1)
    health_policy_version: str = "venue-current-health-v2"
    reasons: tuple[str, ...] = ()


class VenueObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    available: bool
    price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread_bps: Decimal | None = None
    base_volume: Decimal | None = None
    quote_volume: Decimal | None = None
    bid_depth_quote: Decimal | None = None
    ask_depth_quote: Decimal | None = None
    total_depth_quote: Decimal | None = None
    imbalance: Decimal | None = None
    event_time: datetime | None = None
    freshness_seconds: Decimal | None = None
    health: VenueHealthState
    source_identity: str | None = None


class MultiExchangeConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str = "multi_exchange-v1"
    shadow_mode: bool = True
    minor_divergence_bps: Decimal = Field(default=Decimal("5"), gt=0)
    significant_divergence_bps: Decimal = Field(default=Decimal("20"), gt=0)
    price_sanity_ratio: Decimal = Field(default=Decimal("5"), gt=1)
    max_freshness_seconds: Decimal = Field(default=Decimal("15"), gt=0)
    future_tolerance_seconds: Decimal = Field(default=Decimal("5"), ge=0)
    orderbook_depth_levels: int = Field(default=50, ge=1, le=200)
    audit_max_entries: int = Field(default=4096, ge=1, le=100000)

    @model_validator(mode="after")
    def ordered_thresholds(self) -> "MultiExchangeConfig":
        if self.minor_divergence_bps >= self.significant_divergence_bps:
            raise ValueError("minor divergence must be below significant divergence")
        return self

    @property
    def config_fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class CrossExchangeSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    snapshot_version: str = "cross-exchange-snapshot-v1"
    config_version: str
    config_fingerprint: str
    as_of: datetime
    symbol: Symbol
    venues: dict[ExchangeVenue, VenueObservation]
    reference_mid: Decimal | None
    reference_method: str
    reference_source_count: int = Field(ge=0)
    absolute_price_difference: Decimal | None
    price_divergence_bps: Decimal | None
    spread_difference_bps: Decimal | None
    relative_quote_volume: Decimal | None
    liquidity_ratio: Decimal | None
    depth_ratio: Decimal | None
    freshness_difference_seconds: Decimal | None
    venue_count: int = Field(ge=0, le=2)
    consensus_state: ConsensusState
    anomaly_state: AnomalyState
    source_fingerprints: dict[ExchangeVenue, str]
    snapshot_fingerprint: str


def symmetric_divergence_bps(left: Decimal, right: Decimal) -> Decimal:
    denominator = abs(left) + abs(right)
    if denominator == ZERO:
        raise ValueError("symmetric divergence denominator is zero")
    return Decimal("2") * abs(left - right) / denominator * TEN_THOUSAND
