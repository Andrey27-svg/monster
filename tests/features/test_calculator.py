from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureState
from monster.market.models import Symbol, Timeframe
from tests.features.helpers import make_feature_candles


def calculate(candles, *, as_of=None):
    now = candles[-1].close_time if candles else datetime(2026, 8, 10, tzinfo=UTC)
    return FeatureCalculator(max_age_seconds=120).calculate(
        candles,
        symbol=Symbol.BTC_USDT,
        timeframe=Timeframe.ONE_MINUTE,
        as_of=as_of,
        now=now,
    )


def test_full_feature_snapshot_from_fixed_candles() -> None:
    snapshot = calculate(make_feature_candles(61))

    assert snapshot.data_quality.state is FeatureState.READY
    assert snapshot.features is not None
    assert snapshot.features.returns.return_60m == pytest.approx(0.6)
    assert snapshot.features.moving_averages.sma_20 == pytest.approx(150.5)
    assert snapshot.features.moving_averages.ema_50 == pytest.approx(135.5)
    assert snapshot.features.rsi_14 == 100.0
    assert snapshot.features.volatility.atr_14 == pytest.approx(2.0)
    assert snapshot.features.momentum.momentum_15m == pytest.approx(15.0)
    assert snapshot.features.volume.average_volume_20 == pytest.approx(51.5)
    assert snapshot.features.volume.quote_volume_zscore is not None
    assert snapshot.features.market_structure.recent_20_high == pytest.approx(161.0)
    assert snapshot.features.market_structure.recent_20_low == pytest.approx(140.0)


def test_insufficient_history_is_explicit() -> None:
    snapshot = calculate(make_feature_candles(60))

    assert snapshot.data_quality.state is FeatureState.INSUFFICIENT_DATA
    assert snapshot.data_quality.missing_candle_count == 1
    assert snapshot.features is None


@pytest.mark.parametrize("mutation,issue", [
    ("gap", "candle_gap"),
    ("out_of_order", "non_monotonic_sequence"),
    ("forming", "forming_candle_present"),
])
def test_malformed_candle_sequences_are_rejected(mutation: str, issue: str) -> None:
    candles = make_feature_candles(61)
    if mutation == "gap":
        del candles[20]
    elif mutation == "out_of_order":
        candles[20], candles[21] = candles[21], candles[20]
    else:
        candles[-1] = candles[-1].model_copy(update={"is_closed": False})

    snapshot = calculate(candles)

    assert snapshot.data_quality.state is FeatureState.INVALID_DATA
    assert issue in snapshot.data_quality.issues
    assert snapshot.features is None


def test_future_candle_change_does_not_change_historical_snapshot() -> None:
    candles = make_feature_candles(70)
    cutoff = candles[60].close_time
    original = calculate(candles, as_of=cutoff)
    changed = list(candles)
    future = changed[65]
    changed[65] = future.model_copy(
        update={
            "open": Decimal("900"),
            "high": Decimal("1001"),
            "low": Decimal("899"),
            "close": Decimal("1000"),
        }
    )

    recalculated = calculate(changed, as_of=cutoff)

    assert original.features == recalculated.features
    assert original.timestamp == recalculated.timestamp == cutoff


def test_as_of_never_uses_a_later_closed_candle() -> None:
    candles = make_feature_candles(62)
    cutoff = candles[60].close_time

    snapshot = calculate(candles, as_of=cutoff)

    assert snapshot.source_candle_open_time == candles[60].open_time
    assert snapshot.features is not None
    assert snapshot.features.returns.return_60m == pytest.approx(0.6)
