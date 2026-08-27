"""Explicit bounded Phase 9.1.1 development-sample research run."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.replay.models import ExecutionAssumptions, PlaybackMode, ReplayConfig
from monster.replay.streaming import StreamingSQLHistoricalMarketDataSource
from monster.risk.configuration import risk_policy_from_settings
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.strategy_research.configs import preregistered_strategies
from monster.strategy_research.controls import control_reports
from monster.strategy_research.manifest import make_research_manifest
from monster.strategy_research.models import ResearchComparison, SharedExitConfig
from monster.strategy_research.risk import ResearchRiskAdapter
from monster.strategy_research.runner import StrategyResearchRunner


START = datetime(2026, 7, 9, tzinfo=UTC)
END = datetime(2026, 8, 8, tzinfo=UTC)


def args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-bounded-run", action="store_true")
    parser.add_argument("--manifest-output", type=Path, default=Path("artifacts/phase9_1_1/manifest.json"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/phase9_1_1/comparison.json"))
    return parser.parse_args()


def _write_new(path: Path, value) -> None:
    if path.exists():
        raise SystemExit(f"Refusing to overwrite immutable research artifact: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


async def main():
    options = args()
    if not options.confirm_bounded_run:
        raise SystemExit("Heavy replay is never implicit; pass --confirm-bounded-run")
    if options.output.exists() or options.manifest_output.exists():
        raise SystemExit("Research artifacts already exist; configs/results are immutable")
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        repository = SQLAlchemyCandleRepository(create_session_factory(engine))
        source = StreamingSQLHistoricalMarketDataSource(
            repository, chunk_minutes=240, max_cached_chunks=4
        )
        config = ReplayConfig(
            start_time=START, end_time=END, symbols=settings.market_symbols,
            playback_mode=PlaybackMode.FAST,
            warmup_candles=settings.replay_warmup_candles,
            starting_balance_rub=settings.paper_starting_balance_rub,
            rub_per_usdt=settings.paper_rub_per_usdt, seed=0,
            execution=ExecutionAssumptions(
                spread_bps=settings.replay_historical_spread_bps,
                slippage_bps=settings.replay_historical_slippage_bps,
                fee_bps=settings.replay_historical_fee_bps,
            ),
        )
        dataset = await source.load(config)
        strategies = preregistered_strategies()
        risk_policy = risk_policy_from_settings(settings)
        exit_config = SharedExitConfig()
        manifest = make_research_manifest(
            config=config, dataset=dataset, strategies=strategies,
            risk_policy=risk_policy, exit_config=exit_config,
        )
        expected_rows = (
            config.warmup_candles
            + int((config.end_time - config.start_time) / config.step)
        ) * len(config.symbols)
        preflight = {
            "dataset_role": "RESEARCH_DEVELOPMENT_SAMPLE",
            "expected_candle_rows": expected_rows,
            "estimated_peak_resident_candles": 11520,
            "estimated_peak_rss_mb": 250,
            "expected_runtime_minutes": "15-25",
            "workers": 1,
            "gpu": False,
            "database_writes": 0,
            "dataset_integrity": dataset.integrity.model_dump(mode="json"),
        }
        _write_new(options.manifest_output, {
            "manifest": manifest.model_dump(mode="json"), "preflight": preflight,
            "warning": "CONFIGS_PREREGISTERED_BEFORE_RESULTS",
        })
        runner = StrategyResearchRunner(
            manifest=manifest, dataset=dataset, config=config,
            strategies=strategies,
            risk_adapter=ResearchRiskAdapter(
                risk_policy, rub_per_usdt=config.rub_per_usdt,
                requested_notional_rub=settings.decision_requested_open_notional_rub,
            ),
            exit_config=exit_config,
        )
        comparison = await runner.run()
        reports = comparison.reports + control_reports(config, dataset)
        core = {
            "manifest_fingerprint": manifest.fingerprint,
            "reports": reports,
            "overlap": comparison.overlap,
        }
        comparison = comparison.model_copy(update={
            "reports": reports, "result_fingerprint": fingerprint(core)
        })
        comparison = ResearchComparison.model_validate(comparison.model_dump(mode="python"))
        _write_new(options.output, {
            "phase": "9.1.1", "mode": "EXPLORATORY_RESEARCH_ONLY",
            "preflight": preflight,
            "comparison": comparison.model_dump(mode="json"),
            "warnings": [
                "NO_EDGE_IS_PROVEN",
                "DEVELOPMENT_SAMPLE_ONLY",
                "NO_POST_RESULT_TUNING_PERFORMED",
                "PHASE_8_6_NOT_USED_FOR_TUNING",
            ],
        })
        print(json.dumps({
            "output": str(options.output),
            "manifest_fingerprint": manifest.fingerprint,
            "result_fingerprint": comparison.result_fingerprint,
            "runtime_seconds": comparison.replay_runtime_seconds,
            "reports": [
                {
                    "strategy": item.strategy_id,
                    "trades": item.metrics.closed_trades,
                    "return_pct": str(item.metrics.return_pct),
                    "net_expectancy": str(item.metrics.net_expectancy_after_costs_rub),
                    "verdict": item.verdict.value,
                } for item in reports
            ],
        }, ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
