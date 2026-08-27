from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import mean

from monster.autopsy.models import (
    AnalysisMode,
    AutopsyEvidenceBundle,
    AutopsyInput,
    AutopsyQuality,
    AutopsyState,
    CausalHypothesis,
    EvidenceItem,
    EvidenceStrength,
    EventTiming,
    ExecutionCostAnalysis,
    ExperienceCategory,
    ExperienceRecord,
    ExternalEvidenceBundle,
    HypothesisStatus,
    HypothesisType,
    LeadLagRelation,
    MarketPathMetrics,
    OutcomeQuality,
    PrimaryAttribution,
    ProcessOutcomeClass,
    ProcessQuality,
    QualityLevel,
    TimelinePhase,
    TimelineWindow,
    TradeAutopsy,
    TradeTimeline,
)
from monster.autopsy.protocol import (
    AUTOPSY_RESULT_VERSION,
    EXPERIENCE_TAXONOMY_VERSION,
    HYPOTHESIS_TAXONOMY_VERSION,
    CausalProtocolConfig,
)
from monster.common.fingerprint import fingerprint
from monster.intelligence.models import AffectedScope
from monster.market.models import Candle, Symbol
from monster.paper.models import PaperAction


_NAMESPACE = uuid.UUID("af75d5f5-3f4c-4800-9bd6-5dd8e33c2094")
_STRENGTH_RANK = {
    EvidenceStrength.INSUFFICIENT: 0,
    EvidenceStrength.VERY_WEAK: 1,
    EvidenceStrength.WEAK: 2,
    EvidenceStrength.MODERATE: 3,
    EvidenceStrength.STRONG: 4,
    EvidenceStrength.VERY_STRONG: 5,
}


def _id(kind: str, value: object) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{kind}:{fingerprint(value)}"))


def _closed(values: tuple[Candle, ...], cutoff: datetime) -> list[Candle]:
    return sorted(
        (item for item in values if item.is_closed and item.close_time <= cutoff),
        key=lambda item: (item.open_time, item.source),
    )


def _price_at(values: list[Candle], at: datetime) -> float | None:
    found = [item for item in values if item.close_time <= at]
    return float(found[-1].close) if found else None


def _return(values: list[Candle], start: datetime, end: datetime) -> float | None:
    first = _price_at(values, start)
    last = _price_at(values, end)
    if first is None or last is None or first <= 0:
        return None
    return last / first - 1.0


def _atr14(values: list[Candle]) -> float | None:
    if len(values) < 15:
        return None
    selected = values[-15:]
    ranges = []
    for previous, current in zip(selected, selected[1:]):
        ranges.append(max(
            float(current.high - current.low),
            abs(float(current.high - previous.close)),
            abs(float(current.low - previous.close)),
        ))
    return mean(ranges) if ranges else None


def _lead_lag(event_time: datetime | None, move_time: datetime | None, tolerance: int) -> tuple[LeadLagRelation, float | None]:
    if event_time is None or move_time is None:
        return LeadLagRelation.UNKNOWN, None
    delta = (event_time - move_time).total_seconds()
    if abs(delta) <= tolerance:
        return LeadLagRelation.COINCIDES, delta
    if delta < 0:
        return LeadLagRelation.PRECEDES, delta
    return LeadLagRelation.FOLLOWS, delta


def _evidence(code: str, description: str, *refs: str, value: object | None = None) -> EvidenceItem:
    return EvidenceItem(
        code=code,
        description=description,
        reference_ids=tuple(refs),
        observed_value=None if value is None else str(value),
    )


def _hypothesis(
    kind: HypothesisType,
    description: str,
    supporting: list[EvidenceItem],
    contradicting: list[EvidenceItem],
    missing: list[str],
    *,
    temporal: LeadLagRelation = LeadLagRelation.UNKNOWN,
    market: str = "UNRESOLVED",
    source: str = "UNRESOLVED",
    strength: EvidenceStrength = EvidenceStrength.INSUFFICIENT,
) -> CausalHypothesis:
    status = (
        HypothesisStatus.SUPPORTED if _STRENGTH_RANK[strength] >= 3
        else HypothesisStatus.CONTRADICTED if contradicting and not supporting
        else HypothesisStatus.COMPETING if supporting
        else HypothesisStatus.UNRESOLVED
    )
    payload = {
        "type": kind,
        "for": supporting,
        "against": contradicting,
        "missing": missing,
        "temporal": temporal,
        "market": market,
        "source": source,
        "strength": strength,
        "taxonomy": HYPOTHESIS_TAXONOMY_VERSION,
    }
    return CausalHypothesis(
        hypothesis_type=kind,
        description=description,
        evidence_for=tuple(supporting),
        evidence_against=tuple(contradicting),
        missing_evidence=tuple(missing),
        temporal_consistency=temporal,
        market_consistency=market,
        source_consistency=source,
        strength=strength,
        status=status,
        fingerprint=fingerprint(payload),
    )


class TradeAutopsyAnalyzer:
    """Pure, deterministic downstream analysis. It cannot execute or alter trades."""

    def __init__(
        self,
        config: CausalProtocolConfig | None = None,
        *,
        code_version: str = "0.16.0",
        schema_revision: str = "20260811_0019",
    ) -> None:
        self.config = config or CausalProtocolConfig()
        self.code_version = code_version
        self.schema_revision = schema_revision

    def analyze(
        self,
        value: AutopsyInput,
        *,
        previous_revision_id: str | None = None,
        revision: int = 1,
    ) -> tuple[TradeAutopsy, ExperienceRecord, AutopsyEvidenceBundle]:
        trade = value.trade
        post_end = trade.exit_time + timedelta(minutes=self.config.post_exit_minutes)
        candles = {
            symbol: _closed(items, post_end)
            for symbol, items in value.candles_by_symbol.items()
        }
        traded = candles.get(trade.symbol, [])
        pre = [item for item in traded if item.close_time <= trade.entry_time]
        threshold = self.config.significant_return_floor
        atr = _atr14(pre)
        if atr is not None:
            threshold = max(threshold, self.config.atr_move_multiplier * atr / float(trade.entry_price))
        move_onset = self._move_onset(traded, trade.entry_time, trade.exit_time, float(trade.entry_price), threshold)

        benchmark, btc_return, eth_return, breadth = self._benchmark(
            candles, trade.entry_time, trade.exit_time
        )
        asset_return = _return(traded, trade.entry_time, trade.exit_time)
        abnormal = asset_return - benchmark if asset_return is not None and benchmark is not None else None
        mae, mfe = self._excursions(traded, trade.entry_time, trade.exit_time, float(trade.entry_price))
        post_return = _return(traded, trade.exit_time, post_end)
        post_mae, post_mfe = self._excursions(traded, trade.exit_time, post_end, float(trade.exit_price))
        market_path = MarketPathMetrics(
            asset_return=asset_return,
            benchmark_return=benchmark,
            abnormal_return=abnormal,
            btc_return=btc_return,
            eth_return=eth_return,
            breadth=breadth,
            mae=mae,
            mfe=mfe,
            post_exit_return=post_return,
            post_exit_mae=post_mae,
            post_exit_mfe=post_mfe,
            path_descriptor=self._path_descriptor(mae, mfe, trade.net_pnl_rub),
            significant_move_threshold=threshold,
        )
        external = self._external_bundle(value, move_onset)
        timeline = self._timeline(value, candles, benchmark, abnormal, threshold, move_onset, external)
        costs = self._execution_costs(value)
        hypotheses = self._hypotheses(value, market_path, external, costs, traded, threshold, move_onset)
        process = self._process_quality(value, hypotheses)
        outcome = (
            OutcomeQuality.WIN if trade.net_pnl_rub > 0
            else OutcomeQuality.LOSS if trade.net_pnl_rub < 0
            else OutcomeQuality.FLAT
        )
        matrix = self._matrix(process, outcome)
        primary, secondary = self._attribution(hypotheses)
        quality = self._quality(value, traded, external)
        state = AutopsyState.COMPLETE if quality.overall_evidence_quality is QualityLevel.GOOD else AutopsyState.DEGRADED
        uncertainties = tuple(dict.fromkeys((*quality.issues, *external.coverage_notes)))
        logical_payload = {
            "trade_id": trade.trade_id,
            "account_id": trade.account_id,
            "mode": value.analysis_mode,
            "protocol": self.config.version,
        }
        logical_id = _id("logical-autopsy", logical_payload)
        evidence_payload = {
            "trade": trade.fingerprint,
            "thesis": value.thesis.fingerprint,
            "market": value.market_data_fingerprint,
            "market_gaps": value.unresolved_market_gaps,
            "intelligence": value.intelligence_snapshot_fingerprint,
            "external_coverage": {
                "complete": value.external_coverage_complete,
                "notes": value.external_coverage_notes,
            },
            "regime_shock": [item.observation_fingerprint for item in value.regime_observations],
            "cross_exchange": [item.snapshot_fingerprint for item in value.cross_exchange],
        }
        evidence_fingerprint = fingerprint(evidence_payload)
        identity_payload = {
            **logical_payload,
            "evidence": evidence_fingerprint,
            "config": self.config.fingerprint,
            "code": self.code_version,
            "schema": self.schema_revision,
        }
        autopsy_id = _id("autopsy", identity_payload)
        report = self._human_report(trade.symbol.value, trade.net_pnl_rub, primary, hypotheses, process, outcome, uncertainties)
        result_payload = {
            "identity": identity_payload,
            "timeline": timeline,
            "path": market_path,
            "costs": costs,
            "external": external,
            "hypotheses": hypotheses,
            "primary": primary,
            "secondary": secondary,
            "process": process,
            "outcome": outcome,
            "quality": quality,
            "version": AUTOPSY_RESULT_VERSION,
            "evidence": evidence_fingerprint,
        }
        autopsy = TradeAutopsy(
            autopsy_id=autopsy_id,
            logical_autopsy_id=logical_id,
            previous_revision_id=previous_revision_id,
            revision=revision,
            trade_id=trade.trade_id,
            account_id=trade.account_id,
            symbol=trade.symbol,
            entry_time=trade.entry_time,
            exit_time=trade.exit_time,
            analysis_started_at=value.analysis_started_at,
            analysis_mode=value.analysis_mode,
            causal_protocol_version=self.config.version,
            causal_protocol_fingerprint=self.config.fingerprint,
            hypothesis_taxonomy_version=HYPOTHESIS_TAXONOMY_VERSION,
            experience_taxonomy_version=EXPERIENCE_TAXONOMY_VERSION,
            code_version=self.code_version,
            schema_revision=self.schema_revision,
            market_data_fingerprint=value.market_data_fingerprint,
            intelligence_snapshot_fingerprint=value.intelligence_snapshot_fingerprint,
            trade_fingerprint=trade.fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            exit_reason=trade.exit_reason,
            thesis=value.thesis,
            timeline=timeline,
            market_path=market_path,
            execution_costs=costs,
            external_evidence=external,
            hypotheses=hypotheses,
            primary_attribution=primary,
            secondary_attributions=secondary,
            process_quality=process,
            outcome_quality=outcome,
            process_outcome_class=matrix,
            quality=quality,
            uncertainties=uncertainties,
            human_report=report,
            state=state,
            result_version=AUTOPSY_RESULT_VERSION,
            config_fingerprint=self.config.fingerprint,
            result_fingerprint=fingerprint(result_payload),
        )
        experience = self._experience(autopsy, value)
        bundle_payload = {
            "autopsy": autopsy.autopsy_id,
            "hypotheses": [item.fingerprint for item in hypotheses],
            "external": external.snapshot_fingerprint,
        }
        bundle = AutopsyEvidenceBundle(
            autopsy_id=autopsy.autopsy_id,
            thesis=value.thesis,
            timeline=timeline,
            market_evidence=market_path,
            event_evidence=external,
            hypotheses=hypotheses,
            evidence_for=tuple(item for hyp in hypotheses for item in hyp.evidence_for),
            evidence_against=tuple(item for hyp in hypotheses for item in hyp.evidence_against),
            unknowns=uncertainties,
            source_provenance_ids=external.document_ids,
            fingerprint=fingerprint(bundle_payload),
        )
        return autopsy, experience, bundle

    def _benchmark(self, candles, start, end):
        returns = {symbol: _return(items, start, end) for symbol, items in candles.items()}
        btc = returns.get(Symbol.BTC_USDT)
        eth = returns.get(Symbol.ETH_USDT)
        universe = [item for item in returns.values() if item is not None]
        universe_return = mean(universe) if universe else None
        components = [
            (btc, self.config.benchmark_btc_weight),
            (eth, self.config.benchmark_eth_weight),
            (universe_return, self.config.benchmark_universe_weight),
        ]
        available = [(value, weight) for value, weight in components if value is not None and weight > 0]
        benchmark = sum(value * weight for value, weight in available) / sum(weight for _, weight in available) if available else None
        breadth = None
        if benchmark is not None and universe:
            direction = 1 if benchmark >= 0 else -1
            breadth = sum((item >= 0) == (direction > 0) for item in universe) / len(universe)
        return benchmark, btc, eth, breadth

    @staticmethod
    def _move_onset(candles, start, end, reference, threshold):
        for candle in candles:
            if start < candle.close_time <= end and abs(float(candle.close) / reference - 1) >= threshold:
                return candle.close_time
        return None

    @staticmethod
    def _excursions(candles, start, end, reference):
        values = [item for item in candles if start < item.close_time <= end]
        if not values or reference <= 0:
            return None, None
        return min(float(item.low) / reference - 1 for item in values), max(float(item.high) / reference - 1 for item in values)

    @staticmethod
    def _path_descriptor(mae, mfe, net):
        if mae is None or mfe is None:
            return "INSUFFICIENT_PATH_DATA"
        if mfe > abs(mae) and net < 0:
            return "FAVORABLE_THEN_REVERSED"
        if mae < 0 and mfe <= 0:
            return "ADVERSE_WITHOUT_RECOVERY"
        if net > 0:
            return "FAVORABLE_CLOSE"
        return "MIXED_PATH"

    def _external_bundle(self, value, move_onset):
        if value.analysis_mode is AnalysisMode.MARKET_ONLY:
            return ExternalEvidenceBundle(
                mode=value.analysis_mode,
                coverage_complete=False,
                coverage_notes=("EXTERNAL_EVIDENCE_DISABLED",),
            )
        relevant = []
        for event in value.external_events:
            if value.trade.symbol.value in event.affected_symbols or event.affected_scope in {
                AffectedScope.MARKET_WIDE, AffectedScope.MACRO, AffectedScope.EXCHANGE
            }:
                relevant.append(event)
        timings = []
        for event in relevant:
            effective = event.event_time or event.first_known_publication_time or event.first_seen_by_monster
            relation, seconds = _lead_lag(effective, move_onset, self.config.coincidence_seconds)
            timings.append(EventTiming(
                event_id=event.event_id,
                event_time=event.event_time,
                publication_time=event.first_known_publication_time,
                observed_time=event.first_seen_by_monster,
                relation_to_move=relation,
                seconds_from_move=seconds,
                known_at_entry=event.first_seen_by_monster <= value.trade.entry_time,
                known_live=event.first_seen_by_monster <= value.trade.exit_time,
            ))
        notes = list(value.external_coverage_notes)
        if not value.external_coverage_complete:
            notes.append("INCOMPLETE_EXTERNAL_COVERAGE")
        return ExternalEvidenceBundle(
            mode=value.analysis_mode,
            snapshot_fingerprint=value.intelligence_snapshot_fingerprint,
            event_ids=tuple(item.event_id for item in relevant),
            claim_ids=tuple(sorted({claim for item in relevant for claim in item.claim_ids})),
            document_ids=tuple(sorted({item.primary_source_document_id for item in relevant if item.primary_source_document_id})),
            event_timings=tuple(timings),
            independent_confirmation_count=sum(item.independent_confirmation_count for item in relevant),
            spread_count=sum(item.spread_count for item in relevant),
            coverage_complete=value.external_coverage_complete,
            coverage_notes=tuple(dict.fromkeys(notes)),
            event_reliability_metadata={
                item.event_id: {
                    "reliability_dimensions": item.reliability_dimensions,
                    "primary_source_status": item.primary_source_status.value,
                    "independent_confirmation_count": item.independent_confirmation_count,
                    "spread_count": item.spread_count,
                    "market_impact_probability": None,
                }
                for item in relevant
            },
        )

    def _timeline(self, value, candles, benchmark, abnormal, threshold, move_onset, external):
        trade = value.trade
        duration = trade.duration
        early_end = trade.entry_time + duration * 0.20
        pre_exit_start = trade.exit_time - duration * 0.20
        mid_end = pre_exit_start
        post_end = trade.exit_time + timedelta(minutes=self.config.post_exit_minutes)
        definitions = (
            (TimelinePhase.PRE_ENTRY, trade.entry_time - timedelta(minutes=self.config.pre_entry_minutes), trade.entry_time, False),
            (TimelinePhase.ENTRY, trade.entry_time - timedelta(minutes=1), trade.entry_time, False),
            (TimelinePhase.EARLY_TRADE, trade.entry_time, early_end, False),
            (TimelinePhase.MID_TRADE, early_end, mid_end, False),
            (TimelinePhase.PRE_EXIT, pre_exit_start, trade.exit_time, False),
            (TimelinePhase.EXIT, trade.exit_time - timedelta(minutes=1), trade.exit_time, False),
            (TimelinePhase.POST_EXIT, trade.exit_time, post_end, True),
        )
        windows = []
        traded = candles.get(trade.symbol, [])
        for phase, start, end, diagnostic in definitions:
            selected = [item for item in traded if start < item.close_time <= end]
            symbol_return = _return(traded, start, end)
            bench, *_ = self._benchmark(candles, start, end)
            event_ids = tuple(
                item.event_id for item in external.event_timings
                if start < (item.event_time or item.publication_time or item.observed_time) <= end
            )
            windows.append(TimelineWindow(
                phase=phase, start_time=start, end_time=end, candle_count=len(selected),
                symbol_return=symbol_return, benchmark_return=bench,
                abnormal_return=(symbol_return - bench if symbol_return is not None and bench is not None else None),
                event_ids=event_ids, diagnostic_only=diagnostic,
            ))
        return TradeTimeline(
            windows=tuple(windows), raw_entry_time=trade.entry_time, raw_exit_time=trade.exit_time,
            post_exit_end=post_end, move_onset_time=move_onset, move_threshold=threshold,
            fingerprint=fingerprint({"windows": windows, "move": move_onset, "threshold": threshold}),
        )

    @staticmethod
    def _execution_costs(value):
        fills = value.trade.fills
        spread_slippage = sum(
            (item.spread_cost_rub + item.slippage_cost_rub for item in fills), Decimal("0")
        )
        orderbook = all(item.execution_data_source != "HISTORICAL_APPROX_EXECUTION" for item in fills)
        limitations = () if orderbook else ("ORDERBOOK_EVIDENCE_UNAVAILABLE",)
        return ExecutionCostAnalysis(
            gross_pnl_rub=value.trade.gross_pnl_rub,
            fees_rub=value.trade.fees_rub,
            spread_slippage_rub=spread_slippage,
            net_pnl_rub=value.trade.net_pnl_rub,
            costs_consumed_gross_edge=value.trade.gross_pnl_rub >= 0 > value.trade.net_pnl_rub,
            historical_orderbook_available=orderbook,
            limitations=limitations,
        )

    def _hypotheses(self, value, path, external, costs, traded, threshold, move_onset):
        result = []
        systemic_for, systemic_against, systemic_missing = [], [], []
        if path.benchmark_return is None or path.breadth is None:
            systemic_missing.append("MARKET_BENCHMARK_OR_BREADTH_UNAVAILABLE")
        else:
            same_direction = path.asset_return is not None and path.asset_return * path.benchmark_return >= 0
            if abs(path.benchmark_return) >= threshold:
                systemic_for.append(_evidence("MATERIAL_BENCHMARK_MOVE", "Benchmark moved materially", value=path.benchmark_return))
            else:
                systemic_against.append(_evidence("BENCHMARK_MOVE_SMALL", "Benchmark move was below threshold", value=path.benchmark_return))
            if path.breadth >= self.config.systemic_breadth_threshold:
                systemic_for.append(_evidence("BROAD_MARKET_BREADTH", "Broad universe moved in the benchmark direction", value=path.breadth))
            else:
                systemic_against.append(_evidence("BREADTH_NOT_SYSTEMIC", "Breadth did not meet systemic threshold", value=path.breadth))
            if same_direction:
                systemic_for.append(_evidence("ASSET_DIRECTION_AGREES", "Asset direction agreed with market"))
            elif path.asset_return is not None:
                systemic_against.append(_evidence("ASSET_DIRECTION_DIFFERS", "Asset direction differed from market"))
        strength = EvidenceStrength.STRONG if len(systemic_for) >= 3 else EvidenceStrength.MODERATE if len(systemic_for) >= 2 else EvidenceStrength.WEAK if systemic_for else EvidenceStrength.INSUFFICIENT
        result.append(_hypothesis(HypothesisType.SYSTEMIC_MARKET_MOVE, "Broad synchronized market movement may explain the trade path.", systemic_for, systemic_against, systemic_missing, market="CONSISTENT" if len(systemic_for) >= 2 else "WEAK", strength=strength))

        event_for, event_against, event_missing = [], [], []
        preceding = [item for item in external.event_timings if item.relation_to_move in {LeadLagRelation.PRECEDES, LeadLagRelation.COINCIDES}]
        following = [item for item in external.event_timings if item.relation_to_move is LeadLagRelation.FOLLOWS]
        if preceding:
            event_for.append(_evidence("RELEVANT_EVENT_PRECEDES_MOVE", "Relevant event preceded or coincided with move", *(item.event_id for item in preceding)))
        if following:
            event_against.append(_evidence("EVENT_FOLLOWS_MOVE", "Relevant report followed move onset", *(item.event_id for item in following)))
        if path.abnormal_return is not None and abs(path.abnormal_return) >= self.config.abnormal_return_threshold:
            event_for.append(_evidence("MATERIAL_ABNORMAL_RETURN", "Asset materially differed from benchmark", value=path.abnormal_return))
        elif path.abnormal_return is not None:
            event_against.append(_evidence("ABNORMAL_RETURN_SMALL", "Asset-relative move was small", value=path.abnormal_return))
        else:
            event_missing.append("ABNORMAL_RETURN_UNAVAILABLE")
        if external.independent_confirmation_count >= 2:
            event_for.append(_evidence("INDEPENDENT_CONFIRMATIONS", "At least two independent origins support event", value=external.independent_confirmation_count))
        if not external.event_ids:
            event_missing.append("NO_RELEVANT_EVENT_FOUND_IN_AVAILABLE_COVERAGE")
        if not external.coverage_complete:
            event_missing.append("INCOMPLETE_EXTERNAL_COVERAGE")
        event_strength = EvidenceStrength.STRONG if len(event_for) >= 3 and preceding else EvidenceStrength.MODERATE if len(event_for) >= 2 and preceding else EvidenceStrength.WEAK if event_for else EvidenceStrength.INSUFFICIENT
        temporal = preceding[0].relation_to_move if preceding else following[0].relation_to_move if following else LeadLagRelation.UNKNOWN
        result.append(_hypothesis(HypothesisType.ASSET_SPECIFIC_EVENT, "A symbol-relevant external event may have contributed.", event_for, event_against, event_missing, temporal=temporal, market="CONSISTENT" if path.abnormal_return and abs(path.abnormal_return) >= self.config.abnormal_return_threshold else "WEAK", source="INDEPENDENT" if external.independent_confirmation_count >= 2 else "LIMITED", strength=event_strength))

        exchange_for, exchange_against = [], []
        relevant_x = [item for item in value.cross_exchange if value.trade.entry_time <= item.as_of <= value.trade.exit_time and item.symbol is value.trade.symbol]
        material_x = [item for item in relevant_x if item.price_divergence_bps is not None and float(item.price_divergence_bps) >= self.config.exchange_divergence_bps]
        if material_x:
            exchange_for.append(_evidence("MATERIAL_VENUE_DIVERGENCE", "Binance and Bybit diverged materially", *(item.snapshot_fingerprint for item in material_x), value=max(float(item.price_divergence_bps) for item in material_x)))
        elif relevant_x:
            exchange_against.append(_evidence("VENUES_AGREE", "Available Binance and Bybit observations did not materially diverge"))
        result.append(_hypothesis(HypothesisType.EXCHANGE_SPECIFIC_EVENT, "A venue-specific move or data anomaly may have occurred.", exchange_for, exchange_against, [] if relevant_x else ["CROSS_EXCHANGE_EVIDENCE_UNAVAILABLE"], market="VENUE_DIVERGENCE" if material_x else "UNRESOLVED", strength=EvidenceStrength.STRONG if material_x else EvidenceStrength.INSUFFICIENT))

        result.append(_hypothesis(HypothesisType.LIQUIDITY_EVENT, "Liquidity deterioration may have affected execution.", [], [], list(costs.limitations) or ["HISTORICAL_DEPTH_NOT_RETAINED"], strength=EvidenceStrength.INSUFFICIENT))
        cost_for = [_evidence("GROSS_EDGE_CONSUMED_BY_FEES", "Gross result was non-negative but net result after fees was negative")] if costs.costs_consumed_gross_edge else []
        cost_against = [] if cost_for else [_evidence("COSTS_NOT_SOLE_CAUSE", "Costs did not turn a non-negative gross result negative")]
        result.append(_hypothesis(HypothesisType.EXECUTION_COST_DAMAGE, "Execution costs may have consumed the trade's gross edge.", cost_for, cost_against, [], strength=EvidenceStrength.STRONG if cost_for else EvidenceStrength.WEAK))

        entry_window_start = value.trade.entry_time - timedelta(minutes=self.config.late_entry_window_minutes)
        pre_return = _return(traded, entry_window_start, value.trade.entry_time)
        late_for = []
        if pre_return is not None and abs(pre_return) >= threshold:
            late_for.append(_evidence("MATERIAL_MOVE_BEFORE_ENTRY", "A material move occurred before entry", value=pre_return))
        feature_values = value.thesis.feature_snapshot.features if value.thesis.feature_snapshot else None
        distance_sma20 = (
            feature_values.market_structure.distance_from_sma_20
            if feature_values is not None else None
        )
        if distance_sma20 is not None and abs(distance_sma20) >= threshold:
            late_for.append(_evidence("ENTRY_EXTENDED_FROM_SMA20", "Entry price was extended from SMA20", value=distance_sma20))
        result.append(_hypothesis(HypothesisType.LATE_ENTRY, "Entry may have followed an already extended move.", late_for, [] if late_for else [_evidence("NO_MATERIAL_PRE_ENTRY_EXTENSION", "Frozen late-entry conditions were not met")], [] if pre_return is not None else ["PRE_ENTRY_WINDOW_UNAVAILABLE"], temporal=LeadLagRelation.PRECEDES if late_for else LeadLagRelation.UNKNOWN, strength=EvidenceStrength.STRONG if len(late_for) >= 2 else EvidenceStrength.MODERATE if late_for else EvidenceStrength.INSUFFICIENT))

        lookback = [item for item in traded if item.close_time <= value.trade.entry_time][-self.config.false_breakout_lookback:]
        after = [item for item in traded if value.trade.entry_time < item.close_time <= value.trade.entry_time + timedelta(minutes=self.config.false_breakout_confirmation_candles)]
        breakout_for = []
        if len(lookback) == self.config.false_breakout_lookback:
            prior_high = max(float(item.high) for item in lookback[:-1]) if len(lookback) > 1 else float(lookback[0].high)
            entry_above = float(value.trade.entry_price) > prior_high
            returned = any(float(item.close) <= prior_high for item in after)
            if entry_above and returned:
                breakout_for.append(_evidence("QUICK_RETURN_INSIDE_PRIOR_RANGE", "Breakout returned inside prior range within frozen window", value=prior_high))
        result.append(_hypothesis(HypothesisType.FALSE_BREAKOUT, "Entry breakout may have lacked continuation.", breakout_for, [] if breakout_for else [_evidence("FALSE_BREAKOUT_PATTERN_NOT_FOUND", "Frozen false-breakout pattern was not found")], [] if len(lookback) == self.config.false_breakout_lookback else ["BREAKOUT_LOOKBACK_UNAVAILABLE"], strength=EvidenceStrength.STRONG if breakout_for else EvidenceStrength.INSUFFICIENT))

        regimes = [item for item in value.regime_observations if value.trade.entry_time - timedelta(minutes=5) <= item.regime.as_of <= value.trade.exit_time]
        regime_states = [item.regime.regime.value for item in regimes]
        transitions = len(set(regime_states)) > 1
        result.append(_hypothesis(HypothesisType.REGIME_TRANSITION, "Market regime may have transitioned near or during the trade.", [_evidence("REGIME_CHANGED", "Stored regime state changed during the window", value=regime_states)] if transitions else [], [] if transitions else [_evidence("NO_RECORDED_REGIME_CHANGE", "No stored regime transition was observed")], [] if regimes else ["REGIME_HISTORY_UNAVAILABLE"], strength=EvidenceStrength.MODERATE if transitions else EvidenceStrength.INSUFFICIENT))
        shock_after = [item for item in regimes if item.regime.as_of > value.trade.entry_time and item.shock.state.value not in {"NORMAL", "UNKNOWN"}]
        result.append(_hypothesis(HypothesisType.SHOCK_NOT_DETECTED_EARLY_ENOUGH, "A systemic shock may have emerged only after entry.", [_evidence("SHOCK_DETERIORATED_AFTER_ENTRY", "Shock state deteriorated after entry", value=[item.shock.state.value for item in shock_after])] if shock_after else [], [], [] if regimes else ["SHOCK_HISTORY_UNAVAILABLE"], temporal=LeadLagRelation.FOLLOWS if shock_after else LeadLagRelation.UNKNOWN, strength=EvidenceStrength.MODERATE if shock_after else EvidenceStrength.INSUFFICIENT))

        violations = any(item.hypothesis_type in {HypothesisType.LATE_ENTRY, HypothesisType.FALSE_BREAKOUT} and _STRENGTH_RANK[item.strength] >= 3 for item in result)
        unusual = any(item.hypothesis_type in {HypothesisType.SYSTEMIC_MARKET_MOVE, HypothesisType.ASSET_SPECIFIC_EVENT, HypothesisType.EXCHANGE_SPECIFIC_EVENT} and _STRENGTH_RANK[item.strength] >= 3 for item in result)
        if value.trade.net_pnl_rub < 0 and not violations and not unusual:
            result.append(_hypothesis(HypothesisType.NORMAL_STATISTICAL_LOSS, "No specific process error or unusual cause is distinguished; loss is consistent with ordinary variance.", [_evidence("NO_DISTINGUISHED_CAUSE", "No competing hypothesis reached moderate strength")], [], [], strength=EvidenceStrength.MODERATE))
        elif value.trade.net_pnl_rub > 0 and not violations and not unusual:
            result.append(_hypothesis(HypothesisType.NORMAL_STATISTICAL_WIN, "Win is consistent with ordinary strategy variance.", [_evidence("NO_DISTINGUISHED_CAUSE", "No unusual causal evidence was found")], [], [], strength=EvidenceStrength.MODERATE))

        surprises = [item for item in external.event_timings if not item.known_at_entry and item.relation_to_move in {LeadLagRelation.PRECEDES, LeadLagRelation.COINCIDES}]
        if surprises:
            kind = HypothesisType.PROFIT_FROM_UNEXPECTED_EXTERNAL_EVENT if value.trade.net_pnl_rub > 0 else HypothesisType.LOSS_FROM_UNEXPECTED_EXTERNAL_EVENT
            result.append(_hypothesis(kind, "An external event not known at entry preceded or coincided with the later move.", [_evidence("POST_ENTRY_EVENT", "Relevant event was not known at entry", *(item.event_id for item in surprises))], [], [], temporal=surprises[0].relation_to_move, strength=EvidenceStrength.MODERATE))
        if value.unresolved_market_gaps:
            result.append(_hypothesis(HypothesisType.DATA_QUALITY_ISSUE, "Material market-data gaps limit attribution.", [_evidence("UNRESOLVED_MARKET_GAPS", "Trade window contains unresolved gaps", *value.unresolved_market_gaps)], [], [], strength=EvidenceStrength.STRONG))
        return tuple(result)

    @staticmethod
    def _process_quality(value, hypotheses):
        if value.unresolved_market_gaps:
            return ProcessQuality.UNKNOWN
        process_bad = any(item.hypothesis_type in {HypothesisType.LATE_ENTRY, HypothesisType.PROCESS_ERROR} and _STRENGTH_RANK[item.strength] >= 3 for item in hypotheses)
        if process_bad:
            return ProcessQuality.BAD
        if value.thesis.missing_fields:
            return ProcessQuality.UNCERTAIN
        return ProcessQuality.GOOD

    @staticmethod
    def _matrix(process, outcome):
        if process is ProcessQuality.GOOD and outcome is OutcomeQuality.WIN:
            return ProcessOutcomeClass.GOOD_PROCESS_GOOD_OUTCOME
        if process is ProcessQuality.GOOD and outcome is OutcomeQuality.LOSS:
            return ProcessOutcomeClass.GOOD_PROCESS_BAD_OUTCOME
        if process is ProcessQuality.BAD and outcome is OutcomeQuality.WIN:
            return ProcessOutcomeClass.BAD_PROCESS_GOOD_OUTCOME
        if process is ProcessQuality.BAD and outcome is OutcomeQuality.LOSS:
            return ProcessOutcomeClass.BAD_PROCESS_BAD_OUTCOME
        return ProcessOutcomeClass.UNRESOLVED

    @staticmethod
    def _attribution(hypotheses):
        eligible = [item for item in hypotheses if _STRENGTH_RANK[item.strength] >= 3]
        if not eligible:
            return PrimaryAttribution.UNKNOWN, ()
        top_rank = max(_STRENGTH_RANK[item.strength] for item in eligible)
        top = [item for item in eligible if _STRENGTH_RANK[item.strength] == top_rank]
        mapping = {item.value: item for item in PrimaryAttribution}
        if len(top) > 1:
            return PrimaryAttribution.MULTIFACTOR_UNRESOLVED, tuple(item.hypothesis_type for item in eligible)
        primary = mapping.get(top[0].hypothesis_type.value, PrimaryAttribution.UNKNOWN)
        secondary = tuple(item.hypothesis_type for item in eligible if item is not top[0])
        return primary, secondary

    @staticmethod
    def _quality(value, traded, external):
        issues = []
        market = QualityLevel.GOOD
        if value.unresolved_market_gaps:
            market = QualityLevel.INSUFFICIENT
            issues.append("INSUFFICIENT_MARKET_DATA")
        elif not traded:
            market = QualityLevel.UNAVAILABLE
            issues.append("MARKET_DATA_UNAVAILABLE")
        external_quality = QualityLevel.UNAVAILABLE if value.analysis_mode is AnalysisMode.MARKET_ONLY else QualityLevel.GOOD if external.coverage_complete else QualityLevel.PARTIAL
        if external_quality is QualityLevel.PARTIAL:
            issues.append("INCOMPLETE_EXTERNAL_COVERAGE")
        timing = QualityLevel.GOOD if any(item.close_time <= value.trade.entry_time for item in traded) else QualityLevel.INSUFFICIENT
        source = QualityLevel.UNAVAILABLE if not external.event_ids else QualityLevel.GOOD if external.independent_confirmation_count >= 2 else QualityLevel.PARTIAL
        cross = QualityLevel.GOOD if value.cross_exchange else QualityLevel.UNAVAILABLE
        levels = (market, external_quality, timing)
        overall = QualityLevel.INSUFFICIENT if QualityLevel.INSUFFICIENT in levels or QualityLevel.UNAVAILABLE is market else QualityLevel.PARTIAL if QualityLevel.PARTIAL in levels or external_quality is QualityLevel.UNAVAILABLE else QualityLevel.GOOD
        return AutopsyQuality(
            market_data_quality=market, external_data_quality=external_quality,
            timing_quality=timing, source_quality=source, cross_exchange_quality=cross,
            overall_evidence_quality=overall, issues=tuple(issues),
        )

    @staticmethod
    def _human_report(symbol, pnl, primary, hypotheses, process, outcome, uncertainties):
        strongest = sorted(hypotheses, key=lambda item: (-_STRENGTH_RANK[item.strength], item.hypothesis_type.value))[0]
        supporting = "; ".join(item.description for item in strongest.evidence_for) or "недостаточно"
        against = "; ".join(item.description for item in strongest.evidence_against) or "не выявлено"
        unknowns = "; ".join(uncertainties) or "нет явных"
        return (
            f"Trade: {symbol} LONG\nResult: {pnl} RUB\n"
            f"Strongest hypothesis: {strongest.hypothesis_type.value} ({strongest.strength.value})\n"
            f"Evidence FOR: {supporting}\nEvidence AGAINST: {against}\n"
            f"Primary attribution: {primary.value}; this is evidence-based attribution, not causal proof.\n"
            f"Process quality: {process.value}; outcome: {outcome.value}.\nUncertainty: {unknowns}."
        )

    def _experience(self, autopsy, value):
        labels = []
        map_labels = {
            HypothesisType.SYSTEMIC_MARKET_MOVE: ExperienceCategory.SYSTEMIC_MOVE_AFTER_ENTRY,
            HypothesisType.ASSET_SPECIFIC_EVENT: ExperienceCategory.ASSET_SPECIFIC_EVENT,
            HypothesisType.EXCHANGE_SPECIFIC_EVENT: ExperienceCategory.EXCHANGE_SPECIFIC_EVENT,
            HypothesisType.LIQUIDITY_EVENT: ExperienceCategory.LIQUIDITY_PROBLEM,
            HypothesisType.EXECUTION_COST_DAMAGE: ExperienceCategory.COSTS_TOO_LARGE,
            HypothesisType.LATE_ENTRY: ExperienceCategory.LATE_ENTRY,
            HypothesisType.FALSE_BREAKOUT: ExperienceCategory.FALSE_BREAKOUT,
            HypothesisType.REGIME_TRANSITION: ExperienceCategory.REGIME_TRANSITION,
            HypothesisType.SHOCK_NOT_DETECTED_EARLY_ENOUGH: ExperienceCategory.SHOCK_EVENT,
            HypothesisType.NORMAL_STATISTICAL_LOSS: ExperienceCategory.NORMAL_STATISTICAL_LOSS,
            HypothesisType.NORMAL_STATISTICAL_WIN: ExperienceCategory.NORMAL_STATISTICAL_WIN,
            HypothesisType.PROFIT_FROM_UNEXPECTED_EXTERNAL_EVENT: ExperienceCategory.LUCKY_WIN_EXTERNAL_EVENT,
            HypothesisType.LOSS_FROM_UNEXPECTED_EXTERNAL_EVENT: ExperienceCategory.UNLUCKY_LOSS_EXTERNAL_EVENT,
            HypothesisType.DATA_QUALITY_ISSUE: ExperienceCategory.DATA_QUALITY_LIMITATION,
        }
        for hypothesis in autopsy.hypotheses:
            if _STRENGTH_RANK[hypothesis.strength] >= 3 and hypothesis.hypothesis_type in map_labels:
                labels.append(map_labels[hypothesis.hypothesis_type])
        if not labels:
            labels.append(ExperienceCategory.UNKNOWN)
        strongest = max(autopsy.hypotheses, key=lambda item: _STRENGTH_RANK[item.strength]).strength
        entry_regimes = [item for item in value.regime_observations if item.regime.as_of <= value.trade.entry_time]
        regime = entry_regimes[-1].regime.regime.value if entry_regimes else None
        shock = entry_regimes[-1].shock.state.value if entry_regimes else None
        payload = {
            "autopsy": autopsy.autopsy_id,
            "labels": labels,
            "protocol": autopsy.causal_protocol_version,
            "taxonomy": EXPERIENCE_TAXONOMY_VERSION,
        }
        return ExperienceRecord(
            experience_id=_id("experience", payload), autopsy_id=autopsy.autopsy_id,
            trade_id=autopsy.trade_id, symbol=autopsy.symbol, outcome=autopsy.outcome_quality,
            process_quality=autopsy.process_quality, primary_attribution=autopsy.primary_attribution,
            secondary_attributions=autopsy.secondary_attributions, labels=tuple(dict.fromkeys(labels)),
            evidence_strength=strongest, market_regime_at_entry=regime, shock_at_entry=shock,
            entry_observations=autopsy.thesis.decision_reason_codes,
            execution_observations=autopsy.execution_costs.limitations,
            information_observations=autopsy.external_evidence.coverage_notes,
            known_at_entry=tuple(item.event_id for item in autopsy.external_evidence.event_timings if item.known_at_entry),
            post_entry_surprises=tuple(item.event_id for item in autopsy.external_evidence.event_timings if not item.known_at_entry),
            uncertainties=autopsy.uncertainties, protocol_version=autopsy.causal_protocol_version,
            taxonomy_version=EXPERIENCE_TAXONOMY_VERSION, fingerprint=fingerprint(payload),
        )
