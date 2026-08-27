from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import create_async_engine

from monster.paper.repository import InMemoryPaperRepository
from monster.risk.exposure import PaperRiskPortfolioProvider
from monster.risk.models import ReservationStatus, RiskControlledOpenRequest, RiskDecisionStatus
from monster.risk.service import RiskControlledPaperService, RiskService
from monster.storage.database import Base, create_session_factory
from monster.storage.models import RiskAccountStateRow, RiskDecisionRow  # noqa: F401
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository
from tests.paper.helpers import FakePaperPriceProvider, make_exchange
from tests.risk.helpers import NOW, liberal_policy, make_request


async def test_risk_audit_and_active_position_survive_restart() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = create_session_factory(engine)
    paper_repository = SQLAlchemyPaperRepository(sessions)
    exchange, _ = await make_exchange(
        repository=paper_repository,
        provider=FakePaperPriceProvider(),
        starting_balance=Decimal("1000"),
    )
    policy = liberal_policy(max_risk_per_thesis_pct=Decimal("0.0025"))
    first_risk = RiskService(
        PaperRiskPortfolioProvider(exchange, paper_repository, time_provider=lambda: NOW),
        SQLAlchemyRiskRepository(sessions),
        policy,
        time_provider=lambda: NOW,
    )
    await first_risk.initialize()
    request = make_request(
        intent_id="persistent-intent",
        thesis_id="persistent-thesis",
        stop="50",
    )
    first = await RiskControlledPaperService(
        first_risk, exchange, paper_repository
    ).open(RiskControlledOpenRequest(command_id="persistent-open", risk_request=request))
    assert first.decision.reservation_status is ReservationStatus.EXECUTED
    assert first.decision.approved_notional_rub == Decimal("5.0000")

    restarted_paper_repository = SQLAlchemyPaperRepository(sessions)
    restarted_exchange, _ = await make_exchange(
        repository=restarted_paper_repository,
        provider=FakePaperPriceProvider(),
        starting_balance=Decimal("1000"),
    )
    restarted_risk = RiskService(
        PaperRiskPortfolioProvider(
            restarted_exchange,
            restarted_paper_repository,
            time_provider=lambda: NOW,
        ),
        SQLAlchemyRiskRepository(sessions),
        policy,
        time_provider=lambda: NOW,
    )
    await restarted_risk.initialize()
    controlled = RiskControlledPaperService(
        restarted_risk, restarted_exchange, restarted_paper_repository
    )
    retry = await controlled.open(
        RiskControlledOpenRequest(command_id="persistent-open", risk_request=request)
    )
    blocked = await restarted_risk.reserve(
        make_request(
            intent_id="second-intent",
            thesis_id="persistent-thesis",
            stop="50",
        ),
        paper_command_id="second-command",
    )

    assert retry.decision.risk_decision_id == first.decision.risk_decision_id
    assert retry.fill == first.fill
    assert blocked.decision.status is RiskDecisionStatus.REJECTED
    assert blocked.decision.approved_notional_rub == Decimal("0")
    assert (await restarted_risk.status()).active_thesis_exposures_rub[
        "persistent-thesis"
    ] > Decimal("0")
    await engine.dispose()
