from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import BasisState, DerivativesMarketState, FundingState, OIState
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.market.models import Symbol
from monster.market_context.models import (
    AlignmentState,
    LeadershipState,
    MomentumState,
    RelativeStrengthState,
    StablecoinState,
    TrendState,
    VolatilityState,
)
from monster.strategy_research_v2.candidate import evaluate_candidate_gate
from monster.strategy_research_v2.models import (
    CandidateSelection,
    CandidateVerdict,
    CoverageAwareMetrics,
    DerivativesResearchContext,
    FinancialResearchMetrics,
    HistoricalOverlapAudit,
    MarketResearchContext,
    ScopeResult,
    StrategyEvidence,
    StrategyResearchV2Manifest,
    StrategyResearchV2Report,
    StrategySanityResult,
)
from monster.strategy_research_v2.strategies import ResearchStrategyV2


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _resource_policy() -> ResourcePolicy:
    return ResourcePolicy(
        max_workers=1,
        batch_size=1,
        max_rss_mb=512,
        rss_soft_limit_mb=384,
        max_average_cpu_percent=75,
        cpu_soft_limit_percent=60,
        disk_output_limit_mb=16,
        cold_archive_limit_mb=16,
        minimum_free_disk_reserve_mb=10240,
        audit_write_buffer_rows=10,
        cache_max_entries=1,
        checkpoint_interval_steps=300,
        progress_interval_steps=300,
        adaptive_pause_seconds=0.05,
        checkpoint_after_each_run=False,
        compact_logging=True,
        gpu_enabled=False,
    )


def _choose_venue(snapshot: dict[str, Any]) -> dict[str, Any]:
    venues = snapshot.get("venues") or {}
    return venues.get("BYBIT") or venues.get("BINANCE") or next(iter(venues.values()), {})


def build_real_artifact_evidence(
    *,
    derivatives_path: Path | str = Path("artifacts/phase9_2/pilot.json"),
    context_path: Path | str = Path("artifacts/phase9_3/pilot.json"),
) -> tuple[StrategyEvidence, ...]:
    derivatives = json.loads(Path(derivatives_path).read_text(encoding="utf-8"))
    context = json.loads(Path(context_path).read_text(encoding="utf-8"))
    derivative_by_symbol = {item["symbol"]: item for item in derivatives.get("snapshots", [])}
    market_snapshot = context["snapshot"]
    as_of = _dt(market_snapshot["as_of"])
    breadth = market_snapshot["breadth"]["metrics"]
    relative = {
        (item["symbol"], item["timeframe"]): item
        for item in market_snapshot.get("relative_strength", [])
    }
    stable_values = market_snapshot["stablecoins"]["values"]
    evidence: list[StrategyEvidence] = []

    for symbol_text, multi in market_snapshot["multi_timeframes"].items():
        derivative = derivative_by_symbol.get(symbol_text)
        if derivative is None:
            derivative_context = None
        else:
            venue = _choose_venue(derivative)
            derivative_at = _dt(derivative["as_of"])
            derivative_context = DerivativesResearchContext(
                as_of=derivative_at,
                funding_state=FundingState(venue.get("funding_state", "UNKNOWN")),
                funding_rate=_decimal(venue.get("funding_rate")),
                funding_observed_at=derivative_at,
                oi_state=OIState(venue.get("oi_state", "UNKNOWN")),
                oi_change_15m=_decimal(venue.get("oi_change_15m")),
                oi_change_60m=_decimal(venue.get("oi_change_60m")),
                oi_observed_at=derivative_at,
                basis_state=BasisState(venue.get("basis_state", "UNKNOWN")),
                basis_pct=_decimal(venue.get("basis_pct")),
                basis_observed_at=derivative_at,
                market_state=DerivativesMarketState(derivative.get("market_state", "INSUFFICIENT_DATA")),
                provenance=tuple(venue.get("provenance", [])),
                evidence_fingerprints=tuple(venue.get("evidence_fingerprints", [])),
            )
        frames = multi["contexts"]
        frame_5m, frame_15m = frames["5m"], frames["15m"]
        frame_1h, frame_4h, frame_1d = frames["1h"], frames["4h"], frames["1d"]
        rs = relative.get((symbol_text, "1h"), {})
        breadth_1h, breadth_4h = breadth.get("1h", {}), breadth.get("4h", {})
        market_context = MarketResearchContext(
            as_of=as_of,
            timeframe_observed_at=as_of,
            breadth_observed_at=as_of,
            relative_strength_observed_at=as_of,
            stablecoin_observed_at=as_of,
            return_5m=_decimal(frame_5m.get("candle_return")),
            return_15m=_decimal(frame_15m.get("candle_return")),
            return_1h=_decimal(frame_1h.get("candle_return")),
            trend_5m=TrendState(frame_5m["trend_state"]),
            trend_15m=TrendState(frame_15m["trend_state"]),
            trend_1h=TrendState(frame_1h["trend_state"]),
            trend_4h=TrendState(frame_4h["trend_state"]),
            trend_1d=TrendState(frame_1d["trend_state"]),
            momentum_15m=MomentumState(frame_15m["momentum_state"]),
            volatility_15m=VolatilityState(frame_15m["volatility_state"]),
            volatility_1h=VolatilityState(frame_1h["volatility_state"]),
            alignment=AlignmentState(multi["alignment_state"]),
            breadth_positive_1h=_decimal(breadth_1h.get("positive_ratio")),
            breadth_positive_4h=_decimal(breadth_4h.get("positive_ratio")),
            equal_weight_return_1h=_decimal(breadth_1h.get("equal_weight_return")),
            leadership=LeadershipState(market_snapshot["leadership"]["state"]),
            relative_strength_state=RelativeStrengthState(rs.get("state", "UNKNOWN")),
            relative_to_btc_1h=_decimal(rs.get("btc_relative")),
            relative_to_eth_1h=_decimal(rs.get("eth_relative")),
            relative_to_market_1h=_decimal(rs.get("market_relative")),
            usdt_state=StablecoinState(stable_values.get("USDT", {}).get("state", "UNKNOWN")),
            usdc_state=StablecoinState(stable_values.get("USDC", {}).get("state", "UNKNOWN")),
            four_hour_complete=(
                frame_4h.get("trend_state") != "UNKNOWN"
                and int(frame_4h.get("valid_candles", 0)) >= int(frame_4h.get("required_candles", 1))
            ),
            one_day_complete=(
                frame_1d.get("trend_state") != "UNKNOWN"
                and int(frame_1d.get("valid_candles", 0)) >= int(frame_1d.get("required_candles", 1))
            ),
            provenance=tuple(market_snapshot.get("provenance", [])),
            evidence_fingerprints=(multi["fingerprint"], market_snapshot["breadth"]["fingerprint"]),
        )
        evidence.append(StrategyEvidence(
            symbol=Symbol(symbol_text),
            as_of=as_of,
            derivatives=derivative_context,
            market=market_context,
            baseline_entry_eligible=False,
            source="IMMUTABLE_PHASE9_2_AND_PHASE9_3_ARTIFACTS",
        ))
    return tuple(evidence)


def _zero_financial() -> FinancialResearchMetrics:
    return FinancialResearchMetrics(
        trades=0,
        initial_capital_rub=Decimal("1000"),
        ending_capital_rub=Decimal("1000"),
        net_pnl_rub=Decimal("0"),
        return_pct=Decimal("0"),
        gross_profit_rub=Decimal("0"),
        gross_loss_rub=Decimal("0"),
        fees_rub=Decimal("0"),
        spread_slippage_rub=Decimal("0"),
        turnover_rub=Decimal("0"),
        max_drawdown_rub=Decimal("0"),
        max_drawdown_pct=Decimal("0"),
        exposure_ratio=Decimal("0"),
        trades_per_day=Decimal("0"),
        rejected_entries=0,
        profitable_symbols=0,
    )


def run_bounded_sanity(
    *,
    manifest: StrategyResearchV2Manifest,
    audit: HistoricalOverlapAudit,
    strategies: tuple[ResearchStrategyV2, ...],
    evidence: tuple[StrategyEvidence, ...],
) -> StrategyResearchV2Report:
    if manifest.primary_financial_run_allowed or audit.financial_primary_run_allowed:
        raise ValueError("bounded sanity runner is only for insufficient-overlap evidence")
    started = datetime.now(UTC)
    wall_start = time.perf_counter()
    governor = ResourceGovernor(_resource_policy())
    governor.ensure_within_limits()
    total_minutes = max(0, int((audit.configured_end - audit.configured_start).total_seconds() // 60))
    blocks = ("FIRST_THIRD", "MIDDLE_THIRD", "LAST_THIRD")
    results: list[StrategySanityResult] = []
    selected: list[str] = []

    for strategy in strategies:
        decisions = tuple(strategy.decide(item) for item in evidence)
        insufficient = sum(1 for item in decisions if item.action.value == "NO_ACTION")
        coverage = CoverageAwareMetrics(
            configured_start=audit.configured_start,
            configured_end=audit.configured_end,
            total_market_minutes=total_minutes,
            eligible_context_minutes=0,
            ineligible_minutes_missing_data=total_minutes,
            coverage_ratio=Decimal("0"),
            valid_decision_opportunities=0,
            insufficient_data_blocks=insufficient,
            denominator="point-in-time minutes in the bounded Phase 9.3 observed period",
        )
        by_symbol = {
            symbol.value: ScopeResult(
                trades=0,
                net_pnl_rub=Decimal("0"),
                max_drawdown_rub=Decimal("0"),
                context_coverage=Decimal("0"),
            )
            for symbol in manifest.symbols
        }
        by_block = {
            block: ScopeResult(
                trades=0,
                net_pnl_rub=Decimal("0"),
                max_drawdown_rub=Decimal("0"),
                context_coverage=Decimal("0"),
            )
            for block in blocks
        }
        metrics = _zero_financial()
        verdict, failures = evaluate_candidate_gate(
            gate=manifest.candidate_gate,
            coverage=coverage,
            metrics=metrics,
            by_symbol=by_symbol,
            by_block=by_block,
        )
        failures = ("PRIMARY_FINANCIAL_RUN_NOT_EXECUTED", *failures)
        if verdict is CandidateVerdict.SHADOW_CANDIDATE:
            selected.append(strategy.spec.strategy_id)
        results.append(StrategySanityResult(
            strategy_id=strategy.spec.strategy_id,
            config_fingerprint=strategy.spec.config_fingerprint,
            decisions=decisions,
            coverage=coverage,
            financial_metrics=metrics,
            by_symbol=by_symbol,
            by_chronological_block=by_block,
            context_contribution={
                "potential_entries": 0,
                "allowed_after_context": 0,
                "blocked_by_context": insufficient,
                "retrospective_outcomes_used_in_decision": 0,
            },
            verdict=CandidateVerdict.REJECT,
            gate_failures=failures,
        ))

    selection_values = dict(
        outcome="NO_SHADOW_CANDIDATES" if not selected else "SHADOW_CANDIDATES_SELECTED",
        candidates=tuple(selected),
        gate_fingerprint=manifest.candidate_gate_fingerprint,
        reasons=(
            "NO_FINANCIAL_PRIMARY_RUN_DUE_ZERO_JOINT_OVERLAP",
            "NO_EDGE_PROVEN",
        ) if not selected else ("ALL_PREREGISTERED_GATES_PASSED",),
    )
    selection = CandidateSelection(fingerprint=fingerprint(selection_values), **selection_values)
    observation = governor.ensure_within_limits()
    completed = datetime.now(UTC)
    values = dict(
        phase="9.4",
        mode="BOUNDED_FUNCTIONAL_SANITY",
        started_at=started,
        completed_at=completed,
        manifest_fingerprint=manifest.fingerprint,
        overlap_audit=audit,
        results=tuple(results),
        candidate_selection=selection,
        primary_financial_run_executed=False,
        rows_processed=len(evidence),
        runtime_seconds=time.perf_counter() - wall_start,
        peak_rss_mb=float(observation.peak_rss_mb or observation.rss_mb or 0),
        average_cpu_percent=float(observation.average_cpu_percent),
        gpu_used=False,
        database_writes=0,
        warnings=(
            "FINANCIAL_METRICS_ARE_STRUCTURAL_ZEROS_NOT_PERFORMANCE_RESULTS",
            "CONTEXT_COVERAGE_ZERO_FOR_REQUIRED_JOINT_EVIDENCE",
            "NO_EDGE_PROVEN",
        ),
    )
    return StrategyResearchV2Report(result_fingerprint=fingerprint(values), **values)
