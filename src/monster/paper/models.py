from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from monster.market.models import Symbol


ZERO = Decimal("0")
ONE = Decimal("1")


class FinancialModel(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


class PaperAction(StrEnum):
    OPEN_LONG = "OPEN_LONG"
    CLOSE = "CLOSE"
    PARTIAL_CLOSE = "PARTIAL_CLOSE"


class PositionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class PriceQuote(FinancialModel):

    symbol: Symbol
    price_usdt: Decimal = Field(gt=0)
    as_of: datetime
    analytical_ready: bool = True

    @field_validator("as_of")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        return value.astimezone(UTC)

    def is_stale(self, *, max_age_seconds: Decimal, now: datetime | None = None) -> bool:
        current = (now or datetime.now(UTC)).astimezone(UTC)
        return current - self.as_of > timedelta(seconds=float(max_age_seconds))


class OpenPaperOrder(FinancialModel):

    command_id: str = Field(min_length=1, max_length=100)
    symbol: Symbol
    notional_rub: Decimal = Field(gt=0)
    thesis_id: str | None = Field(default=None, max_length=100)


class ClosePaperOrder(FinancialModel):

    command_id: str = Field(min_length=1, max_length=100)
    position_id: str = Field(min_length=1, max_length=36)
    fraction: Decimal = Field(gt=0, le=1)


class ExecutionComparisonRequest(FinancialModel):

    symbol: Symbol
    notional_rub: Decimal = Field(gt=0)


class ExecutionModelReport(FinancialModel):

    model: str
    execution_data_source: str
    execution_snapshot_timestamp: datetime
    best_bid: Decimal | None
    best_ask: Decimal | None
    spread: Decimal | None
    execution_price_usdt: Decimal = Field(gt=0)
    requested_quantity: Decimal = Field(ge=0)
    filled_quantity: Decimal = Field(ge=0)
    unfilled_quantity: Decimal = Field(ge=0)
    vwap: Decimal | None
    worst_price: Decimal | None
    fill_status: str
    consumed_levels: int = Field(ge=0)
    bid_ask_spread_cost_rub: Decimal = Field(ge=0)
    depth_slippage_cost_rub: Decimal = Field(ge=0)
    adverse_buffer_cost_rub: Decimal = Field(ge=0)
    fee_rub: Decimal = Field(ge=0)
    fallback_used: bool


class ExecutionComparison(FinancialModel):

    symbol: Symbol
    notional_rub: Decimal
    old_model: ExecutionModelReport
    realistic_model: ExecutionModelReport
    execution_price_difference_usdt: Decimal
    total_cost_difference_rub: Decimal


class AccountState(FinancialModel):

    account_id: str
    currency: str = "RUB"
    starting_balance: Decimal = Field(gt=0)
    cash_balance: Decimal = Field(ge=0)
    reserved_balance: Decimal = Field(default=ZERO, ge=0)
    realized_pnl: Decimal = ZERO
    total_fees: Decimal = Field(default=ZERO, ge=0)
    created_at: datetime
    updated_at: datetime


class PositionState(FinancialModel):

    position_id: str
    account_id: str
    thesis_id: str | None
    symbol: Symbol
    opened_at: datetime
    average_entry_price: Decimal = Field(gt=0)
    quantity: Decimal = Field(ge=0)
    initial_notional: Decimal = Field(ge=0)
    current_notional: Decimal = Field(ge=0)
    realized_pnl: Decimal
    fees_paid: Decimal = Field(ge=0)
    status: PositionStatus
    closed_at: datetime | None = None


class PaperFill(FinancialModel):

    transaction_id: str
    command_id: str
    account_id: str
    position_id: str | None
    timestamp: datetime
    action: PaperAction
    symbol: Symbol
    market_price_usdt: Decimal = Field(gt=0)
    execution_price_usdt: Decimal = Field(gt=0)
    rub_per_usdt: Decimal = Field(gt=0)
    requested_notional_rub: Decimal | None = Field(default=None, ge=0)
    requested_fraction: Decimal | None = Field(default=None, gt=0, le=1)
    spread_cost_rub: Decimal = Field(ge=0)
    slippage_cost_rub: Decimal = Field(ge=0)
    fee_rub: Decimal = Field(ge=0)
    quantity: Decimal = Field(ge=0)
    balance_before: Decimal = Field(ge=0)
    balance_after: Decimal = Field(ge=0)
    realized_pnl_rub: Decimal
    execution_data_source: str = "legacy_candle_model"
    execution_snapshot_timestamp: datetime | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread: Decimal | None = None
    requested_quantity: Decimal | None = None
    filled_quantity: Decimal | None = None
    vwap: Decimal | None = None
    worst_price: Decimal | None = None
    consumed_levels: int = Field(default=0, ge=0)
    bid_ask_spread_cost_rub: Decimal = Field(default=ZERO, ge=0)
    depth_slippage_cost_rub: Decimal = Field(default=ZERO, ge=0)
    adverse_buffer_cost_rub: Decimal = Field(default=ZERO, ge=0)
    fill_status: str = "FILLED"
    unfilled_quantity: Decimal = Field(default=ZERO, ge=0)
    fallback_used: bool = True


class PositionSnapshot(PositionState):
    current_price_usdt: Decimal | None
    unrealized_pnl: Decimal


class AccountSnapshot(FinancialModel):

    account_id: str
    currency: str
    starting_balance: Decimal = Field(gt=0)
    cash_balance: Decimal = Field(ge=0)
    reserved_balance: Decimal = Field(ge=0)
    equity: Decimal = Field(ge=0)
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal = Field(ge=0)
    open_positions: int = Field(ge=0)
    closed_trades: int = Field(ge=0)


class OpenExecution(FinancialModel):

    command_id: str
    symbol: Symbol
    thesis_id: str | None
    timestamp: datetime
    market_price_usdt: Decimal
    execution_price_usdt: Decimal
    rub_per_usdt: Decimal
    notional_rub: Decimal
    quantity: Decimal
    spread_cost_rub: Decimal
    slippage_cost_rub: Decimal
    fee_rub: Decimal
    filled_notional_rub: Decimal
    maximum_cash_required: Decimal
    execution_data_source: str
    execution_snapshot_timestamp: datetime
    best_bid: Decimal | None
    best_ask: Decimal | None
    spread: Decimal | None
    requested_quantity: Decimal
    filled_quantity: Decimal
    vwap: Decimal | None
    worst_price: Decimal | None
    consumed_levels: int
    bid_ask_spread_cost_rub: Decimal
    depth_slippage_cost_rub: Decimal
    adverse_buffer_cost_rub: Decimal
    fill_status: str
    unfilled_quantity: Decimal
    fallback_used: bool


class CloseExecution(FinancialModel):

    command_id: str
    position_id: str
    timestamp: datetime
    fraction: Decimal
    market_price_usdt: Decimal
    execution_price_usdt: Decimal
    rub_per_usdt: Decimal
    quantity: Decimal
    spread_cost_rub: Decimal
    slippage_cost_rub: Decimal
    fee_rub: Decimal
    execution_data_source: str
    execution_snapshot_timestamp: datetime
    best_bid: Decimal | None
    best_ask: Decimal | None
    spread: Decimal | None
    requested_quantity: Decimal
    filled_quantity: Decimal
    vwap: Decimal | None
    worst_price: Decimal | None
    consumed_levels: int
    bid_ask_spread_cost_rub: Decimal
    depth_slippage_cost_rub: Decimal
    adverse_buffer_cost_rub: Decimal
    fill_status: str
    unfilled_quantity: Decimal
    fallback_used: bool
