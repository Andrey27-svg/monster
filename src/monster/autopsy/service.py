from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from decimal import Decimal

from monster.autopsy.analyzer import TradeAutopsyAnalyzer
from monster.autopsy.models import (
    AutopsyAuditEvent,
    AutopsyEvidenceBundle,
    AutopsyInput,
    EvidenceStrength,
    ExperienceRecord,
    ExperienceSummary,
    PrimaryAttribution,
    TradeAutopsy,
)
from monster.autopsy.repository import AutopsyRepository
from monster.common.fingerprint import fingerprint


_NAMESPACE = uuid.UUID("7881c05e-3ac6-4a23-9f2e-170fab3751fd")


class TradeAutopsyService:
    def __init__(self, repository: AutopsyRepository, analyzer: TradeAutopsyAnalyzer | None = None) -> None:
        self.repository = repository
        self.analyzer = analyzer or TradeAutopsyAnalyzer()

    async def analyze(self, value: AutopsyInput) -> tuple[TradeAutopsy, ExperienceRecord, AutopsyEvidenceBundle, bool]:
        candidate, _, _ = self.analyzer.analyze(value)
        existing = await self.repository.get_autopsy(candidate.autopsy_id)
        if existing is not None:
            experiences = await self.repository.list_experiences(limit=10_000)
            experience = next((item for item in experiences if item.autopsy_id == existing.autopsy_id), None)
            generated, generated_experience, bundle = self.analyzer.analyze(
                value, previous_revision_id=existing.previous_revision_id, revision=existing.revision
            )
            if generated.result_fingerprint != existing.result_fingerprint:
                raise ValueError("immutable autopsy identity conflict")
            if experience is None:
                await self.repository.save_experience(generated_experience)
                await self._audit(existing, "EXPERIENCE_RECORD_CREATED", {"experience_id": generated_experience.experience_id})
                await self._audit(existing, "AUTOPSY_COMPLETED", {"primary": existing.primary_attribution.value})
                experience = generated_experience
            return existing, experience, bundle, False
        previous = await self.repository.latest_for_logical(candidate.logical_autopsy_id)
        revision = previous.revision + 1 if previous is not None else 1
        autopsy, experience, bundle = self.analyzer.analyze(
            value,
            previous_revision_id=previous.autopsy_id if previous is not None else None,
            revision=revision,
        )
        await self._audit(autopsy, "AUTOPSY_STARTED", {"mode": autopsy.analysis_mode.value})
        if previous is not None:
            await self._audit(previous, "EVIDENCE_BECAME_STALE", {"new_revision_id": autopsy.autopsy_id})
            await self._audit(autopsy, "REVISION_CREATED", {"previous_revision_id": previous.autopsy_id})
        inserted = await self.repository.save_autopsy(autopsy)
        if inserted:
            for hypothesis in autopsy.hypotheses:
                await self._audit(autopsy, "HYPOTHESIS_CREATED", {"hypothesis": hypothesis.hypothesis_type.value, "fingerprint": hypothesis.fingerprint})
            await self.repository.save_experience(experience)
            await self._audit(autopsy, "EXPERIENCE_RECORD_CREATED", {"experience_id": experience.experience_id})
            await self._audit(autopsy, "AUTOPSY_COMPLETED", {"primary": autopsy.primary_attribution.value})
        return autopsy, experience, bundle, inserted

    async def _audit(self, autopsy: TradeAutopsy, event_type: str, detail: dict) -> None:
        payload = {
            "autopsy_id": autopsy.autopsy_id,
            "event_type": event_type,
            "occurred_at": autopsy.analysis_started_at,
            "detail": detail,
        }
        event = AutopsyAuditEvent(
            audit_id=str(uuid.uuid5(_NAMESPACE, fingerprint(payload))),
            autopsy_id=autopsy.autopsy_id,
            event_type=event_type,
            occurred_at=autopsy.analysis_started_at,
            detail=detail,
            fingerprint=fingerprint(payload),
        )
        await self.repository.append_audit(event)

    async def history(
        self,
        *,
        limit: int = 1000,
        symbol: str | None = None,
        win: bool | None = None,
        process_quality: str | None = None,
        attribution: str | None = None,
        mode: str | None = None,
        strength: str | None = None,
    ) -> list[TradeAutopsy]:
        values = await self.repository.list_autopsies(limit=10_000)
        if symbol:
            values = [item for item in values if item.symbol.value == symbol]
        if win is not None:
            values = [item for item in values if (item.execution_costs.net_pnl_rub > 0) is win]
        if process_quality:
            values = [item for item in values if item.process_quality.value == process_quality]
        if attribution:
            values = [item for item in values if item.primary_attribution.value == attribution]
        if mode:
            values = [item for item in values if item.analysis_mode.value == mode]
        if strength:
            values = [item for item in values if any(hyp.strength.value == strength for hyp in item.hypotheses)]
        return values[:limit]

    async def summary(self) -> ExperienceSummary:
        all_autopsies = await self.repository.list_autopsies(limit=10_000)
        latest_by_logical: dict[str, TradeAutopsy] = {}
        for item in all_autopsies:
            current = latest_by_logical.get(item.logical_autopsy_id)
            if current is None or (item.revision, item.autopsy_id) > (current.revision, current.autopsy_id):
                latest_by_logical[item.logical_autopsy_id] = item
        autopsies = {item.autopsy_id: item for item in latest_by_logical.values()}
        values = [
            item for item in await self.repository.list_experiences(limit=10_000)
            if item.autopsy_id in autopsies
        ]
        category_counts = Counter(label.value for item in values for label in item.labels)
        process_counts = Counter(item.process_quality.value for item in values)
        outcome_counts = Counter(item.outcome.value for item in values)
        attribution_counts = Counter(item.primary_attribution.value for item in values)
        pnl: dict[str, list[Decimal]] = defaultdict(list)
        for item in values:
            autopsy = autopsies.get(item.autopsy_id)
            if autopsy is not None:
                pnl[item.primary_attribution.value].append(autopsy.execution_costs.net_pnl_rub)
        averages = {key: sum(items, Decimal("0")) / len(items) for key, items in pnl.items()}
        unknown = sum(item.primary_attribution in {PrimaryAttribution.UNKNOWN, PrimaryAttribution.MULTIFACTOR_UNRESOLVED} for item in values)
        return ExperienceSummary(
            sample_size=len(values), resolved=len(values) - unknown, unknown=unknown,
            unknown_rate=(unknown / len(values) if values else 0.0),
            category_counts=dict(sorted(category_counts.items())),
            process_quality_counts=dict(sorted(process_counts.items())),
            outcome_counts=dict(sorted(outcome_counts.items())),
            attribution_counts=dict(sorted(attribution_counts.items())),
            average_net_pnl_by_attribution=dict(sorted(averages.items())),
        )
