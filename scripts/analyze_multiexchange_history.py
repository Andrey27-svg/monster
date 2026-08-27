from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from decimal import Decimal
from math import ceil
from statistics import median

from sqlalchemy import text

from monster.common.config import get_settings
from monster.experiment.resource import _rss_mb
from monster.market.history import HistoricalCrossExchangeObserver, VenueRangeReadiness, build_multi_exchange_manifest
from monster.market.models import Symbol, Timeframe
from monster.market.venue import ExchangeVenue
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def percentile(values: list[Decimal], p: float) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, ceil(len(ordered) * p) - 1)]


async def run(start: datetime, end: datetime) -> dict[str, object]:
    started = time.perf_counter()
    peak_rss = _rss_mb()
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    repository = SQLAlchemyCandleRepository(create_session_factory(engine))
    venues = tuple(ExchangeVenue)
    try:
        manifest = await build_multi_exchange_manifest(
            repository,
            venues=venues,
            symbols=settings.market_symbols,
            timeframe=Timeframe.ONE_MINUTE,
            start_time=start,
            end_time=end,
        )
        ready = all(item.readiness is VenueRangeReadiness.READY for item in manifest.ranges)
        result: dict[str, object] = {
            "manifest": manifest.model_dump(mode="json"),
            "all_ranges_ready": ready,
        }
        if not ready:
            return result
        candles = {
            venue: {
                symbol: tuple(
                    await repository.get_range(
                        symbol,
                        Timeframe.ONE_MINUTE,
                        start_time=start,
                        end_time=end,
                        source=(
                            "binance_rest_history"
                            if venue is ExchangeVenue.BINANCE
                            else "bybit_rest_history"
                        ),
                    )
                )
                for symbol in settings.market_symbols
            }
            for venue in venues
        }
        observer = HistoricalCrossExchangeObserver(candles)
        divergences: dict[Symbol, list[Decimal]] = {symbol: [] for symbol in settings.market_symbols}
        volume_ratios: dict[Symbol, list[Decimal]] = {symbol: [] for symbol in settings.market_symbols}
        reference_violations = 0
        samples = 0
        cursor = start + Timeframe.ONE_MINUTE.duration
        while cursor <= end:
            for symbol in settings.market_symbols:
                snapshot = await observer.snapshot(symbol, as_of=cursor)
                samples += 1
                if snapshot.price_divergence_bps is not None:
                    divergences[symbol].append(snapshot.price_divergence_bps)
                if snapshot.relative_quote_volume is not None:
                    volume_ratios[symbol].append(snapshot.relative_quote_volume)
                reference_violations += int(
                    snapshot.reference_method != "primary_venue_binance_no_averaging"
                )
            cursor += Timeframe.ONE_MINUTE.duration
            current_rss = _rss_mb()
            if current_rss is not None:
                peak_rss = max(peak_rss or current_rss, current_rss)
        result["samples"] = samples
        result["reference_method_violations"] = reference_violations
        all_divergences = [
            value for values in divergences.values() for value in values
        ]
        result["aggregate_divergence"] = {
            "samples": len(all_divergences),
            "mean_bps": sum(all_divergences, Decimal(0)) / len(all_divergences),
            "median_bps": Decimal(str(median(all_divergences))),
            "p95_bps": percentile(all_divergences, 0.95),
            "p99_bps": percentile(all_divergences, 0.99),
            "max_bps": max(all_divergences),
            "minor_or_more": sum(value >= 5 for value in all_divergences),
            "significant_or_more": sum(value >= 20 for value in all_divergences),
        }
        result["symbols"] = {
            symbol.value: {
                "samples": len(divergences[symbol]),
                "mean_divergence_bps": (
                    sum(divergences[symbol], Decimal(0)) / len(divergences[symbol])
                ),
                "median_divergence_bps": Decimal(str(median(divergences[symbol]))),
                "p95_divergence_bps": percentile(divergences[symbol], 0.95),
                "p99_divergence_bps": percentile(divergences[symbol], 0.99),
                "max_divergence_bps": max(divergences[symbol]),
                "minor_or_more": sum(value >= 5 for value in divergences[symbol]),
                "significant_or_more": sum(value >= 20 for value in divergences[symbol]),
                "mean_binance_to_bybit_quote_volume": (
                    sum(volume_ratios[symbol], Decimal(0)) / len(volume_ratios[symbol])
                    if volume_ratios[symbol]
                    else None
                ),
            }
            for symbol in settings.market_symbols
        }
        async with engine.connect() as connection:
            storage = (
                await connection.execute(
                    text(
                        "SELECT pg_total_relation_size('ohlcv_candles'), "
                        "pg_total_relation_size('cross_exchange_observations'), "
                        "(SELECT count(*) FROM ohlcv_candles WHERE source='binance_rest_history'), "
                        "(SELECT count(*) FROM ohlcv_candles WHERE source='bybit_rest_history'), "
                        "(SELECT count(*) FROM cross_exchange_observations)"
                    )
                )
            ).one()
        result["resources"] = {
            "runtime_seconds": time.perf_counter() - started,
            "peak_rss_mb": peak_rss,
            "ohlcv_total_relation_bytes": storage[0],
            "cross_exchange_total_relation_bytes": storage[1],
            "binance_history_rows_total": storage[2],
            "bybit_history_rows_total": storage[3],
            "cross_exchange_observation_rows": storage[4],
            "historical_analysis_db_growth_bytes": 0,
        }
        return result
    finally:
        await engine.dispose()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bounded historical cross-exchange shadow analysis")
    parser.add_argument("--start", required=True, type=timestamp)
    parser.add_argument("--end", required=True, type=timestamp)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    print(json.dumps(asyncio.run(run(args.start, args.end)), ensure_ascii=False, indent=2, default=str))
