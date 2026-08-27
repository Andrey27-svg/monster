"""Run one bounded public, unsigned Phase 9.2 data pilot."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import DerivativesConfig, DerivativesPilotReport
from monster.derivatives.provider import PublicDerivativesProvider
from monster.derivatives.repository import FileDerivativesRepository
from monster.derivatives.service import DerivativesService
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.market.models import Symbol


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-bounded-public-pilot", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/phase9_2"))
    return parser.parse_args()


async def main():
    options = parse_args()
    if not options.confirm_bounded_public_pilot:
        raise SystemExit("Pilot is never implicit; pass --confirm-bounded-public-pilot")
    repository = FileDerivativesRepository(options.output_dir)
    config = DerivativesConfig()
    symbols = tuple(Symbol)
    started = datetime.now(UTC)
    manifest = {
        "phase": "9.2", "mode": "RESEARCH_SHADOW_ONLY",
        "created_at": started.isoformat(),
        "symbols": [item.value for item in symbols],
        "venues": ["BINANCE", "BYBIT"],
        "config": config.model_dump(mode="json"),
        "config_fingerprint": config.config_fingerprint,
        "request_budget": config.max_requests,
        "concurrency": config.max_concurrency,
        "gpu": False, "database_writes": 0,
        "public_unsigned_get_only": True,
        "liquidation_pilot": "PARSERS_IMPLEMENTED; LIVE_WS_NOT_STARTED; REST_HISTORY_UNAVAILABLE",
        "endpoints": {
            "binance": [
                "/fapi/v1/premiumIndex", "/fapi/v1/fundingRate",
                "/fapi/v1/openInterest", "/futures/data/openInterestHist",
                "/api/v3/ticker/price",
            ],
            "bybit": [
                "/v5/market/tickers", "/v5/market/funding/history",
                "/v5/market/open-interest",
            ],
        },
    }
    manifest["manifest_fingerprint"] = fingerprint(manifest)
    if repository.report_path.exists() or repository.observations_path.exists():
        raise SystemExit("Phase 9.2 pilot data already exist; refusing rerun/overwrite")
    if repository.manifest_path.exists():
        existing = json.loads(repository.manifest_path.read_text(encoding="utf-8"))
        existing_fingerprint = existing.pop("manifest_fingerprint", None)
        if (
            existing_fingerprint != fingerprint(existing)
            or existing.get("phase") != "9.2"
            or existing.get("mode") != "RESEARCH_SHADOW_ONLY"
            or existing.get("symbols") != [item.value for item in symbols]
            or existing.get("config_fingerprint") != config.config_fingerprint
        ):
            raise SystemExit("Existing Phase 9.2 manifest is incompatible or corrupt")
        # Safe crash-resume boundary: a manifest alone proves collection never
        # committed any observation or report. Preserve its original start time.
        started = datetime.fromisoformat(existing["created_at"])
    else:
        repository.write_manifest_new(manifest)
    governor = ResourceGovernor(ResourcePolicy(
        max_workers=1, batch_size=1, max_rss_mb=384, rss_soft_limit_mb=256,
        max_average_cpu_percent=75, cpu_soft_limit_percent=60,
        disk_output_limit_mb=32, cold_archive_limit_mb=16,
        minimum_free_disk_reserve_mb=10240, gpu_enabled=False,
    ))
    perf = time.perf_counter()
    collection = await PublicDerivativesProvider(config).collect(symbols)
    service = DerivativesService(config)
    service.ingest_many(list(collection.observations))
    completed = datetime.now(UTC)
    snapshots = tuple(service.snapshot(symbol, as_of=completed) for symbol in symbols)
    event_times = [item.event_time for item in service.observations]
    coverage = service.coverage(
        start=min(event_times, default=started),
        end=max(event_times, default=completed), symbols=symbols,
    )
    resource = governor.ensure_within_limits().model_dump(mode="json")
    resource["runtime_seconds"] = time.perf_counter() - perf
    report_values = dict(
        phase="9.2", mode="RESEARCH_SHADOW_ONLY",
        started_at=started, completed_at=completed, symbols=symbols,
        request_count=collection.request_count,
        provider_errors=collection.errors,
        capabilities=collection.capabilities,
        observations=tuple(item.model_dump(mode="json") for item in service.observations),
        snapshots=snapshots, coverage=coverage,
        health=service.health(as_of=completed), resource=resource,
        config=config, config_fingerprint=config.config_fingerprint,
    )
    report = DerivativesPilotReport(
        **report_values,
        report_fingerprint=fingerprint(report_values),
    )
    repository.append_observations(service.observations)
    repository.write_report_new(report)
    print(json.dumps({
        "output": str(repository.report_path),
        "report_fingerprint": report.report_fingerprint,
        "requests": report.request_count,
        "observations": len(report.observations),
        "errors": list(report.provider_errors),
        "runtime_seconds": resource["runtime_seconds"],
        "health": report.health.state.value,
        "snapshots": [
            {
                "symbol": item.symbol.value,
                "market_state": item.market_state.value,
                "agreement": item.agreement.overall.value,
                "coverage": item.coverage.value,
            }
            for item in report.snapshots
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
