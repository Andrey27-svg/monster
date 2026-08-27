from __future__ import annotations

import httpx

from monster.api.app import create_app
from monster.common.config import Settings
from monster.decision.models import DecisionContext
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from monster.regime.repository import InMemoryRegimeShockRepository
from monster.regime.service import RegimeService
from monster.regime.engine import MarketRegimeEngine
from monster.regime.service import make_observation
from monster.regime.shock import SystemicShockGuard
from monster.risk.models import RiskEvaluationContext
from tests.helpers import FakeProvider
from tests.regime.helpers import make_market


def observation():
    market = make_market()
    regime = MarketRegimeEngine().calculate(
        market, as_of=market[Symbol.BTC_USDT][-1].close_time
    )
    return make_observation(regime, SystemicShockGuard().evaluate(regime))


class FakeRegimeService:
    def __init__(self, value):
        self.value = value

    async def latest(self, *, refresh=False):
        return self.value

    async def history(self, **kwargs):
        return [self.value]


async def test_public_regime_and_shock_read_models() -> None:
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
    )
    value = observation()
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        app.state.regime_service = FakeRegimeService(value)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            regime = await client.get("/market/regime")
            regime_history = await client.get("/market/regime/history")
            shock = await client.get("/risk/systemic-shock")
            shock_history = await client.get("/risk/systemic-shock/history")
            readiness = await client.get("/ready")

    assert regime.status_code == 200
    assert regime.json()["regime"] == value.regime.regime.value
    assert len(regime_history.json()) == 1
    assert shock.json()["state"] == value.shock.state.value
    assert len(shock_history.json()) == 1
    assert readiness.json()["regime_shock_shadow"]["affects_readiness"] is False


def test_shadow_models_have_no_field_in_decision_or_base_risk_context() -> None:
    # Deliberate architectural isolation: there is nowhere to inject shadow output
    # into baseline-v1 Decision or the base Risk policy in Phase 7.0.
    assert "regime" not in DecisionContext.model_fields
    assert "systemic_shock" not in DecisionContext.model_fields
    assert "regime" not in RiskEvaluationContext.model_fields
    assert "systemic_shock" not in RiskEvaluationContext.model_fields


async def test_live_service_excludes_forming_candles() -> None:
    candles = InMemoryCandleRepository()
    market = make_market(count=138, source="binance")
    for values in market.values():
        await candles.upsert_many(values[:-2])
        for item in values[-2:]:
            await candles.upsert(item.model_copy(update={"is_closed": False}))
    service = RegimeService(
        candles,
        tuple(Symbol),
        repository=InMemoryRegimeShockRepository(),
    )
    value = await service.refresh(as_of=market[Symbol.BTC_USDT][-1].close_time)

    assert value.regime.symbols_available == 12
    assert value.regime.regime.value != "UNCERTAIN"
