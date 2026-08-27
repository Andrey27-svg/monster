from datetime import UTC, datetime, timedelta

from monster.market.history import VenueRangeReadiness, build_multi_exchange_manifest
from monster.market.models import Symbol, Timeframe
from monster.market.repository import InMemoryCandleRepository
from monster.market.venue import ExchangeVenue
from tests.helpers import make_candle


async def test_manifest_tracks_readiness_and_fingerprint_per_venue_symbol() -> None:
    repository = InMemoryCandleRepository()
    start = datetime(2026, 8, 10, tzinfo=UTC)
    for offset in range(3):
        await repository.upsert(
            make_candle(open_time=start + timedelta(minutes=offset), close="102").model_copy(
                update={"source": "binance_rest_history"}
            )
        )
    for offset in (0, 2):
        await repository.upsert(
            make_candle(open_time=start + timedelta(minutes=offset)).model_copy(
                update={"source": "bybit_rest_history"}
            )
        )
    manifest = await build_multi_exchange_manifest(
        repository,
        venues=(ExchangeVenue.BINANCE, ExchangeVenue.BYBIT),
        symbols=(Symbol.BTC_USDT,),
        timeframe=Timeframe.ONE_MINUTE,
        start_time=start,
        end_time=start + timedelta(minutes=3),
    )
    assert manifest.readiness(ExchangeVenue.BINANCE, Symbol.BTC_USDT) is VenueRangeReadiness.READY
    assert manifest.readiness(ExchangeVenue.BYBIT, Symbol.BTC_USDT) is VenueRangeReadiness.GAPPED
    assert len({item.source_fingerprint for item in manifest.ranges}) == 2
