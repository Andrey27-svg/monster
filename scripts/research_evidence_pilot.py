"""Bounded CPU-only Phase 9.4.1 contract/storage pilot; never starts Monster."""
from __future__ import annotations

import asyncio
import json
import zlib
from datetime import UTC, datetime
from time import perf_counter

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.research_evidence.builder import ResearchSnapshotBuilder
from monster.research_evidence.coverage import ResearchCoverageService
from monster.research_evidence.models import (
    CollectorEvent, ComponentName, EvidenceComponent, EvidenceProvenance,
    FULL_REQUIRED_COMPONENTS,
)
from monster.research_evidence.repository import InMemoryResearchEvidenceRepository


async def main() -> None:
    started = perf_counter(); now = datetime.now(UTC).replace(microsecond=0)
    repository = InMemoryResearchEvidenceRepository(); builder = ResearchSnapshotBuilder()
    semantic = {"session_id": "bounded-pilot", "event_type": "STARTED",
                "occurred_at": now, "detail": {"network_requests": 0}}
    event_fp = fingerprint(semantic)
    await repository.append_event(CollectorEvent(
        event_id="event-" + event_fp, **semantic, fingerprint=event_fp))
    components = {name: EvidenceComponent.build(
        name=name, evidence_available_at=now, observed_at=now,
        provenance=EvidenceProvenance.RECONSTRUCTED,
        payload={"pilot": True, "component": name.value})
        for name in FULL_REQUIRED_COMPONENTS}
    market = builder.build_market(as_of=now, recorded_at=now, components={
        key: components[key] for key in (ComponentName.BREADTH, ComponentName.STABLECOINS)})
    await repository.save_market_snapshot(market)
    rows = []
    for symbol in Symbol:
        value = builder.build(symbol=symbol, as_of=now, recorded_at=now,
            market_snapshot_id=market.snapshot_id, components=components)
        await repository.save_symbol_snapshot(value); rows.append(value)
    coverage = await ResearchCoverageService(repository).snapshot(now=now, window="all")
    encoded = json.dumps([item.model_dump(mode="json") for item in rows], separators=(",", ":"))
    raw_bytes = encoded.encode()
    compressed = sum(len(zlib.compress(json.dumps(item.model_dump(mode="json"),
        separators=(",", ":")).encode(), 6)) for item in rows)
    print(json.dumps({
        "mode": "BOUNDED_STANDALONE_RECONSTRUCTED_CONTRACT_PILOT",
        "snapshots": len(rows), "serialized_bytes": len(raw_bytes),
        "mean_uncompressed_bytes_per_symbol_snapshot": len(raw_bytes) / len(rows),
        "mean_compressed_bytes_per_symbol_snapshot": compressed / len(rows),
        "elapsed_ms": (perf_counter() - started) * 1000,
        "network_requests": 0, "gpu_used": False,
        "joint_evaluable_percentage": coverage["joint_evaluable_percentage"],
        "warning": "Pilot evidence is RECONSTRUCTED and is not live market evidence.",
    }, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
