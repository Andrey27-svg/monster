from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.challenge_tape.builder import ChallengeTapeBuilder, TapeBuildSpec
from monster.decision.policy import BaselineDecisionPolicy
from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol, Timeframe
from monster.replay.models import ReplayConfig
from monster.replay.source import InMemoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService


EVALUATION_START = datetime(2026, 7, 2, 12, 0, tzinfo=UTC)
SYMBOLS = (Symbol.BTC_USDT, Symbol.SOL_USDT)


def config() -> ReplayConfig:
    return ReplayConfig(
        start_time=EVALUATION_START,
        end_time=EVALUATION_START + timedelta(minutes=6),
        symbols=SYMBOLS,
        warmup_candles=61,
        seed=2201,
        source="synthetic-challenge-tape-v1",
    )


def candles(*, future_bump: Decimal = Decimal("0"), visible_bump: Decimal = Decimal("0")):
    value = config()
    result: dict[Symbol, list[Candle]] = {}
    for symbol_index, symbol in enumerate(SYMBOLS):
        price = Decimal("96") + Decimal(symbol_index * 20)
        items = []
        for index in range(value.warmup_candles + 6):
            price += Decimal("0.42") if index % 2 == 0 else Decimal("-0.28")
            close = price
            if symbol is Symbol.SOL_USDT and index == 20:
                close += visible_bump
            if symbol is Symbol.SOL_USDT and index == value.warmup_candles + 5:
                close += future_bump
            opened = value.warmup_start + timedelta(minutes=index)
            close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
            volume = Decimal("100") + Decimal(index % 5)
            if index >= value.warmup_candles:
                volume = Decimal("500") + Decimal(index)
            items.append(Candle(
                symbol=symbol, timeframe=Timeframe.ONE_MINUTE,
                open_time=opened, close_time=close_time,
                open=close - Decimal("0.10"), high=close + Decimal("0.55"),
                low=close - Decimal("0.55"), close=close, volume=volume,
                quote_volume=volume * close, number_of_trades=100 + index,
                is_closed=True, source=value.source, event_time=close_time, received_at=close_time,
            ))
        result[symbol] = items
    return result


def spec(*, symbols=SYMBOLS) -> TapeBuildSpec:
    value = config()
    return TapeBuildSpec(
        start_time=value.warmup_start + timedelta(minutes=1),
        end_time=value.end_time,
        symbols=symbols,
    )


async def builder(*, values=None) -> ChallengeTapeBuilder:
    value = config()
    dataset = await InMemoryHistoricalMarketDataSource(values or candles()).load(value)
    return ChallengeTapeBuilder(
        dataset=dataset,
        calculator=FeatureCalculator(),
        scanner=ScannerService(OpportunityScorer()),
        policy=BaselineDecisionPolicy(),
    )
