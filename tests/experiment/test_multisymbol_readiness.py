from __future__ import annotations

from datetime import timedelta

from monster.market.models import Symbol
from monster.replay.models import ReplayConfig
from monster.replay.source import ReplayDataset
from tests.replay.helpers import START, make_replay_candles


UNIVERSE = (
    Symbol.BTC_USDT,
    Symbol.ETH_USDT,
    Symbol.SOL_USDT,
    Symbol.BNB_USDT,
    Symbol.XRP_USDT,
    Symbol.DOGE_USDT,
    Symbol.ADA_USDT,
    Symbol.AVAX_USDT,
    Symbol.LINK_USDT,
    Symbol.DOT_USDT,
    Symbol.LTC_USDT,
    Symbol.BCH_USDT,
)


def test_twelve_symbol_dataset_integrity_contract() -> None:
    config = ReplayConfig(
        start_time=START,
        end_time=START + timedelta(minutes=3),
        symbols=UNIVERSE,
        warmup_candles=61,
    )
    candles = {
        symbol: make_replay_candles(config, symbol=symbol)
        for symbol in config.symbols
    }

    dataset = ReplayDataset(config, candles)

    assert dataset.integrity.valid is True
    assert dataset.integrity.issues == ()
    assert dataset.integrity.duplicate_candles == 0
    assert dataset.integrity.gaps == 0
    assert dataset.integrity.evaluation_candle_count == 3 * len(UNIVERSE)
