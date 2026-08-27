from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Protocol

from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.provider import MarketDataProvider
from monster.market.repository import CandleRepository
from monster.replay.manifest import chunk_manifest, dataset_fingerprint, make_manifest
from monster.replay.models import (
    DatasetIntegrity,
    DatasetManifest,
    HistoricalReplayMode,
    HistoricalBackfillProgress,
    ReplayChunkTelemetry,
    ReplayConfig,
    ReplaySourceCursor,
    MissingCandleRange,
    SymbolRangeManifest,
)


class DatasetIntegrityError(ValueError):
    def __init__(self, report: DatasetIntegrity) -> None:
        super().__init__("historical dataset failed integrity validation")
        self.report = report


class HistoricalReplaySource(Protocol):
    async def load(self, config: ReplayConfig) -> "ReplayMarketDataset": ...


# Backward-compatible name used by Phase 4C callers.
HistoricalMarketDataSource = HistoricalReplaySource


class ReplayMarketDataset(Protocol):
    config: ReplayConfig
    integrity: DatasetIntegrity
    fingerprint: str
    manifest: DatasetManifest
    mode: HistoricalReplayMode

    async def prepare(self, *, as_of: datetime, history_limit: int) -> None: ...

    def visible_candles(
        self, symbol: Symbol, *, as_of: datetime, limit: int | None = None
    ) -> list[Candle]: ...

    def latest_visible(self, symbol: Symbol, *, as_of: datetime) -> Candle | None: ...

    @property
    def cursor(self) -> ReplaySourceCursor | None: ...

    @property
    def telemetry(self) -> ReplayChunkTelemetry: ...


class ReplayDataset:
    mode = HistoricalReplayMode.MATERIALIZED

    def __init__(
        self,
        config: ReplayConfig,
        candles: Mapping[Symbol, Sequence[Candle]],
        *,
        strict: bool = True,
    ) -> None:
        self.config = config
        self._candles = {symbol: tuple(items) for symbol, items in candles.items()}
        self.integrity = self._inspect()
        if strict and not self.integrity.valid:
            raise DatasetIntegrityError(self.integrity)
        self.fingerprint = dataset_fingerprint(config.symbols, self._candles)
        self.manifest = self._manifest()

    async def prepare(self, *, as_of: datetime, history_limit: int) -> None:
        if history_limit <= 0:
            raise ValueError("history_limit must be positive")

    @property
    def cursor(self) -> ReplaySourceCursor | None:
        return None

    @property
    def telemetry(self) -> ReplayChunkTelemetry:
        count = sum(len(items) for items in self._candles.values())
        return ReplayChunkTelemetry(
            chunks_loaded=0,
            chunks_released=0,
            sql_queries=0,
            candles_loaded=count,
            candle_rows_released=0,
            shared_chunk_cache_hits=0,
            shared_chunk_cache_entries=0,
            resident_candles=count,
            peak_resident_candles=count,
        )

    def candles_for(self, symbol: Symbol) -> tuple[Candle, ...]:
        return self._candles.get(symbol, ())

    def visible_candles(
        self,
        symbol: Symbol,
        *,
        as_of: datetime,
        limit: int | None = None,
    ) -> list[Candle]:
        cutoff = as_of.astimezone(UTC)
        visible = [
            candle
            for candle in self.candles_for(symbol)
            if candle.close_time <= cutoff
        ]
        return visible[-limit:] if limit is not None else visible

    def latest_visible(self, symbol: Symbol, *, as_of: datetime) -> Candle | None:
        visible = self.visible_candles(symbol, as_of=as_of, limit=1)
        return visible[-1] if visible else None

    def _inspect(self) -> DatasetIntegrity:
        gaps = duplicates = ordering = timezone = timeframe = forming = bounds = 0
        candle_count = evaluation_count = warmup_count = 0
        insufficient: list[Symbol] = []
        issues: set[str] = set()
        expected_delta = self.config.timeframe.duration

        for symbol in self.config.symbols:
            items = self.candles_for(symbol)
            candle_count += len(items)
            seen: set[datetime] = set()
            symbol_warmup = 0
            symbol_evaluation = 0
            for candle in items:
                if candle.symbol is not symbol:
                    issues.add("mixed_symbols")
                if candle.open_time.tzinfo is None or candle.close_time.tzinfo is None:
                    timezone += 1
                if candle.timeframe is not self.config.timeframe:
                    timeframe += 1
                if not candle.is_closed:
                    forming += 1
                if candle.open_time < self.config.warmup_start or candle.close_time > self.config.end_time:
                    bounds += 1
                if candle.open_time in seen:
                    duplicates += 1
                seen.add(candle.open_time)
                if candle.close_time <= self.config.start_time:
                    symbol_warmup += 1
                elif candle.close_time <= self.config.end_time:
                    symbol_evaluation += 1
            for previous, current in zip(items, items[1:]):
                if current.open_time <= previous.open_time:
                    ordering += 1
                elif current.open_time - previous.open_time != expected_delta:
                    gaps += 1
            warmup_count += symbol_warmup
            evaluation_count += symbol_evaluation
            if symbol_warmup < FeatureCalculator.REQUIRED_CANDLES:
                insufficient.append(symbol)
            if symbol_evaluation == 0:
                issues.add("evaluation_data_missing")

        if gaps:
            issues.add("candle_gaps")
        if duplicates:
            issues.add("duplicate_candles")
        if ordering:
            issues.add("non_monotonic_sequence")
        if timezone:
            issues.add("naive_timestamps")
        if timeframe:
            issues.add("unexpected_timeframe")
        if forming:
            issues.add("forming_candles")
        if bounds:
            issues.add("out_of_bounds")
        if insufficient:
            issues.add("insufficient_warmup")
        return DatasetIntegrity(
            candle_count=candle_count,
            evaluation_candle_count=evaluation_count,
            warmup_candle_count=warmup_count,
            gaps=gaps,
            duplicate_candles=duplicates,
            ordering_errors=ordering,
            timezone_errors=timezone,
            timeframe_errors=timeframe,
            forming_candles=forming,
            out_of_bounds=bounds,
            insufficient_warmup_symbols=tuple(insufficient),
            issues=tuple(sorted(issues)),
        )

    def _manifest(self) -> DatasetManifest:
        expected = int(
            (self.config.end_time - self.config.warmup_start)
            // self.config.timeframe.duration
        )
        symbols = []
        for symbol in self.config.symbols:
            values = self.candles_for(symbol)
            gaps = sum(
                current.open_time - previous.open_time != self.config.timeframe.duration
                for previous, current in zip(values, values[1:])
            )
            duplicates = len(values) - len({item.open_time for item in values})
            missing = []
            cursor = self.config.warmup_start
            for candle in values:
                if candle.open_time > cursor:
                    missing.append(
                        MissingCandleRange(start_time=cursor, end_time=candle.open_time)
                    )
                cursor = max(cursor, candle.open_time + self.config.timeframe.duration)
            if cursor < self.config.end_time:
                missing.append(
                    MissingCandleRange(start_time=cursor, end_time=self.config.end_time)
                )
            symbols.append(
                SymbolRangeManifest(
                    symbol=symbol,
                    candle_count=len(values),
                    expected_candle_count=expected,
                    first_open_time=values[0].open_time if values else None,
                    last_open_time=values[-1].open_time if values else None,
                    gaps=gaps,
                    duplicate_candles=duplicates,
                    missing_ranges=tuple(missing),
                    ready=self.integrity.valid and len(values) == expected,
                    chunks=(
                        chunk_manifest(
                            symbol,
                            self.config.warmup_start,
                            self.config.end_time,
                            values,
                        ),
                    ),
                )
            )
        return make_manifest(
            config=self.config,
            symbols=symbols,
            aggregate_fingerprint=self.fingerprint,
        )


class InMemoryHistoricalMarketDataSource:
    def __init__(self, candles: Mapping[Symbol, Sequence[Candle]], *, strict: bool = True) -> None:
        self._candles = candles
        self._strict = strict

    async def load(self, config: ReplayConfig) -> ReplayDataset:
        return ReplayDataset(config, self._candles, strict=self._strict)


class RepositoryHistoricalMarketDataSource:
    def __init__(self, repository: CandleRepository, *, strict: bool = True) -> None:
        self._repository = repository
        self._strict = strict

    async def load(self, config: ReplayConfig) -> ReplayDataset:
        candles = await asyncio.gather(
            *(
                self._repository.get_range(
                    symbol,
                    config.timeframe,
                    start_time=config.warmup_start,
                    end_time=config.end_time,
                    source=config.source,
                )
                for symbol in config.symbols
            )
        )
        return ReplayDataset(
            config,
            dict(zip(config.symbols, candles, strict=True)),
            strict=self._strict,
        )


class HistoricalCandleImporter:
    """Explicit, paginated import through a normalized public market-data provider."""

    def __init__(
        self,
        provider: MarketDataProvider,
        repository: CandleRepository,
        *,
        source: str = "binance_rest_history",
        page_limit: int = 1000,
        request_delay_seconds: float = 0.1,
    ) -> None:
        if not 1 <= page_limit <= 1000:
            raise ValueError("historical page_limit must be between 1 and 1000")
        if request_delay_seconds < 0:
            raise ValueError("request delay cannot be negative")
        self._provider = provider
        self._repository = repository
        self._source = source
        self._page_limit = page_limit
        self._request_delay_seconds = request_delay_seconds

    async def import_range(
        self,
        symbols: Sequence[Symbol],
        *,
        start_time: datetime,
        end_time: datetime,
        timeframe: Timeframe = Timeframe.ONE_MINUTE,
        resume: bool = False,
        progress_callback: Callable[
            [HistoricalBackfillProgress], Awaitable[None] | None
        ]
        | None = None,
    ) -> dict[Symbol, int]:
        if start_time.tzinfo is None or end_time.tzinfo is None:
            raise ValueError("historical import timestamps must be timezone-aware")
        start = start_time.astimezone(UTC)
        end = end_time.astimezone(UTC)
        if start >= end:
            raise ValueError("historical import start must be before end")
        counts: dict[Symbol, int] = {}
        for symbol in symbols:
            cursor = start
            imported = 0
            reused = 0
            pages = 0
            while cursor < end:
                page_end = min(
                    cursor + timeframe.duration * self._page_limit,
                    end,
                )
                if resume:
                    existing = await self._repository.get_range(
                        symbol,
                        timeframe,
                        start_time=cursor,
                        end_time=page_end,
                        source=self._source,
                    )
                    expected_page_count = int(
                        (page_end - cursor) // timeframe.duration
                    )
                    if (
                        len(existing) == expected_page_count
                        and all(
                            candle.open_time
                            == cursor + index * timeframe.duration
                            for index, candle in enumerate(existing)
                        )
                    ):
                        reused += len(existing)
                        cursor = page_end
                        pages += 1
                        await _report_backfill_progress(
                            progress_callback,
                            HistoricalBackfillProgress(
                                symbol=symbol,
                                range_start=start,
                                range_end=end,
                                cursor=cursor,
                                pages_completed=pages,
                                candles_written=imported,
                                candles_reused=reused,
                                completed=cursor >= end,
                            ),
                        )
                        continue
                batch = await self._provider.fetch_candles(
                    symbol,
                    timeframe,
                    limit=self._page_limit,
                    start_time=cursor,
                    end_time=page_end,
                )
                eligible = [
                    candle
                    for candle in batch
                    if candle.open_time >= cursor and candle.close_time <= end
                ]
                if not eligible:
                    break
                normalized = [
                    candle.model_copy(
                        update={"source": self._source, "is_closed": True}
                    )
                    for candle in eligible
                ]
                await self._repository.upsert_many(normalized)
                imported += len(normalized)
                next_cursor = eligible[-1].open_time + timeframe.duration
                if next_cursor <= cursor:
                    raise ValueError("historical provider pagination did not advance")
                cursor = next_cursor
                pages += 1
                await _report_backfill_progress(
                    progress_callback,
                    HistoricalBackfillProgress(
                        symbol=symbol,
                        range_start=start,
                        range_end=end,
                        cursor=cursor,
                        pages_completed=pages,
                        candles_written=imported,
                        candles_reused=reused,
                        completed=cursor >= end,
                    ),
                )
                if len(batch) < self._page_limit:
                    break
                if self._request_delay_seconds:
                    await asyncio.sleep(self._request_delay_seconds)
            counts[symbol] = imported
        return counts


async def _report_backfill_progress(
    callback: Callable[[HistoricalBackfillProgress], Awaitable[None] | None] | None,
    progress: HistoricalBackfillProgress,
) -> None:
    if callback is None:
        return
    result = callback(progress)
    if result is not None:
        await result
