from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import create_async_engine

from monster.api.app import create_app
from monster.cli import execute, parser
from monster.common.config import Settings
from monster.onchain.models import (
    DataQuality, EntityType, ExchangeFlowObservation, FlowState, ObservationType,
)
from monster.onchain.repository import InMemoryResearchIntelligenceRepository
from monster.onchain.service import ResearchIntelligenceService
from monster.runtime.models import IngestionMode
from monster.storage.database import Base, create_session_factory
from monster.storage.onchain import SQLAlchemyResearchIntelligenceRepository
from tests.onchain.helpers import T0, mapping, transfer


async def test_exchange_flow_observation_validates_netflow():
    value = ExchangeFlowObservation(
        asset_id="ethereum", exchange="binance", inflow=Decimal("12"),
        outflow=Decimal("5"), netflow=Decimal("7"), interval="1h",
        interval_start=T0 - timedelta(hours=1), interval_end=T0, coverage=0.7,
        state=FlowState.NET_INFLOW, observed_at=T0, recorded_at=T0,
        ingestion_mode=IngestionMode.BACKFILLED, source="fixture",
        source_reference="fixture://flow", data_quality=DataQuality.PARTIAL,
    )
    assert value.netflow == value.inflow - value.outflow


async def test_whale_snapshot_counts_large_but_not_unknown_as_whale():
    repo = InMemoryResearchIntelligenceRepository()
    service = ResearchIntelligenceService(repo, configured_symbols=("ETH/USDT",))
    await service.ingest_transfer(transfer(amount_usd_estimate=Decimal("2000000")))
    value = await service.whale_snapshot("ETH/USDT", as_of=T0)
    assert value.large_transfer_count == 1
    assert value.known_whale_accumulation == value.known_whale_distribution == 0


async def test_explicit_known_whale_activity_only():
    repo = InMemoryResearchIntelligenceRepository()
    await repo.append_entity_mapping(mapping("0xto", EntityType.WHALE, entity_id="known-whale"))
    service = ResearchIntelligenceService(repo, configured_symbols=("ETH/USDT",))
    await service.ingest_transfer(transfer(amount_usd_estimate=Decimal("2000000")))
    value = await service.whale_snapshot("ETH/USDT", as_of=T0)
    assert value.known_whale_accumulation == Decimal("2000000")


async def test_as_of_query_excludes_future_observation():
    repo = InMemoryResearchIntelligenceRepository()
    past = transfer(tx_hash="past")
    future = transfer(tx_hash="future", observed_at=T0 + timedelta(hours=1),
                      recorded_at=T0 + timedelta(hours=1))
    await repo.append_evidence(past); await repo.append_evidence(future)
    values = await repo.list_evidence(asset_id="ethereum", as_of=T0)
    assert values == (past,)


async def test_unsupported_asset_coverage_and_denominator():
    repo = InMemoryResearchIntelligenceRepository()
    service = ResearchIntelligenceService(
        repo, configured_symbols=("BTC/USDT", "ETH/USDT")
    )
    await repo.append_evidence(transfer(asset_id="ethereum"))
    value = await service.status()
    assert value.coverage.supported_assets == ("ethereum",)
    assert value.coverage.unsupported_assets == ("bitcoin",)
    assert "not coverage of the whole crypto industry" in value.coverage.denominator_explanation
    assert value.capability_coverage["onchain"].valid_assets == ("ethereum",)
    assert value.capability_coverage["tokenomics"].valid_assets == ()


def test_immutable_fingerprint_rejects_tampering():
    value = transfer()
    try:
        transfer(fingerprint="0" * 64)
    except ValueError as exc:
        assert "fingerprint mismatch" in str(exc)
    else:
        raise AssertionError("tampered fingerprint accepted")
    assert value.fingerprint == transfer().fingerprint


async def test_deterministic_snapshot_from_same_evidence():
    repo = InMemoryResearchIntelligenceRepository()
    service = ResearchIntelligenceService(repo, configured_symbols=("ETH/USDT",))
    await service.ingest_transfer(transfer(amount_usd_estimate=Decimal("2000000")))
    first = await service.whale_snapshot("ETH/USDT", as_of=T0)
    second = await service.whale_snapshot("ETH/USDT", as_of=T0)
    assert first == second and first.fingerprint == second.fingerprint


async def test_sql_storage_round_trip_and_idempotency():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        repo = SQLAlchemyResearchIntelligenceRepository(create_session_factory(engine))
        value = transfer()
        assert await repo.append_evidence(value)
        assert not await repo.append_evidence(value)
        assert await repo.list_evidence(asset_id="ethereum", as_of=T0) == (value,)
    finally:
        await engine.dispose()


async def test_read_only_api_is_machine_readable():
    repo = InMemoryResearchIntelligenceRepository()
    await repo.append_evidence(transfer())
    app = create_app(
        Settings(database_required=False, market_data_enabled=False,
                 intelligence_enabled=False, forward_validation_enabled=False),
        research_intelligence_repository=repo,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        response = await client.get("/operator/onchain/ETH/USDT")
        assert response.status_code == 200
        assert response.json()["observation_count"] == 1
        assert (await client.post("/operator/onchain/ETH/USDT")).status_code == 405


class FakeClient:
    def __init__(self): self.paths = []
    async def get(self, path, **_kwargs):
        self.paths.append(path)
        return {"symbol": "ETH/USDT", "observations": [], "observation_count": 0,
                "as_of": T0.isoformat(), "financially_isolated": True}


async def test_cli_onchain_uses_read_only_endpoint():
    client = FakeClient()
    await execute(parser().parse_args(["onchain", "ETH/USDT"]), client)
    assert client.paths == ["/operator/onchain/ETH/USDT"]


async def test_cli_all_phase95_commands_have_routes():
    for command in ("whales", "events", "influence", "tokenomics", "whitepaper"):
        client = FakeClient()
        await execute(parser().parse_args([command, "BTC/USDT"]), client)
        assert client.paths == [f"/operator/{command}/BTC/USDT"]
