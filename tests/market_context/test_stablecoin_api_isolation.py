from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from monster.api.app import create_app
from monster.common.config import Settings
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from monster.market_context.models import ContextConfig, ProvenanceMode, StablecoinState
from monster.market_context.repository import FileMarketContextRepository, ImmutableContextArtifactError
from monster.market_context.stablecoins import PublicStablecoinProvider, observation, stablecoin_snapshot
from tests.features.helpers import make_feature_candles
from tests.helpers import FakeProvider
from tests.market_context.helpers import NOW


CONFIG = ContextConfig()


def stable(price, *, coin="USDT", source="source-a", observed=NOW, pair=None):
    return observation(
        stablecoin=coin, pair=pair or f"{coin}/USD", price=price,
        event_time=observed-timedelta(seconds=1), observed_at=observed,
        source=source, raw={"price": str(price), "source": source},
    )


def test_stablecoin_peg_state():
    value = stablecoin_snapshot([stable("1.0001")], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].state is StablecoinState.PEGGED


def test_stablecoin_slight_premium():
    value = stablecoin_snapshot([stable("1.002")], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].state is StablecoinState.SLIGHT_PREMIUM


def test_stablecoin_slight_discount():
    value = stablecoin_snapshot([stable("0.998")], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].state is StablecoinState.SLIGHT_DISCOUNT


def test_stablecoin_severe_depeg():
    value = stablecoin_snapshot([stable("0.97")], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].state is StablecoinState.SEVERE_DEPEG


def test_stale_stablecoin_data_is_unknown():
    old = stable("1", observed=NOW-timedelta(minutes=10))
    value = stablecoin_snapshot([old], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].stale is True
    assert value.values["USDT"].state is StablecoinState.UNKNOWN


def test_stablecoin_source_disagreement_fails_closed():
    rows = [stable("0.997", source="a"), stable("1.003", source="b")]
    value = stablecoin_snapshot(rows, as_of=NOW, config=CONFIG)
    assert value.values["USDT"].source_disagreement is True
    assert value.values["USDT"].state is StablecoinState.UNKNOWN


def test_future_stablecoin_observation_is_not_visible():
    future = stable("0.9", observed=NOW+timedelta(minutes=1))
    value = stablecoin_snapshot([stable("1"), future], as_of=NOW, config=CONFIG)
    assert value.values["USDT"].observed_price_usd == Decimal("1")


async def test_public_provider_is_get_only_unsigned_and_normalizes_cross():
    requests = []
    def handler(request):
        requests.append(request)
        if request.url.host == "api.exchange.coinbase.com":
            return httpx.Response(200, json={"price": "1.0001", "time": (NOW-timedelta(seconds=1)).isoformat()}, request=request)
        if request.url.host == "api.kraken.com":
            return httpx.Response(200, json={"error": [], "result": {"USDCUSD": {"c": ["0.9999", "10"]}}}, request=request)
        return httpx.Response(200, json={"symbol": "USDCUSDT", "price": "1.0002"}, request=request)
    result = await PublicStablecoinProvider(transport=httpx.MockTransport(handler), clock=lambda: NOW).collect()
    assert result.requests == len(requests) == 3
    assert all(item.method == "GET" for item in requests)
    assert all("signature" not in str(item.url).lower() for item in requests)
    assert {item.pair for item in result.observations} == {"USDT/USD", "USDC/USD", "USDT/USDC"}
    cross = next(item for item in result.observations if item.pair == "USDT/USDC")
    assert cross.provenance is ProvenanceMode.RECONSTRUCTED


async def test_stablecoin_provider_outage_is_contained():
    transport = httpx.MockTransport(lambda request: httpx.Response(503, request=request))
    result = await PublicStablecoinProvider(transport=transport, clock=lambda: NOW).collect()
    assert result.requests == 3 and not result.observations and len(result.errors) == 3


def test_context_repository_is_create_once(tmp_path):
    store = FileMarketContextRepository(tmp_path / "phase9_3")
    store.write_manifest_new({"phase": "9.3"})
    with pytest.raises(ImmutableContextArtifactError):
        store.write_manifest_new({"phase": "changed"})


async def test_context_outage_does_not_block_financial_readiness(tmp_path):
    current = datetime.now(UTC)
    candles = InMemoryCandleRepository()
    for symbol in Symbol:
        for candle in make_feature_candles(61, symbol=symbol, start=current-timedelta(minutes=61)):
            await candles.upsert(candle.model_copy(update={"received_at": current}))
    provider = FakeProvider(); provider.connected = True
    app = create_app(
        Settings(database_required=True, market_data_enabled=False),
        provider=provider, repository=candles,
        market_context_repository=FileMarketContextRepository(tmp_path / "missing"),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            payload = (await client.get("/ready")).json()
    assert payload["ready"] is True
    assert payload["market_context_shadow"]["state"] == "UNAVAILABLE"
    assert payload["market_context_shadow"]["affects_financial_readiness"] is False


def test_context_routes_are_get_only():
    app = create_app(Settings(database_required=False, market_data_enabled=False), provider=FakeProvider())
    paths = {route.path: route.methods for route in app.routes if route.path.startswith("/operator/")}
    for path in ("/operator/timeframes/{symbol:path}", "/operator/market-context",
                 "/operator/market-breadth", "/operator/stablecoins", "/operator/context-coverage"):
        assert paths[path] == {"GET"}


def test_no_financial_wiring_private_api_llm_or_gpu_requirement():
    root = Path(__file__).parents[2] / "src" / "monster"
    for folder in ("decision", "scanner", "risk", "paper", "forward"):
        content = "\n".join(path.read_text(encoding="utf-8") for path in (root/folder).glob("*.py"))
        assert "monster.market_context" not in content
    provider = (root/"market_context"/"stablecoins.py").read_text(encoding="utf-8").lower()
    for forbidden in ("api_key", "secret", "signature", "create_order", "post(", "gpu"):
        assert forbidden not in provider
