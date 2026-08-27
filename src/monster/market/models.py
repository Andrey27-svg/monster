from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Symbol(StrEnum):
    BTC_USDT = "BTC/USDT"
    ETH_USDT = "ETH/USDT"
    SOL_USDT = "SOL/USDT"
    BNB_USDT = "BNB/USDT"
    XRP_USDT = "XRP/USDT"
    DOGE_USDT = "DOGE/USDT"
    ADA_USDT = "ADA/USDT"
    AVAX_USDT = "AVAX/USDT"
    LINK_USDT = "LINK/USDT"
    DOT_USDT = "DOT/USDT"
    LTC_USDT = "LTC/USDT"
    BCH_USDT = "BCH/USDT"


class Timeframe(StrEnum):
    ONE_MINUTE = "1m"

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=1)


class MarketUpdate(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    symbol: Symbol
    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)
    trade_id: int = Field(ge=0)
    event_time: datetime
    received_at: datetime

    @field_validator("event_time", "received_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value.astimezone(UTC)

    def is_stale(self, *, now: datetime | None = None, max_age_seconds: float) -> bool:
        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        return current_time - self.event_time > timedelta(seconds=max_age_seconds)


class Candle(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    timeframe: Timeframe = Timeframe.ONE_MINUTE
    open_time: datetime
    close_time: datetime
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)
    quote_volume: Decimal | None = Field(default=None, ge=0)
    number_of_trades: int | None = Field(default=None, ge=0)
    is_closed: bool
    source: str
    event_time: datetime
    received_at: datetime
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator(
        "open_time", "close_time", "event_time", "received_at", "created_at", "updated_at"
    )
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_ohlcv(self) -> Candle:
        if self.open_time >= self.close_time:
            raise ValueError("open_time must be before close_time")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be greater than or equal to OHLC prices")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be less than or equal to OHLC prices")
        return self

    def is_event_stale(
        self, *, now: datetime | None = None, max_age_seconds: float
    ) -> bool:
        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        return current_time - self.event_time > timedelta(seconds=max_age_seconds)

    def is_unreasonably_future(
        self, *, now: datetime | None = None, tolerance_seconds: float
    ) -> bool:
        current_time = (now or datetime.now(UTC)).astimezone(UTC)
        return self.event_time - current_time > timedelta(seconds=tolerance_seconds)


MarketEvent = MarketUpdate | Candle
