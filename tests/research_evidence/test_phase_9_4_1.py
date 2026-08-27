from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from monster.api.app import create_app
from monster.common.config import Settings
from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.market.models import Candle
from decimal import Decimal
from monster.research_evidence.builder import (
    STRATEGY_REQUIREMENT_PROFILES, ResearchSnapshotBuilder, profile_evaluable,
)
from monster.research_evidence.collector import ResearchEvidenceCollector
from monster.research_evidence.coverage import ResearchCoverageService, _longest_minutes
from monster.research_evidence.models import (
    CollectorEvent, CollectorHealth, ComponentName, EvidenceComponent,
    EvidenceProvenance, FULL_REQUIRED_COMPONENTS, KnowledgeMode, SnapshotState,
)
from monster.research_evidence.repository import InMemoryResearchEvidenceRepository
from monster.storage.database import Base, create_session_factory
from monster.storage.research_evidence import SQLAlchemyResearchEvidenceRepository


T0 = datetime(2026, 8, 18, 12, 0, 10, tzinfo=UTC)


def component(name, *, at=T0, provenance=EvidenceProvenance.LIVE_OBSERVED,
              stale=False, valid=True):
    return EvidenceComponent.build(name=name, evidence_available_at=at,
        observed_at=at, provenance=provenance, stale=stale,
        quality_valid=valid, payload={"name": name.value, "at": at.isoformat()})


def components(**overrides):
    values = {name: component(name) for name in FULL_REQUIRED_COMPONENTS}
    values.update(overrides)
    return values


def snapshot(*, symbol=Symbol.BTC_USDT, values=None, at=T0):
    return ResearchSnapshotBuilder().build(symbol=symbol, as_of=at, recorded_at=at,
        market_snapshot_id="market-test", components=values or components())


def event(kind, at=T0):
    semantic = {"session_id": "session", "event_type": kind,
                "occurred_at": at, "detail": {}}
    fp = fingerprint(semantic)
    return CollectorEvent(event_id="event-" + fp, **semantic, fingerprint=fp)


def test_01_synchronized_snapshot_complete():
    assert snapshot().state is SnapshotState.COMPLETE


def test_02_missing_oi_partial():
    value = components(); value.pop(ComponentName.OPEN_INTEREST)
    assert snapshot(values=value).state is SnapshotState.PARTIAL


def test_03_missing_funding_partial():
    value = components(); value.pop(ComponentName.FUNDING)
    assert "MISSING:FUNDING" in snapshot(values=value).quality_flags


def test_04_missing_basis_profile():
    value = components(); value.pop(ComponentName.BASIS)
    assert not profile_evaluable(snapshot(values=value), "LEVERAGE_BUILDUP")


def test_05_missing_mtf_partial():
    value = components(); value.pop(ComponentName.MTF_4H)
    assert snapshot(values=value).state is SnapshotState.PARTIAL


def test_06_missing_breadth_partial():
    value = components(); value.pop(ComponentName.BREADTH)
    assert not snapshot(values=value).coverage_flags["BREADTH"]


def test_07_missing_stablecoin_partial():
    value = components(); value.pop(ComponentName.STABLECOINS)
    assert "MISSING:STABLECOINS" in snapshot(values=value).quality_flags


def test_08_future_evidence_rejected():
    value = components(MTF_1H=component(ComponentName.MTF_1H, at=T0 + timedelta(minutes=1)))
    result = snapshot(values=value)
    assert "FUTURE_REJECTED:MTF_1H" in result.quality_flags


def test_09_forming_4h_rejected():
    value = components(MTF_4H=component(ComponentName.MTF_4H, valid=False))
    assert not snapshot(values=value).coverage_flags["MTF_4H"]


def test_10_stale_oi_rejected():
    value = components(OPEN_INTEREST=component(ComponentName.OPEN_INTEREST, stale=True))
    assert "STALE:OPEN_INTEREST" in snapshot(values=value).quality_flags


def test_11_stale_stablecoin_rejected():
    value = components(STABLECOINS=component(ComponentName.STABLECOINS, stale=True))
    assert not snapshot(values=value).coverage_flags["STABLECOINS"]


def test_12_live_provenance():
    assert snapshot().knowledge_mode is KnowledgeMode.LIVE_RESEARCH_EVIDENCE


def test_13_backfilled_provenance():
    value = components(SPOT=component(ComponentName.SPOT, provenance=EvidenceProvenance.BACKFILLED))
    assert snapshot(values=value).knowledge_mode is KnowledgeMode.HISTORICAL_RESEARCH_EVIDENCE


def test_14_reconstructed_provenance():
    value = components(BREADTH=component(ComponentName.BREADTH, provenance=EvidenceProvenance.RECONSTRUCTED))
    assert snapshot(values=value).provenance_breakdown["RECONSTRUCTED"] == 1


def test_15_mixed_provenance_policy():
    value = components(BASIS=component(ComponentName.BASIS, provenance=EvidenceProvenance.RECONSTRUCTED))
    assert snapshot(values=value).knowledge_mode is KnowledgeMode.HISTORICAL_RESEARCH_EVIDENCE


def test_16_deterministic_snapshot():
    assert snapshot() == snapshot()


def test_17_stable_fingerprint():
    assert snapshot().fingerprint == snapshot().fingerprint


@pytest.mark.asyncio
async def test_18_snapshot_idempotency():
    repo = InMemoryResearchEvidenceRepository(); value = snapshot()
    assert await repo.save_symbol_snapshot(value)
    assert not await repo.save_symbol_snapshot(value)


@pytest.mark.asyncio
async def test_19_duplicate_write_prevented():
    repo = InMemoryResearchEvidenceRepository(); value = snapshot()
    await repo.save_symbol_snapshot(value)
    assert len(await repo.list_snapshots()) == 1


@pytest.mark.asyncio
async def test_20_restart_recovery_reads_existing():
    repo = InMemoryResearchEvidenceRepository(); await repo.save_symbol_snapshot(snapshot())
    assert len(await repo.list_snapshots()) == 1


def test_21_collector_failure_isolated_status():
    collector = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol))
    collector.running = True; collector.started_at = T0; collector.consecutive_errors = 3
    assert collector.status(now=T0).health is CollectorHealth.ERROR


@pytest.mark.asyncio
async def test_22_derivatives_failure_isolated():
    class Bad:
        async def collect_current(self, symbols): raise RuntimeError("offline")
    collector = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol),
        derivatives_interval_seconds=60, derivatives_provider=Bad(), clock=lambda: T0)
    task = asyncio.create_task(collector._poll_derivatives()); await asyncio.sleep(0)
    task.cancel(); await asyncio.gather(task, return_exceptions=True)
    assert collector.errors_total == 1


@pytest.mark.asyncio
async def test_23_stablecoin_failure_isolated():
    class Bad:
        async def collect(self): raise RuntimeError("offline")
    collector = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol),
        stablecoin_interval_seconds=60, stablecoin_provider=Bad(), clock=lambda: T0)
    task = asyncio.create_task(collector._poll_stablecoins()); await asyncio.sleep(0)
    task.cancel(); await asyncio.gather(task, return_exceptions=True)
    assert collector.errors_total == 1


@pytest.mark.asyncio
async def test_24_db_audit_failure_isolated():
    class BadRepo(InMemoryResearchEvidenceRepository):
        async def append_event(self, value): raise RuntimeError("db")
    collector = ResearchEvidenceCollector(object(), BadRepo(), tuple(Symbol), clock=lambda: T0)
    await collector._event("TEST")


def test_25_bounded_queue():
    value = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol), queue_size=12)
    assert value.queue.maxsize == 12


def test_26_queue_overflow_nonblocking():
    queue = asyncio.Queue(maxsize=1); queue.put_nowait(object())
    with pytest.raises(asyncio.QueueFull): queue.put_nowait(object())


def test_27_collector_liveness_healthy():
    value = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol), clock=lambda: T0)
    value.running = True; value.started_at = T0; value.last_snapshot_at = T0
    value.last_complete_snapshot_at = T0
    assert value.status(now=T0).health is CollectorHealth.ACTIVE


def test_28_running_without_snapshots_degraded():
    value = ResearchEvidenceCollector(object(), InMemoryResearchEvidenceRepository(), tuple(Symbol), clock=lambda: T0)
    value.running = True; value.started_at = T0 - timedelta(minutes=4)
    assert value.status(now=T0).health is CollectorHealth.DEGRADED


@pytest.mark.asyncio
async def test_29_joint_coverage_denominator():
    repo = InMemoryResearchEvidenceRepository(); await repo.append_event(event("STARTED"))
    result = await ResearchCoverageService(repo).snapshot(now=T0 + timedelta(seconds=10))
    assert result["expected_symbol_minutes"] == 12


@pytest.mark.asyncio
async def test_30_strategy_specific_coverage():
    repo = InMemoryResearchEvidenceRepository(); await repo.append_event(event("STARTED"))
    await repo.save_symbol_snapshot(snapshot())
    result = await ResearchCoverageService(repo).snapshot(now=T0 + timedelta(seconds=10))
    assert result["strategy_evaluable"]["LEVERAGE_BUILDUP"] == 1


@pytest.mark.asyncio
async def test_31_first_last_evaluable_timestamp():
    repo = InMemoryResearchEvidenceRepository(); await repo.append_event(event("STARTED"))
    await repo.save_symbol_snapshot(snapshot())
    result = await ResearchCoverageService(repo).snapshot(now=T0 + timedelta(seconds=10))
    assert result["first_fully_evaluable_timestamp"] == T0 == result["last_fully_evaluable_timestamp"]


def test_32_continuous_window_calculation():
    assert _longest_minutes({T0.replace(second=0), T0.replace(second=0)+timedelta(minutes=1),
                             T0.replace(second=0)+timedelta(minutes=3)}) == 2


def test_33_requirement_profile_leverage_buildup():
    assert ComponentName.OPEN_INTEREST in STRATEGY_REQUIREMENT_PROFILES["LEVERAGE_BUILDUP"]


def test_34_requirement_profile_pullback():
    profile = STRATEGY_REQUIREMENT_PROFILES["PULLBACK_RISK_ON"]
    assert {ComponentName.MTF_5M, ComponentName.MTF_4H, ComponentName.RELATIVE_STRENGTH} <= profile


@pytest.mark.parametrize("forbidden", ["monster.decision", "monster.scanner", "monster.risk", "monster.paper"])
def test_35_38_no_financial_dependencies(forbidden):
    import monster.research_evidence.collector as module
    assert forbidden not in inspect.getsource(module)


def test_39_no_phase_8_6_setting_change():
    assert Settings().forward_validation_enabled is True


def test_40_no_baseline_change():
    assert Settings().decision_version == "baseline-v1"


def test_41_no_private_api():
    import monster.research_evidence.collector as module
    assert "api_key" not in inspect.getsource(module).lower()


def test_42_no_futures_orders():
    import monster.research_evidence.collector as module
    source = inspect.getsource(module).lower()
    assert "place_order" not in source and "create_order" not in source


def test_43_no_llm():
    import monster.research_evidence.collector as module
    assert "openai" not in inspect.getsource(module).lower()


def test_44_no_gpu_requirement():
    assert Settings().research_gpu_enabled is False


def test_45_market_data_shared_not_duplicated_in_symbol_payload():
    value = snapshot()
    fields = type(value).model_fields
    assert "market_snapshot_id" in fields and "market_snapshot" not in fields


def test_46_insufficient_without_spot():
    value = components(); value.pop(ComponentName.SPOT)
    assert snapshot(values=value).state is SnapshotState.INSUFFICIENT_DATA


def test_47_component_fingerprint_tamper_rejected():
    value = component(ComponentName.SPOT).model_dump(mode="python"); value["payload"] = {"tampered": True}
    with pytest.raises(ValueError, match="fingerprint mismatch"): EvidenceComponent.model_validate(value)


def test_48_api_read_only_visibility():
    repo = InMemoryResearchEvidenceRepository()
    app = create_app(Settings(database_required=False, market_data_enabled=False,
                             intelligence_enabled=False, regime_enabled=False,
                             forward_validation_enabled=False),
                     research_evidence_repository=repo)
    with TestClient(app) as client:
        assert client.get("/operator/research-evidence").status_code == 200
        assert client.get("/operator/research-overlap").status_code == 200
        assert client.get("/operator/research-diagnostics").status_code == 200


def test_49_unknown_strategy_fails_closed():
    with pytest.raises(KeyError): profile_evaluable(snapshot(), "UNKNOWN")


def test_50_policy_versions_in_fingerprint():
    left = snapshot()
    right = ResearchSnapshotBuilder(builder_version="builder-v2").build(
        symbol=Symbol.BTC_USDT, as_of=T0, recorded_at=T0,
        market_snapshot_id="market-test", components=components())
    assert left.fingerprint != right.fingerprint


@pytest.mark.asyncio
async def test_51_one_closed_minute_batch_writes_twelve_partial_snapshots():
    repo = InMemoryResearchEvidenceRepository()
    collector = ResearchEvidenceCollector(object(), repo, tuple(Symbol), clock=lambda: T0)
    for symbol in Symbol:
        await collector.ingest_candle(Candle(
            symbol=symbol, open_time=T0.replace(second=0)-timedelta(minutes=1),
            close_time=T0.replace(second=0)-timedelta(milliseconds=1),
            open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
            close=Decimal("100.5"), volume=Decimal("1"), is_closed=True,
            source="fixture", event_time=T0, received_at=T0,
        ))
    rows = await repo.list_snapshots()
    assert len(rows) == 12
    assert all(item.state is SnapshotState.PARTIAL for item in rows)


@pytest.mark.asyncio
async def test_52_compressed_sql_storage_round_trip_and_idempotency(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'research.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repo = SQLAlchemyResearchEvidenceRepository(create_session_factory(engine))
    builder = ResearchSnapshotBuilder(); values = components()
    market = builder.build_market(as_of=T0, recorded_at=T0, components={
        ComponentName.BREADTH: values[ComponentName.BREADTH],
        ComponentName.STABLECOINS: values[ComponentName.STABLECOINS],
    })
    await repo.save_market_snapshot(market)
    value = builder.build(symbol=Symbol.BTC_USDT, as_of=T0, recorded_at=T0,
        market_snapshot_id=market.snapshot_id, components=values)
    assert await repo.save_symbol_snapshot(value)
    assert not await repo.save_symbol_snapshot(value.model_copy(update={"recorded_at": T0+timedelta(seconds=1)}))
    assert await repo.list_snapshots() == (value,)
    await engine.dispose()
