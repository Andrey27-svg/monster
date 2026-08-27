"""Bounded Phase 9.5 public-data pilot; never touches runtime, database, or port 8000."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

from monster.onchain.repository import InMemoryResearchIntelligenceRepository
from monster.onchain.service import DEFAULT_ASSET_MAP, ResearchIntelligenceService
from monster.onchain.sources import (
    BoundedPublicClient,
    CoinPaprikaTokenomicsPilotSource,
    MempoolBitcoinPilotSource,
    source_audit_registry,
)


SYMBOLS = tuple(DEFAULT_ASSET_MAP)


async def run() -> dict:
    started_at = datetime.now(UTC)
    wall_started = time.perf_counter()
    cpu_started = time.process_time()
    tracemalloc.start()
    repository = InMemoryResearchIntelligenceRepository()
    service = ResearchIntelligenceService(repository, configured_symbols=SYMBOLS)
    client = BoundedPublicClient(timeout_seconds=10, max_response_bytes=2_000_000)
    failures: list[str] = []
    observations = 0
    for record in source_audit_registry(started_at):
        await repository.append_source_audit(record)

    try:
        for value in await MempoolBitcoinPilotSource(client).latest_block_outputs():
            await service.ingest_transfer(value)
            observations += 1
    except Exception as exc:  # pilot records failure rather than retrying/crawling
        failures.append(f"mempool.space:{type(exc).__name__}:{exc}")

    tokenomics_assets: list[str] = []
    tokenomics_source = CoinPaprikaTokenomicsPilotSource(client)
    for asset_id in DEFAULT_ASSET_MAP.values():
        try:
            value = await tokenomics_source.snapshot(asset_id)
            await repository.append_evidence(value)
            tokenomics_assets.append(asset_id)
            observations += 1
        except Exception as exc:
            failures.append(f"coinpaprika:{asset_id}:{type(exc).__name__}:{exc}")

    _, peak_python_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    status = await service.status()
    onchain_assets = sorted({
        item.asset_id for item in await repository.list_evidence()
        if type(item).__name__ == "OnChainObservation"
    })
    finished_at = datetime.now(UTC)
    return {
        "phase": "9.5",
        "mode": "BOUNDED_RESEARCH_PILOT",
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "runtime_seconds": time.perf_counter() - wall_started,
        "cpu_seconds": time.process_time() - cpu_started,
        "peak_python_allocated_bytes": peak_python_bytes,
        "gpu_used": False,
        "workers": 1,
        "max_concurrency": 1,
        "request_count": client.request_count,
        "response_body_bytes": client.network_bytes,
        "observations": observations,
        "failures": failures,
        "configured_assets": list(DEFAULT_ASSET_MAP.values()),
        "onchain_supported_assets": ["bitcoin"],
        "onchain_valid_assets": onchain_assets,
        "onchain_unsupported_assets": sorted(set(DEFAULT_ASSET_MAP.values()) - {"bitcoin"}),
        "tokenomics_supported_assets": list(DEFAULT_ASSET_MAP.values()),
        "tokenomics_valid_assets": sorted(tokenomics_assets),
        "coverage_denominator": (
            "Each capability uses the 12 configured pilot assets as denominator; "
            "this is not coverage of the crypto industry."
        ),
        "sources": [item.model_dump(mode="json") for item in await repository.list_source_audit()],
        "status": status.model_dump(mode="json"),
        "financially_isolated": True,
        "runtime_touched": False,
        "database_touched": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path("artifacts/phase9_5_bounded_pilot.json"))
    args = parser.parse_args()
    result = asyncio.run(run())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
