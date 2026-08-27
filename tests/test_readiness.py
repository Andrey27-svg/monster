from datetime import UTC, datetime, timedelta

import httpx

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import MarketUpdate, Symbol
from monster.market.repository import InMemoryCandleRepository
from tests.features.helpers import make_feature_candles
from tests.helpers import FakeProvider


async def make_fresh_repository(*, stale_symbol: Symbol | None = None) -> InMemoryCandleRepository:
    repository = InMemoryCandleRepository()
    current_minute = datetime.now(UTC).replace(second=0, microsecond=0)
    for symbol in Symbol:
        age = timedelta(hours=3) if symbol is stale_symbol else timedelta(minutes=61)
        for candle in make_feature_candles(
            61,
            symbol=symbol,
            start=current_minute - age,
        ):
            await repository.upsert(candle)
    return repository


def stale_trade(symbol: Symbol) -> MarketUpdate:
    return MarketUpdate(
        provider="test",
        symbol=symbol,
        price="100",
        quantity="1",
        trade_id=1,
        event_time=datetime.now(UTC) - timedelta(seconds=30),
        received_at=datetime.now(UTC) - timedelta(seconds=30),
    )


async def get_readiness(
    repository: InMemoryCandleRepository,
    provider: FakeProvider,
    *,
    configure=None,
) -> dict:
    app = create_app(
        Settings(database_required=True, market_data_enabled=False),
        provider=provider,
        repository=repository,
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        if configure is not None:
            configure(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/ready")
    assert response.status_code == 200
    return response.json()


async def test_stale_trades_with_fresh_candles_and_features_are_analytically_ready() -> None:
    repository = await make_fresh_repository()
    provider = FakeProvider()
    provider.connected = True

    def configure(app) -> None:
        app.state.market_observer._latest = {
            symbol: stale_trade(symbol) for symbol in Symbol
        }

    payload = await get_readiness(repository, provider, configure=configure)

    assert payload["ready"] is True
    assert payload["status"] == "ready_with_warnings"
    assert payload["reasons"] == []
    assert payload["checks"]["trade_stream_fresh"] is False
    assert payload["checks"]["candles_fresh"] is True
    assert payload["checks"]["features_ready"] is True
    assert any(item.startswith("stale_trade_data:") for item in payload["warnings"])


async def test_stale_candle_makes_analytical_pipeline_not_ready() -> None:
    repository = await make_fresh_repository(stale_symbol=Symbol.SOL_USDT)
    provider = FakeProvider()
    provider.connected = True

    payload = await get_readiness(repository, provider)

    assert payload["ready"] is False
    assert "stale_closed_candles:SOL/USDT" in payload["reasons"]
    assert payload["checks"]["candles_fresh"] is False


async def test_unresolved_critical_gap_makes_analytical_pipeline_not_ready() -> None:
    repository = await make_fresh_repository()
    provider = FakeProvider()
    provider.connected = True

    def configure(app) -> None:
        app.state.market_observer.candle_service.unresolved_gaps[Symbol.BTC_USDT] = (
            "missing_1_candles"
        )

    payload = await get_readiness(repository, provider, configure=configure)

    assert payload["ready"] is False
    assert "unresolved_gaps:BTC/USDT" in payload["reasons"]
    assert payload["checks"]["critical_gaps_clear"] is False


async def test_disconnected_provider_makes_analytical_pipeline_not_ready() -> None:
    repository = await make_fresh_repository()
    provider = FakeProvider()

    payload = await get_readiness(repository, provider)

    assert payload["ready"] is False
    assert "market_stream_disconnected" in payload["reasons"]
    assert payload["checks"]["connection_healthy"] is False


async def test_required_unavailable_database_makes_pipeline_not_ready() -> None:
    repository = await make_fresh_repository()
    provider = FakeProvider()
    provider.connected = True

    def configure(app) -> None:
        app.state.database_available = False

    payload = await get_readiness(repository, provider, configure=configure)

    assert payload["ready"] is False
    assert "database_unavailable" in payload["reasons"]
    assert payload["checks"]["database_healthy"] is False
