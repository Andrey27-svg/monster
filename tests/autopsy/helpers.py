from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.autopsy.models import AnalysisMode, AutopsyInput, TradeRecord, TradeThesisSnapshot
from monster.common.fingerprint import fingerprint
from monster.intelligence.models import (
    AffectedScope, ClaimCategory, EventStatus, ExternalEvent, PrimarySourceStatus,
)
from monster.market.models import Candle, Symbol, Timeframe
from monster.paper.models import PaperAction, PaperFill, PositionState, PositionStatus


START = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)
ENTRY = START + timedelta(minutes=60)
EXIT = START + timedelta(minutes=90)


def candles(*, pattern: str = "flat") -> dict[Symbol, tuple[Candle, ...]]:
    result = {}
    for symbol in Symbol:
        price = Decimal("100")
        values = []
        for index in range(121):
            opened = START + timedelta(minutes=index)
            change = Decimal("0.00005")
            if pattern == "systemic" and index >= 62:
                change = Decimal("-0.001")
            if pattern == "asset" and symbol is Symbol.SOL_USDT and index >= 66:
                change = Decimal("-0.002")
            if pattern == "late" and symbol is Symbol.SOL_USDT and 45 <= index < 60:
                change = Decimal("0.0007")
            if pattern == "late" and symbol is Symbol.SOL_USDT and index >= 61:
                change = Decimal("-0.001")
            if pattern == "small_loss" and symbol is Symbol.SOL_USDT and index >= 61:
                change = Decimal("-0.00005")
            opened_price = price
            price *= Decimal("1") + change
            high = max(opened_price, price) * Decimal("1.0002")
            low = min(opened_price, price) * Decimal("0.9998")
            close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
            values.append(Candle(
                symbol=symbol, timeframe=Timeframe.ONE_MINUTE, open_time=opened,
                close_time=close_time, open=opened_price, high=high, low=low, close=price,
                volume=Decimal("100"), quote_volume=price * 100, number_of_trades=10,
                is_closed=True, source="binance_rest_history", event_time=close_time,
                received_at=close_time,
            ))
        result[symbol] = tuple(values)
    return result


def fill(action: PaperAction, timestamp: datetime, price: str, *, fee: str = "0.1") -> PaperFill:
    return PaperFill(
        transaction_id=f"tx-{action}-{timestamp.minute}", command_id=f"cmd-{action}-{timestamp.minute}",
        account_id="account", position_id="trade-1", timestamp=timestamp, action=action,
        symbol=Symbol.SOL_USDT, market_price_usdt=Decimal(price), execution_price_usdt=Decimal(price),
        rub_per_usdt=Decimal("1"), spread_cost_rub=Decimal("0.05"),
        slippage_cost_rub=Decimal("0.05"), fee_rub=Decimal(fee), quantity=Decimal("1"),
        balance_before=Decimal("1000"), balance_after=Decimal("1000"), realized_pnl_rub=Decimal("0"),
        execution_data_source="HISTORICAL_APPROX_EXECUTION",
    )


def input_value(
    *,
    pattern: str = "flat",
    gross: str = "-1",
    fees: str = "0.2",
    events: tuple[ExternalEvent, ...] = (),
    mode: AnalysisMode = AnalysisMode.MARKET_ONLY,
    cross=(),
    gaps=(),
) -> AutopsyInput:
    gross_value = Decimal(gross)
    fees_value = Decimal(fees)
    open_fill = fill(PaperAction.OPEN_LONG, ENTRY, "100", fee=str(fees_value / 2))
    close_fill = fill(PaperAction.CLOSE, EXIT, str(100 + gross_value), fee=str(fees_value / 2))
    position = PositionState(
        position_id="trade-1", account_id="account", thesis_id="thesis", symbol=Symbol.SOL_USDT,
        opened_at=ENTRY, average_entry_price=Decimal("100"), quantity=Decimal("0"),
        initial_notional=Decimal("100"), current_notional=Decimal("0"), realized_pnl=gross_value,
        fees_paid=fees_value, status=PositionStatus.CLOSED, closed_at=EXIT,
    )
    trade_payload = {"position": position, "fills": (open_fill, close_fill)}
    trade = TradeRecord(
        trade_id="trade-1", account_id="account", position=position, fills=(open_fill, close_fill),
        entry_time=ENTRY, exit_time=EXIT, entry_price=Decimal("100"),
        exit_price=Decimal(str(100 + gross_value)), gross_pnl_rub=gross_value,
        fees_rub=fees_value, net_pnl_rub=gross_value - fees_value,
        exit_reason="MAX_HOLD", fingerprint=fingerprint(trade_payload),
    )
    thesis = TradeThesisSnapshot(
        decision_id="decision", thesis_id="thesis", decision_reason_codes=("valid_setup",),
        risk_status="APPROVED", stop_reference=Decimal("98"), partial_target=Decimal("102"),
        full_target=Decimal("104"), max_holding_seconds=3600, fingerprint=fingerprint("thesis"),
    )
    market = candles(pattern=pattern)
    return AutopsyInput(
        trade=trade, candles_by_symbol=market, thesis=thesis, external_events=events,
        intelligence_snapshot_fingerprint=fingerprint(events) if events else None,
        external_coverage_complete=bool(events), external_coverage_notes=(), cross_exchange=tuple(cross),
        unresolved_market_gaps=tuple(gaps), market_data_fingerprint=fingerprint(market),
        analysis_mode=mode, analysis_started_at=datetime(2026, 8, 11, tzinfo=UTC),
    )


def event(*, observed: datetime, published: datetime, confirmations: int = 2, spread: int = 2, event_id: str = "event-1") -> ExternalEvent:
    payload = {"event": event_id, "observed": observed}
    return ExternalEvent(
        event_id=event_id, event_family_id="family", event_type=ClaimCategory.SECURITY_INCIDENT,
        event_time=published, first_known_publication_time=published,
        first_seen_by_monster=observed, affected_entities=("ASSET:SOL",),
        affected_symbols=("SOL/USDT",), affected_scope=AffectedScope.ASSET,
        source_cluster_id="cluster", primary_source_document_id="document",
        primary_source_status=PrimarySourceStatus.PRIMARY_CONFIRMED,
        independent_confirmation_count=confirmations, spread_count=spread,
        initial_status=EventStatus.CONFIRMED, claim_ids=("claim",),
        fingerprint=fingerprint(payload), created_at=observed,
    )
