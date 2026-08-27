from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.market.models import Symbol
from monster.paper.models import ZERO


class FillStatus(StrEnum):
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    REJECTED = "REJECTED"


class ExecutionSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderBookLevel(BaseModel):
    model_config = ConfigDict(frozen=True)

    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)


class OrderBookSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    timestamp: datetime
    bids: tuple[OrderBookLevel, ...]
    asks: tuple[OrderBookLevel, ...]
    source: str
    last_update_id: int | None = Field(default=None, ge=0)

    @field_validator("timestamp")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("order book timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_book(self) -> OrderBookSnapshot:
        if any(left.price <= right.price for left, right in zip(self.bids, self.bids[1:])):
            raise ValueError("bids must be strictly descending")
        if any(left.price >= right.price for left, right in zip(self.asks, self.asks[1:])):
            raise ValueError("asks must be strictly ascending")
        if self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            raise ValueError("order book is crossed")
        return self

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    def is_stale(self, *, max_age_seconds: Decimal, now: datetime | None = None) -> bool:
        current = (now or datetime.now(UTC)).astimezone(UTC)
        return current - self.timestamp > timedelta(seconds=float(max_age_seconds))


class DepthExecution(BaseModel):
    model_config = ConfigDict(frozen=True)

    side: ExecutionSide
    status: FillStatus
    requested_notional_usdt: Decimal | None
    requested_quantity: Decimal
    filled_quantity: Decimal
    unfilled_quantity: Decimal
    filled_notional_usdt: Decimal
    vwap: Decimal | None
    best_price: Decimal | None
    worst_price: Decimal | None
    consumed_levels: int = Field(ge=0)
    depth_slippage_usdt: Decimal = Field(ge=0)


def walk_buy_notional(snapshot: OrderBookSnapshot, notional_usdt: Decimal) -> DepthExecution:
    if notional_usdt <= ZERO:
        raise ValueError("notional_usdt must be positive")
    remaining = notional_usdt
    filled = ZERO
    spent = ZERO
    consumed = 0
    worst: Decimal | None = None
    for level in snapshot.asks:
        available_notional = level.price * level.quantity
        used_notional = min(remaining, available_notional)
        used_quantity = used_notional / level.price
        if used_quantity > ZERO:
            filled += used_quantity
            spent += used_notional
            remaining -= used_notional
            consumed += 1
            worst = level.price
        if remaining == ZERO:
            break
    status = (
        FillStatus.FILLED
        if remaining == ZERO
        else FillStatus.PARTIALLY_FILLED if filled > ZERO else FillStatus.REJECTED
    )
    vwap = spent / filled if filled > ZERO else None
    best_ask = snapshot.best_ask
    unfilled_quantity = remaining / best_ask if best_ask is not None else ZERO
    requested_quantity = filled + unfilled_quantity
    return DepthExecution(
        side=ExecutionSide.BUY,
        status=status,
        requested_notional_usdt=notional_usdt,
        requested_quantity=requested_quantity,
        filled_quantity=filled,
        unfilled_quantity=unfilled_quantity,
        filled_notional_usdt=spent,
        vwap=vwap,
        best_price=best_ask,
        worst_price=worst,
        consumed_levels=consumed,
        depth_slippage_usdt=spent - best_ask * filled if best_ask else ZERO,
    )


def walk_sell_quantity(snapshot: OrderBookSnapshot, quantity: Decimal) -> DepthExecution:
    if quantity <= ZERO:
        raise ValueError("quantity must be positive")
    remaining = quantity
    filled = ZERO
    proceeds = ZERO
    consumed = 0
    worst: Decimal | None = None
    for level in snapshot.bids:
        used_quantity = min(remaining, level.quantity)
        if used_quantity > ZERO:
            filled += used_quantity
            proceeds += used_quantity * level.price
            remaining -= used_quantity
            consumed += 1
            worst = level.price
        if remaining == ZERO:
            break
    status = (
        FillStatus.FILLED
        if remaining == ZERO
        else FillStatus.PARTIALLY_FILLED if filled > ZERO else FillStatus.REJECTED
    )
    vwap = proceeds / filled if filled > ZERO else None
    return DepthExecution(
        side=ExecutionSide.SELL,
        status=status,
        requested_notional_usdt=None,
        requested_quantity=quantity,
        filled_quantity=filled,
        unfilled_quantity=remaining,
        filled_notional_usdt=proceeds,
        vwap=vwap,
        best_price=snapshot.best_bid,
        worst_price=worst,
        consumed_levels=consumed,
        depth_slippage_usdt=snapshot.best_bid * filled - proceeds
        if snapshot.best_bid
        else ZERO,
    )
