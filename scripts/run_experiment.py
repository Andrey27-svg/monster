from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from monster.common.config import get_settings
from monster.common.logging import configure_logging
from monster.decision.configuration import decision_policy_from_settings
from monster.experiment.configuration import resource_policy_from_settings
from monster.experiment.fingerprint import deterministic_id, fingerprint
from monster.experiment.models import (
    DatasetRole,
    ExperimentPeriod,
    PopulationMember,
    PopulationSpec,
    ResourcePolicy,
    make_experiment_spec,
)
from monster.experiment.resource import ResourceGovernor, ResourceLimitExceeded
from monster.experiment.runner import ExperimentPaused, ExperimentRunner
from monster.market.binance import BinanceMarketDataProvider
from monster.market.models import Symbol
from monster.replay.models import (
    ExecutionAssumptions,
    HistoricalReplayMode,
    PlaybackMode,
    ReplayConfig,
)
from monster.replay.source import (
    DatasetIntegrityError,
    HistoricalCandleImporter,
    RepositoryHistoricalMarketDataSource,
)
from monster.replay.streaming import StreamingSQLHistoricalMarketDataSource
from monster.risk.configuration import risk_policy_from_settings
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.experiment import SQLAlchemyExperimentRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.replay import SQLAlchemyReplaySessionStore
from monster.storage.risk import SQLAlchemyRiskRepository


# Measured Phase 6.6 Pydantic Candle working-set cost is roughly 10 KiB/candle
# on CPython/Windows. Use a conservative 12 KiB preflight estimate so an unsafe
# multi-symbol dataset is rejected before SQL rows are materialized in RAM.
ESTIMATED_REPLAY_CANDLE_BYTES = 12 * 1024
DEFAULT_SHARED_CHUNK_CACHE_ENTRIES = 4


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _symbol(value: str) -> Symbol:
    return Symbol(value.upper())


def _period(value: str) -> tuple[str, DatasetRole, datetime, datetime]:
    try:
        name, role, start, end = value.split(",", 3)
        return name, DatasetRole(role.upper()), _timestamp(start), _timestamp(end)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(
            "period must be NAME,ROLE,START,END"
        ) from exc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministic, resource-governed Experiment & Population Lab"
    )
    parser.add_argument("--name", default="baseline-v1 experiment")
    parser.add_argument("--symbols", nargs="+", type=_symbol)
    parser.add_argument(
        "--period",
        action="append",
        type=_period,
        help="Repeatable NAME,ROLE,START,END; periods must not overlap",
    )
    parser.add_argument("--resume", metavar="EXPERIMENT_ID")
    parser.add_argument("--allow-holdout-final", action="store_true")
    parser.add_argument("--backfill-missing", action="store_true")
    parser.add_argument("--request-delay", type=float, default=0.1)
    parser.add_argument(
        "--historical-source",
        type=HistoricalReplayMode,
        choices=tuple(HistoricalReplayMode),
        default=HistoricalReplayMode.STREAMING_SQL,
    )
    parser.add_argument("--prefetch-minutes", type=int, default=240)
    population = parser.add_mutually_exclusive_group()
    population.add_argument("--population-size", type=int, default=1)
    population.add_argument(
        "--member-config",
        action="append",
        type=Path,
        help="JSON with monster_id and immutable strategy_config",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-workers", type=int)
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--max-rss-mb", type=int)
    parser.add_argument("--rss-soft-limit-mb", type=int)
    parser.add_argument("--max-average-cpu-percent", type=float)
    parser.add_argument("--cpu-soft-limit-percent", type=float)
    parser.add_argument("--disk-output-limit-mb", type=int)
    parser.add_argument("--cold-archive-limit-mb", type=int)
    parser.add_argument("--minimum-free-disk-reserve-mb", type=int)
    parser.add_argument("--audit-write-buffer-rows", type=int)
    parser.add_argument("--cache-max-entries", type=int)
    parser.add_argument("--checkpoint-interval-steps", type=int)
    parser.add_argument("--progress-interval-steps", type=int)
    parser.add_argument(
        "--pause-after-steps",
        type=int,
        help="Diagnostic graceful pause at a simulation boundary; resume omits it",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Print compact metrics/resource output after completion",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(engine)
        experiments = SQLAlchemyExperimentRepository(sessions)
        candle_repository = SQLAlchemyCandleRepository(sessions)
        source = (
            StreamingSQLHistoricalMarketDataSource(
                candle_repository, chunk_minutes=args.prefetch_minutes
            )
            if args.historical_source is HistoricalReplayMode.STREAMING_SQL
            else RepositoryHistoricalMarketDataSource(candle_repository)
        )
        datasets = None
        if args.resume:
            record = await experiments.get(args.resume)
            if record is None:
                raise SystemExit("Experiment not found")
            spec = record.spec
            members = tuple(await experiments.list_members(spec.experiment_id))
            if not members:
                raise SystemExit("Persisted experiment has no population members")
        else:
            if not args.symbols or not args.period:
                raise SystemExit("--symbols and at least one --period are required")
            if args.population_size < 1 or args.population_size > 50:
                raise SystemExit("--population-size must be between 1 and 50")
            if any(
                role is DatasetRole.HOLDOUT for _, role, _, _ in args.period
            ) and not args.allow_holdout_final:
                raise SystemExit(
                    "HOLDOUT is a final exam; pass --allow-holdout-final explicitly"
                )
            resource_policy = _resource_policy(args, settings)
            provisional = [
                (
                    name,
                    role,
                    ReplayConfig(
                        start_time=start,
                        end_time=end,
                        symbols=tuple(args.symbols),
                        playback_mode=PlaybackMode.FAST,
                        warmup_candles=settings.replay_warmup_candles,
                        starting_balance_rub=settings.paper_starting_balance_rub,
                        rub_per_usdt=settings.paper_rub_per_usdt,
                        seed=args.seed,
                        execution=_execution(settings),
                    ),
                )
                for name, role, start, end in args.period
            ]
            _ensure_dataset_memory_estimate(
                [config for _name, _role, config in provisional],
                resource_policy,
                source_mode=args.historical_source,
                prefetch_minutes=args.prefetch_minutes,
            )
            datasets = await _load_datasets(
                provisional,
                source=source,
                candle_repository=candle_repository,
                settings=settings,
                backfill_missing=args.backfill_missing,
                request_delay=args.request_delay,
            )
            periods = tuple(
                ExperimentPeriod(
                    period_id=name,
                    start_time=config.start_time,
                    end_time=config.end_time,
                    evaluation_role=role,
                    dataset_fingerprint=datasets[name].fingerprint,
                )
                for name, role, config in provisional
            )
            decision_policy = decision_policy_from_settings(settings)
            risk_policy = risk_policy_from_settings(settings)
            spec = make_experiment_spec(
                name=args.name,
                created_at=datetime.now(UTC),
                strategy_version=decision_policy.config.version,
                strategy_config=decision_policy.config.model_dump(mode="json"),
                risk_config=risk_policy.config.model_dump(mode="json"),
                symbols=tuple(args.symbols),
                periods=periods,
                starting_capital_rub=settings.paper_starting_balance_rub,
                execution=_execution(settings),
                rub_per_usdt=settings.paper_rub_per_usdt,
                resource_policy=resource_policy,
                warmup_candles=settings.replay_warmup_candles,
                code_build_fingerprint=settings.experiment_code_build_fingerprint,
                seed=args.seed,
            )
            members = _members(args, spec)

        if datasets is None:
            provisional = [
                (
                    period.period_id,
                    period.evaluation_role,
                    ReplayConfig(
                        start_time=period.start_time,
                        end_time=period.end_time,
                        symbols=spec.symbols,
                        playback_mode=PlaybackMode.FAST,
                        warmup_candles=spec.warmup_candles,
                        starting_balance_rub=spec.starting_capital_rub,
                        rub_per_usdt=spec.rub_per_usdt,
                        seed=spec.seed,
                        execution=spec.execution,
                    ),
                )
                for period in spec.periods
            ]
            _ensure_dataset_memory_estimate(
                [config for _name, _role, config in provisional],
                spec.resource_policy,
                source_mode=args.historical_source,
                prefetch_minutes=args.prefetch_minutes,
            )
            datasets = await _load_datasets(
                provisional,
                source=source,
                candle_repository=candle_repository,
                settings=settings,
                backfill_missing=args.backfill_missing,
                request_delay=args.request_delay,
            )
        for period in spec.periods:
            if datasets[period.period_id].fingerprint != period.dataset_fingerprint:
                raise SystemExit("Persisted dataset fingerprint no longer matches")
        population = PopulationSpec(
            population_id=deterministic_id(
                "population",
                {"experiment_id": spec.experiment_id, "members": members},
            ),
            members=members,
            experiment=spec,
        )
        thresholds = ScannerThresholds(
            quiet_max=settings.scanner_quiet_max_score,
            normal_max=settings.scanner_normal_max_score,
            interesting_max=settings.scanner_interesting_max_score,
        )
        runner_ref = None

        async def pause_hook(step):
            if (
                args.pause_after_steps is not None
                and step.step_number >= args.pause_after_steps
            ):
                assert runner_ref is not None
                runner_ref.governor.request_pause()

        runner = ExperimentRunner(
            spec=spec,
            datasets=datasets,
            scanner=ScannerService(OpportunityScorer(thresholds)),
            risk_policy=risk_policy_from_settings(settings),
            experiments=experiments,
            decisions=SQLAlchemyDecisionRepository(sessions),
            risk_repository=SQLAlchemyRiskRepository(sessions),
            paper_repository_factory=lambda account_id: SQLAlchemyPaperRepository(
                sessions, account_id=account_id
            ),
            replay_store=SQLAlchemyReplaySessionStore(sessions),
            requested_open_notional_rub=settings.decision_requested_open_notional_rub,
            governor=ResourceGovernor(spec.resource_policy),
            run_step_hook=pause_hook if args.pause_after_steps is not None else None,
        )
        runner_ref = runner
        try:
            result = await runner.run_population(population)
        except ExperimentPaused:
            paused = await experiments.get(spec.experiment_id)
            print(json.dumps(paused.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return
        payload = {
            "experiment_id": spec.experiment_id,
            "population_id": population.population_id,
            "status": (await experiments.get(spec.experiment_id)).status.value,
            "result_fingerprint": result.result_fingerprint,
            "resource_policy": spec.resource_policy.model_dump(mode="json"),
        }
        if args.summary_only:
            payload["runs"] = [
                {
                    "run_id": run.run_id,
                    "monster_id": run.monster_id,
                    "period_id": run.period.period_id,
                    "status": run.status.value,
                    "metrics": run.metrics.model_dump(mode="json") if run.metrics else None,
                    "gate_diagnostics": (
                        run.gate_diagnostics.model_dump(mode="json")
                        if run.gate_diagnostics
                        else None
                    ),
                    "resource": run.resource.model_dump(mode="json") if run.resource else None,
                    "decision_sequence_fingerprint": run.decision_sequence_fingerprint,
                    "result_fingerprint": run.result_fingerprint,
                }
                for runs in result.member_results.values()
                for run in runs
            ]
            payload["cache"] = runner.snapshot_cache.stats.__dict__
        else:
            payload["aggregate_reports"] = {
                key: value.model_dump(mode="json")
                for key, value in result.aggregate_reports.items()
            }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


async def _load_datasets(
    provisional,
    *,
    source,
    candle_repository,
    settings,
    backfill_missing: bool,
    request_delay: float,
):
    datasets = {}
    for name, _role, config in provisional:
        try:
            datasets[name] = await source.load(config)
        except DatasetIntegrityError:
            if not backfill_missing:
                raise SystemExit(
                    f"Dataset {name!r} is incomplete; rerun with --backfill-missing"
                )
            importer = HistoricalCandleImporter(
                BinanceMarketDataProvider(
                    settings.market_data_ws_url, settings.market_data_rest_url
                ),
                candle_repository,
                request_delay_seconds=request_delay,
            )
            await importer.import_range(
                config.symbols,
                start_time=config.warmup_start,
                end_time=config.end_time,
                resume=True,
            )
            invalidate = getattr(source, "invalidate", None)
            if invalidate is not None:
                invalidate(config)
            datasets[name] = await source.load(config)
    return datasets


def _execution(settings) -> ExecutionAssumptions:
    return ExecutionAssumptions(
        spread_bps=settings.replay_historical_spread_bps,
        slippage_bps=settings.replay_historical_slippage_bps,
        fee_bps=settings.replay_historical_fee_bps,
    )


def _ensure_dataset_memory_estimate(
    configs,
    policy: ResourcePolicy,
    *,
    source_mode: HistoricalReplayMode = HistoricalReplayMode.MATERIALIZED,
    prefetch_minutes: int = 240,
) -> int:
    if source_mode is HistoricalReplayMode.STREAMING_SQL:
        if not 1 <= prefetch_minutes <= 1440:
            raise SystemExit("--prefetch-minutes must be between 1 and 1440")
        # At most the rolling warmup, two boundary chunks and the small shared
        # population LRU are resident. Period length intentionally does not
        # participate in this estimate.
        candle_rows = max(
            (
                config.warmup_candles
                + (2 + DEFAULT_SHARED_CHUNK_CACHE_ENTRIES) * prefetch_minutes
            ) * len(config.symbols)
            for config in configs
        )
    else:
        candle_rows = sum(
            (
                config.warmup_candles
                + int((config.end_time - config.start_time) / config.timeframe.duration)
            )
            * len(config.symbols)
            for config in configs
        )
    estimated_bytes = candle_rows * ESTIMATED_REPLAY_CANDLE_BYTES
    try:
        ResourceGovernor(policy).ensure_estimated_memory(estimated_bytes)
    except ResourceLimitExceeded as exc:
        estimated_mib = estimated_bytes / (1024 * 1024)
        raise SystemExit(
            f"Estimated {source_mode.value} replay working set "
            f"{estimated_mib:.1f} MiB exceeds hard RSS limit "
            f"{policy.max_rss_mb} MiB; reduce symbols or prefetch/window size"
        ) from exc
    return estimated_bytes


def _resource_policy(args, settings) -> ResourcePolicy:
    base = resource_policy_from_settings(settings)
    overrides = {
        key: value
        for key, value in {
            "max_workers": args.max_workers,
            "batch_size": args.batch_size,
            "max_rss_mb": args.max_rss_mb,
            "rss_soft_limit_mb": args.rss_soft_limit_mb,
            "max_average_cpu_percent": args.max_average_cpu_percent,
            "cpu_soft_limit_percent": args.cpu_soft_limit_percent,
            "disk_output_limit_mb": args.disk_output_limit_mb,
            "cold_archive_limit_mb": args.cold_archive_limit_mb,
            "minimum_free_disk_reserve_mb": args.minimum_free_disk_reserve_mb,
            "audit_write_buffer_rows": args.audit_write_buffer_rows,
            "cache_max_entries": args.cache_max_entries,
            "checkpoint_interval_steps": args.checkpoint_interval_steps,
            "progress_interval_steps": args.progress_interval_steps,
        }.items()
        if value is not None
    }
    if args.max_rss_mb is not None and args.rss_soft_limit_mb is None:
        overrides["rss_soft_limit_mb"] = max(64, int(args.max_rss_mb * 0.75))
    if (
        args.max_average_cpu_percent is not None
        and args.cpu_soft_limit_percent is None
    ):
        overrides["cpu_soft_limit_percent"] = args.max_average_cpu_percent * 0.8
    return ResourcePolicy.model_validate({**base.model_dump(), **overrides})


def _members(args, spec) -> tuple[PopulationMember, ...]:
    if args.member_config:
        members = []
        for path in args.member_config:
            payload = json.loads(path.read_text(encoding="utf-8"))
            config = payload["strategy_config"]
            members.append(
                PopulationMember(
                    monster_id=payload["monster_id"],
                    strategy_id=payload.get("strategy_id", spec.strategy_id),
                    strategy_version=payload.get(
                        "strategy_version", spec.strategy_version
                    ),
                    strategy_config=config,
                    config_fingerprint=fingerprint(config),
                    parent_metadata=payload.get("parent_metadata", {}),
                    generation=payload.get("generation"),
                )
            )
        return tuple(members)
    return tuple(
        PopulationMember(
            monster_id=(
                "baseline-v1"
                if args.population_size == 1
                else f"baseline-v1-{index + 1:03d}"
            ),
            strategy_id=spec.strategy_id,
            strategy_version=spec.strategy_version,
            strategy_config=spec.strategy_config,
            config_fingerprint=spec.strategy_config_fingerprint,
        )
        for index in range(args.population_size)
    )


if __name__ == "__main__":
    asyncio.run(main())
