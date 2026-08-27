from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping

from monster.common.fingerprint import fingerprint


class SchemaCompatibilityClass(StrEnum):
    FINANCIAL_STATE_INCOMPATIBLE = "FINANCIAL_STATE_INCOMPATIBLE_SCHEMA_CHANGE"
    NON_FINANCIAL_ADDITIVE = "NON_FINANCIAL_ADDITIVE_COMPATIBLE_SCHEMA_CHANGE"


class AffectedDomain(StrEnum):
    AGENT_SANDBOX_ONLY = "AGENT_SANDBOX_ONLY"
    RESEARCH_UNIVERSE_ONLY = "RESEARCH_UNIVERSE_ONLY"
    CONTINUOUS_RESEARCH_EVIDENCE_ONLY = "CONTINUOUS_RESEARCH_EVIDENCE_ONLY"
    ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY = "ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY"
    FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY = "FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY"
    FINANCIAL_RUNTIME = "FINANCIAL_RUNTIME"


FINANCIAL_RUNTIME_DOMAINS = (
    "ACCOUNT",
    "LEDGER",
    "FILLS",
    "POSITIONS",
    "PAPER",
    "RISK",
    "DECISION",
    "SCANNER",
    "FEATURES",
    "EXECUTION",
    "BASELINE_V1",
    "FORWARD_VALIDATION",
)

_REQUIRED_COMPONENTS = (
    "feature",
    "scanner",
    "decision",
    "risk",
    "execution",
    "regime",
    "shock",
    "causal_protocol",
    "experience_taxonomy",
    "diagnostic",
    "intelligence_processing",
    "source_registry",
    "baseline",
    "all",
)


@dataclass(frozen=True)
class MigrationCompatibility:
    from_revision: str
    to_revision: str
    compatibility_class: SchemaCompatibilityClass
    affected_domains: tuple[AffectedDomain, ...]
    reason: str
    added_relations: tuple[str, ...]
    added_columns: tuple[str, ...]
    modified_relations: tuple[str, ...]
    removed_relations: tuple[str, ...]
    preserved_financial_domains: tuple[str, ...]
    financial_runtime_compatible: bool
    manifest_fingerprint: str

    @classmethod
    def build(
        cls,
        *,
        from_revision: str,
        to_revision: str,
        compatibility_class: SchemaCompatibilityClass,
        affected_domains: tuple[AffectedDomain, ...],
        reason: str,
        added_relations: tuple[str, ...] = (),
        added_columns: tuple[str, ...] = (),
        modified_relations: tuple[str, ...] = (),
        removed_relations: tuple[str, ...] = (),
        preserved_financial_domains: tuple[str, ...] = FINANCIAL_RUNTIME_DOMAINS,
        financial_runtime_compatible: bool = False,
    ) -> MigrationCompatibility:
        values = {
            "from_revision": from_revision,
            "to_revision": to_revision,
            "compatibility_class": compatibility_class.value,
            "affected_domains": [item.value for item in affected_domains],
            "reason": reason,
            "added_relations": list(added_relations),
            "added_columns": list(added_columns),
            "modified_relations": list(modified_relations),
            "removed_relations": list(removed_relations),
            "preserved_financial_domains": list(preserved_financial_domains),
            "financial_runtime_compatible": financial_runtime_compatible,
        }
        return cls(
            from_revision=from_revision,
            to_revision=to_revision,
            compatibility_class=compatibility_class,
            affected_domains=affected_domains,
            reason=reason,
            added_relations=added_relations,
            added_columns=added_columns,
            modified_relations=modified_relations,
            removed_relations=removed_relations,
            preserved_financial_domains=preserved_financial_domains,
            financial_runtime_compatible=financial_runtime_compatible,
            manifest_fingerprint=fingerprint(values),
        )

    def fingerprint_is_valid(self) -> bool:
        values = {
            "from_revision": self.from_revision,
            "to_revision": self.to_revision,
            "compatibility_class": self.compatibility_class.value,
            "affected_domains": [item.value for item in self.affected_domains],
            "reason": self.reason,
            "added_relations": list(self.added_relations),
            "added_columns": list(self.added_columns),
            "modified_relations": list(self.modified_relations),
            "removed_relations": list(self.removed_relations),
            "preserved_financial_domains": list(self.preserved_financial_domains),
            "financial_runtime_compatible": self.financial_runtime_compatible,
        }
        return self.manifest_fingerprint == fingerprint(values)


@dataclass(frozen=True)
class ActiveForwardFingerprintEvidence:
    experiment_id: str
    experiment_fingerprint: str
    payload_fingerprint: str
    financial_config_fingerprint: str
    component_fingerprints: Mapping[str, str]


@dataclass(frozen=True)
class RuntimeCompatibilityEvidence:
    financial_config_fingerprint: str
    component_fingerprints: Mapping[str, str]
    active_forward_experiments: tuple[ActiveForwardFingerprintEvidence, ...] = ()


@dataclass(frozen=True)
class SchemaCompatibilityDecision:
    compatible: bool
    reason: str | None
    transition: MigrationCompatibility | None = None


APPROVED_MIGRATIONS = (
    MigrationCompatibility.build(
        from_revision="20260811_0019",
        to_revision="20260812_0020",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.AGENT_SANDBOX_ONLY,),
        reason=(
            "Phase 9.0A adds immutable downstream agent-sandbox research, opinion, "
            "conclusion, and audit storage only"
        ),
        added_relations=(
            "agent_research_runs",
            "agent_opinions",
            "agent_conclusions",
            "agent_audit_events",
        ),
        modified_relations=(),
        removed_relations=(),
        financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260812_0020",
        to_revision="20260817_0021",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.RESEARCH_UNIVERSE_ONLY,),
        reason="Phase 9.1 adds append-only downstream point-in-time research universe evidence only",
        added_relations=(
            "universe_assets", "universe_venue_instruments",
            "universe_lifecycle_events", "universe_symbol_history",
        ),
        modified_relations=(), removed_relations=(),
        financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260817_0021", to_revision="20260818_0022",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.CONTINUOUS_RESEARCH_EVIDENCE_ONLY,),
        reason="Phase 9.4.1 adds append-only downstream continuous research evidence only",
        added_relations=("research_timeframe_candles", "research_market_snapshots",
                         "research_symbol_snapshots", "research_collector_events"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260818_0022", to_revision="20260818_0023",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.CONTINUOUS_RESEARCH_EVIDENCE_ONLY,),
        reason="Add compact coverage query columns to the new research-only symbol table",
        added_columns=("research_symbol_snapshots.coverage_flags",
                       "research_symbol_snapshots.quality_flags",
                       "research_symbol_snapshots.provenance_breakdown"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260817_0021", to_revision="20260818_0023",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.CONTINUOUS_RESEARCH_EVIDENCE_ONLY,),
        reason="Composite Phase 9.4.1 research tables plus compact coverage projection",
        added_relations=("research_timeframe_candles", "research_market_snapshots",
                         "research_symbol_snapshots", "research_collector_events"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260818_0023", to_revision="20260820_0024",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY,),
        reason=("Phase 9.5 adds compact append-only downstream on-chain, event, "
                "influence, whitepaper, tokenomics, and source-audit research storage only"),
        added_relations=("research_intelligence_evidence", "research_entity_mappings",
                         "research_influence_entities", "research_project_documents",
                         "research_source_audits"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260820_0024", to_revision="20260821_0025",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY,),
        reason=("Phase 9.5.1 adds append-only downstream forward-integrity, pump, "
                "missed-opportunity, and decision-quality evidence only"),
        added_relations=("research_forward_trial_events", "research_forward_n_checkpoints",
                         "research_pump_events", "research_missed_opportunities",
                         "research_decision_quality"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
    MigrationCompatibility.build(
        from_revision="20260818_0023", to_revision="20260821_0025",
        compatibility_class=SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE,
        affected_domains=(AffectedDomain.FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY,),
        reason=("Composite Phase 9.5 intelligence plus Phase 9.5.1 append-only "
                "integrity and shadow-quality research storage"),
        added_relations=("research_intelligence_evidence", "research_entity_mappings",
                         "research_influence_entities", "research_project_documents",
                         "research_source_audits", "research_forward_trial_events",
                         "research_forward_n_checkpoints", "research_pump_events",
                         "research_missed_opportunities", "research_decision_quality"),
        modified_relations=(), removed_relations=(), financial_runtime_compatible=True,
    ),
)


class SchemaCompatibilityPolicy:
    """Fail-closed policy for automatic runtime startup across schema revisions."""

    def __init__(
        self,
        migrations: tuple[MigrationCompatibility, ...] = APPROVED_MIGRATIONS,
    ) -> None:
        self._migrations = {
            (item.from_revision, item.to_revision): item for item in migrations
        }

    def evaluate(
        self,
        from_revision: str | None,
        to_revision: str | None,
        evidence: RuntimeCompatibilityEvidence | None,
    ) -> SchemaCompatibilityDecision:
        if from_revision == to_revision:
            return SchemaCompatibilityDecision(True, None)
        if not from_revision or not to_revision:
            return SchemaCompatibilityDecision(False, "schema_revision_mismatch")
        transition = self._migrations.get((from_revision, to_revision))
        if transition is None:
            return SchemaCompatibilityDecision(False, "schema_revision_mismatch")
        if not transition.fingerprint_is_valid():
            return SchemaCompatibilityDecision(
                False, "schema_compatibility_manifest_fingerprint_mismatch", transition
            )
        expected_prefixes = {
            (AffectedDomain.AGENT_SANDBOX_ONLY,): "agent_",
            (AffectedDomain.RESEARCH_UNIVERSE_ONLY,): "universe_",
            (AffectedDomain.CONTINUOUS_RESEARCH_EVIDENCE_ONLY,): "research_",
            (AffectedDomain.ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY,): "research_",
            (AffectedDomain.FORWARD_INTEGRITY_PUMP_QUALITY_RESEARCH_ONLY,): "research_",
        }
        relation_prefix = expected_prefixes.get(transition.affected_domains)
        if (
            transition.compatibility_class
            is not SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE
            or not transition.financial_runtime_compatible
            or relation_prefix is None
            or transition.modified_relations
            or transition.removed_relations
            or transition.preserved_financial_domains != FINANCIAL_RUNTIME_DOMAINS
            or not (transition.added_relations or transition.added_columns)
            or any(not name.startswith(relation_prefix) for name in transition.added_relations)
            or any(not name.startswith(relation_prefix) for name in transition.added_columns)
        ):
            return SchemaCompatibilityDecision(
                False, "financial_state_incompatible_schema_change", transition
            )
        evidence_reason = self._validate_evidence(evidence)
        return SchemaCompatibilityDecision(
            evidence_reason is None, evidence_reason, transition
        )

    @staticmethod
    def _validate_evidence(
        evidence: RuntimeCompatibilityEvidence | None,
    ) -> str | None:
        if evidence is None:
            return "financial_compatibility_evidence_missing"
        components = evidence.component_fingerprints
        if any(not components.get(key) for key in _REQUIRED_COMPONENTS):
            return "financial_compatibility_evidence_incomplete"
        if evidence.financial_config_fingerprint != components["all"]:
            return "financial_fingerprint_mismatch"
        if not evidence.active_forward_experiments:
            return "active_forward_compatibility_evidence_missing"
        for experiment in evidence.active_forward_experiments:
            if experiment.experiment_fingerprint != experiment.payload_fingerprint:
                return "active_forward_fingerprint_mismatch"
            if experiment.financial_config_fingerprint != evidence.financial_config_fingerprint:
                return "active_forward_financial_config_fingerprint_mismatch"
            if any(
                experiment.component_fingerprints.get(key) != components[key]
                for key in _REQUIRED_COMPONENTS
                if key != "all"
            ):
                return "active_forward_component_fingerprint_mismatch"
        return None
