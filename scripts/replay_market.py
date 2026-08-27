from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from monster.common.config import get_settings
from monster.common.logging import configure_logging
from monster.decision.configuration import decision_policy_from_settings
from monster.decision.replay import DecisionReplayRunner
from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol
from monster.paper.repository import PaperRepository
from monster.paper.models import ClosePaperOrder, OpenPaperOrder
from monster.replay.models import ExecutionAssumptions, PlaybackMode, ReplayConfig
from monster.replay.session import ReplaySession
from monster.replay.source import RepositoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.replay import SQLAlchemyReplaySessionStore
from monster.storage.risk import SQLAlchemyRiskRepository
from monster.risk.configuration import risk_policy_from_settings


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _symbol(value: str) -> Symbol:
    return Symbol(value.upper())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deterministic historical market replay")
    parser.add_argument("--symbols", nargs="+", required=True, type=_symbol)
    parser.add_argument("--start", required=True, type=_timestamp)
    parser.add_argument("--end", required=True, type=_timestamp)
    parser.add_argument("--mode", choices=("step", "fast"), default="fast")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--session-id", default=None)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--test-demo-manual-actions",
        action="store_true",
        help="Run fixed TEST/DEMO manual actions; never uses Scanner as a strategy",
    )
    actions.add_argument(
        "--automatic-baseline",
        action="store_true",
        help="Run deterministic Decision -> Risk -> Paper baseline and report controls",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)
    database_engine = create_database_engine(settings.database_url)
    try:
        sessions = create_session_factory(database_engine)
        candle_repository = SQLAlchemyCandleRepository(sessions)
        source = RepositoryHistoricalMarketDataSource(candle_repository)
        thresholds = ScannerThresholds(
            quiet_max=settings.scanner_quiet_max_score,
            normal_max=settings.scanner_normal_max_score,
            interesting_max=settings.scanner_interesting_max_score,
        )
        scanner = ScannerService(OpportunityScorer(thresholds))
        config = ReplayConfig(
            start_time=args.start,
            end_time=args.end,
            symbols=tuple(args.symbols),
            playback_mode=(PlaybackMode.FAST if args.mode == "fast" else PlaybackMode.STEP),
            warmup_candles=settings.replay_warmup_candles,
            starting_balance_rub=settings.paper_starting_balance_rub,
            rub_per_usdt=settings.paper_rub_per_usdt,
            seed=args.seed,
            execution=ExecutionAssumptions(
                spread_bps=settings.replay_historical_spread_bps,
                slippage_bps=settings.replay_historical_slippage_bps,
                fee_bps=settings.replay_historical_fee_bps,
            ),
        )
        session_id = args.session_id or str(uuid4())
        paper_repository: PaperRepository = SQLAlchemyPaperRepository(
            sessions, account_id=session_id
        )
        replay = await ReplaySession.create(
            config=config,
            source=source,
            calculator=FeatureCalculator(max_age_seconds=settings.features_max_age_seconds),
            scanner=scanner,
            replay_session_id=session_id,
            repository=paper_repository,
            store=SQLAlchemyReplaySessionStore(sessions),
        )
        demo_fills = []
        decision_performance = None
        if args.automatic_baseline:
            runner = await DecisionReplayRunner.create(
                replay,
                decision_policy=decision_policy_from_settings(settings),
                risk_policy=risk_policy_from_settings(settings),
                decision_repository=SQLAlchemyDecisionRepository(sessions),
                risk_repository=SQLAlchemyRiskRepository(sessions),
                requested_open_notional_rub=(
                    settings.decision_requested_open_notional_rub
                ),
            )
            automatic_result = await runner.run()
            result = automatic_result.replay
            decision_performance = automatic_result.performance
        elif args.test_demo_manual_actions:
            result = await _test_demo_manual_actions(replay)
            demo_fills = await replay.repository.list_fills()
        else:
            result = await replay.fast() if args.mode == "fast" else await _one_step(replay)
        summary = _summary(result)
        if demo_fills:
            summary["test_demo_manual_fills"] = [
                {
                    "action": fill.action.value,
                    "symbol": fill.symbol.value,
                    "timestamp": fill.timestamp,
                    "execution_price_usdt": fill.execution_price_usdt,
                    "fee_rub": fill.fee_rub,
                    "realized_pnl_rub": fill.realized_pnl_rub,
                    "execution_data_source": fill.execution_data_source,
                }
                for fill in demo_fills
            ]
        if decision_performance is not None:
            summary["decision_performance"] = decision_performance.model_dump(
                mode="json"
            )
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    finally:
        await database_engine.dispose()


async def _one_step(replay: ReplaySession):
    await replay.advance()
    return await replay.result()


async def _test_demo_manual_actions(replay: ReplaySession):
    """Fixed integration actions, explicitly not Monster intelligence or a strategy."""
    symbols = replay.config.symbols
    opened = []
    for index, symbol in enumerate(symbols[:3]):
        opened.append(
            await replay.open_long(
                OpenPaperOrder(
                    command_id=f"test-demo-open-{index}",
                    symbol=symbol,
                    notional_rub=Decimal("50"),
                    thesis_id="TEST_DEMO_MANUAL",
                )
            )
        )
    midpoint = replay.config.start_time + (
        replay.config.end_time - replay.config.start_time
    ) / 2
    while replay.current_time < midpoint:
        await replay.advance(persist=False)
    if opened:
        await replay.close(
            ClosePaperOrder(
                command_id="test-demo-close-first",
                position_id=opened[0].position_id,
                fraction=Decimal("1"),
            )
        )
    if len(opened) > 1:
        await replay.close(
            ClosePaperOrder(
                command_id="test-demo-partial-second",
                position_id=opened[1].position_id,
                fraction=Decimal("0.5"),
            )
        )
    final_action_time = replay.config.end_time - replay.config.step
    while replay.current_time < final_action_time:
        await replay.advance(persist=False)
    for index, fill in enumerate(opened[1:], start=1):
        await replay.close(
            ClosePaperOrder(
                command_id=f"test-demo-final-close-{index}",
                position_id=fill.position_id,
                fraction=Decimal("1"),
            )
        )
    if not replay.engine.clock.finished:
        await replay.advance(persist=False)
    await replay.store.save(replay.state())
    return await replay.result()


def _summary(result) -> dict[str, object]:
    ready_features = 0
    if result.last_step is not None:
        ready_features = sum(
            snapshot.features is not None for snapshot in result.last_step.features
        )
    return {
        "replay_session_id": result.session.replay_session_id,
        "status": result.session.status.value,
        "historical_duration_seconds": int(
            (result.session.config.end_time - result.session.config.start_time).total_seconds()
        ),
        "simulation_runtime_seconds": result.simulation_runtime_seconds,
        "steps": result.session.steps_completed,
        "dataset_fingerprint": result.session.dataset_fingerprint,
        "candles": result.integrity.candle_count,
        "evaluation_candles": result.integrity.evaluation_candle_count,
        "warmup_candles": result.integrity.warmup_candle_count,
        "gaps": result.integrity.gaps,
        "integrity_issues": result.integrity.issues,
        "ready_features_at_end": ready_features,
        "top_scanner_observations": [
            {
                "timestamp": item.snapshot_timestamp,
                "symbol": item.symbol.value,
                "score": item.score,
                "state": item.state.value,
            }
            for item in result.top_scanner_observations
        ],
        "account": result.account.model_dump(mode="json"),
        "metrics": result.metrics.model_dump(mode="json"),
    }


if __name__ == "__main__":
    asyncio.run(main())
