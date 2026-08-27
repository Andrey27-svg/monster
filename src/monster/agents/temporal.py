from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable, Mapping

from monster.agents.models import (
    EvidenceItem,
    EvidenceKind,
    EvidenceLayer,
    KnowledgeMode,
    PreparedEvidenceBundle,
    TEMPORAL_POLICY_VERSION,
)
from monster.common.fingerprint import canonical_value, fingerprint


class TemporalRejectionReason(StrEnum):
    FUTURE_EVIDENCE_DETECTED = "FUTURE_EVIDENCE_DETECTED"
    BACKFILLED_NOT_LIVE = "BACKFILLED_NOT_LIVE"
    POST_DECISION_OUTCOME_DETECTED = "POST_DECISION_OUTCOME_DETECTED"
    TEMPORAL_METADATA_INVALID = "TEMPORAL_METADATA_INVALID"
    BUNDLE_INTEGRITY_INVALID = "BUNDLE_INTEGRITY_INVALID"


@dataclass(frozen=True)
class TemporalEvidenceDecision:
    evidence_id: str
    evidence_type: str
    evidence_available_at: datetime
    valid: bool
    rejection_reason: str | None = None
    violating_path: str | None = None
    violating_time: datetime | None = None


@dataclass(frozen=True)
class TemporalBundleDecision:
    bundle_id: str
    as_of: datetime
    valid: bool
    evidence: tuple[TemporalEvidenceDecision, ...]
    rejection_reasons: tuple[str, ...] = ()


class TemporalIntegrityError(ValueError):
    def __init__(self, decision: TemporalBundleDecision) -> None:
        self.decision = decision
        super().__init__(
            "BUNDLE_REJECTED_TEMPORAL_INTEGRITY:"
            + ",".join(decision.rejection_reasons)
        )


_OUTCOME_KINDS = {
    EvidenceKind.TRADE_OUTCOME,
    EvidenceKind.PNL,
    EvidenceKind.MAE_MFE,
    EvidenceKind.BENCHMARK,
    EvidenceKind.AUTOPSY_RESULT,
}
_OUTCOME_KEYS = {
    "outcome",
    "trade_outcome",
    "realized_pnl",
    "realized_pnl_rub",
    "gross_pnl",
    "net_pnl",
    "pnl",
    "exit_price",
    "exit_time",
    "mae",
    "mfe",
    "benchmark_return",
    "autopsy_result",
    "outcome_quality",
}
_TEMPORAL_KEYS = {
    "available_at",
    "known_at",
    "observed_at",
    "closed_at",
    "close_time",
    "first_seen_at",
    "latest_dependency_at",
    "source_candle_close_time",
    "input_available_at",
    "venue_observed_at",
    "calculated_at",
}


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("temporal timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _utc(value)
    if isinstance(value, str):
        try:
            return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _walk(value: Any, path: str = "attributes") -> Iterable[tuple[str, str, Any]]:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            child = f"{path}.{key}"
            yield child, str(key).lower(), nested
            yield from _walk(nested, child)
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            yield from _walk(nested, f"{path}[{index}]")


def _item_integrity_valid(item: EvidenceItem) -> bool:
    semantic = {
        "source_object_id": item.source_object_id,
        "known_at": item.known_at,
        "layer": item.layer,
        "occurred_at": item.occurred_at,
        "summary": item.summary,
        "attributes": item.attributes,
        "untrusted_source_content": item.untrusted_source_content,
        "backfilled": item.backfilled,
        "independent_origin_id": item.independent_origin_id,
        "priority": item.priority,
    }
    suffix = fingerprint({
        "kind": item.kind,
        "source": item.source_object_id,
        "value": semantic,
    })[:12].upper()
    return (
        item.evidence_id == f"EVD-{item.kind.value}-{suffix}"
        and item.fingerprint == fingerprint({"kind": item.kind, **semantic})
    )


def _bundle_integrity_valid(bundle: PreparedEvidenceBundle) -> bool:
    semantic = {
        "subject_type": bundle.subject_type,
        "subject_id": bundle.subject_id,
        "subject": bundle.subject,
        "symbol": bundle.symbol,
        "analysis_time": bundle.analysis_time,
        "as_of": bundle.as_of,
        "analysis_mode": bundle.analysis_mode,
        "knowledge_mode": bundle.knowledge_mode,
        "sealed": bundle.sealed,
        "temporal_policy_version": bundle.temporal_policy_version,
        "capabilities": [item.value for item in bundle.capabilities],
        "coverage_limitations": list(bundle.coverage_limitations),
        "selection_notes": list(bundle.selection_notes),
        "truncated": bundle.truncated,
    }
    expected = fingerprint({**semantic, "evidence": list(bundle.evidence)})
    raw = json.dumps(
        canonical_value(list(bundle.evidence)),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return (
        all(_item_integrity_valid(item) for item in bundle.evidence)
        and bundle.fingerprint == expected
        and bundle.bundle_id == f"BND-{expected[:24]}"
        and bundle.serialized_bytes == len(raw)
        and bundle.estimated_tokens == (len(raw) + 3) // 4
    )


class TemporalFirewall:
    """Single fail-closed boundary before model-visible agent requests."""

    version = TEMPORAL_POLICY_VERSION
    config = {
        "inclusive_boundary": True,
        "live_external_availability": "observed_at",
        "retrospective_external_availability": "published_at",
        "reject_entire_bundle": True,
        "reject_backfilled_live": True,
        "pre_decision_outcome_isolation": True,
        "temporal_keys": sorted(_TEMPORAL_KEYS),
        "outcome_keys": sorted(_OUTCOME_KEYS),
    }
    policy_fingerprint = fingerprint({"version": version, "config": config})

    def validate(self, bundle: PreparedEvidenceBundle) -> TemporalBundleDecision:
        as_of = _utc(bundle.as_of or bundle.analysis_time)
        decisions = tuple(
            self._validate_item(item, as_of=as_of, mode=bundle.knowledge_mode)
            for item in bundle.evidence
        )
        reasons = list(dict.fromkeys(
            item.rejection_reason for item in decisions if item.rejection_reason
        ))
        if (
            not bundle.sealed
            or bundle.temporal_policy_version != self.version
            or not _bundle_integrity_valid(bundle)
        ):
            reasons.append(TemporalRejectionReason.BUNDLE_INTEGRITY_INVALID.value)
        return TemporalBundleDecision(
            bundle_id=bundle.bundle_id,
            as_of=as_of,
            valid=not reasons,
            evidence=decisions,
            rejection_reasons=tuple(dict.fromkeys(reasons)),
        )

    def require_valid(self, bundle: PreparedEvidenceBundle) -> TemporalBundleDecision:
        decision = self.validate(bundle)
        if not decision.valid:
            raise TemporalIntegrityError(decision)
        return decision

    def _validate_item(
        self,
        item: EvidenceItem,
        *,
        as_of: datetime,
        mode: KnowledgeMode,
    ) -> TemporalEvidenceDecision:
        available = _utc(item.known_at)
        external = item.kind in {EvidenceKind.EVENT, EvidenceKind.CLAIM, EvidenceKind.SOURCE}
        flattened = tuple(_walk(item.attributes))
        if external:
            preferred = "observed_at" if mode is KnowledgeMode.LIVE_KNOWLEDGE else "published_at"
            preferred_values = [
                value for _, key, value in flattened if key == preferred
            ]
            preferred_times = [_parse_time(value) for value in preferred_values]
            preferred_times = [value for value in preferred_times if value is not None]
            if mode is KnowledgeMode.LIVE_KNOWLEDGE and not preferred_times:
                return TemporalEvidenceDecision(
                    evidence_id=item.evidence_id,
                    evidence_type=item.kind.value,
                    evidence_available_at=available,
                    valid=False,
                    rejection_reason=TemporalRejectionReason.TEMPORAL_METADATA_INVALID.value,
                    violating_path="attributes.observed_at",
                )
            if preferred_times:
                available = max(preferred_times)
        candidates: list[tuple[str, datetime]] = [("known_at", available)]
        if item.occurred_at is not None:
            candidates.append(("occurred_at", _utc(item.occurred_at)))
        for path, key, value in flattened:
            if key not in _TEMPORAL_KEYS:
                continue
            if external and mode is KnowledgeMode.RETROSPECTIVE_RESEARCH and key == "observed_at":
                continue
            parsed = _parse_time(value)
            if parsed is None:
                if value is not None:
                    base = {
                        "evidence_id": item.evidence_id,
                        "evidence_type": item.kind.value,
                        "evidence_available_at": available,
                    }
                    return TemporalEvidenceDecision(
                        **base,
                        valid=False,
                        rejection_reason=TemporalRejectionReason.TEMPORAL_METADATA_INVALID.value,
                        violating_path=path,
                    )
                continue
            candidates.append((path, parsed))
        available = max(value for _, value in candidates)
        base = {
            "evidence_id": item.evidence_id,
            "evidence_type": item.kind.value,
            "evidence_available_at": available,
        }
        if item.layer is EvidenceLayer.POST_DECISION_OUTCOME or item.kind in _OUTCOME_KINDS:
            return TemporalEvidenceDecision(
                **base,
                valid=False,
                rejection_reason=TemporalRejectionReason.POST_DECISION_OUTCOME_DETECTED.value,
                violating_path="layer",
            )
        outcome_path = next(
            (path for path, key, _ in flattened if key in _OUTCOME_KEYS), None
        )
        if outcome_path is not None:
            return TemporalEvidenceDecision(
                **base,
                valid=False,
                rejection_reason=TemporalRejectionReason.POST_DECISION_OUTCOME_DETECTED.value,
                violating_path=outcome_path,
            )
        if mode is KnowledgeMode.LIVE_KNOWLEDGE and item.backfilled:
            return TemporalEvidenceDecision(
                **base,
                valid=False,
                rejection_reason=TemporalRejectionReason.BACKFILLED_NOT_LIVE.value,
                violating_path="backfilled",
            )
        violating = next(
            ((path, value) for path, value in candidates if value > as_of), None
        )
        if violating is not None:
            return TemporalEvidenceDecision(
                **base,
                valid=False,
                rejection_reason=TemporalRejectionReason.FUTURE_EVIDENCE_DETECTED.value,
                violating_path=violating[0],
                violating_time=violating[1],
            )
        return TemporalEvidenceDecision(**base, valid=True)
