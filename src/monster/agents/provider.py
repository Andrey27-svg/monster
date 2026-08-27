from __future__ import annotations

from typing import Any, Protocol

from monster.agents.models import (
    AgentRole,
    ClaimClassification,
    ConclusionState,
    EvidenceStrength,
    OpinionStatus,
)
from monster.agents.prompts import AgentRequest
from monster.common.fingerprint import fingerprint


class AgentProviderError(RuntimeError):
    code = "PROVIDER_ERROR"


class AgentProviderTimeout(AgentProviderError):
    code = "TIMEOUT"


class AgentProviderUnavailable(AgentProviderError):
    code = "PROVIDER_UNAVAILABLE"


class AgentProviderRateLimited(AgentProviderError):
    code = "RATE_LIMIT"


class AgentProviderDisabled(AgentProviderError):
    code = "PROVIDER_DISABLED"


class AgentModelProvider(Protocol):
    provider_name: str
    model_name: str
    model_version: str
    config_fingerprint: str
    available: bool

    async def complete(self, request: AgentRequest, *, max_output_tokens: int) -> dict[str, Any]: ...


class DeterministicAgentModelProvider:
    """A stable fixture provider; it never reads anything outside AgentRequest."""

    provider_name = "deterministic-fixture"
    model_name = "bounded-rules"
    model_version = "v1"
    available = True

    def __init__(self, failures: dict[AgentRole, str] | None = None, overrides: dict[AgentRole, Any] | None = None) -> None:
        self.failures = failures or {}
        self.overrides = overrides or {}
        self.calls: list[AgentRequest] = []
        self.config_fingerprint = fingerprint({
            "provider": self.provider_name,
            "model": self.model_name,
            "version": self.model_version,
            "failures": self.failures,
        })

    async def complete(self, request: AgentRequest, *, max_output_tokens: int) -> dict[str, Any]:
        self.calls.append(request)
        failure = self.failures.get(request.role)
        if failure == "timeout":
            raise AgentProviderTimeout("deterministic timeout")
        if failure == "429":
            raise AgentProviderRateLimited("deterministic rate limit")
        if failure == "unavailable":
            raise AgentProviderUnavailable("deterministic provider unavailable")
        if failure == "empty":
            return {}
        if request.role in self.overrides:
            value = self.overrides[request.role]
            return value(request) if callable(value) else value
        return self._opinion(request)

    @staticmethod
    def _opinion(request: AgentRequest) -> dict[str, Any]:
        evidence = list(request.structured_evidence)
        ids = [item["evidence_id"] for item in evidence]
        bullish = [item for item in evidence if str(item.get("attributes", {}).get("stance", "")).upper() in {"BULL", "BULLISH", "SUPPORT"}]
        bearish = [item for item in evidence if str(item.get("attributes", {}).get("stance", "")).upper() in {"BEAR", "BEARISH", "RISK", "AGAINST"}]
        events = [item for item in evidence if item["kind"] in {"EVENT", "CLAIM"}]
        sources = [item for item in evidence if item["kind"] == "SOURCE"]

        selected: list[dict[str, Any]] = []
        against: list[dict[str, Any]] = []
        missing: list[str] = []
        flags: list[str] = []
        state = None
        summary = "Недостаточно предоставленных доказательств; агент воздерживается от фактического вывода."
        status = OpinionStatus.ABSTAIN
        strength = EvidenceStrength.INSUFFICIENT

        if request.role is AgentRole.BULL_AGENT:
            selected, against = bullish, bearish
            missing = ["constructive_confirmation"] if not selected else []
            if selected:
                status, strength = OpinionStatus.SUCCEEDED, EvidenceStrength.MODERATE
                summary = "Конструктивная гипотеза имеет ограниченную поддержку; требуются условия подтверждения и контроль опровержения."
        elif request.role is AgentRole.BEAR_AGENT:
            selected, against = bearish, bullish
            missing = ["explicit_risk_or_counterevidence"] if not selected else []
            if selected:
                status, strength = OpinionStatus.SUCCEEDED, EvidenceStrength.STRONG
                summary = "Предоставленные данные содержат существенные риски для исследуемой гипотезы."
        elif request.role is AgentRole.NEWS_AGENT:
            selected = events
            missing = ["relevant_known_at_time_event"] if not selected else []
            if selected:
                status, strength = OpinionStatus.SUCCEEDED, EvidenceStrength.WEAK
                summary = "События временно согласуются с наблюдением, но причинность не доказана."
                if any(item.get("backfilled") for item in selected):
                    summary += " Часть сведений явно помечена BACKFILLED."
        elif request.role is AgentRole.SOURCE_AGENT:
            selected = sources or events
            origins = {item.get("independent_origin_id") for item in selected if item.get("independent_origin_id")}
            spread = sum(int(item.get("attributes", {}).get("copy_count", 1)) for item in selected)
            missing = ["source_provenance"] if not selected else []
            if selected:
                status = OpinionStatus.SUCCEEDED
                strength = EvidenceStrength.WEAK if len(origins) <= 1 and spread > 1 else EvidenceStrength.MODERATE
                summary = f"Распространение={spread}, независимых происхождений={len(origins)}; копии не считаются подтверждениями."
        elif request.role is AgentRole.SKEPTIC_AGENT:
            selected = evidence[:1]
            for opinion in request.prior_opinions:
                for claim in opinion.get("claims", []):
                    if claim.get("classification") != ClaimClassification.SUPPORTED.value or not claim.get("evidence_ids"):
                        flags.append(f"unsupported_claim:{opinion['opinion_id']}")
                if opinion.get("validation_errors"):
                    flags.append(f"invalid_output:{opinion['opinion_id']}")
            if flags:
                status, strength = OpinionStatus.SUCCEEDED, EvidenceStrength.MODERATE
                summary = "Скептик обнаружил проблемы grounding или валидации."
            elif request.prior_opinions:
                status, strength = OpinionStatus.SUCCEEDED, EvidenceStrength.WEAK
                summary = "Явных нарушений grounding не найдено; это не подтверждает истинность панели."
        elif request.role is AgentRole.COORDINATOR:
            good = [item for item in request.prior_opinions if item.get("status") == OpinionStatus.SUCCEEDED.value]
            bull = next((item for item in good if item.get("role") == AgentRole.BULL_AGENT.value), None)
            bear = next((item for item in good if item.get("role") == AgentRole.BEAR_AGENT.value), None)
            skeptic = next((item for item in good if item.get("role") == AgentRole.SKEPTIC_AGENT.value), None)
            flags = list(skeptic.get("validation_errors", ())) if skeptic else []
            if not good:
                state = ConclusionState.INSUFFICIENT_EVIDENCE
            elif bull and bear and bull.get("evidence_for_ids") and bear.get("evidence_for_ids"):
                state = ConclusionState.CONFLICTED
            elif bear and bear.get("evidence_for_ids"):
                state = ConclusionState.AVOID_RESEARCH_THESIS
            elif bull and bull.get("evidence_for_ids"):
                state = ConclusionState.INTERESTING
            else:
                state = ConclusionState.INSUFFICIENT_EVIDENCE
            status = OpinionStatus.SUCCEEDED
            strength = EvidenceStrength.MODERATE if state is not ConclusionState.INSUFFICIENT_EVIDENCE else EvidenceStrength.INSUFFICIENT
            summary = f"Исследовательское заключение: {state.value}. Согласие агентов не является доказательством истины."
            selected = evidence[:10]

        selected_ids = [item["evidence_id"] for item in selected]
        against_ids = [item["evidence_id"] for item in against]
        claims = [] if status is OpinionStatus.ABSTAIN else [{
            "text": summary,
            "evidence_ids": selected_ids,
            "classification": ClaimClassification.SUPPORTED.value if selected_ids else ClaimClassification.UNKNOWN.value,
        }]
        return {
            "status": status.value,
            "summary": summary,
            "claims": claims,
            "evidence_for_ids": selected_ids,
            "evidence_against_ids": against_ids,
            "missing_evidence": missing,
            "uncertainties": ["bounded_evidence_only"],
            "invalidation_conditions": ["new contradictory evidence"] if selected_ids else [],
            "contradictions": [],
            "strength": strength.value,
            "coordinator_state": state.value if state else None,
            "skeptic_flags": flags,
        }


class DisabledProvider:
    """Zero-call, zero-cost local default; never performs network I/O."""

    provider_name = "disabled"
    model_name = "none"
    model_version = "disabled-v1"
    available = False

    def __init__(self) -> None:
        self.calls = 0
        self.config_fingerprint = fingerprint({
            "provider": self.provider_name,
            "model": self.model_name,
            "version": self.model_version,
            "external_calls": False,
            "cost": "0",
        })

    async def complete(
        self, request: AgentRequest, *, max_output_tokens: int
    ) -> dict[str, Any]:
        raise AgentProviderDisabled("model provider is disabled")
