from datetime import UTC, datetime, timedelta

from monster.market.models import Symbol
from monster.market.repository import InMemoryCandleRepository
from monster.regime.repository import InMemoryRegimeShockRepository
from monster.runtime.catchup import RuntimeCatchUpEngine
from tests.helpers import make_candle


async def test_market_catchup_reconstructs_features_regime_shock_without_trades() -> None:
    repository = InMemoryCandleRepository()
    as_of = datetime(2026, 8, 11, 12, 0, tzinfo=UTC)
    for symbol in tuple(Symbol):
        for offset in range(140, 0, -1):
            opened = as_of - timedelta(minutes=offset)
            await repository.upsert(make_candle(symbol, open_time=opened))
    regime = InMemoryRegimeShockRepository()
    result = await RuntimeCatchUpEngine(
        repository, tuple(Symbol), regime_repository=regime
    ).run(start_time=as_of, end_time=as_of)
    assert result["completed"] is True
    assert result["feature_snapshots_calculated"] >= len(tuple(Symbol))
    assert result["regime_shock_observations_persisted"] == 1
    assert result["phantom_trades_created"] == 0


async def test_repeated_overlapping_catchup_preserves_existing_append_only_observation() -> None:
    repository = InMemoryCandleRepository()
    as_of = datetime(2026, 8, 11, 12, 0, tzinfo=UTC)
    for symbol in tuple(Symbol):
        for offset in range(150, -1, -1):
            opened = as_of - timedelta(minutes=offset)
            await repository.upsert(make_candle(symbol, open_time=opened))
    regime = InMemoryRegimeShockRepository()
    engine = RuntimeCatchUpEngine(repository, tuple(Symbol), regime_repository=regime)

    first = await engine.run(
        start_time=as_of - timedelta(minutes=5), end_time=as_of
    )
    before = await regime.history()
    second = await engine.run(start_time=as_of, end_time=as_of)
    after = await regime.history()

    assert first["completed"] is True
    assert second["completed"] is True
    assert second["regime_shock_observations_persisted"] == 0
    assert after == before
