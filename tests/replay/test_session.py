from __future__ import annotations

from decimal import Decimal

import pytest

from monster.market.models import Symbol
from monster.paper.models import ClosePaperOrder, OpenPaperOrder
from monster.paper.errors import PaperValidationError
from monster.replay.models import ReplayStatus
from tests.replay.helpers import make_replay_config, make_replay_session


async def test_replay_is_deterministic_for_same_dataset_config_and_seed() -> None:
    config = make_replay_config(minutes=5, seed=42)
    first = await make_replay_session(config)
    second = await make_replay_session(config)

    first_open = await first.open_long(
        OpenPaperOrder(command_id="same-open", symbol=Symbol.BTC_USDT, notional_rub=100)
    )
    second_open = await second.open_long(
        OpenPaperOrder(command_id="same-open", symbol=Symbol.BTC_USDT, notional_rub=100)
    )
    await first.advance()
    await second.advance()
    await first.close(
        ClosePaperOrder(command_id="same-close", position_id=first_open.position_id, fraction=1)
    )
    await second.close(
        ClosePaperOrder(command_id="same-close", position_id=second_open.position_id, fraction=1)
    )

    first_result = await first.fast()
    second_result = await second.fast()

    assert first_result.session == second_result.session
    assert first_result.integrity == second_result.integrity
    assert first_result.account == second_result.account
    assert first_result.metrics == second_result.metrics
    assert first_result.last_step == second_result.last_step
    assert first_result.top_scanner_observations == second_result.top_scanner_observations


async def test_each_replay_session_has_a_separate_account() -> None:
    config = make_replay_config(minutes=2)
    first = await make_replay_session(
        config, session_id="00000000-0000-0000-0000-000000000001"
    )
    second = await make_replay_session(
        config, session_id="00000000-0000-0000-0000-000000000002"
    )

    await first.open_long(
        OpenPaperOrder(command_id="manual-open", symbol=Symbol.BTC_USDT, notional_rub=100)
    )

    assert (await first.account()).cash_balance < Decimal("1000")
    assert (await second.account()).cash_balance == Decimal("1000")
    assert (await first.account()).account_id != (await second.account()).account_id


async def test_manual_open_advance_close_produces_pnl_and_metrics() -> None:
    config = make_replay_config(minutes=3)
    replay = await make_replay_session(config)
    opened = await replay.open_long(
        OpenPaperOrder(command_id="open", symbol=Symbol.BTC_USDT, notional_rub=100)
    )
    await replay.advance()
    closed = await replay.close(
        ClosePaperOrder(command_id="close", position_id=opened.position_id, fraction=1)
    )
    await replay.fast()
    metrics = await replay.metrics()
    account = await replay.account()

    assert opened.execution_data_source == "HISTORICAL_APPROX_EXECUTION"
    assert closed.execution_data_source == "HISTORICAL_APPROX_EXECUTION"
    assert metrics.number_of_trades == 1
    assert metrics.win_count + metrics.loss_count <= 1
    assert metrics.fees > 0
    assert metrics.exposure_time.total_seconds() == 60
    assert metrics.net_pnl == account.equity - config.starting_balance_rub
    assert replay.status is ReplayStatus.COMPLETED


async def test_metrics_ignore_unexecuted_scanner_observations_and_warmup() -> None:
    replay = await make_replay_session(make_replay_config(minutes=2))

    assert replay.features()[0].features is not None
    await replay.fast()
    metrics = await replay.metrics()

    assert metrics.number_of_trades == 0
    assert metrics.fees == 0
    assert metrics.exposure_time.total_seconds() == 0
    assert metrics.net_pnl == 0


async def test_step_mode_stops_after_one_market_minute() -> None:
    config = make_replay_config(minutes=3)
    replay = await make_replay_session(config)

    step = await replay.advance()

    assert step.step_number == 1
    assert replay.current_time == config.start_time + config.step
    assert replay.status is ReplayStatus.RUNNING


async def test_completed_replay_is_read_only() -> None:
    replay = await make_replay_session(make_replay_config(minutes=1))
    await replay.fast()

    with pytest.raises(PaperValidationError, match="read-only"):
        await replay.open_long(
            OpenPaperOrder(command_id="late", symbol=Symbol.BTC_USDT, notional_rub=10)
        )
