from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.common.config import get_settings
from monster.decision.configuration import decision_policy_from_settings
from monster.decision.repository import InMemoryDecisionRepository
from monster.experiment.fingerprint import deterministic_id
from monster.experiment.models import (
    DatasetRole,
    ExperimentPeriod,
    PopulationMember,
    PopulationSpec,
    ResourcePolicy,
    make_experiment_spec,
)
from monster.experiment.repository import InMemoryExperimentRepository
from monster.experiment.resource import ResourceGovernor
from monster.experiment.runner import ExperimentRunner
from monster.market.models import Candle, Symbol, Timeframe
from monster.paper.repository import InMemoryPaperRepository
from monster.replay.models import PlaybackMode, ReplayConfig
from monster.replay.session import InMemoryReplaySessionStore
from monster.replay.source import ReplayDataset
from monster.risk.configuration import risk_policy_from_settings
from monster.risk.service import InMemoryRiskRepository
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService


START = datetime(2026, 1, 1, tzinfo=UTC)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local-safe Experiment Lab benchmark (no network or database)"
    )
    parser.add_argument("--sizes", nargs="+", type=int, default=[1, 10, 50])
    parser.add_argument("--minutes", type=int, default=6)
    parser.add_argument("--max-workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--cache-max-entries", type=int, default=4096)
    return parser.parse_args()


async def benchmark(
    size: int, args: argparse.Namespace, *, shared_snapshots: bool
) -> dict[str, object]:
    if size < 1 or size > 50:
        raise SystemExit("benchmark size must be between 1 and 50")
    settings = get_settings()
    decision_policy = decision_policy_from_settings(settings)
    risk_policy = risk_policy_from_settings(settings)
    config = ReplayConfig(
        start_time=START,
        end_time=START + timedelta(minutes=args.minutes),
        symbols=(Symbol.BTC_USDT,),
        playback_mode=PlaybackMode.FAST,
        warmup_candles=61,
        starting_balance_rub=settings.paper_starting_balance_rub,
        rub_per_usdt=settings.paper_rub_per_usdt,
        seed=0,
    )
    dataset = ReplayDataset(config, {Symbol.BTC_USDT: _candles(config)})
    period = ExperimentPeriod(
        period_id="benchmark",
        start_time=config.start_time,
        end_time=config.end_time,
        evaluation_role=DatasetRole.TRAIN,
        dataset_fingerprint=dataset.fingerprint,
    )
    resource_policy = ResourcePolicy(
        max_workers=args.max_workers,
        batch_size=args.batch_size,
        max_rss_mb=2048,
        max_average_cpu_percent=100,
        disk_output_limit_mb=256,
        cache_max_entries=args.cache_max_entries,
    )
    spec = make_experiment_spec(
        name=f"local-safe-{size}",
        created_at=START,
        strategy_version=decision_policy.config.version,
        strategy_config=decision_policy.config.model_dump(mode="json"),
        risk_config=risk_policy.config.model_dump(mode="json"),
        symbols=config.symbols,
        periods=(period,),
        warmup_candles=config.warmup_candles,
        starting_capital_rub=config.starting_balance_rub,
        execution=config.execution,
        rub_per_usdt=config.rub_per_usdt,
        resource_policy=resource_policy,
        code_build_fingerprint="local-safe-benchmark-v1",
        seed=config.seed,
    )
    members = tuple(
        PopulationMember(
            monster_id=f"baseline-v1-{index + 1:03d}",
            strategy_id=spec.strategy_id,
            strategy_version=spec.strategy_version,
            strategy_config=spec.strategy_config,
            config_fingerprint=spec.strategy_config_fingerprint,
        )
        for index in range(size)
    )
    population = PopulationSpec(
        population_id=deterministic_id(
            "population", {"experiment_id": spec.experiment_id, "members": members}
        ),
        members=members,
        experiment=spec,
    )
    papers: dict[str, InMemoryPaperRepository] = {}
    decisions = InMemoryDecisionRepository()
    governor = ResourceGovernor(resource_policy)
    thresholds = ScannerThresholds(
        quiet_max=settings.scanner_quiet_max_score,
        normal_max=settings.scanner_normal_max_score,
        interesting_max=settings.scanner_interesting_max_score,
    )
    runner = ExperimentRunner(
        spec=spec,
        datasets={period.period_id: dataset},
        scanner=ScannerService(OpportunityScorer(thresholds)),
        risk_policy=risk_policy,
        experiments=InMemoryExperimentRepository(),
        decisions=decisions,
        risk_repository=InMemoryRiskRepository(),
        paper_repository_factory=lambda account_id: papers.setdefault(
            account_id, InMemoryPaperRepository(account_id=account_id)
        ),
        replay_store=InMemoryReplaySessionStore(),
        requested_open_notional_rub=settings.decision_requested_open_notional_rub,
        governor=governor,
        wall_time_provider=lambda: START,
        shared_snapshots=shared_snapshots,
    )
    started = time.perf_counter()
    result = await runner.run_population(population)
    elapsed = time.perf_counter() - started
    observation = governor.observe()
    result_bytes = len(
        json.dumps(result.model_dump(mode="json"), separators=(",", ":")).encode(
            "utf-8"
        )
    )
    audit_bytes = 0
    fill_bytes = 0
    for runs in result.member_results.values():
        for run in runs:
            if run.replay_session_id is None:
                continue
            records = await decisions.list_decisions(run.replay_session_id)
            audit_bytes += sum(
                len(
                    json.dumps(
                        record.model_dump(mode="json"), separators=(",", ":")
                    ).encode("utf-8")
                )
                for record in records
            )
            fills = await papers[run.replay_session_id].list_fills()
            fill_bytes += sum(
                len(
                    json.dumps(fill.model_dump(mode="json"), separators=(",", ":")).encode(
                        "utf-8"
                    )
                )
                for fill in fills
            )
    measured_storage_bytes = result_bytes + audit_bytes + fill_bytes
    cache = runner.snapshot_cache.stats
    return {
        "mode": "shared" if shared_snapshots else "non_shared",
        "monsters": size,
        "minutes": args.minutes,
        "elapsed_seconds": round(elapsed, 6),
        "peak_rss_mb": observation.peak_rss_mb,
        "average_cpu_percent": round(observation.average_cpu_percent, 3),
        "serialized_result_bytes": result_bytes,
        "serialized_decision_audit_bytes": audit_bytes,
        "serialized_fill_bytes": fill_bytes,
        "measured_logical_storage_bytes": measured_storage_bytes,
        "decisions_processed": sum(
            run.metrics.decisions.total
            for runs in result.member_results.values()
            for run in runs
            if run.metrics is not None
        ),
        "feature_calculations": cache.feature_calculations,
        "scanner_calculations": cache.scanner_calculations,
        "cache_hits": cache.hits,
        "cache_misses": cache.misses,
        "cache_evictions": cache.evictions,
        "cache_hit_ratio": round(cache.hit_ratio, 6),
        "cache_peak_entries": cache.peak_entries,
        "cache_estimated_memory_bytes": cache.estimated_memory_bytes,
        "database_bytes": None,
        "database_measurement_note": (
            "in-memory benchmark; measured logical storage is compact JSON payload size, "
            "not physical PostgreSQL heap/index size"
        ),
        "max_workers": resource_policy.max_workers,
        "batch_size": resource_policy.batch_size,
        "temperature_monitoring_unavailable": True,
        "result_fingerprint": result.result_fingerprint,
    }


def _candles(config: ReplayConfig) -> list[Candle]:
    count = config.warmup_candles + int(
        (config.end_time - config.start_time) / config.timeframe.duration
    )
    values = []
    for index in range(count):
        open_time = config.warmup_start + timedelta(minutes=index)
        close_time = open_time + timedelta(minutes=1) - timedelta(milliseconds=1)
        price = Decimal("100") + Decimal(index) / Decimal("10")
        values.append(
            Candle(
                symbol=Symbol.BTC_USDT,
                timeframe=Timeframe.ONE_MINUTE,
                open_time=open_time,
                close_time=close_time,
                open=price,
                high=price + Decimal("0.2"),
                low=price - Decimal("0.2"),
                close=price + Decimal("0.1"),
                volume=Decimal(100 + index),
                quote_volume=price * Decimal(100 + index),
                number_of_trades=100 + index,
                is_closed=True,
                source=config.source,
                event_time=close_time,
                received_at=close_time,
            )
        )
    return values


async def main() -> None:
    args = parse_args()
    results = []
    for size in args.sizes:
        non_shared = await benchmark(size, args, shared_snapshots=False)
        shared = await benchmark(size, args, shared_snapshots=True)
        results.extend((non_shared, shared))
        if non_shared["result_fingerprint"] != shared["result_fingerprint"]:
            raise RuntimeError("shared cache changed semantic result fingerprint")
    print(
        json.dumps(
            {
                "benchmark_safety": {
                    "max_members": 50,
                    "resource_policy_enforced": True,
                    "gpu_enabled": False,
                },
                "benchmarks": results,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
