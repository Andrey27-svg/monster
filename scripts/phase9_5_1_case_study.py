"""Bounded public Binance 1m pump-detector case study; never starts Monster."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from monster.market.models import Candle, Symbol
from monster.pump.detector import DETECTOR_VERSION, PumpDetector
from monster.pump.models import PumpState


BINANCE_KLINES = "https://api.binance.com/api/v3/klines"
DEFAULT_START = datetime(2026, 8, 19, 13, tzinfo=UTC)
DEFAULT_END = datetime(2026, 8, 19, 21, tzinfo=UTC)


def _fetch(client: httpx.Client, symbol: Symbol, start: datetime, end: datetime) -> tuple[Candle, ...]:
    raw_symbol = symbol.value.replace("/", "")
    response = client.get(BINANCE_KLINES, params={
        "symbol": raw_symbol, "interval": "1m",
        "startTime": int(start.timestamp() * 1000),
        "endTime": int(end.timestamp() * 1000) - 1,
        "limit": 1000,
    })
    response.raise_for_status()
    result = []
    for item in response.json():
        open_time = datetime.fromtimestamp(item[0] / 1000, UTC)
        close_time = datetime.fromtimestamp(item[6] / 1000, UTC)
        # Binance closeTime is the last millisecond in the interval.  The detector
        # uses an exclusive one-minute boundary for deterministic point-in-time replay.
        boundary = open_time + timedelta(minutes=1)
        result.append(Candle(
            symbol=symbol, open_time=open_time, close_time=boundary,
            open=Decimal(item[1]), high=Decimal(item[2]), low=Decimal(item[3]),
            close=Decimal(item[4]), volume=Decimal(item[5]), quote_volume=Decimal(item[7]),
            number_of_trades=int(item[8]), is_closed=True, source="binance_public_rest_history",
            event_time=boundary, received_at=boundary,
        ))
    return tuple(result)


def run(start: datetime, end: datetime) -> dict:
    symbols = tuple(Symbol)
    fetch_start = start - timedelta(minutes=61)
    with httpx.Client(timeout=20, trust_env=False) as client:
        histories = {symbol: _fetch(client, symbol, fetch_start, end) for symbol in symbols}
    detector = PumpDetector(symbols)
    events = []
    states = Counter()
    first_by_state = {}
    cursor = start
    previous = None
    while cursor <= end:
        value = detector.detect_historical(histories, as_of=cursor)
        states[value.state.value] += 1
        first_by_state.setdefault(value.state.value, cursor)
        current = (value.state.value, value.direction.value)
        if value.event is not None and current != previous:
            events.append(value.event.model_dump(mode="json"))
        previous = current
        cursor += timedelta(minutes=1)
    strong = next((item for item in events if item["severity"] in {
        PumpState.STRONG_PUMP.value, PumpState.EXTREME_PUMP.value,
    }), None)
    return {
        "case_study_version": "phase9.5.1-aug19-v1",
        "detector_version": DETECTOR_VERSION,
        "source": "Binance public spot REST klines; no API key",
        "window_start": start.isoformat(), "window_end": end.isoformat(),
        "configured_symbols": [item.value for item in symbols],
        "point_in_time": True, "post_event_labels_used_as_detector_input": False,
        "state_minute_counts": dict(states),
        "first_state_at": {key: value.isoformat() for key, value in first_by_state.items()},
        "state_transitions": events,
        "first_strong_or_extreme": strong,
        "objective_start_semantics": (
            "POST_EVENT_LABEL_NOT_COMPUTED: objective start requires an independently "
            "preregistered labeling rule; detector started_at_estimate is not relabeled as truth."
        ),
        "actual_scanner_baseline_risk_timeline": "NOT_AVAILABLE_WITHOUT_DURABLE_POSTGRESQL_EVIDENCE",
        "production_visibility": (
            "Last previously confirmed production closed candle was 2026-08-19T18:12:59.999Z; "
            "runtime incident evidence is documented separately and is not inferred from Binance history."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/phase9_5_1/aug19_pump_case_study.json")
    args = parser.parse_args()
    result = run(DEFAULT_START, DEFAULT_END)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
