from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from monster.agents.models import (
    EvidenceKind,
    EvidenceLayer,
    KnowledgeMode,
    RunStatus,
)
from monster.agents.provider import DeterministicAgentModelProvider, DisabledProvider
from monster.agents.repository import InMemoryAgentResearchRepository
from monster.agents.sandbox import AgentSandbox
from monster.agents.temporal import TemporalFirewall, TemporalRejectionReason

from tests.agents.helpers import T, bundle, item


def _reason(value) -> tuple[str, ...]:
    return TemporalFirewall().validate(value).rejection_reasons


@pytest.mark.parametrize(
    ("kind", "attributes"),
    [
        (EvidenceKind.MARKET, {"closed_at": T + timedelta(seconds=1)}),
        (EvidenceKind.REGIME, {"input_available_at": T + timedelta(microseconds=1)}),
        (EvidenceKind.SHOCK, {"inputs": [{"available_at": T + timedelta(seconds=1)}]}),
        (
            EvidenceKind.CROSS_EXCHANGE,
            {"venues": {"binance": {"venue_observed_at": T}, "bybit": {"venue_observed_at": T + timedelta(milliseconds=1)}}},
        ),
        (EvidenceKind.FEATURE, {"latest_dependency_at": T + timedelta(microseconds=1)}),
    ],
)
def test_derived_market_objects_reject_any_future_dependency(kind, attributes):
    value = bundle(item(kind, kind.value, attributes=attributes, occurred_at=T))
    decision = TemporalFirewall().validate(value)
    assert decision.valid is False
    assert TemporalRejectionReason.FUTURE_EVIDENCE_DETECTED.value in decision.rejection_reasons
    assert decision.evidence[0].evidence_available_at > T


def test_trade_one_millisecond_after_as_of_is_rejected():
    value = bundle(item(
        EvidenceKind.MARKET,
        "future-trade",
        known_at=T,
        occurred_at=T + timedelta(milliseconds=1),
    ))
    assert _reason(value) == (TemporalRejectionReason.FUTURE_EVIDENCE_DETECTED.value,)


def test_news_published_before_but_observed_after_is_rejected_live():
    value = bundle(
        item(
            EvidenceKind.EVENT,
            "late-observation",
            known_at=T - timedelta(minutes=5),
            occurred_at=T - timedelta(minutes=10),
            attributes={
                "published_at": T - timedelta(minutes=5),
                "observed_at": T + timedelta(seconds=1),
            },
        ),
        mode=KnowledgeMode.LIVE_KNOWLEDGE,
    )
    assert _reason(value) == (TemporalRejectionReason.FUTURE_EVIDENCE_DETECTED.value,)


def test_news_observed_at_boundary_is_allowed_live():
    value = bundle(
        item(
            EvidenceKind.EVENT,
            "known-news",
            known_at=T,
            occurred_at=T - timedelta(minutes=1),
            attributes={"published_at": T - timedelta(minutes=2), "observed_at": T},
        ),
        mode=KnowledgeMode.LIVE_KNOWLEDGE,
    )
    assert TemporalFirewall().validate(value).valid is True


def test_retrospective_mode_uses_published_time_but_remains_explicit():
    value = bundle(item(
        EvidenceKind.EVENT,
        "historical-news",
        known_at=T + timedelta(hours=1),
        occurred_at=T - timedelta(minutes=1),
        attributes={
            "published_at": T - timedelta(minutes=2),
            "observed_at": T + timedelta(hours=1),
        },
    ))
    decision = TemporalFirewall().validate(value)
    assert value.knowledge_mode is KnowledgeMode.RETROSPECTIVE_RESEARCH
    assert decision.valid is True
    assert decision.evidence[0].evidence_available_at == T - timedelta(minutes=1)


@pytest.mark.parametrize(
    ("kind", "attributes"),
    [
        (EvidenceKind.TRADE_OUTCOME, {}),
        (EvidenceKind.PNL, {"realized_pnl": "10"}),
        (EvidenceKind.MAE_MFE, {"mae": -0.01, "mfe": 0.02}),
        (EvidenceKind.BENCHMARK, {"benchmark_return": 0.03}),
        (EvidenceKind.AUTOPSY_RESULT, {"autopsy_result": "LATE_ENTRY"}),
        (EvidenceKind.MARKET, {"exit_price": "100", "exit_time": T}),
    ],
)
def test_post_decision_outcomes_cannot_enter_agent_graph(kind, attributes):
    value = bundle(item(kind, kind.value, attributes=attributes, layer=EvidenceLayer.POST_DECISION_OUTCOME))
    assert _reason(value) == (TemporalRejectionReason.POST_DECISION_OUTCOME_DETECTED.value,)


def test_agents_cannot_request_a_different_as_of_through_bundle_contract():
    value = bundle()
    payload = value.model_dump()
    payload["as_of"] = T + timedelta(seconds=1)
    with pytest.raises(ValidationError, match="as_of must equal analysis_time"):
        type(value)(**payload)


def test_restart_backfill_provenance_remains_rejected_in_live_mode():
    backfilled = item(
        EvidenceKind.EVENT,
        "restored",
        backfilled=True,
        attributes={"observed_at": T},
    )
    restored = backfilled.model_copy()
    value = bundle(restored, mode=KnowledgeMode.LIVE_KNOWLEDGE)
    assert restored.backfilled is True
    assert _reason(value) == (TemporalRejectionReason.BACKFILLED_NOT_LIVE.value,)


def test_live_external_evidence_requires_explicit_observed_at():
    value = bundle(
        item(EvidenceKind.EVENT, "missing-observed-at"),
        mode=KnowledgeMode.LIVE_KNOWLEDGE,
    )
    assert _reason(value) == (TemporalRejectionReason.TEMPORAL_METADATA_INVALID.value,)


def test_timezone_normalizes_to_utc_and_preserves_subsecond_precision():
    local = datetime(2026, 8, 11, 15, 0, 0, 123456, tzinfo=timezone(timedelta(hours=3)))
    value = bundle(item(EvidenceKind.MARKET, "tz", known_at=local, occurred_at=local), at=T + timedelta(microseconds=123456))
    evidence = value.evidence[0]
    assert evidence.known_at == datetime(2026, 8, 11, 12, 0, 0, 123456, tzinfo=UTC)
    assert TemporalFirewall().validate(value).valid is True


@pytest.mark.asyncio
async def test_mixed_past_future_bundle_rejects_whole_run_before_provider_call():
    repository = InMemoryAgentResearchRepository()
    provider = DeterministicAgentModelProvider()
    value = bundle(
        item(EvidenceKind.MARKET, "past", occurred_at=T),
        item(EvidenceKind.MARKET, "future", occurred_at=T + timedelta(microseconds=1)),
    )
    result = await AgentSandbox(provider, repository).run(value)
    assert result.run.status is RunStatus.REJECTED_FUTURE_EVIDENCE
    assert result.opinions == ()
    assert result.run.usage.requests == 0
    assert provider.calls == []
    assert "BUNDLE_REJECTED_FUTURE_EVIDENCE" in result.run.error_metadata
    temporal_audit = [event for event in repository.audit.values() if event.event_type == "TEMPORAL_EVIDENCE_VALIDATED"]
    assert len(temporal_audit) == 2
    assert {event.detail["validation_result"] for event in temporal_audit} == {"ACCEPTED", "REJECTED"}
    for event in temporal_audit:
        assert {
            "bundle_id", "as_of", "evidence_id", "evidence_type",
            "evidence_available_at", "validation_result", "rejection_reason",
            "temporal_policy_version", "temporal_policy_fingerprint", "created_at",
        } <= event.detail.keys()


@pytest.mark.asyncio
async def test_disabled_provider_is_explicit_zero_call_zero_cost_terminal_state():
    provider = DisabledProvider()
    result = await AgentSandbox(provider).run(bundle(item(EvidenceKind.MARKET, "past")))
    assert result.run.status is RunStatus.PROVIDER_DISABLED
    assert result.run.usage.requests == 0
    assert result.run.usage.estimated_cost == "0"
    assert provider.calls == 0


def test_tampered_sealed_item_or_bundle_fails_integrity_validation():
    original = bundle(item(EvidenceKind.MARKET, "past"))
    tampered_item = original.evidence[0].model_copy(update={"known_at": T + timedelta(seconds=1)})
    tampered = original.model_copy(update={"evidence": (tampered_item,)})
    decision = TemporalFirewall().validate(tampered)
    assert decision.valid is False
    assert TemporalRejectionReason.BUNDLE_INTEGRITY_INVALID.value in decision.rejection_reasons


@pytest.mark.asyncio
async def test_past_only_bundle_still_completes_normally():
    provider = DeterministicAgentModelProvider()
    result = await AgentSandbox(provider).run(bundle(item(EvidenceKind.MARKET, "past", stance="BULL")))
    assert result.run.status is RunStatus.COMPLETED
    assert len(provider.calls) == 6
