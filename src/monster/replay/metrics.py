from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from monster.paper.models import PaperAction, PaperFill
from monster.replay.models import ReplayMetrics


ZERO = Decimal("0")


def calculate_replay_metrics(
    *,
    starting_equity: Decimal,
    ending_equity: Decimal,
    fees: Decimal,
    fills: list[PaperFill],
    equity_curve: list[Decimal],
    exposure_time: timedelta,
) -> ReplayMetrics:
    exits = [
        fill
        for fill in fills
        if fill.action in {PaperAction.CLOSE, PaperAction.PARTIAL_CLOSE}
        and fill.filled_quantity is not None
        and fill.filled_quantity > ZERO
    ]
    wins = [fill.realized_pnl_rub for fill in exits if fill.realized_pnl_rub > ZERO]
    losses = [fill.realized_pnl_rub for fill in exits if fill.realized_pnl_rub < ZERO]
    peak = equity_curve[0] if equity_curve else starting_equity
    max_drawdown = ZERO
    for equity in equity_curve:
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    return ReplayMetrics(
        starting_equity=starting_equity,
        ending_equity=ending_equity,
        net_pnl=ending_equity - starting_equity,
        fees=fees,
        number_of_trades=len(exits),
        win_count=len(wins),
        loss_count=len(losses),
        max_drawdown=max_drawdown,
        average_win=sum(wins, ZERO) / len(wins) if wins else ZERO,
        average_loss=sum(losses, ZERO) / len(losses) if losses else ZERO,
        exposure_time=exposure_time,
    )
