from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from monster.market.models import Symbol
from monster.paper.models import PositionStatus
from monster.paper.repository import PaperRepository
from monster.paper.service import PaperExchange
from monster.replay.session import ReplaySession
from monster.risk.models import (
    ExposureSnapshot,
    ReservationStatus,
    RiskAllocation,
    RiskPortfolioSnapshot,
    RiskPosition,
)


ZERO = Decimal("0")


class PaperRiskPortfolioProvider:
    def __init__(
        self,
        exchange: PaperExchange,
        repository: PaperRepository,
        *,
        time_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._exchange = exchange
        self._repository = repository
        self._time_provider = time_provider or (lambda: datetime.now(UTC))

    async def snapshot(self) -> RiskPortfolioSnapshot:
        now = self._time_provider().astimezone(UTC)
        account = await self._exchange.account()
        base_account = await self._repository.get_account()
        positions = await self._exchange.positions()
        fills = await self._repository.list_fills()
        daily_net = sum(
            (
                fill.realized_pnl_rub - fill.fee_rub
                for fill in fills
                if fill.timestamp.astimezone(UTC).date() == now.date()
                and fill.filled_quantity is not None
                and fill.filled_quantity > ZERO
            ),
            ZERO,
        )
        return RiskPortfolioSnapshot(
            account_id=account.account_id,
            as_of=now,
            account_updated_at=base_account.updated_at,
            equity=account.equity,
            cash=account.cash_balance,
            realized_pnl=account.realized_pnl,
            total_fees=account.total_fees,
            daily_net_pnl=daily_net,
            positions=tuple(
                RiskPosition(
                    position_id=position.position_id,
                    thesis_id=position.thesis_id,
                    symbol=position.symbol,
                    notional_rub=position.current_notional,
                    quantity=position.quantity,
                )
                for position in positions
                if position.status is PositionStatus.OPEN
            ),
        )


class ReplayRiskPortfolioProvider:
    def __init__(self, replay: ReplaySession) -> None:
        self._replay = replay

    async def snapshot(self) -> RiskPortfolioSnapshot:
        now = self._replay.current_time
        account = await self._replay.account()
        base_account = await self._replay.repository.get_account()
        positions = await self._replay.positions()
        fills = await self._replay.repository.list_fills()
        daily_net = sum(
            (
                fill.realized_pnl_rub - fill.fee_rub
                for fill in fills
                if fill.timestamp.date() == now.date()
                and fill.filled_quantity is not None
                and fill.filled_quantity > ZERO
            ),
            ZERO,
        )
        risk_positions = []
        for position in positions:
            if position.status is not PositionStatus.OPEN:
                continue
            price = self._replay.current_price(position.symbol)
            notional = price * position.quantity * self._replay.config.rub_per_usdt
            risk_positions.append(
                RiskPosition(
                    position_id=position.position_id,
                    thesis_id=position.thesis_id,
                    symbol=position.symbol,
                    notional_rub=notional,
                    quantity=position.quantity,
                )
            )
        return RiskPortfolioSnapshot(
            account_id=account.account_id,
            as_of=now,
            account_updated_at=base_account.updated_at,
            equity=account.equity,
            cash=account.cash_balance,
            realized_pnl=account.realized_pnl,
            total_fees=account.total_fees,
            daily_net_pnl=daily_net,
            positions=tuple(risk_positions),
        )


def cluster_for(symbol: Symbol, clusters: Mapping[str, Sequence[Symbol]]) -> str:
    for name, symbols in clusters.items():
        if symbol in symbols:
            return name
    return f"unclustered:{symbol.value}"


def build_exposure_snapshot(
    portfolio: RiskPortfolioSnapshot,
    allocations: Sequence[RiskAllocation],
    clusters: Mapping[str, Sequence[Symbol]],
) -> ExposureSnapshot:
    per_symbol: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    per_thesis: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    per_thesis_risk: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    per_cluster: defaultdict[str, Decimal] = defaultdict(lambda: ZERO)
    open_positions = {position.position_id: position for position in portfolio.positions}
    executed_by_position = {
        allocation.position_id: allocation
        for allocation in allocations
        if allocation.reservation_status is ReservationStatus.EXECUTED
        and allocation.position_id in open_positions
    }

    total_open = ZERO
    for position in portfolio.positions:
        thesis_key = position.thesis_id or f"unattributed:{position.position_id}"
        cluster = cluster_for(position.symbol, clusters)
        total_open += position.notional_rub
        per_symbol[position.symbol.value] += position.notional_rub
        per_thesis[thesis_key] += position.notional_rub
        per_cluster[cluster] += position.notional_rub
        allocation = executed_by_position.get(position.position_id)
        if allocation is None or allocation.approved_notional_rub <= ZERO:
            per_thesis_risk[thesis_key] += position.notional_rub
        else:
            # Conservative MVP rule: market-price changes and execution costs must not
            # recreate thesis risk capacity while the approved position remains open.
            per_thesis_risk[thesis_key] += allocation.approved_risk_rub

    reserved_total = ZERO
    active_reservations = 0
    for allocation in allocations:
        if allocation.reservation_status is not ReservationStatus.RESERVED:
            continue
        active_reservations += 1
        reserved_total += allocation.approved_notional_rub
        cluster = cluster_for(allocation.symbol, clusters)
        per_symbol[allocation.symbol.value] += allocation.approved_notional_rub
        per_thesis[allocation.thesis_id] += allocation.approved_notional_rub
        per_thesis_risk[allocation.thesis_id] += allocation.approved_risk_rub
        per_cluster[cluster] += allocation.approved_notional_rub

    return ExposureSnapshot(
        total_gross_exposure_rub=total_open + reserved_total,
        active_reserved_notional_rub=reserved_total,
        open_risk_rub=sum(per_thesis_risk.values(), ZERO),
        per_symbol_exposure_rub=dict(per_symbol),
        per_thesis_exposure_rub=dict(per_thesis),
        per_thesis_open_risk_rub=dict(per_thesis_risk),
        per_cluster_exposure_rub=dict(per_cluster),
        open_positions=len(portfolio.positions),
        active_reservations=active_reservations,
    )
