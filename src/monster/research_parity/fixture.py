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


FIXTURE_START = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
FIXTURE_SESSION_ID = "baseline-parity-v1"


def fixture_config() -> ReplayConfig:
    return ReplayConfig(
        start_time=FIXTURE_START,
        end_time=FIXTURE_START + timedelta(minutes=6),
        symbols=(Symbol.SOL_USDT,),
        warmup_candles=61,
        seed=1701,
        source="synthetic-baseline-parity-v1",
    )


def fixture_candles(config: ReplayConfig) -> list[Candle]:
    total = config.warmup_candles + 6
    closes: list[Decimal] = []
    price = Decimal("96")
    for index in range(total):
        # Alternating pullbacks keep RSI non-extreme while preserving a rising trend.
        price += Decimal("0.42") if index % 2 == 0 else Decimal("-0.28")
        closes.append(price)
    # Evaluation segment: attention/entry, hold, profit, then deterministic final close.
    closes[-6:] = [Decimal("101"), Decimal("102"), Decimal("103"), Decimal("104"), Decimal("105"), Decimal("105")]
    candles = []
    for index, close in enumerate(closes):
        opened = config.warmup_start + timedelta(minutes=index)
        close_time = opened + timedelta(minutes=1) - timedelta(milliseconds=1)
        volume = Decimal("100") + Decimal(index % 5)
        if index >= config.warmup_candles:
            volume = Decimal("500") + Decimal(index)
        candles.append(Candle(
            symbol=Symbol.SOL_USDT,
            timeframe=Timeframe.ONE_MINUTE,
            open_time=opened,
            close_time=close_time,
            open=close - Decimal("0.10"),
            high=close + Decimal("0.55"),
            low=close - Decimal("0.55"),
            close=close,
            volume=volume,
            quote_volume=volume * close,
            number_of_trades=100 + index,
            is_closed=True,
            source=config.source,
            event_time=close_time,
            received_at=close_time,
        ))
    return candles


async def create_fixture_session(
    candles: list[Candle] | None = None,
) -> tuple[ReplaySession, FeatureCalculator, ScannerService]:
    config = fixture_config()
    calculator = FeatureCalculator()
    scanner = ScannerService(OpportunityScorer())
    lifecycle_time = datetime(2026, 1, 1, tzinfo=UTC)
    session = await ReplaySession.create(
        config=config,
        source=InMemoryHistoricalMarketDataSource(
            {Symbol.SOL_USDT: candles if candles is not None else fixture_candles(config)}
        ),
        calculator=calculator,
        scanner=scanner,
        replay_session_id=FIXTURE_SESSION_ID,
        created_at=lifecycle_time,
        wall_time_provider=lambda: lifecycle_time,
    )
    return session, calculator, scanner
