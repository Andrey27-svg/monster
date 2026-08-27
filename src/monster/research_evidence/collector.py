from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import uuid4

from monster.common.fingerprint import fingerprint
from monster.derivatives.models import DerivativesDataType
from monster.derivatives.provider import PublicDerivativesProvider
from monster.derivatives.service import DerivativesService
from monster.market.models import Candle, Symbol, Timeframe
from monster.market_context.aggregation import aggregate_bucket, bucket_start
from monster.market_context.models import (
    CandleStatus, ContextConfig, ContextTimeframe, ProvenanceMode, StablecoinState,
)
from monster.market_context.service import (
    breadth_snapshot, leadership_snapshot, multi_timeframe_snapshot,
    relative_strength, timeframe_context,
)
from monster.market_context.stablecoins import PublicStablecoinProvider, stablecoin_snapshot
from monster.research_evidence.builder import ResearchSnapshotBuilder
from monster.research_evidence.models import (
    CollectorEvent, CollectorHealth, CollectorStatus, ComponentName,
    EvidenceComponent, EvidenceProvenance, SnapshotState,
)

logger = logging.getLogger(__name__)
RESEARCH_TIMEFRAMES = (ContextTimeframe.FIVE_MINUTES, ContextTimeframe.FIFTEEN_MINUTES,
    ContextTimeframe.ONE_HOUR, ContextTimeframe.FOUR_HOURS, ContextTimeframe.ONE_DAY)


class ResearchEvidenceCollector:
    """Financially isolated, bounded consumer of existing closed-candle events."""

    def __init__(self, source, repository, symbols: tuple[Symbol, ...], *,
                 queue_size: int = 64, derivatives_interval_seconds: float = 300,
                 stablecoin_interval_seconds: float = 60,
                 stale_liveness_seconds: float = 180,
                 warmup_repository=None, historical_warmup_days: int = 21,
                 historical_source: str | None = "binance",
                 derivatives_provider=None, stablecoin_provider=None,
                 live_allowed=lambda: True,
                 clock=lambda: datetime.now(UTC)) -> None:
        self.source, self.repository, self.symbols = source, repository, symbols
        self.queue = asyncio.Queue(maxsize=queue_size)
        self.derivatives_interval = derivatives_interval_seconds
        self.stablecoin_interval = stablecoin_interval_seconds
        self.stale_liveness_seconds = stale_liveness_seconds
        self.warmup_repository = warmup_repository
        self.historical_warmup_days = historical_warmup_days
        self.historical_source = historical_source
        self.derivatives_provider = derivatives_provider or PublicDerivativesProvider()
        self.stablecoin_provider = stablecoin_provider or PublicStablecoinProvider()
        self.derivatives = DerivativesService()
        self.stable_observations = []
        self.builder, self.config, self.clock = ResearchSnapshotBuilder(), ContextConfig(), clock
        self.live_allowed = live_allowed
        self.session_id = str(uuid4())
        self.running = False; self.started_at = None; self.last_snapshot_at = None
        self.last_complete_snapshot_at = None; self.snapshots_total = 0
        self.errors_total = 0; self.consecutive_errors = 0; self.last_error = None
        self.dropped_events = 0; self._recent = deque(); self._latency = None
        self._latest_batch_size = 0
        self._stop = asyncio.Event(); self._pending = defaultdict(dict)
        self._bucket_candles = defaultdict(list); self._bucket_keys = {}
        self._history = defaultdict(lambda: deque(maxlen=60))
        self._history_lock = asyncio.Lock()

    async def _event(self, event_type, detail=None):
        occurred = self.clock().astimezone(UTC)
        semantic = dict(session_id=self.session_id, event_type=event_type,
                        occurred_at=occurred, detail=detail or {})
        fp = fingerprint(semantic)
        value = CollectorEvent(event_id=f"event-{fp}", **semantic, fingerprint=fp)
        try: await self.repository.append_event(value)
        except Exception: logger.exception("Research collector audit append failed")

    async def initialize(self):
        for symbol in self.symbols:
            for timeframe in RESEARCH_TIMEFRAMES:
                values = await self.repository.latest_aggregates(
                    symbol=symbol.value, timeframe=timeframe, limit=60)
                self._history[(symbol, timeframe)].extend(values)

    async def run(self):
        self.running = True
        while not self.live_allowed() and not self._stop.is_set():
            await asyncio.sleep(1)
        if self._stop.is_set():
            self.running = False
            return
        self.started_at = self.clock().astimezone(UTC)
        await self.initialize(); await self._event("STARTED")
        tasks = [asyncio.create_task(self._pump()), asyncio.create_task(self._consume()),
                 asyncio.create_task(self._poll_derivatives()),
                 asyncio.create_task(self._poll_stablecoins())]
        if self.warmup_repository is not None:
            tasks.append(asyncio.create_task(self._historical_warmup()))
        try:
            await self._stop.wait()
        finally:
            for task in tasks: task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.running = False; await self._event("STOPPED")

    def stop(self): self._stop.set()

    async def _pump(self):
        async for candle in self.source.subscribe_closed_candles():
            try: self.queue.put_nowait(candle)
            except asyncio.QueueFull:
                self.dropped_events += 1
                await self._event("GAP", {"reason": "BOUNDED_QUEUE_OVERFLOW",
                                          "symbol": candle.symbol.value,
                                          "open_time": candle.open_time.isoformat()})

    async def _consume(self):
        while True:
            candle = await self.queue.get()
            try:
                await self.ingest_candle(candle)
                self.consecutive_errors = 0
            except Exception as exc:
                self.errors_total += 1; self.consecutive_errors += 1
                self.last_error = f"{type(exc).__name__}:{str(exc)[:200]}"
                logger.exception("Research candle collection failed")
                await self._event("ERROR", {"component": "SNAPSHOT", "error": self.last_error})
            finally: self.queue.task_done()

    async def ingest_candle(self, candle: Candle):
        if not candle.is_closed: return
        started = monotonic()
        await self._update_aggregates(candle)
        minute = candle.open_time.replace(second=0, microsecond=0)
        self._pending[minute][candle.symbol] = candle
        older = [key for key in self._pending if key < minute]
        for key in sorted(older): await self._flush(key)
        if len(self._pending[minute]) == len(self.symbols): await self._flush(minute)
        self._latency = monotonic() - started

    async def _update_aggregates(self, candle):
        async with self._history_lock:
            for timeframe in RESEARCH_TIMEFRAMES:
                key = (candle.symbol, timeframe); current = bucket_start(candle.open_time, timeframe)
                previous = self._bucket_keys.get(key)
                if previous is not None and previous != current:
                    value = aggregate_bucket(self._bucket_candles[key], symbol=candle.symbol,
                        timeframe=timeframe, start=previous, as_of=candle.received_at,
                        provenance_resolver=lambda _: ProvenanceMode.LIVE_OBSERVED)
                    await self.repository.save_aggregate(value)
                    self._merge_history(key, (value,)); self._bucket_candles[key] = []
                self._bucket_keys[key] = current; self._bucket_candles[key].append(candle)

    def _merge_history(self, key, values):
        preferred = {item.open_time: item for item in self._history[key]}
        for item in values:
            existing = preferred.get(item.open_time)
            if existing is None or (
                existing.provenance is not ProvenanceMode.LIVE_OBSERVED
                and item.provenance is ProvenanceMode.LIVE_OBSERVED
            ):
                preferred[item.open_time] = item
        self._history[key].clear()
        self._history[key].extend(sorted(preferred.values(), key=lambda item: item.open_time)[-60:])

    async def _historical_warmup(self):
        """Seed only future research snapshots from point-in-time-valid stored 1m data."""
        cutoff = self.started_at or self.clock().astimezone(UTC)
        try:
            seeded = 0
            for symbol in self.symbols:
                if all(len(self._history[(symbol, tf)]) >= self.config.sma_short
                       for tf in RESEARCH_TIMEFRAMES):
                    continue
                candles = await self.warmup_repository.get_latest(
                    symbol, Timeframe.ONE_MINUTE,
                    limit=self.historical_warmup_days * 24 * 60,
                    source=self.historical_source,
                )
                eligible = [item for item in candles if item.is_closed
                            and item.close_time <= cutoff and item.received_at <= cutoff]
                for timeframe in RESEARCH_TIMEFRAMES:
                    key = (symbol, timeframe)
                    existing = {item.open_time for item in self._history[key]}
                    buckets = defaultdict(list)
                    for candle in eligible:
                        buckets[bucket_start(candle.open_time, timeframe)].append(candle)
                    values = []
                    # Context retains 60 aggregates; older derived rows would add
                    # write/CPU cost without changing readiness.
                    for start, bucket in sorted(buckets.items())[-60:]:
                        if start in existing:
                            continue
                        value = aggregate_bucket(
                            bucket, symbol=symbol, timeframe=timeframe, start=start,
                            as_of=cutoff,
                            provenance_resolver=lambda _: ProvenanceMode.BACKFILLED,
                        )
                        if value.status is CandleStatus.COMPLETE:
                            await self.repository.save_aggregate(value)
                            values.append(value); seeded += 1
                    async with self._history_lock:
                        self._merge_history(key, values)
                await asyncio.sleep(0)
            await self._event("WARMUP_COMPLETED", {
                "seeded_aggregates": seeded, "cutoff": cutoff.isoformat(),
                "provenance": ProvenanceMode.BACKFILLED.value,
            })
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._event("SOURCE_WARNING", {
                "source": "HISTORICAL_WARMUP",
                "errors": [f"{type(exc).__name__}:{str(exc)[:200]}"],
            })

    async def _flush(self, minute):
        batch = self._pending.pop(minute, {})
        if not batch: return
        as_of = max(item.received_at for item in batch.values())
        recorded = self.clock().astimezone(UTC)
        multi = {}; per_symbol = {}
        for symbol in self.symbols:
            async with self._history_lock:
                histories = {tf: tuple(self._history[(symbol, tf)]) for tf in RESEARCH_TIMEFRAMES}
            contexts = {tf: timeframe_context(histories[tf], symbol=symbol,
                timeframe=tf, as_of=as_of, config=self.config) for tf in RESEARCH_TIMEFRAMES}
            multi[symbol] = multi_timeframe_snapshot(contexts, symbol=symbol, as_of=as_of)
        breadth = breadth_snapshot(multi, as_of=as_of, configured_universe=len(self.symbols))
        strength = relative_strength(multi, breadth, as_of=as_of, config=self.config)
        leadership = leadership_snapshot(multi, breadth, as_of=as_of, config=self.config)
        stable = stablecoin_snapshot(self.stable_observations, as_of=as_of, config=self.config)
        derived_provenance = (EvidenceProvenance.LIVE_OBSERVED
            if all(self._context_provenance(ctx) is EvidenceProvenance.LIVE_OBSERVED
                   for item in multi.values() for ctx in item.contexts.values())
            else EvidenceProvenance.RECONSTRUCTED)
        stable_provenance = (EvidenceProvenance.RECONSTRUCTED
            if any(ProvenanceMode.RECONSTRUCTED in item.provenance
                   for item in stable.values.values()) else EvidenceProvenance.LIVE_OBSERVED)
        market_components = {
            ComponentName.BREADTH: self._component(ComponentName.BREADTH, as_of,
                breadth.model_dump(mode="json"), any(
                    breadth.metrics[tf.value].valid_symbols == len(self.symbols)
                    for tf in RESEARCH_TIMEFRAMES
                ), provenance=derived_provenance),
            ComponentName.STABLECOINS: self._component(ComponentName.STABLECOINS, as_of,
                {**stable.model_dump(mode="json"),
                 "observation_diagnostics": self._stable_observation_diagnostics(as_of)},
                self._stable_valid(stable),
                stale=any(value.stale for value in stable.values.values()),
                provenance=stable_provenance),
        }
        market = self.builder.build_market(as_of=as_of, recorded_at=recorded,
                                            components=market_components)
        await self.repository.save_market_snapshot(market)
        for symbol in self.symbols:
            components = {
                name: EvidenceComponent.build(
                    name=name, evidence_available_at=value.evidence_available_at,
                    observed_at=value.observed_at, provenance=value.provenance,
                    stale=value.stale, quality_valid=value.quality_valid,
                    payload={"market_snapshot_id": market.snapshot_id,
                             "component_fingerprint": value.fingerprint},
                ) for name, value in market_components.items()
            }
            candle = batch.get(symbol)
            if candle is not None:
                components[ComponentName.SPOT] = EvidenceComponent.build(
                    name=ComponentName.SPOT, evidence_available_at=candle.received_at,
                    observed_at=candle.received_at, provenance=EvidenceProvenance.LIVE_OBSERVED,
                    payload=candle.model_dump(mode="json"))
            for tf, name in zip(RESEARCH_TIMEFRAMES, (ComponentName.MTF_5M,
                    ComponentName.MTF_15M, ComponentName.MTF_1H, ComponentName.MTF_4H,
                    ComponentName.MTF_1D), strict=True):
                ctx = multi[symbol].contexts[tf.value]
                components[name] = self._component(name, as_of, self._compact_context(ctx),
                    ctx.valid_candles >= ctx.required_candles and not ctx.quality_issues,
                    provenance=self._context_provenance(ctx))
            rs = [item for item in strength if item.symbol is symbol]
            components[ComponentName.RELATIVE_STRENGTH] = self._component(
                ComponentName.RELATIVE_STRENGTH, as_of,
                {"values": [item.model_dump(mode="json") for item in rs]},
                bool(rs) and all(item.asset_return is not None
                                 and item.btc_relative is not None
                                 and item.eth_relative is not None
                                 and item.market_relative is not None
                                 and not item.quality_issues for item in rs),
                provenance=derived_provenance)
            components[ComponentName.LEADERSHIP] = self._component(
                ComponentName.LEADERSHIP, as_of, {
                    "state": leadership.state.value,
                    "timeframe": leadership.timeframe.value,
                    "btc_return": leadership.btc_return,
                    "eth_return": leadership.eth_return,
                    "alt_equal_weight_return": leadership.alt_equal_weight_return,
                    "positive_ratio": leadership.positive_ratio,
                    "valid_symbols": leadership.valid_symbols,
                    "configured_universe": leadership.configured_universe,
                    "reason_codes": leadership.reason_codes,
                },
                leadership.state.value != "INSUFFICIENT_DATA",
                provenance=derived_provenance)
            components.update(self._derivatives_components(symbol, as_of))
            value = self.builder.build(symbol=symbol, as_of=as_of, recorded_at=recorded,
                market_snapshot_id=market.snapshot_id, components=components)
            await self.repository.save_symbol_snapshot(value)
            self.snapshots_total += 1; self._recent.append(recorded)
            if value.state is SnapshotState.COMPLETE: self.last_complete_snapshot_at = recorded
        self.last_snapshot_at = recorded
        self._latest_batch_size = len(self.symbols)
        while self._recent and recorded - self._recent[0] > timedelta(minutes=1): self._recent.popleft()

    def _component(self, name, as_of, payload, valid, stale=False,
                   provenance=EvidenceProvenance.LIVE_OBSERVED):
        return EvidenceComponent.build(name=name, evidence_available_at=as_of,
            observed_at=as_of, provenance=provenance,
            payload=payload, stale=stale, quality_valid=valid)

    @staticmethod
    def _context_provenance(value):
        modes = set(value.provenance)
        if modes == {ProvenanceMode.LIVE_OBSERVED}:
            return EvidenceProvenance.LIVE_OBSERVED
        if modes == {ProvenanceMode.BACKFILLED}:
            return EvidenceProvenance.BACKFILLED
        return EvidenceProvenance.RECONSTRUCTED

    @staticmethod
    def _stable_valid(value):
        return all(item.observed_price_usd is not None and not item.stale and
                   item.state is not StablecoinState.UNKNOWN for item in value.values.values())

    def _stable_observation_diagnostics(self, as_of):
        visible = [item for item in self.stable_observations
                   if item.observed_at <= as_of and item.event_time <= as_of]
        cross = max((item for item in visible if item.pair == "USDT/USDC"),
                    key=lambda item: item.observed_at, default=None)
        result = {}
        for coin in ("USDT", "USDC"):
            direct = [item for item in visible if item.pair == f"{coin}/USD"]
            latest = max(direct, key=lambda item: item.observed_at, default=None)
            if latest is not None:
                result[coin] = {"source": latest.source,
                    "observed_at": latest.observed_at,
                    "provenance": latest.provenance.value}
                continue
            other = "USDC" if coin == "USDT" else "USDT"
            anchor = max((item for item in visible if item.pair == f"{other}/USD"),
                         key=lambda item: item.observed_at, default=None)
            if anchor is not None and cross is not None:
                result[coin] = {
                    "source": f"reconstructed:{anchor.source}+{cross.source}",
                    "observed_at": max(anchor.observed_at, cross.observed_at),
                    "provenance": ProvenanceMode.RECONSTRUCTED.value,
                }
            else:
                result[coin] = {"source": None, "observed_at": None,
                                "provenance": None}
        return result

    @staticmethod
    def _compact_context(value):
        return {
            "timeframe": value.timeframe.value, "as_of": value.as_of,
            "candle_open_time": value.candle_open_time,
            "candle_close_time": value.candle_close_time,
            "candle_return": value.candle_return, "trend_state": value.trend_state.value,
            "volatility_state": value.volatility_state.value,
            "momentum_state": value.momentum_state.value,
            "realized_volatility": value.realized_volatility,
            "atr_normalized": value.atr_normalized, "momentum": value.momentum,
            "distance_from_sma20": value.distance_from_sma20,
            "distance_from_sma50": value.distance_from_sma50,
            "volume_relative": value.volume_relative,
            "valid_candles": value.valid_candles,
            "required_candles": value.required_candles,
            "provenance": [item.value for item in value.provenance],
            "quality_issues": value.quality_issues, "fingerprint": value.fingerprint,
        }

    def _derivatives_components(self, symbol, as_of):
        snap = self.derivatives.snapshot(symbol, as_of=as_of)
        venues = tuple(snap.venues.values())
        visible = [item for item in self.derivatives.observations if item.symbol is symbol
                   and item.observed_at <= as_of and item.event_time <= as_of]
        available = max((item.observed_at for item in visible), default=as_of)
        mapping = {
            ComponentName.FUNDING: any(item.funding_rate is not None for item in venues),
            ComponentName.OPEN_INTEREST: any(item.open_interest is not None for item in venues),
            ComponentName.BASIS: any(item.basis_pct is not None for item in venues),
        }
        stale = any("STALE" in warning for item in venues for warning in item.quality_warnings)
        def payload(name):
            common = {"snapshot_fingerprint": snap.snapshot_fingerprint,
                      "agreement": snap.agreement.model_dump(mode="json"),
                      "market_state": snap.market_state.value}
            if name is ComponentName.FUNDING:
                common["venues"] = {key: {"funding_rate": value.funding_rate,
                    "funding_zscore": value.funding_zscore,
                    "funding_state": value.funding_state.value,
                    "provenance": [item.value for item in value.provenance]}
                    for key, value in snap.venues.items()}
            elif name is ComponentName.OPEN_INTEREST:
                common["venues"] = {key: {"open_interest": value.open_interest,
                    "oi_unit": value.oi_unit.value if value.oi_unit else None,
                    "oi_change_5m": value.oi_change_5m, "oi_change_15m": value.oi_change_15m,
                    "oi_change_60m": value.oi_change_60m,
                    "oi_acceleration": value.oi_acceleration,
                    "oi_state": value.oi_state.value, "leverage_stress": value.leverage_stress.value}
                    for key, value in snap.venues.items()}
            else:
                common["venues"] = {key: {"futures_price": value.futures_price,
                    "spot_price": value.spot_price, "basis_abs": value.basis_abs,
                    "basis_pct": value.basis_pct, "basis_state": value.basis_state.value}
                    for key, value in snap.venues.items()}
            return common
        return {name: EvidenceComponent.build(name=name, evidence_available_at=available,
            observed_at=available, provenance=EvidenceProvenance.LIVE_OBSERVED,
            payload=payload(name), stale=stale, quality_valid=valid) for name, valid in mapping.items()}

    async def _poll_derivatives(self):
        while True:
            try:
                result = await asyncio.wait_for(self.derivatives_provider.collect_current(self.symbols), 30)
                self.derivatives.ingest_many(result.observations)
                self.derivatives.prune(before=self.clock().astimezone(UTC)-timedelta(hours=2))
                if result.errors: await self._event("SOURCE_WARNING", {"source": "DERIVATIVES", "errors": result.errors})
            except Exception as exc:
                self.errors_total += 1; self.last_error = f"DERIVATIVES:{type(exc).__name__}"
                await self._event("SOURCE_ERROR", {"source": "DERIVATIVES", "error": self.last_error})
            await asyncio.sleep(self.derivatives_interval)

    async def _poll_stablecoins(self):
        while True:
            try:
                result = await asyncio.wait_for(self.stablecoin_provider.collect(), 20)
                self.stable_observations.extend(result.observations)
                cutoff = self.clock().astimezone(UTC)-timedelta(hours=2)
                self.stable_observations = [item for item in self.stable_observations if item.observed_at >= cutoff]
                if result.errors: await self._event("SOURCE_WARNING", {"source": "STABLECOINS", "errors": result.errors})
            except Exception as exc:
                self.errors_total += 1; self.last_error = f"STABLECOINS:{type(exc).__name__}"
                await self._event("SOURCE_ERROR", {"source": "STABLECOINS", "error": self.last_error})
            await asyncio.sleep(self.stablecoin_interval)

    def status(self, *, now=None):
        current = (now or self.clock()).astimezone(UTC)
        if not self.running: health = CollectorHealth.STOPPED
        elif self.started_at is None: health = CollectorHealth.STARTING
        elif self.consecutive_errors >= 3: health = CollectorHealth.ERROR
        elif self.last_snapshot_at is None and self.started_at and (current-self.started_at).total_seconds() > self.stale_liveness_seconds: health = CollectorHealth.DEGRADED
        elif self.last_snapshot_at and (current-self.last_snapshot_at).total_seconds() > self.stale_liveness_seconds: health = CollectorHealth.DEGRADED
        elif self.last_complete_snapshot_at is None: health = CollectorHealth.PARTIAL
        else: health = CollectorHealth.ACTIVE
        return CollectorStatus(health=health, running=self.running, started_at=self.started_at,
            last_snapshot_at=self.last_snapshot_at, last_complete_snapshot_at=self.last_complete_snapshot_at,
            snapshots_total=self.snapshots_total, snapshots_last_minute=len(self._recent),
            snapshots_rolling_60s=len(self._recent), latest_batch_size=self._latest_batch_size,
            errors_total=self.errors_total, consecutive_errors=self.consecutive_errors,
            last_error=self.last_error, pending=self.queue.qsize()+sum(map(len, self._pending.values())),
            latency_seconds=self._latency, dropped_events=self.dropped_events)
