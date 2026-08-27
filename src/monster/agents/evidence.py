from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Iterable

from monster.agents.models import (
    EvidenceLayer,
    EvidenceItem,
    EvidenceKind,
    KnowledgeMode,
    PreparedEvidenceBundle,
    ResearchMode,
    TEMPORAL_POLICY_VERSION,
)
from monster.autopsy.models import TradeAutopsy
from monster.common.fingerprint import canonical_value, fingerprint


@dataclass(frozen=True)
class EvidenceLimits:
    max_total_items: int = 150
    max_market_items: int = 80
    max_event_items: int = 20
    max_claim_items: int = 40
    max_source_items: int = 20
    max_untrusted_excerpts: int = 10
    max_excerpt_chars: int = 500
    max_serialized_bytes: int = 65_536
    max_estimated_tokens: int = 16_384

    def __post_init__(self) -> None:
        if not 1 <= self.max_total_items <= 500:
            raise ValueError("max_total_items must be between 1 and 500")
        if not 1_024 <= self.max_serialized_bytes <= 1_000_000:
            raise ValueError("max_serialized_bytes outside safe bounds")
        if not 256 <= self.max_estimated_tokens <= 250_000:
            raise ValueError("max_estimated_tokens outside safe bounds")


def _evidence_id(kind: EvidenceKind, source_object_id: str, value: Any) -> str:
    suffix = fingerprint({"kind": kind, "source": source_object_id, "value": value})[:12].upper()
    return f"EVD-{kind.value}-{suffix}"


def make_evidence_item(
    kind: EvidenceKind,
    source_object_id: str,
    *,
    known_at: datetime,
    layer: EvidenceLayer = EvidenceLayer.PRE_DECISION,
    summary: str,
    occurred_at: datetime | None = None,
    attributes: dict[str, Any] | None = None,
    untrusted_source_content: str | None = None,
    backfilled: bool = False,
    independent_origin_id: str | None = None,
    priority: int = 0,
) -> EvidenceItem:
    if known_at.tzinfo is None or known_at.utcoffset() is None:
        raise ValueError("agent timestamps must be timezone-aware")
    known_at = known_at.astimezone(UTC)
    if occurred_at is not None:
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise ValueError("agent timestamps must be timezone-aware")
        occurred_at = occurred_at.astimezone(UTC)
    semantic = {
        "source_object_id": source_object_id,
        "known_at": known_at,
        "layer": layer,
        "occurred_at": occurred_at,
        "summary": summary,
        "attributes": attributes or {},
        "untrusted_source_content": untrusted_source_content,
        "backfilled": backfilled,
        "independent_origin_id": independent_origin_id,
        "priority": priority,
    }
    return EvidenceItem(
        evidence_id=_evidence_id(kind, source_object_id, semantic),
        kind=kind,
        source_object_id=source_object_id,
        occurred_at=occurred_at,
        known_at=known_at,
        layer=layer,
        summary=summary,
        attributes=attributes or {},
        untrusted_source_content=untrusted_source_content,
        backfilled=backfilled,
        independent_origin_id=independent_origin_id,
        priority=priority,
        fingerprint=fingerprint({"kind": kind, **semantic}),
    )


def _with_bounded_excerpt(
    item: EvidenceItem, value: str | None
) -> EvidenceItem:
    """Return a newly sealed item instead of mutating fingerprinted evidence."""
    return make_evidence_item(
        item.kind,
        item.source_object_id,
        known_at=item.known_at,
        layer=item.layer,
        summary=item.summary,
        occurred_at=item.occurred_at,
        attributes=item.attributes,
        untrusted_source_content=value,
        backfilled=item.backfilled,
        independent_origin_id=item.independent_origin_id,
        priority=item.priority,
    )


class AgentEvidenceBuilder:
    """The only adapter allowed to turn application data into model-visible data."""

    _MARKET_KINDS = {
        EvidenceKind.MARKET,
        EvidenceKind.FEATURE,
        EvidenceKind.SCANNER,
        EvidenceKind.REGIME,
        EvidenceKind.SHOCK,
        EvidenceKind.CROSS_EXCHANGE,
    }

    def __init__(self, limits: EvidenceLimits | None = None) -> None:
        self.limits = limits or EvidenceLimits()

    def build(
        self,
        *,
        subject_type: str,
        subject_id: str,
        subject: str,
        symbol: str | None,
        analysis_time: datetime,
        analysis_mode: ResearchMode,
        knowledge_mode: KnowledgeMode,
        items: Iterable[EvidenceItem],
        coverage_limitations: Iterable[str] = (),
    ) -> PreparedEvidenceBundle:
        if analysis_time.tzinfo is None or analysis_time.utcoffset() is None:
            raise ValueError("agent timestamps must be timezone-aware")
        analysis_time = analysis_time.astimezone(UTC)
        # Stable ordering and IDs make selection independent of repository row order.
        unique = {item.evidence_id: item for item in items}
        ordered = sorted(
            unique.values(),
            key=lambda item: (-item.priority, item.kind.value, item.known_at, item.evidence_id),
        )
        notes: list[str] = []
        visible: list[EvidenceItem] = []
        counts: dict[str, int] = {}
        excerpts = 0
        truncated = False
        for item in ordered:
            # Temporal violations are intentionally retained. The centralized
            # firewall rejects the complete sealed bundle and records the
            # attempted leakage before any provider call.
            if knowledge_mode is KnowledgeMode.MARKET_ONLY and item.kind in {
                EvidenceKind.EVENT, EvidenceKind.CLAIM, EvidenceKind.SOURCE
            }:
                notes.append(f"excluded_external_market_only:{item.evidence_id}")
                continue
            limit = self.limits.max_total_items
            if item.kind in self._MARKET_KINDS:
                limit = self.limits.max_market_items
                key = "market"
            elif item.kind is EvidenceKind.EVENT:
                limit, key = self.limits.max_event_items, "event"
            elif item.kind is EvidenceKind.CLAIM:
                limit, key = self.limits.max_claim_items, "claim"
            elif item.kind is EvidenceKind.SOURCE:
                limit, key = self.limits.max_source_items, "source"
            else:
                key = "other"
            if counts.get(key, 0) >= limit or len(visible) >= self.limits.max_total_items:
                truncated = True
                continue
            if item.untrusted_source_content is not None:
                if excerpts >= self.limits.max_untrusted_excerpts:
                    item = _with_bounded_excerpt(item, None)
                    truncated = True
                else:
                    excerpts += 1
                    bounded = item.untrusted_source_content[: self.limits.max_excerpt_chars]
                    if bounded != item.untrusted_source_content:
                        item = _with_bounded_excerpt(item, bounded)
                        truncated = True
            candidate = visible + [item]
            raw = self._serialize_evidence(candidate)
            if len(raw) > self.limits.max_serialized_bytes or (len(raw) + 3) // 4 > self.limits.max_estimated_tokens:
                truncated = True
                continue
            visible.append(item)
            counts[key] = counts.get(key, 0) + 1
        raw = self._serialize_evidence(visible)
        estimated_tokens = (len(raw) + 3) // 4
        if truncated:
            notes.append("deterministic_bundle_limit_applied")
        semantic = {
            "subject_type": subject_type,
            "subject_id": subject_id,
            "subject": subject,
            "symbol": symbol,
            "analysis_time": analysis_time,
            "as_of": analysis_time,
            "analysis_mode": analysis_mode,
            "knowledge_mode": knowledge_mode,
            "sealed": True,
            "temporal_policy_version": TEMPORAL_POLICY_VERSION,
            "capabilities": [
                "READ_BOUNDED_EVIDENCE",
                "WRITE_AGENT_OPINION",
                "WRITE_RESEARCH_RUN",
            ],
            "coverage_limitations": sorted(set(coverage_limitations)),
            "selection_notes": notes,
            "truncated": truncated,
        }
        bundle_fingerprint = fingerprint({**semantic, "evidence": visible})
        return PreparedEvidenceBundle(
            bundle_id=f"BND-{bundle_fingerprint[:24]}",
            evidence=tuple(visible),
            evidence_ids=tuple(item.evidence_id for item in visible),
            estimated_tokens=estimated_tokens,
            serialized_bytes=len(raw),
            fingerprint=bundle_fingerprint,
            **semantic,
        )

    @staticmethod
    def _serialize_evidence(items: list[EvidenceItem]) -> bytes:
        return json.dumps(
            canonical_value(items),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    def from_autopsy(self, value: TradeAutopsy) -> PreparedEvidenceBundle:
        at = value.analysis_started_at
        items: list[EvidenceItem] = []
        thesis = value.thesis
        items.append(make_evidence_item(
            EvidenceKind.THESIS, f"thesis:{value.trade_id}", known_at=value.entry_time,
            occurred_at=value.entry_time, priority=100,
            summary="Frozen entry thesis and decision context.",
            attributes={
                "decision_reasons": thesis.decision_reason_codes,
                "scanner_score": thesis.scanner_score,
                "risk_status": thesis.risk_status,
                "missing_fields": thesis.missing_fields,
            },
        ))
        if thesis.feature_snapshot is not None:
            items.append(make_evidence_item(
                EvidenceKind.FEATURE, f"feature:{value.trade_id}", known_at=value.entry_time,
                occurred_at=value.entry_time, priority=90,
                summary="Feature snapshot available at entry.",
                attributes=thesis.feature_snapshot.model_dump(mode="json"),
            ))
        for index, window in enumerate(value.timeline.windows):
            items.append(make_evidence_item(
                EvidenceKind.MARKET, f"timeline:{value.trade_id}:{index}", known_at=window.end_time,
                occurred_at=window.end_time, priority=70 if not window.diagnostic_only else 30,
                summary=f"{window.phase.value} bounded market window.",
                attributes=window.model_dump(mode="json"),
            ))
        for index, hypothesis in enumerate(value.hypotheses):
            items.append(make_evidence_item(
                EvidenceKind.AUTOPSY_HYPOTHESIS,
                f"hypothesis:{value.autopsy_id}:{index}", known_at=at, priority=60,
                summary="Deterministic autopsy hypothesis; descriptive, not causal proof.",
                attributes={
                    "type": hypothesis.hypothesis_type.value,
                    "strength": hypothesis.strength.value,
                    "status": hypothesis.status.value,
                    "evidence_for": [item.model_dump(mode="json") for item in hypothesis.evidence_for],
                    "evidence_against": [item.model_dump(mode="json") for item in hypothesis.evidence_against],
                    "missing_evidence": hypothesis.missing_evidence,
                },
            ))
        for event_id in value.external_evidence.event_ids:
            timing = next((item for item in value.external_evidence.event_timings if item.event_id == event_id), None)
            known_at = timing.observed_time if timing else at
            items.append(make_evidence_item(
                EvidenceKind.EVENT, f"event:{event_id}", known_at=known_at,
                occurred_at=(timing.event_time if timing else None), priority=80,
                summary="Bounded external event reference from autopsy evidence.",
                attributes=(timing.model_dump(mode="json") if timing else {"event_id": event_id}),
                backfilled=bool(timing and not timing.known_live),
            ))
        mode = {
            "LIVE_KNOWLEDGE": KnowledgeMode.LIVE_KNOWLEDGE,
            "RETROSPECTIVE_RESEARCH": KnowledgeMode.RETROSPECTIVE_RESEARCH,
            "MARKET_ONLY": KnowledgeMode.MARKET_ONLY,
        }[value.analysis_mode.value]
        return self.build(
            subject_type="TRADE_AUTOPSY",
            subject_id=value.trade_id,
            subject=f"Research autopsy evidence for {value.symbol.value} trade {value.trade_id}",
            symbol=value.symbol.value,
            analysis_time=at,
            analysis_mode=ResearchMode.RETROSPECTIVE_AUTOPSY,
            knowledge_mode=mode,
            items=items,
            coverage_limitations=value.quality.issues + value.uncertainties,
        )
