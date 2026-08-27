from datetime import UTC, datetime

import httpx

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import Symbol
from monster.market.multiexchange import MultiExchangeMarketIntelligence
from monster.market.venue import ExchangeVenue
from tests.test_market_api import FakeProvider


async def test_shadow_status_is_read_only_and_does_not_affect_readiness() -> None:
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        intelligence = MultiExchangeMarketIntelligence(tuple(Symbol))
        intelligence.set_connected(ExchangeVenue.BINANCE, True)
        app.state.multi_exchange = intelligence
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            status = await client.get("/market/multi-exchange/status")
            venues = await client.get("/market/venues")
            readiness = await client.get("/ready")
    assert status.status_code == 200
    assert status.json()["shadow_mode"] is True
    assert status.json()["affects_readiness"] is False
    assert len(venues.json()) == 2
    assert "multi_exchange_shadow" in readiness.json()
