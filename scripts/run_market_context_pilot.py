"""Run one bounded Phase 9.3 data/context pilot without touching production."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.market.models import Symbol, Timeframe
from monster.market_context.aggregation import aggregate_timeframe, coverage_for
from monster.market_context.models import (
    ContextConfig, ContextPilotReport, ContextTimeframe, ProvenanceMode,
)
from monster.market_context.repository import FileMarketContextRepository
from monster.market_context.service import (
    market_context_snapshot, multi_timeframe_snapshot, timeframe_context,
)
from monster.market_context.stablecoins import PublicStablecoinProvider, stablecoin_snapshot
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.models import MarketProvenanceRangeRow


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-bounded-context-pilot", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/phase9_3"))
    return parser.parse_args()


async def main():
    options = parse_args()
    if not options.confirm_bounded_context_pilot:
        raise SystemExit("Pilot is never implicit; pass --confirm-bounded-context-pilot")
    repository = FileMarketContextRepository(options.output_dir)
    if repository.manifest_path.exists() or repository.report_path.exists():
        raise SystemExit("Phase 9.3 pilot artifact exists; refusing rerun/overwrite")
    config = ContextConfig()
    started = datetime.now(UTC)
    manifest = {
        "phase": "9.3", "mode": "RESEARCH_SHADOW_ONLY",
        "created_at": started.isoformat(), "symbols": [item.value for item in Symbol],
        "timeframes": [item.value for item in ContextTimeframe],
        "source_candles": "EXISTING_POSTGRESQL_BINANCE_1M_READ_ONLY",
        "stablecoin_endpoints": [
            "GET api.exchange.coinbase.com/products/USDT-USD/ticker",
            "GET api.kraken.com/0/public/Ticker?pair=USDCUSD",
            "GET data-api.binance.vision/api/v3/ticker/price?symbol=USDCUSDT",
        ],
        "pilot_hours": config.pilot_hours, "workers": config.max_workers,
        "gpu": False, "database_writes": 0, "public_unsigned_get_only": True,
        "config": config.model_dump(mode="json"),
        "config_fingerprint": config.config_fingerprint,
    }
    manifest["manifest_fingerprint"] = fingerprint(manifest)
    repository.write_manifest_new(manifest)
    governor = ResourceGovernor(ResourcePolicy(
        max_workers=1, batch_size=1, max_rss_mb=512, rss_soft_limit_mb=384,
        max_average_cpu_percent=80, cpu_soft_limit_percent=70,
        disk_output_limit_mb=32, cold_archive_limit_mb=16,
        minimum_free_disk_reserve_mb=10240, gpu_enabled=False,
    ))
    perf = time.perf_counter()
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    candles_repo = SQLAlchemyCandleRepository(sessions)
    try:
        last = [
            await candles_repo.get_last_closed(symbol, Timeframe.ONE_MINUTE, source="binance")
            for symbol in Symbol
        ]
        available_last = [item for item in last if item is not None]
        if not available_last:
            raise RuntimeError("no existing closed Binance 1m candles")
        # The pilot start is a single sealed knowledge boundary. Each symbol may
        # use only rows closed and observed by this instant; lagging symbols stay
        # partial instead of moving the boundary or borrowing future evidence.
        as_of = started
        period_start = as_of - timedelta(hours=config.pilot_hours)
        source_candles = await candles_repo.get_multi_range(
            tuple(Symbol), Timeframe.ONE_MINUTE,
            start_time=period_start, end_time=as_of, source="binance",
        )
        async with sessions() as session:
            ranges = (await session.scalars(
                select(MarketProvenanceRangeRow).where(
                    MarketProvenanceRangeRow.venue == "BINANCE",
                    MarketProvenanceRangeRow.timeframe == "1m",
                    MarketProvenanceRangeRow.event_start < as_of,
                    MarketProvenanceRangeRow.event_end > period_start,
                )
            )).all()
    finally:
        await engine.dispose()

    def provenance_for(candle):
        for row in ranges:
            start = row.event_start.replace(tzinfo=UTC) if row.event_start.tzinfo is None else row.event_start.astimezone(UTC)
            end = row.event_end.replace(tzinfo=UTC) if row.event_end.tzinfo is None else row.event_end.astimezone(UTC)
            if row.symbol == candle.symbol.value and start <= candle.open_time < end:
                return ProvenanceMode(row.ingestion_mode)
        # SQL candles do not carry a per-row ingestion mode. A close observed
        # promptly is live evidence; anything else remains conservative.
        lag = (candle.received_at - candle.close_time).total_seconds()
        return ProvenanceMode.LIVE_OBSERVED if -2 <= lag <= 300 else ProvenanceMode.RECONSTRUCTED

    all_aggregates = []
    coverage = []
    multi = {}
    for symbol in Symbol:
        symbol_candles = [item for item in source_candles if item.symbol is symbol]
        contexts = {}
        for timeframe in ContextTimeframe:
            values = aggregate_timeframe(
                symbol_candles, symbol=symbol, timeframe=timeframe,
                as_of=as_of, provenance_resolver=provenance_for,
            )
            all_aggregates.extend(values)
            coverage.append(coverage_for(
                values, symbol=symbol, timeframe=timeframe,
                period_start=period_start, period_end=as_of,
            ))
            contexts[timeframe] = timeframe_context(
                values, symbol=symbol, timeframe=timeframe,
                as_of=as_of, config=config,
            )
        multi[symbol] = multi_timeframe_snapshot(contexts, symbol=symbol, as_of=as_of)
    stable_collection = await PublicStablecoinProvider().collect()
    stable = stablecoin_snapshot(stable_collection.observations, as_of=datetime.now(UTC), config=config)
    # Stablecoin observations are later than the candle boundary, so the unified
    # context as_of is the latest observation time and candle selection stays sealed.
    context_as_of = max((item.observed_at for item in stable_collection.observations), default=as_of)
    snapshot = market_context_snapshot(multi, stable, as_of=context_as_of, config=config)
    resource = governor.ensure_within_limits().model_dump(mode="json")
    resource["runtime_seconds"] = time.perf_counter() - perf
    # Do not duplicate 1m source rows in the artifact. They remain in PostgreSQL.
    materialized = tuple(item for item in all_aggregates if item.timeframe is not ContextTimeframe.ONE_MINUTE)
    values = dict(
        phase="9.3", mode="RESEARCH_SHADOW_ONLY", started_at=started,
        completed_at=datetime.now(UTC), rows_processed=len(source_candles),
        aggregate_candles=materialized, snapshot=snapshot, coverage=tuple(coverage),
        stablecoin_observations=stable_collection.observations,
        provider_errors=stable_collection.errors, resource=resource,
        config=config, config_fingerprint=config.config_fingerprint,
    )
    report = ContextPilotReport(**values, report_fingerprint=fingerprint(values))
    repository.write_report_new(report)
    print(json.dumps({
        "output": str(repository.report_path), "rows_processed": report.rows_processed,
        "aggregates_materialized": len(report.aggregate_candles),
        "complete": sum(item.status.value == "COMPLETE" for item in report.aggregate_candles),
        "partial": sum(item.status.value == "PARTIAL" for item in report.aggregate_candles),
        "health": report.snapshot.health.state.value,
        "stablecoin_sources": report.snapshot.health.stablecoin_sources_available,
        "provider_errors": list(report.provider_errors),
        "runtime_seconds": resource["runtime_seconds"],
        "report_fingerprint": report.report_fingerprint,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
