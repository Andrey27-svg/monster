from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from monster.common.config import Settings
from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourcePolicy
from monster.market.models import Symbol
from monster.replay.models import ExecutionAssumptions
from monster.risk.configuration import risk_policy_from_settings
from monster.risk.models import RiskDecisionStatus
from monster.strategy_research.configs import preregistered_strategies
from monster.strategy_research.exit_policy import shared_exit_decision
from monster.strategy_research.metrics import strategy_metrics
from monster.strategy_research.models import (
    ResearchAction, ResearchTrade, SharedExitConfig,
)
from monster.strategy_research.risk import ResearchRiskAdapter, ResearchRiskState


T0 = datetime(2026, 1, 1, tzinfo=UTC)


def trade(symbol, net, opened=0, closed=10, block="FIRST_THIRD"):
    net = Decimal(str(net)); fees = Decimal("0.2")
    return ResearchTrade(
        trade_id=f"{symbol.value}:{opened}", strategy_id="test", symbol=symbol,
        opened_at=T0 + timedelta(minutes=opened), closed_at=T0 + timedelta(minutes=closed),
        entry_price_usdt=Decimal("100"), exit_price_usdt=Decimal("101"),
        gross_pnl_rub=net + fees, fees_rub=fees,
        spread_slippage_costs_rub=Decimal("0.2"), net_pnl_rub=net,
        turnover_rub=Decimal("200"), holding_period=timedelta(minutes=closed-opened),
        exit_reason="TEST", chronological_block=block,
    )


def test_shared_execution_assumptions_are_immutable_and_common():
    assumptions = ExecutionAssumptions(spread_bps=5, slippage_bps=5, fee_bps=10)
    assert assumptions.model_config["frozen"] is True
    assert fingerprint(assumptions) == fingerprint(assumptions.model_copy())


def test_shared_risk_adapter_uses_existing_policy():
    settings = Settings()
    policy = risk_policy_from_settings(settings)
    adapter = ResearchRiskAdapter(
        policy, rub_per_usdt=Decimal("80"), requested_notional_rub=Decimal("100")
    )
    state = ResearchRiskState(
        account_id="research", as_of=T0, equity=Decimal("1000"), cash=Decimal("1000"),
        realized_pnl=Decimal("0"), total_fees=Decimal("0"), daily_net_pnl=Decimal("0"),
        high_water_mark=Decimal("1000"), risk_day_start_equity=Decimal("1000"), positions=(),
    )
    _, assessment = adapter.evaluate_open(
        strategy_id="trend", symbol=Symbol.BTC_USDT,
        entry_price=Decimal("100"), stop_price=Decimal("98"), state=state,
    )
    assert assessment.status in {RiskDecisionStatus.APPROVED, RiskDecisionStatus.REDUCED}
    assert adapter.config_fingerprint == policy.config_fingerprint


def test_shared_exit_protocol_priority_and_partial():
    config = SharedExitConfig()
    assert shared_exit_decision(
        current_price=Decimal("98"), entry_price=Decimal("100"), stop_price=Decimal("98"),
        opened_at=T0, as_of=T0 + timedelta(minutes=1), partial_taken=False, config=config,
    ) == (ResearchAction.CLOSE, "STOP_LOSS")
    assert shared_exit_decision(
        current_price=Decimal("102"), entry_price=Decimal("100"), stop_price=Decimal("98"),
        opened_at=T0, as_of=T0 + timedelta(minutes=1), partial_taken=False, config=config,
    ) == (ResearchAction.PARTIAL_CLOSE, "PARTIAL_TARGET_1R")
    assert shared_exit_decision(
        current_price=Decimal("100"), entry_price=Decimal("100"), stop_price=Decimal("98"),
        opened_at=T0, as_of=T0 + timedelta(minutes=60), partial_taken=True, config=config,
    ) == (ResearchAction.CLOSE, "MAX_HOLD")


def test_symbol_and_chronological_block_metrics_are_separate():
    trades = [
        trade(Symbol.BTC_USDT, 2, block="FIRST_THIRD"),
        trade(Symbol.ETH_USDT, -1, opened=20, closed=30, block="MIDDLE_THIRD"),
        trade(Symbol.BTC_USDT, 3, opened=40, closed=50, block="LAST_THIRD"),
    ]
    metrics, by_symbol, by_block = strategy_metrics(
        starting=Decimal("1000"), ending=Decimal("1004"), trades=trades,
        equity_curve=[Decimal("1000"), Decimal("1002"), Decimal("1001"), Decimal("1004")],
        exposure_minutes=30, duration=timedelta(days=3), rejection_count=2,
        symbols=(Symbol.BTC_USDT, Symbol.ETH_USDT),
    )
    assert by_symbol["BTC/USDT"].trades == 2
    assert by_block["MIDDLE_THIRD"].net_pnl_rub == Decimal("-1")
    assert metrics.rejection_count == 2
    assert metrics.net_expectancy_after_costs_rub == Decimal("4") / 3


def test_gpu_is_forbidden_by_shared_resource_contract():
    with pytest.raises(ValidationError, match="GPU"):
        ResourcePolicy(gpu_enabled=True)


def test_no_production_component_imports_strategy_research():
    root = Path(__file__).parents[2] / "src" / "monster"
    for folder in ("scanner", "decision", "risk", "paper", "forward"):
        assert "strategy_research" not in "\n".join(
            path.read_text(encoding="utf-8") for path in (root / folder).glob("*.py")
        )


def test_research_package_has_no_private_api_llm_or_phase86_enrollment():
    root = Path(__file__).parents[2] / "src" / "monster" / "strategy_research"
    content = "\n".join(path.read_text(encoding="utf-8").lower() for path in root.glob("*.py"))
    for forbidden in ("api_key", "secret_key", "openai", "anthropic", "forwardvalidationservice", "enroll"):
        assert forbidden not in content


def test_same_dataset_contract_is_single_manifest_input():
    specs = preregistered_strategies()
    assert len(specs) == 6
    assert all(item.spec.warmup_candles == specs[0].spec.warmup_candles for item in specs)
