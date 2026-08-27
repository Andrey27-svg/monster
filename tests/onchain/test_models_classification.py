from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.onchain.classification import classify_transfer, resolve_entity
from monster.onchain.models import (
    DataQuality, EntityType, ObservationType, StablecoinCapitalFlow,
    CrossChainFlowObservation, TransferDirection,
)
from monster.onchain.repository import InMemoryResearchIntelligenceRepository
from monster.runtime.models import IngestionMode
from tests.onchain.helpers import T0, mapping, transfer


def test_large_transfer_normalization():
    value = transfer()
    assert value.amount == Decimal("100") and value.asset_id == "ethereum"
    assert value.fingerprint and value.block_timestamp < value.observed_at


async def test_known_exchange_address():
    repo = InMemoryResearchIntelligenceRepository()
    label = mapping("0xto", EntityType.EXCHANGE, entity_id="binance")
    await repo.append_entity_mapping(label)
    assert (await resolve_entity(repo, chain="ethereum", address="0xto", as_of=T0)) == label


async def test_unknown_address_remains_unknown():
    value = await classify_transfer(InMemoryResearchIntelligenceRepository(), transfer())
    assert value.from_entity is None and value.to_entity is None
    assert value.direction is TransferDirection.WALLET_TO_WALLET


async def test_exchange_inflow_classification():
    repo = InMemoryResearchIntelligenceRepository()
    await repo.append_entity_mapping(mapping("0xto", EntityType.EXCHANGE, entity_id="binance"))
    value = await classify_transfer(repo, transfer())
    assert value.observation_type is ObservationType.EXCHANGE_INFLOW
    assert value.direction is TransferDirection.WALLET_TO_EXCHANGE


async def test_exchange_outflow_classification():
    repo = InMemoryResearchIntelligenceRepository()
    await repo.append_entity_mapping(mapping("0xfrom", EntityType.EXCHANGE_HOT_WALLET,
                                             entity_id="binance-hot"))
    value = await classify_transfer(repo, transfer())
    assert value.observation_type is ObservationType.EXCHANGE_OUTFLOW
    assert value.direction is TransferDirection.EXCHANGE_TO_WALLET


@pytest.mark.parametrize("kind,direction", [
    (ObservationType.STABLECOIN_MINT, TransferDirection.MINT),
    (ObservationType.STABLECOIN_BURN, TransferDirection.BURN),
])
def test_stablecoin_mint_and_burn(kind, direction):
    value = transfer(observation_type=kind, asset_id="tether", token="USDT",
                     direction=direction)
    assert value.observation_type is kind and value.direction is direction


def test_stablecoin_capital_flow():
    value = StablecoinCapitalFlow(
        asset_id="tether", chain="ethereum", interval_start=T0 - timedelta(hours=1),
        interval_end=T0, mint=Decimal("10"), burn=Decimal("2"),
        exchange_inflow=Decimal("3"), exchange_outflow=Decimal("1"), coverage=0.5,
        observed_at=T0, recorded_at=T0, ingestion_mode=IngestionMode.BACKFILLED,
        source="fixture", source_reference="fixture://stable", data_quality=DataQuality.PARTIAL,
    )
    assert value.mint - value.burn == 8 and value.ingestion_mode is IngestionMode.BACKFILLED


def test_cross_chain_flow():
    value = CrossChainFlowObservation(
        source_chain="ethereum", destination_chain="solana", asset_id="usd-coin",
        bridge_protocol="wormhole", amount=Decimal("42"), event_time=T0,
        observed_at=T0, recorded_at=T0, ingestion_mode=IngestionMode.LIVE_OBSERVED,
        source="fixture", source_reference="fixture://bridge", data_quality=DataQuality.GOOD,
    )
    assert value.source_chain != value.destination_chain and value.internal_routing_possible


async def test_bridge_not_misclassified_as_whale():
    repo = InMemoryResearchIntelligenceRepository()
    await repo.append_entity_mapping(mapping("0xto", EntityType.BRIDGE, entity_id="wormhole"))
    value = await classify_transfer(repo, transfer(amount_usd_estimate=Decimal("9000000")))
    assert value.observation_type is ObservationType.BRIDGE_MOVEMENT
    assert value.to_entity == "wormhole" and value.direction is TransferDirection.BRIDGE_OUT


def test_point_in_time_chain_evidence():
    assert transfer(observed_at=T0).block_timestamp <= T0


def test_future_chain_evidence_rejected():
    with pytest.raises(ValidationError, match="future chain evidence"):
        transfer(block_timestamp=T0 + timedelta(seconds=1))


@pytest.mark.parametrize("mode", list(IngestionMode))
def test_explicit_provenance_modes(mode):
    assert transfer(ingestion_mode=mode).ingestion_mode is mode


async def test_wallet_label_versioning_is_point_in_time():
    repo = InMemoryResearchIntelligenceRepository()
    old = mapping("0xto", EntityType.UNKNOWN, observed_at=T0 - timedelta(hours=1))
    new = mapping("0xto", EntityType.EXCHANGE, observed_at=T0)
    await repo.append_entity_mapping(old); await repo.append_entity_mapping(new)
    assert await resolve_entity(repo, chain="ethereum", address="0xto",
                                as_of=T0 - timedelta(minutes=30)) == old


async def test_wallet_label_correction_is_append_only():
    repo = InMemoryResearchIntelligenceRepository()
    old = mapping("0xto", EntityType.UNKNOWN, observed_at=T0 - timedelta(hours=1))
    new = mapping("0xto", EntityType.EXCHANGE, observed_at=T0,
                  corrects_fingerprint=old.fingerprint)
    await repo.append_entity_mapping(old); await repo.append_entity_mapping(new)
    assert len(await repo.list_entity_mappings(address="0xto")) == 2
    assert new.corrects_fingerprint == old.fingerprint
