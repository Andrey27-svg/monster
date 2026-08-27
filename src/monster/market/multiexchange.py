from __future__ import annotations

from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import ceil
from statistics import median
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.market.venue import (
    AnomalyState,
    ConsensusState,
    CrossExchangeSnapshot,
    ExchangeVenue,
    MultiExchangeConfig,
    VenueCandle,
    VenueHealth,
    VenueHealthState,
    VenueMarketEvent,
    VenueObservation,
    VenueOrderBookSnapshot,
    VenueTrade,
    symmetric_divergence_bps,
)


ZERO = Decimal("0")
VENUE_HEALTH_POLICY_VERSION = "venue-current-health-v2"
# The live shadow is sampled every 60 seconds in production. A new provider
# error therefore remains current for two complete observations, while older
# process-lifetime counters remain diagnostic-only.
RECENT_PROVIDER_ERROR_WINDOW = timedelta(seconds=120)


class CrossExchangeSnapshotRepository(Protocol):
    async def save(self, snapshot: CrossExchangeSnapshot) -> bool: ...

    async def latest(self, symbol: Symbol) -> CrossExchangeSnapshot | None: ...


class CrossExchangeAuditBuffer:
    """Content-addressed and strictly bounded shadow audit hot tier."""

    def __init__(self, max_entries: int) -> None:
        self.max_entries = max_entries
        self._items: OrderedDict[str, CrossExchangeSnapshot] = OrderedDict()

    def add(self, snapshot: CrossExchangeSnapshot) -> bool:
        key = snapshot.snapshot_fingerprint
        if key in self._items:
            self._items.move_to_end(key)
            return False
        self._items[key] = snapshot
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)
        return True

    def __len__(self) -> int:
        return len(self._items)


class CrossExchangeResearchMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: Symbol
    samples: int = Field(ge=0)
    mean_divergence_bps: Decimal | None = None
    median_divergence_bps: Decimal | None = None
    p95_divergence_bps: Decimal | None = None
    p99_divergence_bps: Decimal | None = None
    max_divergence_bps: Decimal | None = None
    above_minor_threshold: int = Field(ge=0)
    above_significant_threshold: int = Field(ge=0)
    binance_liquidity_dominant: int = Field(ge=0)
    bybit_liquidity_dominant: int = Field(ge=0)
    stale_occurrences: int = Field(ge=0)
    mean_spread_difference_bps: Decimal | None = None
    mean_liquidity_ratio: Decimal | None = None


class _MetricAccumulator:
    def __init__(self, max_samples: int) -> None:
        self.divergences: deque[Decimal] = deque(maxlen=max_samples)
        self.spread_differences: deque[Decimal] = deque(maxlen=max_samples)
        self.liquidity_ratios: deque[Decimal] = deque(maxlen=max_samples)
        self.samples = 0
        self.above_minor = 0
        self.above_significant = 0
        self.binance_dominant = 0
        self.bybit_dominant = 0
        self.stale = 0

    def observe(self, snapshot: CrossExchangeSnapshot, config: MultiExchangeConfig) -> None:
        self.samples += 1
        value = snapshot.price_divergence_bps
        if value is not None:
            self.divergences.append(value)
            self.above_minor += int(value >= config.minor_divergence_bps)
            self.above_significant += int(value >= config.significant_divergence_bps)
        if snapshot.spread_difference_bps is not None:
            self.spread_differences.append(snapshot.spread_difference_bps)
        if snapshot.liquidity_ratio is not None:
            self.liquidity_ratios.append(snapshot.liquidity_ratio)
            if snapshot.liquidity_ratio > 1:
                self.binance_dominant += 1
            elif snapshot.liquidity_ratio < 1:
                self.bybit_dominant += 1
        self.stale += int(snapshot.consensus_state is ConsensusState.STALE)

    def result(self, symbol: Symbol) -> CrossExchangeResearchMetrics:
        ordered = sorted(self.divergences)
        return CrossExchangeResearchMetrics(
            symbol=symbol,
            samples=self.samples,
            mean_divergence_bps=_mean(self.divergences),
            median_divergence_bps=(
                Decimal(str(median(ordered))) if ordered else None
            ),
            p95_divergence_bps=_percentile(ordered, Decimal("0.95")),
            p99_divergence_bps=_percentile(ordered, Decimal("0.99")),
            max_divergence_bps=max(ordered) if ordered else None,
            above_minor_threshold=self.above_minor,
            above_significant_threshold=self.above_significant,
            binance_liquidity_dominant=self.binance_dominant,
            bybit_liquidity_dominant=self.bybit_dominant,
            stale_occurrences=self.stale,
            mean_spread_difference_bps=_mean(self.spread_differences),
            mean_liquidity_ratio=_mean(self.liquidity_ratios),
        )


class MultiExchangeMarketIntelligence:
    """Deterministic observation-only layer; no decision dependency is allowed."""

    def __init__(
        self,
        symbols: tuple[Symbol, ...],
        config: MultiExchangeConfig | None = None,
        *,
        repository: CrossExchangeSnapshotRepository | None = None,
    ) -> None:
        self.symbols = symbols
        self.config = config or MultiExchangeConfig()
        if not self.config.shadow_mode:
            raise ValueError("Phase 6.75 requires cross-exchange shadow mode")
        self.repository = repository
        self.audit = CrossExchangeAuditBuffer(self.config.audit_max_entries)
        self._trades: dict[tuple[ExchangeVenue, Symbol], VenueTrade] = {}
        self._candles: dict[tuple[ExchangeVenue, Symbol], VenueCandle] = {}
        self._closed_candles: dict[tuple[ExchangeVenue, Symbol], VenueCandle] = {}
        self._books: dict[tuple[ExchangeVenue, Symbol], VenueOrderBookSnapshot] = {}
        self._connected = {venue: False for venue in ExchangeVenue}
        self._reconnects = {venue: 0 for venue in ExchangeVenue}
        self._rest_errors = {venue: 0 for venue in ExchangeVenue}
        self._rate_limits = {venue: 0 for venue in ExchangeVenue}
        self._clock_anomalies = {venue: 0 for venue in ExchangeVenue}
        self._continuity_gaps = {venue: 0 for venue in ExchangeVenue}
        self._active_continuity_gaps = {venue: False for venue in ExchangeVenue}
        self._last_rest_error_at: dict[ExchangeVenue, datetime | None] = {
            venue: None for venue in ExchangeVenue
        }
        self._last_rate_limit_at: dict[ExchangeVenue, datetime | None] = {
            venue: None for venue in ExchangeVenue
        }
        self._event_counts = {
            venue: {"total": 0, "accepted": 0, "trades": 0, "candles": 0, "orderbooks": 0}
            for venue in ExchangeVenue
        }
        self._trade_ids: dict[tuple[ExchangeVenue, Symbol], deque[str]] = {}
        self._trade_id_sets: dict[tuple[ExchangeVenue, Symbol], set[str]] = {}
        self.duplicate_trade_ids = 0
        self._metrics = {
            symbol: _MetricAccumulator(self.config.audit_max_entries)
            for symbol in symbols
        }
        self.latest_snapshots: dict[Symbol, CrossExchangeSnapshot] = {}

    def set_connected(self, venue: ExchangeVenue, connected: bool) -> None:
        self._connected[venue] = connected

    def set_provider_counters(
        self,
        venue: ExchangeVenue,
        *,
        reconnects: int,
        rest_errors: int,
        rate_limits: int,
        observed_at: datetime | None = None,
    ) -> None:
        current = (observed_at or datetime.now(UTC)).astimezone(UTC)
        if rest_errors > self._rest_errors[venue]:
            self._last_rest_error_at[venue] = current
        if rate_limits > self._rate_limits[venue]:
            self._last_rate_limit_at[venue] = current
        # Provider counters are process-lifetime telemetry. Never erase history
        # merely because a provider reports a lower value after recovery.
        self._reconnects[venue] = max(self._reconnects[venue], reconnects)
        self._rest_errors[venue] = max(self._rest_errors[venue], rest_errors)
        self._rate_limits[venue] = max(self._rate_limits[venue], rate_limits)

    def record_gap(self, venue: ExchangeVenue) -> None:
        self._continuity_gaps[venue] += 1
        self._active_continuity_gaps[venue] = True

    def ingest(self, event: VenueMarketEvent, *, as_of: datetime | None = None) -> bool:
        counts = self._event_counts[event.venue]
        counts["total"] += 1
        counts[
            "trades" if isinstance(event, VenueTrade) else "candles" if isinstance(event, VenueCandle) else "orderbooks"
        ] += 1
        current = (as_of or datetime.now(UTC)).astimezone(UTC)
        event_time = _event_time(event)
        if event_time > current + timedelta(
            seconds=float(self.config.future_tolerance_seconds)
        ):
            self._clock_anomalies[event.venue] += 1
            return False
        key = (event.venue, event.canonical_symbol)
        if isinstance(event, VenueTrade):
            if not self._record_trade_id(key, event.trade_id):
                self.duplicate_trade_ids += 1
                return False
            previous = self._trades.get(key)
            if previous is not None and event.trade_time < previous.trade_time:
                self._clock_anomalies[event.venue] += 1
                return False
            self._trades[key] = event
        elif isinstance(event, VenueCandle):
            previous = self._candles.get(key)
            if previous is not None:
                if event.open_time < previous.open_time:
                    self._clock_anomalies[event.venue] += 1
                    return False
                if (
                    event.open_time == previous.open_time
                    and previous.closed
                    and not event.closed
                ):
                    return False
            self._candles[key] = event
            if event.closed:
                self._closed_candles[key] = event
        else:
            previous = self._books.get(key)
            if previous is not None and event.update_id < previous.update_id:
                self._continuity_gaps[event.venue] += 1
                self._active_continuity_gaps[event.venue] = True
                return False
            self._books[key] = event
            # A successfully accepted current snapshot is the recovery proof for
            # an order-book continuity fault. The lifetime gap count is retained.
            self._active_continuity_gaps[event.venue] = False
        counts["accepted"] += 1
        return True

    def event_counters(self) -> dict[ExchangeVenue, dict[str, int]]:
        return {venue: dict(values) for venue, values in self._event_counts.items()}

    async def snapshot(
        self, symbol: Symbol, *, as_of: datetime | None = None, persist: bool = True
    ) -> CrossExchangeSnapshot:
        live = as_of is None
        current = (as_of or datetime.now(UTC)).astimezone(UTC)
        observations = {
            venue: self._observation(
                venue, symbol, current, allow_future_tolerance=live
            )
            for venue in ExchangeVenue
        }
        snapshot = calculate_cross_exchange_snapshot(
            symbol=symbol,
            as_of=current,
            observations=observations,
            config=self.config,
        )
        added = self.audit.add(snapshot)
        self.latest_snapshots[symbol] = snapshot
        self._metrics[symbol].observe(snapshot, self.config)
        if persist and added and self.repository is not None:
            await self.repository.save(snapshot)
        return snapshot

    def health(self, venue: ExchangeVenue, *, as_of: datetime | None = None) -> VenueHealth:
        live = as_of is None
        current = (as_of or datetime.now(UTC)).astimezone(UTC)
        cutoff = current + (
            timedelta(seconds=float(self.config.future_tolerance_seconds))
            if live
            else timedelta(0)
        )
        trades = [
            item
            for (item_venue, _), item in self._trades.items()
            if item_venue is venue and item.trade_time <= cutoff
        ]
        candles = [
            item
            for (item_venue, _), item in self._closed_candles.items()
            if item_venue is venue and item.closed and item.event_time <= cutoff
        ]
        books = [
            item
            for (item_venue, _), item in self._books.items()
            if item_venue is venue and item.exchange_time <= cutoff
        ]
        recent_rest_error = _is_recent(
            self._last_rest_error_at[venue],
            as_of=current,
            window=RECENT_PROVIDER_ERROR_WINDOW,
        )
        recent_rate_limit = _is_recent(
            self._last_rate_limit_at[venue],
            as_of=current,
            window=RECENT_PROVIDER_ERROR_WINDOW,
        )
        reasons: list[str] = []
        if not self._connected[venue]:
            state = VenueHealthState.DISCONNECTED
            reasons.append("websocket_disconnected")
        else:
            latest_by_observed_stream = tuple(
                value
                for value in (
                    max((item.trade_time for item in trades), default=None),
                    max((item.event_time for item in candles), default=None),
                    max((item.exchange_time for item in books), default=None),
                )
                if value is not None
            )
            if not latest_by_observed_stream:
                state = VenueHealthState.RECOVERING
                reasons.append("waiting_for_market_data")
            elif any(
                (current - latest).total_seconds()
                > float(self.config.max_freshness_seconds)
                for latest in latest_by_observed_stream
            ):
                state = VenueHealthState.STALE
                reasons.append("market_data_stale")
            elif (
                self._active_continuity_gaps[venue]
                or recent_rest_error
                or recent_rate_limit
            ):
                state = VenueHealthState.DEGRADED
                if self._active_continuity_gaps[venue]:
                    reasons.append("active_continuity_gap")
                if recent_rest_error:
                    reasons.append("recent_rest_error")
                if recent_rate_limit:
                    reasons.append("recent_rate_limit")
            else:
                state = VenueHealthState.HEALTHY
        return VenueHealth(
            venue=venue,
            state=state,
            connected=self._connected[venue],
            last_trade_time=max((item.trade_time for item in trades), default=None),
            last_closed_candle_time=max(
                (item.close_time for item in candles), default=None
            ),
            last_orderbook_time=max(
                (item.exchange_time for item in books), default=None
            ),
            rest_errors=self._rest_errors[venue],
            websocket_reconnects=self._reconnects[venue],
            continuity_gaps=self._continuity_gaps[venue],
            rate_limit_events=self._rate_limits[venue],
            clock_anomalies=self._clock_anomalies[venue],
            active_continuity_gap=self._active_continuity_gaps[venue],
            last_rest_error_at=self._last_rest_error_at[venue],
            last_rate_limit_at=self._last_rate_limit_at[venue],
            recent_rest_error=recent_rest_error,
            recent_rate_limit=recent_rate_limit,
            recent_error_window_seconds=int(
                RECENT_PROVIDER_ERROR_WINDOW.total_seconds()
            ),
            health_policy_version=VENUE_HEALTH_POLICY_VERSION,
            reasons=tuple(reasons),
        )

    def research_metrics(self, symbol: Symbol) -> CrossExchangeResearchMetrics:
        return self._metrics[symbol].result(symbol)

    def _observation(
        self,
        venue: ExchangeVenue,
        symbol: Symbol,
        as_of: datetime,
        *,
        allow_future_tolerance: bool = False,
    ) -> VenueObservation:
        key = (venue, symbol)
        trade = self._trades.get(key)
        candle = self._candles.get(key)
        book = self._books.get(key)
        cutoff = as_of + (
            timedelta(seconds=float(self.config.future_tolerance_seconds))
            if allow_future_tolerance
            else timedelta(0)
        )
        visible_trade = trade if trade is not None and trade.trade_time <= cutoff else None
        visible_candle = (
            candle if candle is not None and candle.event_time <= cutoff else None
        )
        visible_book = book if book is not None and book.exchange_time <= cutoff else None
        candidates = [
            item
            for item in (visible_trade, visible_candle, visible_book)
            if item is not None
        ]
        latest_time = max((_event_time(item) for item in candidates), default=None)
        health = self.health(venue, as_of=None if allow_future_tolerance else as_of).state
        price = (
            visible_book.mid
            if visible_book is not None and visible_book.mid is not None
            else visible_trade.price
            if visible_trade is not None
            else visible_candle.close
            if visible_candle is not None
            else None
        )
        source_payload = [item.model_dump(mode="json") for item in candidates]
        return VenueObservation(
            venue=venue,
            available=price is not None,
            price=price,
            best_bid=visible_book.best_bid if visible_book is not None else None,
            best_ask=visible_book.best_ask if visible_book is not None else None,
            spread_bps=visible_book.spread_bps if visible_book is not None else None,
            base_volume=visible_candle.base_volume if visible_candle is not None else None,
            quote_volume=visible_candle.quote_volume if visible_candle is not None else None,
            bid_depth_quote=visible_book.bid_depth_quote if visible_book is not None else None,
            ask_depth_quote=visible_book.ask_depth_quote if visible_book is not None else None,
            total_depth_quote=visible_book.total_depth_quote if visible_book is not None else None,
            imbalance=visible_book.imbalance if visible_book is not None else None,
            event_time=latest_time,
            freshness_seconds=(
                Decimal(str(max(0.0, (as_of - latest_time).total_seconds())))
                if latest_time is not None
                else None
            ),
            health=health,
            source_identity=fingerprint(source_payload) if source_payload else None,
        )

    def _record_trade_id(
        self, key: tuple[ExchangeVenue, Symbol], trade_id: str
    ) -> bool:
        queue = self._trade_ids.setdefault(key, deque())
        values = self._trade_id_sets.setdefault(key, set())
        if trade_id in values:
            return False
        queue.append(trade_id)
        values.add(trade_id)
        while len(queue) > self.config.audit_max_entries:
            values.remove(queue.popleft())
        return True


def calculate_cross_exchange_snapshot(
    *,
    symbol: Symbol,
    as_of: datetime,
    observations: dict[ExchangeVenue, VenueObservation],
    config: MultiExchangeConfig,
) -> CrossExchangeSnapshot:
    binance = observations[ExchangeVenue.BINANCE]
    bybit = observations[ExchangeVenue.BYBIT]
    available = [item for item in (binance, bybit) if item.available]
    price_difference = (
        abs(binance.price - bybit.price)
        if binance.price is not None and bybit.price is not None
        else None
    )
    divergence = (
        symmetric_divergence_bps(binance.price, bybit.price)
        if binance.price is not None and bybit.price is not None
        else None
    )
    sanity_failure = bool(
        binance.price is not None
        and bybit.price is not None
        and max(binance.price, bybit.price) / min(binance.price, bybit.price)
        >= config.price_sanity_ratio
    )
    stale = any(
        item.health in {VenueHealthState.STALE, VenueHealthState.DISCONNECTED}
        for item in available
    )
    if len(available) < 2:
        consensus = ConsensusState.INSUFFICIENT_DATA
        anomaly = AnomalyState.MISSING_VENUE
    elif sanity_failure:
        consensus = ConsensusState.VENUE_SPECIFIC_ANOMALY
        anomaly = AnomalyState.PRICE_SANITY_FAILURE
    elif stale:
        consensus = ConsensusState.STALE
        anomaly = AnomalyState.STALE_VENUE
    elif divergence is not None and divergence >= config.significant_divergence_bps:
        consensus = ConsensusState.SIGNIFICANT_DIVERGENCE
        anomaly = AnomalyState.NONE
    elif divergence is not None and divergence >= config.minor_divergence_bps:
        consensus = ConsensusState.MINOR_DIVERGENCE
        anomaly = AnomalyState.NONE
    else:
        consensus = ConsensusState.NORMAL
        anomaly = AnomalyState.NONE
    reference = binance.price if binance.available else bybit.price
    reference_method = (
        "primary_venue_binance_no_averaging"
        if binance.available
        else "bybit_fallback_no_averaging"
        if bybit.available
        else "unavailable"
    )
    spread_difference = _difference(binance.spread_bps, bybit.spread_bps)
    volume_ratio = _ratio(binance.quote_volume, bybit.quote_volume)
    depth_ratio = _ratio(binance.total_depth_quote, bybit.total_depth_quote)
    liquidity_ratio = depth_ratio
    freshness_difference = _difference(
        binance.freshness_seconds, bybit.freshness_seconds
    )
    source_fingerprints = {
        venue: item.source_identity
        for venue, item in observations.items()
        if item.source_identity is not None
    }
    semantic = {
        "snapshot_version": "cross-exchange-snapshot-v1",
        "config_version": config.version,
        "config_fingerprint": config.config_fingerprint,
        "as_of": as_of,
        "symbol": symbol,
        "venues": observations,
        "reference_mid": reference,
        "reference_method": reference_method,
        "reference_source_count": len(available),
        "absolute_price_difference": price_difference,
        "price_divergence_bps": divergence,
        "spread_difference_bps": spread_difference,
        "relative_quote_volume": volume_ratio,
        "liquidity_ratio": liquidity_ratio,
        "depth_ratio": depth_ratio,
        "freshness_difference_seconds": freshness_difference,
        "venue_count": len(available),
        "consensus_state": consensus,
        "anomaly_state": anomaly,
        "source_fingerprints": source_fingerprints,
    }
    return CrossExchangeSnapshot(
        **semantic,
        snapshot_fingerprint=fingerprint(semantic),
    )


def _event_time(event: VenueMarketEvent) -> datetime:
    if isinstance(event, VenueTrade):
        return event.trade_time
    if isinstance(event, VenueCandle):
        return event.event_time
    return event.exchange_time


def _is_recent(
    value: datetime | None,
    *,
    as_of: datetime,
    window: timedelta,
) -> bool:
    if value is None or value > as_of:
        return False
    return as_of - value <= window


def _difference(left: Decimal | None, right: Decimal | None) -> Decimal | None:
    return abs(left - right) if left is not None and right is not None else None


def _ratio(left: Decimal | None, right: Decimal | None) -> Decimal | None:
    return left / right if left is not None and right not in {None, ZERO} else None


def _mean(values: deque[Decimal]) -> Decimal | None:
    return sum(values, ZERO) / len(values) if values else None


def _percentile(values: list[Decimal], percentile: Decimal) -> Decimal | None:
    if not values:
        return None
    index = max(0, ceil(len(values) * float(percentile)) - 1)
    return values[index]
