from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_validator


class MissedOpportunityClass(StrEnum):
    TRADED = "TRADED"
    CORRECT_NO_TRADE = "CORRECT_NO_TRADE"
    MISSED_BY_SCANNER = "MISSED_BY_SCANNER"
    MISSED_BY_BASELINE = "MISSED_BY_BASELINE"
    BLOCKED_BY_RISK = "BLOCKED_BY_RISK"
    BLOCKED_BY_DATA = "BLOCKED_BY_DATA"
    BLOCKED_BY_CAPACITY = "BLOCKED_BY_CAPACITY"
    DETECTED_TOO_LATE = "DETECTED_TOO_LATE"
    UNKNOWN = "UNKNOWN"


class DecisionTrace(BaseModel):
    model_config = ConfigDict(frozen=True)
    pump_event_id: str
    symbol: str
    as_of: datetime
    market_event: str
    did_scanner_see_asset: bool | None
    scanner_score: float | None
    decision_evaluated: bool
    baseline_decision: str | None
    decision_reasons: tuple[str, ...] = ()
    risk_decision: str | None
    risk_reasons: tuple[str, ...] = ()
    position_capacity: bool | None
    data_quality: str
    market_fresh: bool
    execution_status: str | None
    trade_opened: bool
    detected_too_late: bool = False
    correct_no_trade: bool = False

    @field_validator("as_of")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("decision trace time must be timezone-aware")
        return value.astimezone(UTC)


def classify_missed_opportunity(value: DecisionTrace) -> MissedOpportunityClass:
    if value.trade_opened:
        return MissedOpportunityClass.TRADED
    if value.correct_no_trade:
        return MissedOpportunityClass.CORRECT_NO_TRADE
    if not value.market_fresh or value.data_quality not in {"GOOD", "ACCEPTABLE"}:
        return MissedOpportunityClass.BLOCKED_BY_DATA
    if value.detected_too_late:
        return MissedOpportunityClass.DETECTED_TOO_LATE
    if value.did_scanner_see_asset is False:
        return MissedOpportunityClass.MISSED_BY_SCANNER
    if not value.decision_evaluated or value.baseline_decision == "NO_ENTER":
        return MissedOpportunityClass.MISSED_BY_BASELINE
    if value.risk_decision == "REJECTED":
        return MissedOpportunityClass.BLOCKED_BY_RISK
    if value.position_capacity is False:
        return MissedOpportunityClass.BLOCKED_BY_CAPACITY
    return MissedOpportunityClass.UNKNOWN
