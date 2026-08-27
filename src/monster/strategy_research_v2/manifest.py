from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.replay.models import ExecutionAssumptions
from monster.strategy_research.models import SharedExitConfig
from monster.strategy_research_v2.models import (
    CandidateGate,
    HistoricalOverlapAudit,
    StrategyResearchV2Manifest,
)
from monster.strategy_research_v2.strategies import ResearchStrategyV2


SYMBOLS = tuple(Symbol)


def default_execution() -> ExecutionAssumptions:
    return ExecutionAssumptions(
        price_field="close",
        spread_bps=Decimal("5"),
        slippage_bps=Decimal("5"),
        fee_bps=Decimal("10"),
    )


def default_exit() -> SharedExitConfig:
    return SharedExitConfig(
        stop_atr_multiple=Decimal("2"),
        recent_low_atr_buffer=Decimal("0.25"),
        partial_reward_risk=Decimal("1"),
        full_reward_risk=Decimal("2"),
        partial_fraction=Decimal("0.5"),
        max_holding_minutes=60,
    )


def make_v2_manifest(
    *,
    audit: HistoricalOverlapAudit,
    strategies: tuple[ResearchStrategyV2, ...],
    risk_config: dict,
    created_at: datetime | None = None,
) -> StrategyResearchV2Manifest:
    execution = default_execution()
    exit_config = default_exit()
    gate = CandidateGate()
    values = dict(
        version="strategy-research-v2-preregistration-v1",
        phase="9.4",
        mode="RESEARCH_ONLY",
        created_at=created_at or datetime.now(UTC),
        symbols=SYMBOLS,
        strategies=tuple(item.spec for item in strategies),
        overlap_audit_fingerprint=audit.fingerprint,
        dataset_fingerprint=audit.dataset_fingerprint,
        execution=execution,
        execution_fingerprint=fingerprint(execution),
        risk_config=risk_config,
        risk_fingerprint=fingerprint(risk_config),
        exit_config=exit_config,
        exit_fingerprint=fingerprint(exit_config),
        candidate_gate=gate,
        candidate_gate_fingerprint=gate.config_fingerprint,
        primary_financial_run_allowed=audit.financial_primary_run_allowed,
        configured_period_start=audit.configured_start,
        configured_period_end=audit.configured_end,
        cost_assumptions={
            "fee_bps": "10",
            "spread_bps": "5",
            "slippage_bps": "5",
            "rub_per_usdt": "80",
            "depth_fallback": "existing research historical approximation",
            "partial_rejected_fills": "existing common research execution when financial run is allowed",
        },
        temporal_policy="temporal-integrity-v1",
        seed=0,
        workers=1,
        gpu_enabled=False,
    )
    return StrategyResearchV2Manifest(fingerprint=fingerprint(values), **values)
