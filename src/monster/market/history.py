from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.multiexchange import MultiExchangeMarketIntelligence
from monster.market.repository import CandleRepository
from monster.market.venue import (
    CrossExchangeSnapshot,
    ExchangeVenue,
    MultiExchangeConfig,
    VenueCandle,
    symbol_mapping,
)
from monster.replay.manifest import candles_fingerprint
from monster.replay.models import MissingCandleRange


class VenueRangeReadiness(StrEnum):
    READY = "READY"
    MISSING = "MISSING"
    GAPPED = "GAPPED"
    INVALID = "INVALID"


class VenueSymbolRangeManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    venue: ExchangeVenue
    symbol: Symbol
    source: str
    candle_count: int = Field(ge=0)
    expected_candle_count: int = Field(ge=0)
    first_open_time: datetime | None = None
    last_open_time: datetime | None = None
    missing_ranges: tuple[MissingCandleRange, ...] = ()
    readiness: VenueRangeReadiness
    source_fingerprint: str = Field(min_length=64, max_length=64)


class MultiExchangeDatasetManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    manifest_version: str = "multi-exchange-dataset-manifest-v1"
    venues: tuple[ExchangeVenue, ...]
    symbols: tuple[Symbol, ...]
    timeframe: Timeframe
    start_time: datetime
    end_time: datetime
    ranges: tuple[VenueSymbolRangeManifest, ...]
    aggregate_fingerprint: str = Field(min_length=64, max_length=64)
    manifest_fingerprint: str = Field(min_length=64, max_length=64)

    def readiness(
        self, venue: ExchangeVenue, symbol: Symbol
    ) -> VenueRangeReadiness:
        return next(
            item.readiness
            for item in self.ranges
            if item.venue is venue and item.symbol is symbol
        )


async def build_multi_exchange_manifest(
    repository: CandleRepository,
    *,
    venues: tuple[ExchangeVenue, ...],
    symbols: tuple[Symbol, ...],
    timeframe: Timeframe,
    start_time: datetime,
    end_time: datetime,
    sources: dict[ExchangeVenue, str] | None = None,
) -> MultiExchangeDatasetManifest:
    start = start_time.astimezone(UTC)
    end = end_time.astimezone(UTC)
    expected = int((end - start) // timeframe.duration)
    ranges: list[VenueSymbolRangeManifest] = []
    aggregate_items: list[dict[str, object]] = []
    venue_sources = sources or {
        ExchangeVenue.BINANCE: "binance_rest_history",
        ExchangeVenue.BYBIT: "bybit_rest_history",
    }
    for venue in venues:
        source = venue_sources[venue]
        for symbol in symbols:
            candles = await repository.get_range(
                symbol,
                timeframe,
                start_time=start,
                end_time=end,
                source=source,
            )
            missing = _missing_ranges(candles, start, end, timeframe)
            invalid = any(
                not item.is_closed
                or item.symbol is not symbol
                or item.timeframe is not timeframe
                or item.source != source
                for item in candles
            )
            readiness = (
                VenueRangeReadiness.INVALID
                if invalid
                else VenueRangeReadiness.MISSING
                if not candles
                else VenueRangeReadiness.GAPPED
                if missing or len(candles) != expected
                else VenueRangeReadiness.READY
            )
            source_fingerprint = candles_fingerprint(candles)
            item = VenueSymbolRangeManifest(
                venue=venue,
                symbol=symbol,
                source=source,
                candle_count=len(candles),
                expected_candle_count=expected,
                first_open_time=candles[0].open_time if candles else None,
                last_open_time=candles[-1].open_time if candles else None,
                missing_ranges=tuple(missing),
                readiness=readiness,
                source_fingerprint=source_fingerprint,
            )
            ranges.append(item)
            aggregate_items.append(item.model_dump(mode="json"))
    aggregate = fingerprint(aggregate_items)
    semantic = {
        "manifest_version": "multi-exchange-dataset-manifest-v1",
        "venues": venues,
        "symbols": symbols,
        "timeframe": timeframe,
        "start_time": start,
        "end_time": end,
        "ranges": ranges,
        "aggregate_fingerprint": aggregate,
    }
    return MultiExchangeDatasetManifest(
        **semantic,
        manifest_fingerprint=fingerprint(semantic),
    )


class HistoricalCrossExchangeObserver:
    """Sidecar replay: observes only candles closed at or before simulation T."""

    def __init__(
        self,
        candles: dict[ExchangeVenue, dict[Symbol, tuple[Candle, ...]]],
        *,
        config: MultiExchangeConfig | None = None,
    ) -> None:
        symbols = tuple(
            dict.fromkeys(
                symbol
                for venue_values in candles.values()
                for symbol in venue_values
            )
        )
        self.candles = candles
        self.intelligence = MultiExchangeMarketIntelligence(symbols, config)
        for venue in ExchangeVenue:
            self.intelligence.set_connected(venue, venue in candles)

    async def snapshot(self, symbol: Symbol, *, as_of: datetime) -> CrossExchangeSnapshot:
        current = as_of.astimezone(UTC)
        for venue, venue_values in self.candles.items():
            visible = [
                item
                for item in venue_values.get(symbol, ())
                if item.close_time <= current
            ]
            if visible:
                self.intelligence.ingest(
                    _historical_venue_candle(visible[-1], venue), as_of=current
                )
        return await self.intelligence.snapshot(symbol, as_of=current, persist=False)


def _historical_venue_candle(candle: Candle, venue: ExchangeVenue) -> VenueCandle:
    mapping = symbol_mapping(venue, candle.symbol)
    return VenueCandle(
        venue=venue,
        canonical_symbol=candle.symbol,
        native_symbol=mapping.native_symbol,
        timeframe=candle.timeframe,
        open_time=candle.open_time,
        close_time=candle.close_time,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        base_volume=candle.volume,
        quote_volume=candle.quote_volume,
        number_of_trades=candle.number_of_trades,
        closed=True,
        source=candle.source,
        event_time=candle.close_time,
        received_time=candle.close_time,
    )


def _missing_ranges(
    candles: list[Candle],
    start: datetime,
    end: datetime,
    timeframe: Timeframe,
) -> list[MissingCandleRange]:
    actual = {item.open_time for item in candles}
    missing: list[MissingCandleRange] = []
    range_start: datetime | None = None
    cursor = start
    while cursor < end:
        if cursor not in actual and range_start is None:
            range_start = cursor
        if cursor in actual and range_start is not None:
            missing.append(MissingCandleRange(start_time=range_start, end_time=cursor))
            range_start = None
        cursor += timeframe.duration
    if range_start is not None:
        missing.append(MissingCandleRange(start_time=range_start, end_time=end))
    return missing
