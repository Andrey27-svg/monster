from __future__ import annotations

from datetime import UTC, datetime

import httpx
from httpx import ASGITransport

from monster.api.app import create_app
from monster.cli import execute, parser
from monster.common.config import Settings
from monster.forward.protocol import frozen_component_fingerprints
from monster.market.models import Symbol
from monster.universe.models import (
    EvidenceQuality, HistoricalCoverage, LifecycleStatus, MarketType,
    ProviderInstrument, ProviderSnapshot, ProvenanceMode, Venue,
)
from monster.universe.provider import BinanceSpotUniverseProvider, BybitSpotUniverseProvider
from monster.universe.repository import InMemoryUniverseRepository
from tests.universe.test_service import T0, instrument, lifecycle


async def test_binance_public_provider_normalizes_spot_without_credentials():
    requests = []
    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"symbols": [
            {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
             "status": "TRADING", "isSpotTradingAllowed": True},
            {"symbol": "NOPEUSDT", "baseAsset": "NOPE", "quoteAsset": "USDT",
             "status": "TRADING", "isSpotTradingAllowed": False},
        ]})
    value = await BinanceSpotUniverseProvider(
        transport=httpx.MockTransport(handler), clock=lambda: T0
    ).fetch_current()
    assert value.coverage is HistoricalCoverage.PARTIAL
    assert value.instruments[0].status is LifecycleStatus.TRADING
    assert value.instruments[0].effective_at == value.instruments[0].observed_at == T0
    assert requests[0].method == "GET"
    assert requests[0].url.host == "data-api.binance.vision"
    assert "authorization" not in requests[0].headers and "x-mbx-apikey" not in requests[0].headers


async def test_bybit_public_provider_normalizes_spot_and_uses_public_category():
    requests = []
    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"result": {"list": [
            {"symbol": "ETHUSDT", "baseCoin": "ETH", "quoteCoin": "USDT",
             "status": "Trading", "symbolId": "ETHUSDT"}
        ]}})
    value = await BybitSpotUniverseProvider(
        transport=httpx.MockTransport(handler), clock=lambda: T0
    ).fetch_current()
    assert value.instruments[0].venue is Venue.BYBIT
    assert requests[0].url.params["category"] == "spot"
    assert requests[0].url.path == "/v5/market/instruments-info"
    assert "authorization" not in requests[0].headers and "x-bapi-api-key" not in requests[0].headers


async def test_provider_failure_is_explicit_unavailable_not_silent():
    async def handler(_request):
        return httpx.Response(503)
    value = await BinanceSpotUniverseProvider(
        transport=httpx.MockTransport(handler), clock=lambda: T0
    ).fetch_current()
    assert value.coverage is HistoricalCoverage.UNAVAILABLE
    assert value.request_count == 1
    assert value.warnings[0].startswith("PROVIDER_UNAVAILABLE")


async def test_research_api_is_machine_readable_and_get_only():
    repo = InMemoryUniverseRepository(); _, iid = await instrument(repo)
    await lifecycle(repo, iid, LifecycleStatus.TRADING, T0)
    app = create_app(
        Settings(database_required=False, market_data_enabled=False,
                 intelligence_enabled=False, forward_validation_enabled=False),
        universe_repository=repo,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/research/universe", params={
                "as_of": T0.isoformat(), "venue": "BINANCE",
                "knowledge_mode": "VALIDATED_HISTORICAL",
            })
            assert response.status_code == 200
            assert response.json()["universe_policy_version"] == "point-in-time-universe-v1"
            assert (await client.post("/research/universe")).status_code == 405
            assert (await client.delete("/research/universe")).status_code == 405


async def test_current_api_fetches_public_metadata_only_on_demand_without_storage_write():
    class Provider:
        venue = Venue.BINANCE
        calls = 0
        async def fetch_current(self):
            self.calls += 1
            return ProviderSnapshot(
                provider="fixture", venue=self.venue, market_type=MarketType.SPOT,
                observed_at=T0, coverage=HistoricalCoverage.PARTIAL, request_count=1,
                warnings=("CURRENT_METADATA_ONLY",), instruments=(ProviderInstrument(
                    source_asset_id="BINANCE:BTC", source_instrument_id="BINANCE:BTCUSDT",
                    venue=self.venue, market_type=MarketType.SPOT, venue_symbol="BTCUSDT",
                    base_asset="BTC", quote_asset="USDT", status=LifecycleStatus.TRADING,
                    effective_at=T0, observed_at=T0, quality=EvidenceQuality.PARTIAL,
                    source="fixture", provenance_mode=ProvenanceMode.LIVE_OBSERVED,
                ),),
            )
    provider = Provider()
    repo = InMemoryUniverseRepository()
    app = create_app(
        Settings(database_required=False, market_data_enabled=False,
                 intelligence_enabled=False, forward_validation_enabled=False),
        universe_repository=repo, universe_metadata_providers=(provider,),
    )
    assert provider.calls == 0
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/research/universe/current", params={"venue": "BINANCE"})
    assert response.status_code == 200
    assert provider.calls == 1
    assert response.json()["items"][0]["eligibility"] == "INSUFFICIENT_DATA"
    assert not repo.assets  # transient GET does not mutate persistent evidence


class FakeReadOnlyClient:
    def __init__(self): self.paths = []
    async def get(self, path, **_kwargs):
        self.paths.append(path)
        return {"items": [], "eligible_instrument_ids": [], "coverage": "UNAVAILABLE"}


async def test_cli_universe_is_read_only_and_forwards_point_in_time_parameters():
    api = FakeReadOnlyClient()
    args = parser().parse_args([
        "universe", "--as-of", "2024-03-01T12:00:00Z",
        "--venue", "BINANCE", "--venue", "BYBIT", "--quote", "usdt",
        "--knowledge-mode", "VALIDATED_HISTORICAL",
    ])
    await execute(args, api)
    path = api.paths[0]
    assert path.startswith("/research/universe?")
    assert "venue=BINANCE" in path and "venue=BYBIT" in path
    assert "quote_asset=USDT" in path


async def test_cli_survivorship_audit_is_read_only():
    api = FakeReadOnlyClient()
    args = parser().parse_args(["universe-audit", "--as-of", "2024-01-01T00:00:00Z"])
    await execute(args, api)
    assert api.paths[0].startswith("/research/universe/audit?")


def test_current_twelve_symbol_universe_is_unchanged():
    settings = Settings()
    assert len(settings.market_symbols) == 12
    assert settings.market_symbols == tuple(Symbol)


def test_phase_86_financial_fingerprints_do_not_include_universe_policy():
    before = frozen_component_fingerprints(Settings())
    from monster.universe.policy import UNIVERSE_POLICY_FINGERPRINT
    after = frozen_component_fingerprints(Settings())
    assert before == after
    assert UNIVERSE_POLICY_FINGERPRINT not in before.values()
