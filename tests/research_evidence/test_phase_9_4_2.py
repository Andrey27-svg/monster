from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from monster.common.config import Settings
from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.repository import InMemoryCandleRepository
from monster.market_context.models import (
    AggregatedCandle, CandleStatus, ContextConfig, ContextTimeframe,
    ProvenanceMode,
)
from monster.market_context.service import (
    breadth_snapshot, multi_timeframe_snapshot, relative_strength, timeframe_context,
)
from monster.market_context.stablecoins import (
    StablecoinCollection, observation, stablecoin_snapshot,
)
from monster.research_evidence.builder import ResearchSnapshotBuilder
from monster.research_evidence.collector import ResearchEvidenceCollector
from monster.research_evidence.coverage import (
    InvalidCoverageWindow, ResearchCoverageService, normalize_window,
)
from monster.research_evidence.diagnostics import ResearchDiagnosticsService
from monster.research_evidence.models import (
    CollectorEvent, ComponentName, EvidenceComponent, EvidenceProvenance,
    FULL_REQUIRED_COMPONENTS,
)
from monster.research_evidence.repository import InMemoryResearchEvidenceRepository


T0 = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)


def _event(kind: str, at: datetime) -> CollectorEvent:
    values = {"session_id": "session", "event_type": kind,
              "occurred_at": at, "detail": {}}
    fp = fingerprint(values)
    return CollectorEvent(event_id="event-" + fp, **values, fingerprint=fp)


def _component(name: ComponentName, at: datetime = T0) -> EvidenceComponent:
    return EvidenceComponent.build(
        name=name, evidence_available_at=at, observed_at=at,
        provenance=EvidenceProvenance.LIVE_OBSERVED, payload={"name": name.value},
    )


def _snapshot(at: datetime = T0, symbol: Symbol = Symbol.BTC_USDT):
    return ResearchSnapshotBuilder().build(
        symbol=symbol, as_of=at, recorded_at=at, market_snapshot_id="market",
        components={name: _component(name, at) for name in FULL_REQUIRED_COMPONENTS},
    )


def _aggregate(symbol: Symbol, timeframe: ContextTimeframe, index: int = 0,
               provenance: ProvenanceMode = ProvenanceMode.LIVE_OBSERVED):
    start = T0 - timeframe.duration * (index + 1)
    values = dict(
        symbol=symbol, timeframe=timeframe, open_time=start,
        close_time=start + timeframe.duration - timedelta(milliseconds=1),
        open=Decimal("100"), high=Decimal("102"), low=Decimal("99"),
        close=Decimal("101"), volume=Decimal("10"), quote_volume=Decimal("1000"),
        observed_at=start + timeframe.duration,
        status=CandleStatus.COMPLETE, expected_minutes=timeframe.minutes,
        actual_minutes=timeframe.minutes, source="fixture", provenance=provenance,
        provenance_breakdown={provenance.value: timeframe.minutes},
        quality_issues=(), evidence_fingerprints=(),
    )
    return AggregatedCandle(**values, fingerprint=fingerprint(values))


@pytest.mark.asyncio
async def test_01_last_6h_coverage_alias_works():
    repo = InMemoryResearchEvidenceRepository()
    await repo.append_event(_event("STARTED", T0-timedelta(hours=8)))
    await repo.save_symbol_snapshot(_snapshot())
    value = await ResearchCoverageService(repo).snapshot(now=T0, window="last_6h")
    assert value["canonical_window"] == "6h" and value["expected_symbol_minutes"] > 0


@pytest.mark.asyncio
async def test_02_last_6h_overlap_data_works():
    repo = InMemoryResearchEvidenceRepository()
    await repo.append_event(_event("STARTED", T0-timedelta(hours=8)))
    await repo.save_symbol_snapshot(_snapshot())
    value = await ResearchCoverageService(repo).snapshot(now=T0, window="last_6h")
    assert value["fully_evaluable_symbol_minutes"] == 1


def test_03_invalid_window_fails_explicitly():
    with pytest.raises(InvalidCoverageWindow, match="unknown research coverage window"):
        normalize_window("forever")


def test_04_no_timedelta_max_overflow_fallback():
    import monster.research_evidence.coverage as module
    assert "timedelta.max" not in inspect.getsource(module)


@pytest.mark.parametrize("component", ["MTF_1H", "MTF_4H", "MTF_1D"])
@pytest.mark.asyncio
async def test_05_07_higher_timeframe_warmup_reason(component):
    repo = InMemoryResearchEvidenceRepository()
    value = await ResearchDiagnosticsService(repo).snapshot(now=T0)
    assert value["components"][component]["missing_reason"] == "EXPECTED_WARMUP"


def _minute(index: int, *, received_offset: int = 0) -> Candle:
    start = T0 - timedelta(minutes=100-index)
    return Candle(
        symbol=Symbol.BTC_USDT, timeframe=Timeframe.ONE_MINUTE,
        open_time=start, close_time=start+timedelta(minutes=1)-timedelta(milliseconds=1),
        open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
        close=Decimal("100.5"), volume=Decimal("1"), quote_volume=Decimal("100"),
        is_closed=True, source="fixture", event_time=start+timedelta(minutes=1),
        received_at=start+timedelta(minutes=1, seconds=received_offset),
    )


@pytest.mark.asyncio
async def test_08_historical_warmup_reuse_point_in_time_safe():
    candles = InMemoryCandleRepository()
    await candles.upsert_many([_minute(index) for index in range(100)])
    repo = InMemoryResearchEvidenceRepository()
    collector = ResearchEvidenceCollector(
        object(), repo, (Symbol.BTC_USDT,), warmup_repository=candles,
        historical_warmup_days=1, historical_source="fixture", clock=lambda: T0,
    )
    collector.started_at = T0
    await collector._historical_warmup()
    values = await repo.latest_aggregates(
        symbol=Symbol.BTC_USDT.value, timeframe=ContextTimeframe.FIVE_MINUTES,
    )
    assert len(values) == 20


@pytest.mark.asyncio
async def test_09_future_candle_still_blocked_from_warmup():
    candles = InMemoryCandleRepository()
    future = _minute(99).model_copy(update={"received_at": T0+timedelta(seconds=1)})
    await candles.upsert(future)
    repo = InMemoryResearchEvidenceRepository()
    collector = ResearchEvidenceCollector(
        object(), repo, (Symbol.BTC_USDT,), warmup_repository=candles,
        historical_warmup_days=1, historical_source="fixture", clock=lambda: T0,
    )
    collector.started_at = T0
    await collector._historical_warmup()
    assert not await repo.aggregate_records()


@pytest.mark.asyncio
async def test_10_backfilled_provenance_preserved():
    candles = InMemoryCandleRepository()
    await candles.upsert_many([_minute(index) for index in range(5)])
    repo = InMemoryResearchEvidenceRepository()
    collector = ResearchEvidenceCollector(
        object(), repo, (Symbol.BTC_USDT,), warmup_repository=candles,
        historical_warmup_days=1, historical_source="fixture", clock=lambda: T0,
    )
    collector.started_at = T0
    await collector._historical_warmup()
    assert {item.provenance for item in await repo.aggregate_records()} == {ProvenanceMode.BACKFILLED}


def _multi_for(symbols: tuple[Symbol, ...], count: int):
    result = {}
    for symbol in symbols:
        values = [_aggregate(symbol, ContextTimeframe.FIFTEEN_MINUTES, index)
                  for index in range(count)]
        context = timeframe_context(values, symbol=symbol,
            timeframe=ContextTimeframe.FIFTEEN_MINUTES, as_of=T0, config=ContextConfig())
        result[symbol] = multi_timeframe_snapshot(
            {ContextTimeframe.FIFTEEN_MINUTES: context}, symbol=symbol, as_of=T0)
    return result


def test_11_rs_missing_reason_codes():
    multi = _multi_for((Symbol.BTC_USDT, Symbol.ETH_USDT), 1)
    breadth = breadth_snapshot(multi, as_of=T0, configured_universe=2)
    values = relative_strength(multi, breadth, as_of=T0, config=ContextConfig())
    missing = next(item for item in values if item.timeframe is ContextTimeframe.ONE_HOUR)
    assert {"MISSING_ASSET_WINDOW", "MISSING_BTC_BENCHMARK",
            "MISSING_ETH_BENCHMARK", "MISSING_MARKET_BENCHMARK"} <= set(missing.quality_issues)


def test_12_rs_available_when_dependencies_valid():
    multi = _multi_for((Symbol.BTC_USDT, Symbol.ETH_USDT), 2)
    breadth = breadth_snapshot(multi, as_of=T0, configured_universe=2)
    values = relative_strength(multi, breadth, as_of=T0, config=ContextConfig())
    ready = [item for item in values if item.timeframe is ContextTimeframe.FIFTEEN_MINUTES]
    assert ready and all(item.market_relative is not None and not item.quality_issues for item in ready)


def _stable(coin: str, price: str, at: datetime, source: str):
    return observation(stablecoin=coin, pair=f"{coin}/USD", price=price,
        event_time=at, observed_at=at, source=source, raw={"price": price})


def test_13_stablecoin_fresh_accepted():
    value = stablecoin_snapshot((_stable("USDT", "1", T0, "a"),
        _stable("USDC", "1", T0, "b")), as_of=T0, config=ContextConfig())
    assert all(not item.stale for item in value.values.values())


def test_14_stablecoin_stale_rejected():
    old = T0-timedelta(minutes=6)
    value = stablecoin_snapshot((_stable("USDT", "1", old, "a"),
        _stable("USDC", "1", old, "b")), as_of=T0, config=ContextConfig())
    assert all(item.stale for item in value.values.values())


@pytest.mark.asyncio
async def test_15_stablecoin_refresh_path_ingests():
    class Provider:
        async def collect(self):
            return StablecoinCollection((_stable("USDT", "1", T0, "a"),), (), 1)
    collector = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(),
        (Symbol.BTC_USDT,), stablecoin_provider=Provider(), clock=lambda: T0)
    task = __import__("asyncio").create_task(collector._poll_stablecoins())
    await __import__("asyncio").sleep(0); task.cancel()
    await __import__("asyncio").gather(task, return_exceptions=True)
    assert len(collector.stable_observations) == 1


def test_16_stablecoin_cross_reconstructs_missing_anchor():
    cross = observation(stablecoin="USDT", pair="USDT/USDC", price="1.001",
        event_time=T0, observed_at=T0, source="cross", raw={"price": "1.001"},
        provenance=ProvenanceMode.RECONSTRUCTED)
    value = stablecoin_snapshot((_stable("USDC", "1", T0, "kraken"), cross),
                                as_of=T0, config=ContextConfig())
    assert value.values["USDT"].observed_price_usd == Decimal("1.001")
    assert ProvenanceMode.RECONSTRUCTED in value.values["USDT"].provenance


@pytest.mark.asyncio
async def test_17_duplicate_snapshot_prevented():
    repo = InMemoryResearchEvidenceRepository(); value = _snapshot()
    assert await repo.save_symbol_snapshot(value)
    assert not await repo.save_symbol_snapshot(value)
    assert (await repo.snapshot_summary())["duplicate_symbol_as_of_groups"] == 0


def test_18_rolling_counter_semantics_explicit():
    collector = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(),
                                          (Symbol.BTC_USDT,))
    collector._recent.extend([T0-timedelta(seconds=59), T0])
    value = collector.status(now=T0)
    assert value.snapshots_last_minute == 2 == value.snapshots_rolling_60s
    assert "rolling 60-second" in value.counter_semantics


@pytest.mark.asyncio
async def test_19_mtf_diagnostics_deterministic():
    repo = InMemoryResearchEvidenceRepository()
    for index in range(3):
        await repo.save_aggregate(_aggregate(Symbol.BTC_USDT, ContextTimeframe.ONE_HOUR, index))
    service = ResearchDiagnosticsService(repo)
    assert await service.snapshot(now=T0) == await service.snapshot(now=T0)


@pytest.mark.asyncio
async def test_20_strategy_readiness_deterministic():
    repo = InMemoryResearchEvidenceRepository(); await repo.append_event(_event("STARTED", T0))
    await repo.save_symbol_snapshot(_snapshot())
    left = await ResearchCoverageService(repo).snapshot(now=T0)
    right = await ResearchCoverageService(repo).snapshot(now=T0)
    assert left["strategy_readiness"] == right["strategy_readiness"]


@pytest.mark.asyncio
async def test_21_coverage_denominator_preserved_for_old_start():
    repo = InMemoryResearchEvidenceRepository()
    await repo.append_event(_event("STARTED", T0-timedelta(hours=8)))
    await repo.save_symbol_snapshot(_snapshot())
    value = await ResearchCoverageService(repo).snapshot(now=T0, window="last_6h")
    assert value["expected_symbol_minutes"] == 361 * 12


@pytest.mark.parametrize("forbidden", [
    "monster.decision", "monster.scanner", "monster.risk", "monster.paper",
])
def test_22_25_no_financial_wiring(forbidden):
    import monster.research_evidence.collector as module
    assert forbidden not in inspect.getsource(module)


def test_26_phase_8_6_and_baseline_unchanged():
    assert Settings().forward_validation_enabled and Settings().decision_version == "baseline-v1"


def test_27_no_private_api_or_llm():
    import monster.research_evidence.collector as module
    source = inspect.getsource(module).lower()
    assert "api_key" not in source and "openai" not in source and "place_order" not in source


def test_28_no_gpu_requirement():
    assert Settings().research_gpu_enabled is False
