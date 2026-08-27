from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from monster.features.calculator import FeatureCalculator
from monster.market.models import Candle, Symbol, Timeframe
from monster.replay.models import ReplayConfig
from monster.replay.session import ReplaySession
from monster.replay.source import InMemoryHistoricalMarketDataSource
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService


START = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)


def make_replay_config(
    *,
    symbols: tuple[Symbol, ...] = (Symbol.BTC_USDT,),
    start: datetime = START,
    minutes: int = 5,
    seed: int = 7,
) -> ReplayConfig:
    return ReplayConfig(
        start_time=start,
        end_time=start + timedelta(minutes=minutes),
        symbols=symbols,
        warmup_candles=61,
        seed=seed,
    )


def make_replay_candles(
    config: ReplayConfig,
    *,
    symbol: Symbol = Symbol.BTC_USDT,
    slope: Decimal = Decimal("1"),
) -> list[Candle]:
    total = config.warmup_candles + int(
        (config.end_time - config.start_time) / config.timeframe.duration
    )
    candles = []
    for index in range(total):
        opened = config.warmup_start + timedelta(minutes=index)
        price = Decimal("100") + slope * index
        close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
        candles.append(
            Candle(
                symbol=symbol,
                timeframe=Timeframe.ONE_MINUTE,
                open_time=opened,
                close_time=close_time,
                open=price - Decimal("0.25"),
                high=price + Decimal("1"),
                low=price - Decimal("1"),
                close=price,
                volume=Decimal(index + 1),
                quote_volume=price * Decimal(index + 1),
                number_of_trades=index + 1,
                is_closed=True,
                source=config.source,
                event_time=close_time,
                received_at=close_time,
            )
        )
    return candles


async def make_replay_session(
    config: ReplayConfig,
    candles: dict[Symbol, list[Candle]] | None = None,
    *,
    session_id: str = "00000000-0000-0000-0000-000000000007",
) -> ReplaySession:
    values = candles or {
        symbol: make_replay_candles(config, symbol=symbol)
        for symbol in config.symbols
    }
    lifecycle_time = datetime(2026, 1, 1, tzinfo=UTC)
    return await ReplaySession.create(
        config=config,
        source=InMemoryHistoricalMarketDataSource(values),
        calculator=FeatureCalculator(),
        scanner=ScannerService(OpportunityScorer()),
        replay_session_id=session_id,
        created_at=lifecycle_time,
        wall_time_provider=lambda: lifecycle_time,
    )
