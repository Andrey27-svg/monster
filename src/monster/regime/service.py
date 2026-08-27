from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol, Timeframe
from monster.market.multiexchange import MultiExchangeMarketIntelligence
from monster.market.repository import CandleRepository
from monster.regime.config import RegimeConfig
from monster.regime.engine import MarketRegimeEngine
from monster.regime.models import RegimeShockObservation
from monster.regime.repository import RegimeShockRepository
from monster.regime.shock import SystemicShockGuard


logger = logging.getLogger(__name__)


def make_observation(
    regime,
    shock,
    *,
    dataset_fingerprint: str | None = None,
    manifest_fingerprint: str | None = None,
) -> RegimeShockObservation:
    identity = {
        "regime": regime.snapshot_fingerprint,
        "shock": shock.snapshot_fingerprint,
        "dataset": dataset_fingerprint,
        "manifest": manifest_fingerprint,
    }
    return RegimeShockObservation(
        regime=regime,
        shock=shock,
        dataset_fingerprint=dataset_fingerprint,
        manifest_fingerprint=manifest_fingerprint,
        observation_fingerprint=fingerprint(identity),
    )


class RegimeService:
    """One-minute shadow service; it has no financial-service dependency."""

    def __init__(
        self,
        candle_repository: CandleRepository,
        symbols: tuple[Symbol, ...],
        *,
        repository: RegimeShockRepository,
        multi_exchange: MultiExchangeMarketIntelligence | None = None,
        config: RegimeConfig | None = None,
        source: str | None = "binance",
    ) -> None:
        self.config = config or RegimeConfig()
        self._candles = candle_repository
        self._symbols = symbols
        self._repository = repository
        self._multi_exchange = multi_exchange
        self._source = source
        self._engine = MarketRegimeEngine(self.config)
        self._guard = SystemicShockGuard(self.config)
        self._latest: RegimeShockObservation | None = None
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()

    async def refresh(self, *, as_of: datetime | None = None) -> RegimeShockObservation:
        current = (as_of or datetime.now(UTC)).astimezone(UTC)
        async with self._lock:
            candles = await asyncio.gather(
                *(
                    self._candles.get_latest(
                        symbol,
                        Timeframe.ONE_MINUTE,
                        # Binance REST/WS may temporarily retain both the current
                        # and just-finished forming rows. Fetch a small bounded
                        # margin, then enforce the closed-only regime contract.
                        limit=self.config.required_candles + 2,
                        source=self._source,
                    )
                    for symbol in self._symbols
                )
            )
            closed = {
                symbol: [item for item in values if item.is_closed][
                    -self.config.required_candles :
                ]
                for symbol, values in zip(self._symbols, candles)
            }
            regime = self._engine.calculate(
                closed,
                as_of=current,
                cross_exchange=(
                    self._multi_exchange.latest_snapshots
                    if self._multi_exchange is not None
                    else None
                ),
            )
            if (
                self._latest is not None
                and regime.input_fingerprint == self._latest.regime.input_fingerprint
            ):
                return self._latest
            shock = self._guard.evaluate(regime)
            observation = make_observation(regime, shock)
            await self._repository.save(observation)
            self._latest = observation
            logger.info(
                "Regime shadow observation",
                extra={
                    "as_of": current.isoformat(),
                    "regime": regime.regime.value,
                    "shock_state": shock.state.value,
                    "shock_score": shock.shock_score,
                    "reason_codes": shock.reason_codes,
                },
            )
            return observation

    async def latest(self, *, refresh: bool = False) -> RegimeShockObservation | None:
        if refresh:
            return await self.refresh()
        return self._latest or await self._repository.latest()

    async def history(
        self,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 1000,
    ) -> list[RegimeShockObservation]:
        return await self._repository.history(
            start_time=start_time, end_time=end_time, limit=limit
        )

    async def run(self, *, interval_seconds: float = 60.0) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self._stop.clear()
        while not self._stop.is_set():
            try:
                await self.refresh()
            except Exception:
                logger.warning("Regime shadow refresh failed", exc_info=True)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval_seconds)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()
