from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import Symbol
from monster.paper.models import PaperFill
from monster.paper.repository import InMemoryPaperRepository
from monster.risk.exposure import PaperRiskPortfolioProvider, ReplayRiskPortfolioProvider
from monster.risk.models import (
    ReservationStatus,
    RiskControlledOpenRequest,
    RiskDecisionStatus,
)
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskControlledPaperService,
    RiskService,
)
from tests.helpers import FakeProvider
from tests.paper.helpers import FakePaperPriceProvider, make_exchange
from tests.replay.helpers import make_replay_config, make_replay_session
from tests.risk.helpers import (
    NOW,
    MutablePortfolioProvider,
    liberal_policy,
    make_portfolio,
    make_request,
)


class FailingExecutor:
    async def open_long(self, order) -> PaperFill:
        raise RuntimeError("synthetic execution failure")


async def test_execution_failure_releases_capacity_and_retry_same_intent_is_fail_safe() -> None:
    paper_repository = InMemoryPaperRepository(time_provider=lambda: NOW)
    await paper_repository.ensure_account(Decimal("1000"))
    provider = MutablePortfolioProvider(make_portfolio())
    risk_repository = InMemoryRiskRepository()
    risk = RiskService(
        provider,
        risk_repository,
        liberal_policy(),
        time_provider=lambda: NOW,
    )
    await risk.initialize()
    controlled = RiskControlledPaperService(risk, FailingExecutor(), paper_repository)
    request = RiskControlledOpenRequest(
        command_id="paper-failure",
        risk_request=make_request(intent_id="failure-intent"),
    )

    with pytest.raises(RuntimeError, match="synthetic execution failure"):
        await controlled.open(request)

    released = await risk_repository.get_by_intent("paper-main", "failure-intent")
    assert released is not None
    assert released.reservation_status is ReservationStatus.RELEASED
    assert (await risk.status()).unresolved_reservations == 0

    retry = await controlled.open(request)
    assert retry.fill is None
    assert retry.decision.reservation_status is ReservationStatus.RELEASED


async def test_equity_drop_after_hypothetical_evaluation_recalculates_at_reservation() -> None:
    paper_repository = InMemoryPaperRepository(time_provider=lambda: NOW)
    exchange, _ = await make_exchange(
        repository=paper_repository,
        provider=FakePaperPriceProvider(),
        starting_balance=Decimal("1000"),
    )
    provider = MutablePortfolioProvider(make_portfolio())
    risk = RiskService(
        provider,
        InMemoryRiskRepository(),
        liberal_policy(
            max_notional_per_position_pct=Decimal("0.10"),
            reduced_drawdown_pct=Decimal("0.80"),
        ),
        time_provider=lambda: NOW,
    )
    await risk.initialize()
    request = make_request(requested="100", stop="99")
    hypothetical = await risk.evaluate(request)
    assert hypothetical.approved_notional_rub == Decimal("100")

    provider.portfolio = make_portfolio(equity="500", cash="500")
    controlled = RiskControlledPaperService(risk, exchange, paper_repository)
    result = await controlled.open(
        RiskControlledOpenRequest(command_id="after-drop", risk_request=request)
    )

    assert result.decision.status is RiskDecisionStatus.REDUCED
    assert result.decision.approved_notional_rub == Decimal("50.00")
    assert result.fill is not None
    assert result.fill.requested_notional_rub == Decimal("50.00")


async def test_replay_risk_uses_simulation_clock_and_executes_approved_size() -> None:
    replay = await make_replay_session(make_replay_config(minutes=2))
    policy = RiskPolicy(
        RiskPolicyConfig(
            estimated_execution_cost_bps=Decimal("20"),
            minimum_cash_reserve_pct=Decimal("0"),
        )
    )
    risk = RiskService(
        ReplayRiskPortfolioProvider(replay),
        InMemoryRiskRepository(),
        policy,
        time_provider=lambda: replay.current_time,
    )
    await risk.initialize()
    entry = replay.current_price(Symbol.BTC_USDT)
    request = make_request(
        intent_id="replay-intent",
        thesis_id="replay-thesis",
        symbol=Symbol.BTC_USDT,
        requested="20",
        entry=str(entry),
        stop=str(entry * Decimal("0.98")),
        created_at=replay.current_time,
    )
    controlled = RiskControlledPaperService(risk, replay, replay.repository)
    result = await controlled.open(
        RiskControlledOpenRequest(command_id="replay-open", risk_request=request)
    )

    assert result.decision.created_at == replay.current_time
    assert result.decision.reservation_status is ReservationStatus.EXECUTED
    assert result.fill is not None
    assert result.fill.timestamp == replay.current_time
    assert result.fill.requested_notional_rub == result.decision.approved_notional_rub

    await replay.advance()
    next_request = make_request(
        intent_id="replay-next",
        thesis_id="replay-next-thesis",
        symbol=Symbol.BTC_USDT,
        requested="10",
        entry=str(replay.current_price(Symbol.BTC_USDT)),
        stop=str(replay.current_price(Symbol.BTC_USDT) * Decimal("0.98")),
        created_at=replay.current_time,
    )
    next_decision = await risk.evaluate(next_request)
    assert next_decision.created_at == replay.current_time


async def test_risk_api_evaluate_status_and_controlled_open() -> None:
    now = datetime.now(UTC)
    app = create_app(
        Settings(
            database_required=False,
            market_data_enabled=False,
            paper_execution_fallback_enabled=True,
        ),
        provider=FakeProvider(),
        paper_price_provider=FakePaperPriceProvider(),
    )
    transport = httpx.ASGITransport(app=app)
    body = {
        "command_id": "risk-api-open",
        "risk_request": {
            "intent": {
                "intent_id": "risk-api-intent",
                "thesis_id": "risk-api-thesis",
                "symbol": "SOL/USDT",
                "direction": "LONG",
                "requested_action": "OPEN_LONG",
                "entry_reference_price": "100",
                "stop_price": "90",
                "created_at": now.isoformat(),
            },
            "requested_notional_rub": "100",
            "rub_per_usdt": "80",
        },
    }

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            status = await client.get("/risk/status")
            evaluated = await client.post("/risk/evaluate", json=body["risk_request"])
            opened = await client.post("/paper/orders/risk-controlled/open", json=body)

    assert status.status_code == 200
    assert status.json()["policy_state"] == "NORMAL"
    assert evaluated.status_code == 200
    assert evaluated.json()["reservation_status"] == "HYPOTHETICAL"
    assert opened.status_code == 200
    assert opened.json()["decision"]["reservation_status"] == "EXECUTED"
    assert opened.json()["fill"] is not None
    assert opened.json()["fill"]["requested_notional_rub"] == opened.json()["decision"][
        "approved_notional_rub"
    ]
