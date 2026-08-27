from __future__ import annotations

from decimal import Decimal

from monster.decision.adapters import decision_to_trade_intent
from monster.decision.models import DecisionAction
from monster.decision.policy import BaselineDecisionPolicy
from monster.decision.repository import InMemoryDecisionRepository
from monster.decision.service import DecisionExecutionService
from monster.paper.repository import InMemoryPaperRepository
from monster.risk.exposure import PaperRiskPortfolioProvider
from monster.risk.models import RiskDecisionStatus
from monster.risk.policy import RiskPolicy
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskControlledPaperService,
    RiskService,
)
from tests.decision.helpers import NOW, make_context
from tests.paper.helpers import FakePaperPriceProvider, make_exchange
from tests.risk.helpers import liberal_policy


async def make_execution_service(*, risk_policy: RiskPolicy):
    paper_repository = InMemoryPaperRepository(time_provider=lambda: NOW)
    exchange, _ = await make_exchange(
        repository=paper_repository,
        provider=FakePaperPriceProvider(),
        starting_balance=Decimal("1000"),
    )
    risk = RiskService(
        PaperRiskPortfolioProvider(
            exchange, paper_repository, time_provider=lambda: NOW
        ),
        InMemoryRiskRepository(),
        risk_policy,
        time_provider=lambda: NOW,
    )
    await risk.initialize()
    decisions = InMemoryDecisionRepository()
    service = DecisionExecutionService(
        BaselineDecisionPolicy(),
        decisions,
        risk,
        RiskControlledPaperService(risk, exchange, paper_repository),
        exchange,
        account_id="default",
        requested_open_notional_rub=Decimal("100"),
        rub_per_usdt=Decimal("80"),
    )
    return service, decisions, exchange


def test_non_executable_decision_cannot_create_trade_intent() -> None:
    decision = BaselineDecisionPolicy().decide(
        make_context(scan_state="normal")
    )

    assert decision.action is DecisionAction.NO_ACTION
    assert decision_to_trade_intent(decision) is None


async def test_risk_reduced_amount_is_executed_without_override() -> None:
    service, decisions, exchange = await make_execution_service(
        risk_policy=liberal_policy(
            max_notional_per_position_pct=Decimal("0.05"),
            reduced_drawdown_pct=Decimal("0.8"),
        )
    )

    result = await service.process(make_context())

    assert result.risk_decision is not None
    assert result.risk_decision.status is RiskDecisionStatus.REDUCED
    assert result.risk_decision.approved_notional_rub == Decimal("50.00")
    assert result.fill is not None
    assert result.fill.requested_notional_rub == Decimal("50.00")
    assert len(await exchange.positions()) == 1
    audit = await decisions.get("default", result.decision.decision_id)
    assert audit is not None
    assert audit.execution_status == "EXECUTED"


async def test_duplicate_market_step_does_not_create_duplicate_open() -> None:
    service, decisions, exchange = await make_execution_service(
        risk_policy=liberal_policy()
    )
    context = make_context()

    first = await service.process(context)
    duplicate = await service.process(context)

    assert first.fill is not None
    assert duplicate.duplicate is True
    assert duplicate.decision.decision_id == first.decision.decision_id
    assert len(await exchange.positions()) == 1
    assert len(await decisions.list_decisions("default")) == 1


async def test_risk_rejection_prevents_execution() -> None:
    service, decisions, exchange = await make_execution_service(
        risk_policy=liberal_policy(max_daily_loss_pct=Decimal("0.000001"))
    )
    provider = service.risk._provider
    original_snapshot = provider.snapshot

    async def loss_snapshot():
        value = await original_snapshot()
        return value.model_copy(update={"daily_net_pnl": Decimal("-1")})

    provider.snapshot = loss_snapshot
    result = await service.process(make_context())

    assert result.risk_decision is not None
    assert result.risk_decision.status is RiskDecisionStatus.REJECTED
    assert result.fill is None
    assert await exchange.positions() == []
    audit = await decisions.get("default", result.decision.decision_id)
    assert audit is not None
    assert audit.execution_status == "RISK_REJECTED"
