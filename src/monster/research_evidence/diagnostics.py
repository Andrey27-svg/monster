from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

from monster.market.models import Symbol
from monster.market_context.models import CandleStatus, ContextConfig, ContextTimeframe
from monster.research_evidence.builder import STRATEGY_REQUIREMENT_PROFILES
from monster.research_evidence.coverage import ResearchCoverageService
from monster.research_evidence.models import ComponentName


TIMEFRAME_COMPONENTS = {
    ContextTimeframe.FIVE_MINUTES: ComponentName.MTF_5M,
    ContextTimeframe.FIFTEEN_MINUTES: ComponentName.MTF_15M,
    ContextTimeframe.ONE_HOUR: ComponentName.MTF_1H,
    ContextTimeframe.FOUR_HOURS: ComponentName.MTF_4H,
    ContextTimeframe.ONE_DAY: ComponentName.MTF_1D,
}


class ResearchDiagnosticsService:
    """Read-only, deterministic diagnosis of continuous research availability."""

    def __init__(self, repository, *, configured_symbols: int = 12) -> None:
        self.repository = repository
        self.configured_symbols = configured_symbols
        self.config = ContextConfig()
        self.coverage = ResearchCoverageService(
            repository, configured_symbols=configured_symbols
        )

    async def snapshot(self, *, now: datetime, collector: dict | None = None) -> dict:
        current = now.astimezone(UTC)
        aggregates = await self.repository.aggregate_records()
        rows = await self.repository.coverage_records(start=None, end=current)
        events = await self.repository.list_events()
        market_rows = await self.repository.latest_market_snapshots(limit=1)
        summary = await self.repository.snapshot_summary()
        coverage = await self.coverage.snapshot(now=current, window="all")
        starts = [item.occurred_at for item in events if item.event_type == "STARTED"]
        collector_start = max(starts, default=None)

        components: dict[str, dict] = {}
        estimates: dict[str, datetime | None] = {}
        for timeframe, component in TIMEFRAME_COMPONENTS.items():
            selected = [item for item in aggregates if item.timeframe is timeframe]
            complete = [item for item in selected if item.status is CandleStatus.COMPLETE]
            partial = [item for item in selected if item.status is CandleStatus.PARTIAL]
            counts = Counter(item.symbol for item in complete)
            minimum = min((counts[symbol] for symbol in Symbol), default=0)
            remaining = max(0, self.config.sma_short - minimum)
            alignment = sum(
                item.observed_at is None or item.observed_at > current
                or item.close_time > current for item in selected
            )
            gaps = sum("MISSING_MINUTES" in item.quality_issues for item in partial)
            no_history = sum(not any(item.symbol is symbol for item in selected) for symbol in Symbol)
            usable = [item["as_of"] for item in rows
                      if item["coverage_flags"].get(component.value, False)]
            latest_by_symbol = {
                symbol: max((item.close_time for item in complete if item.symbol is symbol),
                            default=None)
                for symbol in Symbol
            }
            estimated_values = []
            for symbol, latest in latest_by_symbol.items():
                symbol_remaining = max(0, self.config.sma_short - counts[symbol])
                base = latest or collector_start
                if base is not None:
                    estimated_values.append(base + timeframe.duration * symbol_remaining)
            estimated = max(estimated_values, default=None)
            estimates[component.value] = estimated
            missing_reason = (
                None if usable else "TIME_ALIGNMENT_FAILURE" if alignment
                else "EXPECTED_WARMUP" if remaining
                else "GAPS" if gaps else "NO_HISTORY"
            )
            components[component.value] = {
                "status": "READY" if usable else missing_reason,
                "available_complete_candles": len(complete),
                "point_in_time_valid_candles": len(complete) - alignment,
                "rejected_incomplete": len(partial),
                "missing_due_gap": gaps,
                "missing_due_warmup": sum(max(0, self.config.sma_short-counts[s]) for s in Symbol),
                "missing_due_stale": 0,
                "missing_due_alignment": alignment,
                "missing_due_no_history": no_history,
                "warmup_required_per_symbol": self.config.sma_short,
                "minimum_complete_candles_per_symbol": minimum,
                "warmup_remaining_per_slowest_symbol": remaining,
                "estimated_warmup_satisfied_at": estimated,
                "first_usable_at": min(usable, default=None),
                "last_valid_at": max(usable, default=None),
                "coverage_count": coverage["component_actual"].get(component.value, 0),
                "missing_reason": missing_reason,
                "stale_policy": "closed aggregates do not expire; current snapshots enforce as_of",
            }

        rs_missing = coverage["missing_component_breakdown"].get(
            ComponentName.RELATIVE_STRENGTH.value, 0
        )
        rs_ready = coverage["component_actual"].get(ComponentName.RELATIVE_STRENGTH.value, 0)
        rs_dependencies = (ComponentName.MTF_15M, ComponentName.MTF_1H,
                           ComponentName.MTF_4H, ComponentName.MTF_1D)
        rs_estimates = [estimates.get(item.value) for item in rs_dependencies
                        if estimates.get(item.value) is not None]
        estimates[ComponentName.RELATIVE_STRENGTH.value] = max(rs_estimates, default=None)
        components[ComponentName.RELATIVE_STRENGTH.value] = {
            "status": "READY" if rs_ready else "EXPECTED_WARMUP",
            "required_windows": ["15m", "1h", "4h", "1d"],
            "required_benchmarks": ["ASSET", "BTC", "ETH", "EQUAL_WEIGHT_MARKET"],
            "required_valid_symbols": self.configured_symbols,
            "reason_codes": ([] if rs_ready else [
                "MISSING_ASSET_WINDOW", "MISSING_BTC_BENCHMARK",
                "MISSING_ETH_BENCHMARK", "MISSING_MARKET_BENCHMARK",
                "INSUFFICIENT_VALID_SYMBOLS",
            ]),
            "first_usable_at": min((item["as_of"] for item in rows
                if item["coverage_flags"].get(ComponentName.RELATIVE_STRENGTH.value, False)),
                default=None),
            "last_valid_at": max((item["as_of"] for item in rows
                if item["coverage_flags"].get(ComponentName.RELATIVE_STRENGTH.value, False)),
                default=None),
            "estimated_warmup_satisfied_at": max(rs_estimates, default=None),
            "coverage_count": rs_ready,
            "missing_count": rs_missing,
            "missing_reason": None if rs_ready else "HIGHER_TIMEFRAME_DEPENDENCIES_UNAVAILABLE",
        }

        latest_market = market_rows[-1] if market_rows else None
        stable_component = (latest_market.components.get(ComponentName.STABLECOINS.value)
                            if latest_market else None)
        stable_payload = stable_component.payload if stable_component else {}
        stable_values = stable_payload.get("values", {})
        stable_observations = stable_payload.get("observation_diagnostics", {})
        stable_details = {}
        for coin in ("USDT", "USDC"):
            value = stable_values.get(coin, {})
            observation = stable_observations.get(coin, {})
            observed = observation.get("observed_at")
            if isinstance(observed, str):
                observed = datetime.fromisoformat(observed.replace("Z", "+00:00"))
            stable_details[coin] = {
                "source": observation.get("source") or value.get("sources", []),
                "observed_at": observed,
                "age_seconds": (current-observed).total_seconds() if observed else None,
                "stale_threshold_seconds": self.config.stablecoin_stale_seconds,
                "state": value.get("state", "UNKNOWN"), "stale": value.get("stale", True),
                "provenance": observation.get("provenance") or value.get("provenance", []),
                "missing_reason": ",".join(value.get("quality_issues", [])) or None,
            }
        stable_warnings = [item for item in events if item.event_type in {"SOURCE_WARNING", "SOURCE_ERROR"}
                           and item.detail.get("source") == "STABLECOINS"]
        components[ComponentName.STABLECOINS.value] = {
            "status": "READY" if stable_component and stable_component.quality_valid else "SOURCE_DEGRADED",
            "sampling_cadence_seconds": 60,
            "stale_threshold_seconds": self.config.stablecoin_stale_seconds,
            "values": stable_details,
            "last_valid_at": max((item["as_of"] for item in rows
                if item["coverage_flags"].get(ComponentName.STABLECOINS.value, False)), default=None),
            "coverage_count": coverage["component_actual"].get(ComponentName.STABLECOINS.value, 0),
            "source_warning_events": len(stable_warnings),
            "last_source_warning": stable_warnings[-1].detail if stable_warnings else None,
            "missing_reason": None if stable_component and stable_component.quality_valid
                              else "USD_ANCHOR_UNAVAILABLE_OR_STALE",
        }

        for name in (ComponentName.BREADTH, ComponentName.LEADERSHIP):
            usable = [item["as_of"] for item in rows if item["coverage_flags"].get(name.value, False)]
            components[name.value] = {
                "status": "READY" if usable else "INSUFFICIENT_CONTEXT",
                "first_usable_at": min(usable, default=None),
                "last_valid_at": max(usable, default=None),
                "coverage_count": coverage["component_actual"].get(name.value, 0),
                "missing_reason": None if usable else "DEPENDENCY_UNAVAILABLE",
            }

        strategy = coverage["strategy_readiness"]
        for profile, value in strategy.items():
            required = STRATEGY_REQUIREMENT_PROFILES[profile]
            values = [estimates.get(item.value) for item in required if estimates.get(item.value)]
            value["estimated_readiness"] = max(values, default=None)

        return {
            "as_of": current,
            "collector": collector or {"status": "PERSISTED_EVIDENCE_ONLY"},
            "summary": summary,
            "components": components,
            "strategy_readiness": strategy,
            "coverage_denominator": coverage["denominator_explanation"],
            "historical_warmup_policy": {
                "enabled_after_next_normal_restart": True,
                "future_snapshots_only": True,
                "provenance": "BACKFILLED",
                "old_snapshots_rewritten": False,
            },
        }
