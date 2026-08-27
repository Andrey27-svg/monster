from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.decision.models import DecisionContext, DecisionPosition, TradeThesis
from monster.market.models import Symbol
from monster.scanner.models import ScanResult, ScanState, ScoreComponents
from tests.scanner.helpers import make_snapshot, update_feature_group


NOW = datetime(2026, 8, 10, 8, 0, tzinfo=UTC)


def make_long_snapshot(*, price: float = 100.0, fresh: bool = True):
    snapshot = make_snapshot(Symbol.SOL_USDT, fresh=fresh)
    snapshot = update_feature_group(
        snapshot,
        "returns",
        return_5m=0.01,
        return_15m=0.02,
        return_60m=0.03,
    )
    snapshot = update_feature_group(
        snapshot,
        "momentum",
        momentum_5m=1.0,
        momentum_15m=2.0,
        momentum_60m=3.0,
    )
    snapshot = update_feature_group(
        snapshot,
        "volume",
        volume_ratio=1.5,
        volume_zscore=1.0,
        quote_volume_ratio=1.5,
        quote_volume_zscore=1.0,
    )
    snapshot = update_feature_group(
        snapshot,
        "volatility",
        realized_60m=0.002,
        atr_14=2.0,
    )
    snapshot = update_feature_group(snapshot, "bollinger", position=0.7)
    assert snapshot.features is not None
    snapshot = snapshot.model_copy(
        update={
            "timestamp": NOW,
            "calculated_at": NOW,
            "source_candle_open_time": NOW - timedelta(minutes=1),
            "source_candle_close_time": NOW,
            "features": snapshot.features.model_copy(
                update={
                    "rsi_14": 60.0,
                    "market_structure": snapshot.features.market_structure.model_copy(
                        update={
                            "current_close": price,
                            "distance_from_sma_20": 0.02,
                            "distance_from_sma_50": 0.03,
                            "ema_20_vs_ema_50": 0.01,
                            "recent_20_high": price + 2,
                            "recent_20_low": price - 5,
                            "recent_20_range": 7.0,
                            "recent_20_range_pct": 0.07,
                        }
                    ),
                }
            ),
        }
    )
    return snapshot


def make_scan(*, state: ScanState = ScanState.INTERESTING, score: float = 70.0):
    return ScanResult(
        symbol=Symbol.SOL_USDT,
        timeframe="1m",
        snapshot_timestamp=NOW,
        score=score,
        rank=1,
        state=state,
        components=ScoreComponents(
            momentum=15,
            volume=12,
            volatility=8,
            trend=16,
            bollinger=10,
            rsi=9,
        ),
        reasons=("synthetic_candidate",),
    )


def make_thesis(*, stop: str = "96", target: str = "108") -> TradeThesis:
    return TradeThesis(
        thesis_id="thesis-existing",
        symbol=Symbol.SOL_USDT,
        created_at=NOW - timedelta(minutes=10),
        entry_rationale=("baseline",),
        reason_codes=("open_baseline_long",),
        invalidation="close_at_or_below_stop_or_on_opposite_market_structure",
        stop_reference=Decimal(stop),
        take_profit_reference=Decimal(target),
        max_holding_period=timedelta(minutes=60),
        decision_version="baseline-v1",
        originating_decision_id="decision-open",
    )


def make_position(
    *,
    price: str = "100",
    age: timedelta = timedelta(minutes=10),
    partial: bool = False,
) -> DecisionPosition:
    return DecisionPosition(
        position_id="position-existing",
        thesis_id="thesis-existing",
        symbol=Symbol.SOL_USDT,
        opened_at=NOW - age,
        entry_price=Decimal("100"),
        quantity=Decimal("1"),
        current_notional_rub=Decimal(price) * Decimal("80"),
        unrealized_pnl_rub=(Decimal(price) - Decimal("100")) * Decimal("80"),
        age=age,
        partial_exit_taken=partial,
    )


def make_context(
    *,
    price: str = "100",
    scan_state: ScanState = ScanState.INTERESTING,
    position: DecisionPosition | None = None,
    thesis: TradeThesis | None = None,
    fresh: bool = True,
    evaluation_end: bool = False,
) -> DecisionContext:
    numeric_price = float(price)
    return DecisionContext(
        symbol=Symbol.SOL_USDT,
        as_of=NOW,
        current_price=Decimal(price),
        feature_snapshot=make_long_snapshot(price=numeric_price, fresh=fresh),
        scan_result=make_scan(state=scan_state),
        position=position,
        thesis=thesis,
        account_equity_rub=Decimal("1000"),
        market_is_fresh=fresh,
        market_age_seconds=0 if fresh else 300,
        evaluation_end=evaluation_end,
    )
