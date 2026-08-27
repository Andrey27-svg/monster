from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.onchain.models import (
    DataQuality, EntityMapping, EntityType, ObservationType,
    OnChainObservation, TransferDirection,
)
from monster.runtime.models import IngestionMode


T0 = datetime(2026, 8, 20, 5, 0, tzinfo=UTC)


def transfer(**changes) -> OnChainObservation:
    values = dict(
        observation_type=ObservationType.LARGE_TRANSFER,
        chain="ethereum", asset_id="ethereum", token="ETH", tx_hash="0xabc",
        block_height=123, block_timestamp=T0 - timedelta(seconds=5),
        amount=Decimal("100"), amount_usd_estimate=Decimal("400000"),
        from_address="0xfrom", to_address="0xto",
        direction=TransferDirection.UNKNOWN,
        observed_at=T0, recorded_at=T0,
        ingestion_mode=IngestionMode.LIVE_OBSERVED,
        source="fixture", source_reference="fixture://tx/0xabc",
        provenance=("fixture",), confidence=0.9, data_quality=DataQuality.GOOD,
    )
    values.update(changes)
    return OnChainObservation(**values)


def mapping(address: str, entity_type: EntityType, *, entity_id: str | None = None,
            observed_at=T0, corrects_fingerprint=None) -> EntityMapping:
    return EntityMapping(
        address=address, chain="ethereum", entity_id=entity_id or address,
        entity_name=entity_id or address, entity_type=entity_type,
        source="fixture-labels", source_reference="fixture://labels",
        confidence=0.95, effective_from=observed_at - timedelta(days=1),
        observed_at=observed_at, verified_at=observed_at, recorded_at=observed_at,
        corrects_fingerprint=corrects_fingerprint,
    )
