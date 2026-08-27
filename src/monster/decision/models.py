from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from monster.features.models import FeatureSnapshot
from monster.market.models import Symbol
from monster.paper.models import PaperFill
from monster.risk.models import PolicyState, RiskDecision
from monster.replay.models import ReplayResult
from monster.scanner.models import ScanResult


class DecisionAction(StrEnum):
    WATCH = "WATCH"
    OPEN_LONG = "OPEN_LONG"
    HOLD = "HOLD"
    PARTIAL_CLOSE = "PARTIAL_CLOSE"
    CLOSE = "CLOSE"
    NO_ACTION = "NO_ACTION"

    @property
    def executable(self) -> bool:
        return self in {
            DecisionAction.OPEN_LONG,
            DecisionAction.PARTIAL_CLOSE,
            DecisionAction.CLOSE,
        }


class DecisionPosition(BaseModel):
    model_config = ConfigDict(frozen=True)

    position_id: str
    thesis_id: str | None
    symbol: Symbol
    opened_at: datetime
    entry_price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)
    current_notional_rub: Decimal = Field(ge=0)
    unrealized_pnl_rub: Decimal
    age: timedelta = Field(ge=timedelta(0))
    partial_exit_taken: bool = False

    @field_validator("opened_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("position opened_at must be timezone-aware")
        return value.astimezone(UTC)


class TradeThesis(BaseModel):
    model_config = ConfigDict(frozen=True)

    thesis_id: str = Field(min_length=1, max_length=100)
    symbol: Symbol
    created_at: datetime
    entry_rationale: tuple[str, ...]
    reason_codes: tuple[str, ...]
    invalidation: str
    stop_reference: Decimal = Field(gt=0)
    take_profit_reference: Decimal | None = Field(default=None, gt=0)
    max_holding_period: timedelta = Field(gt=timedelta(0))
    decision_version: str
    originating_decision_id: str

    @field_validator("created_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("thesis created_at must be timezone-aware")
        return value.astimezone(UTC)


class DecisionInputSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    current_price: Decimal = Field(gt=0)
    feature_snapshot: FeatureSnapshot
    scan_result: ScanResult
    position: DecisionPosition | None = None
    thesis: TradeThesis | None = None
    account_equity_rub: Decimal | None = Field(default=None, gt=0)
    risk_policy_state: PolicyState | None = None
    market_is_fresh: bool
    market_age_seconds: float | None = Field(default=None, ge=0)
    freshness_issues: tuple[str, ...] = ()
    evaluation_end: bool = False


class DecisionContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    as_of: datetime
    current_price: Decimal = Field(gt=0)
    feature_snapshot: FeatureSnapshot
    scan_result: ScanResult
    position: DecisionPosition | None = None
    thesis: TradeThesis | None = None
    account_equity_rub: Decimal | None = Field(default=None, gt=0)
    risk_policy_state: PolicyState | None = None
    market_is_fresh: bool = True
    market_age_seconds: float | None = Field(default=None, ge=0)
    freshness_issues: tuple[str, ...] = ()
    evaluation_end: bool = False

    @field_validator("as_of")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("decision as_of must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_consistency(self) -> "DecisionContext":
        if self.feature_snapshot.symbol is not self.symbol:
            raise ValueError("feature symbol does not match decision symbol")
        if self.scan_result.symbol is not self.symbol:
            raise ValueError("scanner symbol does not match decision symbol")
        if self.feature_snapshot.timestamp is not None and self.feature_snapshot.timestamp > self.as_of:
            raise ValueError("feature snapshot is from the future")
        if self.scan_result.snapshot_timestamp is not None and self.scan_result.snapshot_timestamp > self.as_of:
            raise ValueError("scanner result is from the future")
        if self.position is not None and self.position.symbol is not self.symbol:
            raise ValueError("position symbol does not match decision symbol")
        if self.thesis is not None and self.thesis.symbol is not self.symbol:
            raise ValueError("thesis symbol does not match decision symbol")
        if (
            self.position is not None
            and self.thesis is not None
            and self.position.thesis_id != self.thesis.thesis_id
        ):
            raise ValueError("position thesis does not match decision thesis")
        return self

    def input_snapshot(self) -> DecisionInputSnapshot:
        return DecisionInputSnapshot(
            current_price=self.current_price,
            feature_snapshot=self.feature_snapshot,
            scan_result=self.scan_result,
            position=self.position,
            thesis=self.thesis,
            account_equity_rub=self.account_equity_rub,
            risk_policy_state=self.risk_policy_state,
            market_is_fresh=self.market_is_fresh,
            market_age_seconds=self.market_age_seconds,
            freshness_issues=self.freshness_issues,
            evaluation_end=self.evaluation_end,
        )


class DecisionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision_id: str
    symbol: Symbol
    as_of: datetime
    action: DecisionAction
    confidence: Decimal = Field(ge=0, le=1)
    thesis_id: str | None = None
    reason_codes: tuple[str, ...]
    invalidation: str | None = None
    stop_reference: Decimal | None = Field(default=None, gt=0)
    take_profit_reference: Decimal | None = Field(default=None, gt=0)
    max_holding_period: timedelta | None = Field(default=None, gt=timedelta(0))
    decision_version: str
    policy_snapshot: dict[str, Any]
    input_fingerprint: str = Field(min_length=64, max_length=64)
    input_snapshot: DecisionInputSnapshot


class DecisionExecutionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: DecisionResult
    duplicate: bool = False
    risk_decision: RiskDecision | None = None
    fill: PaperFill | None = None
    audit_record: DecisionAuditRecord | None = None
    execution_status: str
    execution_error: str | None = None


class DecisionAuditRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    decision: DecisionResult
    created_at: datetime
    risk_decision_id: str | None = None
    risk_status: str | None = None
    approved_notional_rub: Decimal | None = None
    paper_transaction_id: str | None = None
    position_id: str | None = None
    execution_status: str = "NOT_EXECUTABLE"
    execution_error: str | None = None


class DecisionCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: int = Field(ge=0)
    watch: int = Field(ge=0)
    open_long: int = Field(ge=0)
    hold: int = Field(ge=0)
    partial_close: int = Field(ge=0)
    close: int = Field(ge=0)
    no_action: int = Field(ge=0)


class ControlBaseline(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    starting_equity_rub: Decimal
    ending_equity_rub: Decimal
    net_pnl_rub: Decimal
    return_pct: Decimal
    assumptions: tuple[str, ...] = ()


class DecisionPerformanceReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision_version: str
    decisions: DecisionCounts
    rejected_by_risk: int = Field(ge=0)
    executed_trades: int = Field(ge=0)
    win_rate: Decimal | None = Field(default=None, ge=0, le=1)
    gross_pnl_rub: Decimal
    net_pnl_after_fees_rub: Decimal
    total_fees_rub: Decimal = Field(ge=0)
    max_drawdown_rub: Decimal = Field(ge=0)
    average_trade_pnl_rub: Decimal | None = None
    average_holding_time: timedelta | None = None
    exposure_ratio: Decimal = Field(ge=0, le=1)
    profit_factor: Decimal | None = Field(default=None, ge=0)
    largest_win_rub: Decimal | None = None
    largest_loss_rub: Decimal | None = None
    controls: tuple[ControlBaseline, ...]
    audit_records: int = Field(ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DecisionReplayResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    replay: ReplayResult
    performance: DecisionPerformanceReport
