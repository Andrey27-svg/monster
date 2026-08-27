from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from monster.decision.models import DecisionAuditRecord, DecisionInputSnapshot
from monster.experiment.fingerprint import canonical_value, fingerprint
from monster.market.models import Symbol


AUDIT_SCHEMA_VERSION = "compact-v1"
PAYLOAD_SCHEMA_VERSION = "audit-payload-v1"
COMPRESSION = "gzip-6"


class DecisionAuditContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    experiment_id: str | None = None
    run_id: str | None = None
    member_id: str | None = None
    strategy_config_fingerprint: str = Field(min_length=64, max_length=64)
    dataset_fingerprint: str | None = Field(default=None, min_length=64, max_length=64)
    dataset_manifest_fingerprint: str | None = Field(
        default=None, min_length=64, max_length=64
    )
    policy_payload_fingerprint: str = Field(min_length=64, max_length=64)
    created_at: datetime

    @property
    def context_fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="python", exclude={"created_at"}))


class DecisionHistoryItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision_id: str
    experiment_id: str | None = None
    run_id: str | None = None
    member_id: str | None = None
    timestamp: datetime
    symbol: Symbol
    action: str
    confidence: str
    rationale: tuple[str, ...]
    thesis_id: str | None = None
    risk_outcome: str | None = None
    execution_status: str
    paper_transaction_id: str | None = None
    position_id: str | None = None
    trade_result_rub: str | None = None
    integrity_state: str
    dataset_fingerprint: str | None = None
    dataset_manifest_fingerprint: str | None = None
    strategy_config_fingerprint: str | None = None


class DecisionAuditCorrection(BaseModel):
    model_config = ConfigDict(frozen=True)

    correction_id: str
    account_id: str
    decision_id: str
    supersedes_correction_id: str | None = None
    reason: str = Field(min_length=1, max_length=500)
    payload: dict[str, Any]
    created_at: datetime
    correction_fingerprint: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def validate_fingerprint(self) -> "DecisionAuditCorrection":
        expected = audit_correction_fingerprint(
            correction_id=self.correction_id,
            account_id=self.account_id,
            decision_id=self.decision_id,
            supersedes_correction_id=self.supersedes_correction_id,
            reason=self.reason,
            payload=self.payload,
            created_at=self.created_at,
        )
        if self.correction_fingerprint != expected:
            raise ValueError("decision audit correction fingerprint mismatch")
        return self


def audit_correction_fingerprint(
    *,
    correction_id: str,
    account_id: str,
    decision_id: str,
    supersedes_correction_id: str | None,
    reason: str,
    payload: dict[str, Any],
    created_at: datetime,
) -> str:
    return fingerprint(
        {
            "correction_id": correction_id,
            "account_id": account_id,
            "decision_id": decision_id,
            "supersedes_correction_id": supersedes_correction_id,
            "reason": reason,
            "payload": payload,
            "created_at": created_at,
        }
    )


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        canonical_value(value),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def content_fingerprint(payload_type: str, value: Any) -> str:
    return fingerprint(
        {
            "payload_type": payload_type,
            "schema_version": PAYLOAD_SCHEMA_VERSION,
            "payload": value,
        }
    )


def compress_payload(value: Any) -> tuple[bytes, int]:
    raw = canonical_json_bytes(value)
    return gzip.compress(raw, compresslevel=6, mtime=0), len(raw)


def decompress_payload(value: bytes) -> Any:
    return json.loads(gzip.decompress(value))


def decision_payloads(decision) -> dict[str, Any]:
    snapshot = decision.input_snapshot.model_dump(mode="json")
    feature = snapshot.pop("feature_snapshot")
    scanner = snapshot.pop("scan_result")
    market = {"feature_snapshot": feature, "scan_result": scanner}
    context = {
        "input_snapshot": snapshot,
        "decision_output": {
            "confidence": str(decision.confidence),
            "invalidation": decision.invalidation,
            "stop_reference": (
                str(decision.stop_reference)
                if decision.stop_reference is not None
                else None
            ),
            "take_profit_reference": (
                str(decision.take_profit_reference)
                if decision.take_profit_reference is not None
                else None
            ),
            "max_holding_seconds": (
                int(decision.max_holding_period.total_seconds())
                if decision.max_holding_period is not None
                else None
            ),
        },
    }
    return {
        "policy": decision.policy_snapshot,
        "market": market,
        "context": context,
        "policy_fingerprint": content_fingerprint("POLICY", decision.policy_snapshot),
        "market_fingerprint": content_fingerprint("MARKET_INPUT", market),
        "feature_fingerprint": fingerprint(feature),
        "scanner_fingerprint": fingerprint(scanner),
        "context_fingerprint": content_fingerprint("DECISION_CONTEXT", context),
    }


def reconstructed_input_snapshot(
    *, market_payload: dict[str, Any], context_payload: dict[str, Any]
) -> DecisionInputSnapshot:
    input_snapshot = context_payload.get("input_snapshot", context_payload)
    return DecisionInputSnapshot.model_validate(
        {
            **input_snapshot,
            "feature_snapshot": market_payload["feature_snapshot"],
            "scan_result": market_payload["scan_result"],
        }
    )


def history_item(
    record: DecisionAuditRecord,
    *,
    context: DecisionAuditContext | None,
    integrity_state: str,
    trade_result_rub: str | None = None,
) -> DecisionHistoryItem:
    return DecisionHistoryItem(
        decision_id=record.decision.decision_id,
        experiment_id=context.experiment_id if context else None,
        run_id=context.run_id if context else None,
        member_id=context.member_id if context else None,
        timestamp=record.decision.as_of.astimezone(UTC),
        symbol=record.decision.symbol,
        action=record.decision.action.value,
        confidence=str(record.decision.confidence),
        rationale=record.decision.reason_codes,
        thesis_id=record.decision.thesis_id,
        risk_outcome=record.risk_status,
        execution_status=record.execution_status,
        paper_transaction_id=record.paper_transaction_id,
        position_id=record.position_id,
        trade_result_rub=trade_result_rub,
        integrity_state=integrity_state,
        dataset_fingerprint=context.dataset_fingerprint if context else None,
        dataset_manifest_fingerprint=(
            context.dataset_manifest_fingerprint if context else None
        ),
        strategy_config_fingerprint=(
            context.strategy_config_fingerprint if context else None
        ),
    )
