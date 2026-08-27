from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.autopsy.models import (
    AnalysisMode,
    AutopsyInput,
    TradeRecord,
    TradeThesisSnapshot,
)
from monster.autopsy.protocol import CausalProtocolConfig
from monster.common.fingerprint import fingerprint
from monster.decision.repository import DecisionRepository
from monster.intelligence.service import IntelligenceService
from monster.market.models import Symbol, Timeframe
from monster.paper.models import PaperAction, PositionStatus
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.decision import SQLAlchemyDecisionRepository
from monster.storage.models import DecisionAuditRow, PaperPositionRow
from monster.storage.multiexchange import SQLAlchemyCrossExchangeSnapshotRepository
from monster.storage.paper import SQLAlchemyPaperRepository, _position
from monster.storage.regime import SQLAlchemyRegimeShockRepository


class SavedTradeAutopsyLoader:
    """Bounded reader for completed saved trades; never invokes trading services."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        account_id: str,
        candle_source: str = "binance_rest_history",
        intelligence: IntelligenceService | None = None,
        config: CausalProtocolConfig | None = None,
    ) -> None:
        self.sessions = sessions
        self.account_id = account_id
        self.candle_source = candle_source
        self.intelligence = intelligence
        self.config = config or CausalProtocolConfig()
        self.paper = SQLAlchemyPaperRepository(sessions, account_id=account_id)
        self.candles = SQLAlchemyCandleRepository(sessions)
        self.decisions: DecisionRepository = SQLAlchemyDecisionRepository(sessions)
        self.regime = SQLAlchemyRegimeShockRepository(sessions)
        self.cross = SQLAlchemyCrossExchangeSnapshotRepository(sessions)

    async def list_closed_positions(self, *, limit: int, trade_id: str | None = None):
        if not 1 <= limit <= self.config.max_trades_per_run:
            raise ValueError("saved-trade range exceeds configured bound")
        query = select(PaperPositionRow).where(
            PaperPositionRow.account_id == self.account_id,
            PaperPositionRow.status == PositionStatus.CLOSED.value,
        )
        if trade_id is not None:
            query = query.where(PaperPositionRow.position_id == trade_id)
        query = query.order_by(PaperPositionRow.opened_at, PaperPositionRow.position_id).limit(limit)
        async with self.sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_position(row) for row in rows]

    async def load(
        self,
        position,
        *,
        mode: AnalysisMode,
        analysis_started_at: datetime,
    ) -> AutopsyInput:
        if position.closed_at is None:
            raise ValueError("autopsy requires closed position")
        all_fills = await self.paper.list_fills()
        fills = tuple(item for item in all_fills if item.position_id == position.position_id)
        opens = [item for item in fills if item.action is PaperAction.OPEN_LONG]
        closes = [item for item in fills if item.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE}]
        if not opens or not closes:
            raise ValueError("completed trade fills are incomplete")
        entry = min(opens, key=lambda item: item.timestamp)
        exit_fill = max(closes, key=lambda item: item.timestamp)
        close_quantity = sum((item.quantity for item in closes), Decimal("0"))
        exit_price = sum((item.execution_price_usdt * item.quantity for item in closes), Decimal("0")) / close_quantity
        close_decision = await self._decision(position.position_id, "CLOSE")
        open_decision = await self._decision(position.position_id, "OPEN_LONG")
        exit_reason = ",".join(close_decision.decision.reason_codes) if close_decision else exit_fill.action.value
        trade_payload = {
            "position": position,
            "fills": fills,
            "entry": entry.timestamp,
            "exit": exit_fill.timestamp,
        }
        trade = TradeRecord(
            trade_id=position.position_id,
            account_id=position.account_id,
            position=position,
            fills=fills,
            entry_time=entry.timestamp,
            exit_time=exit_fill.timestamp,
            entry_price=entry.execution_price_usdt,
            exit_price=exit_price,
            gross_pnl_rub=position.realized_pnl,
            fees_rub=position.fees_paid,
            net_pnl_rub=position.realized_pnl - position.fees_paid,
            exit_reason=exit_reason,
            fingerprint=fingerprint(trade_payload),
        )
        thesis = self._thesis(open_decision, entry.execution_price_usdt)
        start = trade.entry_time - timedelta(minutes=self.config.pre_entry_minutes)
        end = trade.exit_time + timedelta(minutes=self.config.post_exit_minutes + 1)
        rows = await self.candles.get_multi_range(
            list(Symbol), Timeframe.ONE_MINUTE,
            start_time=start, end_time=end, source=self.candle_source,
        )
        by_symbol = {
            symbol: tuple(item for item in rows if item.symbol is symbol)
            for symbol in Symbol
        }
        gaps = self._gaps(by_symbol.get(trade.symbol, ()), start, end)
        market_fingerprint = fingerprint({
            "source": self.candle_source,
            "candles": [
                (item.symbol.value, item.open_time, str(item.open), str(item.high), str(item.low), str(item.close), item.source)
                for item in rows
            ],
        })
        regime = tuple(await self.regime.history(
            start_time=trade.entry_time - timedelta(minutes=5),
            end_time=trade.exit_time + timedelta(minutes=1), limit=1000,
        ))
        cross = tuple(await self.cross.history(
            symbol=trade.symbol, start_time=trade.entry_time,
            end_time=trade.exit_time, limit=1000,
        ))
        events = ()
        snapshot_fingerprint = None
        coverage_complete = False
        coverage_notes = ["HISTORICAL_PHASE8_SOURCE_COVERAGE_INCOMPLETE"]
        if mode is not AnalysisMode.MARKET_ONLY and self.intelligence is not None:
            snapshot = await self.intelligence.snapshot(as_of=trade.exit_time, mode=mode.historical_mode)
            events = snapshot.events
            snapshot_fingerprint = snapshot.fingerprint
            coverage_notes.append("AVAILABLE_SOURCE_SET_IS_NOT_COMPREHENSIVE")
        return AutopsyInput(
            trade=trade,
            candles_by_symbol=by_symbol,
            thesis=thesis,
            external_events=events,
            intelligence_snapshot_fingerprint=snapshot_fingerprint,
            external_coverage_complete=coverage_complete,
            external_coverage_notes=tuple(coverage_notes),
            regime_observations=regime,
            cross_exchange=cross,
            unresolved_market_gaps=gaps,
            market_data_fingerprint=market_fingerprint,
            analysis_mode=mode,
            analysis_started_at=analysis_started_at.astimezone(UTC),
        )

    async def _decision(self, position_id: str, action: str):
        query = (
            select(DecisionAuditRow.decision_id)
            .where(
                DecisionAuditRow.account_id == self.account_id,
                DecisionAuditRow.position_id == position_id,
                DecisionAuditRow.action == action,
            )
            .order_by(DecisionAuditRow.as_of)
            .limit(1 if action == "OPEN_LONG" else 1000)
        )
        async with self.sessions() as session:
            ids = list((await session.scalars(query)).all())
        if not ids:
            return None
        decision_id = ids[0] if action == "OPEN_LONG" else ids[-1]
        return await self.decisions.get(self.account_id, decision_id)

    @staticmethod
    def _thesis(record, entry_price: Decimal) -> TradeThesisSnapshot:
        if record is None:
            payload = {"missing": "DECISION_AUDIT_UNAVAILABLE", "entry": str(entry_price)}
            return TradeThesisSnapshot(missing_fields=("DECISION_AUDIT_UNAVAILABLE",), fingerprint=fingerprint(payload))
        decision = record.decision
        stop = decision.stop_reference
        partial = entry_price + (entry_price - stop) if stop is not None else None
        payload = {
            "decision": decision.decision_id,
            "input": decision.input_fingerprint,
            "risk": record.risk_status,
        }
        return TradeThesisSnapshot(
            decision_id=decision.decision_id,
            thesis_id=decision.thesis_id,
            decision_reason_codes=decision.reason_codes,
            scanner_score=float(decision.input_snapshot.scan_result.score) if decision.input_snapshot.scan_result.score is not None else None,
            feature_snapshot=decision.input_snapshot.feature_snapshot,
            risk_status=record.risk_status,
            stop_reference=stop,
            partial_target=partial,
            full_target=decision.take_profit_reference,
            max_holding_seconds=int(decision.max_holding_period.total_seconds()) if decision.max_holding_period else None,
            fingerprint=fingerprint(payload),
        )

    @staticmethod
    def _gaps(candles, start, end):
        values = sorted({item.open_time for item in candles})
        if not values:
            return ("TRADE_SYMBOL_CANDLES_UNAVAILABLE",)
        gaps = []
        for left, right in zip(values, values[1:]):
            if right - left > timedelta(minutes=1):
                gaps.append(f"{left.isoformat()}..{right.isoformat()}")
        return tuple(gaps)
