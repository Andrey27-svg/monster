from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.research_evidence.models import (
    ComponentName, EvidenceComponent, EvidenceProvenance, FULL_REQUIRED_COMPONENTS,
    KnowledgeMode, MarketResearchSnapshot, ResearchEvidenceSnapshot, SnapshotState,
)


POLICY_VERSION = "continuous-research-evidence-policy-v1"
THRESHOLD_VERSION = "continuous-research-evidence-thresholds-v1"
BUILDER_VERSION = "continuous-research-evidence-builder-v1"


STRATEGY_REQUIREMENT_PROFILES: dict[str, frozenset[ComponentName]] = {
    "FULL_MONSTER_RESEARCH": FULL_REQUIRED_COMPONENTS,
    "LEVERAGE_BUILDUP": frozenset({ComponentName.SPOT, ComponentName.OPEN_INTEREST,
        ComponentName.FUNDING, ComponentName.BASIS, ComponentName.MTF_1H,
        ComponentName.MTF_4H, ComponentName.BREADTH}),
    "PULLBACK_RISK_ON": frozenset({ComponentName.SPOT, ComponentName.MTF_5M,
        ComponentName.MTF_15M, ComponentName.MTF_1H, ComponentName.MTF_4H,
        ComponentName.BREADTH, ComponentName.RELATIVE_STRENGTH}),
    "CROWDING_FILTER": frozenset({ComponentName.SPOT, ComponentName.FUNDING,
        ComponentName.OPEN_INTEREST, ComponentName.BASIS, ComponentName.BREADTH}),
    "DELEVERAGING": frozenset({ComponentName.SPOT, ComponentName.OPEN_INTEREST,
        ComponentName.FUNDING, ComponentName.MTF_15M, ComponentName.MTF_1H,
        ComponentName.BREADTH}),
    "BROAD_PARTICIPATION": frozenset({ComponentName.SPOT, ComponentName.MTF_1H,
        ComponentName.MTF_4H, ComponentName.BREADTH, ComponentName.RELATIVE_STRENGTH,
        ComponentName.LEADERSHIP}),
    "RELATIVE_STRENGTH_DERIVATIVES": frozenset({ComponentName.SPOT,
        ComponentName.OPEN_INTEREST, ComponentName.FUNDING, ComponentName.BASIS,
        ComponentName.MTF_1H, ComponentName.RELATIVE_STRENGTH}),
}


def component_available(component: EvidenceComponent | None, as_of: datetime) -> bool:
    return bool(component and component.evidence_available_at <= as_of and
                component.observed_at <= as_of and not component.stale and
                component.quality_valid)


class ResearchSnapshotBuilder:
    def __init__(self, *, policy_version: str = POLICY_VERSION,
                 threshold_version: str = THRESHOLD_VERSION,
                 builder_version: str = BUILDER_VERSION) -> None:
        self.policy_version = policy_version
        self.threshold_version = threshold_version
        self.builder_version = builder_version

    def build_market(self, *, as_of: datetime, recorded_at: datetime,
                     components: dict[ComponentName, EvidenceComponent]) -> MarketResearchSnapshot:
        current = as_of.astimezone(UTC)
        selected = {key.value: value for key, value in components.items()
                    if value.evidence_available_at <= current and value.observed_at <= current}
        required = {ComponentName.BREADTH.value, ComponentName.STABLECOINS.value}
        flags = {name: component_available(selected.get(name), current) for name in required}
        state = SnapshotState.COMPLETE if all(flags.values()) else (
            SnapshotState.PARTIAL if selected else SnapshotState.INSUFFICIENT_DATA)
        semantic = dict(as_of=current, recorded_at=recorded_at.astimezone(UTC), state=state,
            components=selected, policy_version=self.policy_version,
            threshold_version=self.threshold_version, builder_version=self.builder_version,
            component_fingerprints={key: value.fingerprint for key, value in sorted(selected.items())})
        final = fingerprint({key: value for key, value in semantic.items() if key != "recorded_at"})
        return MarketResearchSnapshot(snapshot_id=f"market-{final}", **semantic, fingerprint=final)

    def build(self, *, symbol: Symbol, as_of: datetime, recorded_at: datetime,
              market_snapshot_id: str,
              components: dict[ComponentName, EvidenceComponent]) -> ResearchEvidenceSnapshot:
        current = as_of.astimezone(UTC)
        future = [key.value for key, value in components.items()
                  if value.evidence_available_at > current or value.observed_at > current]
        selected = {key.value: value for key, value in components.items() if key.value not in future}
        flags = {key.value: component_available(components.get(key), current)
                 for key in FULL_REQUIRED_COMPONENTS}
        available = sum(flags.values())
        state = (SnapshotState.COMPLETE if available == len(flags) else
                 SnapshotState.PARTIAL if flags[ComponentName.SPOT.value] else
                 SnapshotState.INSUFFICIENT_DATA)
        counts = Counter(value.provenance.value for value in selected.values())
        knowledge = (KnowledgeMode.LIVE_RESEARCH_EVIDENCE
                     if counts and set(counts) == {EvidenceProvenance.LIVE_OBSERVED.value}
                     else KnowledgeMode.HISTORICAL_RESEARCH_EVIDENCE)
        quality = tuple(sorted({
            *(f"MISSING:{key}" for key, value in flags.items() if not value),
            *(f"FUTURE_REJECTED:{key}" for key in future),
            *(f"STALE:{key.value}" for key, value in components.items() if value.stale),
            *(f"QUALITY_INVALID:{key.value}" for key, value in components.items() if not value.quality_valid),
        }))
        semantic = dict(market_snapshot_id=market_snapshot_id, symbol=symbol,
            as_of=current, recorded_at=recorded_at.astimezone(UTC), state=state,
            knowledge_mode=knowledge, components=selected, coverage_flags=flags,
            quality_flags=quality, provenance_breakdown=dict(sorted(counts.items())),
            policy_version=self.policy_version, threshold_version=self.threshold_version,
            builder_version=self.builder_version,
            component_fingerprints={key: value.fingerprint for key, value in sorted(selected.items())})
        final = fingerprint({key: value for key, value in semantic.items() if key != "recorded_at"})
        return ResearchEvidenceSnapshot(snapshot_id=f"symbol-{final}", **semantic, fingerprint=final)


def profile_evaluable(snapshot: ResearchEvidenceSnapshot, profile: str) -> bool:
    required = STRATEGY_REQUIREMENT_PROFILES[profile]
    return all(snapshot.coverage_flags.get(item.value, False) for item in required)
