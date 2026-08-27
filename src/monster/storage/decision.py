from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from monster.decision.audit import (
    AUDIT_SCHEMA_VERSION,
    COMPRESSION,
    PAYLOAD_SCHEMA_VERSION,
    DecisionAuditContext,
    DecisionAuditCorrection,
    DecisionHistoryItem,
    compress_payload,
    content_fingerprint,
    decision_payloads,
    decompress_payload,
    history_item,
    reconstructed_input_snapshot,
)
from monster.decision.fingerprint import decision_input_fingerprint
from monster.decision.models import (
    DecisionAuditRecord,
    DecisionContext,
    DecisionResult,
    TradeThesis,
)
from monster.decision.repository import DecisionSaveResult
from monster.experiment.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.storage.models import (
    DecisionAuditContextRow,
    DecisionAuditCorrectionRow,
    DecisionAuditOutcomeRow,
    DecisionAuditPayloadRow,
    DecisionAuditRow,
    DecisionThesisRow,
    PaperTransactionRow,
)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _validate_payload(row: DecisionAuditPayloadRow, expected_type: str) -> dict[str, Any]:
    if row.payload_type != expected_type or row.schema_version != PAYLOAD_SCHEMA_VERSION:
        raise ValueError("decision audit payload type/version mismatch")
    if row.compression != COMPRESSION:
        raise ValueError("unsupported decision audit payload compression")
    value = decompress_payload(row.payload_bytes)
    if content_fingerprint(expected_type, value) != row.payload_fingerprint:
        raise ValueError("decision audit payload fingerprint mismatch")
    return value


def _compact_record(
    row: DecisionAuditRow,
    market_row: DecisionAuditPayloadRow,
    policy_row: DecisionAuditPayloadRow,
    outcome: DecisionAuditOutcomeRow | None,
) -> DecisionAuditRecord:
    market = _validate_payload(market_row, "MARKET_INPUT")
    policy = _validate_payload(policy_row, "POLICY")
    context = decompress_payload(row.context_payload or b"")
    if content_fingerprint("DECISION_CONTEXT", context) != row.context_fingerprint:
        raise ValueError("decision audit context fingerprint mismatch")
    if fingerprint(market["feature_snapshot"]) != row.feature_snapshot_fingerprint:
        raise ValueError("feature snapshot fingerprint mismatch")
    if fingerprint(market["scan_result"]) != row.scanner_snapshot_fingerprint:
        raise ValueError("scanner snapshot fingerprint mismatch")
    input_snapshot = reconstructed_input_snapshot(
        market_payload=market, context_payload=context
    )
    exact_output = context.get("decision_output", {})
    decision = DecisionResult(
        decision_id=row.decision_id,
        symbol=Symbol(row.symbol),
        as_of=_utc(row.as_of),
        action=row.action,
        confidence=exact_output.get("confidence", row.confidence),
        thesis_id=row.thesis_id,
        reason_codes=tuple(row.reason_codes),
        invalidation=exact_output.get("invalidation", row.invalidation),
        stop_reference=exact_output.get("stop_reference", row.stop_reference),
        take_profit_reference=exact_output.get(
            "take_profit_reference", row.take_profit_reference
        ),
        max_holding_period=(
            timedelta(
                seconds=exact_output.get(
                    "max_holding_seconds", row.max_holding_seconds
                )
            )
            if exact_output.get("max_holding_seconds", row.max_holding_seconds)
            is not None
            else None
        ),
        decision_version=row.decision_version,
        policy_snapshot=policy,
        input_fingerprint=row.input_fingerprint,
        input_snapshot=input_snapshot,
    )
    exact_outcome = decompress_payload(outcome.outcome_payload) if outcome else {}
    if outcome is not None and fingerprint(exact_outcome) != outcome.outcome_fingerprint:
        raise ValueError("decision audit outcome fingerprint mismatch")
    reconstructed_context = DecisionContext(
        symbol=decision.symbol,
        as_of=decision.as_of,
        current_price=input_snapshot.current_price,
        feature_snapshot=input_snapshot.feature_snapshot,
        scan_result=input_snapshot.scan_result,
        position=input_snapshot.position,
        thesis=input_snapshot.thesis,
        account_equity_rub=input_snapshot.account_equity_rub,
        risk_policy_state=input_snapshot.risk_policy_state,
        market_is_fresh=input_snapshot.market_is_fresh,
        market_age_seconds=input_snapshot.market_age_seconds,
        freshness_issues=input_snapshot.freshness_issues,
        evaluation_end=input_snapshot.evaluation_end,
    )
    if (
        decision_input_fingerprint(
            reconstructed_context,
            version=decision.decision_version,
            policy_snapshot=policy,
        )
        != decision.input_fingerprint
    ):
        raise ValueError("reconstructed decision input fingerprint mismatch")
    return DecisionAuditRecord(
        account_id=row.account_id,
        decision=decision,
        created_at=_utc(row.created_at),
        risk_decision_id=exact_outcome.get("risk_decision_id") if outcome else None,
        risk_status=exact_outcome.get("risk_status") if outcome else None,
        approved_notional_rub=(
            exact_outcome.get("approved_notional_rub") if outcome else None
        ),
        paper_transaction_id=(
            exact_outcome.get("paper_transaction_id") if outcome else None
        ),
        position_id=exact_outcome.get("position_id") if outcome else None,
        execution_status=(
            exact_outcome.get("execution_status") if outcome else row.execution_status
        ),
        execution_error=exact_outcome.get("execution_error") if outcome else None,
    )


def _legacy_record(row: DecisionAuditRow) -> DecisionAuditRecord:
    if row.decision_payload is None:
        raise ValueError("legacy decision audit payload is missing")
    return DecisionAuditRecord(
        account_id=row.account_id,
        decision=DecisionResult.model_validate(row.decision_payload),
        created_at=_utc(row.created_at),
        risk_decision_id=row.risk_decision_id,
        risk_status=row.risk_status,
        approved_notional_rub=row.approved_notional_rub,
        paper_transaction_id=row.paper_transaction_id,
        position_id=row.position_id,
        execution_status=row.execution_status,
        execution_error=row.execution_error,
    )


class SQLAlchemyDecisionRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions
        self._context_cache: dict[str, DecisionAuditContext] = {}

    async def register_audit_context(
        self, context: DecisionAuditContext, policy_snapshot: dict
    ) -> DecisionAuditContext:
        expected_policy = content_fingerprint("POLICY", policy_snapshot)
        if expected_policy != context.policy_payload_fingerprint:
            raise ValueError("audit context policy fingerprint mismatch")
        async with self._sessions() as session, session.begin():
            await self._store_payloads(
                session,
                [("POLICY", policy_snapshot, expected_policy)],
                created_at=context.created_at,
            )
            existing = await session.get(DecisionAuditContextRow, context.account_id)
            if existing is not None:
                loaded = self._context(existing)
                if loaded != context:
                    raise ValueError("immutable decision audit context mismatch")
                self._context_cache[context.account_id] = loaded
                return loaded
            session.add(
                DecisionAuditContextRow(
                    account_id=context.account_id,
                    experiment_id=context.experiment_id,
                    run_id=context.run_id,
                    member_id=context.member_id,
                    strategy_config_fingerprint=context.strategy_config_fingerprint,
                    dataset_fingerprint=context.dataset_fingerprint,
                    dataset_manifest_fingerprint=context.dataset_manifest_fingerprint,
                    policy_payload_fingerprint=context.policy_payload_fingerprint,
                    context_fingerprint=context.context_fingerprint,
                    created_at=context.created_at,
                )
            )
        self._context_cache[context.account_id] = context
        return context

    async def save(
        self,
        account_id: str,
        decision: DecisionResult,
        thesis: TradeThesis | None,
    ) -> DecisionSaveResult:
        pieces = decision_payloads(decision)
        async with self._sessions() as session, session.begin():
            cached_context = self._context_cache.get(account_id)
            audit_context = (
                await session.get(DecisionAuditContextRow, account_id)
                if cached_context is None
                else None
            )
            if audit_context is None:
                if cached_context is None:
                    fallback = DecisionAuditContext(
                        account_id=account_id,
                        strategy_config_fingerprint=fingerprint(decision.policy_snapshot),
                        policy_payload_fingerprint=pieces["policy_fingerprint"],
                        created_at=decision.as_of,
                    )
                    await self._store_payloads(
                        session,
                        [("POLICY", pieces["policy"], pieces["policy_fingerprint"])],
                        created_at=decision.as_of,
                    )
                    audit_context = DecisionAuditContextRow(
                        account_id=account_id,
                        experiment_id=None,
                        run_id=None,
                        member_id=None,
                        strategy_config_fingerprint=fallback.strategy_config_fingerprint,
                        dataset_fingerprint=None,
                        dataset_manifest_fingerprint=None,
                        policy_payload_fingerprint=fallback.policy_payload_fingerprint,
                        context_fingerprint=fallback.context_fingerprint,
                        created_at=decision.as_of,
                    )
                    session.add(audit_context)
                    self._context_cache[account_id] = fallback
                    cached_context = fallback
            else:
                cached_context = self._context(audit_context)
                self._context_cache[account_id] = cached_context
            assert cached_context is not None
            if cached_context.policy_payload_fingerprint != pieces["policy_fingerprint"]:
                raise ValueError("decision policy differs from immutable audit context")
            await self._store_payloads(
                session,
                [
                    ("MARKET_INPUT", pieces["market"], pieces["market_fingerprint"]),
                ],
                created_at=decision.as_of,
            )
            context_bytes, _ = compress_payload(pieces["context"])
            row = DecisionAuditRow(
                decision_id=decision.decision_id,
                account_id=account_id,
                symbol=decision.symbol.value,
                as_of=decision.as_of,
                action=decision.action.value,
                confidence=decision.confidence,
                thesis_id=decision.thesis_id,
                reason_codes=list(decision.reason_codes),
                decision_version=decision.decision_version,
                input_fingerprint=decision.input_fingerprint,
                decision_payload=None,
                audit_schema_version=AUDIT_SCHEMA_VERSION,
                policy_payload_fingerprint=pieces["policy_fingerprint"],
                market_payload_fingerprint=pieces["market_fingerprint"],
                feature_snapshot_fingerprint=pieces["feature_fingerprint"],
                scanner_snapshot_fingerprint=pieces["scanner_fingerprint"],
                context_fingerprint=pieces["context_fingerprint"],
                context_payload=context_bytes,
                invalidation=decision.invalidation,
                stop_reference=decision.stop_reference,
                take_profit_reference=decision.take_profit_reference,
                max_holding_seconds=(
                    int(decision.max_holding_period.total_seconds())
                    if decision.max_holding_period is not None
                    else None
                ),
                integrity_state="VALID",
                execution_status=(
                    "PENDING" if decision.action.executable else "NOT_EXECUTABLE"
                ),
                created_at=decision.as_of,
                updated_at=decision.as_of,
            )
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect in {"postgresql", "sqlite"}:
                insert_statement = (
                    postgresql_insert(DecisionAuditRow)
                    if dialect == "postgresql"
                    else sqlite_insert(DecisionAuditRow)
                )
                row_values = {
                    column.name: getattr(row, column.name)
                    for column in DecisionAuditRow.__table__.columns
                }
                inserted = await session.scalar(
                    insert_statement.values(row_values)
                    .on_conflict_do_nothing(
                        index_elements=["decision_id", "account_id"]
                    )
                    .returning(DecisionAuditRow.decision_id)
                )
                if inserted is None:
                    existing = await session.get(
                        DecisionAuditRow, (decision.decision_id, account_id)
                    )
                    if existing is None:
                        raise ValueError("decision conflict row is unavailable")
                    record = await self._load_record(session, existing)
                    if record.decision.input_fingerprint != decision.input_fingerprint:
                        raise ValueError("duplicate decision identity has different input")
                    return DecisionSaveResult(record, False)
            else:
                existing = await session.get(
                    DecisionAuditRow, (decision.decision_id, account_id)
                )
                if existing is not None:
                    record = await self._load_record(session, existing)
                    if record.decision.input_fingerprint != decision.input_fingerprint:
                        raise ValueError("duplicate decision identity has different input")
                    return DecisionSaveResult(record, False)
                session.add(row)
            if thesis is not None:
                thesis_row = await session.get(
                    DecisionThesisRow, (thesis.thesis_id, account_id)
                )
                if thesis_row is None:
                    session.add(
                        DecisionThesisRow(
                            thesis_id=thesis.thesis_id,
                            account_id=account_id,
                            symbol=thesis.symbol.value,
                            created_at=thesis.created_at,
                            decision_version=thesis.decision_version,
                            originating_decision_id=thesis.originating_decision_id,
                            thesis_payload=thesis.model_dump(mode="json"),
                        )
                    )
            return DecisionSaveResult(
                DecisionAuditRecord(
                    account_id=account_id,
                    decision=decision,
                    created_at=decision.as_of,
                    execution_status=(
                        "PENDING" if decision.action.executable else "NOT_EXECUTABLE"
                    ),
                ),
                True,
            )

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
        if paper_transaction_id is not None and risk_decision_id is None:
            raise ValueError("execution linkage requires a RiskDecision")
        values = {
            "risk_decision_id": risk_decision_id,
            "risk_status": risk_status,
            "approved_notional_rub": approved_notional_rub,
            "paper_transaction_id": paper_transaction_id,
            "position_id": position_id,
            "execution_status": execution_status,
            "execution_error": execution_error[:500] if execution_error else None,
        }
        outcome_fingerprint = fingerprint(values)
        outcome_payload, _ = compress_payload(values)
        async with self._sessions() as session, session.begin():
            row = await session.get(DecisionAuditRow, (decision_id, account_id))
            if row is None:
                raise ValueError("decision audit not found")
            if row.audit_schema_version != AUDIT_SCHEMA_VERSION:
                row.risk_decision_id = risk_decision_id
                row.risk_status = risk_status
                row.approved_notional_rub = approved_notional_rub
                row.paper_transaction_id = paper_transaction_id
                row.position_id = position_id
                row.execution_status = execution_status
                row.execution_error = values["execution_error"]
                row.updated_at = updated_at
                await session.flush()
                return _legacy_record(row)
            outcome = await session.get(
                DecisionAuditOutcomeRow, (decision_id, account_id)
            )
            if outcome is not None:
                if outcome.outcome_fingerprint != outcome_fingerprint:
                    raise ValueError("immutable decision outcome mismatch")
            else:
                outcome = DecisionAuditOutcomeRow(
                    decision_id=decision_id,
                    account_id=account_id,
                    **values,
                    outcome_payload=outcome_payload,
                    outcome_fingerprint=outcome_fingerprint,
                    created_at=updated_at,
                )
                session.add(outcome)
                await session.flush()
            return await self._load_record(session, row, outcome=outcome)

    async def get(
        self, account_id: str, decision_id: str
    ) -> DecisionAuditRecord | None:
        async with self._sessions() as session:
            row = await session.get(DecisionAuditRow, (decision_id, account_id))
            return await self._load_record(session, row) if row is not None else None

    async def get_for_evaluation(
        self,
        account_id: str,
        symbol: str,
        as_of: datetime,
        decision_version: str,
    ) -> DecisionAuditRecord | None:
        statement = (
            select(DecisionAuditRow)
            .where(
                DecisionAuditRow.account_id == account_id,
                DecisionAuditRow.symbol == symbol,
                DecisionAuditRow.as_of == as_of,
                DecisionAuditRow.decision_version == decision_version,
            )
            .order_by(DecisionAuditRow.decision_id)
            .limit(2)
        )
        async with self._sessions() as session:
            rows = list((await session.scalars(statement)).all())
            if len(rows) > 1:
                raise ValueError("ambiguous decision evaluation identity")
            return await self._load_record(session, rows[0]) if rows else None

    async def get_thesis(
        self, account_id: str, thesis_id: str
    ) -> TradeThesis | None:
        async with self._sessions() as session:
            row = await session.get(DecisionThesisRow, (thesis_id, account_id))
        return TradeThesis.model_validate(row.thesis_payload) if row is not None else None

    async def list_decisions(self, account_id: str) -> list[DecisionAuditRecord]:
        return [record async for record in self.iter_decisions(account_id)]

    async def iter_decisions(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionAuditRecord]:
        market_alias = aliased(DecisionAuditPayloadRow)
        policy_alias = aliased(DecisionAuditPayloadRow)
        statement = (
            select(DecisionAuditRow, market_alias, policy_alias, DecisionAuditOutcomeRow)
            .outerjoin(
                market_alias,
                market_alias.payload_fingerprint
                == DecisionAuditRow.market_payload_fingerprint,
            )
            .outerjoin(
                policy_alias,
                policy_alias.payload_fingerprint
                == DecisionAuditRow.policy_payload_fingerprint,
            )
            .outerjoin(
                DecisionAuditOutcomeRow,
                (DecisionAuditOutcomeRow.decision_id == DecisionAuditRow.decision_id)
                & (DecisionAuditOutcomeRow.account_id == DecisionAuditRow.account_id),
            )
            .where(DecisionAuditRow.account_id == account_id)
            .order_by(
                DecisionAuditRow.as_of,
                DecisionAuditRow.symbol,
                DecisionAuditRow.decision_id,
            )
            .execution_options(yield_per=batch_size)
        )
        async with self._sessions() as session:
            rows = await session.stream(statement)
            async for row, market, policy, outcome in rows:
                if row.audit_schema_version == AUDIT_SCHEMA_VERSION:
                    if market is None or policy is None:
                        raise ValueError("compact audit payload reference is missing")
                    yield _compact_record(row, market, policy, outcome)
                else:
                    yield _legacy_record(row)

    async def append_correction(
        self, correction: DecisionAuditCorrection
    ) -> DecisionAuditCorrection:
        async with self._sessions() as session, session.begin():
            decision = await session.get(
                DecisionAuditRow, (correction.decision_id, correction.account_id)
            )
            if decision is None:
                raise ValueError("decision audit not found")
            same_id = await session.get(
                DecisionAuditCorrectionRow, correction.correction_id
            )
            if same_id is not None:
                loaded = self._correction(same_id)
                if loaded != correction:
                    raise ValueError("immutable decision audit correction mismatch")
                return loaded
            if correction.supersedes_correction_id is not None:
                superseded = await session.get(
                    DecisionAuditCorrectionRow,
                    correction.supersedes_correction_id,
                )
                if (
                    superseded is None
                    or superseded.account_id != correction.account_id
                    or superseded.decision_id != correction.decision_id
                ):
                    raise ValueError("superseded correction is not in this audit chain")
            existing = await session.scalar(
                select(DecisionAuditCorrectionRow).where(
                    DecisionAuditCorrectionRow.correction_fingerprint
                    == correction.correction_fingerprint
                )
            )
            if existing is not None:
                return self._correction(existing)
            row = DecisionAuditCorrectionRow(
                correction_id=correction.correction_id,
                decision_id=correction.decision_id,
                account_id=correction.account_id,
                supersedes_correction_id=correction.supersedes_correction_id,
                reason=correction.reason,
                correction_payload=correction.payload,
                correction_fingerprint=correction.correction_fingerprint,
                created_at=correction.created_at,
            )
            session.add(row)
        return correction

    async def iter_history(
        self, account_id: str, *, batch_size: int = 1000
    ) -> AsyncIterator[DecisionHistoryItem]:
        async with self._sessions() as session:
            context_row = await session.get(DecisionAuditContextRow, account_id)
            context = self._context(context_row) if context_row is not None else None
        async for record in self.iter_decisions(account_id, batch_size=batch_size):
            trade_result = None
            if record.paper_transaction_id is not None:
                async with self._sessions() as session:
                    fill = await session.get(
                        PaperTransactionRow, record.paper_transaction_id
                    )
                    if fill is not None:
                        trade_result = str(fill.realized_pnl_rub - fill.fee_rub)
            yield history_item(
                record,
                context=context,
                integrity_state="VALID",
                trade_result_rub=trade_result,
            )

    async def _load_record(
        self,
        session: AsyncSession,
        row: DecisionAuditRow,
        *,
        outcome: DecisionAuditOutcomeRow | None = None,
    ) -> DecisionAuditRecord:
        if row.audit_schema_version != AUDIT_SCHEMA_VERSION:
            return _legacy_record(row)
        market = await session.get(
            DecisionAuditPayloadRow, row.market_payload_fingerprint
        )
        policy = await session.get(
            DecisionAuditPayloadRow, row.policy_payload_fingerprint
        )
        if market is None or policy is None:
            raise ValueError("compact audit payload reference is missing")
        if outcome is None:
            outcome = await session.get(
                DecisionAuditOutcomeRow, (row.decision_id, row.account_id)
            )
        return _compact_record(row, market, policy, outcome)

    async def _store_payloads(
        self,
        session: AsyncSession,
        payloads: list[tuple[str, Any, str]],
        *,
        created_at: datetime,
    ) -> None:
        values = []
        seen = set()
        for payload_type, payload, payload_fingerprint in payloads:
            if payload_fingerprint in seen:
                continue
            seen.add(payload_fingerprint)
            compressed, uncompressed = compress_payload(payload)
            values.append(
                {
                    "payload_fingerprint": payload_fingerprint,
                    "payload_type": payload_type,
                    "schema_version": PAYLOAD_SCHEMA_VERSION,
                    "compression": COMPRESSION,
                    "payload_bytes": compressed,
                    "uncompressed_bytes": uncompressed,
                    "created_at": created_at,
                }
            )
        dialect = session.bind.dialect.name if session.bind is not None else ""
        if dialect in {"postgresql", "sqlite"}:
            statement = (
                postgresql_insert(DecisionAuditPayloadRow)
                if dialect == "postgresql"
                else sqlite_insert(DecisionAuditPayloadRow)
            ).values(values)
            await session.execute(
                statement.on_conflict_do_nothing(
                    index_elements=["payload_fingerprint"]
                )
            )
            return
        for value in values:
            if await session.get(
                DecisionAuditPayloadRow, value["payload_fingerprint"]
            ) is None:
                session.add(DecisionAuditPayloadRow(**value))

    @staticmethod
    def _context(row: DecisionAuditContextRow) -> DecisionAuditContext:
        context = DecisionAuditContext(
            account_id=row.account_id,
            experiment_id=row.experiment_id,
            run_id=row.run_id,
            member_id=row.member_id,
            strategy_config_fingerprint=row.strategy_config_fingerprint,
            dataset_fingerprint=row.dataset_fingerprint,
            dataset_manifest_fingerprint=row.dataset_manifest_fingerprint,
            policy_payload_fingerprint=row.policy_payload_fingerprint,
            created_at=_utc(row.created_at),
        )
        if context.context_fingerprint != row.context_fingerprint:
            raise ValueError("decision audit context fingerprint mismatch")
        return context

    @staticmethod
    def _correction(row: DecisionAuditCorrectionRow) -> DecisionAuditCorrection:
        return DecisionAuditCorrection(
            correction_id=row.correction_id,
            account_id=row.account_id,
            decision_id=row.decision_id,
            supersedes_correction_id=row.supersedes_correction_id,
            reason=row.reason,
            payload=row.correction_payload,
            created_at=_utc(row.created_at),
            correction_fingerprint=row.correction_fingerprint,
        )
