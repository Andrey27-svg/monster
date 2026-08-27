from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text

from monster.common.config import get_settings
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.common.fingerprint import fingerprint
from monster.market.history import build_multi_exchange_manifest
from monster.market.models import Symbol, Timeframe
from monster.market.multiexchange import calculate_cross_exchange_snapshot
from monster.market.venue import (
    ExchangeVenue,
    MultiExchangeConfig,
    VenueHealthState,
    VenueObservation,
)
from monster.regime.config import RegimeConfig
from monster.regime.replay import RegimeReplayRunner
from monster.replay.models import PlaybackMode, ReplayConfig
from monster.replay.streaming import StreamingSQLHistoricalMarketDataSource
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("timestamps must include a timezone")
    return parsed.astimezone(UTC)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Bounded market-only regime/shock analysis")
    value.add_argument("--start", type=parse_time, required=True)
    value.add_argument("--end", type=parse_time, required=True)
    value.add_argument("--with-cross-exchange", action="store_true")
    value.add_argument("--experiment-id")
    value.add_argument("--output", type=Path)
    return value


async def load_trades(engine, experiment_id: str) -> list[dict[str, Any]]:
    query = text(
        """
        SELECT p.position_id, p.symbol, p.opened_at, p.closed_at,
               p.realized_pnl, p.fees_paid, r.replay_session_id
        FROM experiment_runs r
        JOIN paper_positions p ON p.account_id = r.replay_session_id
        WHERE r.experiment_id = :experiment_id AND p.status = 'closed'
        ORDER BY p.opened_at, p.position_id
        """
    )
    async with engine.connect() as connection:
        rows = (await connection.execute(query, {"experiment_id": experiment_id})).mappings().all()
    return [dict(row) for row in rows]


async def baseline_identity(engine, experiment_id: str) -> dict[str, Any]:
    query = text(
        """
        SELECT e.status, e.strategy_version, e.result_fingerprint,
               e.aggregate_payload, r.result_fingerprint AS run_result_fingerprint,
               r.replay_session_id, a.starting_balance, a.cash_balance,
               a.realized_pnl, a.total_fees
        FROM experiments e
        JOIN experiment_runs r ON r.experiment_id = e.experiment_id
        JOIN paper_accounts a ON a.account_id = r.replay_session_id
        WHERE e.experiment_id = :experiment_id
        ORDER BY r.created_at
        LIMIT 1
        """
    )
    async with engine.connect() as connection:
        row = (await connection.execute(query, {"experiment_id": experiment_id})).mappings().one()
    return dict(row)


def overlay(trades: list[dict[str, Any]], captures) -> dict[str, Any]:
    by_regime: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_shock: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    missing = []
    for trade in trades:
        observation = captures.get(trade["opened_at"])
        if observation is None:
            missing.append(trade["position_id"])
            continue
        by_regime[observation.regime.regime.value].append(trade)
        by_shock[observation.shock.state.value].append(trade)
    return {
        "label": "RETROSPECTIVE_DESCRIPTIVE_ONLY_NOT_CAUSAL",
        "by_regime": {key: trade_metrics(values) for key, values in sorted(by_regime.items())},
        "by_shock_state": {key: trade_metrics(values) for key, values in sorted(by_shock.items())},
        "missing_capture_position_ids": missing,
    }


def trade_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    zero = Decimal("0")
    gross = sum((item["realized_pnl"] for item in trades), zero)
    fees = sum((item["fees_paid"] for item in trades), zero)
    net = gross - fees
    count = len(trades)
    return {
        "trades": count,
        "wins": sum(item["realized_pnl"] > 0 for item in trades),
        "losses": sum(item["realized_pnl"] < 0 for item in trades),
        "gross_pnl_rub": gross,
        "fees_rub": fees,
        "net_pnl_rub": net,
        "gross_expectancy_rub": gross / count if count else None,
        "net_expectancy_after_fees_rub": net / count if count else None,
    }


async def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    config = RegimeConfig()
    policy = ResourcePolicy(
        max_workers=1,
        batch_size=settings.experiment_batch_size,
        max_rss_mb=settings.experiment_max_rss_mb,
        rss_soft_limit_mb=settings.experiment_rss_soft_limit_mb,
        max_average_cpu_percent=settings.experiment_max_average_cpu_percent,
        cpu_soft_limit_percent=settings.experiment_cpu_soft_limit_percent,
        disk_output_limit_mb=settings.experiment_disk_output_limit_mb,
        cold_archive_limit_mb=settings.experiment_cold_archive_limit_mb,
        minimum_free_disk_reserve_mb=settings.experiment_minimum_free_disk_reserve_mb,
        gpu_enabled=False,
    )
    governor = ResourceGovernor(policy)
    governor.ensure_estimated_memory(
        len(settings.market_symbols) * (config.required_candles + 480) * 2048
    )
    preflight = governor.ensure_within_limits()
    engine = create_database_engine(settings.database_url)
    sessions = create_session_factory(engine)
    repository = SQLAlchemyCandleRepository(sessions)
    replay_config = ReplayConfig(
        start_time=args.start,
        end_time=args.end,
        symbols=settings.market_symbols,
        timeframe=Timeframe.ONE_MINUTE,
        playback_mode=PlaybackMode.FAST,
        warmup_candles=max(settings.replay_warmup_candles, config.required_candles),
        source="binance_rest_history",
    )
    dataset = await StreamingSQLHistoricalMarketDataSource(
        repository,
        strict=True,
        chunk_minutes=240,
        max_cached_chunks=4,
    ).load(replay_config)
    cross_provider = None
    cross_manifest = None
    if args.with_cross_exchange:
        bybit = {}
        for symbol in settings.market_symbols:
            values = await repository.get_range(
                symbol,
                Timeframe.ONE_MINUTE,
                start_time=args.start,
                end_time=args.end,
                source="bybit_rest_history",
            )
            bybit[symbol] = {item.open_time: item for item in values}
        cross_config = MultiExchangeConfig()

        async def historical_cross(as_of: datetime, current_candles):
            if not any(
                current_candles[symbol]
                and current_candles[symbol][-1].open_time in bybit[symbol]
                for symbol in settings.market_symbols
            ):
                return {}
            snapshots = {}
            for symbol in settings.market_symbols:
                binance = current_candles[symbol][-1] if current_candles[symbol] else None
                other = bybit[symbol].get(binance.open_time) if binance is not None else None
                observations = {
                    ExchangeVenue.BINANCE: _candle_observation(
                        ExchangeVenue.BINANCE, binance, as_of
                    ),
                    ExchangeVenue.BYBIT: _candle_observation(
                        ExchangeVenue.BYBIT, other, as_of
                    ),
                }
                snapshots[symbol] = calculate_cross_exchange_snapshot(
                    symbol=symbol,
                    as_of=as_of,
                    observations=observations,
                    config=cross_config,
                )
            return snapshots

        cross_provider = historical_cross
        if args.end - args.start <= Timeframe.ONE_MINUTE.duration * 1440:
            cross_manifest = await build_multi_exchange_manifest(
                repository,
                venues=tuple(ExchangeVenue),
                symbols=settings.market_symbols,
                timeframe=Timeframe.ONE_MINUTE,
                start_time=args.start,
                end_time=args.end,
            )
    trades = await load_trades(engine, args.experiment_id) if args.experiment_id else []
    capture_times = {item["opened_at"] for item in trades}
    started = time.perf_counter()
    report = await RegimeReplayRunner(config).run(
        dataset,
        cross_provider=cross_provider,
        capture_times=capture_times,
        persist=False,
        resource_governor=governor,
    )
    final_resource = governor.ensure_within_limits()
    result = {
        "phase": "7.0",
        "mode": "MARKET_ONLY_SHADOW",
        "new_trading_replay": False,
        "start": args.start,
        "end": args.end,
        "runtime_seconds": time.perf_counter() - started,
        "preflight": preflight.model_dump(mode="json"),
        "resource": final_resource.model_dump(mode="json"),
        "report": report.model_dump(mode="json", exclude={"captures"}),
        "cross_exchange_manifest": (
            cross_manifest.model_dump(mode="json") if cross_manifest else None
        ),
    }
    if args.experiment_id:
        result["financial_baseline"] = await baseline_identity(engine, args.experiment_id)
        result["retrospective_overlay"] = overlay(trades, report.captures)
        result["financial_equivalence"] = {
            "status": "UNCHANGED_PERSISTED_BASELINE",
            "reason": "shadow runner has no Decision/Risk/Paper dependency",
            "trade_count": len(trades),
        }
    serialized = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    await engine.dispose()


def _candle_observation(venue, candle, as_of):
    if candle is None:
        return VenueObservation(
            venue=venue,
            available=False,
            health=VenueHealthState.UNAVAILABLE,
        )
    identity = fingerprint(
        {
            "venue": venue,
            "symbol": candle.symbol,
            "open_time": candle.open_time,
            "close": candle.close,
            "quote_volume": candle.quote_volume,
            "source": candle.source,
        }
    )
    return VenueObservation(
        venue=venue,
        available=True,
        price=candle.close,
        base_volume=candle.volume,
        quote_volume=candle.quote_volume,
        event_time=candle.close_time,
        freshness_seconds=max(Decimal("0"), Decimal(str((as_of - candle.close_time).total_seconds()))),
        health=VenueHealthState.HEALTHY,
        source_identity=identity,
    )


if __name__ == "__main__":
    asyncio.run(main())
