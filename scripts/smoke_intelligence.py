from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from monster.common.config import Settings
from monster.intelligence.collector import RSSAtomCollector
from monster.intelligence.registry import default_source_registry
from monster.intelligence.service import CollectorCoordinator, IntelligenceService
from monster.storage.database import check_database, create_database_engine, create_session_factory
from monster.storage.intelligence import SQLAlchemyIntelligenceRepository


async def relation_bytes(sessions) -> int:
    async with sessions() as session:
        value = await session.scalar(text("""
            SELECT COALESCE(sum(pg_total_relation_size(c.oid)), 0)
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema() AND c.relname LIKE 'external_%'
              AND c.relkind = 'r'
        """))
    return int(value or 0)


def rss_bytes() -> int | None:
    try:
        from monster.runtime.market import _rss_bytes
        return _rss_bytes()
    except Exception:
        pass
    try:
        import psutil
        return int(psutil.Process(os.getpid()).memory_info().rss)
    except Exception:
        if os.name != "nt":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return int(counters.PeakWorkingSetSize)
        except Exception:
            return None
        return None


async def make_runtime(settings: Settings, sessions):
    registry = default_source_registry()
    repository = SQLAlchemyIntelligenceRepository(sessions)
    service = IntelligenceService(
        repository,
        registry,
        near_duplicate_threshold=settings.intelligence_near_duplicate_threshold,
        dedup_candidate_limit=settings.intelligence_dedup_candidate_limit,
        max_raw_chars=settings.intelligence_max_raw_chars,
        max_normalized_chars=settings.intelligence_max_normalized_chars,
    )
    await service.initialize()
    collectors = tuple(
        RSSAtomCollector(
            source,
            timeout_seconds=settings.intelligence_request_timeout_seconds,
            max_response_bytes=settings.intelligence_max_response_bytes,
            max_items=min(settings.intelligence_feed_max_items, 25),
            max_retries=settings.intelligence_max_retries,
            retry_initial_seconds=settings.intelligence_retry_initial_seconds,
        )
        for source in registry.list(enabled_only=True)
    )
    return service, CollectorCoordinator(service, collectors)


async def run(output: Path) -> dict[str, object]:
    settings = Settings()
    engine = create_database_engine(settings.database_url)
    await check_database(engine)
    sessions = create_session_factory(engine)
    started = time.perf_counter()
    cpu_started = time.process_time()
    size_before = await relation_bytes(sessions)
    peak_rss = rss_bytes() or 0
    service, coordinator = await make_runtime(settings, sessions)
    first = await coordinator.startup_backfill()
    first_status = await service.status()
    first_documents = await service.repository.list_documents()
    first_seen = {item.identity_fingerprint: item.first_seen_at for item in first_documents}
    await coordinator.close()

    # Immediate bounded restart: durable cursors and identities must be reused.
    restarted, restarted_coordinator = await make_runtime(settings, sessions)
    second = await restarted_coordinator.startup_backfill()
    live = await restarted_coordinator.poll_once()
    status = await restarted.status()
    documents = await restarted.repository.list_documents()
    observations = await restarted.repository.list_observations()
    clusters = await restarted.repository.list_clusters()
    claims = await restarted.repository.list_claims()
    events = await restarted.repository.list_events()
    structured_claims = [
        item for item in claims
        if item.claim_category.value != "UNKNOWN"
        and item.claim_kind.value != "UNSTRUCTURED_CLAIM_CANDIDATE"
    ]
    cursors = {}
    for source in default_source_registry().list(enabled_only=True):
        cursor = await restarted.repository.get_cursor(source.source_id)
        cursors[source.source_id] = cursor.model_dump(mode="json") if cursor else None
    first_seen_preserved = all(
        first_seen.get(item.identity_fingerprint, item.first_seen_at) == item.first_seen_at
        for item in documents
    )
    await restarted_coordinator.close()
    peak_rss = max(peak_rss, rss_bytes() or 0)
    size_after = await relation_bytes(sessions)
    elapsed = time.perf_counter() - started
    cpu_seconds = time.process_time() - cpu_started
    result = {
        "started_at": datetime.now(UTC).isoformat(),
        "sources": [item.source_id for item in default_source_registry().list(enabled_only=True)],
        "first_backfill": first,
        "restart_backfill": second,
        "live_poll": live,
        "first_status": first_status.model_dump(mode="json"),
        "final_status": status.model_dump(mode="json"),
        "documents": len(documents),
        "observations": len(observations),
        "duplicates_on_restart_and_poll": restarted.duplicates,
        "clusters": len(clusters),
        "claims": len(claims),
        "structured_claims": len(structured_claims),
        "claim_categories": {
            category: sum(item.claim_category.value == category for item in claims)
            for category in sorted({item.claim_category.value for item in claims})
        },
        "event_versions": len(events),
        "event_families": len({item.event_family_id for item in events}),
        "source_failures": restarted.source_failures,
        "requests_second_runtime": restarted.request_count,
        "retries_second_runtime": restarted.retries,
        "rate_limit_events_second_runtime": restarted.rate_limit_events,
        "first_seen_preserved": first_seen_preserved,
        "cursors": cursors,
        "storage_bytes_before": size_before,
        "storage_bytes_after": size_after,
        "storage_delta_bytes": size_after - size_before,
        "peak_rss_bytes": peak_rss,
        "cpu_seconds": cpu_seconds,
        "average_cpu_percent_one_core": (cpu_seconds / elapsed * 100 if elapsed else 0),
        "runtime_seconds": elapsed,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    await engine.dispose()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Bounded Phase 8.0 public-feed pilot")
    parser.add_argument("--output", type=Path, default=Path("artifacts/phase8_0_real_pilot.json"))
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.output)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
