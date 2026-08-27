from __future__ import annotations

from datetime import datetime

from monster.onchain.models import (
    EntityMapping,
    EntityType,
    ObservationType,
    OnChainObservation,
    TransferDirection,
)
from monster.onchain.repository import ResearchIntelligenceRepository


EXCHANGE_TYPES = {
    EntityType.EXCHANGE,
    EntityType.EXCHANGE_HOT_WALLET,
    EntityType.EXCHANGE_COLD_WALLET,
}


async def resolve_entity(
    repository: ResearchIntelligenceRepository,
    *, chain: str, address: str | None, as_of: datetime,
) -> EntityMapping | None:
    if not address:
        return None
    values = await repository.list_entity_mappings(
        chain=chain, address=address, as_of=as_of
    )
    return max(values, key=lambda item: (item.confidence, item.observed_at), default=None)


async def classify_transfer(
    repository: ResearchIntelligenceRepository,
    value: OnChainObservation,
) -> OnChainObservation:
    source = await resolve_entity(
        repository, chain=value.chain, address=value.from_address,
        as_of=value.observed_at,
    )
    target = await resolve_entity(
        repository, chain=value.chain, address=value.to_address,
        as_of=value.observed_at,
    )
    source_type = source.entity_type if source else EntityType.UNKNOWN
    target_type = target.entity_type if target else EntityType.UNKNOWN
    direction = TransferDirection.WALLET_TO_WALLET
    kind = value.observation_type
    if EntityType.BRIDGE in {source_type, target_type}:
        kind = ObservationType.BRIDGE_MOVEMENT
        direction = (
            TransferDirection.BRIDGE_OUT
            if target_type is EntityType.BRIDGE else TransferDirection.BRIDGE_IN
        )
    elif source_type in EXCHANGE_TYPES and target_type in EXCHANGE_TYPES:
        direction = TransferDirection.EXCHANGE_TO_EXCHANGE
    elif target_type in EXCHANGE_TYPES:
        kind = ObservationType.EXCHANGE_INFLOW
        direction = TransferDirection.WALLET_TO_EXCHANGE
    elif source_type in EXCHANGE_TYPES:
        kind = ObservationType.EXCHANGE_OUTFLOW
        direction = TransferDirection.EXCHANGE_TO_WALLET
    payload = value.model_dump(mode="python", exclude={"fingerprint"})
    payload.update(
        observation_type=kind,
        direction=direction,
        from_entity=source.entity_id if source else None,
        to_entity=target.entity_id if target else None,
        mapping_fingerprints=tuple(
            item.fingerprint for item in (source, target) if item is not None
        ),
    )
    return OnChainObservation(**payload)
