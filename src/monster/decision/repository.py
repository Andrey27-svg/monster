from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from collections.abc import AsyncIterator
from typing import Protocol

from monster.decision.models import (
    DecisionAuditRecord,
    DecisionResult,
    TradeThesis,
)
from monster.decision.audit import (
    DecisionAuditContext,
    DecisionAuditCorrection,
    DecisionHistoryItem,
    history_item,
)


@dataclass(frozen=True)
class DecisionSaveResult:
    record: DecisionAuditRecord
    is_new: bool


class DecisionRepository(Protocol):
    async def register_audit_context(
        self, context: DecisionAuditContext, policy_snapshot: dict
    ) -> DecisionAuditContext: ...

    async def save(
        self,
        account_id: str,
        decision: DecisionResult,
        thesis: TradeThesis | None,
    ) -> DecisionSaveResult: ...

    async def record_outcome(
        self,
        account_id: str,
        decision_id: str,
        *,
        risk_decision_id: str | None,
        risk_status: str | None,
        approved_notional_rub: Decimal | None,
        paper_transaction_id: str | None,
        position_id: str | None,
        execution_status: str,
        execution_error: str | None,
        updated_at: datetime,
    ) -> DecisionAuditRecord: ...

    async def get(
        self, account_id: str, decision_id: str
    ) -> DecisionAuditRecord | None: ...

    async def get_for_evaluation(
        self,
        account_id: str,
        symbol: str,
        as_of: datetime,
        decision_version: str,
    ) -> DecisionAuditRecord | None: ...

    async def get_thesis(
        self, account_id: str, thesis_id: str
    ) -> TradeThesis | None: ...

    async def list_decisions(self, account_id: str) -> list[DecisionAuditRecord]: ...

    def iter_decisions(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionAuditRecord]: ...

    async def append_correction(
        self, correction: DecisionAuditCorrection
    ) -> DecisionAuditCorrection: ...

    def iter_history(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionHistoryItem]: ...


class InMemoryDecisionRepository:
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], DecisionAuditRecord] = {}
        self._theses: dict[tuple[str, str], TradeThesis] = {}
        self._lock = asyncio.Lock()
        self._contexts: dict[str, DecisionAuditContext] = {}
        self._corrections: dict[str, DecisionAuditCorrection] = {}
        self._corrections_by_id: dict[str, DecisionAuditCorrection] = {}

    async def register_audit_context(
        self, context: DecisionAuditContext, policy_snapshot: dict
    ) -> DecisionAuditContext:
        del policy_snapshot
        async with self._lock:
            existing = self._contexts.get(context.account_id)
            if existing is not None and existing != context:
                raise ValueError("immutable decision audit context mismatch")
            self._contexts.setdefault(context.account_id, context)
            return self._contexts[context.account_id]

    async def save(
        self,
        account_id: str,
        decision: DecisionResult,
        thesis: TradeThesis | None,
    ) -> DecisionSaveResult:
        async with self._lock:
            key = (account_id, decision.decision_id)
            existing = self._records.get(key)
            if existing is not None:
                return DecisionSaveResult(existing, False)
            record = DecisionAuditRecord(
                account_id=account_id,
                decision=decision,
                created_at=decision.as_of,
                execution_status=(
                    "PENDING" if decision.action.executable else "NOT_EXECUTABLE"
                ),
            )
            self._records[key] = record
            if thesis is not None:
                self._theses.setdefault((account_id, thesis.thesis_id), thesis)
            return DecisionSaveResult(record, True)

    async def record_outcome(
        self,
        account_id: str,
        decision_id: str,
        *,
        risk_decision_id: str | None,
        risk_status: str | None,
        approved_notional_rub: Decimal | None,
        paper_transaction_id: str | None,
        position_id: str | None,
        execution_status: str,
        execution_error: str | None,
        updated_at: datetime,
    ) -> DecisionAuditRecord:
        del updated_at
        if paper_transaction_id is not None and risk_decision_id is None:
            raise ValueError("execution linkage requires a RiskDecision")
        async with self._lock:
            key = (account_id, decision_id)
            record = self._records[key]
            updated = record.model_copy(
                update={
                    "risk_decision_id": risk_decision_id,
                    "risk_status": risk_status,
                    "approved_notional_rub": approved_notional_rub,
                    "paper_transaction_id": paper_transaction_id,
                    "position_id": position_id,
                    "execution_status": execution_status,
                    "execution_error": execution_error,
                }
            )
            if (
                record.risk_decision_id is not None
                or record.paper_transaction_id is not None
                or record.execution_status
                not in {"PENDING", "NOT_EXECUTABLE"}
            ) and updated != record:
                raise ValueError("immutable decision outcome mismatch")
            self._records[key] = updated
            return updated

    async def get(
        self, account_id: str, decision_id: str
    ) -> DecisionAuditRecord | None:
        return self._records.get((account_id, decision_id))

    async def get_for_evaluation(
        self,
        account_id: str,
        symbol: str,
        as_of: datetime,
        decision_version: str,
    ) -> DecisionAuditRecord | None:
        matches = [
            record
            for record in self._records.values()
            if record.account_id == account_id
            and record.decision.symbol.value == symbol
            and record.decision.as_of == as_of
            and record.decision.decision_version == decision_version
        ]
        if len(matches) > 1:
            raise ValueError("ambiguous decision evaluation identity")
        return matches[0] if matches else None

    async def get_thesis(
        self, account_id: str, thesis_id: str
    ) -> TradeThesis | None:
        return self._theses.get((account_id, thesis_id))

    async def list_decisions(self, account_id: str) -> list[DecisionAuditRecord]:
        return sorted(
            (
                record
                for record in self._records.values()
                if record.account_id == account_id
            ),
            key=lambda record: (
                record.decision.as_of,
                record.decision.symbol.value,
                record.decision.decision_id,
            ),
        )

    async def iter_decisions(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionAuditRecord]:
        del batch_size
        for record in await self.list_decisions(account_id):
            yield record

    async def append_correction(
        self, correction: DecisionAuditCorrection
    ) -> DecisionAuditCorrection:
        async with self._lock:
            existing = self._corrections.get(correction.correction_fingerprint)
            if existing is not None:
                return existing
            if (correction.account_id, correction.decision_id) not in self._records:
                raise ValueError("decision audit not found")
            same_id = self._corrections_by_id.get(correction.correction_id)
            if same_id is not None and same_id != correction:
                raise ValueError("immutable decision audit correction mismatch")
            if correction.supersedes_correction_id is not None:
                superseded = self._corrections_by_id.get(
                    correction.supersedes_correction_id
                )
                if (
                    superseded is None
                    or superseded.account_id != correction.account_id
                    or superseded.decision_id != correction.decision_id
                ):
                    raise ValueError("superseded correction is not in this audit chain")
            self._corrections[correction.correction_fingerprint] = correction
            self._corrections_by_id[correction.correction_id] = correction
            return correction

    async def iter_history(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionHistoryItem]:
        del batch_size
        context = self._contexts.get(account_id)
        for record in await self.list_decisions(account_id):
            yield history_item(record, context=context, integrity_state="VALID")
