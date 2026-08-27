from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.market.models import MarketUpdate, Symbol
from tests.helpers import make_candle


def make_update(event_time: datetime) -> MarketUpdate:
    return MarketUpdate(
        provider="binance",
        symbol=Symbol.SOL_USDT,
        price=Decimal("150.25"),
        quantity=Decimal("2.5"),
        trade_id=10,
        event_time=event_time,
        received_at=datetime(2026, 8, 9, 12, 0, tzinfo=UTC),
    )


def test_fresh_update_is_not_stale_at_boundary() -> None:
    now = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    update = make_update(now - timedelta(seconds=10))

    assert update.is_stale(now=now, max_age_seconds=10) is False


def test_old_update_is_stale() -> None:
    now = datetime(2026, 8, 9, 12, 0, tzinfo=UTC)
    update = make_update(now - timedelta(seconds=10, microseconds=1))

    assert update.is_stale(now=now, max_age_seconds=10) is True


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        make_update(datetime(2026, 8, 9, 12, 0))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"high": Decimal("99")}, "high must be"),
        ({"low": Decimal("102")}, "low must be"),
        ({"volume": Decimal("-1")}, "greater than or equal to 0"),
        (
            {"close_time": datetime(2026, 8, 9, 11, 59, tzinfo=UTC)},
            "open_time must be before close_time",
        ),
    ],
)
def test_candle_ohlcv_validation(changes: dict[str, object], message: str) -> None:
    data = make_candle().model_dump()
    data.update(changes)

    with pytest.raises(ValidationError, match=message):
        type(make_candle()).model_validate(data)
