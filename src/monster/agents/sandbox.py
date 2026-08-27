from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from monster.agents.models import (
    AGENT_PROTOCOL_VERSION,
    AgentAuditEvent,
    AgentOpinion,
    AgentResearchRun,
    AgentRole,
    AgentRunResult,
    ClaimClassification,
    ConclusionState,
    EvidenceStrength,
    GroundedClaim,
    OpinionStatus,
    PreparedEvidenceBundle,
    ProviderOutput,
    ResearchConclusion,
    ResearchUsage,
    RunStatus,
    TEMPORAL_POLICY_VERSION,
)
from monster.agents.prompts import build_agent_request
from monster.agents.provider import AgentModelProvider, AgentProviderError
from monster.agents.repository import AgentResearchRepository, InMemoryAgentResearchRepository
from monster.agents.validation import ModelOutputError, validate_provider_output
from monster.agents.temporal import TemporalBundleDecision, TemporalFirewall
from monster.common.fingerprint import canonical_value, fingerprint


INITIAL_ROLES = (
    AgentRole.BULL_AGENT,
    AgentRole.BEAR_AGENT,
    AgentRole.NEWS_AGENT,
    AgentRole.SOURCE_AGENT,
)
FAILED_STATUSES = {
    OpinionStatus.FAILED,
    OpinionStatus.INVALID_OUTPUT,
    OpinionStatus.INVALID_EVIDENCE_REFERENCE,
    OpinionStatus.PROVIDER_UNAVAILABLE,
    OpinionStatus.BUDGET_EXCEEDED,
}


@dataclass(frozen=True)
class AgentSandboxConfig:
    enabled: bool = True
    max_workers: int = 1
    max_calls_per_run: int = 6
    max_tokens_per_run: int = 24_000
    max_output_tokens_per_agent: int = 1_500
    max_output_bytes_per_agent: int = 24_000
    max_retries: int = 0
    request_timeout_seconds: float = 30.0
    max_wall_clock_seconds: float = 180.0

    def __post_init__(self) -> None:
        if not 1 <= self.max_workers <= 2:
            raise ValueError("agent workers must be between 1 and hard maximum 2")
        if not 1 <= self.max_calls_per_run <= 12:
            raise ValueError("agent calls/run must be between 1 and 12")
        if not 256 <= self.max_tokens_per_run <= 250_000:
            raise ValueError("agent token budget outside safe bounds")
        if not 128 <= self.max_output_tokens_per_agent <= 16_384:
            raise ValueError("agent output token limit outside safe bounds")
        if not 1_024 <= self.max_output_bytes_per_agent <= 262_144:
            raise ValueError("agent output byte limit outside safe bounds")
        if not 0 <= self.max_retries <= 2:
            raise ValueError("agent retries must be between 0 and 2")
        if not 0.1 <= self.request_timeout_seconds <= 120:
            raise ValueError("agent request timeout outside safe bounds")
        if not 1 <= self.max_wall_clock_seconds <= 600:
            raise ValueError("agent run timeout outside safe bounds")

    @property
    def fingerprint(self) -> str:
        return fingerprint(asdict(self))


class _Budget:
    def __init__(self, config: AgentSandboxConfig, initial_tokens: int) -> None:
        self.config = config
        self.calls = 0
        self.input_tokens = initial_tokens
        self.output_tokens = 0
        self.provider_latency_ms = 0.0
        self.lock = asyncio.Lock()

    async def reserve(self, estimated_input_tokens: int) -> bool:
        async with self.lock:
            if self.calls >= self.config.max_calls_per_run:
                return False
            projected = self.input_tokens + estimated_input_tokens + self.config.max_output_tokens_per_agent
            if projected > self.config.max_tokens_per_run:
                return False
            self.calls += 1
            self.input_tokens += estimated_input_tokens
            return True

    async def record(self, *, output_tokens: int, latency_ms: float) -> None:
        async with self.lock:
            self.output_tokens += output_tokens
            self.provider_latency_ms += latency_ms


class AgentSandbox:
    """Fixed six-node graph with no service, database, web, shell or trade capability."""

    def __init__(
        self,
        provider: AgentModelProvider,
        repository: AgentResearchRepository | None = None,
        config: AgentSandboxConfig | None = None,
        temporal_firewall: TemporalFirewall | None = None,
    ) -> None:
        self.provider = provider
        self.repository = repository or InMemoryAgentResearchRepository()
        self.config = config or AgentSandboxConfig()
        self.temporal_firewall = temporal_firewall or TemporalFirewall()
        self._semaphore = asyncio.Semaphore(self.config.max_workers)

    async def run(self, bundle: PreparedEvidenceBundle) -> AgentRunResult:
        run_id = self._run_id(bundle)
        existing = await self.repository.get_run(run_id)
        if existing is not None:
            stored = {item.opinion_id: item for item in await self.repository.list_opinions(run_id)}
            opinions = tuple(stored[item] for item in existing.opinion_ids)
            conclusion = await self.repository.get_conclusion(run_id)
            if conclusion is None:
                raise ValueError("completed agent run lacks immutable conclusion")
            return AgentRunResult(run=existing, opinions=opinions, conclusion=conclusion)
        if not self.config.enabled:
            raise RuntimeError("agent sandbox is disabled")

        started_at = datetime.now(UTC)
        temporal = self.temporal_firewall.validate(bundle)
        await self._audit_temporal(run_id, bundle, temporal, started_at)
        if not temporal.valid:
            rejection_reason = (
                "BUNDLE_REJECTED_FUTURE_EVIDENCE"
                if "FUTURE_EVIDENCE_DETECTED" in temporal.rejection_reasons
                else "BUNDLE_REJECTED_TEMPORAL_INTEGRITY"
            )
            return await self._terminal_result(
                run_id,
                bundle,
                started_at=started_at,
                status=(
                    RunStatus.REJECTED_FUTURE_EVIDENCE
                    if rejection_reason == "BUNDLE_REJECTED_FUTURE_EVIDENCE"
                    else RunStatus.REJECTED_TEMPORAL_INTEGRITY
                ),
                reason=rejection_reason,
                temporal=temporal,
            )
        if not getattr(self.provider, "available", True):
            return await self._terminal_result(
                run_id,
                bundle,
                started_at=started_at,
                status=RunStatus.PROVIDER_DISABLED,
                reason="PROVIDER_DISABLED",
                temporal=temporal,
            )
        wall_started = time.perf_counter()
        # Every actual request below already counts its full serialized bundle.
        # Do not pre-charge the same evidence a second time at run creation.
        budget = _Budget(self.config, 0)
        await self._audit(run_id, "RESEARCH_RUN_CREATED", started_at, detail={
            "bundle_fingerprint": bundle.fingerprint,
            "evidence_count": len(bundle.evidence),
            "capabilities": [item.value for item in bundle.capabilities],
        })
        try:
            async with asyncio.timeout(self.config.max_wall_clock_seconds):
                # Requests are constructed before any result exists. Bull and Bear cannot
                # see one another even when max_workers=1.
                if self.config.max_workers == 1:
                    # SQLite's single in-memory connection cannot safely host
                    # overlapping write transactions. Requests still receive no
                    # peer output, while persistence follows the configured
                    # one-worker contract deterministically.
                    initial = tuple(
                        [
                            await self._invoke(run_id, role, bundle, (), budget)
                            for role in INITIAL_ROLES
                        ]
                    )
                else:
                    initial = tuple(await asyncio.gather(*(
                        self._invoke(run_id, role, bundle, (), budget)
                        for role in INITIAL_ROLES
                    )))
                skeptic = await self._invoke(
                    run_id, AgentRole.SKEPTIC_AGENT, bundle, initial, budget
                )
                coordinator = await self._invoke(
                    run_id,
                    AgentRole.COORDINATOR,
                    bundle,
                    initial + (skeptic,),
                    budget,
                )
                opinions = initial + (skeptic, coordinator)
        except TimeoutError:
            opinions = tuple(await self.repository.list_opinions(run_id))
            existing_roles = {item.agent_role for item in opinions}
            for role in (*INITIAL_ROLES, AgentRole.SKEPTIC_AGENT, AgentRole.COORDINATOR):
                if role not in existing_roles:
                    value = self._failure_opinion(
                        run_id, role, bundle, OpinionStatus.BUDGET_EXCEEDED,
                        ("run_wall_clock_exceeded",), latency_ms=0,
                    )
                    await self.repository.save_opinion(value)
                    opinions += (value,)

        by_role = {item.agent_role: item for item in opinions}
        coordinator = by_role.get(AgentRole.COORDINATOR)
        conclusion = self._conclusion(run_id, bundle, opinions, coordinator)
        await self.repository.save_conclusion(conclusion)
        failed_roles = tuple(
            role for role in (*INITIAL_ROLES, AgentRole.SKEPTIC_AGENT, AgentRole.COORDINATOR)
            if role not in by_role or by_role[role].status in FAILED_STATUSES
        )
        if (
            coordinator is not None
            and coordinator.status is OpinionStatus.BUDGET_EXCEEDED
        ):
            status = RunStatus.BUDGET_EXCEEDED
        elif len(failed_roles) == 6:
            status = RunStatus.FAILED
        elif failed_roles:
            status = RunStatus.DEGRADED
        else:
            status = RunStatus.COMPLETED
        completed_at = datetime.now(UTC)
        total_latency = (time.perf_counter() - wall_started) * 1000
        claims = [claim for item in opinions for claim in item.claims]
        invalid_refs = sum(item.invalid_evidence_reference_count for item in opinions)
        unsupported = sum(item.unsupported_claim_count for item in opinions)
        valid = sum(item.valid_grounded_claim_count for item in opinions)
        initial_success = [item for item in opinions if item.agent_role in INITIAL_ROLES and item.status in {OpinionStatus.SUCCEEDED, OpinionStatus.ABSTAIN}]
        bull = by_role.get(AgentRole.BULL_AGENT)
        bear = by_role.get(AgentRole.BEAR_AGENT)
        disagreement = int(bool(
            bull and bear and bull.evidence_for_ids and bear.evidence_for_ids
        ))
        quality: dict[str, float | int] = {
            "valid_output_rate": (len(opinions) - len(failed_roles)) / 6,
            "schema_failure_rate": sum(item.status is OpinionStatus.INVALID_OUTPUT for item in opinions) / 6,
            "unsupported_claim_count": unsupported,
            "invalid_evidence_references": invalid_refs,
            "abstention_rate": sum(item.status is OpinionStatus.ABSTAIN for item in opinions) / 6,
            "agent_disagreement": disagreement,
            "skeptic_flag_count": len(conclusion.skeptic_flags),
            "evidence_utilization": len({ref for item in opinions for ref in (*item.evidence_for_ids, *item.evidence_against_ids)}) / max(1, len(bundle.evidence)),
            "provider_failures": len(failed_roles),
            "grounded_claims": valid,
            "claims_without_valid_grounding": unsupported + invalid_refs,
            "initial_panel_responses": len(initial_success),
        }
        usage = ResearchUsage(
            requests=budget.calls,
            input_tokens=budget.input_tokens,
            output_tokens=budget.output_tokens,
            provider_latency_ms=budget.provider_latency_ms,
            total_latency_ms=total_latency,
            estimated_cost=None,
        )
        errors = tuple(
            f"{item.agent_role.value}:{error}"
            for item in opinions for error in item.validation_errors
        )
        semantic = {
            "run_id": run_id,
            "bundle": bundle.fingerprint,
            "opinion_fingerprints": [item.output_fingerprint for item in opinions],
            "conclusion": conclusion.fingerprint,
            "status": status,
            "provider_config": self.provider.config_fingerprint,
            "protocol": AGENT_PROTOCOL_VERSION,
            "temporal_policy": self.temporal_firewall.policy_fingerprint,
        }
        run = AgentResearchRun(
            run_id=run_id,
            subject_type=bundle.subject_type,
            subject_id=bundle.subject_id,
            subject=bundle.subject,
            analysis_time=bundle.analysis_time,
            analysis_mode=bundle.analysis_mode,
            knowledge_mode=bundle.knowledge_mode,
            bundle_fingerprint=bundle.fingerprint,
            bundle_evidence_ids=bundle.evidence_ids,
            bundle_serialized_bytes=bundle.serialized_bytes,
            provider_config_fingerprint=self.provider.config_fingerprint,
            agent_protocol_version=AGENT_PROTOCOL_VERSION,
            temporal_policy_version=TEMPORAL_POLICY_VERSION,
            temporal_policy_fingerprint=self.temporal_firewall.policy_fingerprint,
            status=status,
            started_at=started_at,
            completed_at=completed_at,
            opinion_ids=tuple(item.opinion_id for item in opinions),
            conclusion_id=conclusion.conclusion_id,
            failed_roles=failed_roles,
            quality_metrics=quality,
            usage=usage,
            error_metadata=errors,
            fingerprint=fingerprint(semantic),
        )
        await self.repository.save_run(run)
        await self._audit(run_id, "RESEARCH_RUN_COMPLETED", completed_at, object_id=conclusion.conclusion_id, detail={
            "status": status.value, "failed_roles": [item.value for item in failed_roles]
        })
        return AgentRunResult(run=run, opinions=opinions, conclusion=conclusion)

    def _run_id(self, bundle: PreparedEvidenceBundle) -> str:
        value = fingerprint({
            "bundle": bundle.fingerprint,
            "provider": self.provider.config_fingerprint,
            "protocol": AGENT_PROTOCOL_VERSION,
            "config": self.config.fingerprint,
            "temporal_policy": self.temporal_firewall.policy_fingerprint,
        })
        return f"ARN-{value[:28]}"

    async def _terminal_result(
        self,
        run_id: str,
        bundle: PreparedEvidenceBundle,
        *,
        started_at: datetime,
        status: RunStatus,
        reason: str,
        temporal: TemporalBundleDecision,
    ) -> AgentRunResult:
        conclusion = self._conclusion(run_id, bundle, (), None)
        await self.repository.save_conclusion(conclusion)
        completed_at = datetime.now(UTC)
        errors = (reason, *temporal.rejection_reasons)
        semantic = {
            "run_id": run_id,
            "bundle": bundle.fingerprint,
            "status": status,
            "provider_config": self.provider.config_fingerprint,
            "protocol": AGENT_PROTOCOL_VERSION,
            "temporal_policy": self.temporal_firewall.policy_fingerprint,
            "errors": errors,
        }
        run = AgentResearchRun(
            run_id=run_id,
            subject_type=bundle.subject_type,
            subject_id=bundle.subject_id,
            subject=bundle.subject,
            analysis_time=bundle.analysis_time,
            analysis_mode=bundle.analysis_mode,
            knowledge_mode=bundle.knowledge_mode,
            bundle_fingerprint=bundle.fingerprint,
            bundle_evidence_ids=bundle.evidence_ids,
            bundle_serialized_bytes=bundle.serialized_bytes,
            provider_config_fingerprint=self.provider.config_fingerprint,
            agent_protocol_version=AGENT_PROTOCOL_VERSION,
            temporal_policy_version=TEMPORAL_POLICY_VERSION,
            temporal_policy_fingerprint=self.temporal_firewall.policy_fingerprint,
            status=status,
            started_at=started_at,
            completed_at=completed_at,
            opinion_ids=(),
            conclusion_id=conclusion.conclusion_id,
            failed_roles=tuple(AgentRole),
            quality_metrics={
                "valid_output_rate": 0,
                "provider_failures": 0,
                "temporal_validation_passed": int(temporal.valid),
            },
            usage=ResearchUsage(
                requests=0,
                input_tokens=0,
                output_tokens=0,
                provider_latency_ms=0,
                total_latency_ms=0,
                estimated_cost="0",
            ),
            error_metadata=errors,
            fingerprint=fingerprint(semantic),
        )
        await self.repository.save_run(run)
        await self._audit(
            run_id,
            "RESEARCH_RUN_REJECTED" if not temporal.valid else "MODEL_PROVIDER_DISABLED",
            completed_at,
            object_id=bundle.bundle_id,
            detail={
                "bundle_id": bundle.bundle_id,
                "as_of": (bundle.as_of or bundle.analysis_time).isoformat(),
                "reason": reason,
                "temporal_policy_version": TEMPORAL_POLICY_VERSION,
                "temporal_policy_fingerprint": self.temporal_firewall.policy_fingerprint,
            },
        )
        return AgentRunResult(run=run, opinions=(), conclusion=conclusion)

    async def _audit_temporal(
        self,
        run_id: str,
        bundle: PreparedEvidenceBundle,
        decision: TemporalBundleDecision,
        created_at: datetime,
    ) -> None:
        for item in decision.evidence:
            await self._audit(
                run_id,
                "TEMPORAL_EVIDENCE_VALIDATED",
                created_at,
                object_id=item.evidence_id,
                detail={
                    "bundle_id": bundle.bundle_id,
                    "as_of": decision.as_of.isoformat(),
                    "evidence_id": item.evidence_id,
                    "evidence_type": item.evidence_type,
                    "evidence_available_at": item.evidence_available_at.isoformat(),
                    "validation_result": "ACCEPTED" if item.valid else "REJECTED",
                    "rejection_reason": item.rejection_reason,
                    "violating_path": item.violating_path,
                    "violating_time": (
                        item.violating_time.isoformat() if item.violating_time else None
                    ),
                    "temporal_policy_version": TEMPORAL_POLICY_VERSION,
                    "temporal_policy_fingerprint": self.temporal_firewall.policy_fingerprint,
                    "created_at": created_at.isoformat(),
                },
            )

    async def _invoke(
        self,
        run_id: str,
        role: AgentRole,
        bundle: PreparedEvidenceBundle,
        prior: tuple[AgentOpinion, ...],
        budget: _Budget,
    ) -> AgentOpinion:
        existing = next(
            (
                item
                for item in await self.repository.list_opinions(run_id)
                if item.agent_role is role
            ),
            None,
        )
        if existing is not None:
            return existing
        request = build_agent_request(role, bundle, prior)
        input_tokens = max(1, len(json.dumps(canonical_value(request), ensure_ascii=True)) // 4)
        if not await budget.reserve(input_tokens):
            value = self._failure_opinion(
                run_id, role, bundle, OpinionStatus.BUDGET_EXCEEDED,
                ("research_budget_exceeded",), request=request,
            )
            await self.repository.save_opinion(value)
            await self._audit(run_id, "BUDGET_EXCEEDED", datetime.now(UTC), object_id=value.opinion_id, detail={"role": role.value})
            return value
        invoked_at = datetime.now(UTC)
        await self._audit(run_id, "AGENT_INVOKED", invoked_at, object_id=role.value, detail={"prompt_version": request.prompt_version})
        started = time.perf_counter()
        errors: list[str] = []
        raw: Any = None
        attempts = 0
        while attempts <= self.config.max_retries:
            attempts += 1
            try:
                async with self._semaphore:
                    async with asyncio.timeout(self.config.request_timeout_seconds):
                        raw = await self.provider.complete(
                            request,
                            max_output_tokens=self.config.max_output_tokens_per_agent,
                        )
                break
            except TimeoutError:
                errors.append("provider_timeout")
            except AgentProviderError as exc:
                errors.append(exc.code)
            if attempts <= self.config.max_retries:
                if not await budget.reserve(input_tokens):
                    errors.append("retry_budget_exceeded")
                    break
        latency_ms = (time.perf_counter() - started) * 1000
        if raw is None:
            status = OpinionStatus.PROVIDER_UNAVAILABLE
            if "retry_budget_exceeded" in errors:
                status = OpinionStatus.BUDGET_EXCEEDED
            value = self._failure_opinion(
                run_id, role, bundle, status, tuple(errors), request=request,
                latency_ms=latency_ms, input_tokens=input_tokens,
            )
        else:
            try:
                output, validation_errors = validate_provider_output(
                    raw,
                    available_evidence_ids=bundle.evidence_ids,
                    max_output_bytes=self.config.max_output_bytes_per_agent,
                )
                value = self._opinion(
                    run_id, role, bundle, request, output,
                    validation_errors=validation_errors,
                    latency_ms=latency_ms,
                    input_tokens=input_tokens,
                )
            except ModelOutputError as exc:
                value = self._failure_opinion(
                    run_id, role, bundle, OpinionStatus.INVALID_OUTPUT,
                    (str(exc),), request=request, latency_ms=latency_ms,
                    input_tokens=input_tokens,
                )
        await budget.record(output_tokens=value.output_tokens, latency_ms=latency_ms)
        await self.repository.save_opinion(value)
        await self._audit(
            run_id,
            "AGENT_SUCCEEDED" if value.status in {OpinionStatus.SUCCEEDED, OpinionStatus.ABSTAIN} else "AGENT_FAILED",
            datetime.now(UTC), object_id=value.opinion_id,
            detail={"role": role.value, "status": value.status.value, "errors": value.validation_errors},
        )
        return value

    def _opinion(
        self,
        run_id: str,
        role: AgentRole,
        bundle: PreparedEvidenceBundle,
        request,
        output: ProviderOutput,
        *,
        validation_errors: tuple[str, ...],
        latency_ms: float,
        input_tokens: int,
    ) -> AgentOpinion:
        valid_ids = set(bundle.evidence_ids)
        used = set(output.evidence_for_ids) | set(output.evidence_against_ids)
        used.update(ref for claim in output.claims for ref in claim.evidence_ids)
        unsupported = tuple(
            claim.text for claim in output.claims
            if claim.classification is not ClaimClassification.SUPPORTED
        )
        invalid_count = len({ref for ref in used if ref not in valid_ids})
        valid_claims = sum(
            claim.classification is ClaimClassification.SUPPORTED
            and bool(claim.evidence_ids)
            and set(claim.evidence_ids) <= valid_ids
            for claim in output.claims
        )
        semantic = {
            "run_id": run_id, "role": role, "input": request.input_fingerprint,
            "output": output, "validation_errors": validation_errors,
        }
        output_fp = fingerprint(semantic)
        encoded = json.dumps(canonical_value(output), ensure_ascii=True, allow_nan=False)
        return AgentOpinion(
            opinion_id=f"AOP-{fingerprint({'run': run_id, 'role': role})[:28]}",
            run_id=run_id,
            agent_role=role,
            subject=bundle.subject,
            summary=output.summary,
            claims=output.claims,
            evidence_for_ids=tuple(ref for ref in output.evidence_for_ids if ref in valid_ids),
            evidence_against_ids=tuple(ref for ref in output.evidence_against_ids if ref in valid_ids),
            unsupported_claims=unsupported,
            missing_evidence=output.missing_evidence,
            contradictions=output.contradictions,
            uncertainties=output.uncertainties,
            skeptic_flags=output.skeptic_flags,
            strength=output.strength,
            invalidation_conditions=output.invalidation_conditions,
            status=output.status,
            validation_errors=validation_errors,
            available_evidence_count=len(bundle.evidence),
            used_evidence_count=len(used & valid_ids),
            unsupported_claim_count=len(unsupported),
            missing_information_count=len(output.missing_evidence),
            valid_grounded_claim_count=valid_claims,
            invalid_evidence_reference_count=invalid_count,
            protocol_version=AGENT_PROTOCOL_VERSION,
            model_provider=self.provider.provider_name,
            model_name=self.provider.model_name,
            model_version=self.provider.model_version,
            prompt_version=request.prompt_version,
            prompt_fingerprint=request.prompt_fingerprint,
            input_fingerprint=request.input_fingerprint,
            output_fingerprint=output_fp,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=max(1, len(encoded) // 4),
        )

    def _failure_opinion(
        self,
        run_id: str,
        role: AgentRole,
        bundle: PreparedEvidenceBundle,
        status: OpinionStatus,
        errors: tuple[str, ...],
        *,
        request=None,
        latency_ms: float = 0,
        input_tokens: int = 0,
    ) -> AgentOpinion:
        request = request or build_agent_request(role, bundle, ())
        summary = "Агент не сформировал допустимое мнение; результат явно неполон."
        output_fp = fingerprint({"run": run_id, "role": role, "status": status, "errors": errors})
        return AgentOpinion(
            opinion_id=f"AOP-{fingerprint({'run': run_id, 'role': role})[:28]}",
            run_id=run_id, agent_role=role, subject=bundle.subject, summary=summary,
            claims=(), evidence_for_ids=(), evidence_against_ids=(),
            unsupported_claims=(), missing_evidence=("valid_agent_response",),
            contradictions=(), uncertainties=("agent_failure",), skeptic_flags=(),
            strength=EvidenceStrength.INSUFFICIENT, invalidation_conditions=(),
            status=status, validation_errors=errors,
            available_evidence_count=len(bundle.evidence), used_evidence_count=0,
            unsupported_claim_count=0, missing_information_count=1,
            valid_grounded_claim_count=0, invalid_evidence_reference_count=0,
            protocol_version=AGENT_PROTOCOL_VERSION,
            model_provider=self.provider.provider_name, model_name=self.provider.model_name,
            model_version=self.provider.model_version, prompt_version=request.prompt_version,
            prompt_fingerprint=request.prompt_fingerprint, input_fingerprint=request.input_fingerprint,
            output_fingerprint=output_fp, latency_ms=latency_ms,
            input_tokens=input_tokens, output_tokens=max(1, len(summary) // 4),
        )

    def _conclusion(
        self,
        run_id: str,
        bundle: PreparedEvidenceBundle,
        opinions: tuple[AgentOpinion, ...],
        coordinator: AgentOpinion | None,
    ) -> ResearchConclusion:
        by_role = {item.agent_role: item for item in opinions}
        valid = [item for item in opinions if item.status in {OpinionStatus.SUCCEEDED, OpinionStatus.ABSTAIN}]
        bull, bear = by_role.get(AgentRole.BULL_AGENT), by_role.get(AgentRole.BEAR_AGENT)
        conflicted = bool(bull and bear and bull.evidence_for_ids and bear.evidence_for_ids)
        if conflicted:
            state = ConclusionState.CONFLICTED
        elif coordinator and coordinator.status is OpinionStatus.SUCCEEDED:
            # The provider state is not persisted in AgentOpinion; deterministic
            # enforcement derives the same safe state from grounded panel evidence.
            if bear and bear.evidence_for_ids:
                state = ConclusionState.AVOID_RESEARCH_THESIS
            elif bull and bull.evidence_for_ids:
                state = ConclusionState.INTERESTING
            else:
                state = ConclusionState.INSUFFICIENT_EVIDENCE
        else:
            state = ConclusionState.INSUFFICIENT_EVIDENCE
        key_for = tuple(dict.fromkeys(ref for item in valid for ref in item.evidence_for_ids))[:50]
        key_against = tuple(dict.fromkeys(ref for item in valid for ref in item.evidence_against_ids))[:50]
        skeptic = by_role.get(AgentRole.SKEPTIC_AGENT)
        flags = tuple(dict.fromkeys(
            flag for item in opinions for flag in (*item.validation_errors, *item.skeptic_flags)
        ))
        if skeptic:
            flags += tuple(f"unsupported_claim:{item}" for item in skeptic.unsupported_claims)
        missing = tuple(dict.fromkeys(item for opinion in opinions for item in opinion.missing_evidence))[:50]
        uncertainties = tuple(dict.fromkeys(
            (*bundle.coverage_limitations, *(item for opinion in opinions for item in opinion.uncertainties))
        ))[:50]
        failed = [item for item in opinions if item.status in FAILED_STATUSES]
        panel_complete = len(opinions) == 6 and not failed
        disagreement = (
            ("Bull and Bear retain simultaneously grounded opposing interpretations.",)
            if conflicted else ()
        )
        summary = (
            f"Исследовательское заключение: {state.value}. "
            "Оно основано только на ограниченном наборе доказательств; согласие агентов не является истиной."
        )
        strength = EvidenceStrength.INSUFFICIENT
        if key_for or key_against:
            strength = EvidenceStrength.MODERATE if panel_complete else EvidenceStrength.WEAK
        semantic = {
            "run": run_id, "state": state,
            "opinions": [item.output_fingerprint for item in opinions],
            "key_for": key_for, "key_against": key_against,
            "flags": flags, "panel_complete": panel_complete,
        }
        conclusion_fp = fingerprint(semantic)
        return ResearchConclusion(
            conclusion_id=f"ARC-{conclusion_fp[:28]}", run_id=run_id,
            overall_state=state,
            supporting_opinion_ids=tuple(item.opinion_id for item in valid if item.evidence_for_ids),
            challenged_opinion_ids=tuple(item.opinion_id for item in opinions if item.status in FAILED_STATUSES or item.unsupported_claims),
            key_evidence_ids=key_for, key_counterevidence_ids=key_against,
            major_uncertainties=uncertainties, missing_information=missing,
            consensus_points=(), disagreement_points=disagreement,
            skeptic_flags=flags, conclusion_summary=summary,
            evidence_strength=strength,
            invalidation_conditions=tuple(dict.fromkeys(item for opinion in valid for item in opinion.invalidation_conditions))[:30],
            panel_complete=panel_complete, fingerprint=conclusion_fp,
        )

    async def _audit(
        self,
        run_id: str,
        event_type: str,
        occurred_at: datetime,
        *,
        object_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        semantic = {
            "run": run_id, "event": event_type, "object": object_id,
            "detail": detail or {},
        }
        event_fp = fingerprint(semantic)
        if any(item.fingerprint == event_fp for item in await self.repository.list_audit(run_id)):
            return
        await self.repository.append_audit(AgentAuditEvent(
            audit_id=f"AAU-{event_fp[:28]}", run_id=run_id,
            event_type=event_type, occurred_at=occurred_at,
            object_id=object_id, detail=detail or {}, fingerprint=event_fp,
        ))
