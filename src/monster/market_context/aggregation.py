from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Timeframe
from monster.market_context.models import (
    AggregatedCandle, CandleStatus, ContextCoverageMetric, ContextTimeframe,
    ProvenanceMode,
)


ProvenanceResolver = Callable[[Candle], ProvenanceMode]


def require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aggregation timestamp must be timezone-aware")
    return value.astimezone(UTC)


def bucket_start(value: datetime, timeframe: ContextTimeframe) -> datetime:
    current = require_utc(value)
    epoch_minutes = int(current.timestamp() // 60)
    aligned = epoch_minutes - epoch_minutes % timeframe.minutes
    return datetime.fromtimestamp(aligned * 60, tz=UTC)


def bucket_end_exclusive(start: datetime, timeframe: ContextTimeframe) -> datetime:
    return require_utc(start) + timeframe.duration


def _provenance(values: Sequence[ProvenanceMode]) -> tuple[ProvenanceMode, dict[str, int], tuple[str, ...]]:
    counts = Counter(value.value for value in values)
    if not counts:
        return ProvenanceMode.RECONSTRUCTED, {}, ("PROVENANCE_UNAVAILABLE",)
    if len(counts) == 1:
        return ProvenanceMode(next(iter(counts))), dict(sorted(counts.items())), ()
    return (
        ProvenanceMode.RECONSTRUCTED,
        dict(sorted(counts.items())),
        ("MIXED_PROVENANCE_CONSERVATIVELY_RECONSTRUCTED",),
    )


def aggregate_bucket(
    candles: Sequence[Candle], *, symbol, timeframe: ContextTimeframe,
    start: datetime, as_of: datetime,
    provenance_resolver: ProvenanceResolver | None = None,
) -> AggregatedCandle:
    start = require_utc(start)
    current = require_utc(as_of)
    end = bucket_end_exclusive(start, timeframe)
    resolver = provenance_resolver or (lambda _: ProvenanceMode.RECONSTRUCTED)
    selected = sorted(
        (
            item for item in candles
            if item.symbol is symbol and start <= item.open_time < end
        ),
        key=lambda item: (item.open_time, item.source),
    )
    issues: list[str] = []
    eligible = [
        item for item in selected
        if item.is_closed and item.close_time < end and item.received_at <= current
    ]
    if end > current:
        issues.append("FORMING_HIGHER_TIMEFRAME_CANDLE")
    if any(not item.is_closed for item in selected):
        issues.append("FORMING_MINUTE_CANDLE")
    if any(item.received_at > current for item in selected):
        issues.append("FUTURE_OBSERVATION_BLOCKED")
    if any(item.timeframe is not Timeframe.ONE_MINUTE for item in selected):
        issues.append("NON_1M_SOURCE_CANDLE")
    unique: dict[datetime, Candle] = {}
    for item in eligible:
        if item.open_time in unique:
            issues.append("DUPLICATE_MINUTE")
        else:
            unique[item.open_time] = item
    expected_times = tuple(start + timedelta(minutes=index) for index in range(timeframe.minutes))
    missing = [value for value in expected_times if value not in unique]
    if missing:
        issues.append("MISSING_MINUTES")
    usable = (
        end <= current
        and not missing
        and len(unique) == timeframe.minutes
        and not any(issue in issues for issue in (
            "FORMING_MINUTE_CANDLE", "FUTURE_OBSERVATION_BLOCKED",
            "NON_1M_SOURCE_CANDLE", "DUPLICATE_MINUTE",
        ))
    )
    values = [unique[value] for value in expected_times if value in unique]
    provenance, breakdown, provenance_issues = _provenance([resolver(item) for item in values])
    issues.extend(provenance_issues)
    status = CandleStatus.COMPLETE if usable else CandleStatus.PARTIAL if selected else CandleStatus.UNAVAILABLE
    semantic = {
        "symbol": symbol,
        "timeframe": timeframe,
        "open_time": start,
        "close_time": end - timedelta(milliseconds=1),
        "open": values[0].open if values else None,
        "high": max((item.high for item in values), default=None),
        "low": min((item.low for item in values), default=None),
        "close": values[-1].close if values else None,
        "volume": sum((item.volume for item in values), Decimal("0")) if values else None,
        "quote_volume": (
            sum((item.quote_volume for item in values), Decimal("0"))
            if values and all(item.quote_volume is not None for item in values) else None
        ),
        "observed_at": max((item.received_at for item in values), default=None),
        "status": status,
        "expected_minutes": timeframe.minutes,
        "actual_minutes": len(unique),
        "source": "aggregated:" + (values[0].source if values else "unavailable"),
        "provenance": provenance,
        "provenance_breakdown": breakdown,
        "quality_issues": tuple(sorted(set(issues))),
        "evidence_fingerprints": tuple(
            fingerprint(item.model_dump(mode="python")) for item in values
        ),
    }
    return AggregatedCandle(**semantic, fingerprint=fingerprint(semantic))


def aggregate_timeframe(
    candles: Sequence[Candle], *, symbol, timeframe: ContextTimeframe,
    as_of: datetime, provenance_resolver: ProvenanceResolver | None = None,
) -> tuple[AggregatedCandle, ...]:
    current = require_utc(as_of)
    starts = sorted({bucket_start(item.open_time, timeframe) for item in candles if item.symbol is symbol})
    return tuple(
        aggregate_bucket(
            candles, symbol=symbol, timeframe=timeframe, start=start,
            as_of=current, provenance_resolver=provenance_resolver,
        )
        for start in starts
        if bucket_end_exclusive(start, timeframe) <= current
    )


def coverage_for(
    aggregates: Sequence[AggregatedCandle], *, symbol,
    timeframe: ContextTimeframe, period_start: datetime, period_end: datetime,
) -> ContextCoverageMetric:
    start = bucket_start(period_start, timeframe)
    end = bucket_start(period_end, timeframe)
    if bucket_end_exclusive(end, timeframe) <= require_utc(period_end):
        end += timeframe.duration
    expected = max(0, int((end - start) / timeframe.duration))
    values = [
        item for item in aggregates
        if item.symbol is symbol and item.timeframe is timeframe
        and start <= item.open_time < end
    ]
    complete = sum(item.status is CandleStatus.COMPLETE for item in values)
    partial = sum(item.status is CandleStatus.PARTIAL for item in values)
    missing = max(0, expected - complete - partial)
    ratio = Decimal(complete) / Decimal(expected) if expected else None
    return ContextCoverageMetric(
        symbol=symbol, timeframe=timeframe, period_start=start, period_end=end,
        expected_candles=expected, complete_candles=complete,
        partial_candles=partial, missing_candles=missing, ratio=ratio,
    )
