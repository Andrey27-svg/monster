from __future__ import annotations

from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.intelligence.collector import CollectedItem, CollectionBatch
from monster.intelligence.models import (
    BackfillCapability,
    BackfillStatus,
    FetchMethod,
    OfficialStatus,
    SourceDefinition,
    SourceType,
)
from monster.intelligence.registry import SourceRegistry
from monster.intelligence.repository import InMemoryIntelligenceRepository
from monster.intelligence.service import IntelligenceService


NOW = datetime(2026, 8, 11, 8, 0, tzinfo=UTC)


def source(
    source_id: str = "official",
    *,
    source_type: SourceType = SourceType.OFFICIAL,
    official: OfficialStatus = OfficialStatus.OFFICIAL,
) -> SourceDefinition:
    payload = {
        "source_id": source_id,
        "source_type": source_type,
        "name": source_id,
        "canonical_domain": f"{source_id}.example.com",
        "feed_url": f"https://{source_id}.example.com/feed.xml",
        "allowed_domains": (f"{source_id}.example.com",),
        "language": "en",
        "fetch_method": FetchMethod.RSS,
        "official_status": official,
        "backfill_capability": BackfillCapability.BOUNDED_FEED,
        "created_at": NOW,
        "version": "test-source-v1",
    }
    return SourceDefinition(**payload, config_fingerprint=fingerprint(payload))


def item(
    native_id: str,
    text: str,
    *,
    title: str = "Announcement",
    published_at: datetime = NOW,
    source_id: str = "official",
    cited_urls: tuple[str, ...] = (),
) -> CollectedItem:
    return CollectedItem(
        source_document_id=native_id,
        canonical_url=f"https://{source_id}.example.com/{native_id}",
        title=title,
        raw_text=text,
        published_at=published_at,
        cited_urls=cited_urls,
    )


def batch(source_id: str, *items: CollectedItem, observed_at: datetime = NOW) -> CollectionBatch:
    return CollectionBatch(
        source_id=source_id,
        observed_at=observed_at,
        items=tuple(items),
        fetch_fingerprint=fingerprint([value.model_dump(mode="python") for value in items]),
        backfill_status=BackfillStatus.PARTIAL,
    )


async def service(*sources: SourceDefinition) -> tuple[IntelligenceService, InMemoryIntelligenceRepository]:
    repository = InMemoryIntelligenceRepository()
    value = IntelligenceService(repository, SourceRegistry(tuple(sources or (source(),))), now=lambda: NOW)
    await value.initialize()
    return value, repository
