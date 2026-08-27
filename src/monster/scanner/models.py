from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from monster.market.models import Symbol, Timeframe


class ScanState(StrEnum):
    QUIET = "quiet"
    NORMAL = "normal"
    INTERESTING = "interesting"
    HIGH_ATTENTION = "high_attention"
    UNAVAILABLE = "unavailable"


class ScoreComponents(BaseModel):
    model_config = ConfigDict(frozen=True)

    momentum: float = Field(ge=0, le=20)
    volume: float = Field(ge=0, le=20)
    volatility: float = Field(ge=0, le=15)
    trend: float = Field(ge=0, le=20)
    bollinger: float = Field(ge=0, le=15)
    rsi: float = Field(ge=0, le=10)


class ScanResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    timeframe: Timeframe
    snapshot_timestamp: datetime | None
    score: float | None = Field(default=None, ge=0, le=100)
    rank: int | None = Field(default=None, ge=1)
    state: ScanState
    components: ScoreComponents | None
    reasons: tuple[str, ...] = ()
    unavailable_reason: str | None = None
