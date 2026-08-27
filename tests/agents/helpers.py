from __future__ import annotations

from datetime import UTC, datetime, timedelta

from monster.agents.evidence import AgentEvidenceBuilder, EvidenceLimits, make_evidence_item
from monster.agents.models import EvidenceKind, KnowledgeMode, ResearchMode


T = datetime(2026, 8, 11, 12, tzinfo=UTC)


def item(kind: EvidenceKind, identity: str, *, stance: str | None = None, **kwargs):
    attributes = dict(kwargs.pop("attributes", {}))
    if stance:
        attributes["stance"] = stance
    return make_evidence_item(
        kind, identity, known_at=kwargs.pop("known_at", T),
        occurred_at=kwargs.pop("occurred_at", T),
        summary=kwargs.pop("summary", identity), attributes=attributes, **kwargs,
    )


def bundle(*items, mode=KnowledgeMode.RETROSPECTIVE_RESEARCH, limits=None, at=T):
    return AgentEvidenceBuilder(limits).build(
        subject_type="SYNTHETIC", subject_id="fixture", subject="Synthetic evidence",
        symbol="BTC/USDT", analysis_time=at, analysis_mode=ResearchMode.SYNTHETIC,
        knowledge_mode=mode, items=items,
    )


def valid_output(request, *, evidence_ids=None, summary="bounded opinion"):
    refs = list(evidence_ids if evidence_ids is not None else request.available_evidence_ids[:1])
    return {
        "status": "SUCCEEDED",
        "summary": summary,
        "claims": [{"text": summary, "evidence_ids": refs, "classification": "SUPPORTED"}],
        "evidence_for_ids": refs,
        "evidence_against_ids": [],
        "missing_evidence": [], "uncertainties": ["bounded"],
        "invalidation_conditions": [], "contradictions": [],
        "strength": "MODERATE", "coordinator_state": None, "skeptic_flags": [],
    }

