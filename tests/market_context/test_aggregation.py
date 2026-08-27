from __future__ import annotations

from datetime import timedelta

import pytest

from monster.market.models import Symbol
from monster.market_context.aggregation import aggregate_bucket, aggregate_timeframe, bucket_start
from monster.market_context.models import CandleStatus, ContextTimeframe, ProvenanceMode
from tests.market_context.helpers import NOW, minutes


@pytest.mark.parametrize("timeframe,count", [
    (ContextTimeframe.FIVE_MINUTES, 5),
    (ContextTimeframe.FIFTEEN_MINUTES, 15),
    (ContextTimeframe.ONE_HOUR, 60),
    (ContextTimeframe.FOUR_HOURS, 240),
    (ContextTimeframe.ONE_DAY, 1440),
])
def test_exact_aggregation_for_required_timeframes(timeframe, count):
    start = bucket_start(NOW-timeframe.duration, timeframe)
    source = minutes(count, start=start)
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT, timeframe=timeframe,
                             start=start, as_of=start+timeframe.duration+timedelta(seconds=2))
    assert value.status is CandleStatus.COMPLETE
    assert value.actual_minutes == count
    assert value.open == source[0].open and value.close == source[-1].close
    assert value.high == max(item.high for item in source)
    assert value.volume == sum(item.volume for item in source)


def test_utc_boundary_alignment_for_hour_four_hour_and_day():
    value = NOW.replace(hour=12, minute=37)
    assert bucket_start(value, ContextTimeframe.ONE_HOUR).hour == 12
    assert bucket_start(value, ContextTimeframe.FOUR_HOURS).hour == 12
    assert bucket_start(value, ContextTimeframe.ONE_DAY).hour == 0


def test_incomplete_minute_candle_is_rejected():
    source = minutes(5, start=NOW-timedelta(minutes=5))
    source[-1] = source[-1].model_copy(update={"is_closed": False})
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES,
                             start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2))
    assert value.status is CandleStatus.PARTIAL
    assert "FORMING_MINUTE_CANDLE" in value.quality_issues


def test_missing_minute_causes_partial_without_forward_fill():
    source = minutes(5, start=NOW-timedelta(minutes=5)); source.pop(2)
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES,
                             start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2))
    assert value.status is CandleStatus.PARTIAL
    assert value.actual_minutes == 4
    assert "MISSING_MINUTES" in value.quality_issues


def test_future_higher_timeframe_bucket_is_not_returned():
    source = minutes(5, start=NOW)
    values = aggregate_timeframe(source, symbol=Symbol.BTC_USDT,
                                 timeframe=ContextTimeframe.FIVE_MINUTES,
                                 as_of=NOW+timedelta(minutes=2))
    assert values == ()


def test_forming_bucket_is_explicitly_partial():
    source = minutes(2, start=NOW)
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES,
                             start=NOW, as_of=NOW+timedelta(minutes=2))
    assert value.status is CandleStatus.PARTIAL
    assert "FORMING_HIGHER_TIMEFRAME_CANDLE" in value.quality_issues


def test_aggregation_is_deterministic_under_input_order():
    source = minutes(5, start=NOW-timedelta(minutes=5))
    kwargs = dict(symbol=Symbol.BTC_USDT, timeframe=ContextTimeframe.FIVE_MINUTES,
                  start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2))
    assert aggregate_bucket(source, **kwargs) == aggregate_bucket(list(reversed(source)), **kwargs)


def test_timeframe_fingerprint_is_stable_and_sensitive():
    source = minutes(5, start=NOW-timedelta(minutes=5))
    kwargs = dict(symbol=Symbol.BTC_USDT, timeframe=ContextTimeframe.FIVE_MINUTES,
                  start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2))
    first = aggregate_bucket(source, **kwargs)
    assert first.fingerprint == aggregate_bucket(source, **kwargs).fingerprint
    changed = list(source); changed[-1] = changed[-1].model_copy(update={"close": changed[-1].close+1, "high": changed[-1].high+1})
    assert first.fingerprint != aggregate_bucket(changed, **kwargs).fingerprint


def test_backfilled_provenance_is_preserved():
    source = minutes(5, start=NOW-timedelta(minutes=5))
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES,
                             start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2),
                             provenance_resolver=lambda _: ProvenanceMode.BACKFILLED)
    assert value.provenance is ProvenanceMode.BACKFILLED


def test_mixed_provenance_uses_conservative_reconstructed_policy():
    source = minutes(5, start=NOW-timedelta(minutes=5))
    value = aggregate_bucket(source, symbol=Symbol.BTC_USDT,
                             timeframe=ContextTimeframe.FIVE_MINUTES,
                             start=NOW-timedelta(minutes=5), as_of=NOW+timedelta(seconds=2),
                             provenance_resolver=lambda item: ProvenanceMode.BACKFILLED if item == source[0] else ProvenanceMode.LIVE_OBSERVED)
    assert value.provenance is ProvenanceMode.RECONSTRUCTED
    assert len(value.provenance_breakdown) == 2
