from __future__ import annotations

from datetime import timedelta

import pytest

from monster.autopsy.analyzer import TradeAutopsyAnalyzer
from monster.autopsy.models import (
    AnalysisMode, AutopsyInput, EvidenceStrength, HypothesisType, PrimaryAttribution,
    QualityLevel, TimelinePhase,
)
from monster.autopsy.protocol import CausalProtocolConfig
from monster.autopsy.repository import InMemoryAutopsyRepository
from monster.autopsy.service import TradeAutopsyService
from tests.autopsy.helpers import ENTRY, EXIT, event, input_value


def find(value, kind):
    return next(item for item in value.hypotheses if item.hypothesis_type is kind)


def test_timeline_has_all_phases_and_post_exit_is_diagnostic() -> None:
    autopsy, _, _ = TradeAutopsyAnalyzer().analyze(input_value())
    assert {item.phase for item in autopsy.timeline.windows} == set(TimelinePhase)
    assert next(item for item in autopsy.timeline.windows if item.phase is TimelinePhase.POST_EXIT).diagnostic_only
    assert autopsy.timeline.raw_entry_time == ENTRY
    assert autopsy.timeline.raw_exit_time == EXIT


def test_mae_mfe_and_market_relative_values_are_separate() -> None:
    autopsy, _, _ = TradeAutopsyAnalyzer().analyze(input_value(pattern="asset"))
    assert autopsy.market_path.mae is not None and autopsy.market_path.mae < 0
    assert autopsy.market_path.mfe is not None
    assert autopsy.market_path.asset_return != autopsy.market_path.abnormal_return


def test_modes_have_different_logical_identity() -> None:
    analyzer = TradeAutopsyAnalyzer()
    market = analyzer.analyze(input_value(mode=AnalysisMode.MARKET_ONLY))[0]
    live = analyzer.analyze(input_value(mode=AnalysisMode.LIVE_KNOWLEDGE))[0]
    assert market.logical_autopsy_id != live.logical_autopsy_id


def test_market_only_rejects_external_events() -> None:
    value = input_value(events=(event(observed=ENTRY, published=ENTRY),), mode=AnalysisMode.LIVE_KNOWLEDGE)
    with pytest.raises(ValueError, match="MARKET_ONLY"):
        AutopsyInput.model_validate({**value.model_dump(mode="python"), "analysis_mode": "MARKET_ONLY"})


def test_unresolved_gap_degrades_honestly() -> None:
    autopsy, _, _ = TradeAutopsyAnalyzer().analyze(input_value(gaps=("gap",)))
    assert autopsy.quality.market_data_quality is QualityLevel.INSUFFICIENT
    assert "INSUFFICIENT_MARKET_DATA" in autopsy.uncertainties
    assert find(autopsy, HypothesisType.DATA_QUALITY_ISSUE).strength is EvidenceStrength.STRONG


def test_missing_historical_orderbook_is_explicit() -> None:
    autopsy, _, _ = TradeAutopsyAnalyzer().analyze(input_value())
    assert not autopsy.execution_costs.historical_orderbook_available
    assert "ORDERBOOK_EVIDENCE_UNAVAILABLE" in autopsy.execution_costs.limitations


def test_high_source_confirmation_does_not_override_late_timing() -> None:
    late = event(observed=ENTRY + timedelta(minutes=20), published=ENTRY + timedelta(minutes=20), confirmations=20, spread=40)
    autopsy, _, _ = TradeAutopsyAnalyzer().analyze(input_value(pattern="asset", events=(late,), mode=AnalysisMode.LIVE_KNOWLEDGE))
    assert find(autopsy, HypothesisType.ASSET_SPECIFIC_EVENT).strength in {EvidenceStrength.WEAK, EvidenceStrength.INSUFFICIENT}


async def test_same_input_is_deterministic_and_idempotent_async() -> None:
    repository = InMemoryAutopsyRepository()
    service = TradeAutopsyService(repository)
    value = input_value(pattern="systemic")
    first = await service.analyze(value)
    second = await service.analyze(value)
    assert first[0] == second[0]
    assert first[1] == second[1]
    assert first[3] is True and second[3] is False
    assert len(repository.autopsies) == len(repository.experiences) == 1


def test_post_entry_future_change_does_not_reclassify_entry_process() -> None:
    value = input_value(pattern="small_loss")
    first = TradeAutopsyAnalyzer().analyze(value)[0]
    candles = dict(value.candles_by_symbol)
    sol = list(candles[value.trade.symbol])
    future = sol[-1]
    sol[-1] = future.model_copy(update={"close": future.close * 2, "high": future.high * 2})
    candles[value.trade.symbol] = tuple(sol)
    changed = TradeAutopsyAnalyzer().analyze(value.model_copy(update={"candles_by_symbol": candles, "market_data_fingerprint": "f" * 64}))[0]
    assert changed.process_quality == first.process_quality
    assert changed.thesis == first.thesis


def test_causal_protocol_is_frozen_and_fingerprinted() -> None:
    config = CausalProtocolConfig()
    assert config.version == "causal-protocol-v1"
    assert len(config.fingerprint) == 64
    assert config.max_workers == 1
    with pytest.raises(Exception):
        CausalProtocolConfig(max_workers=3)


def test_all_evidence_families_participate_in_autopsy_identity() -> None:
    value = input_value()
    changed_thesis = value.thesis.model_copy(update={"fingerprint": "e" * 64})
    first = TradeAutopsyAnalyzer().analyze(value)[0]
    changed = TradeAutopsyAnalyzer().analyze(value.model_copy(update={"thesis": changed_thesis}))[0]
    assert first.evidence_fingerprint != changed.evidence_fingerprint
    assert first.autopsy_id != changed.autopsy_id


async def test_resume_repairs_missing_experience_after_interruption() -> None:
    value = input_value(pattern="systemic")
    repository = InMemoryAutopsyRepository()
    analyzer = TradeAutopsyAnalyzer()
    orphaned_autopsy = analyzer.analyze(value)[0]
    await repository.save_autopsy(orphaned_autopsy)
    result = await TradeAutopsyService(repository, analyzer).analyze(value)
    assert result[0] == orphaned_autopsy
    assert result[3] is False
    assert len(repository.experiences) == 1


def test_human_report_uses_careful_language_without_probability() -> None:
    report = TradeAutopsyAnalyzer().analyze(input_value())[0].human_report.lower()
    assert "not causal proof" in report
    assert "% probability" not in report


async def test_summary_exposes_sample_size_and_unknown_rate() -> None:
    service = TradeAutopsyService(InMemoryAutopsyRepository())
    await service.analyze(input_value(pattern="asset", gross="0", fees="0"))
    summary = await service.summary()
    assert summary.sample_size == 1
    assert summary.unknown == 1
    assert summary.unknown_rate == 1
