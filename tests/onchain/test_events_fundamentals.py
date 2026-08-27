from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from monster.onchain.models import (
    CalendarEventStatus, ClaimStatus, DataQuality, EventCalendarEntry,
    EventImpactObservation, EventType, ExpectedDirection, InfluenceEntity,
    InfluenceEntityType, InfluenceMechanism, ProjectDocumentVersion,
    RealtimeNewsImpact, Sentiment, SourceReliabilityCategory, TokenomicsSnapshot,
    WhitepaperFact,
)
from monster.onchain.repository import InMemoryResearchIntelligenceRepository
from monster.onchain.service import ResearchIntelligenceService, build_unlock_event
from monster.runtime.models import IngestionMode
from tests.onchain.helpers import T0


def event(status=CalendarEventStatus.SCHEDULED, **changes):
    values = dict(
        event_id="fomc-2026-09", asset_ids=("bitcoin", "ethereum"),
        affected_entities=("federal-reserve",), event_type=EventType.FOMC,
        scheduled_at=T0 + timedelta(days=10), announced_at=T0 - timedelta(days=30),
        expected_direction=ExpectedDirection.UNKNOWN,
        expected_mechanism="rate path may affect broad risk-asset demand",
        uncertainty=1, status=status, observed_at=T0, recorded_at=T0,
        ingestion_mode=IngestionMode.LIVE_OBSERVED, source="Federal Reserve",
        source_reference="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        provenance=("primary_official",), confidence=0.99, data_quality=DataQuality.GOOD,
    )
    values.update(changes)
    return EventCalendarEntry(**values)


@pytest.mark.parametrize("status", list(CalendarEventStatus))
def test_event_schedule_lifecycle(status):
    assert event(status).status is status


async def test_event_revision_selects_latest_observed_version():
    repo = InMemoryResearchIntelligenceRepository()
    first = event()
    delayed = event(CalendarEventStatus.DELAYED, observed_at=T0 + timedelta(hours=1),
                    recorded_at=T0 + timedelta(hours=1),
                    scheduled_at=T0 + timedelta(days=11), supersedes_fingerprint=first.fingerprint)
    await repo.append_evidence(first); await repo.append_evidence(delayed)
    service = ResearchIntelligenceService(repo, configured_symbols=("BTC/USDT",))
    assert (await service.events(symbol="BTC/USDT", as_of=T0))[0] == first
    assert (await service.events(symbol="BTC/USDT", as_of=T0 + timedelta(hours=2)))[0] == delayed


def test_event_future_outcome_blocked():
    with pytest.raises(ValidationError, match="not observed yet"):
        EventImpactObservation(
            event_id="x", asset_id="bitcoin", scheduled_at=T0,
            outcome_observed_at=T0 + timedelta(hours=1), post_event_price=Decimal("1"),
            observed_at=T0, recorded_at=T0, ingestion_mode=IngestionMode.LIVE_OBSERVED,
            source="fixture", source_reference="fixture://impact",
        )


def test_news_event_asset_mapping():
    value = RealtimeNewsImpact(
        news_id="n1", published_at=T0, entities=("sec",), asset_ids=("bitcoin",),
        topic="regulation", sentiment=Sentiment.MIXED, importance=0.8,
        credibility=0.9, novelty=0.7, direct=True,
        expected_mechanism="regulatory access", observed_at=T0, recorded_at=T0,
        ingestion_mode=IngestionMode.LIVE_OBSERVED, source="official",
        source_reference="fixture://news",
    )
    assert value.asset_ids == ("bitcoin",) and value.sentiment is Sentiment.MIXED


def influence(*mechanisms) -> InfluenceEntity:
    return InfluenceEntity(
        entity_id="sec", name="SEC", entity_type=InfluenceEntityType.REGULATOR,
        jurisdiction="US", related_assets=("bitcoin", "ethereum"),
        influence_mechanisms=mechanisms, historical_relevance=("ETF approvals",),
        source="official", source_reference="https://www.sec.gov/",
        confidence=0.95, observed_at=T0, last_verified_at=T0,
    )


def test_influence_entity():
    assert influence(InfluenceMechanism.MARKET_ATTENTION).entity_id == "sec"


def test_regulatory_influence_is_separate_from_popularity():
    value = influence(InfluenceMechanism.REGULATORY_POWER)
    assert InfluenceMechanism.REGULATORY_POWER in value.influence_mechanisms
    assert InfluenceMechanism.POPULARITY not in value.influence_mechanisms


def test_capital_influence_is_explicit():
    value = influence(InfluenceMechanism.CAPITAL_POWER)
    assert value.influence_mechanisms == (InfluenceMechanism.CAPITAL_POWER,)


def document(version="1", **changes):
    values = dict(project_id="ethereum", asset_id="ethereum", document_title="Whitepaper",
                  version=version, publication_date=T0 - timedelta(days=100),
                  source_reference="https://ethereum.org/whitepaper/", observed_at=T0,
                  recorded_at=T0, content_hash="a" * 64, provenance=("project_official",))
    values.update(changes)
    return ProjectDocumentVersion(**values)


def test_whitepaper_versioning_preserves_both_versions():
    first = document()
    second = document("2", content_hash="b" * 64, supersedes_fingerprint=first.fingerprint)
    assert first.fingerprint != second.fingerprint and second.supersedes_fingerprint == first.fingerprint
    assert not first.full_document_stored


@pytest.mark.parametrize("status", list(ClaimStatus))
def test_whitepaper_claim_status(status):
    value = WhitepaperFact(
        document_fingerprint="a" * 64, project_id="ethereum", asset_id="ethereum",
        fact_type="claimed_utility", value="fee token", claim_status=status,
        source_reference="https://ethereum.org/whitepaper/", observed_at=T0, recorded_at=T0,
    )
    assert value.claim_status is status


def tokenomics(**changes):
    values = dict(
        project_id="sol-solana", asset_id="solana", as_of=T0,
        max_supply=None, circulating_supply=Decimal("500"), total_supply=Decimal("600"),
        observed_at=T0, recorded_at=T0, ingestion_mode=IngestionMode.BACKFILLED,
        source="fixture", source_reference="fixture://tokenomics",
        provenance=("secondary",), confidence=0.6, data_quality=DataQuality.PARTIAL,
    )
    values.update(changes)
    return TokenomicsSnapshot(**values)


def test_tokenomics_snapshot():
    assert tokenomics().circulating_supply == Decimal("500")


def test_token_unlock_and_percentage_calculation():
    value = build_unlock_event(
        unlock_id="u1", asset_id="solana", amount="50", circulating_supply="500",
        total_supply="1000", recipient_category="team", unlock_date=T0 + timedelta(days=10),
        vesting_source="official schedule", observed_at=T0, recorded_at=T0,
        ingestion_mode=IngestionMode.LIVE_OBSERVED, source="official",
        source_reference="fixture://unlock", confidence=0.8,
    )
    assert value.percent_circulating_supply == Decimal("10")
    assert value.percent_total_supply == Decimal("5") and value.risk_state.value == "EXTREME"


def test_conflicting_source_handling_does_not_average():
    value = tokenomics(data_quality=DataQuality.CONFLICT,
                       conflicting_sources=("official", "analytics-provider"))
    assert value.data_quality is DataQuality.CONFLICT and value.conflicting_sources
    with pytest.raises(ValidationError, match="CONFLICT"):
        tokenomics(conflicting_sources=("a", "b"))


def test_source_reliability_is_fact_category_specific():
    assert SourceReliabilityCategory.PROJECT_OFFICIAL != SourceReliabilityCategory.BLOCKCHAIN_NATIVE
