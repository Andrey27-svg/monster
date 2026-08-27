from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.autopsy.analyzer import TradeAutopsyAnalyzer
from monster.autopsy.models import (
    AnalysisMode, EvidenceStrength, ExperienceCategory, HypothesisType,
    LeadLagRelation, PrimaryAttribution, ProcessOutcomeClass,
)
from monster.market.multiexchange import calculate_cross_exchange_snapshot
from monster.market.venue import ExchangeVenue, MultiExchangeConfig, VenueHealthState, VenueObservation
from tests.autopsy.helpers import ENTRY, EXIT, event, input_value


def hypothesis(autopsy, kind):
    return next(item for item in autopsy.hypotheses if item.hypothesis_type is kind)


def analyze(value):
    return TradeAutopsyAnalyzer().analyze(value)


def test_scenario_a_systemic_crash() -> None:
    autopsy, _, _ = analyze(input_value(pattern="systemic"))
    assert hypothesis(autopsy, HypothesisType.SYSTEMIC_MARKET_MOVE).strength in {EvidenceStrength.STRONG, EvidenceStrength.VERY_STRONG}
    assert hypothesis(autopsy, HypothesisType.ASSET_SPECIFIC_EVENT).strength is EvidenceStrength.INSUFFICIENT


def test_scenario_b_asset_specific_event() -> None:
    news = event(observed=ENTRY + timedelta(minutes=2), published=ENTRY + timedelta(minutes=2))
    autopsy, _, _ = analyze(input_value(pattern="asset", events=(news,), mode=AnalysisMode.LIVE_KNOWLEDGE))
    assert hypothesis(autopsy, HypothesisType.ASSET_SPECIFIC_EVENT).strength in {EvidenceStrength.MODERATE, EvidenceStrength.STRONG}
    assert "causal proof" in autopsy.human_report


def test_scenario_c_news_after_move_is_not_initial_cause() -> None:
    news = event(observed=ENTRY + timedelta(minutes=20), published=ENTRY + timedelta(minutes=20))
    autopsy, _, _ = analyze(input_value(pattern="asset", events=(news,), mode=AnalysisMode.LIVE_KNOWLEDGE))
    value = hypothesis(autopsy, HypothesisType.ASSET_SPECIFIC_EVENT)
    assert value.temporal_consistency is LeadLagRelation.FOLLOWS
    assert value.strength in {EvidenceStrength.WEAK, EvidenceStrength.INSUFFICIENT}


def test_scenario_d_copy_cascade_does_not_inflate_independence() -> None:
    rumor = event(observed=ENTRY, published=ENTRY, confirmations=1, spread=30)
    autopsy, _, _ = analyze(input_value(pattern="asset", events=(rumor,), mode=AnalysisMode.LIVE_KNOWLEDGE))
    assert autopsy.external_evidence.spread_count == 30
    assert autopsy.external_evidence.independent_confirmation_count == 1


def test_scenario_e_lucky_win_external_event() -> None:
    positive = event(observed=ENTRY + timedelta(minutes=1), published=ENTRY + timedelta(minutes=1))
    autopsy, experience, _ = analyze(input_value(pattern="asset", gross="1", events=(positive,), mode=AnalysisMode.LIVE_KNOWLEDGE))
    assert hypothesis(autopsy, HypothesisType.PROFIT_FROM_UNEXPECTED_EXTERNAL_EVENT).strength is EvidenceStrength.MODERATE
    assert ExperienceCategory.LUCKY_WIN_EXTERNAL_EVENT in experience.labels


def test_scenario_f_valid_statistical_loss() -> None:
    autopsy, experience, _ = analyze(input_value(pattern="small_loss", gross="-0.1", fees="0.01"))
    assert hypothesis(autopsy, HypothesisType.NORMAL_STATISTICAL_LOSS).strength is EvidenceStrength.MODERATE
    assert autopsy.process_outcome_class is ProcessOutcomeClass.GOOD_PROCESS_BAD_OUTCOME
    assert ExperienceCategory.NORMAL_STATISTICAL_LOSS in experience.labels


def test_scenario_g_late_entry_is_process_diagnostic() -> None:
    autopsy, _, _ = analyze(input_value(pattern="late", gross="1"))
    assert hypothesis(autopsy, HypothesisType.LATE_ENTRY).strength in {EvidenceStrength.MODERATE, EvidenceStrength.STRONG}
    assert autopsy.process_outcome_class is ProcessOutcomeClass.BAD_PROCESS_GOOD_OUTCOME


def test_scenario_h_execution_cost_damage() -> None:
    autopsy, _, _ = analyze(input_value(gross="0.1", fees="0.2"))
    assert hypothesis(autopsy, HypothesisType.EXECUTION_COST_DAMAGE).strength is EvidenceStrength.STRONG
    assert autopsy.execution_costs.costs_consumed_gross_edge


def test_scenario_i_binance_only_anomaly() -> None:
    def obs(venue, price):
        return VenueObservation(venue=venue, available=True, price=Decimal(price), spread_bps=Decimal("1"), quote_volume=Decimal("100"), total_depth_quote=Decimal("100"), event_time=ENTRY + timedelta(minutes=2), freshness_seconds=Decimal("0"), health=VenueHealthState.HEALTHY, source_identity=venue.value)
    snapshot = calculate_cross_exchange_snapshot(symbol=input_value().trade.symbol, as_of=ENTRY + timedelta(minutes=2), observations={ExchangeVenue.BINANCE: obs(ExchangeVenue.BINANCE, "90"), ExchangeVenue.BYBIT: obs(ExchangeVenue.BYBIT, "100")}, config=MultiExchangeConfig())
    autopsy, _, _ = analyze(input_value(cross=(snapshot,)))
    assert hypothesis(autopsy, HypothesisType.EXCHANGE_SPECIFIC_EVENT).strength is EvidenceStrength.STRONG


def test_scenario_j_unknown_is_successful_result() -> None:
    autopsy, _, _ = analyze(input_value(pattern="asset", gross="0", fees="0"))
    assert autopsy.primary_attribution is PrimaryAttribution.UNKNOWN


def test_scenario_k_backfilled_news_is_not_live_knowledge() -> None:
    backfilled = event(observed=EXIT + timedelta(minutes=5), published=ENTRY - timedelta(minutes=5))
    live, _, _ = analyze(input_value(pattern="asset", mode=AnalysisMode.LIVE_KNOWLEDGE))
    research, _, _ = analyze(input_value(pattern="asset", events=(backfilled,), mode=AnalysisMode.RETROSPECTIVE_RESEARCH))
    assert not live.external_evidence.event_ids
    assert research.external_evidence.event_timings[0].known_at_entry is False


async def test_scenario_l_correction_creates_new_revision_in_service() -> None:
    from monster.autopsy.repository import InMemoryAutopsyRepository
    from monster.autopsy.service import TradeAutopsyService
    first_event = event(observed=ENTRY, published=ENTRY)
    corrected = event(observed=ENTRY + timedelta(minutes=10), published=ENTRY + timedelta(minutes=10), event_id="correction")
    service = TradeAutopsyService(InMemoryAutopsyRepository())
    first = (await service.analyze(input_value(pattern="asset", events=(first_event,), mode=AnalysisMode.LIVE_KNOWLEDGE)))[0]
    second = (await service.analyze(input_value(pattern="asset", events=(first_event, corrected), mode=AnalysisMode.LIVE_KNOWLEDGE)))[0]
    assert second.revision == 2
    assert second.previous_revision_id == first.autopsy_id
    assert (await service.summary()).sample_size == 1
