from __future__ import annotations

import asyncio
from typing import Protocol

from monster.agents.models import AgentAuditEvent, AgentOpinion, AgentResearchRun, ResearchConclusion


class AgentResearchRepository(Protocol):
    async def save_run(self, value: AgentResearchRun) -> bool: ...
    async def save_opinion(self, value: AgentOpinion) -> bool: ...
    async def save_conclusion(self, value: ResearchConclusion) -> bool: ...
    async def append_audit(self, value: AgentAuditEvent) -> bool: ...
    async def get_run(self, run_id: str) -> AgentResearchRun | None: ...
    async def list_runs(self, *, limit: int = 100) -> list[AgentResearchRun]: ...
    async def list_opinions(self, run_id: str) -> list[AgentOpinion]: ...
    async def get_conclusion(self, run_id: str) -> ResearchConclusion | None: ...
    async def list_audit(self, run_id: str) -> list[AgentAuditEvent]: ...


class InMemoryAgentResearchRepository:
    def __init__(self) -> None:
        self.runs: dict[str, AgentResearchRun] = {}
        self.opinions: dict[str, AgentOpinion] = {}
        self.conclusions: dict[str, ResearchConclusion] = {}
        self.audit: dict[str, AgentAuditEvent] = {}
        self._lock = asyncio.Lock()

    async def _save(self, target: dict, key: str, value, label: str) -> bool:
        async with self._lock:
            existing = target.get(key)
            if existing is not None:
                if existing != value:
                    raise ValueError(f"immutable {label} conflict")
                return False
            target[key] = value
            return True

    async def save_run(self, value: AgentResearchRun) -> bool:
        return await self._save(self.runs, value.run_id, value, "agent run")

    async def save_opinion(self, value: AgentOpinion) -> bool:
        return await self._save(self.opinions, value.opinion_id, value, "agent opinion")

    async def save_conclusion(self, value: ResearchConclusion) -> bool:
        return await self._save(self.conclusions, value.run_id, value, "agent conclusion")

    async def append_audit(self, value: AgentAuditEvent) -> bool:
        return await self._save(self.audit, value.audit_id, value, "agent audit")

    async def get_run(self, run_id: str) -> AgentResearchRun | None:
        return self.runs.get(run_id)

    async def list_runs(self, *, limit: int = 100) -> list[AgentResearchRun]:
        if not 1 <= limit <= 1000:
            raise ValueError("agent run limit must be between 1 and 1000")
        return sorted(self.runs.values(), key=lambda item: (item.completed_at, item.run_id), reverse=True)[:limit]

    async def list_opinions(self, run_id: str) -> list[AgentOpinion]:
        return sorted((item for item in self.opinions.values() if item.run_id == run_id), key=lambda item: item.agent_role.value)

    async def get_conclusion(self, run_id: str) -> ResearchConclusion | None:
        return self.conclusions.get(run_id)

    async def list_audit(self, run_id: str) -> list[AgentAuditEvent]:
        return sorted((item for item in self.audit.values() if item.run_id == run_id), key=lambda item: (item.occurred_at, item.audit_id))

