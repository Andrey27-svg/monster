from monster.features.calculator import FeatureCalculator
from monster.features.models import FeatureState
from monster.features.service import FeatureService
from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from tests.features.helpers import make_feature_candles


async def test_bybit_candles_cannot_change_binance_feature_snapshot() -> None:
    repository = InMemoryCandleRepository()
    candles = make_feature_candles(61, symbol=Symbol.BTC_USDT)
    for candle in candles:
        await repository.upsert(candle.model_copy(update={"source": "binance"}))
    service = FeatureService(repository, FeatureCalculator(), source="binance")
    before = await service.refresh(Symbol.BTC_USDT)
    for candle in candles:
        await repository.upsert(
            candle.model_copy(update={"source": "bybit_rest_history"})
        )
    after = await service.refresh(Symbol.BTC_USDT)
    assert before.data_quality.state is FeatureState.READY
    assert after.data_quality.state is FeatureState.READY
    assert after.features == before.features
    assert after.source_candle_open_time == before.source_candle_open_time


async def test_snapshot_at_does_not_use_or_cache_a_future_candle() -> None:
    repository = InMemoryCandleRepository()
    candles = make_feature_candles(62, symbol=Symbol.BTC_USDT)
    for candle in candles:
        await repository.upsert(candle)
    service = FeatureService(repository, FeatureCalculator(), source="binance")
    boundary = candles[-2].close_time

    before = await service.snapshot_at(Symbol.BTC_USDT, boundary)
    await repository.upsert(
        candles[-1].model_copy(
            update={
                "close": candles[-1].close * 2,
                "high": candles[-1].high * 2,
            }
        )
    )
    after = await service.snapshot_at(Symbol.BTC_USDT, boundary)

    assert after == before.model_copy(update={"calculated_at": after.calculated_at})
    assert service.get_cached(Symbol.BTC_USDT) is None
