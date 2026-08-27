from __future__ import annotations

import uuid
from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.integrity.models import (
    ForwardIntegritySnapshot,
    ForwardNCheckpoint,
    ForwardTrialEvent,
    ForwardTrialEventType,
    IntegrityStatus,
)
from monster.integrity.repository import ForwardIntegrityRepository


_NAMESPACE = uuid.UUID("ef7e2925-84d0-466f-8ec1-63c7a9a100fe")
COMPUTED_FROM = "distinct(enrollment_id,trade_id) with valid TRADE_COMPLETED event"


class ForwardIntegrityError(RuntimeError):
    pass


class ForwardIntegrityService:
    """Append-only authoritative-N calculator; invalidation never erases history."""

    def __init__(self, repository: ForwardIntegrityRepository) -> None:
        self.repository = repository

    async def append(
        self,
        *,
        experiment_id: str,
        event_type: ForwardTrialEventType,
        event_time: datetime,
        source: str,
        enrollment_id: str | None = None,
        trade_id: str | None = None,
        reason: str | None = None,
        recorded_at: datetime | None = None,
    ) -> ForwardTrialEvent:
        recorded = (recorded_at or datetime.now(UTC)).astimezone(UTC)
        events = await self.repository.list_events(experiment_id)
        sequence = max((item.sequence for item in events), default=0) + 1
        value = self.build_event(
            experiment_id=experiment_id, event_type=event_type,
            event_time=event_time, source=source, sequence=sequence,
            enrollment_id=enrollment_id, trade_id=trade_id, reason=reason,
            recorded_at=recorded,
        )
        existing = next((item for item in events if item.event_id == value.event_id), None)
        if existing is not None:
            return existing
        await self.repository.append_event(value)
        return value

    @staticmethod
    def build_event(
        *, experiment_id: str, event_type: ForwardTrialEventType,
        event_time: datetime, source: str, sequence: int,
        enrollment_id: str | None = None, trade_id: str | None = None,
        reason: str | None = None, recorded_at: datetime,
    ) -> ForwardTrialEvent:
        recorded = recorded_at.astimezone(UTC)
        identity = {
            "experiment_id": experiment_id, "enrollment_id": enrollment_id,
            "trade_id": trade_id, "event_type": event_type.value,
            "event_time": event_time.astimezone(UTC), "source": source, "reason": reason,
        }
        event_id = str(uuid.uuid5(_NAMESPACE, f"event:{fingerprint(identity)}"))
        payload = {**identity, "event_id": event_id, "recorded_at": recorded, "sequence": sequence}
        return ForwardTrialEvent(**payload, fingerprint=fingerprint(payload))

    @staticmethod
    def _ledger_fingerprint(events: list[ForwardTrialEvent]) -> str:
        return fingerprint([item.fingerprint for item in events])

    @staticmethod
    def authoritative_identities(events: list[ForwardTrialEvent]) -> set[tuple[str, str]]:
        return {
            (item.enrollment_id, item.trade_id)
            for item in events
            if item.event_type is ForwardTrialEventType.TRADE_COMPLETED
            and item.enrollment_id is not None and item.trade_id is not None
        }

    async def snapshot(
        self,
        experiment_id: str,
        *,
        now: datetime | None = None,
        record_checkpoint: bool = True,
    ) -> ForwardIntegritySnapshot:
        detected = (now or datetime.now(UTC)).astimezone(UTC)
        events = await self.repository.list_events(experiment_id)
        checkpoints = await self.repository.list_checkpoints(experiment_id)
        identities = self.authoritative_identities(events)
        n = len(identities)
        last_sequence = max((item.sequence for item in events), default=0)
        ledger_fp = self._ledger_fingerprint(events)
        last = checkpoints[-1] if checkpoints else None
        last_n = last.authoritative_n if last else None
        sequences = [item.sequence for item in events]
        sequence_valid = sequences == sorted(set(sequences)) and (
            not sequences or sequences == list(range(1, max(sequences) + 1))
        )
        if not sequence_valid:
            status = IntegrityStatus.INTEGRITY_ERROR_LEDGER_SEQUENCE
            reason = "ledger sequence is duplicated, out of order, or has gaps"
        elif last_n is not None and n < last_n:
            status = IntegrityStatus.INTEGRITY_ERROR_N_REGRESSION
            reason = "current authoritative N is below the last durable checkpoint"
        elif not events and not checkpoints:
            status = IntegrityStatus.UNINITIALIZED
            reason = "forward trial ledger has not been initialized from verified evidence"
        else:
            status = IntegrityStatus.CONSISTENT
            reason = None
        completed_events = sum(
            item.event_type is ForwardTrialEventType.TRADE_COMPLETED for item in events
        )
        value = ForwardIntegritySnapshot(
            experiment_id=experiment_id, status=status,
            research_fail_closed=status is not IntegrityStatus.CONSISTENT,
            authoritative_n=n, computed_from=COMPUTED_FROM,
            ledger_last_sequence=last_sequence, ledger_fingerprint=ledger_fp,
            last_confirmed_n=last_n, current_n=n,
            delta=(n - last_n if last_n is not None else None), reason=reason,
            detected_at=detected,
            duplicate_completed_events=max(0, completed_events - n),
            invalidated_events=sum(item.event_type is ForwardTrialEventType.INVALIDATED for item in events),
        )
        if record_checkpoint and status is IntegrityStatus.CONSISTENT and (
            last is None or last.authoritative_n != n or last.ledger_fingerprint != ledger_fp
        ):
            await self.record_checkpoint(
                experiment_id, now=detected, reason="AUTHORITATIVE_REPORT",
                authoritative_n=n, ledger_last_sequence=last_sequence,
                ledger_fingerprint=ledger_fp,
            )
        return value

    async def record_checkpoint(
        self, experiment_id: str, *, now: datetime, reason: str,
        authoritative_n: int | None = None,
        ledger_last_sequence: int | None = None,
        ledger_fingerprint: str | None = None,
    ) -> ForwardNCheckpoint:
        if authoritative_n is None or ledger_last_sequence is None or ledger_fingerprint is None:
            value = await self.snapshot(experiment_id, now=now, record_checkpoint=False)
            if value.status is not IntegrityStatus.CONSISTENT:
                raise ForwardIntegrityError(
                    f"cannot checkpoint non-consistent ledger: {value.status.value}"
                )
            authoritative_n = value.authoritative_n
            ledger_last_sequence = value.ledger_last_sequence
            ledger_fingerprint = value.ledger_fingerprint
        body = {
            "experiment_id": experiment_id, "authoritative_n": authoritative_n,
            "ledger_last_sequence": ledger_last_sequence,
            "ledger_fingerprint": ledger_fingerprint,
            "recorded_at": now.astimezone(UTC), "reason": reason,
        }
        checkpoint_id = str(uuid.uuid5(_NAMESPACE, f"checkpoint:{fingerprint(body)}"))
        checkpoint = ForwardNCheckpoint(
            checkpoint_id=checkpoint_id, **body,
            fingerprint=fingerprint({**body, "checkpoint_id": checkpoint_id}),
        )
        await self.repository.append_checkpoint(checkpoint)
        return checkpoint

    async def validate_cached_n(self, experiment_id: str, cached_n: int) -> int:
        value = await self.snapshot(experiment_id, record_checkpoint=False)
        if cached_n != value.authoritative_n:
            raise ForwardIntegrityError(
                f"STALE_CACHED_N_REJECTED: cached={cached_n}, authoritative={value.authoritative_n}"
            )
        return value.authoritative_n
