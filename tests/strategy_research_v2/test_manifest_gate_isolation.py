from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from monster.strategy_research_v2.candidate import evaluate_candidate_gate
from monster.strategy_research_v2.configs import preregistered_v2_strategies
from monster.strategy_research_v2.manifest import make_v2_manifest
from monster.strategy_research_v2.models import CandidateGate, CandidateVerdict
from monster.strategy_research_v2.repository import (
    FileStrategyResearchV2Repository,
    ImmutableStrategyResearchV2Error,
)
from monster.strategy_research_v2.runner import run_bounded_sanity
from tests.strategy_research_v2.helpers import NOW, audit, evidence, passing_gate_inputs


@pytest.fixture(scope="module")
def manifest_and_report():
    strategies = preregistered_v2_strategies()
    overlap = audit()
    manifest = make_v2_manifest(
        audit=overlap,
        strategies=strategies,
        risk_config={"version": "shared-risk-fixture", "max_drawdown": "0.10"},
        created_at=NOW,
    )
    report = run_bounded_sanity(
        manifest=manifest,
        audit=overlap,
        strategies=strategies,
        evidence=(evidence(),),
    )
    return manifest, report


def test_immutable_preregistration_manifest(manifest_and_report):
    manifest, _ = manifest_and_report
    assert manifest.fingerprint == make_v2_manifest(
        audit=audit(),
        strategies=preregistered_v2_strategies(),
        risk_config={"version": "shared-risk-fixture", "max_drawdown": "0.10"},
        created_at=NOW,
    ).fingerprint


def test_common_execution_assumptions(manifest_and_report):
    manifest, _ = manifest_and_report
    assert manifest.execution.fee_bps == Decimal("10")
    assert manifest.execution.spread_bps == Decimal("5")
    assert manifest.execution.slippage_bps == Decimal("5")
    assert len({manifest.execution_fingerprint for _ in manifest.strategies}) == 1


def test_common_risk_contract(manifest_and_report):
    manifest, _ = manifest_and_report
    assert manifest.risk_config["version"] == "shared-risk-fixture"
    assert len(manifest.risk_fingerprint) == 64


def test_common_exit_protocol(manifest_and_report):
    manifest, report = manifest_and_report
    assert manifest.exit_config.max_holding_minutes == 60
    assert manifest.exit_config.partial_reward_risk == Decimal("1")
    assert all(
        decision.explanation.exit_protocol == "research-shared-exit-v1"
        for result in report.results for decision in result.decisions
    )


def test_coverage_aware_denominator(manifest_and_report):
    _, report = manifest_and_report
    coverage = report.results[0].coverage
    assert coverage.total_market_minutes == 60
    assert coverage.eligible_context_minutes == 0
    assert coverage.ineligible_minutes_missing_data == 60
    assert coverage.coverage_ratio == 0


def test_symbol_metrics_present_for_twelve_symbols(manifest_and_report):
    _, report = manifest_and_report
    assert all(len(result.by_symbol) == 12 for result in report.results)


def test_chronological_metrics_have_three_ordered_blocks(manifest_and_report):
    _, report = manifest_and_report
    assert tuple(report.results[0].by_chronological_block) == (
        "FIRST_THIRD", "MIDDLE_THIRD", "LAST_THIRD"
    )


def test_structured_trade_reason_explanation(manifest_and_report):
    _, report = manifest_and_report
    explanation = report.results[0].decisions[0].explanation
    assert explanation.strategy_id
    assert explanation.derivatives_context
    assert explanation.timeframe_context
    assert len(explanation.fingerprint) == 64


def test_candidate_gate_preregistered_before_result(manifest_and_report):
    manifest, report = manifest_and_report
    assert manifest.candidate_gate_fingerprint == report.candidate_selection.gate_fingerprint
    assert manifest.created_at <= report.started_at


def test_passing_candidate_gate_selects_shadow_candidate():
    coverage, metrics, symbols, blocks = passing_gate_inputs()
    verdict, failures = evaluate_candidate_gate(
        gate=CandidateGate(), coverage=coverage, metrics=metrics,
        by_symbol=symbols, by_block=blocks,
    )
    assert verdict is CandidateVerdict.SHADOW_CANDIDATE
    assert failures == ()


def test_failed_candidate_is_not_selected():
    coverage, metrics, symbols, blocks = passing_gate_inputs()
    metrics = metrics.model_copy(update={"net_expectancy_after_costs_rub": Decimal("-1")})
    verdict, failures = evaluate_candidate_gate(
        gate=CandidateGate(), coverage=coverage, metrics=metrics,
        by_symbol=symbols, by_block=blocks,
    )
    assert verdict is CandidateVerdict.REJECT
    assert "NET_EXPECTANCY_NOT_POSITIVE" in failures


def test_shadow_candidate_selection_artifact_is_immutable(tmp_path, manifest_and_report):
    _, report = manifest_and_report
    repository = FileStrategyResearchV2Repository(tmp_path)
    payload = report.candidate_selection.model_dump(mode="json")
    repository.write_selection_new(payload)
    with pytest.raises(ImmutableStrategyResearchV2Error):
        repository.write_selection_new(payload)


def test_sanity_run_never_executes_financial_replay(manifest_and_report):
    _, report = manifest_and_report
    assert report.primary_financial_run_executed is False
    assert report.database_writes == 0
    assert all(result.financial_metrics.trades == 0 for result in report.results)


def test_no_decision_scanner_paper_or_forward_wiring():
    root = Path("src/monster/strategy_research_v2")
    source = "\n".join(path.read_text(encoding="utf-8") for path in root.glob("*.py"))
    forbidden = (
        "from monster.decision", "import monster.decision",
        "from monster.scanner", "import monster.scanner",
        "from monster.paper", "import monster.paper",
        "forward_trade_enrollment", "Phase8.6",
    )
    assert all(item not in source for item in forbidden)


def test_no_private_api_futures_orders_llm_or_gpu_dependency():
    root = Path("src/monster/strategy_research_v2")
    source = "\n".join(path.read_text(encoding="utf-8").lower() for path in root.glob("*.py"))
    forbidden = ("api_key", "api_secret", "place_order", "submit_order", "openai", "anthropic", "torch", "cuda")
    assert all(item not in source for item in forbidden)


def test_gpu_is_explicitly_disabled(manifest_and_report):
    manifest, report = manifest_and_report
    assert manifest.gpu_enabled is False
    assert report.gpu_used is False


def test_no_shadow_candidates_without_financial_evidence(manifest_and_report):
    _, report = manifest_and_report
    assert report.candidate_selection.outcome == "NO_SHADOW_CANDIDATES"
    assert report.candidate_selection.candidates == ()
    assert all(result.verdict is CandidateVerdict.REJECT for result in report.results)
