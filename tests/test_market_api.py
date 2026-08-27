import asyncio

import httpx

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from monster.market.websocket_runtime import WebSocketRuntimeDiagnostics
from tests.helpers import FakeProvider, make_candle
from tests.features.helpers import make_feature_candles


class IdleDiagnosticProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.websocket_diagnostics = WebSocketRuntimeDiagnostics(
            provider="test",
            endpoint="wss://example.test/public",
            endpoint_category="public_test",
        )

    async def stream(self, symbols):
        del symbols
        self.websocket_diagnostics.mark_task_started()
        self.connected = True
        self.started.set()
        try:
            await asyncio.Event().wait()
            if False:
                yield
        finally:
            self.connected = False
            self.websocket_diagnostics.mark_task_finished()


async def test_candle_and_status_endpoints_return_normalized_data() -> None:
    repository = InMemoryCandleRepository()
    await repository.upsert(make_candle(Symbol.BTC_USDT))
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=repository,
    )
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            candles_response = await client.get("/market/candles/BTC%2FUSDT?limit=1")
            status_response = await client.get("/market/status")

    assert candles_response.status_code == 200
    assert candles_response.json()[0]["symbol"] == "BTC/USDT"
    assert candles_response.json()[0]["timeframe"] == "1m"
    assert status_response.status_code == 200
    assert status_response.json()["symbols"]["BTC/USDT"]["last_closed_candle"] is not None
    assert status_response.json()["symbols"]["BTC/USDT"]["trade_stream_fresh"] is False
    assert (
        status_response.json()["symbols"]["BTC/USDT"]["trade_stream_warning"]
        == "missing_trade_event"
    )
    assert "candle_fresh" in status_response.json()["symbols"]["BTC/USDT"]
    assert "feature_state" in status_response.json()["symbols"]["BTC/USDT"]
    assert "analytical_ready" in status_response.json()["symbols"]["BTC/USDT"]
    assert status_response.json()["trade_diagnostics"] == {
        "total_trade_events": 0,
        "unique_trade_ids": 0,
        "duplicate_trade_ids": 0,
    }


async def test_ready_returns_machine_readable_degraded_reasons() -> None:
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=InMemoryCandleRepository(),
    )
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/ready")

    payload = response.json()
    assert payload["ready"] is False
    assert payload["status"] == "degraded"
    assert "market_stream_disconnected" in payload["reasons"]
    assert "warnings" in payload
    assert "checks" in payload


async def test_feature_endpoints_return_latest_snapshots() -> None:
    repository = InMemoryCandleRepository()
    for symbol in Symbol:
        for candle in make_feature_candles(61, symbol=symbol):
            await repository.upsert(candle)
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=repository,
    )
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            single = await client.get("/market/features/BTC%2FUSDT")
            all_symbols = await client.get("/market/features")

    assert single.status_code == 200
    assert single.json()["data_quality"]["state"] == "ready"
    assert single.json()["features"]["moving_averages"]["sma_20"] == 150.5
    assert all_symbols.status_code == 200
    assert {snapshot["symbol"] for snapshot in all_symbols.json()} == {
        symbol.value for symbol in Symbol
    }


async def test_scanner_endpoints_rank_monitored_universe() -> None:
    repository = InMemoryCandleRepository()
    for symbol in Symbol:
        for candle in make_feature_candles(61, symbol=symbol):
            await repository.upsert(candle)
    app = create_app(
        Settings(database_required=False, market_data_enabled=False),
        provider=FakeProvider(),
        repository=repository,
    )
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ranked = await client.get("/scanner?limit=5&min_score=0")
            detail = await client.get("/scanner/BTC%2FUSDT")

    assert ranked.status_code == 200
    assert len(ranked.json()) == 5
    assert [item["rank"] for item in ranked.json()] == [1, 2, 3, 4, 5]
    assert detail.status_code == 200
    assert detail.json()["symbol"] == "BTC/USDT"
    assert "components" in detail.json()
    assert "signal" not in detail.json()


async def test_market_background_task_is_retained_and_diagnosed() -> None:
    provider = IdleDiagnosticProvider()
    app = create_app(
        Settings(
            database_required=False,
            market_data_enabled=True,
            multi_exchange_enabled=False,
            regime_enabled=False,
            intelligence_enabled=False,
            forward_validation_enabled=False,
            research_evidence_enabled=False,
        ),
        provider=provider,
        repository=InMemoryCandleRepository(),
    )
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(provider.started.wait(), timeout=1)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            status = (await client.get("/market/status")).json()
        assert app.state.market_task is not None
        assert not app.state.market_task.done()
        assert status["background_task"] == {
            "created": True,
            "running": True,
            "done": False,
            "cancelled": False,
        }
        assert status["websocket_runtime"]["task_create_count"] == 1
        assert status["websocket_runtime"]["task_started"] is True

    assert app.state.market_task.cancelled()
    assert provider.websocket_diagnostics.liveness_state().value == "STOPPED"
