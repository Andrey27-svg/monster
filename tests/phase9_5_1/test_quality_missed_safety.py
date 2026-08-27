from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
import hashlib
import re

import pytest

from monster.decision_quality.classifier import DecisionQualityClassifier
from monster.decision_quality.models import (
    DecisionProcessQuality, EntryDecisionEvidence, Outcome, ProcessOutcomeCell, QualityReason,
)
from monster.pump.missed import DecisionTrace, MissedOpportunityClass, classify_missed_opportunity


NOW = datetime(2026, 8, 19, 15, tzinfo=UTC)


def evidence(**updates):
    values = dict(
        evidence_id="ev", enrollment_id="en", trade_id="trade", as_of=NOW,
        captured_at=NOW, features_available=True, scanner_seen=True,
        scanner_score=Decimal("0.8"), momentum_confirmed=True, trend_confirmed=True,
        volume_confirmed=True, breakout_confirmed=False, market_fresh=True,
        data_quality="GOOD", baseline_decision="ENTER", decision_reasons=("trend",),
        risk_status="APPROVED", capacity_available=True, regime_state="TREND",
        regime_compatible=True, shock_state="NONE", pump_state="BROAD_MOVE",
        entry_lateness_seconds=60, overextension_fraction=Decimal("0.005"),
        expected_edge_after_costs_rub=Decimal("1"), estimated_costs_rub=Decimal("0.1"),
        market_context_available=True, execution_estimate_available=True,
        source_fingerprint="f" * 64,
    )
    values.update(updates)
    return EntryDecisionEvidence(**values)


def trace(**updates):
    values = dict(
        pump_event_id="pump", symbol="BTC/USDT", as_of=NOW,
        market_event="STRONG_PUMP", did_scanner_see_asset=True, scanner_score=0.8,
        decision_evaluated=True, baseline_decision="ENTER", decision_reasons=(),
        risk_decision="APPROVED", risk_reasons=(), position_capacity=True,
        data_quality="GOOD", market_fresh=True, execution_status="NOT_FILLED",
        trade_opened=False,
    )
    values.update(updates)
    return DecisionTrace(**values)


def test_good_process():
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence())
    assert quality is DecisionProcessQuality.GOOD_PROCESS and not reasons


def test_acceptable_process():
    quality, _, _ = DecisionQualityClassifier().classify_process(evidence(momentum_confirmed=True, trend_confirmed=True, volume_confirmed=False, breakout_confirmed=False))
    assert quality is DecisionProcessQuality.ACCEPTABLE_PROCESS


def test_weak_process_late_entry():
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence(entry_lateness_seconds=301))
    assert quality is DecisionProcessQuality.WEAK_PROCESS and QualityReason.LATE_ENTRY in reasons


def test_chased_pump_bad_process():
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence(pump_state="STRONG_PUMP", entry_lateness_seconds=301))
    assert quality is DecisionProcessQuality.BAD_PROCESS and QualityReason.CHASED_PUMP in reasons


def test_costs_destroyed_edge():
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence(expected_edge_after_costs_rub=Decimal("0")))
    assert quality is DecisionProcessQuality.BAD_PROCESS
    assert QualityReason.COSTS_DESTROYED_EDGE in reasons


def test_regime_mismatch():
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence(regime_compatible=False))
    assert quality is DecisionProcessQuality.BAD_PROCESS and QualityReason.REGIME_MISMATCH in reasons


@pytest.mark.parametrize("field,value", [
    ("features_available", False), ("scanner_seen", None), ("baseline_decision", None),
    ("risk_status", None), ("market_context_available", False),
    ("execution_estimate_available", False), ("market_fresh", False),
    ("data_quality", "BROKEN"),
])
def test_unknown_only_for_insufficient_entry_evidence(field, value):
    quality, reasons, _ = DecisionQualityClassifier().classify_process(evidence(**{field: value}))
    assert quality is DecisionProcessQuality.UNKNOWN
    assert reasons[0] is QualityReason.DATA_QUALITY_LIMITATION


@pytest.mark.parametrize("outcome,cell", [
    (Outcome.WIN, ProcessOutcomeCell.GOOD_PROCESS_WIN),
    (Outcome.LOSS, ProcessOutcomeCell.GOOD_PROCESS_LOSS),
    (Outcome.FLAT, ProcessOutcomeCell.GOOD_PROCESS_FLAT),
])
def test_good_process_outcome_matrix(outcome, cell):
    assert DecisionQualityClassifier().assess(evidence(), outcome=outcome, assessed_at=NOW).process_outcome_matrix is cell


@pytest.mark.parametrize("outcome,cell", [
    (Outcome.WIN, ProcessOutcomeCell.BAD_PROCESS_WIN),
    (Outcome.LOSS, ProcessOutcomeCell.BAD_PROCESS_LOSS),
])
def test_bad_process_outcome_matrix(outcome, cell):
    value = evidence(regime_compatible=False)
    assert DecisionQualityClassifier().assess(value, outcome=outcome, assessed_at=NOW).process_outcome_matrix is cell


def test_outcome_cannot_change_process_inputs_or_quality():
    classifier = DecisionQualityClassifier()
    win = classifier.assess(evidence(), outcome=Outcome.WIN, assessed_at=NOW)
    loss = classifier.assess(evidence(), outcome=Outcome.LOSS, assessed_at=NOW)
    assert win.process_input_fingerprint == loss.process_input_fingerprint
    assert win.process_quality == loss.process_quality


@pytest.mark.parametrize("updates,expected", [
    ({"trade_opened": True}, MissedOpportunityClass.TRADED),
    ({"correct_no_trade": True}, MissedOpportunityClass.CORRECT_NO_TRADE),
    ({"did_scanner_see_asset": False}, MissedOpportunityClass.MISSED_BY_SCANNER),
    ({"baseline_decision": "NO_ENTER"}, MissedOpportunityClass.MISSED_BY_BASELINE),
    ({"risk_decision": "REJECTED"}, MissedOpportunityClass.BLOCKED_BY_RISK),
    ({"market_fresh": False}, MissedOpportunityClass.BLOCKED_BY_DATA),
    ({"position_capacity": False}, MissedOpportunityClass.BLOCKED_BY_CAPACITY),
    ({"detected_too_late": True}, MissedOpportunityClass.DETECTED_TOO_LATE),
    ({"execution_status": "UNKNOWN"}, MissedOpportunityClass.UNKNOWN),
])
def test_missed_opportunity_classifications(updates, expected):
    assert classify_missed_opportunity(trace(**updates)) is expected


def test_missed_opportunity_model_has_no_forward_n_field():
    assert "completed" not in DecisionTrace.model_fields
    assert "authoritative_n" not in DecisionTrace.model_fields


@pytest.mark.parametrize("path,expected_hash", [
    ("src/monster/decision/policy.py", "3181e92c1387677735e4a461f875907b184977371568cef3e9c67406eaa29588"),
    ("src/monster/scanner/service.py", "918e23172b023ddc09680d9b808e66dd6a3f5496d3711511533af67859df0495"),
    ("src/monster/risk/service.py", "d8b6e15c4f9b58609933c4eb3f195d3e917692cc6414b57e350b20e932557e2e"),
])
def test_financial_path_files_unchanged(path, expected_hash):
    assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected_hash


def test_shadow_modules_have_no_forbidden_dependencies():
    content = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for root in (Path("src/monster/pump"), Path("src/monster/decision_quality"), Path("src/monster/integrity"))
        for path in root.glob("*.py")
    )
    for forbidden in ("openai", "llm", "cuda", "torch", "place_order", "live_order"):
        assert re.search(rf"\b{re.escape(forbidden)}\b", content) is None
