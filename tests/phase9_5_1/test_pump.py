from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.market.models import Candle, Symbol, Timeframe
from monster.pump.detector import FutureEvidenceError, PumpDetector
from monster.pump.models import PumpDirection, PumpState


AS_OF = datetime(2026, 8, 19, 15, tzinfo=UTC)
SYMBOLS = tuple(Symbol)


def candles(symbol, *, slope=0.0, last_reversal=0.0, volume_last=1.0, volatile=False, future=False):
    start = AS_OF - timedelta(minutes=61)
    price = 100.0
    result = []
    for index in range(61):
        open_time = start + timedelta(minutes=index)
        close_time = open_time + timedelta(minutes=1)
        step = slope
        if volatile:
            step += (0.0008 if index % 2 else -0.0008) if index >= 46 else (0.00005 if index % 2 else -0.00005)
        if index == 60:
            step += last_reversal
        opened = price
        price *= 1 + step
        high = max(opened, price) * 1.0001
        low = min(opened, price) * 0.9999
        volume = 100.0 * (volume_last if index == 60 else 1.0)
        result.append(Candle(
            symbol=symbol, timeframe=Timeframe.ONE_MINUTE,
            open_time=open_time, close_time=close_time,
            open=Decimal(str(opened)), high=Decimal(str(high)), low=Decimal(str(low)),
            close=Decimal(str(price)), volume=Decimal(str(volume)), quote_volume=None,
            number_of_trades=10, is_closed=True, source="fixture",
            event_time=close_time, received_at=close_time,
        ))
    if future:
        item = result[-1]
        result.append(item.model_copy(update={
            "open_time": AS_OF, "close_time": AS_OF + timedelta(minutes=1),
            "event_time": AS_OF + timedelta(minutes=1), "received_at": AS_OF + timedelta(minutes=1),
        }))
    return result


def universe(**kwargs):
    return {symbol: candles(symbol, **kwargs) for symbol in SYMBOLS}


def test_calm_market_none():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.00001), as_of=AS_OF)
    assert value.state is PumpState.NONE and value.event is None


def test_early_expansion_single_leader_not_broad():
    values = universe(slope=0.00003)
    values[Symbol.SOL_USDT] = candles(Symbol.SOL_USDT, slope=0.001)
    value = PumpDetector(SYMBOLS).detect(values, as_of=AS_OF)
    assert value.state is PumpState.EARLY_EXPANSION
    assert value.event.participating_count == 1


def test_broad_move():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.0006), as_of=AS_OF)
    assert value.state is PumpState.BROAD_MOVE


def test_strong_pump():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.001, volume_last=2), as_of=AS_OF)
    assert value.state is PumpState.STRONG_PUMP and value.direction is PumpDirection.UP


def test_extreme_pump():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.002, volume_last=2, volatile=True), as_of=AS_OF)
    assert value.state is PumpState.EXTREME_PUMP


def test_broad_dump_is_symmetric():
    value = PumpDetector(SYMBOLS).detect(universe(slope=-0.001, volume_last=2), as_of=AS_OF)
    assert value.state is PumpState.STRONG_PUMP and value.direction is PumpDirection.DOWN


def test_reversal_risk():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.001, last_reversal=-0.006), as_of=AS_OF)
    assert value.state is PumpState.REVERSAL_RISK


def test_insufficient_history_unknown():
    values = {symbol: candles(symbol)[:40] for symbol in SYMBOLS}
    value = PumpDetector(SYMBOLS).detect(values, as_of=AS_OF)
    assert value.state is PumpState.UNKNOWN_DATA


def test_future_evidence_rejected():
    with pytest.raises(FutureEvidenceError):
        PumpDetector(SYMBOLS).detect(universe(slope=0.001, future=True), as_of=AS_OF)


def test_historical_helper_filters_future_without_lookahead():
    baseline = PumpDetector(SYMBOLS).detect(universe(slope=0.001), as_of=AS_OF)
    values = universe(slope=0.001, future=True)
    for rows in values.values():
        rows[-1] = rows[-1].model_copy(update={"close": Decimal("999999")})
    historical = PumpDetector(SYMBOLS).detect_historical(values, as_of=AS_OF)
    assert historical.state == baseline.state
    assert historical.event.evidence_ids == baseline.event.evidence_ids


def test_breadth_denominator_is_configured_universe():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.001), as_of=AS_OF)
    assert value.event.configured_symbols == 12
    assert "configured symbols, not the whole crypto market" in value.event.breadth_denominator_explanation


def test_detection_latency_has_seconds_unit():
    value = PumpDetector(SYMBOLS).detect(universe(slope=0.001), as_of=AS_OF)
    assert value.event.detection_latency_seconds in {300, 900}
    assert value.event.detected_at - value.event.started_at_estimate == timedelta(seconds=value.event.detection_latency_seconds)


def test_pump_event_is_immutable():
    event = PumpDetector(SYMBOLS).detect(universe(slope=0.001), as_of=AS_OF).event
    with pytest.raises(Exception):
        event.severity = PumpState.NONE


def test_gapped_sequence_is_unknown_data():
    values = universe(slope=0.001)
    values[Symbol.BTC_USDT] = values[Symbol.BTC_USDT][:-2] + values[Symbol.BTC_USDT][-1:]
    for symbol in tuple(SYMBOLS)[1:5]:
        values[symbol] = values[symbol][:-2] + values[symbol][-1:]
    value = PumpDetector(SYMBOLS).detect(values, as_of=AS_OF)
    assert value.eligible_symbols == 7 and value.state is PumpState.UNKNOWN_DATA


def test_event_fingerprint_is_deterministic():
    detector = PumpDetector(SYMBOLS)
    first = detector.detect(universe(slope=0.001), as_of=AS_OF)
    second = detector.detect(universe(slope=0.001), as_of=AS_OF)
    assert first.event.fingerprint == second.event.fingerprint
