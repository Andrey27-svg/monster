from __future__ import annotations

from datetime import timedelta

from monster.intelligence.models import (
    ClaimOutcomeStatus,
    EventStatus,
    HistoricalMode,
    OfficialStatus,
    RelationType,
    SourceType,
)
from monster.runtime.models import IngestionMode
from tests.intelligence.helpers import NOW, batch, item, service, source


async def test_exact_refetch_is_one_document_with_bounded_observations() -> None:
    intelligence, repository = await service(source())
    value = item("a", "Binance will list SOL on 2026-08-12")
    await intelligence.ingest_batch(batch("official", value), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    await intelligence.ingest_batch(batch("official", value, observed_at=NOW + timedelta(minutes=1)), ingestion_mode=IngestionMode.LIVE_OBSERVED, ingested_at=NOW + timedelta(minutes=1))
    assert len(await repository.list_documents()) == 1
    assert len(await repository.list_observations()) == 1
    assert intelligence.duplicates == 1


async def test_same_url_edited_text_preserves_two_immutable_versions() -> None:
    intelligence, repository = await service(source())
    await intelligence.ingest_batch(batch("official", item("a", "Solana protocol upgrade announced")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    await intelligence.ingest_batch(batch("official", item("a", "Correction: Solana protocol upgrade postponed"), observed_at=NOW + timedelta(hours=1)), ingestion_mode=IngestionMode.LIVE_OBSERVED, ingested_at=NOW + timedelta(hours=1))
    documents = await repository.list_documents()
    assert len(documents) == 2
    assert documents[0].identity_fingerprint == documents[1].identity_fingerprint
    assert any(value.relation_type is RelationType.UPDATE_OF for value in await repository.list_relations())


async def test_different_urls_identical_content_form_copy_cluster() -> None:
    media = source("media", source_type=SourceType.MEDIA, official=OfficialStatus.INDEPENDENT)
    intelligence, repository = await service(source(), media)
    text = "Ethereum protocol upgrade will begin on 2026-08-12 12:00 UTC"
    await intelligence.ingest_batch(batch("official", item("a", text)), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    await intelligence.ingest_batch(batch("media", item("b", text, source_id="media")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    assert len(await repository.list_documents()) == 2
    assert len(await repository.list_clusters()) == 1
    event = max(await repository.list_events(), key=lambda value: value.spread_count)
    assert event.spread_count == 2
    assert event.independent_confirmation_count == 1


async def test_twenty_dependent_copies_count_as_one_origin() -> None:
    sources = tuple(source(f"s{index}", source_type=SourceType.MEDIA, official=OfficialStatus.INDEPENDENT) for index in range(20))
    intelligence, repository = await service(*sources)
    text = "Solana network outage begins on 2026-08-12 12:00 UTC and affects validators"
    for index in range(20):
        await intelligence.ingest_batch(batch(f"s{index}", item(str(index), text, source_id=f"s{index}")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    events = await repository.list_events()
    latest = max(events, key=lambda value: value.spread_count)
    assert latest.spread_count == 20
    members = await repository.list_cluster_members(latest.source_cluster_id)
    assert len({member.independence_group for member in members}) == 1


async def test_two_independent_sources_create_two_confirmations() -> None:
    media = source("media", source_type=SourceType.MEDIA, official=OfficialStatus.INDEPENDENT)
    research = source("research", source_type=SourceType.BLOG_ANALYST, official=OfficialStatus.INDEPENDENT)
    intelligence, repository = await service(media, research)
    await intelligence.ingest_batch(batch(
        "media",
        item("a", "Solana network outage begins on 2026-08-12 12:00 UTC", source_id="media"),
    ), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    # The second source must be ingested under its own registered identity.
    await intelligence.ingest_batch(batch("research", item("b", "Independent monitoring reports SOL network outage at 2026-08-12 12:00 UTC", source_id="research")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    event = max(await repository.list_events(), key=lambda value: value.independent_confirmation_count)
    assert event.independent_confirmation_count == 2
    assert event.initial_status is EventStatus.PARTIALLY_CONFIRMED


async def test_official_source_is_primary_and_confirms_own_action() -> None:
    intelligence, repository = await service(source())
    await intelligence.ingest_batch(batch("official", item("a", "Binance will list BTC on 2026-08-12")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    event = (await repository.list_events())[0]
    assert event.primary_source_status.value == "PRIMARY_CONFIRMED"
    assert event.initial_status is EventStatus.CONFIRMED


async def test_append_only_claim_resolution_changes_status_at_resolution_time() -> None:
    media = source("media", source_type=SourceType.MEDIA, official=OfficialStatus.INDEPENDENT)
    intelligence, repository = await service(media)
    await intelligence.ingest_batch(batch("media", item("r", "Unconfirmed rumor: XRP will list on exchange", source_id="media")), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    claim = (await repository.list_claims())[0]
    event = (await repository.list_events())[0]
    await intelligence.record_claim_outcome(
        claim.claim_id, status=ClaimOutcomeStatus.CONTRADICTED,
        evidence_document_ids=(claim.document_id,), resolved_at=NOW + timedelta(hours=1),
        reason="official source denied the report",
    )
    before = await intelligence.snapshot(as_of=NOW + timedelta(minutes=30), mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    after = await intelligence.snapshot(as_of=NOW + timedelta(hours=2), mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
    assert before.event_statuses[event.event_id] is EventStatus.UNCONFIRMED
    assert after.event_statuses[event.event_id] is EventStatus.CONTRADICTED
    assert len(await repository.list_claim_outcomes()) == 1


async def test_reliability_is_category_specific_and_exposes_sample_size() -> None:
    intelligence, repository = await service(source())
    await intelligence.ingest_batch(batch(
        "official",
        item("a", "Binance will list SOL"),
        item("b", "Bitcoin protocol upgrade announced"),
    ), ingestion_mode=IngestionMode.LIVE_OBSERVED)
    profiles = await repository.list_reliability_profiles()
    assert {item.claim_category.value for item in profiles} >= {"LISTING", "PROTOCOL_UPGRADE"}
    assert all(item.sample_size >= 1 for item in profiles)
    assert all(not hasattr(item, "universal_trust_score") for item in profiles)


async def test_event_taxonomy_is_explicitly_versioned() -> None:
    intelligence, repository = await service(source())
    await intelligence.ingest_batch(
        batch("official", item("a", "Binance will list SOL")),
        ingestion_mode=IngestionMode.LIVE_OBSERVED,
    )
    event = (await repository.list_events())[0]
    assert event.taxonomy_version == "event-taxonomy-v1"
