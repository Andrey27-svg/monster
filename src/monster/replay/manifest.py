from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime

from monster.market.models import Candle, Symbol
from monster.replay.models import (
    DatasetChunkManifest,
    DatasetManifest,
    ReplayConfig,
    SymbolRangeManifest,
)


def candle_fingerprint_bytes(candle: Candle) -> bytes:
    """The stable legacy replay representation; do not change without a version bump."""
    return "|".join(
        (
            candle.symbol.value,
            candle.timeframe.value,
            candle.open_time.isoformat(),
            candle.close_time.isoformat(),
            str(candle.open),
            str(candle.high),
            str(candle.low),
            str(candle.close),
            str(candle.volume),
            str(candle.quote_volume),
        )
    ).encode("utf-8")


def candles_fingerprint(candles: Sequence[Candle]) -> str:
    digest = hashlib.sha256()
    for candle in candles:
        digest.update(candle_fingerprint_bytes(candle))
    return digest.hexdigest()


def dataset_fingerprint(
    symbols: Sequence[Symbol], candles_by_symbol: dict[Symbol, Sequence[Candle]]
) -> str:
    digest = hashlib.sha256()
    for symbol in symbols:
        for candle in candles_by_symbol.get(symbol, ()):
            digest.update(candle_fingerprint_bytes(candle))
    return digest.hexdigest()


def manifest_identity_fingerprint(
    *,
    config: ReplayConfig,
    symbols: Sequence[SymbolRangeManifest],
    aggregate_fingerprint: str,
) -> str:
    digest = hashlib.sha256()
    digest.update(b"dataset-manifest-v1\n")
    for value in (
        config.timeframe.value,
        config.source,
        config.warmup_start.isoformat(),
        config.start_time.isoformat(),
        config.end_time.isoformat(),
        aggregate_fingerprint,
    ):
        digest.update(value.encode("utf-8"))
        digest.update(b"\n")
    for item in symbols:
        digest.update(
            "|".join(
                (
                    item.symbol.value,
                    str(item.candle_count),
                    str(item.expected_candle_count),
                    item.first_open_time.isoformat() if item.first_open_time else "",
                    item.last_open_time.isoformat() if item.last_open_time else "",
                    str(item.gaps),
                    str(item.duplicate_candles),
                    str(item.ready),
                )
            ).encode("utf-8")
        )
        digest.update(b"\n")
        for missing in item.missing_ranges:
            digest.update(
                f"missing|{missing.start_time.isoformat()}|{missing.end_time.isoformat()}\n".encode(
                    "utf-8"
                )
            )
        for chunk in item.chunks:
            digest.update(
                "|".join(
                    (
                        chunk.start_time.isoformat(),
                        chunk.end_time.isoformat(),
                        str(chunk.candle_count),
                        chunk.fingerprint,
                    )
                ).encode("utf-8")
            )
            digest.update(b"\n")
    return digest.hexdigest()


def make_manifest(
    *,
    config: ReplayConfig,
    symbols: Sequence[SymbolRangeManifest],
    aggregate_fingerprint: str,
) -> DatasetManifest:
    symbol_items = tuple(symbols)
    return DatasetManifest(
        timeframe=config.timeframe,
        source=config.source,
        warmup_start=config.warmup_start,
        start_time=config.start_time,
        end_time=config.end_time,
        canonical_symbols=config.symbols,
        symbols=symbol_items,
        candle_count=sum(item.candle_count for item in symbol_items),
        aggregate_fingerprint=aggregate_fingerprint,
        manifest_fingerprint=manifest_identity_fingerprint(
            config=config,
            symbols=symbol_items,
            aggregate_fingerprint=aggregate_fingerprint,
        ),
    )


def chunk_manifest(
    symbol: Symbol,
    start_time: datetime,
    end_time: datetime,
    candles: Sequence[Candle],
) -> DatasetChunkManifest:
    return DatasetChunkManifest(
        symbol=symbol,
        start_time=start_time,
        end_time=end_time,
        candle_count=len(candles),
        fingerprint=candles_fingerprint(candles),
    )
