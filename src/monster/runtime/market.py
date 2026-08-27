from __future__ import annotations

import asyncio
import logging
import math
import random
import shutil
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Awaitable, Callable, Sequence

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.repository import CandleRepository
from monster.runtime.models import (
    BackfillSummary,
    CoverageStatus,
    IngestionMode,
    MarketGap,
    ProvenanceRange,
    SourceCursor,
    StartupRecoveryPlan,
)
from monster.runtime.repository import RuntimeRepository


logger = logging.getLogger(__name__)


class BackfillIntegrityError(RuntimeError):
    pass


class RecoveryResourceError(RuntimeError):
    pass


FetchCandles = Callable[..., Awaitable[list[Candle]]]


@dataclass(frozen=True)
class BackfillSource:
    venue: str
    source: str
    fetch: FetchCandles
    critical: bool
    page_limit: int = 1000


def closed_minute_boundary(now: datetime) -> datetime:
    current = now.astimezone(UTC)
    return current.replace(second=0, microsecond=0)


class StartupPlanner:
    def __init__(self, repository: CandleRepository, *, initial_lookback: int = 500) -> None:
        self.repository = repository
        self.initial_lookback = initial_lookback

    async def build(
        self,
        *,
        sources: Sequence[BackfillSource],
        symbols: Sequence[Symbol],
        timeframe: Timeframe,
        now: datetime,
        financial_reconciliation: str,
        available_disk_bytes: int | None = None,
        available_memory_bytes: int | None = None,
        minimum_free_reserve_bytes: int = 2 * 1024**3,
        minimum_free_memory_bytes: int = 512 * 1024**2,
    ) -> StartupRecoveryPlan:
        target = closed_minute_boundary(now)
        gaps: list[MarketGap] = []
        for source in sources:
            for symbol in symbols:
                latest = await self.repository.get_last_closed(
                    symbol, timeframe, source=source.source
                )
                start = (
                    latest.open_time + timeframe.duration
                    if latest is not None
                    else target - timeframe.duration * self.initial_lookback
                )
                missing = max(0, int((target - start) // timeframe.duration))
                gaps.append(
                    MarketGap(
                        venue=source.venue,
                        symbol=symbol.value,
                        timeframe=timeframe.value,
                        source=source.source,
                        start_time=start,
                        end_time=target,
                        missing_candles=missing,
                        status=CoverageStatus.COMPLETE if missing == 0 else CoverageStatus.MISSING,
                        critical=source.critical,
                    )
                )
        requests = sum(math.ceil(item.missing_candles / 1000) for item in gaps)
        estimated_storage = sum(item.missing_candles for item in gaps) * 320
        free = available_disk_bytes
        if free is None:
            free = shutil.disk_usage(".").free
        memory_free = available_memory_bytes
        if memory_free is None:
            memory_free = _available_memory_bytes()
        blockers: list[str] = []
        if estimated_storage + minimum_free_reserve_bytes > free:
            blockers.append("insufficient_free_disk")
        if memory_free is not None and memory_free < minimum_free_memory_bytes:
            blockers.append("insufficient_free_memory")
        return StartupRecoveryPlan(
            created_at=now,
            financial_reconciliation=financial_reconciliation,
            gaps=tuple(gaps),
            estimated_requests=requests,
            estimated_storage_bytes=estimated_storage,
            preflight="BLOCKED_RESOURCE" if blockers else "SAFE",
            blockers=tuple(blockers),
            available_memory_bytes=memory_free,
            available_disk_bytes=free,
        )


class MarketBackfillService:
    """Sequential, bounded and resumable public REST candle recovery."""

    def __init__(
        self,
        candles: CandleRepository,
        runtime: RuntimeRepository,
        *,
        max_workers: int = 1,
        max_retries: int = 4,
        retry_initial_seconds: float = 0.5,
        jitter: Callable[[], float] | None = None,
    ) -> None:
        if not 1 <= max_workers <= 2:
            raise ValueError("runtime backfill max_workers must be 1 or 2")
        self.candles = candles
        self.runtime = runtime
        self.max_workers = max_workers
        self.max_retries = max_retries
        self.retry_initial_seconds = retry_initial_seconds
        self.jitter = jitter or (lambda: random.uniform(0, 0.1))

    async def execute(
        self,
        plan: StartupRecoveryPlan,
        sources: Sequence[BackfillSource],
        *,
        now: datetime,
    ) -> BackfillSummary:
        if plan.preflight != "SAFE":
            raise RecoveryResourceError(",".join(plan.blockers))
        source_map = {(item.venue, item.source): item for item in sources}
        started = datetime.now(UTC)
        disk_before = shutil.disk_usage(".").free
        peak_rss = _rss_bytes()
        requested = recovered = writes = requests = retries = rate_limits = 0
        conflicts: list[str] = []
        remaining = 0
        for gap in plan.gaps:  # intentionally sequential by default
            requested += gap.missing_candles
            if gap.missing_candles == 0:
                continue
            source = source_map[(gap.venue, gap.source)]
            try:
                result = await self._recover_gap(gap, source, observed_at=now)
            except BackfillIntegrityError as exc:
                conflicts.append(str(exc))
                remaining += gap.missing_candles
                if gap.critical:
                    break
                continue
            recovered += result[0]
            writes += result[1]
            requests += result[2]
            retries += result[3]
            rate_limits += result[4]
            if result[0] != gap.missing_candles:
                remaining += gap.missing_candles - result[0]
            current_rss = _rss_bytes()
            if current_rss is not None:
                peak_rss = max(peak_rss or 0, current_rss)
        completed = datetime.now(UTC)
        disk_after = shutil.disk_usage(".").free
        return BackfillSummary(
            status="CONFLICT" if conflicts else "COMPLETE" if remaining == 0 else "INCOMPLETE",
            candles_requested=requested,
            candles_recovered=recovered,
            database_writes=writes,
            api_requests=requests,
            retries=retries,
            rate_limit_events=rate_limits,
            conflicts=tuple(conflicts),
            gaps_remaining=remaining,
            started_at=started,
            completed_at=completed,
            duration_seconds=(completed - started).total_seconds(),
            peak_rss_bytes=peak_rss,
            disk_delta_bytes=max(0, disk_before - disk_after),
        )

    async def _recover_gap(
        self, gap: MarketGap, source: BackfillSource, *, observed_at: datetime
    ) -> tuple[int, int, int, int, int]:
        symbol = Symbol(gap.symbol)
        timeframe = Timeframe(gap.timeframe)
        # Derive the first missing boundary from authoritative DB, not a
        # possibly stale heartbeat/cursor. This also detects internal gaps.
        existing_rows = await self.candles.get_range(
            symbol, timeframe, start_time=gap.start_time, end_time=gap.end_time, source=gap.source
        )
        existing_times = {item.open_time for item in existing_rows if item.is_closed}
        cursor = gap.start_time
        recovered = 0
        while cursor < gap.end_time and cursor in existing_times:
            recovered += 1
            cursor += timeframe.duration
        writes = requests = retries = rate_limits = 0
        while cursor < gap.end_time:
            limit = min(source.page_limit, int((gap.end_time - cursor) // timeframe.duration))
            if limit <= 0:
                break
            page_end = min(gap.end_time, cursor + timeframe.duration * limit)
            page, page_retries, page_limits = await self._fetch_with_backoff(
                source.fetch,
                symbol=symbol,
                timeframe=timeframe,
                limit=limit,
                start_time=cursor,
                end_time=page_end,
            )
            requests += 1 + page_retries
            retries += page_retries
            rate_limits += page_limits
            normalized = self._validate_page(
                page, symbol=symbol, timeframe=timeframe, start=cursor, end=page_end, source=gap.source
            )
            if not normalized:
                break
            for candle in normalized:
                existing = await self.candles.get_by_identity(
                    symbol, timeframe, candle.open_time, gap.source
                )
                if existing is not None and existing.is_closed and not _same_market_values(existing, candle):
                    # A just-closed public candle may briefly be non-final.
                    # Re-read once, but never overwrite trusted data.
                    confirmation = await source.fetch(
                        symbol=symbol,
                        timeframe=timeframe,
                        limit=1,
                        start_time=candle.open_time,
                        end_time=candle.open_time + timeframe.duration,
                    )
                    requests += 1
                    confirmed = self._validate_page(
                        confirmation,
                        symbol=symbol,
                        timeframe=timeframe,
                        start=candle.open_time,
                        end=candle.open_time + timeframe.duration,
                        source=gap.source,
                    )
                    if not confirmed or not _same_market_values(existing, confirmed[0]):
                        differing = [
                            name for name in (
                                "close_time", "open", "high", "low", "close", "volume",
                                "quote_volume", "number_of_trades", "is_closed",
                            )
                            if getattr(existing, name) != getattr(candle, name)
                        ]
                        raise BackfillIntegrityError(
                            f"trusted_candle_conflict:{gap.venue}:{symbol.value}:"
                            f"{candle.open_time.isoformat()}:{','.join(differing)}"
                        )
                if existing is None or not existing.is_closed:
                    await self.candles.upsert(candle)
                    writes += 1
                recovered += 1
            last = normalized[-1].open_time
            if last < cursor:
                raise BackfillIntegrityError("non_advancing_backfill_cursor")
            event_end = last + timeframe.duration
            source_fp = fingerprint(
                {
                    "venue": gap.venue,
                    "symbol": symbol,
                    "source": gap.source,
                    "start": normalized[0].open_time,
                    "end": event_end,
                    "candles": [_market_values(item) for item in normalized],
                }
            )
            await self.runtime.append_provenance(
                ProvenanceRange(
                    venue=gap.venue,
                    symbol=symbol.value,
                    timeframe=timeframe.value,
                    source=gap.source,
                    event_start=normalized[0].open_time,
                    event_end=event_end,
                    observed_at=observed_at,
                    ingested_at=datetime.now(UTC),
                    ingestion_mode=IngestionMode.BACKFILLED,
                    event_count=len(normalized),
                    source_fingerprint=source_fp,
                )
            )
            cursor = event_end
            await self.runtime.upsert_cursor(
                SourceCursor(
                    venue=gap.venue,
                    symbol=symbol.value,
                    timeframe=timeframe.value,
                    source=gap.source,
                    last_successful_poll=datetime.now(UTC),
                    backfill_cursor=cursor,
                    coverage_start=gap.start_time,
                    coverage_end=cursor,
                    coverage_status=(CoverageStatus.COMPLETE if cursor >= gap.end_time else CoverageStatus.GAPPED),
                )
            )
        return recovered, writes, requests, retries, rate_limits

    async def _fetch_with_backoff(self, fetch: FetchCandles, **kwargs):
        retries = rate_limits = 0
        delay = self.retry_initial_seconds
        while True:
            try:
                return await fetch(**kwargs), retries, rate_limits
            except Exception as exc:
                if getattr(exc, "response", None) is not None and exc.response.status_code == 429:
                    rate_limits += 1
                if retries >= self.max_retries:
                    raise
                retries += 1
                await asyncio.sleep(delay + self.jitter())
                delay = min(delay * 2, 30)

    @staticmethod
    def _validate_page(
        page: list[Candle], *, symbol: Symbol, timeframe: Timeframe, start: datetime, end: datetime, source: str
    ) -> list[Candle]:
        ordered = sorted(page, key=lambda item: item.open_time)
        unique: dict[datetime, Candle] = {}
        for candle in ordered:
            if candle.symbol is not symbol or candle.timeframe is not timeframe:
                raise BackfillIntegrityError("historical_candle_identity_mismatch")
            if candle.open_time < start or candle.open_time >= end:
                raise BackfillIntegrityError("historical_candle_outside_requested_boundary")
            if not candle.is_closed:
                raise BackfillIntegrityError("future_or_open_historical_candle")
            normalized = candle.model_copy(update={"source": source})
            previous = unique.get(normalized.open_time)
            if previous is not None and not _same_market_values(previous, normalized):
                raise BackfillIntegrityError("conflicting_duplicate_api_candle")
            unique[normalized.open_time] = normalized
        values = list(unique.values())
        for left, right in zip(values, values[1:]):
            if right.open_time - left.open_time != timeframe.duration:
                raise BackfillIntegrityError("gapped_historical_api_response")
        return values


def _market_values(candle: Candle) -> tuple[object, ...]:
    return (
        candle.open_time, candle.close_time, candle.open, candle.high, candle.low,
        candle.close, candle.volume, candle.quote_volume, candle.number_of_trades,
        candle.is_closed,
    )


def _same_market_values(left: Candle, right: Candle) -> bool:
    return _market_values(left) == _market_values(right)


def _available_memory_bytes() -> int | None:
    if sys.platform == "win32":
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
                    ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong),
                    ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong),
                    ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong),
                    ("avail_extended", ctypes.c_ulonglong),
                ]

            value = MemoryStatus()
            value.length = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
                return int(value.avail_phys)
        except Exception:
            return None
    try:
        return int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        return None


def _rss_bytes() -> int | None:
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD), ("page_fault_count", wintypes.DWORD),
                    ("peak_working_set_size", ctypes.c_size_t),
                    ("working_set_size", ctypes.c_size_t),
                    ("quota_peak_paged_pool_usage", ctypes.c_size_t),
                    ("quota_paged_pool_usage", ctypes.c_size_t),
                    ("quota_peak_non_paged_pool_usage", ctypes.c_size_t),
                    ("quota_non_paged_pool_usage", ctypes.c_size_t),
                    ("pagefile_usage", ctypes.c_size_t), ("peak_pagefile_usage", ctypes.c_size_t),
                ]

            value = Counters()
            value.cb = ctypes.sizeof(Counters)
            get_process = ctypes.windll.kernel32.GetCurrentProcess
            get_process.restype = wintypes.HANDLE
            handle = get_process()
            function = getattr(
                ctypes.windll.kernel32,
                "K32GetProcessMemoryInfo",
                ctypes.windll.psapi.GetProcessMemoryInfo,
            )
            function.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            function.restype = wintypes.BOOL
            if function(handle, ctypes.byref(value), value.cb):
                return int(value.peak_working_set_size)
        except Exception:
            return None
    try:
        import resource
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value * (1024 if sys.platform != "darwin" else 1))
    except (ImportError, OSError, ValueError):
        return None
