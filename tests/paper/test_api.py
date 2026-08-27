from decimal import Decimal

import httpx

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.repository import InMemoryCandleRepository
from monster.paper.repository import InMemoryPaperRepository
from tests.helpers import FakeProvider
from tests.paper.helpers import FakeExecutionDataProvider, FakePaperPriceProvider, make_order_book


async def test_paper_api_complete_lifecycle_and_idempotency() -> None:
    price_provider = FakePaperPriceProvider(Decimal("100"))
    app = create_app(
        Settings(
            environment="test",
            database_required=False,
            market_data_enabled=False,
            paper_manual_open_enabled=True,
        ),
        provider=FakeProvider(),
        repository=InMemoryCandleRepository(),
        paper_repository=InMemoryPaperRepository(),
        paper_price_provider=price_provider,
        paper_execution_provider=FakeExecutionDataProvider(make_order_book()),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            account_before = await client.get("/paper/account")
            opened = await client.post(
                "/paper/orders/open",
                json={"command_id": "api-open", "symbol": "SOL/USDT", "notional_rub": "50"},
            )
            duplicate = await client.post(
                "/paper/orders/open",
                json={"command_id": "api-open", "symbol": "SOL/USDT", "notional_rub": "50"},
            )
            position_id = opened.json()["position_id"]
            price_provider.price = Decimal("105")
            partial = await client.post(
                "/paper/orders/close",
                json={"command_id": "api-half", "position_id": position_id, "fraction": "0.5"},
            )
            closed = await client.post(
                "/paper/orders/close",
                json={"command_id": "api-close", "position_id": position_id, "fraction": "1"},
            )
            account_after = await client.get("/paper/account")
            positions = await client.get("/paper/positions")
            detail = await client.get(f"/paper/positions/{position_id}")
            comparison = await client.post(
                "/paper/execution/compare",
                json={"symbol": "SOL/USDT", "notional_rub": "5000"},
            )

    assert account_before.json()["starting_balance"] == "1000"
    assert opened.status_code == 200
    assert duplicate.json() == opened.json()
    assert partial.json()["action"] == "PARTIAL_CLOSE"
    assert closed.json()["action"] == "CLOSE"
    assert account_after.json()["open_positions"] == 0
    assert account_after.json()["closed_trades"] == 1
    assert len(positions.json()) == 1
    assert detail.json()["status"] == "closed"
    assert comparison.status_code == 200
    assert comparison.json()["old_model"]["model"] == "old"
    assert comparison.json()["realistic_model"]["model"] == "realistic"


async def test_manual_open_is_disabled_by_default_but_close_remains_available() -> None:
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=InMemoryCandleRepository(),
        paper_repository=InMemoryPaperRepository(),
        paper_price_provider=FakePaperPriceProvider(),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/paper/orders/open",
                json={"command_id": "bypass", "symbol": "SOL/USDT", "notional_rub": "50"},
            )

    assert response.status_code == 403
    assert "Risk approval is required" in response.json()["detail"]


async def test_manual_open_opt_in_cannot_enable_runtime_bypass() -> None:
    app = create_app(
        Settings(
            environment="development",
            database_required=False,
            market_data_enabled=False,
            paper_manual_open_enabled=True,
        ),
        provider=FakeProvider(),
        repository=InMemoryCandleRepository(),
        paper_repository=InMemoryPaperRepository(),
        paper_price_provider=FakePaperPriceProvider(),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/paper/orders/open",
                json={"command_id": "runtime-bypass", "symbol": "SOL/USDT", "notional_rub": "50"},
            )

    assert response.status_code == 403
