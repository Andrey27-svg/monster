from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncEngine

from monster.common.config import Settings, get_settings
from monster.common.fingerprint import fingerprint
from monster.common.logging import configure_logging
from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureState
from monster.features.service import FeatureService
from monster.market.binance import BinanceMarketDataProvider
from monster.market.binance_venue import BinanceVenueMarketDataProvider
from monster.market.bybit import BybitMarketDataProvider
from monster.market.candles import CandleService
from monster.market.live import MultiExchangeLiveCoordinator
from monster.market.history import HistoricalCrossExchangeObserver
from monster.market.models import Symbol, Timeframe
from monster.market.multiexchange import MultiExchangeMarketIntelligence
from monster.market.observer import MarketObserver
from monster.market.provider import MarketDataProvider
from monster.market.repository import CandleRepository, InMemoryCandleRepository
from monster.market.venue import ExchangeVenue, MultiExchangeConfig
from monster.paper.errors import PaperExchangeError, PositionNotFoundError
from monster.paper.binance import BinanceOrderBookProvider
from monster.paper.execution import ExecutionCostModel, FixedRubUsdtConverter
from monster.paper.market import MonsterMarketPriceProvider
from monster.paper.models import ClosePaperOrder, ExecutionComparisonRequest, OpenPaperOrder
from monster.paper.provider import MarketExecutionDataProvider, PaperMarketPriceProvider
from monster.paper.repository import InMemoryPaperRepository, PaperRepository
from monster.paper.service import PaperExchange
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService
from monster.risk.exposure import PaperRiskPortfolioProvider
from monster.risk.models import RiskControlledOpenRequest, RiskRequest
from monster.risk.policy import RiskPolicy, RiskPolicyConfig
from monster.risk.service import (
    InMemoryRiskRepository,
    RiskControlledPaperService,
    RiskEngineError,
    RiskRepository,
    RiskService,
)
from monster.regime.config import RegimeConfig
from monster.regime.repository import (
    InMemoryRegimeShockRepository,
    RegimeShockRepository,
)
from monster.regime.service import RegimeService
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import (
    check_database,
    create_database_engine,
    create_session_factory,
)
from monster.storage.paper import SQLAlchemyPaperRepository
from monster.storage.risk import SQLAlchemyRiskRepository
from monster.storage.multiexchange import SQLAlchemyCrossExchangeSnapshotRepository
from monster.storage.regime import SQLAlchemyRegimeShockRepository
from monster.runtime.configuration import critical_config_fingerprint
from monster.runtime.compatibility import (
    ActiveForwardFingerprintEvidence,
    RuntimeCompatibilityEvidence,
)
from monster.runtime.catchup import RuntimeCatchUpEngine
from monster.runtime.market import BackfillSource, MarketBackfillService, StartupPlanner
from monster.runtime.models import ReconciliationStatus, RuntimeState
from monster.runtime.reconciliation import ReconciliationEngine
from monster.runtime.repository import InMemoryRuntimeRepository
from monster.runtime.service import RuntimeLifecycleService
from monster.storage.runtime import SQLAlchemyRuntimeRepository
from monster.intelligence.collector import RSSAtomCollector
from monster.intelligence.models import HistoricalMode
from monster.intelligence.registry import default_source_registry
from monster.intelligence.repository import InMemoryIntelligenceRepository
from monster.intelligence.service import CollectorCoordinator, IntelligenceService
from monster.storage.intelligence import SQLAlchemyIntelligenceRepository
from monster.autopsy.repository import AutopsyRepository, InMemoryAutopsyRepository
from monster.autopsy.service import TradeAutopsyService
from monster.storage.autopsy import SQLAlchemyAutopsyRepository
from monster.autopsy.models import AnalysisMode
from monster.storage.autopsy_source import SavedTradeAutopsyLoader
from monster.decision.configuration import decision_policy_from_settings
from monster.decision.live import LiveDecisionCoordinator
from monster.decision.repository import DecisionRepository, InMemoryDecisionRepository
from monster.decision.service import DecisionExecutionService
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.forward.live import ForwardCollectionCoordinator, ForwardEntrySnapshotFactory
from monster.forward.benchmark import calendar_benchmarks
from monster.forward.models import ExperimentState
from monster.forward.models import EnrollmentStatus
from monster.forward.protocol import frozen_component_fingerprints
from monster.forward.repository import ForwardRepository, InMemoryForwardRepository
from monster.forward.service import ForwardValidationService
from monster.agents.models import AgentReadiness
from monster.agents.repository import AgentResearchRepository, InMemoryAgentResearchRepository
from monster.storage.agents import SQLAlchemyAgentResearchRepository
from monster.storage.forward import SQLAlchemyForwardRepository
from monster.observability.models import WatchdogInput
from monster.observability.repository import (
    FunnelEventRepository,
    InMemoryFunnelEventRepository,
)
from monster.observability.service import DecisionFunnelService, build_watchdog
from monster.storage.funnel import SQLAlchemyFunnelEventRepository
from monster.observability.coverage import ForwardCoverageService
from monster.observability.coverage_repository import (
    CoverageEvidenceRepository,
    InMemoryCoverageEvidenceRepository,
)
from monster.storage.coverage import SQLAlchemyCoverageEvidenceRepository
from monster.storage.universe import SQLAlchemyUniverseRepository
from monster.universe.models import KnowledgeMode, MarketType as UniverseMarketType, UniverseSelection, Venue
from monster.universe.repository import InMemoryUniverseRepository, UniverseRepository
from monster.universe.service import UniverseService
from monster.universe.provider import (
    BinanceSpotUniverseProvider, BybitSpotUniverseProvider, UniverseMetadataProvider,
)
from monster.derivatives.repository import FileDerivativesRepository
from monster.market_context.repository import FileMarketContextRepository
from monster.research_evidence.collector import ResearchEvidenceCollector
from monster.research_evidence.coverage import InvalidCoverageWindow, ResearchCoverageService
from monster.research_evidence.diagnostics import ResearchDiagnosticsService
from monster.research_evidence.repository import ResearchEvidenceRepository
from monster.storage.research_evidence import SQLAlchemyResearchEvidenceRepository
from monster.onchain.repository import (
    InMemoryResearchIntelligenceRepository,
    ResearchIntelligenceRepository,
)
from monster.onchain.service import ResearchIntelligenceService
from monster.storage.onchain import SQLAlchemyResearchIntelligenceRepository
from monster.integrity.coverage import (
    decision_symbol_minute_coverage,
    experiment_calendar_coverage,
    recorded_runtime_coverage,
)
from monster.integrity.models import IntegrityStatus
from monster.integrity.repository import InMemoryForwardIntegrityRepository
from monster.integrity.service import ForwardIntegrityService
from monster.integrity.runtime_health import summarize_runtime_health
from monster.storage.integrity import SQLAlchemyForwardIntegrityRepository
from monster.pump.detector import PumpDetector
from monster.pump.service import load_current_pump_histories


logger = logging.getLogger(__name__)
APP_VERSION = "0.20.0"
SCHEMA_REVISION = "20260821_0025"


def _forward_component_fingerprints(experiment) -> dict[str, str]:
    frozen = experiment.frozen
    return {
        "feature": frozen.feature_fingerprint,
        "scanner": frozen.scanner_fingerprint,
        "decision": frozen.decision_fingerprint,
        "risk": frozen.risk_fingerprint,
        "execution": frozen.execution_fingerprint,
        "regime": frozen.regime_fingerprint,
        "shock": frozen.shock_fingerprint,
        "causal_protocol": frozen.causal_protocol_fingerprint,
        "experience_taxonomy": frozen.experience_taxonomy_fingerprint,
        "diagnostic": frozen.diagnostic_fingerprint,
        "intelligence_processing": frozen.intelligence_processing_fingerprint,
        "source_registry": frozen.source_registry_fingerprint,
        "baseline": frozen.baseline_fingerprint,
    }


async def _runtime_compatibility_evidence(
    settings: Settings,
    repository: ForwardRepository,
) -> RuntimeCompatibilityEvidence:
    current = frozen_component_fingerprints(settings)
    active = []
    for experiment in await repository.list_experiments():
        if experiment.state not in {
            ExperimentState.SEALED,
            ExperimentState.COLLECTING,
            ExperimentState.PAUSED,
        }:
            continue
        payload = experiment.model_dump(
            mode="python", exclude={"experiment_revision_id", "fingerprint"}
        )
        active.append(
            ActiveForwardFingerprintEvidence(
                experiment_id=experiment.experiment_id,
                experiment_fingerprint=experiment.fingerprint,
                payload_fingerprint=fingerprint(payload),
                financial_config_fingerprint=experiment.config_fingerprint,
                component_fingerprints=_forward_component_fingerprints(experiment),
            )
        )
    return RuntimeCompatibilityEvidence(
        financial_config_fingerprint=current["all"],
        component_fingerprints=current,
        active_forward_experiments=tuple(active),
    )


def _parse_symbol(value: str) -> Symbol:
    try:
        return Symbol(value.upper())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="unsupported symbol") from exc


def _public_market_tasks_allowed(*, enabled: bool, runtime_state: RuntimeState) -> bool:
    """Public observation is intentionally independent of financial lifecycle state."""
    del runtime_state
    return enabled


def _financial_background_allowed(runtime_state: RuntimeState) -> bool:
    return runtime_state not in {
        RuntimeState.RECOVERY_REQUIRED,
        RuntimeState.RECOVERY_BLOCKED_RESOURCE,
    }


def _multi_exchange_status(
    intelligence: MultiExchangeMarketIntelligence | None,
    coordinator: MultiExchangeLiveCoordinator | None = None,
) -> dict[str, Any]:
    if intelligence is None:
        return {"enabled": False, "shadow_mode": True, "affects_readiness": False}
    result = {
        "enabled": True,
        "shadow_mode": intelligence.config.shadow_mode,
        "affects_readiness": False,
        "config_version": intelligence.config.version,
        "config_fingerprint": intelligence.config.config_fingerprint,
        "snapshot_count": len(intelligence.latest_snapshots),
        "audit_hot_entries": len(intelligence.audit),
        "duplicate_trade_ids": intelligence.duplicate_trade_ids,
        "event_counters": {
            venue.value: values
            for venue, values in intelligence.event_counters().items()
        },
        "venues": {
            venue.value: intelligence.health(venue).model_dump(mode="json")
            for venue in ExchangeVenue
        },
        "research": {
            symbol.value: intelligence.research_metrics(symbol).model_dump(mode="json")
            for symbol in intelligence.symbols
        },
    }
    if coordinator is not None:
        result["background_tasks"] = coordinator.task_status()
        result["websocket_runtime"] = {
            "bybit": coordinator.bybit.websocket_diagnostics.snapshot(),
        }
    return result


def create_app(
    settings: Settings | None = None,
    *,
    provider: MarketDataProvider | None = None,
    repository: CandleRepository | None = None,
    paper_repository: PaperRepository | None = None,
    paper_price_provider: PaperMarketPriceProvider | None = None,
    paper_execution_provider: MarketExecutionDataProvider | None = None,
    risk_repository: RiskRepository | None = None,
    regime_repository: RegimeShockRepository | None = None,
    intelligence_service: IntelligenceService | None = None,
    autopsy_repository: AutopsyRepository | None = None,
    forward_repository: ForwardRepository | None = None,
    decision_repository: DecisionRepository | None = None,
    agent_repository: AgentResearchRepository | None = None,
    funnel_repository: FunnelEventRepository | None = None,
    coverage_repository: CoverageEvidenceRepository | None = None,
    universe_repository: UniverseRepository | None = None,
    universe_metadata_providers: tuple[UniverseMetadataProvider, ...] | None = None,
    derivatives_repository: FileDerivativesRepository | None = None,
    market_context_repository: FileMarketContextRepository | None = None,
    research_evidence_repository: ResearchEvidenceRepository | None = None,
    research_intelligence_repository: ResearchIntelligenceRepository | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    symbols = app_settings.market_symbols
    configure_logging(app_settings.log_level)
    market_provider = provider or BinanceMarketDataProvider(
        app_settings.market_data_ws_url,
        app_settings.market_data_rest_url,
        reconnect_initial_seconds=app_settings.market_data_reconnect_initial_seconds,
        reconnect_max_seconds=app_settings.market_data_reconnect_max_seconds,
    )
    research_metadata_providers = universe_metadata_providers or (
        BinanceSpotUniverseProvider(), BybitSpotUniverseProvider(),
    )
    derivatives_store = derivatives_repository or FileDerivativesRepository()
    market_context_store = market_context_repository or FileMarketContextRepository()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine: AsyncEngine | None = None
        market_task: asyncio.Task[None] | None = None
        multi_exchange_task: asyncio.Task[None] | None = None
        regime_task: asyncio.Task[None] | None = None
        runtime_monitor_task: asyncio.Task[None] | None = None
        intelligence_task: asyncio.Task[None] | None = None
        forward_task: asyncio.Task[None] | None = None
        decision_task: asyncio.Task[None] | None = None
        research_evidence_task: asyncio.Task[None] | None = None
        database_available = repository is not None
        candle_repository = repository
        if candle_repository is None and app_settings.database_required:
            try:
                engine = create_database_engine(app_settings.database_url)
                await check_database(engine)
                candle_repository = SQLAlchemyCandleRepository(create_session_factory(engine))
                database_available = True
                logger.info("Database connected")
            except Exception:
                logger.exception("Database unavailable; service is degraded")
        if candle_repository is None:
            candle_repository = InMemoryCandleRepository()

        runtime_repository = (
            SQLAlchemyRuntimeRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryRuntimeRepository()
        )
        external_intelligence = intelligence_service
        intelligence_coordinator: CollectorCoordinator | None = None
        if external_intelligence is None and app_settings.intelligence_enabled:
            intelligence_repository = (
                SQLAlchemyIntelligenceRepository(create_session_factory(engine))
                if engine is not None and database_available
                else InMemoryIntelligenceRepository()
            )
            registry = default_source_registry()
            external_intelligence = IntelligenceService(
                intelligence_repository,
                registry,
                near_duplicate_threshold=app_settings.intelligence_near_duplicate_threshold,
                dedup_candidate_limit=app_settings.intelligence_dedup_candidate_limit,
                max_raw_chars=app_settings.intelligence_max_raw_chars,
                max_normalized_chars=app_settings.intelligence_max_normalized_chars,
            )
            await external_intelligence.initialize()
            # Automatic network collection is only activated for the real local
            # PostgreSQL runtime. Unit/dev in-memory apps remain network-free.
            if engine is not None and database_available and provider is None:
                collectors = tuple(
                    RSSAtomCollector(
                        source,
                        timeout_seconds=app_settings.intelligence_request_timeout_seconds,
                        max_response_bytes=app_settings.intelligence_max_response_bytes,
                        max_items=app_settings.intelligence_feed_max_items,
                        max_retries=app_settings.intelligence_max_retries,
                        retry_initial_seconds=app_settings.intelligence_retry_initial_seconds,
                    )
                    for source in registry.list(enabled_only=True)
                )
                intelligence_coordinator = CollectorCoordinator(external_intelligence, collectors)
        autopsy_store = autopsy_repository or (
            SQLAlchemyAutopsyRepository(create_session_factory(engine))
            if engine is not None and database_available and app_settings.autopsy_enabled
            else InMemoryAutopsyRepository()
        )
        autopsy_service = TradeAutopsyService(autopsy_store) if app_settings.autopsy_enabled else None
        selected_forward_repository = forward_repository or (
            SQLAlchemyForwardRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryForwardRepository()
        )
        selected_integrity_repository = (
            SQLAlchemyForwardIntegrityRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryForwardIntegrityRepository()
        )
        forward_integrity_service = ForwardIntegrityService(selected_integrity_repository)
        selected_funnel_repository = funnel_repository or (
            SQLAlchemyFunnelEventRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryFunnelEventRepository()
        )
        selected_coverage_repository = coverage_repository or (
            SQLAlchemyCoverageEvidenceRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryCoverageEvidenceRepository()
        )
        funnel_service = DecisionFunnelService(
            selected_funnel_repository,
            selected_forward_repository,
        )
        coverage_service = ForwardCoverageService(
            selected_coverage_repository,
            selected_funnel_repository,
            selected_forward_repository,
        )
        selected_research_repository = research_evidence_repository or (
            SQLAlchemyResearchEvidenceRepository(create_session_factory(engine))
            if engine is not None and database_available else None
        )
        selected_intelligence_repository = research_intelligence_repository or (
            SQLAlchemyResearchIntelligenceRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryResearchIntelligenceRepository()
        )
        onchain_intelligence_service = ResearchIntelligenceService(
            selected_intelligence_repository,
            configured_symbols=tuple(item.value for item in symbols),
        )
        research_coverage_service = (
            ResearchCoverageService(selected_research_repository,
                                    configured_symbols=len(symbols))
            if selected_research_repository is not None else None
        )
        research_collector: ResearchEvidenceCollector | None = None
        runtime_lifecycle = RuntimeLifecycleService(
            runtime_repository,
            version=APP_VERSION,
            config_fingerprint=critical_config_fingerprint(app_settings),
            schema_revision=SCHEMA_REVISION,
            compatibility_evidence=await _runtime_compatibility_evidence(
                app_settings, selected_forward_repository
            ),
        )
        await runtime_lifecycle.start()

        candle_service = CandleService(
            candle_repository,
            market_provider,
            max_age_seconds=app_settings.market_data_max_age_seconds,
            future_tolerance_seconds=app_settings.market_data_future_tolerance_seconds,
            backfill_limit=app_settings.market_data_backfill_limit,
        )
        observer = MarketObserver(
            market_provider,
            candle_service,
            symbols,
            max_age_seconds=app_settings.market_data_max_age_seconds,
        )
        if (
            app_settings.research_evidence_enabled
            and selected_research_repository is not None
            and engine is not None and database_available and provider is None
        ):
            research_collector = ResearchEvidenceCollector(
                observer, selected_research_repository, symbols,
                queue_size=app_settings.research_evidence_queue_size,
                derivatives_interval_seconds=app_settings.research_derivatives_interval_seconds,
                stablecoin_interval_seconds=app_settings.research_stablecoin_interval_seconds,
                stale_liveness_seconds=app_settings.research_liveness_stale_seconds,
                warmup_repository=candle_repository,
                historical_warmup_days=app_settings.research_historical_warmup_days,
                live_allowed=lambda: runtime_lifecycle.state is RuntimeState.LIVE,
            )
        feature_service = FeatureService(
            candle_repository,
            FeatureCalculator(max_age_seconds=app_settings.features_max_age_seconds),
            history_limit=app_settings.features_history_limit,
            source="binance" if provider is None else None,
        )
        multi_exchange: MultiExchangeMarketIntelligence | None = None
        multi_exchange_coordinator: MultiExchangeLiveCoordinator | None = None
        bybit_provider: BybitMarketDataProvider | None = None
        cross_repository = None
        if app_settings.multi_exchange_enabled and provider is None:
            cross_repository = (
                SQLAlchemyCrossExchangeSnapshotRepository(
                    create_session_factory(engine),
                    max_entries=app_settings.multi_exchange_audit_max_entries,
                )
                if engine is not None and database_available
                else None
            )
            multi_exchange = MultiExchangeMarketIntelligence(
                symbols,
                MultiExchangeConfig(
                    shadow_mode=app_settings.multi_exchange_shadow_mode,
                    max_freshness_seconds=(
                        app_settings.multi_exchange_max_freshness_seconds
                    ),
                    future_tolerance_seconds=Decimal(
                        str(app_settings.market_data_future_tolerance_seconds)
                    ),
                    minor_divergence_bps=(
                        app_settings.multi_exchange_minor_divergence_bps
                    ),
                    significant_divergence_bps=(
                        app_settings.multi_exchange_significant_divergence_bps
                    ),
                    price_sanity_ratio=app_settings.multi_exchange_price_sanity_ratio,
                    audit_max_entries=app_settings.multi_exchange_audit_max_entries,
                ),
                repository=cross_repository,
            )
            binance_shadow_provider = BinanceVenueMarketDataProvider(
                app_settings.market_data_ws_url,
                app_settings.market_data_rest_url,
                reconnect_initial_seconds=(
                    app_settings.market_data_reconnect_initial_seconds
                ),
                reconnect_max_seconds=app_settings.market_data_reconnect_max_seconds,
            )
            bybit_provider = BybitMarketDataProvider(
                app_settings.bybit_market_data_ws_url,
                app_settings.bybit_market_data_rest_url,
                reconnect_initial_seconds=app_settings.bybit_reconnect_initial_seconds,
                reconnect_max_seconds=app_settings.bybit_reconnect_max_seconds,
                max_retries=app_settings.bybit_rest_max_retries,
                retry_initial_seconds=app_settings.bybit_rest_retry_initial_seconds,
                orderbook_depth=app_settings.multi_exchange_orderbook_depth,
            )
            multi_exchange_coordinator = MultiExchangeLiveCoordinator(
                observer,
                binance_shadow_provider,
                bybit_provider,
                multi_exchange,
                symbols,
                orderbook_depth=app_settings.multi_exchange_orderbook_depth,
                binance_orderbook_interval_seconds=(
                    app_settings.multi_exchange_binance_orderbook_interval_seconds
                ),
                snapshot_interval_seconds=(
                    app_settings.multi_exchange_snapshot_interval_seconds
                ),
            )
        regime_service: RegimeService | None = None
        selected_regime_repository: RegimeShockRepository | None = None
        if app_settings.regime_enabled:
            selected_regime_repository = regime_repository
            if selected_regime_repository is None and engine is not None and database_available:
                selected_regime_repository = SQLAlchemyRegimeShockRepository(
                    create_session_factory(engine)
                )
            elif selected_regime_repository is None and not app_settings.database_required:
                selected_regime_repository = InMemoryRegimeShockRepository()
            if selected_regime_repository is not None:
                regime_service = RegimeService(
                    candle_repository,
                    symbols,
                    repository=selected_regime_repository,
                    multi_exchange=multi_exchange,
                    config=RegimeConfig(
                        shadow_mode=app_settings.systemic_shock_shadow_mode,
                        enforcement_enabled=(
                            app_settings.systemic_shock_enforcement_enabled
                        ),
                        correlation_window=app_settings.regime_correlation_window,
                        volatility_window=app_settings.regime_volatility_window,
                        volatility_baseline_window=(
                            app_settings.regime_volatility_baseline_window
                        ),
                        minimum_symbols=app_settings.regime_minimum_symbols,
                        high_volatility_score=(
                            app_settings.regime_high_volatility_score
                        ),
                        trend_threshold=app_settings.regime_trend_threshold,
                        sideways_threshold=app_settings.regime_sideways_threshold,
                        caution_threshold=(
                            app_settings.systemic_shock_caution_threshold
                        ),
                        defensive_threshold=(
                            app_settings.systemic_shock_defensive_threshold
                        ),
                        halt_threshold=app_settings.systemic_shock_halt_threshold,
                        recovery_margin=(
                            app_settings.systemic_shock_recovery_margin
                        ),
                        confirmation_steps=(
                            app_settings.systemic_shock_confirmation_steps
                        ),
                        minimum_dwell_steps=(
                            app_settings.systemic_shock_minimum_dwell_steps
                        ),
                    ),
                    source="binance" if provider is None else None,
                )
        scanner_service = ScannerService(
            OpportunityScorer(
                ScannerThresholds(
                    quiet_max=app_settings.scanner_quiet_max_score,
                    normal_max=app_settings.scanner_normal_max_score,
                    interesting_max=app_settings.scanner_interesting_max_score,
                )
            )
        )
        selected_paper_repository = paper_repository
        if selected_paper_repository is None and engine is not None and database_available:
            selected_paper_repository = SQLAlchemyPaperRepository(
                create_session_factory(engine)
            )
        elif selected_paper_repository is None and not app_settings.database_required:
            selected_paper_repository = InMemoryPaperRepository()
        paper_exchange: PaperExchange | None = None
        risk_service: RiskService | None = None
        risk_controlled_paper: RiskControlledPaperService | None = None
        selected_risk_repository: RiskRepository | None = None
        if selected_paper_repository is not None:
            selected_price_provider = paper_price_provider or MonsterMarketPriceProvider(
                candle_repository,
                feature_service,
                observer,
                lambda: bool(application.state.database_available),
                symbols,
            )
            paper_exchange = PaperExchange(
                selected_paper_repository,
                selected_price_provider,
                ExecutionCostModel(
                    fee_bps=app_settings.paper_fee_bps,
                    spread_bps=app_settings.paper_spread_bps,
                    slippage_bps=app_settings.paper_slippage_bps,
                    adverse_buffer_bps=app_settings.paper_adverse_buffer_bps,
                ),
                FixedRubUsdtConverter(app_settings.paper_rub_per_usdt),
                starting_balance=app_settings.paper_starting_balance_rub,
                max_price_age_seconds=app_settings.paper_max_price_age_seconds,
                execution_data_provider=(
                    paper_execution_provider
                    or (
                        BinanceOrderBookProvider(
                        app_settings.market_data_rest_url,
                        depth_limit=app_settings.paper_order_book_depth_limit,
                        )
                        if paper_price_provider is None
                        else None
                    )
                ),
                max_order_book_age_seconds=app_settings.paper_order_book_max_age_seconds,
                fallback_enabled=app_settings.paper_execution_fallback_enabled,
            )
            await paper_exchange.initialize()
            selected_risk_repository = risk_repository
            if selected_risk_repository is None and engine is not None and database_available:
                selected_risk_repository = SQLAlchemyRiskRepository(
                    create_session_factory(engine)
                )
            elif selected_risk_repository is None and not app_settings.database_required:
                selected_risk_repository = InMemoryRiskRepository()
            if selected_risk_repository is not None:
                risk_policy = RiskPolicy(
                    RiskPolicyConfig(
                        version=app_settings.risk_policy_version,
                        max_risk_per_thesis_pct=app_settings.risk_max_risk_per_thesis_pct,
                        max_notional_per_position_pct=app_settings.risk_max_notional_per_position_pct,
                        max_symbol_exposure_pct=app_settings.risk_max_symbol_exposure_pct,
                        max_total_exposure_pct=app_settings.risk_max_total_exposure_pct,
                        max_correlated_cluster_exposure_pct=(
                            app_settings.risk_max_correlated_cluster_exposure_pct
                        ),
                        max_daily_loss_pct=app_settings.risk_max_daily_loss_pct,
                        reduced_drawdown_pct=app_settings.risk_reduced_drawdown_pct,
                        max_drawdown_pct=app_settings.risk_max_drawdown_pct,
                        reduced_size_multiplier=app_settings.risk_reduced_size_multiplier,
                        max_open_positions=app_settings.risk_max_open_positions,
                        minimum_cash_reserve_pct=app_settings.risk_minimum_cash_reserve_pct,
                        estimated_execution_cost_bps=(
                            app_settings.risk_estimated_execution_cost_bps
                        ),
                        account_snapshot_max_age_seconds=(
                            app_settings.risk_account_snapshot_max_age_seconds
                        ),
                    )
                )
                risk_service = RiskService(
                    PaperRiskPortfolioProvider(paper_exchange, selected_paper_repository),
                    selected_risk_repository,
                    risk_policy,
                )
                await risk_service.initialize()
                risk_controlled_paper = RiskControlledPaperService(
                    risk_service,
                    paper_exchange,
                    selected_paper_repository,
                )

        forward_service = ForwardValidationService(
            selected_forward_repository,
            autopsy_repository=autopsy_store,
            integrity_service=forward_integrity_service,
        )
        selected_decision_repository = decision_repository or (
            SQLAlchemyDecisionRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryDecisionRepository()
        )
        selected_agent_repository = agent_repository or (
            SQLAlchemyAgentResearchRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryAgentResearchRepository()
        )
        selected_universe_repository = universe_repository or (
            SQLAlchemyUniverseRepository(create_session_factory(engine))
            if engine is not None and database_available
            else InMemoryUniverseRepository()
        )
        universe_service = UniverseService(selected_universe_repository)
        forward_coordinator: ForwardCollectionCoordinator | None = None
        if (
            app_settings.forward_validation_enabled
            and selected_paper_repository is not None
            and selected_risk_repository is not None
        ):
            snapshot_factory = ForwardEntrySnapshotFactory(
                selected_decision_repository,
                selected_risk_repository,
                component_fingerprints=frozen_component_fingerprints(app_settings),
                runtime=runtime_lifecycle,
                regime=selected_regime_repository,
                cross_repository=cross_repository,
                intelligence=external_intelligence,
            )
            autopsy_runner = None
            if engine is not None and database_available and autopsy_service is not None:
                autopsy_loader = SavedTradeAutopsyLoader(
                    create_session_factory(engine),
                    account_id=app_settings.forward_account_id,
                    intelligence=external_intelligence,
                )

                async def autopsy_runner(enrollment, position, analysis_started_at):
                    value = await autopsy_loader.load(
                        position,
                        mode=AnalysisMode.LIVE_KNOWLEDGE,
                        analysis_started_at=analysis_started_at,
                    )
                    autopsy, experience, _, _ = await autopsy_service.analyze(value)
                    return autopsy.autopsy_id, experience.experience_id

            forward_coordinator = ForwardCollectionCoordinator(
                forward_service,
                selected_paper_repository,
                snapshot_factory,
                current_config_fingerprint=lambda: frozen_component_fingerprints(app_settings)["all"],
                environment=app_settings.environment,
                poll_interval_seconds=app_settings.forward_poll_interval_seconds,
                scan_limit=app_settings.forward_scan_limit,
                autopsy_runner=autopsy_runner,
            )

        decision_coordinator: LiveDecisionCoordinator | None = None
        if (
            selected_paper_repository is not None
            and selected_risk_repository is not None
            and paper_exchange is not None
            and risk_service is not None
            and risk_controlled_paper is not None
        ):
            decision_execution = DecisionExecutionService(
                decision_policy_from_settings(app_settings),
                selected_decision_repository,
                risk_service,
                risk_controlled_paper,
                paper_exchange,
                account_id=app_settings.forward_account_id,
                requested_open_notional_rub=(
                    app_settings.decision_requested_open_notional_rub
                ),
                rub_per_usdt=app_settings.paper_rub_per_usdt,
            )
            decision_coordinator = LiveDecisionCoordinator(
                observer,
                feature_service,
                scanner_service,
                decision_execution,
                selected_decision_repository,
                selected_paper_repository,
                runtime_lifecycle,
                symbols,
                database_ready=lambda: bool(application.state.database_available),
                database_required=app_settings.database_required,
                rub_per_usdt=app_settings.paper_rub_per_usdt,
            )

        await runtime_lifecycle.transition(RuntimeState.RECONCILING)
        if not runtime_lifecycle.compatibility_ok:
            runtime_lifecycle.warnings.extend(runtime_lifecycle.compatibility_reasons)
            await runtime_lifecycle.set_reconciliation(ReconciliationStatus.AMBIGUOUS)
            await runtime_lifecycle.transition(
                RuntimeState.RECOVERY_REQUIRED,
                compatibility_reasons=runtime_lifecycle.compatibility_reasons,
            )
        elif selected_paper_repository is not None and selected_risk_repository is not None:
            reconciliation = await ReconciliationEngine(runtime_repository).reconcile(
                selected_paper_repository,
                selected_risk_repository,
                session_id=runtime_lifecycle.session_id,
            )
            runtime_lifecycle.metrics["reconciliation_duration_seconds"] = (
                reconciliation.completed_at - reconciliation.started_at
            ).total_seconds()
            await runtime_lifecycle.set_reconciliation(reconciliation.status)
            if reconciliation.status in {
                ReconciliationStatus.AMBIGUOUS,
                ReconciliationStatus.CORRUPTED,
            }:
                await runtime_lifecycle.transition(
                    RuntimeState.RECOVERY_REQUIRED,
                    reconciliation={
                        "conflicts": reconciliation.conflicts,
                        "invariant_failures": reconciliation.invariant_failures,
                    },
                )
        else:
            await runtime_lifecycle.set_reconciliation(ReconciliationStatus.NOT_REQUIRED)

        if runtime_lifecycle.state is RuntimeState.RECONCILING:
            await runtime_lifecycle.transition(RuntimeState.BACKFILLING)
            # Only real local PostgreSQL + built-in public providers use startup
            # backfill. Injected test providers keep their existing deterministic contract.
            if (
                app_settings.runtime_recovery_enabled
                and app_settings.market_data_enabled
                and provider is None
                and engine is not None
                and database_available
            ):
                async def fetch_bybit(**kwargs):
                    assert bybit_provider is not None
                    values = await bybit_provider.historical_klines(**kwargs)
                    return [
                        item.to_legacy().model_copy(update={"source": "bybit_rest_history"})
                        for item in values
                    ]

                sources = [
                    BackfillSource(
                        venue="BINANCE", source="binance",
                        fetch=market_provider.fetch_candles, critical=True,
                    )
                ]
                if bybit_provider is not None:
                    sources.append(
                        BackfillSource(
                            venue="BYBIT", source="bybit_rest_history",
                            fetch=fetch_bybit, critical=False,
                        )
                    )
                plan = await StartupPlanner(
                    candle_repository,
                    initial_lookback=app_settings.runtime_initial_lookback_candles,
                ).build(
                    sources=sources,
                    symbols=symbols,
                    timeframe=Timeframe.ONE_MINUTE,
                    now=datetime.now(UTC),
                    financial_reconciliation=runtime_lifecycle.reconciliation_status.value,
                    minimum_free_reserve_bytes=app_settings.runtime_minimum_free_disk_mb * 1024**2,
                    minimum_free_memory_bytes=app_settings.runtime_minimum_free_memory_mb * 1024**2,
                )
                runtime_lifecycle.market_gap_summary = {
                    "missing_candles": sum(item.missing_candles for item in plan.gaps),
                    "estimated_requests": plan.estimated_requests,
                    "estimated_storage_bytes": plan.estimated_storage_bytes,
                    "historical_orderbook": plan.historical_orderbook.value,
                    "historical_raw_trades": plan.historical_raw_trades.value,
                    "available_memory_bytes": plan.available_memory_bytes,
                    "available_disk_bytes": plan.available_disk_bytes,
                }
                if plan.preflight != "SAFE":
                    await runtime_lifecycle.transition(
                        RuntimeState.RECOVERY_BLOCKED_RESOURCE,
                        market_gap_summary=runtime_lifecycle.market_gap_summary,
                    )
                else:
                    try:
                        summary = await MarketBackfillService(
                            candle_repository,
                            runtime_repository,
                            max_workers=app_settings.runtime_backfill_max_workers,
                            max_retries=app_settings.runtime_backfill_max_retries,
                            retry_initial_seconds=app_settings.runtime_backfill_retry_initial_seconds,
                        ).execute(plan, sources, now=datetime.now(UTC))
                        runtime_lifecycle.backfill_progress = summary.model_dump(mode="json")
                        runtime_lifecycle.metrics.update({
                            "backfill_duration_seconds": summary.duration_seconds,
                            "candles_recovered": summary.candles_recovered,
                            "gaps_remaining": summary.gaps_remaining,
                            "api_requests": summary.api_requests,
                            "retries": summary.retries,
                            "rate_limit_events": summary.rate_limit_events,
                            "database_writes": summary.database_writes,
                            "peak_rss_bytes": summary.peak_rss_bytes,
                            "disk_delta_bytes": summary.disk_delta_bytes,
                        })
                        critical_incomplete = False
                        target = plan.created_at.replace(second=0, microsecond=0)
                        for planned_gap in plan.gaps:
                            if not planned_gap.critical:
                                continue
                            last = await candle_repository.get_last_closed(
                                Symbol(planned_gap.symbol),
                                Timeframe(planned_gap.timeframe),
                                source=planned_gap.source,
                            )
                            if last is None or last.open_time < target - Timeframe.ONE_MINUTE.duration:
                                critical_incomplete = True
                        if summary.conflicts or critical_incomplete:
                            await runtime_lifecycle.set_reconciliation(ReconciliationStatus.AMBIGUOUS)
                            await runtime_lifecycle.transition(
                                RuntimeState.RECOVERY_REQUIRED,
                                backfill_summary=runtime_lifecycle.backfill_progress,
                            )
                    except Exception as exc:
                        logger.exception("Startup market backfill failed")
                        runtime_lifecycle.warnings.append(f"startup_backfill_failed:{type(exc).__name__}")
                        await runtime_lifecycle.transition(
                            RuntimeState.DEGRADED,
                            backfill_summary={"status": "FAILED", "error": type(exc).__name__},
                        )
            if runtime_lifecycle.state is RuntimeState.BACKFILLING:
                await runtime_lifecycle.transition(RuntimeState.CATCHING_UP)
                critical_gaps = [
                    item for item in (plan.gaps if "plan" in locals() else ())
                    if item.critical and item.missing_candles > 0
                ]
                if critical_gaps:
                    try:
                        async def historical_cross(as_of: datetime):
                            values: dict[ExchangeVenue, dict[Symbol, tuple[Any, ...]]] = {}
                            for venue, candle_source in (
                                (ExchangeVenue.BINANCE, "binance"),
                                (ExchangeVenue.BYBIT, "bybit_rest_history"),
                            ):
                                rows = await candle_repository.get_multi_range(
                                    symbols,
                                    Timeframe.ONE_MINUTE,
                                    start_time=as_of - Timeframe.ONE_MINUTE.duration * 2,
                                    end_time=as_of,
                                    source=candle_source,
                                )
                                values[venue] = {
                                    symbol: tuple(item for item in rows if item.symbol is symbol)
                                    for symbol in symbols
                                }
                            observer_at_t = HistoricalCrossExchangeObserver(
                                values,
                                config=(multi_exchange.config if multi_exchange else None),
                            )
                            return {
                                symbol: await observer_at_t.snapshot(symbol, as_of=as_of)
                                for symbol in symbols
                            }

                        catchup = await RuntimeCatchUpEngine(
                            candle_repository,
                            symbols,
                            regime_repository=selected_regime_repository,
                            regime_config=(regime_service.config if regime_service else None),
                            source="binance",
                            cross_provider=historical_cross,
                        ).run(
                            start_time=min(item.start_time for item in critical_gaps),
                            end_time=max(item.end_time for item in critical_gaps),
                        )
                        runtime_lifecycle.catchup_status = str(catchup["status"])
                        await runtime_repository.update_session(
                            runtime_lifecycle.session_id,
                            {"catchup_status": runtime_lifecycle.catchup_status},
                        )
                    except Exception as exc:
                        logger.exception("Deterministic market catch-up failed")
                        runtime_lifecycle.catchup_status = "FAILED"
                        await runtime_lifecycle.transition(
                            RuntimeState.RECOVERY_REQUIRED,
                            catchup_status="FAILED",
                            catchup_error=type(exc).__name__,
                        )
                else:
                    runtime_lifecycle.catchup_status = "NOT_REQUIRED"
                    await runtime_repository.update_session(
                        runtime_lifecycle.session_id,
                        {"catchup_status": runtime_lifecycle.catchup_status},
                    )
                if not app_settings.market_data_enabled:
                    await runtime_lifecycle.transition(RuntimeState.LIVE)
        application.state.database_engine = engine
        application.state.database_available = database_available
        application.state.candle_repository = candle_repository
        application.state.market_observer = observer
        application.state.feature_service = feature_service
        application.state.scanner_service = scanner_service
        application.state.paper_exchange = paper_exchange
        application.state.risk_service = risk_service
        application.state.risk_controlled_paper = risk_controlled_paper
        application.state.multi_exchange = multi_exchange
        application.state.multi_exchange_coordinator = multi_exchange_coordinator
        application.state.regime_service = regime_service
        application.state.runtime_lifecycle = runtime_lifecycle
        application.state.runtime_repository = runtime_repository
        application.state.external_intelligence = external_intelligence
        application.state.intelligence_coordinator = intelligence_coordinator
        application.state.autopsy_service = autopsy_service
        application.state.forward_service = forward_service
        application.state.forward_integrity_service = forward_integrity_service
        application.state.forward_coordinator = forward_coordinator
        application.state.funnel_service = funnel_service
        application.state.coverage_service = coverage_service
        application.state.decision_coordinator = decision_coordinator
        application.state.decision_repository = selected_decision_repository
        application.state.agent_repository = selected_agent_repository
        application.state.universe_service = universe_service
        application.state.research_evidence_repository = selected_research_repository
        application.state.research_coverage_service = research_coverage_service
        application.state.research_evidence_collector = research_collector
        application.state.research_intelligence_repository = selected_intelligence_repository
        application.state.onchain_intelligence_service = onchain_intelligence_service
        application.state.market_task = None
        application.state.multi_exchange_task = None
        financial_runtime_available = _financial_background_allowed(
            runtime_lifecycle.state
        )
        if app_settings.market_data_enabled and financial_runtime_available:
            if decision_coordinator is not None:
                decision_task = asyncio.create_task(
                    decision_coordinator.run(), name="live-decision-coordinator"
                )
                await decision_coordinator.wait_started()
        # Public observation must start independently of financial reconciliation.
        # Otherwise RECOVERY_REQUIRED prevents the very WS/candle flow needed to
        # diagnose and recover market readiness. Financial components remain gated.
        if _public_market_tasks_allowed(
            enabled=app_settings.market_data_enabled,
            runtime_state=runtime_lifecycle.state,
        ):
            observer.mark_runtime_task_created()
            market_task = asyncio.create_task(
                observer.run(
                    recover_startup=not (
                        app_settings.runtime_recovery_enabled
                        and provider is None
                        and engine is not None
                        and database_available
                    )
                ),
                name="market-observer",
            )
            application.state.market_task = market_task

            def surface_market_task(task: asyncio.Task[None]) -> None:
                if task.cancelled():
                    return
                exc = task.exception()
                observer.mark_runtime_task_finished(exc)
                if exc is not None:
                    logger.error(
                        "Market observer background task failed",
                        extra={
                            "task_name": task.get_name(),
                            "exception_type": type(exc).__name__,
                        },
                        exc_info=(type(exc), exc, exc.__traceback__),
                    )

            market_task.add_done_callback(surface_market_task)
            if multi_exchange_coordinator is not None:
                multi_exchange_task = asyncio.create_task(
                    multi_exchange_coordinator.run(), name="multi-exchange-shadow"
                )
                application.state.multi_exchange_task = multi_exchange_task
        if app_settings.market_data_enabled and financial_runtime_available:
            if research_collector is not None:
                research_evidence_task = asyncio.create_task(
                    research_collector.run(), name="continuous-research-evidence"
                )
            if regime_service is not None:
                regime_task = asyncio.create_task(
                    regime_service.run(
                        interval_seconds=app_settings.regime_update_interval_seconds
                    ),
                    name="regime-shock-shadow",
                )
            async def monitor_runtime() -> None:
                while True:
                    await asyncio.sleep(1)
                    if runtime_lifecycle.state in {
                        RuntimeState.CATCHING_UP, RuntimeState.DEGRADED, RuntimeState.LIVE
                    }:
                        critical_ready = observer.connected and not observer.candle_service.unresolved_gaps
                        target = RuntimeState.LIVE if critical_ready else RuntimeState.DEGRADED
                        if target is not runtime_lifecycle.state:
                            await runtime_lifecycle.transition(target)
                        else:
                            await runtime_lifecycle.heartbeat()

            runtime_monitor_task = asyncio.create_task(
                monitor_runtime(), name="runtime-lifecycle-monitor"
            )
        if (
            intelligence_coordinator is not None
            and app_settings.intelligence_polling_enabled
            and runtime_lifecycle.state not in {
                RuntimeState.RECOVERY_REQUIRED, RuntimeState.RECOVERY_BLOCKED_RESOURCE
            }
        ):
            intelligence_task = asyncio.create_task(
                intelligence_coordinator.run(), name="external-source-intelligence"
            )
        forward_integrity_ready = False
        if forward_coordinator is not None and engine is not None and database_available:
            try:
                collecting_experiments = [
                    item for item in await selected_forward_repository.list_experiments()
                    if item.state is ExperimentState.COLLECTING
                ]
                reports = [
                    await forward_service.report(item.experiment_id, as_of=datetime.now(UTC))
                    for item in collecting_experiments
                ]
                forward_integrity_ready = bool(reports) and all(
                    item.integrity_status == IntegrityStatus.CONSISTENT.value
                    for item in reports
                )
                if not forward_integrity_ready:
                    runtime_lifecycle.warnings.append("forward_integrity_fail_closed")
            except Exception as exc:
                logger.warning("Forward integrity gate unavailable: %s", type(exc).__name__)
                runtime_lifecycle.warnings.append(
                    f"forward_integrity_unavailable:{type(exc).__name__}"
                )
        if (
            forward_coordinator is not None
            and engine is not None
            and database_available
            and forward_integrity_ready
            and runtime_lifecycle.state not in {
                RuntimeState.RECOVERY_REQUIRED, RuntimeState.RECOVERY_BLOCKED_RESOURCE
            }
        ):
            forward_task = asyncio.create_task(
                forward_coordinator.run(), name="forward-validation-collector"
            )
        try:
            yield
        finally:
            if research_collector is not None:
                research_collector.stop()
            if research_evidence_task is not None:
                with suppress(asyncio.CancelledError):
                    await research_evidence_task
            if decision_coordinator is not None:
                decision_coordinator.stop()
            if decision_task is not None:
                with suppress(asyncio.CancelledError):
                    await decision_task
            if forward_coordinator is not None:
                collecting = [
                    item for item in await forward_service.repository.list_experiments()
                    if item.state is ExperimentState.COLLECTING
                ]
                for experiment in collecting:
                    await forward_service.record_runtime_state(
                        experiment.experiment_id,
                        live=False,
                        at=datetime.now(UTC),
                        session_id=runtime_lifecycle.session_id,
                    )
                forward_coordinator.stop()
            if forward_task is not None:
                with suppress(asyncio.CancelledError):
                    await forward_task
            if intelligence_coordinator is not None:
                intelligence_coordinator.stop()
            if intelligence_task is not None:
                with suppress(asyncio.CancelledError):
                    await intelligence_task
            if intelligence_coordinator is not None:
                await intelligence_coordinator.close()
            if runtime_monitor_task is not None:
                runtime_monitor_task.cancel()
                with suppress(asyncio.CancelledError):
                    await runtime_monitor_task
            if runtime_lifecycle.state not in {RuntimeState.STOPPING, RuntimeState.STOPPED}:
                await runtime_lifecycle.transition(RuntimeState.STOPPING)
            if regime_task is not None:
                regime_service.stop()
                await regime_task
            if multi_exchange_task is not None:
                multi_exchange_coordinator.stop()
                await multi_exchange_task
            if market_task is not None:
                market_task.cancel()
                with suppress(asyncio.CancelledError):
                    await market_task
            await runtime_lifecycle.stop_cleanly()
            if engine is not None:
                await engine.dispose()

    app = FastAPI(title=app_settings.app_name, version=APP_VERSION, lifespan=lifespan)
    app.state.settings = app_settings
    app.state.database_engine = None
    app.state.database_available = False
    app.state.candle_repository = repository
    app.state.market_observer = None
    app.state.feature_service = None
    app.state.scanner_service = None
    app.state.paper_exchange = None
    app.state.risk_service = None
    app.state.risk_controlled_paper = None
    app.state.multi_exchange = None
    app.state.multi_exchange_coordinator = None
    app.state.regime_service = None
    app.state.runtime_lifecycle = None
    app.state.runtime_repository = None
    app.state.external_intelligence = intelligence_service
    app.state.intelligence_coordinator = None
    app.state.autopsy_service = None
    app.state.forward_service = None
    app.state.forward_integrity_service = None
    app.state.forward_coordinator = None
    app.state.funnel_service = None
    app.state.coverage_service = None
    app.state.decision_coordinator = None
    app.state.decision_repository = decision_repository
    app.state.agent_repository = agent_repository
    app.state.universe_service = (
        UniverseService(universe_repository) if universe_repository is not None else None
    )
    app.state.derivatives_repository = derivatives_store
    app.state.market_context_repository = market_context_store
    app.state.research_evidence_repository = research_evidence_repository
    app.state.research_coverage_service = (
        ResearchCoverageService(research_evidence_repository, configured_symbols=len(symbols))
        if research_evidence_repository is not None else None
    )
    app.state.research_evidence_collector = None
    app.state.research_intelligence_repository = research_intelligence_repository
    app.state.onchain_intelligence_service = (
        ResearchIntelligenceService(
            research_intelligence_repository,
            configured_symbols=tuple(item.value for item in symbols),
        )
        if research_intelligence_repository is not None else None
    )
    app.state.market_task = None
    app.state.multi_exchange_task = None

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/research/universe")
    async def research_universe(
        as_of: datetime,
        venue: list[Venue] = Query(default=[Venue.BINANCE]),
        market_type: UniverseMarketType = UniverseMarketType.SPOT,
        selection: UniverseSelection = UniverseSelection.UNION,
        quote_asset: str | None = None,
        knowledge_mode: KnowledgeMode = KnowledgeMode.KNOWN_AT_TIME,
    ) -> dict[str, Any]:
        service: UniverseService | None = app.state.universe_service
        if service is None:
            raise HTTPException(status_code=503, detail="universe service not started")
        value = await service.get_universe(
            as_of=as_of, venues=tuple(venue), market_type=market_type,
            selection=selection, quote_asset=quote_asset,
            knowledge_mode=knowledge_mode,
        )
        return value.model_dump(mode="json")

    @app.get("/research/universe/current")
    async def research_universe_current(
        venue: list[Venue] = Query(default=[Venue.BINANCE]),
        quote_asset: str | None = None,
        selection: UniverseSelection = UniverseSelection.UNION,
    ) -> dict[str, Any]:
        selected = tuple(item for item in research_metadata_providers if item.venue in venue)
        snapshots = await asyncio.gather(*(item.fetch_current() for item in selected))
        transient = UniverseService(InMemoryUniverseRepository())
        for source_snapshot in snapshots:
            await transient.ingest_provider_snapshot(source_snapshot)
        as_of = max((item.observed_at for item in snapshots), default=datetime.now(UTC))
        value = await transient.get_universe(
            as_of=as_of, venues=tuple(venue), market_type=UniverseMarketType.SPOT,
            selection=selection, quote_asset=quote_asset,
            knowledge_mode=KnowledgeMode.KNOWN_AT_TIME,
        )
        result = value.model_dump(mode="json")
        result["source_snapshots"] = [
            {
                "provider": item.provider, "venue": item.venue.value,
                "coverage": item.coverage.value, "warnings": list(item.warnings),
                "request_count": item.request_count,
                "instrument_count": len(item.instruments),
            }
            for item in snapshots
        ]
        return result

    @app.get("/research/universe/audit")
    async def research_universe_audit(
        historical_as_of: datetime,
        current_as_of: datetime,
        venue: list[Venue] = Query(default=[Venue.BINANCE]),
        market_type: UniverseMarketType = UniverseMarketType.SPOT,
        knowledge_mode: KnowledgeMode = KnowledgeMode.VALIDATED_HISTORICAL,
    ) -> dict[str, Any]:
        service: UniverseService | None = app.state.universe_service
        if service is None:
            raise HTTPException(status_code=503, detail="universe service not started")
        value = await service.survivorship_audit(
            historical_as_of=historical_as_of, current_as_of=current_as_of,
            venues=tuple(venue), market_type=market_type,
            knowledge_mode=knowledge_mode,
        )
        return value.model_dump(mode="json")

    @app.get("/ready")
    async def ready() -> dict[str, Any]:
        observer: MarketObserver | None = app.state.market_observer
        feature_service: FeatureService | None = app.state.feature_service
        warnings: list[str] = []
        engine: AsyncEngine | None = app.state.database_engine
        if app_settings.database_required and engine is not None:
            try:
                await check_database(engine)
                app.state.database_available = True
            except Exception:
                app.state.database_available = False
                logger.warning("Database readiness check failed", exc_info=True)
        if observer is None:
            reasons = ["market_observer_not_started"]
            if app_settings.database_required and not app.state.database_available:
                reasons.append("database_unavailable")
        else:
            reasons = observer.readiness_reasons(
                database_required=app_settings.database_required,
                database_available=app.state.database_available,
            )
            warnings = observer.trade_freshness_warnings()
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        if runtime is None:
            reasons.append("runtime_not_started")
        elif runtime.state in {
            RuntimeState.STARTING,
            RuntimeState.RECONCILING,
            RuntimeState.BACKFILLING,
            RuntimeState.CATCHING_UP,
            RuntimeState.RECOVERY_REQUIRED,
            RuntimeState.RECOVERY_BLOCKED_RESOURCE,
            RuntimeState.STOPPING,
            RuntimeState.STOPPED,
        }:
            reasons.append(f"runtime_not_live:{runtime.state.value}")

        snapshots = []
        if feature_service is None:
            reasons.append("feature_service_unavailable")
        else:
            try:
                snapshots = list(
                    await asyncio.gather(
                        *(feature_service.latest(symbol) for symbol in symbols)
                    )
                )
            except Exception:
                logger.warning("Analytical readiness check failed", exc_info=True)
                reasons.append("analytical_data_check_failed")
            missing_candles = [
                snapshot.symbol.value
                for snapshot in snapshots
                if snapshot.source_candle_close_time is None
            ]
            stale_candles = [
                snapshot.symbol.value
                for snapshot in snapshots
                if snapshot.source_candle_close_time is not None
                and not snapshot.data_quality.is_fresh
            ]
            unavailable_features = [
                f"{snapshot.symbol.value}({snapshot.data_quality.state.value})"
                for snapshot in snapshots
                if snapshot.data_quality.state is not FeatureState.READY
                or snapshot.features is None
            ]
            if missing_candles:
                reasons.append("missing_closed_candles:" + ",".join(missing_candles))
            if stale_candles:
                reasons.append("stale_closed_candles:" + ",".join(stale_candles))
            if unavailable_features:
                reasons.append(
                    "feature_snapshots_unavailable:" + ",".join(unavailable_features)
                )

        analytical_ready = not reasons
        external_service: IntelligenceService | None = app.state.external_intelligence
        external_status = (
            (await external_service.status()).model_dump(mode="json")
            if external_service is not None
            else {
                "state": "DISABLED",
                "current": False,
                "affects_market_readiness": False,
            }
        )
        derivatives_report = app.state.derivatives_repository.read_report()
        derivatives_status = (
            derivatives_report.health.model_dump(mode="json")
            if derivatives_report is not None
            else {
                "state": "UNAVAILABLE",
                "affects_financial_readiness": False,
                "observation_count": 0,
                "venues_available": 0,
                "warnings": ["NO_SAVED_DERIVATIVES_PILOT"],
            }
        )
        context_report = app.state.market_context_repository.read_report()
        context_status = (
            context_report.snapshot.health.model_dump(mode="json")
            if context_report is not None
            else {
                "state": "UNAVAILABLE", "affects_financial_readiness": False,
                "complete_snapshots": 0, "configured_symbols": len(symbols),
                "stablecoin_sources_available": 0,
                "warnings": ["NO_SAVED_MARKET_CONTEXT_PILOT"],
            }
        )
        return {
            "status": (
                "degraded"
                if not analytical_ready
                else "ready_with_warnings" if warnings else "ready"
            ),
            "ready": analytical_ready,
            "reasons": reasons,
            "warnings": warnings,
            "database_available": app.state.database_available,
            "symbols_expected": len(symbols),
            "checks": {
                "database_healthy": (
                    not app_settings.database_required
                    or app.state.database_available
                ),
                "connection_healthy": bool(observer and observer.connected),
                "trade_stream_fresh": not warnings,
                "candles_fresh": not any(
                    reason.startswith((
                        "missing_closed_candles:",
                        "stale_closed_candles:",
                        "analytical_data_check_failed",
                    ))
                    for reason in reasons
                ),
                "critical_gaps_clear": not any(
                    reason.startswith("unresolved_gaps:") for reason in reasons
                ),
                "features_ready": not any(
                    reason.startswith((
                        "feature_service_unavailable",
                        "feature_snapshots_unavailable:",
                        "analytical_data_check_failed",
                    ))
                    for reason in reasons
                ),
            },
            "multi_exchange_shadow": _multi_exchange_status(
                app.state.multi_exchange
            ),
            "regime_shock_shadow": {
                "enabled": app.state.regime_service is not None,
                "shadow_mode": True,
                "affects_readiness": False,
            },
            "external_intelligence": external_status,
            "derivatives_shadow": derivatives_status,
            "market_context_shadow": context_status,
            "agent_sandbox": {
                "state": (
                    AgentReadiness.DISABLED.value
                    if not app_settings.agent_sandbox_enabled
                    else AgentReadiness.PROVIDER_DISABLED.value
                    if app_settings.agent_provider == "disabled"
                    else AgentReadiness.READY.value
                ),
                "affects_financial_readiness": False,
                "automatic_calls": False,
            },
            "runtime": runtime.status().model_dump(mode="json") if runtime else None,
        }

    def require_derivatives_report():
        report = app.state.derivatives_repository.read_report()
        if report is None:
            raise HTTPException(status_code=503, detail="Derivatives research artifact unavailable")
        return report

    @app.get("/operator/derivatives")
    async def operator_derivatives() -> dict[str, Any]:
        report = require_derivatives_report()
        return {
            "phase": report.phase, "mode": report.mode,
            "completed_at": report.completed_at,
            "health": report.health.model_dump(mode="json"),
            "request_count": report.request_count,
            "provider_errors": list(report.provider_errors),
            "config_fingerprint": report.config_fingerprint,
            "report_fingerprint": report.report_fingerprint,
            "snapshots": [item.model_dump(mode="json") for item in report.snapshots],
        }

    @app.get("/operator/derivatives-coverage")
    async def operator_derivatives_coverage() -> dict[str, Any]:
        report = require_derivatives_report()
        return {
            "phase": report.phase, "mode": report.mode,
            "completed_at": report.completed_at,
            "coverage": [item.model_dump(mode="json") for item in report.coverage],
            "capabilities": report.capabilities,
            "denominator_warning": (
                "Coverage applies only to the explicitly requested bounded pilot window, "
                "not complete exchange history."
            ),
        }

    @app.get("/operator/derivatives/{symbol:path}")
    async def operator_derivatives_symbol(symbol: str) -> dict[str, Any]:
        normalized = _parse_symbol(symbol)
        report = require_derivatives_report()
        value = next((item for item in report.snapshots if item.symbol is normalized), None)
        if value is None:
            raise HTTPException(status_code=404, detail="Derivatives snapshot not found")
        return value.model_dump(mode="json")

    def require_market_context_report():
        report = app.state.market_context_repository.read_report()
        if report is None:
            raise HTTPException(status_code=503, detail="Market-context research artifact unavailable")
        return report

    @app.get("/operator/market-context")
    async def operator_market_context() -> dict[str, Any]:
        return require_market_context_report().snapshot.model_dump(mode="json")

    @app.get("/operator/timeframes/{symbol:path}")
    async def operator_timeframes(symbol: str) -> dict[str, Any]:
        normalized = _parse_symbol(symbol)
        value = require_market_context_report().snapshot.multi_timeframes.get(normalized.value)
        if value is None:
            raise HTTPException(status_code=404, detail="Timeframe context not found")
        return value.model_dump(mode="json")

    @app.get("/operator/market-breadth")
    async def operator_market_breadth() -> dict[str, Any]:
        return require_market_context_report().snapshot.breadth.model_dump(mode="json")

    @app.get("/operator/stablecoins")
    async def operator_stablecoins() -> dict[str, Any]:
        return require_market_context_report().snapshot.stablecoins.model_dump(mode="json")

    @app.get("/operator/context-coverage")
    async def operator_context_coverage() -> dict[str, Any]:
        report = require_market_context_report()
        return {
            "phase": report.phase, "period_start": min((item.period_start for item in report.coverage), default=None),
            "period_end": max((item.period_end for item in report.coverage), default=None),
            "configured_symbols": len(report.snapshot.multi_timeframes),
            "coverage": [item.model_dump(mode="json") for item in report.coverage],
            "denominator_warning": "Ratios cover only the bounded pilot period; breadth denominators are valid symbols at as_of.",
        }

    @app.get("/operator/research-evidence")
    async def operator_research_evidence() -> dict[str, Any]:
        collector = app.state.research_evidence_collector
        repository_value = app.state.research_evidence_repository
        if repository_value is None:
            raise HTTPException(status_code=503, detail="Research evidence storage unavailable")
        summary = await repository_value.snapshot_summary()
        status = (collector.status().model_dump(mode="json") if collector is not None else {
            "health": "STOPPED", "running": False, "activation": "CODE_READY_RESTART_REQUIRED",
            "affects_financial_readiness": False, "gpu_enabled": False,
        })
        return {"collector": status, **summary, "financially_isolated": True,
                "cadence": "1/minute/symbol after closed 1m candle"}

    @app.get("/operator/research-evidence-coverage")
    async def operator_research_evidence_coverage(
        window: str = Query(default="all")
    ) -> dict[str, Any]:
        service = app.state.research_coverage_service
        if service is None:
            raise HTTPException(status_code=503, detail="Research evidence coverage unavailable")
        try:
            return await service.snapshot(now=datetime.now(UTC), window=window)
        except InvalidCoverageWindow as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/operator/research-overlap")
    async def operator_research_overlap(
        window: str = Query(default="all")
    ) -> dict[str, Any]:
        service = app.state.research_coverage_service
        if service is None:
            raise HTTPException(status_code=503, detail="Research evidence overlap unavailable")
        try:
            value = await service.snapshot(now=datetime.now(UTC), window=window)
        except InvalidCoverageWindow as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {key: value[key] for key in (
            "window", "expected_symbol_minutes", "fully_evaluable_symbol_minutes",
            "joint_evaluable_percentage", "first_fully_evaluable_timestamp",
            "last_fully_evaluable_timestamp",
            "longest_continuous_fully_evaluable_window_minutes",
            "missing_component_breakdown", "strategy_evaluable", "strategy_readiness",
            "denominator_explanation")}

    @app.get("/operator/research-diagnostics")
    async def operator_research_diagnostics() -> dict[str, Any]:
        repository_value = app.state.research_evidence_repository
        if repository_value is None:
            raise HTTPException(status_code=503, detail="Research evidence diagnostics unavailable")
        collector = app.state.research_evidence_collector
        status = collector.status().model_dump(mode="json") if collector is not None else None
        return await ResearchDiagnosticsService(
            repository_value, configured_symbols=len(symbols)
        ).snapshot(now=datetime.now(UTC), collector=status)

    def require_onchain_intelligence() -> ResearchIntelligenceService:
        service = app.state.onchain_intelligence_service
        if service is None:
            raise HTTPException(status_code=503, detail="Phase 9.5 research storage unavailable")
        return service

    def validate_research_symbol(service: ResearchIntelligenceService, symbol: str) -> str:
        normalized = symbol.upper()
        try:
            service.asset_id(normalized)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return normalized

    @app.get("/operator/onchain-intelligence/status")
    async def operator_onchain_intelligence_status() -> dict[str, Any]:
        value = await require_onchain_intelligence().status()
        return {**value.model_dump(mode="json"), "mode": "RESEARCH_SHADOW_ONLY",
                "activation": "CODE_READY_RESTART_REQUIRED", "financially_isolated": True}

    @app.get("/operator/source-audit")
    async def operator_onchain_source_audit() -> dict[str, Any]:
        service = require_onchain_intelligence()
        rows = await service.repository.list_source_audit()
        return {"sources": [item.model_dump(mode="json") for item in rows],
                "paid_sources_activated": any(
                    item.activated and item.access_class.value == "PAID" for item in rows),
                "financially_isolated": True}

    @app.get("/operator/onchain/{symbol:path}")
    async def operator_onchain(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        return await service.onchain(validate_research_symbol(service, symbol), as_of=as_of)

    @app.get("/operator/whales/{symbol:path}")
    async def operator_whales(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        return await service.whales(validate_research_symbol(service, symbol), as_of=as_of)

    @app.get("/operator/events")
    async def operator_events(as_of: datetime | None = None) -> dict[str, Any]:
        values = await require_onchain_intelligence().events(as_of=as_of)
        return {"events": [item.model_dump(mode="json") for item in values],
                "as_of": as_of or datetime.now(UTC), "financially_isolated": True}

    @app.get("/operator/events/{symbol:path}")
    async def operator_events_symbol(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        normalized = validate_research_symbol(service, symbol)
        values = await service.events(symbol=normalized, as_of=as_of)
        return {"symbol": normalized,
                "events": [item.model_dump(mode="json") for item in values],
                "as_of": as_of or datetime.now(UTC), "financially_isolated": True}

    @app.get("/operator/influence/{symbol:path}")
    async def operator_influence(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        normalized = validate_research_symbol(service, symbol)
        values = await service.influence(normalized, as_of=as_of)
        return {"symbol": normalized,
                "entities": [item.model_dump(mode="json") for item in values],
                "as_of": as_of or datetime.now(UTC), "financially_isolated": True}

    @app.get("/operator/tokenomics/{symbol:path}")
    async def operator_tokenomics(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        normalized = validate_research_symbol(service, symbol)
        value = await service.tokenomics(normalized, as_of=as_of)
        unlocks = await service.unlocks(normalized, as_of=as_of)
        return {"symbol": normalized,
                "snapshot": value.model_dump(mode="json") if value else None,
                "unlocks": [item.model_dump(mode="json") for item in unlocks],
                "as_of": as_of or datetime.now(UTC), "financially_isolated": True}

    @app.get("/operator/whitepaper/{symbol:path}")
    async def operator_whitepaper(symbol: str, as_of: datetime | None = None) -> dict[str, Any]:
        service = require_onchain_intelligence()
        normalized = validate_research_symbol(service, symbol)
        return await service.whitepaper(normalized, as_of=as_of)

    def require_agent_repository() -> AgentResearchRepository:
        repository_value: AgentResearchRepository | None = app.state.agent_repository
        if repository_value is None:
            raise HTTPException(status_code=503, detail="Agent research repository unavailable")
        return repository_value

    @app.get("/agents/status")
    async def agent_status() -> dict[str, Any]:
        repository_value = require_agent_repository()
        runs = await repository_value.list_runs(limit=1000)
        provider_ready = app_settings.agent_provider == "deterministic"
        state = (
            AgentReadiness.DISABLED
            if not app_settings.agent_sandbox_enabled
            else AgentReadiness.PROVIDER_DISABLED
            if app_settings.agent_provider == "disabled"
            else AgentReadiness.READY if provider_ready else AgentReadiness.PROVIDER_UNAVAILABLE
        )
        return {
            "state": state.value,
            "enabled": app_settings.agent_sandbox_enabled,
            "provider": app_settings.agent_provider,
            "provider_configured": provider_ready,
            "external_calls": 0,
            "estimated_cost": "0",
            "automatic_calls": False,
            "idle_calls": 0,
            "affects_financial_readiness": False,
            "max_workers": app_settings.agent_max_workers,
            "hard_max_workers": 2,
            "run_count": len(runs),
            "gpu_enabled": False,
            "server_required": False,
        }

    @app.get("/agents/runs")
    async def agent_runs(limit: int = Query(default=100, ge=1, le=1000)) -> list[dict[str, Any]]:
        values = await require_agent_repository().list_runs(limit=limit)
        return [item.model_dump(mode="json") for item in values]

    @app.get("/agents/runs/{run_id}")
    async def agent_run(run_id: str) -> dict[str, Any]:
        repository_value = require_agent_repository()
        value = await repository_value.get_run(run_id)
        if value is None:
            raise HTTPException(status_code=404, detail="Agent research run not found")
        conclusion = await repository_value.get_conclusion(run_id)
        return {
            "run": value.model_dump(mode="json"),
            "conclusion": conclusion.model_dump(mode="json") if conclusion else None,
            "audit": [item.model_dump(mode="json") for item in await repository_value.list_audit(run_id)],
        }

    @app.get("/agents/runs/{run_id}/opinions")
    async def agent_opinions(run_id: str) -> list[dict[str, Any]]:
        repository_value = require_agent_repository()
        if await repository_value.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail="Agent research run not found")
        return [item.model_dump(mode="json") for item in await repository_value.list_opinions(run_id)]

    @app.get("/agents/runs/{run_id}/conclusion")
    async def agent_conclusion(run_id: str) -> dict[str, Any]:
        value = await require_agent_repository().get_conclusion(run_id)
        if value is None:
            raise HTTPException(status_code=404, detail="Agent research conclusion not found")
        return value.model_dump(mode="json")

    @app.get("/agents/usage")
    async def agent_usage(limit: int = Query(default=1000, ge=1, le=1000)) -> dict[str, Any]:
        runs = await require_agent_repository().list_runs(limit=limit)
        return {
            "runs": len(runs),
            "requests": sum(item.usage.requests for item in runs),
            "input_tokens": sum(item.usage.input_tokens for item in runs),
            "output_tokens": sum(item.usage.output_tokens for item in runs),
            "cached_tokens": sum(item.usage.cached_tokens for item in runs),
            "estimated_cost": None,
            "automatic_calls": False,
        }

    @app.get("/runtime/status")
    async def runtime_status() -> dict[str, Any]:
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        if runtime is None:
            raise HTTPException(status_code=503, detail="Runtime lifecycle unavailable")
        payload = runtime.status().model_dump(mode="json")
        readiness = await ready()
        checks = readiness.get("checks", {})
        decision_active = any(
            task.get_name() == "live-decision-coordinator" and not task.done()
            for task in asyncio.all_tasks()
        )
        operational = summarize_runtime_health(
            process_up=True,
            market_connected=bool(checks.get("connection_healthy")),
            market_fresh=bool(checks.get("candles_fresh")) and bool(checks.get("critical_gaps_clear")),
            analytics_fresh=bool(checks.get("features_ready")),
            decision_active=decision_active,
            financial_ready=bool(readiness.get("ready")) and runtime.allows_new_risk,
        )
        payload["operational_health"] = operational.model_dump(mode="json")
        return payload

    @app.get("/runtime/recovery")
    async def runtime_recovery() -> dict[str, Any]:
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        runtime_repository = app.state.runtime_repository
        if runtime is None or runtime_repository is None:
            raise HTTPException(status_code=503, detail="Runtime recovery unavailable")
        events = await runtime_repository.list_recovery_events(runtime.session_id)
        return {
            "session_id": runtime.session_id,
            "runtime_state": runtime.state.value,
            "reconciliation_status": runtime.reconciliation_status.value,
            "compatibility_ok": runtime.compatibility_ok,
            "compatibility_reasons": runtime.compatibility_reasons,
            "schema_compatibility": runtime.schema_compatibility,
            "events": events,
            "new_risk_allowed": runtime.allows_new_risk,
        }

    def require_forward_service() -> ForwardValidationService:
        service: ForwardValidationService | None = app.state.forward_service
        if service is None:
            raise HTTPException(status_code=503, detail="Forward validation unavailable")
        return service

    async def selected_forward_experiment(experiment_id: str | None = None):
        service = require_forward_service()
        if experiment_id is not None:
            value = await service.repository.latest_experiment(experiment_id)
            if value is None:
                raise HTTPException(status_code=404, detail="Forward experiment not found")
            return value
        values = await service.repository.list_experiments()
        if not values:
            raise HTTPException(status_code=404, detail="No forward experiment")
        return sorted(values, key=lambda item: (item.created_at, item.experiment_id))[-1]

    async def forward_report_for(experiment):
        now = datetime.now(UTC)
        candle_repository = app.state.candle_repository
        benchmarks = (
            await calendar_benchmarks(candle_repository, experiment, as_of=now)
            if candle_repository is not None else None
        )
        return await require_forward_service().report(
            experiment.experiment_id, as_of=now, benchmark_returns=benchmarks
        )

    @app.get("/forward/status")
    async def forward_status(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        return {
            "enabled": app_settings.forward_validation_enabled,
            "experiment": experiment.model_dump(mode="json"),
            "report": report.model_dump(mode="json"),
        }

    @app.get("/forward/operator-status")
    async def forward_operator_status(
        experiment_id: str | None = None,
    ) -> dict[str, Any]:
        from monster.operator import forward_operator_snapshot

        try:
            value = await forward_operator_snapshot(
                require_forward_service().repository,
                experiment_id=experiment_id,
            )
            experiment = await selected_forward_experiment(experiment_id)
            report = await forward_report_for(experiment)
            value.update(
                legacy_result_rows=value["completed_trades"],
                completed_trades=report.authoritative_n,
                authoritative_n=report.authoritative_n,
                authoritative_n_computed_from=report.authoritative_n_computed_from,
                ledger_last_sequence=report.ledger_last_sequence,
                ledger_fingerprint=report.ledger_fingerprint,
                integrity_status=report.integrity_status,
                collection_allowed=(
                    report.integrity_status == IntegrityStatus.CONSISTENT.value
                ),
            )
            return value
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/forward/experiments")
    async def forward_experiments() -> list[dict[str, Any]]:
        values = await require_forward_service().repository.list_experiments()
        return [item.model_dump(mode="json") for item in values]

    @app.get("/forward/experiments/{experiment_id}")
    async def forward_experiment(experiment_id: str) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        audit = await require_forward_service().repository.list_audit(experiment_id)
        return {
            "experiment": experiment.model_dump(mode="json"),
            "audit": [item.model_dump(mode="json") for item in audit],
        }

    @app.get("/forward/trades")
    async def forward_trades(
        experiment_id: str | None = None,
        eligible: bool | None = None,
    ) -> list[dict[str, Any]]:
        experiment = await selected_forward_experiment(experiment_id)
        service = require_forward_service()
        enrollments = await service.repository.list_enrollments(experiment.experiment_id)
        if eligible is not None:
            enrollments = [item for item in enrollments if item.eligible is eligible]
        results = {item.enrollment_id: item for item in await service.repository.list_results(experiment.experiment_id)}
        links = await service.repository.list_autopsy_links(experiment.experiment_id)
        latest_links = {}
        for item in links:
            if item.enrollment_id not in latest_links or item.attempt > latest_links[item.enrollment_id].attempt:
                latest_links[item.enrollment_id] = item
        return [
            {
                "enrollment": item.model_dump(mode="json"),
                "current_status": (
                    latest_links[item.enrollment_id].state.value
                    if item.enrollment_id in latest_links
                    else EnrollmentStatus.READY_FOR_AUTOPSY.value
                    if item.enrollment_id in results
                    else item.status.value
                ),
                "result": results[item.enrollment_id].model_dump(mode="json") if item.enrollment_id in results else None,
                "autopsy": latest_links[item.enrollment_id].model_dump(mode="json") if item.enrollment_id in latest_links else None,
            }
            for item in enrollments
        ]

    @app.get("/forward/trades/{enrollment_id}")
    async def forward_trade(enrollment_id: str) -> dict[str, Any]:
        service = require_forward_service()
        enrollment = await service.repository.get_enrollment(enrollment_id)
        if enrollment is None:
            raise HTTPException(status_code=404, detail="Forward enrollment not found")
        result = await service.repository.get_result(enrollment_id)
        links = [
            item for item in await service.repository.list_autopsy_links(enrollment.experiment_id)
            if item.enrollment_id == enrollment_id
        ]
        return {
            "enrollment": enrollment.model_dump(mode="json"),
            "current_status": (
                links[-1].state.value if links
                else EnrollmentStatus.READY_FOR_AUTOPSY.value if result
                else enrollment.status.value
            ),
            "result": result.model_dump(mode="json") if result else None,
            "autopsy_attempts": [item.model_dump(mode="json") for item in links],
        }

    @app.get("/forward/report")
    async def forward_report(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        return (await forward_report_for(experiment)).model_dump(mode="json")

    @app.get("/forward/hypotheses")
    async def forward_hypotheses(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        return {
            "registered": [item.model_dump(mode="json") for item in experiment.hypotheses],
            "outcomes": {key: value.value for key, value in report.hypothesis_outcomes.items()},
            "sample_warning": report.sample_warning,
        }

    @app.get("/forward/coverage")
    async def forward_coverage(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        return {
            "coverage_cohort_id": experiment.coverage_cohort_id,
            "counts": report.external_coverage_counts,
            "limitations": report.coverage_limitations,
        }

    @app.get("/forward/dataset")
    async def forward_dataset(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        value = await require_forward_service().dataset(
            experiment.experiment_id, generated_at=datetime.now(UTC)
        )
        return value.model_dump(mode="json")

    @app.get("/operator/integrity")
    async def operator_integrity(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        service: ForwardIntegrityService | None = app.state.forward_integrity_service
        if service is None:
            raise HTTPException(status_code=503, detail="Forward integrity service unavailable")
        try:
            value = await service.snapshot(
                experiment.experiment_id, now=datetime.now(UTC), record_checkpoint=False
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Forward integrity storage unavailable; migration may be required: {type(exc).__name__}",
            ) from exc
        payload = value.model_dump(mode="json")
        payload.update(
            report_integrity_status=report.integrity_status,
            result_rows=report.result_rows,
            result_ledger_match=(
                report.integrity_status == IntegrityStatus.CONSISTENT.value
            ),
            collection_allowed=(
                report.integrity_status == IntegrityStatus.CONSISTENT.value
                and experiment.state is ExperimentState.COLLECTING
            ),
        )
        return payload

    async def current_pump_detection(*, as_of: datetime | None = None):
        point = (as_of or datetime.now(UTC)).astimezone(UTC)
        store: CandleRepository | None = app.state.candle_repository
        if store is None:
            raise HTTPException(status_code=503, detail="Candle repository unavailable")
        histories = await load_current_pump_histories(
            store, symbols, as_of=point
        )
        return PumpDetector(symbols).detect_historical(histories, as_of=point)

    @app.get("/operator/pump")
    async def operator_pump() -> dict[str, Any]:
        value = await current_pump_detection()
        return {
            **value.model_dump(mode="json"),
            "mode": "RESEARCH_SHADOW_ONLY",
            "opens_trades": False,
            "denominator_warning": (
                f"Breadth denominator is the {len(symbols)} configured symbols, "
                "not the whole crypto market."
            ),
        }

    @app.get("/operator/pump-history")
    async def operator_pump_history(
        hours: int = Query(default=6, ge=1, le=24),
    ) -> dict[str, Any]:
        end = datetime.now(UTC).replace(second=0, microsecond=0)
        start = end - Timeframe.ONE_MINUTE.duration * (hours * 60)
        store: CandleRepository | None = app.state.candle_repository
        if store is None:
            raise HTTPException(status_code=503, detail="Candle repository unavailable")
        histories = {
            symbol: tuple(await store.get_range(
                symbol, Timeframe.ONE_MINUTE,
                start_time=start - Timeframe.ONE_MINUTE.duration * 61,
                end_time=end + Timeframe.ONE_MINUTE.duration,
                source="binance",
            ))
            for symbol in symbols
        }
        detector = PumpDetector(symbols)
        events = []
        previous = None
        cursor = start
        while cursor <= end:
            value = detector.detect_historical(histories, as_of=cursor)
            state_key = (value.state.value, value.direction.value)
            if value.event is not None and state_key != previous:
                events.append(value.event.model_dump(mode="json"))
            previous = state_key
            cursor += Timeframe.ONE_MINUTE.duration
        return {
            "window_start": start, "window_end": end, "events": events,
            "point_in_time": True, "post_event_labels_used_as_input": False,
            "mode": "RESEARCH_SHADOW_ONLY",
        }

    @app.get("/operator/missed")
    async def operator_missed() -> dict[str, Any]:
        return {
            "classifications": [],
            "state": "NO_PERSISTED_SHADOW_OBSERVATIONS",
            "increments_forward_n": False,
            "reason": "Phase 9.5.1 storage exists after migration; collection remains fail-closed.",
        }

    @app.get("/operator/decision-quality")
    async def operator_decision_quality(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        return {
            "experiment_id": experiment.experiment_id,
            "legacy_process_quality_counts": report.process_quality_counts,
            "legacy_process_outcome_matrix": report.process_outcome_matrix,
            "new_classifier": "entry-process-quality-v1.0.0",
            "new_assessments": [],
            "state": "ENTRY_SNAPSHOT_RECLASSIFICATION_REQUIRED",
            "diagnostic_only": True,
            "old_unknown_root_cause": (
                "Legacy autopsy returned UNKNOWN whenever unresolved_market_gaps existed "
                "anywhere in the full entry-to-post-exit window; that mixed outcome-window "
                "availability with entry-time process quality."
            ),
        }

    @app.get("/operator/forward-quality")
    async def operator_forward_quality(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        return {
            "experiment_id": experiment.experiment_id,
            "sample_warning": report.sample_warning,
            "quality_counts": report.process_quality_counts,
            "outcome_counts": report.outcome_counts,
            "process_outcome_matrix": report.process_outcome_matrix,
            "integrity_status": report.integrity_status,
            "authoritative_n": report.authoritative_n,
            "diagnostic_only": True,
        }

    @app.get("/operator/coverage-explain")
    async def operator_coverage_explain(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        service: ForwardCoverageService | None = app.state.coverage_service
        if service is None:
            raise HTTPException(status_code=503, detail="Coverage service unavailable")
        coverage = await service.snapshot(
            now=datetime.now(UTC), window="all", experiment_id=experiment.experiment_id
        )
        live_value = int(coverage.live_seconds.value or 0)
        formulas = (
            experiment_calendar_coverage(
                live_seconds=report.runtime_live_seconds,
                wall_seconds=report.runtime_wall_seconds,
                window="experiment seal to report as_of",
            ),
            recorded_runtime_coverage(
                live_seconds=live_value, calendar_seconds=coverage.calendar_seconds,
                window=f"{coverage.window_start.isoformat()}..{coverage.window_end.isoformat()}",
            ),
            decision_symbol_minute_coverage(
                observed=coverage.decision.observed_evaluations,
                expected=coverage.decision.expected_evaluations,
                window=f"{coverage.window_start.isoformat()}..{coverage.window_end.isoformat()}",
            ),
        )
        return {"metrics": [item.model_dump(mode="json") for item in formulas]}

    @app.get("/operator/daily-report")
    async def operator_daily_report(experiment_id: str | None = None) -> dict[str, Any]:
        experiment = await selected_forward_experiment(experiment_id)
        report = await forward_report_for(experiment)
        pump = await current_pump_detection()
        now = datetime.now(UTC)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        integrity_service: ForwardIntegrityService | None = app.state.forward_integrity_service
        checkpoints = (
            await integrity_service.repository.list_checkpoints(experiment.experiment_id)
            if integrity_service is not None else []
        )
        before_day = [item for item in checkpoints if item.recorded_at <= day_start]
        n_start = before_day[-1].authoritative_n if before_day else None
        coverage_service: ForwardCoverageService | None = app.state.coverage_service
        coverage_metrics = []
        if coverage_service is not None:
            coverage = await coverage_service.snapshot(
                now=now, window="24h", experiment_id=experiment.experiment_id
            )
            coverage_metrics = [
                recorded_runtime_coverage(
                    live_seconds=int(coverage.live_seconds.value or 0),
                    calendar_seconds=coverage.calendar_seconds, window="24h",
                ).model_dump(mode="json"),
                decision_symbol_minute_coverage(
                    observed=coverage.decision.observed_evaluations,
                    expected=coverage.decision.expected_evaluations, window="24h",
                ).model_dump(mode="json"),
            ]
        runtime = app.state.runtime_lifecycle
        runtime_status = runtime.status().model_dump(mode="json") if runtime is not None else {}
        observer = app.state.market_observer
        return {
            "generated_at": now,
            "sample_status": (
                "PRELIMINARY SAMPLE - DO NOT EVALUATE STRATEGY PERFORMANCE"
                if (report.authoritative_n if report.authoritative_n is not None else report.completed_trades) < 100
                else "MILESTONE_SAMPLE"
            ),
            "forward": {
                "n_start": n_start,
                "n_end": report.authoritative_n,
                "delta_n": (
                    report.authoritative_n - n_start
                    if report.authoritative_n is not None and n_start is not None else None
                ),
                "legacy_result_rows": report.result_rows,
                "open": report.open_trades, "wins": report.wins,
                "losses": report.losses, "flats": report.flats,
                "net_pnl_rub": report.net_pnl_rub, "gross_pnl_rub": report.gross_pnl_rub,
                "fees_rub": report.fees_rub,
                "net_expectancy_after_fees_rub": report.net_expectancy_after_fees_rub,
                "gross_expectancy_rub": report.gross_expectancy_rub,
                "profit_factor": report.profit_factor,
                "return_fraction": report.return_fraction,
                "return_percent": report.return_percent,
                "max_drawdown_fraction": report.max_drawdown_fraction,
                "max_drawdown_percent": report.max_drawdown_percent,
                "exposure_seconds": report.exposure_seconds,
            },
            "quality": {
                "counts": report.process_quality_counts,
                "matrix": report.process_outcome_matrix,
                "classifier": "entry-process-quality-v1.0.0",
            },
            "market": pump.model_dump(mode="json"),
            "runtime": {
                "runtime_state": runtime_status.get("runtime_state"),
                "process_started_at": runtime_status.get("started_at"),
                "process_uptime_seconds": (
                    max(0, int((now - runtime.started_at).total_seconds()))
                    if runtime is not None and runtime.started_at is not None else None
                ),
                "market_connected": observer.connected if observer is not None else False,
                "market_events": observer.market_events if observer is not None else 0,
                "errors": observer.error_count if observer is not None else 0,
                "disconnects": observer.reconnect_count if observer is not None else 0,
                "market_live_seconds": "SEE_COVERAGE_METRICS",
                "market_blind_seconds": "NOT_RECONSTRUCTABLE_WITHOUT_MARKET_HEALTH_INTERVAL_LEDGER",
                "decision_active_seconds": "CONSERVATIVE_COMPLETE_CYCLES_IN_COVERAGE",
            },
            "coverage": coverage_metrics,
            "integrity": {
                "status": report.integrity_status,
                "authoritative_n": report.authoritative_n,
                "ledger_last_sequence": report.ledger_last_sequence,
                "ledger_fingerprint": report.ledger_fingerprint,
            },
            "limitations": [
                "Every available coverage percentage includes its numerator and denominator.",
                "Missed-opportunity events are empty until shadow collection is explicitly activated.",
            ],
        }

    @app.get("/market/venues")
    async def market_venues() -> list[dict[str, Any]]:
        intelligence: MultiExchangeMarketIntelligence | None = app.state.multi_exchange
        if intelligence is None:
            return []
        return [
            intelligence.health(venue).model_dump(mode="json")
            for venue in ExchangeVenue
        ]

    @app.get("/market/venues/{symbol:path}")
    async def market_symbol_venues(symbol: str) -> dict[str, Any]:
        normalized_symbol = _parse_symbol(symbol)
        intelligence: MultiExchangeMarketIntelligence | None = app.state.multi_exchange
        if intelligence is None:
            raise HTTPException(status_code=503, detail="multi-exchange shadow disabled")
        snapshot = intelligence.latest_snapshots.get(normalized_symbol)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="snapshot unavailable")
        return {
            "symbol": normalized_symbol.value,
            "venues": {
                venue.value: observation.model_dump(mode="json")
                for venue, observation in snapshot.venues.items()
            },
        }

    @app.get("/market/cross-exchange")
    async def market_cross_exchange() -> list[dict[str, Any]]:
        intelligence: MultiExchangeMarketIntelligence | None = app.state.multi_exchange
        if intelligence is None:
            return []
        return [
            intelligence.latest_snapshots[symbol].model_dump(mode="json")
            for symbol in symbols
            if symbol in intelligence.latest_snapshots
        ]

    @app.get("/market/cross-exchange/{symbol:path}")
    async def market_symbol_cross_exchange(symbol: str) -> dict[str, Any]:
        normalized_symbol = _parse_symbol(symbol)
        intelligence: MultiExchangeMarketIntelligence | None = app.state.multi_exchange
        if intelligence is None:
            raise HTTPException(status_code=503, detail="multi-exchange shadow disabled")
        snapshot = intelligence.latest_snapshots.get(normalized_symbol)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="snapshot unavailable")
        return snapshot.model_dump(mode="json")

    @app.get("/market/multi-exchange/status")
    async def market_multi_exchange_status() -> dict[str, Any]:
        return _multi_exchange_status(
            app.state.multi_exchange, app.state.multi_exchange_coordinator
        )

    def require_regime_service() -> RegimeService:
        service: RegimeService | None = app.state.regime_service
        if service is None:
            raise HTTPException(status_code=503, detail="Regime shadow unavailable")
        return service

    @app.get("/market/regime")
    async def market_regime() -> dict[str, Any]:
        observation = await require_regime_service().latest(refresh=True)
        if observation is None:
            raise HTTPException(status_code=404, detail="Regime snapshot unavailable")
        return observation.regime.model_dump(mode="json")

    @app.get("/market/regime/history")
    async def market_regime_history(
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = Query(default=1000, ge=1, le=10000),
    ) -> list[dict[str, Any]]:
        values = await require_regime_service().history(
            start_time=start_time, end_time=end_time, limit=limit
        )
        return [item.regime.model_dump(mode="json") for item in values]

    @app.get("/risk/systemic-shock")
    async def systemic_shock() -> dict[str, Any]:
        observation = await require_regime_service().latest(refresh=True)
        if observation is None:
            raise HTTPException(status_code=404, detail="Shock snapshot unavailable")
        return observation.shock.model_dump(mode="json")

    @app.get("/risk/systemic-shock/history")
    async def systemic_shock_history(
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = Query(default=1000, ge=1, le=10000),
    ) -> list[dict[str, Any]]:
        values = await require_regime_service().history(
            start_time=start_time, end_time=end_time, limit=limit
        )
        return [item.shock.model_dump(mode="json") for item in values]

    @app.get("/market/latest")
    async def market_latest() -> list[dict[str, Any]]:
        observer: MarketObserver | None = app.state.market_observer
        if observer is None:
            return []
        return [
            update.model_dump(mode="json")
            for update in sorted(observer.latest.values(), key=lambda item: item.symbol.value)
        ]

    @app.get("/market/status")
    async def market_status() -> dict[str, Any]:
        observer: MarketObserver | None = app.state.market_observer
        candle_repository: CandleRepository | None = app.state.candle_repository
        feature_service: FeatureService | None = app.state.feature_service
        result: dict[str, Any] = {
            "connection_status": "connected" if observer and observer.connected else "disconnected",
            "database_available": app.state.database_available,
            "trade_diagnostics": (
                observer.trade_diagnostics.snapshot() if observer is not None else {
                    "total_trade_events": 0,
                    "unique_trade_ids": 0,
                    "duplicate_trade_ids": 0,
                }
            ),
            "websocket_runtime": (
                observer.websocket_diagnostics if observer is not None else None
            ),
            "background_task": (
                {
                    "created": app.state.market_task is not None,
                    "running": bool(
                        app.state.market_task is not None
                        and not app.state.market_task.done()
                    ),
                    "done": bool(
                        app.state.market_task is not None
                        and app.state.market_task.done()
                    ),
                    "cancelled": bool(
                        app.state.market_task is not None
                        and app.state.market_task.cancelled()
                    ),
                }
            ),
            "symbols": {},
        }
        for symbol in symbols:
            latest = observer.latest.get(symbol) if observer else None
            last_closed = (
                await candle_repository.get_last_closed(symbol, Timeframe.ONE_MINUTE)
                if candle_repository is not None
                else None
            )
            gap_reason = (
                observer.candle_service.unresolved_gaps.get(symbol) if observer else None
            )
            snapshot = (
                await feature_service.latest(symbol)
                if feature_service is not None
                else None
            )
            trade_fresh = bool(
                latest
                and not latest.is_stale(
                    max_age_seconds=app_settings.market_data_max_age_seconds
                )
            )
            candle_fresh = bool(
                snapshot
                and snapshot.source_candle_close_time is not None
                and snapshot.data_quality.is_fresh
            )
            feature_ready = bool(
                snapshot
                and snapshot.data_quality.state is FeatureState.READY
                and snapshot.features is not None
            )
            result["symbols"][symbol.value] = {
                "last_market_update": (
                    latest.model_dump(mode="json") if latest is not None else None
                ),
                "last_closed_candle": (
                    last_closed.model_dump(mode="json") if last_closed is not None else None
                ),
                "fresh": trade_fresh,
                "trade_stream_fresh": trade_fresh,
                "trade_stream_warning": (
                    None
                    if trade_fresh
                    else "missing_trade_event" if latest is None else "stale_trade_event"
                ),
                "candle_fresh": candle_fresh,
                "feature_state": (
                    snapshot.data_quality.state.value if snapshot is not None else None
                ),
                "feature_fresh": bool(
                    snapshot
                    and snapshot.data_quality.state is FeatureState.READY
                    and snapshot.features is not None
                    and snapshot.data_quality.is_fresh
                ),
                "analytical_ready": candle_fresh
                and feature_ready
                and gap_reason is None,
                "gap_status": "ok" if gap_reason is None else "degraded",
                "gap_reason": gap_reason,
                "connection_status": (
                    "connected" if observer and observer.connected else "disconnected"
                ),
            }
        return result

    @app.get("/market/features")
    async def market_features() -> list[dict[str, Any]]:
        feature_service: FeatureService | None = app.state.feature_service
        if feature_service is None:
            raise HTTPException(status_code=503, detail="Feature service unavailable")
        snapshots = await asyncio.gather(
            *(feature_service.latest(symbol) for symbol in symbols)
        )
        return [snapshot.model_dump(mode="json") for snapshot in snapshots]

    @app.get("/market/features/{symbol:path}")
    async def market_feature(symbol: str) -> dict[str, Any]:
        try:
            normalized_symbol = Symbol(symbol.upper())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Unsupported symbol") from exc
        feature_service: FeatureService | None = app.state.feature_service
        if feature_service is None:
            raise HTTPException(status_code=503, detail="Feature service unavailable")
        snapshot = await feature_service.latest(normalized_symbol)
        return snapshot.model_dump(mode="json")

    @app.get("/scanner")
    async def scanner_results(
        limit: int = Query(default=20, ge=1, le=20),
        min_score: float = Query(default=0.0, ge=0, le=100),
    ) -> list[dict[str, Any]]:
        feature_service: FeatureService | None = app.state.feature_service
        scanner_service: ScannerService | None = app.state.scanner_service
        if feature_service is None or scanner_service is None:
            raise HTTPException(status_code=503, detail="Scanner service unavailable")
        snapshots = await asyncio.gather(
            *(feature_service.latest(symbol) for symbol in symbols)
        )
        results = scanner_service.scan(
            snapshots, limit=limit, min_score=min_score
        )
        return [result.model_dump(mode="json") for result in results]

    @app.get("/scanner/{symbol:path}")
    async def scanner_result(symbol: str) -> dict[str, Any]:
        try:
            normalized_symbol = Symbol(symbol.upper())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Unsupported symbol") from exc
        if normalized_symbol not in symbols:
            raise HTTPException(status_code=404, detail="Symbol is not monitored")
        feature_service: FeatureService | None = app.state.feature_service
        scanner_service: ScannerService | None = app.state.scanner_service
        if feature_service is None or scanner_service is None:
            raise HTTPException(status_code=503, detail="Scanner service unavailable")
        snapshots = await asyncio.gather(
            *(feature_service.latest(item) for item in symbols)
        )
        results = scanner_service.scan(snapshots)
        result = next(item for item in results if item.symbol == normalized_symbol)
        return result.model_dump(mode="json")

    def require_paper_exchange() -> PaperExchange:
        exchange: PaperExchange | None = app.state.paper_exchange
        if exchange is None:
            raise HTTPException(status_code=503, detail="Persistent Paper Exchange unavailable")
        return exchange

    def paper_error(exc: PaperExchangeError) -> HTTPException:
        status_code = 404 if isinstance(exc, PositionNotFoundError) else 409
        return HTTPException(status_code=status_code, detail=str(exc))

    def require_risk_service() -> RiskService:
        service: RiskService | None = app.state.risk_service
        if service is None:
            raise HTTPException(status_code=503, detail="Risk Engine unavailable")
        return service

    @app.get("/risk/status")
    async def risk_status() -> dict[str, Any]:
        result = await require_risk_service().status()
        return result.model_dump(mode="json")

    @app.post("/risk/evaluate")
    async def risk_evaluate(request: RiskRequest) -> dict[str, Any]:
        result = await require_risk_service().evaluate(request)
        return result.model_dump(mode="json")

    @app.post("/paper/orders/risk-controlled/open")
    async def paper_risk_controlled_open(
        request: RiskControlledOpenRequest,
    ) -> dict[str, Any]:
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        if runtime is None or not runtime.allows_new_risk:
            raise HTTPException(
                status_code=503,
                detail=(
                    "New risk is blocked until durable runtime recovery reaches LIVE"
                ),
            )
        service: RiskControlledPaperService | None = app.state.risk_controlled_paper
        if service is None:
            raise HTTPException(status_code=503, detail="Risk-controlled Paper Exchange unavailable")
        try:
            result = await service.open(request)
        except RiskEngineError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    @app.get("/paper/account")
    async def paper_account() -> dict[str, Any]:
        try:
            result = await require_paper_exchange().account()
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    @app.get("/paper/positions")
    async def paper_positions() -> list[dict[str, Any]]:
        try:
            results = await require_paper_exchange().positions()
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return [item.model_dump(mode="json") for item in results]

    @app.get("/paper/positions/{position_id}")
    async def paper_position(position_id: str) -> dict[str, Any]:
        try:
            result = await require_paper_exchange().position(position_id)
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    @app.post("/paper/orders/open")
    async def paper_open(order: OpenPaperOrder) -> dict[str, Any]:
        if (
            not app_settings.paper_manual_open_enabled
            or app_settings.environment.lower() != "test"
        ):
            raise HTTPException(
                status_code=403,
                detail="Manual paper opens are disabled; Risk approval is required",
            )
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        if runtime is None or not runtime.allows_new_risk:
            raise HTTPException(status_code=503, detail="New risk is blocked by runtime recovery")
        try:
            result = await require_paper_exchange().open_long(order)
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    @app.post("/paper/orders/close")
    async def paper_close(order: ClosePaperOrder) -> dict[str, Any]:
        try:
            result = await require_paper_exchange().close(order)
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    @app.post("/paper/execution/compare")
    async def paper_execution_compare(
        request: ExecutionComparisonRequest,
    ) -> dict[str, Any]:
        try:
            result = await require_paper_exchange().compare_open(
                request.symbol, request.notional_rub
            )
        except PaperExchangeError as exc:
            raise paper_error(exc) from exc
        return result.model_dump(mode="json")

    def require_external_intelligence() -> IntelligenceService:
        service: IntelligenceService | None = app.state.external_intelligence
        if service is None:
            raise HTTPException(status_code=503, detail="External intelligence unavailable")
        return service

    def document_read_model(document) -> dict[str, Any]:
        return {
            "document_id": document.document_id,
            "source_id": document.source_id,
            "source_document_id": document.source_document_id,
            "canonical_url": document.canonical_url,
            "title": document.title,
            "author_identity": document.author_identity,
            "published_at": document.published_at,
            "updated_at": document.updated_at,
            "first_seen_at": document.first_seen_at,
            "observed_at": document.observed_at,
            "ingested_at": document.ingested_at,
            "ingestion_mode": document.ingestion_mode.value,
            "language": document.language,
            "content_hash": document.content_hash,
            "status": document.status.value,
            "excerpt": document.normalized_text[:500],
            "external_text_is_untrusted_data": True,
        }

    @app.get("/intelligence/sources")
    async def intelligence_sources() -> list[dict[str, Any]]:
        service = require_external_intelligence()
        health = {item.source_id: item for item in await service.repository.list_health()}
        document_counts = await service.repository.document_counts_by_source()
        values = []
        for source in await service.repository.list_sources():
            cursor = await service.repository.get_cursor(source.source_id)
            values.append({
                **source.model_dump(mode="json"),
                "health": health.get(source.source_id).model_dump(mode="json") if source.source_id in health else None,
                "cursor": cursor.model_dump(mode="json") if cursor else None,
                "documents_collected": document_counts.get(source.source_id, 0),
            })
        return values

    @app.get("/intelligence/sources/{source_id}")
    async def intelligence_source(source_id: str) -> dict[str, Any]:
        service = require_external_intelligence()
        source = await service.repository.get_source(source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found")
        cursor = await service.repository.get_cursor(source_id)
        health = next((item for item in await service.repository.list_health() if item.source_id == source_id), None)
        profiles = [item for item in await service.repository.list_reliability_profiles() if item.source_id == source_id]
        return {
            "source": source.model_dump(mode="json"),
            "cursor": cursor.model_dump(mode="json") if cursor else None,
            "health": health.model_dump(mode="json") if health else None,
            "category_reliability": [item.model_dump(mode="json") for item in profiles],
        }

    @app.get("/intelligence/documents")
    async def intelligence_documents(
        symbol: str | None = None,
        source: str | None = None,
        ingestion_mode: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        service = require_external_intelligence()
        documents = await service.repository.list_documents()
        claims = await service.repository.list_claims()
        document_ids = None
        if symbol:
            normalized = symbol.upper()
            document_ids = {item.document_id for item in claims if normalized in item.affected_symbols}
        values = []
        for document in reversed(documents):
            timestamp = document.published_at or document.first_seen_at
            if source and document.source_id != source:
                continue
            if ingestion_mode and document.ingestion_mode.value != ingestion_mode.upper():
                continue
            if document_ids is not None and document.document_id not in document_ids:
                continue
            if start and timestamp < start:
                continue
            if end and timestamp > end:
                continue
            values.append(document_read_model(document))
            if len(values) >= limit:
                break
        return values

    @app.get("/intelligence/claims")
    async def intelligence_claims(
        symbol: str | None = None,
        event_type: str | None = None,
        source: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        claims = await require_external_intelligence().repository.list_claims()
        values = [
            item for item in reversed(claims)
            if (not symbol or symbol.upper() in item.affected_symbols)
            and (not event_type or item.claim_category.value == event_type.upper())
            and (not source or item.source_id == source)
        ]
        return [item.model_dump(mode="json") for item in values[:limit]]

    @app.get("/intelligence/events")
    async def intelligence_events(
        symbol: str | None = None,
        event_type: str | None = None,
        status: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        service = require_external_intelligence()
        snapshot = await service.snapshot(as_of=datetime.now(UTC), mode=HistoricalMode.MONSTER_KNOWN_AT_TIME)
        values = []
        for event in reversed(snapshot.events):
            timestamp = event.event_time or event.first_known_publication_time or event.first_seen_by_monster
            current_status = snapshot.event_statuses[event.event_id]
            if symbol and symbol.upper() not in event.affected_symbols:
                continue
            if event_type and event.event_type.value != event_type.upper():
                continue
            if status and current_status.value != status.upper():
                continue
            if start and timestamp < start:
                continue
            if end and timestamp > end:
                continue
            values.append({**event.model_dump(mode="json"), "current_status": current_status.value})
            if len(values) >= limit:
                break
        return values

    @app.get("/intelligence/events/{event_id}")
    async def intelligence_event(event_id: str) -> dict[str, Any]:
        service = require_external_intelligence()
        event = await service.repository.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")
        claims = [item for item in await service.repository.list_claims() if item.claim_id in event.claim_ids]
        document_ids = {item.document_id for item in claims}
        documents = [item for item in await service.repository.list_documents() if item.document_id in document_ids]
        relations = [
            item for item in await service.repository.list_relations()
            if item.from_document_id in document_ids or item.to_document_id in document_ids
        ]
        statuses = [item for item in await service.repository.list_event_statuses() if item.event_id == event_id]
        return {
            "event": event.model_dump(mode="json"),
            "claims": [item.model_dump(mode="json") for item in claims],
            "documents": [document_read_model(item) for item in documents],
            "relations": [item.model_dump(mode="json") for item in relations],
            "status_history": [item.model_dump(mode="json") for item in statuses],
        }

    @app.get("/intelligence/status")
    async def intelligence_status() -> dict[str, Any]:
        return (await require_external_intelligence().status()).model_dump(mode="json")

    @app.get("/intelligence/timeline")
    async def intelligence_timeline(
        start: datetime,
        end: datetime,
        symbol: str | None = None,
        mode: HistoricalMode = HistoricalMode.MONSTER_KNOWN_AT_TIME,
    ) -> dict[str, Any]:
        if end < start:
            raise HTTPException(status_code=422, detail="end must be >= start")
        snapshot = await require_external_intelligence().snapshot(as_of=end, mode=mode)
        claims = [item for item in snapshot.claims if not symbol or symbol.upper() in item.affected_symbols]
        claim_ids = {item.claim_id for item in claims}
        events = [item for item in snapshot.events if any(value in claim_ids for value in item.claim_ids)]
        document_ids = {item.document_id for item in claims}
        documents = []
        for item in snapshot.documents:
            timestamp = item.observed_at if mode is HistoricalMode.MONSTER_KNOWN_AT_TIME else item.published_at
            if item.document_id in document_ids and timestamp is not None and start <= timestamp <= end:
                documents.append(item)
        visible_document_ids = {item.document_id for item in documents}
        claims = [item for item in claims if item.document_id in visible_document_ids]
        visible_claim_ids = {item.claim_id for item in claims}
        events = [item for item in events if any(value in visible_claim_ids for value in item.claim_ids)]
        return {
            "start": start,
            "end": end,
            "mode": mode.value,
            "documents": [document_read_model(item) for item in documents],
            "claims": [item.model_dump(mode="json") for item in claims],
            "events": [
                {**item.model_dump(mode="json"), "current_status": snapshot.event_statuses[item.event_id].value}
                for item in events
            ],
            "snapshot_fingerprint": snapshot.fingerprint,
            "causal_conclusion": None,
        }

    def require_autopsy_service() -> TradeAutopsyService:
        service: TradeAutopsyService | None = app.state.autopsy_service
        if service is None:
            raise HTTPException(status_code=503, detail="Trade autopsy unavailable")
        return service

    async def autopsy_for_trade(trade_id: str):
        values = await require_autopsy_service().history(limit=10_000)
        matches = [item for item in values if item.trade_id == trade_id]
        if not matches:
            raise HTTPException(status_code=404, detail="Trade autopsy not found")
        return max(matches, key=lambda item: (item.revision, item.autopsy_id))

    @app.get("/autopsy/trades/{trade_id}")
    async def autopsy_trade(trade_id: str) -> dict[str, Any]:
        return (await autopsy_for_trade(trade_id)).model_dump(mode="json")

    @app.get("/autopsy/history")
    async def autopsy_history(
        symbol: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        win: bool | None = None,
        process_quality: str | None = None,
        attribution: str | None = None,
        regime: str | None = None,
        shock: str | None = None,
        evidence_strength: str | None = None,
        analysis_mode: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        service = require_autopsy_service()
        values = await service.history(
            limit=10_000, symbol=symbol.upper() if symbol else None, win=win,
            process_quality=process_quality.upper() if process_quality else None,
            attribution=attribution.upper() if attribution else None,
            mode=analysis_mode.upper() if analysis_mode else None,
            strength=evidence_strength.upper() if evidence_strength else None,
        )
        if start:
            values = [item for item in values if item.entry_time >= start]
        if end:
            values = [item for item in values if item.entry_time <= end]
        if regime:
            experiences = await service.repository.list_experiences(limit=10_000)
            allowed = {item.autopsy_id for item in experiences if item.market_regime_at_entry == regime.upper()}
            values = [item for item in values if item.autopsy_id in allowed]
        if shock:
            experiences = await service.repository.list_experiences(limit=10_000)
            allowed = {item.autopsy_id for item in experiences if item.shock_at_entry == shock.upper()}
            values = [item for item in values if item.autopsy_id in allowed]
        return [item.model_dump(mode="json") for item in values[:limit]]

    @app.get("/autopsy/experience")
    async def autopsy_experience(
        symbol: str | None = None,
        process_quality: str | None = None,
        attribution: str | None = None,
        regime: str | None = None,
        shock: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        values = await require_autopsy_service().repository.list_experiences(limit=10_000)
        values = [
            item for item in values
            if (not symbol or item.symbol.value == symbol.upper())
            and (not process_quality or item.process_quality.value == process_quality.upper())
            and (not attribution or item.primary_attribution.value == attribution.upper())
            and (not regime or item.market_regime_at_entry == regime.upper())
            and (not shock or item.shock_at_entry == shock.upper())
        ]
        return [item.model_dump(mode="json") for item in values[:limit]]

    @app.get("/autopsy/experience/summary")
    async def autopsy_experience_summary() -> dict[str, Any]:
        return (await require_autopsy_service().summary()).model_dump(mode="json")

    @app.get("/autopsy/timeline/{trade_id}")
    async def autopsy_timeline(trade_id: str) -> dict[str, Any]:
        value = await autopsy_for_trade(trade_id)
        return {
            "trade_id": trade_id,
            "analysis_mode": value.analysis_mode.value,
            "timeline": value.timeline.model_dump(mode="json"),
            "post_exit_is_diagnostic_only": True,
        }

    @app.get("/autopsy/hypotheses/{trade_id}")
    async def autopsy_hypotheses(trade_id: str) -> dict[str, Any]:
        value = await autopsy_for_trade(trade_id)
        return {
            "trade_id": trade_id,
            "primary_attribution": value.primary_attribution.value,
            "hypotheses": [item.model_dump(mode="json") for item in value.hypotheses],
            "causal_probability": None,
            "causal_proof": False,
        }

    @app.get("/market/candles/{symbol:path}")
    async def market_candles(
        symbol: str,
        timeframe: Timeframe = Timeframe.ONE_MINUTE,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        try:
            normalized_symbol = Symbol(symbol.upper())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Unsupported symbol") from exc
        candle_repository: CandleRepository | None = app.state.candle_repository
        if candle_repository is None:
            raise HTTPException(status_code=503, detail="Candle repository unavailable")
        candles = await candle_repository.get_latest(
            normalized_symbol, timeframe, limit=limit
        )
        return [candle.model_dump(mode="json") for candle in candles]

    def require_funnel_service() -> DecisionFunnelService:
        service: DecisionFunnelService | None = app.state.funnel_service
        if service is None:
            raise HTTPException(status_code=503, detail="Decision diagnostics unavailable")
        return service

    @app.get("/operator/funnel")
    async def operator_funnel(
        window: str = Query(
            default="last_6h",
            pattern=r"^(current_session|last_1h|last_6h|last_24h)$",
        ),
    ) -> dict[str, Any]:
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        value = await require_funnel_service().snapshot(
            now=datetime.now(UTC),
            runtime_started_at=(runtime.started_at if runtime is not None else None),
            selected_window=window,
        )
        return value.model_dump(mode="json")

    @app.get("/operator/coverage")
    async def operator_coverage(
        window: str = Query(default="all", pattern=r"^(current|24h|7d|all)$"),
    ) -> dict[str, Any]:
        service: ForwardCoverageService | None = app.state.coverage_service
        if service is None:
            raise HTTPException(status_code=503, detail="Coverage diagnostics unavailable")
        try:
            value = await service.snapshot(now=datetime.now(UTC), window=window)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return value.model_dump(mode="json")

    @app.get("/operator/watchdog")
    async def operator_watchdog(
        window: str = Query(
            default="last_6h",
            pattern=r"^(current_session|last_1h|last_6h|last_24h)$",
        ),
    ) -> dict[str, Any]:
        runtime: RuntimeLifecycleService | None = app.state.runtime_lifecycle
        funnel = await require_funnel_service().snapshot(
            now=datetime.now(UTC),
            runtime_started_at=(runtime.started_at if runtime is not None else None),
            selected_window=window,
        )
        readiness = await ready()
        market = await market_status()
        rows = tuple((market.get("symbols") or {}).values())
        experiment_collecting = funnel.experiment_state == ExperimentState.COLLECTING.value
        health = WatchdogInput(
            now=datetime.now(UTC),
            runtime_state=(runtime.state.value if runtime is not None else None),
            runtime_started_at=(runtime.started_at if runtime is not None else None),
            database_healthy=readiness.get("checks", {}).get("database_healthy"),
            market_connected=market.get("connection_status") == "connected",
            candles_fresh=(bool(rows) and all(item.get("candle_fresh") for item in rows)),
            features_fresh=(
                bool(rows)
                and all(item.get("feature_fresh") for item in rows)
            ),
            scanner_available=app.state.scanner_service is not None,
            decision_component_wired=app.state.decision_coordinator is not None,
            decision_component_running=(
                app.state.decision_coordinator.running
                if app.state.decision_coordinator is not None
                else None
            ),
            risk_reachable=app.state.risk_service is not None,
            forward_enrollment_available=(
                app.state.forward_coordinator is not None and experiment_collecting
            ),
            blocking_warnings=tuple(readiness.get("reasons") or ()),
        )
        return build_watchdog(funnel, health).model_dump(mode="json")

    @app.get("/operator/decision-runtime")
    async def operator_decision_runtime() -> dict[str, Any]:
        coordinator: LiveDecisionCoordinator | None = app.state.decision_coordinator
        if coordinator is None:
            return {
                "state": "NOT_WIRED",
                "running": False,
                "reason": "financial execution dependencies unavailable",
            }
        return coordinator.status().model_dump(mode="json")

    @app.websocket("/ws/market")
    async def market_stream(websocket: WebSocket) -> None:
        await websocket.accept()
        observer: MarketObserver | None = app.state.market_observer
        if observer is None:
            await websocket.close(code=1013)
            return
        try:
            async for update in observer.subscribe():
                await websocket.send_json(update.model_dump(mode="json"))
        except WebSocketDisconnect:
            return

    return app


app = create_app()
