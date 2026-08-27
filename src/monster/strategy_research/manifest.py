from __future__ import annotations

from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourcePolicy
from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayMarketDataset
from monster.risk.policy import RiskPolicy
from monster.strategy_research.models import ResearchManifest, SharedExitConfig
from monster.strategy_research.strategies import ResearchStrategy


PREREGISTERED_AT = datetime(2026, 8, 18, 0, 0, tzinfo=UTC)


def research_resource_policy() -> ResourcePolicy:
    return ResourcePolicy(
        max_workers=1, batch_size=1,
        max_rss_mb=512, rss_soft_limit_mb=384,
        max_average_cpu_percent=75, cpu_soft_limit_percent=60,
        disk_output_limit_mb=64, cold_archive_limit_mb=16,
        minimum_free_disk_reserve_mb=10240,
        audit_write_buffer_rows=10, cache_max_entries=1,
        checkpoint_interval_steps=300, progress_interval_steps=300,
        adaptive_pause_seconds=0.05, checkpoint_after_each_run=False,
        compact_logging=True, gpu_enabled=False,
    )


def make_research_manifest(*, config: ReplayConfig,
                           dataset: ReplayMarketDataset,
                           strategies: tuple[ResearchStrategy, ...],
                           risk_policy: RiskPolicy,
                           exit_config: SharedExitConfig,
                           resource_policy: ResourcePolicy | None = None) -> ResearchManifest:
    strategy_specs = tuple(item.spec for item in strategies)
    resource = resource_policy or research_resource_policy()
    universe_fingerprint = fingerprint({
        "version": "frozen-12-symbol-research-universe-v1",
        "symbols": config.symbols,
        "market_type": "SPOT",
        "timeframe": config.timeframe,
    })
    identity = {
        "version": "alternative-strategy-research-v1",
        "created_at": PREREGISTERED_AT,
        "dataset_fingerprint": dataset.fingerprint,
        "universe_fingerprint": universe_fingerprint,
        "strategies": [item.config_fingerprint for item in strategy_specs],
        "execution": fingerprint(config.execution),
        "risk": risk_policy.config_fingerprint,
        "exit": fingerprint(exit_config),
        "temporal_policy_version": "temporal-integrity-v1",
        "seed": config.seed,
    }
    experiment_id = fingerprint({"kind": "strategy-research", **identity})[:36]
    values = dict(
        manifest_version="alternative-strategy-research-v1",
        experiment_id=experiment_id, created_at=PREREGISTERED_AT,
        dataset_start=config.start_time, dataset_end=config.end_time,
        dataset_fingerprint=dataset.fingerprint,
        dataset_manifest_fingerprint=dataset.manifest.manifest_fingerprint,
        universe_fingerprint=universe_fingerprint, symbols=config.symbols,
        strategies=strategy_specs, execution=config.execution,
        execution_config_fingerprint=fingerprint(config.execution),
        risk_config=risk_policy.config.model_dump(mode="json"),
        risk_config_fingerprint=risk_policy.config_fingerprint,
        exit_config=exit_config,
        exit_config_fingerprint=fingerprint(exit_config),
        temporal_policy_version="temporal-integrity-v1",
        code_version="phase9.1.1-research-pack-v1", seed=config.seed,
        resource_policy=resource,
    )
    return ResearchManifest(fingerprint=fingerprint(values), **values)
