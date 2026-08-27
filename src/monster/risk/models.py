from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.market.models import Symbol
from monster.paper.models import PaperFill


ZERO = Decimal("0")


class TradeDirection(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


class RiskAction(StrEnum):
    OPEN_LONG = "OPEN_LONG"
    CLOSE = "CLOSE"
    PARTIAL_CLOSE = "PARTIAL_CLOSE"

    @property
    def reduces_risk(self) -> bool:
        return self in {RiskAction.CLOSE, RiskAction.PARTIAL_CLOSE}


class RiskDecisionStatus(StrEnum):
    APPROVED = "APPROVED"
    REDUCED = "REDUCED"
    REJECTED = "REJECTED"


class ReservationStatus(StrEnum):
    HYPOTHETICAL = "HYPOTHETICAL"
    RESERVED = "RESERVED"
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"
    RELEASED = "RELEASED"


class PolicyState(StrEnum):
    NORMAL = "NORMAL"
    REDUCED = "REDUCED"
    HALTED = "HALTED"


class TradeIntent(BaseModel):
    model_config = ConfigDict(frozen=True)

    intent_id: str = Field(min_length=1, max_length=100)
    thesis_id: str = Field(min_length=1, max_length=100)
    symbol: Symbol
    direction: TradeDirection = TradeDirection.LONG
    requested_action: RiskAction = RiskAction.OPEN_LONG
    entry_reference_price: Decimal = Field(gt=0)
    stop_price: Decimal | None = Field(default=None, gt=0)
    target_price: Decimal | None = Field(default=None, gt=0)
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    horizon: str | None = Field(default=None, max_length=100)
    position_id: str | None = Field(default=None, max_length=36)
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("intent created_at must be timezone-aware")
        return value.astimezone(UTC)


class RiskRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    intent: TradeIntent
    requested_notional_rub: Decimal = Field(gt=0)
    rub_per_usdt: Decimal = Field(default=Decimal("80"), gt=0)


class RiskControlledOpenRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    command_id: str = Field(min_length=1, max_length=100)
    risk_request: RiskRequest

    @model_validator(mode="after")
    def open_only(self) -> "RiskControlledOpenRequest":
        if self.risk_request.intent.requested_action is not RiskAction.OPEN_LONG:
            raise ValueError("risk-controlled open requires OPEN_LONG intent")
        return self


class RiskPosition(BaseModel):
    model_config = ConfigDict(frozen=True)

    position_id: str
    thesis_id: str | None
    symbol: Symbol
    notional_rub: Decimal = Field(ge=0)
    quantity: Decimal = Field(ge=0)


class RiskPortfolioSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    as_of: datetime
    account_updated_at: datetime
    equity: Decimal = Field(gt=0)
    cash: Decimal = Field(ge=0)
    realized_pnl: Decimal
    total_fees: Decimal = Field(ge=0)
    daily_net_pnl: Decimal
    positions: tuple[RiskPosition, ...] = ()

    @field_validator("as_of", "account_updated_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("portfolio timestamps must be timezone-aware")
        return value.astimezone(UTC)

    def is_stale(self, *, now: datetime, max_age_seconds: Decimal) -> bool:
        return now.astimezone(UTC) - self.as_of > timedelta(seconds=float(max_age_seconds))


class RiskAllocation(BaseModel):
    model_config = ConfigDict(frozen=True)

    risk_decision_id: str
    thesis_id: str
    symbol: Symbol
    approved_notional_rub: Decimal = Field(ge=0)
    approved_risk_rub: Decimal = Field(ge=0)
    reservation_status: ReservationStatus
    position_id: str | None = None


class ExposureSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_gross_exposure_rub: Decimal = Field(ge=0)
    active_reserved_notional_rub: Decimal = Field(ge=0)
    open_risk_rub: Decimal = Field(ge=0)
    per_symbol_exposure_rub: dict[str, Decimal]
    per_thesis_exposure_rub: dict[str, Decimal]
    per_thesis_open_risk_rub: dict[str, Decimal]
    per_cluster_exposure_rub: dict[str, Decimal]
    open_positions: int = Field(ge=0)
    active_reservations: int = Field(ge=0)


class RiskAccountState(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    high_water_mark: Decimal = Field(gt=0)
    risk_day: date
    risk_day_start_equity: Decimal = Field(gt=0)
    updated_at: datetime


class RiskEvaluationContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    portfolio: RiskPortfolioSnapshot
    exposure: ExposureSnapshot
    high_water_mark: Decimal = Field(gt=0)
    risk_day_start_equity: Decimal = Field(gt=0)
    drawdown_pct: Decimal = Field(ge=0)
    policy_state: PolicyState
    evaluated_at: datetime


class RiskAssessment(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: RiskDecisionStatus
    requested_notional_rub: Decimal
    approved_notional_rub: Decimal
    allowed_loss_rub: Decimal
    approved_risk_rub: Decimal
    calculated_position_size: Decimal
    reason_codes: tuple[str, ...]
    violated_limits: tuple[str, ...]
    policy_state: PolicyState


class RiskDecision(RiskAssessment):
    model_config = ConfigDict(frozen=True)

    risk_decision_id: str
    intent_id: str
    thesis_id: str
    account_id: str
    symbol: Symbol
    policy_version: str
    account_equity_at_decision: Decimal
    exposure_snapshot: ExposureSnapshot
    reservation_status: ReservationStatus
    created_at: datetime
    updated_at: datetime
    paper_command_id: str | None = None
    paper_transaction_id: str | None = None
    position_id: str | None = None
    failure_reason: str | None = None


class RiskStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    policy_state: PolicyState
    equity: Decimal
    high_water_mark: Decimal
    drawdown_pct: Decimal
    daily_net_pnl: Decimal
    total_exposure_rub: Decimal
    remaining_exposure_capacity_rub: Decimal
    cash: Decimal
    open_positions: int
    active_thesis_exposures_rub: dict[str, Decimal]
    active_symbol_exposures_rub: dict[str, Decimal]
    active_cluster_exposures_rub: dict[str, Decimal]
    unresolved_reservations: int
    policy_version: str
    as_of: datetime


class RiskControlledOpenResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: RiskDecision
    fill: PaperFill | None = None
