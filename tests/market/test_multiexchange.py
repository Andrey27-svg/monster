from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.market.history import HistoricalCrossExchangeObserver
from monster.market.models import Candle, Symbol, Timeframe
from monster.market.multiexchange import MultiExchangeMarketIntelligence, calculate_cross_exchange_snapshot
from monster.market.venue import (
    AnomalyState, ConsensusState, ExchangeVenue, MultiExchangeConfig,
    TradeSide, VenueCandle, VenueHealthState, VenueObservation,
    VenueOrderBookLevel, VenueOrderBookSnapshot, VenueTrade,
    symmetric_divergence_bps,
)


NOW = datetime(2026, 8, 11, 5, 0, tzinfo=UTC)


def observation(venue: ExchangeVenue, price: str, *, health: VenueHealthState = VenueHealthState.HEALTHY) -> VenueObservation:
    return VenueObservation(venue=venue, available=True, price=Decimal(price), spread_bps=Decimal("1"), quote_volume=Decimal("1000"), total_depth_quote=Decimal("5000"), event_time=NOW, freshness_seconds=Decimal("0"), health=health, source_identity=venue.value.lower())


def test_symmetric_divergence_and_reference_do_not_average() -> None:
    config = MultiExchangeConfig()
    snapshot = calculate_cross_exchange_snapshot(symbol=Symbol.BTC_USDT, as_of=NOW, observations={ExchangeVenue.BINANCE: observation(ExchangeVenue.BINANCE, "100"), ExchangeVenue.BYBIT: observation(ExchangeVenue.BYBIT, "100.10")}, config=config)
    assert snapshot.price_divergence_bps == symmetric_divergence_bps(Decimal("100"), Decimal("100.10"))
    assert snapshot.reference_mid == Decimal("100")
    assert snapshot.reference_method == "primary_venue_binance_no_averaging"
    assert snapshot.consensus_state is ConsensusState.MINOR_DIVERGENCE


def test_missing_and_sanity_states_are_explicit() -> None:
    config = MultiExchangeConfig(price_sanity_ratio=Decimal("2"))
    missing = VenueObservation(venue=ExchangeVenue.BYBIT, available=False, health=VenueHealthState.DISCONNECTED)
    snapshot = calculate_cross_exchange_snapshot(symbol=Symbol.BTC_USDT, as_of=NOW, observations={ExchangeVenue.BINANCE: observation(ExchangeVenue.BINANCE, "100"), ExchangeVenue.BYBIT: missing}, config=config)
    assert snapshot.consensus_state is ConsensusState.INSUFFICIENT_DATA
    assert snapshot.anomaly_state is AnomalyState.MISSING_VENUE
    sanity = calculate_cross_exchange_snapshot(symbol=Symbol.BTC_USDT, as_of=NOW, observations={ExchangeVenue.BINANCE: observation(ExchangeVenue.BINANCE, "100"), ExchangeVenue.BYBIT: observation(ExchangeVenue.BYBIT, "300")}, config=config)
    assert sanity.anomaly_state is AnomalyState.PRICE_SANITY_FAILURE


def trade(
    venue: ExchangeVenue,
    trade_id: str,
    *,
    at: datetime = NOW,
) -> VenueTrade:
    return VenueTrade(venue=venue, canonical_symbol=Symbol.BTC_USDT, native_symbol="BTCUSDT", trade_id=trade_id, price=Decimal("100"), quantity=Decimal("1"), quote_quantity=Decimal("100"), event_time=at, trade_time=at, received_time=at, taker_side=TradeSide.UNKNOWN, source="test")


def venue_candle(venue: ExchangeVenue, *, at: datetime = NOW) -> VenueCandle:
    return VenueCandle(
        venue=venue,
        canonical_symbol=Symbol.BTC_USDT,
        native_symbol="BTCUSDT",
        open_time=at - timedelta(minutes=1),
        close_time=at - timedelta(milliseconds=1),
        open=100,
        high=101,
        low=99,
        close=100,
        base_volume=1,
        quote_volume=100,
        closed=True,
        source="test",
        event_time=at,
        received_time=at,
    )


def orderbook(
    venue: ExchangeVenue,
    *,
    at: datetime = NOW,
    update_id: int = 1,
) -> VenueOrderBookSnapshot:
    return VenueOrderBookSnapshot(
        venue=venue,
        canonical_symbol=Symbol.BTC_USDT,
        native_symbol="BTCUSDT",
        bids=(VenueOrderBookLevel(price=99, quantity=1),),
        asks=(VenueOrderBookLevel(price=101, quantity=1),),
        update_id=update_id,
        exchange_time=at,
        received_time=at,
        source="test",
    )


def healthy_intelligence(
    venue: ExchangeVenue,
    *,
    at: datetime = NOW,
) -> MultiExchangeMarketIntelligence:
    intelligence = MultiExchangeMarketIntelligence((Symbol.BTC_USDT,))
    intelligence.set_connected(venue, True)
    assert intelligence.ingest(trade(venue, f"trade-{at.timestamp()}", at=at), as_of=at)
    assert intelligence.ingest(venue_candle(venue, at=at), as_of=at)
    assert intelligence.ingest(orderbook(venue, at=at), as_of=at)
    return intelligence


def test_trade_dedup_identity_includes_venue() -> None:
    intelligence = MultiExchangeMarketIntelligence((Symbol.BTC_USDT,))
    assert intelligence.ingest(trade(ExchangeVenue.BINANCE, "1"), as_of=NOW)
    assert intelligence.ingest(trade(ExchangeVenue.BYBIT, "1"), as_of=NOW)
    assert not intelligence.ingest(trade(ExchangeVenue.BINANCE, "1"), as_of=NOW)
    assert intelligence.duplicate_trade_ids == 1


def test_venue_health_is_healthy_from_clean_start() -> None:
    intelligence = healthy_intelligence(ExchangeVenue.BINANCE)

    health = intelligence.health(ExchangeVenue.BINANCE, as_of=NOW)

    assert health.state is VenueHealthState.HEALTHY
    assert health.reasons == ()
    assert health.recent_rest_error is False
    assert health.active_continuity_gap is False


def test_current_disconnect_staleness_and_active_gap_remain_unhealthy() -> None:
    intelligence = healthy_intelligence(ExchangeVenue.BINANCE)

    intelligence.set_connected(ExchangeVenue.BINANCE, False)
    assert (
        intelligence.health(ExchangeVenue.BINANCE, as_of=NOW).state
        is VenueHealthState.DISCONNECTED
    )

    intelligence.set_connected(ExchangeVenue.BINANCE, True)
    assert (
        intelligence.health(
            ExchangeVenue.BINANCE,
            as_of=NOW + timedelta(seconds=16),
        ).state
        is VenueHealthState.STALE
    )

    fresh_at = NOW + timedelta(seconds=16)
    assert intelligence.ingest(
        trade(ExchangeVenue.BINANCE, "fresh", at=fresh_at),
        as_of=fresh_at,
    )
    # A fresh high-frequency stream must not mask a stale observed candle/book.
    assert (
        intelligence.health(ExchangeVenue.BINANCE, as_of=fresh_at).state
        is VenueHealthState.STALE
    )
    assert intelligence.ingest(
        venue_candle(ExchangeVenue.BINANCE, at=fresh_at),
        as_of=fresh_at,
    )
    assert intelligence.ingest(
        orderbook(ExchangeVenue.BINANCE, at=fresh_at, update_id=2),
        as_of=fresh_at,
    )
    intelligence.record_gap(ExchangeVenue.BINANCE)
    health = intelligence.health(ExchangeVenue.BINANCE, as_of=fresh_at)
    assert health.state is VenueHealthState.DEGRADED
    assert health.active_continuity_gap is True
    assert health.reasons == ("active_continuity_gap",)


def test_recent_provider_failure_degrades_connected_fresh_venue() -> None:
    intelligence = healthy_intelligence(ExchangeVenue.BYBIT)
    intelligence.set_provider_counters(
        ExchangeVenue.BYBIT,
        reconnects=1,
        rest_errors=1,
        rate_limits=0,
        observed_at=NOW,
    )

    health = intelligence.health(ExchangeVenue.BYBIT, as_of=NOW)

    assert health.state is VenueHealthState.DEGRADED
    assert health.recent_rest_error is True
    assert health.reasons == ("recent_rest_error",)


def test_recovered_venue_is_healthy_without_erasing_lifetime_counters() -> None:
    intelligence = healthy_intelligence(ExchangeVenue.BINANCE)
    intelligence.set_provider_counters(
        ExchangeVenue.BINANCE,
        reconnects=204,
        rest_errors=2330,
        rate_limits=7,
        observed_at=NOW,
    )
    recovered_at = NOW + timedelta(seconds=121)
    assert intelligence.ingest(
        trade(ExchangeVenue.BINANCE, "recovered", at=recovered_at),
        as_of=recovered_at,
    )
    assert intelligence.ingest(
        venue_candle(ExchangeVenue.BINANCE, at=recovered_at),
        as_of=recovered_at,
    )
    assert intelligence.ingest(
        orderbook(ExchangeVenue.BINANCE, at=recovered_at, update_id=2),
        as_of=recovered_at,
    )

    health = intelligence.health(ExchangeVenue.BINANCE, as_of=recovered_at)

    assert health.state is VenueHealthState.HEALTHY
    assert health.rest_errors == 2330
    assert health.websocket_reconnects == 204
    assert health.rate_limit_events == 7
    assert health.recent_rest_error is False
    assert health.recent_rate_limit is False
    assert health.last_rest_error_at == NOW
    assert health.reasons == ()


def test_new_failure_after_recovery_degrades_venue_again() -> None:
    recovered_at = NOW + timedelta(seconds=121)
    intelligence = healthy_intelligence(ExchangeVenue.BYBIT, at=recovered_at)
    intelligence.set_provider_counters(
        ExchangeVenue.BYBIT,
        reconnects=204,
        rest_errors=204,
        rate_limits=0,
        observed_at=NOW,
    )
    assert (
        intelligence.health(ExchangeVenue.BYBIT, as_of=recovered_at).state
        is VenueHealthState.HEALTHY
    )

    failed_at = recovered_at + timedelta(seconds=1)
    intelligence.set_provider_counters(
        ExchangeVenue.BYBIT,
        reconnects=205,
        rest_errors=205,
        rate_limits=0,
        observed_at=failed_at,
    )
    health = intelligence.health(ExchangeVenue.BYBIT, as_of=failed_at)

    assert health.state is VenueHealthState.DEGRADED
    assert health.rest_errors == 205
    assert health.websocket_reconnects == 205
    assert health.last_rest_error_at == failed_at


def test_successful_orderbook_snapshot_resolves_only_active_gap() -> None:
    intelligence = healthy_intelligence(ExchangeVenue.BINANCE)
    intelligence.record_gap(ExchangeVenue.BINANCE)

    assert intelligence.ingest(
        orderbook(ExchangeVenue.BINANCE, update_id=2),
        as_of=NOW,
    )
    health = intelligence.health(ExchangeVenue.BINANCE, as_of=NOW)

    assert health.state is VenueHealthState.HEALTHY
    assert health.active_continuity_gap is False
    assert health.continuity_gaps == 1


def candle(open_time: datetime, close: str, source: str) -> Candle:
    value = Decimal(close)
    return Candle(symbol=Symbol.BTC_USDT, timeframe=Timeframe.ONE_MINUTE, open_time=open_time, close_time=open_time + timedelta(minutes=1) - timedelta(milliseconds=1), open=value, high=value, low=value, close=value, volume=Decimal("1"), quote_volume=value, number_of_trades=1, is_closed=True, source=source, event_time=open_time + timedelta(minutes=1) - timedelta(milliseconds=1), received_at=open_time + timedelta(minutes=1))


async def test_historical_shadow_has_no_lookahead() -> None:
    first = NOW - timedelta(minutes=2)
    visible_time = first + timedelta(minutes=1)
    binance = (candle(first, "100", "binance_rest_history"), candle(first + timedelta(minutes=1), "999", "binance_rest_history"))
    bybit = (candle(first, "101", "bybit_rest_history"), candle(first + timedelta(minutes=1), "1", "bybit_rest_history"))
    observer = HistoricalCrossExchangeObserver({ExchangeVenue.BINANCE: {Symbol.BTC_USDT: binance}, ExchangeVenue.BYBIT: {Symbol.BTC_USDT: bybit}})
    snapshot = await observer.snapshot(Symbol.BTC_USDT, as_of=visible_time)
    assert snapshot.venues[ExchangeVenue.BINANCE].price == Decimal("100")
    assert snapshot.venues[ExchangeVenue.BYBIT].price == Decimal("101")


async def test_snapshot_fingerprint_is_deterministic() -> None:
    intelligence = MultiExchangeMarketIntelligence((Symbol.BTC_USDT,))
    intelligence.set_connected(ExchangeVenue.BINANCE, True)
    intelligence.set_connected(ExchangeVenue.BYBIT, True)
    intelligence.ingest(trade(ExchangeVenue.BINANCE, "1"), as_of=NOW)
    intelligence.ingest(trade(ExchangeVenue.BYBIT, "2"), as_of=NOW)
    first = await intelligence.snapshot(Symbol.BTC_USDT, as_of=NOW, persist=False)
    second = await intelligence.snapshot(Symbol.BTC_USDT, as_of=NOW, persist=False)
    assert first.snapshot_fingerprint == second.snapshot_fingerprint
    assert len(intelligence.audit) == 1


async def test_future_live_event_is_excluded_from_historical_snapshot() -> None:
    intelligence = MultiExchangeMarketIntelligence((Symbol.BTC_USDT,))
    future = trade(ExchangeVenue.BINANCE, "future").model_copy(
        update={"event_time": NOW + timedelta(seconds=4), "trade_time": NOW + timedelta(seconds=4)}
    )
    assert intelligence.ingest(future, as_of=NOW)
    snapshot = await intelligence.snapshot(Symbol.BTC_USDT, as_of=NOW, persist=False)
    assert snapshot.venues[ExchangeVenue.BINANCE].available is False
    assert snapshot.venues[ExchangeVenue.BINANCE].price is None


def test_venue_health_retains_last_closed_candle_after_next_forming_update() -> None:
    intelligence = MultiExchangeMarketIntelligence((Symbol.BTC_USDT,))
    intelligence.set_connected(ExchangeVenue.BYBIT, True)
    closed = VenueCandle(
        venue=ExchangeVenue.BYBIT,
        canonical_symbol=Symbol.BTC_USDT,
        native_symbol="BTCUSDT",
        open_time=NOW - timedelta(minutes=1),
        close_time=NOW - timedelta(milliseconds=1),
        open=100,
        high=101,
        low=99,
        close=100,
        base_volume=1,
        quote_volume=100,
        closed=True,
        source="test",
        event_time=NOW,
        received_time=NOW,
    )
    forming = closed.model_copy(
        update={
            "open_time": NOW,
            "close_time": NOW + timedelta(minutes=1) - timedelta(milliseconds=1),
            "closed": False,
            "event_time": NOW + timedelta(seconds=1),
        }
    )
    assert intelligence.ingest(closed, as_of=NOW)
    assert intelligence.ingest(forming, as_of=NOW)
    assert intelligence.health(ExchangeVenue.BYBIT).last_closed_candle_time == closed.close_time
