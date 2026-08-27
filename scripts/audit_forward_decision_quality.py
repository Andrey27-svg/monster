"""Read-only entry-time Decision Quality audit for the sealed Phase 8.6 sample."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.decision_quality.classifier import DecisionQualityClassifier
from monster.decision_quality.models import EntryDecisionEvidence, Outcome
from monster.storage.database import create_database_engine, create_session_factory
from monster.storage.forward import SQLAlchemyForwardRepository


EXPERIMENT_ID = "865af814-d8c4-5024-8758-fc0c76d6b689"


def _number(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _nested(values: dict[str, Any], *keys: str) -> Any:
    current: Any = values
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _first(values: dict[str, Any], paths: tuple[tuple[str, ...], ...]) -> Any:
    for path in paths:
        value = _nested(values, *path)
        if value is not None:
            return value
    return None


def build_entry_evidence(enrollment) -> tuple[EntryDecisionEvidence | None, tuple[str, ...]]:
    snapshot = enrollment.entry_snapshot
    if snapshot is None:
        return None, ("MISSING_FROZEN_ENTRY_SNAPSHOT",)
    feature = snapshot.feature_snapshot or {}
    scanner = snapshot.scanner_snapshot or {}
    quality = snapshot.data_quality or {}
    missing = []
    checks = {
        "MISSING_FEATURE_SNAPSHOT": bool(feature),
        "MISSING_SCANNER_SNAPSHOT": bool(scanner),
        "MISSING_DECISION_ID": bool(snapshot.decision_id),
        "MISSING_DECISION_INPUT_FINGERPRINT": bool(snapshot.decision_input_fingerprint),
        "MISSING_RISK_DECISION_ID": bool(snapshot.risk_decision_id),
        "MISSING_RISK_STATUS": bool(snapshot.risk_status),
        "MISSING_ENTRY_DATA_QUALITY": bool(quality),
        "MISSING_RUNTIME_STATE": bool(snapshot.runtime_state),
        "MISSING_COMPONENT_FINGERPRINTS": bool(snapshot.component_fingerprints),
        "MISSING_MARKET_CONTEXT": bool(snapshot.regime_state or snapshot.shock_state),
        "MISSING_EXECUTION_ESTIMATE": bool(snapshot.entry_price and snapshot.approved_notional_rub >= 0),
    }
    missing.extend(key for key, present in checks.items() if not present)
    scanner_score = _number(_first(scanner, (
        ("score",), ("total_score",), ("monster_score",), ("opportunity_score",),
    )))
    features = feature.get("features", feature) if isinstance(feature, dict) else {}
    momentum = _first(scanner, (("momentum_confirmed",), ("components", "momentum", "passed")))
    trend = _first(scanner, (("trend_confirmed",), ("components", "trend", "passed")))
    volume = _first(scanner, (("volume_confirmed",), ("components", "volume", "passed")))
    breakout = _first(scanner, (("breakout_confirmed",), ("components", "breakout", "passed")))
    # If the old scanner did not store named booleans, do not infer them from the
    # later outcome.  Entry feature presence can support an available-but-unknown
    # confirmation, which the classifier treats conservatively.
    is_fresh = quality.get("is_fresh")
    if is_fresh is None:
        is_fresh = quality.get("fresh")
    if is_fresh is None:
        is_fresh = snapshot.runtime_state == "LIVE" and not snapshot.recovered_after_entry
    quality_state = str(quality.get("state") or quality.get("quality") or "GOOD")
    if quality_state == "READY":
        quality_state = "GOOD"
    if missing:
        quality_state = "INCOMPLETE"
    value = EntryDecisionEvidence(
        evidence_id=snapshot.snapshot_id,
        enrollment_id=enrollment.enrollment_id, trade_id=enrollment.trade_id,
        as_of=snapshot.as_of, captured_at=snapshot.captured_at,
        features_available=bool(features), scanner_seen=True if scanner else None,
        scanner_score=scanner_score,
        momentum_confirmed=momentum if isinstance(momentum, bool) else None,
        trend_confirmed=trend if isinstance(trend, bool) else None,
        volume_confirmed=volume if isinstance(volume, bool) else None,
        breakout_confirmed=breakout if isinstance(breakout, bool) else None,
        market_fresh=bool(is_fresh), data_quality=quality_state,
        baseline_decision="ENTER", decision_reasons=snapshot.decision_reasons,
        risk_status=snapshot.risk_status,
        capacity_available=snapshot.approved_notional_rub > 0,
        regime_state=snapshot.regime_state,
        regime_compatible=None,
        shock_state=snapshot.shock_state,
        pump_state=None, entry_lateness_seconds=None,
        overextension_fraction=None, expected_edge_after_costs_rub=None,
        estimated_costs_rub=None,
        market_context_available=bool(snapshot.regime_state or snapshot.shock_state),
        execution_estimate_available=bool(snapshot.entry_price and snapshot.approved_notional_rub >= 0),
        source_fingerprint=snapshot.fingerprint,
    )
    return value, tuple(missing)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        repository = SQLAlchemyForwardRepository(create_session_factory(engine))
        experiment = await repository.latest_experiment(args.experiment_id)
        if experiment is None:
            raise RuntimeError("forward experiment not found")
        enrollments = await repository.list_enrollments(args.experiment_id)
        results = {item.enrollment_id: item for item in await repository.list_results(args.experiment_id)}
        classifier = DecisionQualityClassifier()
        rows = []
        quality_counts = Counter()
        missing_counts = Counter()
        unknown_reason_counts = Counter()
        for enrollment in enrollments:
            result = results.get(enrollment.enrollment_id)
            if result is None:
                continue
            entry, missing = build_entry_evidence(enrollment)
            outcome = Outcome.WIN if result.net_pnl_rub > 0 else Outcome.LOSS if result.net_pnl_rub < 0 else Outcome.FLAT
            if entry is None:
                quality = "UNKNOWN"
                reasons = ("DATA_QUALITY_LIMITATION",)
                process_fp = None
                outcome_fp = fingerprint({"trade_id": result.trade_id, "outcome": outcome.value})
                matrix = "UNRESOLVED"
            else:
                assessment = classifier.assess(entry, outcome=outcome, assessed_at=datetime.now(UTC))
                quality = assessment.process_quality.value
                reasons = tuple(item.value for item in assessment.process_reasons)
                process_fp = assessment.process_input_fingerprint
                outcome_fp = assessment.outcome_fingerprint
                matrix = assessment.process_outcome_matrix.value
            quality_counts[quality] += 1
            missing_counts.update(missing)
            if quality == "UNKNOWN":
                unknown_reason_counts.update(reasons)
            rows.append({
                "trade_id": enrollment.trade_id, "symbol": enrollment.symbol.value,
                "entry_time": enrollment.entry_time, "exit_time": result.exit_time,
                "outcome": outcome.value, "process_quality": quality,
                "reason_labels": reasons,
                "entry_snapshot_exists": enrollment.entry_snapshot is not None,
                "entry_evidence_complete": not missing and quality != "UNKNOWN",
                "missing_entry_evidence": missing,
                "process_fingerprint": process_fp,
                "outcome_fingerprint": outcome_fp,
                "process_outcome_matrix": matrix,
            })
        payload = {
            "mode": "READ_ONLY_DIAGNOSTIC",
            "experiment_id": experiment.experiment_id,
            "experiment_fingerprint": experiment.fingerprint,
            "baseline_fingerprint": experiment.frozen.baseline_fingerprint,
            "financial_config_fingerprint": experiment.config_fingerprint,
            "trades": rows,
            "entry_snapshots_available": sum(item["entry_snapshot_exists"] for item in rows),
            "entry_evidence_complete": sum(item["entry_evidence_complete"] for item in rows),
            "quality_counts": dict(quality_counts),
            "missing_entry_evidence_counts": dict(missing_counts),
            "unknown_reason_counts": dict(unknown_reason_counts),
            "post_exit_gaps_used": False,
            "source_trades_mutated": False,
        }
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return payload
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment-id", default=EXPERIMENT_ID)
    parser.add_argument("--output", default="artifacts/phase9_5_1a/decision_quality_audit.json")
    payload = asyncio.run(run(parser.parse_args()))
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
