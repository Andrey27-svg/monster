from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol
from monster.market.repository import CandleRepository
from monster.replay.manifest import (
    candle_fingerprint_bytes,
    candles_fingerprint,
    chunk_manifest,
    make_manifest,
    manifest_identity_fingerprint,
)
from monster.replay.models import (
    DatasetIntegrity,
    DatasetManifest,
    HistoricalReplayMode,
    ReplayChunkTelemetry,
    ReplayConfig,
    ReplaySourceCursor,
    MissingCandleRange,
    SymbolRangeManifest,
)
from monster.replay.source import DatasetIntegrityError


class DatasetMutationError(RuntimeError):
    pass


class StreamingSQLReplayDataset:
    """Bounded, manifest-verified rolling view over normalized SQL candles.

    Full-period candles are never retained. Fixed chunks are loaded in one
    deterministic multi-symbol query, validated, and released after their
    warm-up contribution can no longer affect a snapshot.
    """

    mode = HistoricalReplayMode.STREAMING_SQL

    def __init__(
        self,
        *,
        config: ReplayConfig,
        repository: CandleRepository,
        manifest: DatasetManifest,
        integrity: DatasetIntegrity,
        boundary_candles: dict[tuple[Symbol, str], Candle],
        chunk_minutes: int,
        max_cached_chunks: int,
    ) -> None:
        self.config = config
        expected_manifest_fingerprint = manifest_identity_fingerprint(
            config=config,
            symbols=manifest.symbols,
            aggregate_fingerprint=manifest.aggregate_fingerprint,
        )
        if expected_manifest_fingerprint != manifest.manifest_fingerprint:
            raise DatasetMutationError("dataset manifest fingerprint is invalid")
        self._repository = repository
        self.manifest = manifest
        self.integrity = integrity
        self.fingerprint = manifest.aggregate_fingerprint
        self._boundary_candles = boundary_candles
        self._chunk_duration = timedelta(minutes=chunk_minutes)
        self._max_cached_chunks = max_cached_chunks
        self._shared_chunk_cache: OrderedDict[datetime, tuple[Candle, ...]] = (
            OrderedDict()
        )
        self._manifest_chunks = {
            (item.symbol, chunk.start_time): chunk
            for item in manifest.symbols
            for chunk in item.chunks
        }
        self._loaded: dict[datetime, tuple[Candle, ...]] = {}
        self._prepared_as_of: datetime | None = None
        self._history_limit = config.warmup_candles
        self._chunks_loaded = 0
        self._chunks_released = 0
        self._sql_queries = 0
        self._candles_loaded = 0
        self._candle_rows_released = 0
        self._shared_chunk_cache_hits = 0
        self._sql_read_seconds = 0.0
        self._prepare_seconds = 0.0
        self._peak_resident = 0

    async def prepare(self, *, as_of: datetime, history_limit: int) -> None:
        prepare_started = time.perf_counter()
        cutoff = as_of.astimezone(UTC)
        if not self.config.start_time <= cutoff <= self.config.end_time:
            raise ValueError("streaming replay cursor is outside the configured range")
        if history_limit <= 0:
            raise ValueError("history_limit must be positive")
        if self._prepared_as_of is not None and cutoff < self._prepared_as_of:
            self._loaded.clear()
        self._history_limit = history_limit
        earliest_open = max(
            self.config.warmup_start,
            cutoff - self.config.timeframe.duration * history_limit,
        )
        latest_open = min(
            self.config.end_time - self.config.timeframe.duration,
            cutoff - self.config.timeframe.duration,
        )
        required_starts = set(self._chunk_starts(earliest_open, latest_open))
        for chunk_start in sorted(set(self._loaded) - required_starts):
            self._candle_rows_released += len(self._loaded[chunk_start])
            del self._loaded[chunk_start]
            self._chunks_released += 1
        for chunk_start in sorted(required_starts - set(self._loaded)):
            await self._load_chunk(chunk_start)
        self._prepared_as_of = cutoff
        self._peak_resident = max(self._peak_resident, self._resident_candles)
        self._prepare_seconds += time.perf_counter() - prepare_started

    def visible_candles(
        self,
        symbol: Symbol,
        *,
        as_of: datetime,
        limit: int | None = None,
    ) -> list[Candle]:
        cutoff = as_of.astimezone(UTC)
        if self._prepared_as_of != cutoff:
            raise RuntimeError("streaming dataset must be prepared for the requested time")
        values = [
            candle
            for chunk_start in sorted(self._loaded)
            for candle in self._loaded[chunk_start]
            if candle.symbol is symbol and candle.close_time <= cutoff
        ]
        return values[-limit:] if limit is not None else values

    def latest_visible(self, symbol: Symbol, *, as_of: datetime) -> Candle | None:
        cutoff = as_of.astimezone(UTC)
        if self._prepared_as_of == cutoff:
            values = self.visible_candles(symbol, as_of=cutoff, limit=1)
            return values[-1] if values else None
        if cutoff == self.config.start_time:
            return self._boundary_candles.get((symbol, "start"))
        if cutoff == self.config.end_time:
            return self._boundary_candles.get((symbol, "end"))
        raise RuntimeError("historical random access is unavailable in streaming mode")

    @property
    def cursor(self) -> ReplaySourceCursor | None:
        if self._prepared_as_of is None:
            return None
        starts = sorted(self._loaded)
        return ReplaySourceCursor(
            mode=self.mode,
            prepared_as_of=self._prepared_as_of,
            loaded_chunk_start=starts[0] if starts else None,
            loaded_chunk_end=(
                min(starts[-1] + self._chunk_duration, self.config.end_time)
                if starts
                else None
            ),
        )

    @property
    def telemetry(self) -> ReplayChunkTelemetry:
        starts = sorted(self._loaded)
        return ReplayChunkTelemetry(
            chunks_loaded=self._chunks_loaded,
            chunks_released=self._chunks_released,
            sql_queries=self._sql_queries,
            candles_loaded=self._candles_loaded,
            candle_rows_released=self._candle_rows_released,
            shared_chunk_cache_hits=self._shared_chunk_cache_hits,
            shared_chunk_cache_entries=len(self._shared_chunk_cache),
            resident_candles=self._resident_candles,
            peak_resident_candles=self._peak_resident,
            current_chunk_start=starts[0] if starts else None,
            current_chunk_end=(
                min(starts[-1] + self._chunk_duration, self.config.end_time)
                if starts
                else None
            ),
            sql_read_seconds=self._sql_read_seconds,
            prepare_seconds=self._prepare_seconds,
        )

    async def verify_unchanged(self) -> None:
        rebuilt, _, _ = await build_dataset_manifest(
            self._repository,
            self.config,
            chunk_minutes=int(self._chunk_duration.total_seconds() // 60),
        )
        if rebuilt.manifest_fingerprint != self.manifest.manifest_fingerprint:
            raise DatasetMutationError("historical dataset changed during replay")

    @property
    def _resident_candles(self) -> int:
        return sum(len(candles) for candles in self._loaded.values())

    def _chunk_starts(
        self, earliest_open: datetime, latest_open: datetime
    ) -> Sequence[datetime]:
        if latest_open < earliest_open:
            return ()
        first_index = int(
            (earliest_open - self.config.warmup_start) // self._chunk_duration
        )
        last_index = int(
            (latest_open - self.config.warmup_start) // self._chunk_duration
        )
        return tuple(
            self.config.warmup_start + index * self._chunk_duration
            for index in range(first_index, last_index + 1)
        )

    async def _load_chunk(self, chunk_start: datetime) -> None:
        cached = self._shared_chunk_cache.get(chunk_start)
        if cached is not None:
            self._shared_chunk_cache.move_to_end(chunk_start)
            self._loaded[chunk_start] = cached
            self._chunks_loaded += 1
            self._candles_loaded += len(cached)
            self._shared_chunk_cache_hits += 1
            return
        chunk_end = min(chunk_start + self._chunk_duration, self.config.end_time)
        sql_started = time.perf_counter()
        candles = await self._repository.get_multi_range(
            self.config.symbols,
            self.config.timeframe,
            start_time=chunk_start,
            end_time=chunk_end,
            source=self.config.source,
        )
        self._sql_read_seconds += time.perf_counter() - sql_started
        self._sql_queries += 1
        grouped = {symbol: [] for symbol in self.config.symbols}
        canonical_order = {symbol: index for index, symbol in enumerate(self.config.symbols)}
        if candles != sorted(
            candles,
            key=lambda candle: (
                candle.open_time,
                canonical_order[candle.symbol],
                candle.source,
            ),
        ):
            raise DatasetMutationError("SQL chunk was not returned in canonical order")
        for candle in candles:
            grouped[candle.symbol].append(candle)
        for symbol, values in grouped.items():
            expected = self._manifest_chunks.get((symbol, chunk_start))
            if expected is None or expected.candle_count != len(values):
                raise DatasetMutationError("SQL chunk count differs from dataset manifest")
            if expected.fingerprint != candles_fingerprint(values):
                raise DatasetMutationError("SQL chunk fingerprint differs from dataset manifest")
        self._loaded[chunk_start] = tuple(candles)
        if self._max_cached_chunks:
            self._shared_chunk_cache[chunk_start] = self._loaded[chunk_start]
            self._shared_chunk_cache.move_to_end(chunk_start)
            while len(self._shared_chunk_cache) > self._max_cached_chunks:
                self._shared_chunk_cache.popitem(last=False)
        self._chunks_loaded += 1
        self._candles_loaded += len(candles)


class StreamingSQLHistoricalMarketDataSource:
    def __init__(
        self,
        repository: CandleRepository,
        *,
        strict: bool = True,
        chunk_minutes: int = 240,
        max_cached_chunks: int = 4,
    ) -> None:
        if not 1 <= chunk_minutes <= 1440:
            raise ValueError("chunk_minutes must be between 1 and 1440")
        if not 0 <= max_cached_chunks <= 32:
            raise ValueError("max_cached_chunks must be between 0 and 32")
        self._repository = repository
        self._strict = strict
        self._chunk_minutes = chunk_minutes
        self._max_cached_chunks = max_cached_chunks
        self._cache: dict[
            tuple[datetime, datetime, datetime, tuple[Symbol, ...], str, str],
            tuple[DatasetManifest, DatasetIntegrity, dict[tuple[Symbol, str], Candle]],
        ] = {}

    async def load(self, config: ReplayConfig) -> StreamingSQLReplayDataset:
        key = (
            config.warmup_start,
            config.start_time,
            config.end_time,
            config.symbols,
            config.timeframe.value,
            config.source,
        )
        built = self._cache.get(key)
        if built is None:
            built = await build_dataset_manifest(
                self._repository, config, chunk_minutes=self._chunk_minutes
            )
            self._cache[key] = built
        manifest, integrity, boundaries = built
        if self._strict and not integrity.valid:
            raise DatasetIntegrityError(integrity)
        return StreamingSQLReplayDataset(
            config=config,
            repository=self._repository,
            manifest=manifest,
            integrity=integrity,
            boundary_candles=boundaries,
            chunk_minutes=self._chunk_minutes,
            max_cached_chunks=self._max_cached_chunks,
        )

    def invalidate(self, config: ReplayConfig) -> None:
        key = (
            config.warmup_start,
            config.start_time,
            config.end_time,
            config.symbols,
            config.timeframe.value,
            config.source,
        )
        self._cache.pop(key, None)


async def build_dataset_manifest(
    repository: CandleRepository,
    config: ReplayConfig,
    *,
    chunk_minutes: int,
) -> tuple[DatasetManifest, DatasetIntegrity, dict[tuple[Symbol, str], Candle]]:
    """Scan sequentially in bounded chunks and build a deterministic manifest."""
    chunk_delta = timedelta(minutes=chunk_minutes)
    expected_delta = config.timeframe.duration
    expected_count = int((config.end_time - config.warmup_start) // expected_delta)
    aggregate = hashlib.sha256()
    symbol_manifests: list[SymbolRangeManifest] = []
    boundaries: dict[tuple[Symbol, str], Candle] = {}
    totals = {
        "candles": 0,
        "evaluation": 0,
        "warmup": 0,
        "gaps": 0,
        "duplicates": 0,
        "ordering": 0,
        "timezone": 0,
        "timeframe": 0,
        "forming": 0,
        "bounds": 0,
    }
    insufficient: list[Symbol] = []
    issues: set[str] = set()
    for symbol in config.symbols:
        cursor = config.warmup_start
        previous: Candle | None = None
        first: Candle | None = None
        last: Candle | None = None
        count = warmup = evaluation = gaps = duplicates = 0
        missing: list[MissingCandleRange] = []
        seen: set[datetime] = set()
        chunks = []
        while cursor < config.end_time:
            chunk_end = min(cursor + chunk_delta, config.end_time)
            values = await repository.get_range(
                symbol,
                config.timeframe,
                start_time=cursor,
                end_time=chunk_end,
                source=config.source,
            )
            chunks.append(chunk_manifest(symbol, cursor, chunk_end, values))
            for candle in values:
                aggregate.update(candle_fingerprint_bytes(candle))
                count += 1
                first = first or candle
                last = candle
                if candle.open_time in seen:
                    duplicates += 1
                seen.add(candle.open_time)
                if previous is not None:
                    if candle.open_time <= previous.open_time:
                        totals["ordering"] += 1
                    elif candle.open_time - previous.open_time != expected_delta:
                        gaps += 1
                        missing.append(
                            MissingCandleRange(
                                start_time=previous.open_time + expected_delta,
                                end_time=candle.open_time,
                            )
                        )
                previous = candle
                if candle.close_time <= config.start_time:
                    warmup += 1
                    boundaries[(symbol, "start")] = candle
                elif candle.close_time <= config.end_time:
                    evaluation += 1
                if candle.close_time <= config.end_time:
                    boundaries[(symbol, "end")] = candle
                if candle.open_time.tzinfo is None or candle.close_time.tzinfo is None:
                    totals["timezone"] += 1
                if candle.timeframe is not config.timeframe:
                    totals["timeframe"] += 1
                if not candle.is_closed:
                    totals["forming"] += 1
                if candle.open_time < config.warmup_start or candle.close_time > config.end_time:
                    totals["bounds"] += 1
            cursor = chunk_end
        if first is None:
            missing.append(
                MissingCandleRange(
                    start_time=config.warmup_start, end_time=config.end_time
                )
            )
        else:
            if first.open_time > config.warmup_start:
                missing.insert(
                    0,
                    MissingCandleRange(
                        start_time=config.warmup_start, end_time=first.open_time
                    ),
                )
            assert last is not None
            tail_start = last.open_time + expected_delta
            if tail_start < config.end_time:
                missing.append(
                    MissingCandleRange(start_time=tail_start, end_time=config.end_time)
                )
        totals["candles"] += count
        totals["evaluation"] += evaluation
        totals["warmup"] += warmup
        totals["gaps"] += gaps
        totals["duplicates"] += duplicates
        if warmup < FeatureCalculator.REQUIRED_CANDLES:
            insufficient.append(symbol)
        if evaluation == 0:
            issues.add("evaluation_data_missing")
        ready = (
            count == expected_count
            and gaps == 0
            and duplicates == 0
            and warmup >= FeatureCalculator.REQUIRED_CANDLES
            and evaluation > 0
        )
        symbol_manifests.append(
            SymbolRangeManifest(
                symbol=symbol,
                candle_count=count,
                expected_candle_count=expected_count,
                first_open_time=first.open_time if first else None,
                last_open_time=last.open_time if last else None,
                gaps=gaps,
                duplicate_candles=duplicates,
                missing_ranges=tuple(missing),
                ready=ready,
                chunks=tuple(chunks),
            )
        )
    if totals["gaps"]:
        issues.add("candle_gaps")
    if totals["duplicates"]:
        issues.add("duplicate_candles")
    if totals["ordering"]:
        issues.add("non_monotonic_sequence")
    if totals["timezone"]:
        issues.add("naive_timestamps")
    if totals["timeframe"]:
        issues.add("unexpected_timeframe")
    if totals["forming"]:
        issues.add("forming_candles")
    if totals["bounds"]:
        issues.add("out_of_bounds")
    if insufficient:
        issues.add("insufficient_warmup")
    if any(not item.ready for item in symbol_manifests):
        issues.add("range_not_ready")
    integrity = DatasetIntegrity(
        candle_count=totals["candles"],
        evaluation_candle_count=totals["evaluation"],
        warmup_candle_count=totals["warmup"],
        gaps=totals["gaps"],
        duplicate_candles=totals["duplicates"],
        ordering_errors=totals["ordering"],
        timezone_errors=totals["timezone"],
        timeframe_errors=totals["timeframe"],
        forming_candles=totals["forming"],
        out_of_bounds=totals["bounds"],
        insufficient_warmup_symbols=tuple(insufficient),
        issues=tuple(sorted(issues)),
    )
    manifest = make_manifest(
        config=config,
        symbols=symbol_manifests,
        aggregate_fingerprint=aggregate.hexdigest(),
    )
    return manifest, integrity, boundaries
