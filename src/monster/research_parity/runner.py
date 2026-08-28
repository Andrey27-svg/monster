from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from monster.common.fingerprint import fingerprint
from monster.decision.models import DecisionContext, DecisionPosition, TradeThesis
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.replay import DecisionReplayRunner
from monster.features.models import (
    BollingerFeatures, DataQuality, FeatureSnapshot, FeatureState, FeatureValues,
    MarketStructureFeatures, MomentumFeatures, MovingAverageFeatures,
    ReturnFeatures, VolatilityFeatures, VolumeFeatures,
)
from monster.market.models import Symbol, Timeframe
from monster.paper.models import PositionStatus
from monster.research_parity.fixture import create_fixture_session, fixture_candles, fixture_config
from monster.research_parity.models import BaselineParityArtifact, BaselineParityManifest, BaselineSemanticTrace
from monster.research_parity.normalize import (
    decimal, normalized_decision, normalized_execution, normalized_position,
    normalized_risk, ordered_events,
)
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.scanner.models import ScanResult, ScanState, ScoreComponents


HARNESS_VERSION = "baseline-parity-v1"
CONTRACT_TIME = datetime(2026, 7, 1, 9, 0, tzinfo=UTC)


def _contract_context(
    *, price: str = "100", scan_state: ScanState = ScanState.INTERESTING,
    position: DecisionPosition | None = None, thesis: TradeThesis | None = None,
    evaluation_end: bool = False,
) -> DecisionContext:
    value = float(price)
    features = FeatureValues(
        returns=ReturnFeatures(return_1m=.003, return_5m=.01, return_15m=.02, return_60m=.03),
        moving_averages=MovingAverageFeatures(sma_20=98, sma_50=97, ema_20=99, ema_50=98),
        rsi_14=60,
        bollinger=BollingerFeatures(middle=98, upper=104, lower=92, bandwidth=.08, position=.7),
        volatility=VolatilityFeatures(realized_15m=.002, realized_60m=.002, atr_14=2),
        momentum=MomentumFeatures(momentum_5m=1, momentum_15m=2, momentum_60m=3),
        volume=VolumeFeatures(average_volume_20=100, volume_ratio=1.5, volume_zscore=1,
                             average_quote_volume_20=10000, quote_volume_ratio=1.5, quote_volume_zscore=1),
        market_structure=MarketStructureFeatures(
            distance_from_sma_20=.02, distance_from_sma_50=.03, ema_20_vs_ema_50=.01,
            current_close=value, recent_20_high=value + 2, recent_20_low=value - 5,
            recent_20_range=7, recent_20_range_pct=.07,
            distance_from_recent_20_high=-.02, distance_from_recent_20_low=.05,
        ),
    )
    snapshot = FeatureSnapshot(
        symbol=Symbol.SOL_USDT, timeframe=Timeframe.ONE_MINUTE, timestamp=CONTRACT_TIME,
        calculated_at=CONTRACT_TIME, source_candle_open_time=CONTRACT_TIME - timedelta(minutes=1),
        source_candle_close_time=CONTRACT_TIME,
        data_quality=DataQuality(state=FeatureState.READY, candle_count=61, required_candle_count=61,
                                 missing_candle_count=0, is_fresh=True, age_seconds=0,
                                 is_contiguous=True, closed_candles_only=True),
        features=features,
    )
    scan = ScanResult(
        symbol=Symbol.SOL_USDT, timeframe="1m", snapshot_timestamp=CONTRACT_TIME,
        score=70, rank=1, state=scan_state,
        components=ScoreComponents(momentum=15, volume=12, volatility=8, trend=16, bollinger=10, rsi=9),
        reasons=("synthetic_contract",),
    )
    return DecisionContext(
        symbol=Symbol.SOL_USDT, as_of=CONTRACT_TIME, current_price=Decimal(price),
        feature_snapshot=snapshot, scan_result=scan, position=position, thesis=thesis,
        account_equity_rub=Decimal("1000"), market_is_fresh=True, market_age_seconds=0,
        evaluation_end=evaluation_end,
    )


def _position(*, price: str = "100", age_minutes: int = 10, partial: bool = False) -> DecisionPosition:
    return DecisionPosition(
        position_id="excluded-position-id", thesis_id="contract-thesis", symbol=Symbol.SOL_USDT,
        opened_at=CONTRACT_TIME - timedelta(minutes=age_minutes), entry_price=Decimal("100"),
        quantity=Decimal("1"), current_notional_rub=Decimal(price) * Decimal("80"),
        unrealized_pnl_rub=(Decimal(price) - Decimal("100")) * Decimal("80"),
        age=timedelta(minutes=age_minutes), partial_exit_taken=partial,
    )


def _thesis() -> TradeThesis:
    return TradeThesis(
        thesis_id="contract-thesis", symbol=Symbol.SOL_USDT,
        created_at=CONTRACT_TIME - timedelta(minutes=10), entry_rationale=("baseline",),
        reason_codes=("open_baseline_long",),
        invalidation="close_at_or_below_stop_or_on_opposite_market_structure",
        stop_reference=Decimal("96"), take_profit_reference=Decimal("108"),
        max_holding_period=timedelta(minutes=60), decision_version="baseline-v1",
        originating_decision_id="excluded-decision-id",
    )


def decision_contract(policy: BaselineDecisionPolicy) -> tuple[dict[str, Any], ...]:
    thesis = _thesis()
    holding = _contract_context(position=_position(), thesis=thesis)
    assert holding.feature_snapshot.features is not None
    opposite_features = holding.feature_snapshot.features.model_copy(update={
        "returns": holding.feature_snapshot.features.returns.model_copy(update={"return_15m": -.02}),
        "momentum": holding.feature_snapshot.features.momentum.model_copy(update={"momentum_15m": -1}),
        "market_structure": holding.feature_snapshot.features.market_structure.model_copy(
            update={"ema_20_vs_ema_50": -.02, "distance_from_sma_50": -.02}),
    })
    scenarios = (
        ("flat_no_valid_signal", _contract_context(scan_state=ScanState.NORMAL)),
        ("valid_entry", _contract_context()),
        ("invalid_scanner_state", _contract_context(scan_state=ScanState.UNAVAILABLE)),
        ("stop", _contract_context(price="95", position=_position(price="95"), thesis=thesis)),
        ("partial_1r", _contract_context(price="104", position=_position(price="104"), thesis=thesis)),
        ("full_2r", _contract_context(price="108", position=_position(price="108", partial=True), thesis=thesis)),
        ("max_holding", _contract_context(position=_position(age_minutes=60), thesis=thesis)),
        ("opposite_structure", holding.model_copy(update={"feature_snapshot": holding.feature_snapshot.model_copy(update={"features": opposite_features})})),
        ("evaluation_end", _contract_context(position=_position(), thesis=thesis, evaluation_end=True)),
    )
    return tuple({"scenario": name, **normalized_decision(policy.decide(context), partial_fraction=policy.config.partial_close_fraction)}
                 for name, context in scenarios)


async def build_baseline_parity_artifact(
    *, fixture_values=None,
) -> BaselineParityArtifact:
    replay, calculator, scanner = await create_fixture_session(fixture_values)
    policy = BaselineDecisionPolicy()
    risk_policy = RiskPolicy(RiskPolicyConfig())
    runner = await DecisionReplayRunner.create(
        replay, decision_policy=policy, risk_policy=risk_policy,
        requested_open_notional_rub=Decimal("100"),
    )
    events: list[dict[str, Any]] = []
    event_order = 0
    while not replay.engine.clock.finished:
        step = await replay.advance(persist=False, finalize=False)
        before_positions = {p.symbol: p for p in await replay.positions() if p.status is PositionStatus.OPEN}
        outcomes = await runner.process_step(step)
        after_positions = {p.symbol: p for p in await replay.positions() if p.status is PositionStatus.OPEN}
        account = await replay.account()
        for outcome in outcomes:
            event_order += 1
            symbol = outcome.decision.symbol
            events.append({
                "as_of": outcome.decision.as_of,
                "symbol": symbol.value,
                "event_order": event_order,
                "source_candle_close_time": outcome.decision.input_snapshot.feature_snapshot.source_candle_close_time,
                "position_before": normalized_position(before_positions.get(symbol)),
                "decision": normalized_decision(outcome.decision, partial_fraction=policy.config.partial_close_fraction),
                "risk": normalized_risk(outcome),
                "execution": normalized_execution(outcome.fill),
                "position_after": normalized_position(after_positions.get(symbol)),
                "cash_after": decimal(account.cash_balance),
                "equity_after": decimal(account.equity),
                "exit_reason": (sorted(outcome.decision.reason_codes)[0] if outcome.decision.action.value in {"CLOSE", "PARTIAL_CLOSE"} else None),
                "execution_status": outcome.execution_status,
            })
    await replay.complete()
    final = await replay.result()
    fills = await replay.repository.list_fills()
    records = await runner.decisions.list_decisions(replay.replay_session_id)
    actions = Counter(record.decision.action.value for record in records)
    risks = Counter(record.risk_status for record in records if record.risk_status)
    gross = sum((fill.realized_pnl_rub for fill in fills if fill.action.value != "OPEN_LONG"), Decimal("0"))
    fees = sum((fill.fee_rub for fill in fills), Decimal("0"))
    turnover = sum((fill.execution_price_usdt * fill.quantity * fill.rub_per_usdt for fill in fills), Decimal("0"))
    summary = {
        "decisions": len(records), "entries": actions["OPEN_LONG"],
        "partial_exits": actions["PARTIAL_CLOSE"], "full_exits": actions["CLOSE"],
        "risk_approvals": risks["APPROVED"], "risk_reductions": risks["REDUCED"],
        "risk_rejections": risks["REJECTED"], "executions": len(fills),
        "completed_trades": final.account.closed_positions,
        "gross_pnl_rub": decimal(gross), "net_pnl_rub": decimal(gross - fees),
        "fees_rub": decimal(fees), "turnover_rub": decimal(turnover),
        "final_cash_rub": decimal(final.account.cash_balance), "final_equity_rub": decimal(final.account.equity),
    }
    trace = BaselineSemanticTrace(decision_contract=decision_contract(policy), replay_events=ordered_events(events))
    config = fixture_config()
    manifest = BaselineParityManifest(
        harness_version=HARNESS_VERSION, baseline_strategy_id=policy.config.version,
        replay_config_fingerprint=fingerprint(config),
        fixture_fingerprint=fingerprint(
            fixture_values if fixture_values is not None else fixture_candles(config)
        ),
        feature_fingerprint=calculator.config_fingerprint,
        scanner_fingerprint=scanner.config_fingerprint,
        baseline_config_fingerprint=fingerprint(policy.config),
        risk_config_fingerprint=risk_policy.config_fingerprint,
        execution_assumptions_fingerprint=fingerprint(config.execution),
        semantic_trace_fingerprint=fingerprint(trace),
        final_financial_summary_fingerprint=fingerprint(summary), summary=summary,
        coverage_gaps=("Risk rejection is contract-tested outside the approved end-to-end fixture.",),
    )
    return BaselineParityArtifact(manifest=manifest, trace=trace)
