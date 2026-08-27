from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Mapping

from monster.features.calculator import FeatureCalculator
from monster.market.models import Symbol, Timeframe
from monster.market.repository import CandleRepository
from monster.market.venue import CrossExchangeSnapshot
from monster.regime.config import RegimeConfig
from monster.regime.engine import MarketRegimeEngine
from monster.regime.repository import RegimeShockRepository
from monster.regime.service import make_observation
from monster.regime.shock import SystemicShockGuard


CrossCatchupProvider = Callable[
    [datetime],
    Mapping[Symbol, CrossExchangeSnapshot]
    | Awaitable[Mapping[Symbol, CrossExchangeSnapshot]],
]


class RuntimeCatchUpEngine:
    """Market-only forward reconstruction. It has no Decision/Risk/Paper dependency."""

    def __init__(
        self,
        candles: CandleRepository,
        symbols: tuple[Symbol, ...],
        *,
        regime_repository: RegimeShockRepository | None = None,
        regime_config: RegimeConfig | None = None,
        source: str = "binance",
        cross_provider: CrossCatchupProvider | None = None,
    ) -> None:
        self.candles = candles
        self.symbols = symbols
        self.regime_repository = regime_repository
        self.config = regime_config or RegimeConfig()
        self.source = source
        self.cross_provider = cross_provider
        self.features = FeatureCalculator(max_age_seconds=120.0)

    async def run(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        max_steps: int | None = None,
    ) -> dict[str, Any]:
        start = start_time.astimezone(UTC)
        end = end_time.astimezone(UTC)
        if end < start:
            raise ValueError("catch-up end precedes start")
        step = Timeframe.ONE_MINUTE.duration
        cursor = start
        guard = SystemicShockGuard(self.config)
        engine = MarketRegimeEngine(self.config)
        processed = persisted = feature_snapshots = 0
        # A small pre-roll reconstructs confirmation/dwell state without ever
        # invoking historical Paper execution.
        pre_roll = max(self.config.confirmation_steps, self.config.minimum_dwell_steps)
        calculation_cursor = max(
            start - step * pre_roll,
            start - step * self.config.required_candles,
        )
        while calculation_cursor <= end:
            if max_steps is not None and processed >= max_steps:
                break
            window_start = calculation_cursor - step * self.config.required_candles
            rows = await self.candles.get_multi_range(
                self.symbols,
                Timeframe.ONE_MINUTE,
                start_time=window_start,
                end_time=calculation_cursor + step,
                source=self.source,
            )
            grouped = {
                symbol: [
                    item for item in rows
                    if item.symbol is symbol and item.close_time <= calculation_cursor
                ][-self.config.required_candles :]
                for symbol in self.symbols
            }
            for symbol, values in grouped.items():
                self.features.calculate(
                    values,
                    symbol=symbol,
                    timeframe=Timeframe.ONE_MINUTE,
                    as_of=calculation_cursor,
                    now=calculation_cursor,
                )
                feature_snapshots += 1
            cross = await self._cross(calculation_cursor)
            regime = engine.calculate(grouped, as_of=calculation_cursor, cross_exchange=cross)
            shock = guard.evaluate(regime)
            if calculation_cursor >= cursor and self.regime_repository is not None:
                existing = await self.regime_repository.history(
                    start_time=calculation_cursor,
                    end_time=calculation_cursor + step,
                    limit=2,
                )
                if existing:
                    if any(
                        item.regime.config_fingerprint != regime.config_fingerprint
                        for item in existing
                    ):
                        raise ValueError(
                            "existing regime/shock observation config mismatch"
                        )
                    # Append-only history at this timestamp is authoritative.
                    # A resumed catch-up must not reconstruct and overwrite it
                    # from a shorter pre-roll/state window.
                elif await self.regime_repository.save(make_observation(regime, shock)):
                    persisted += 1
            processed += 1
            calculation_cursor += step
        completed = calculation_cursor > end
        return {
            "status": "COMPLETE" if completed else "PARTIAL",
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "steps": processed,
            "feature_snapshots_calculated": feature_snapshots,
            "regime_shock_observations_persisted": persisted,
            "phantom_trades_created": 0,
            "completed": completed,
        }

    async def _cross(self, as_of: datetime) -> Mapping[Symbol, CrossExchangeSnapshot] | None:
        if self.cross_provider is None:
            return None
        value = self.cross_provider(as_of)
        if hasattr(value, "__await__"):
            return await value  # type: ignore[misc]
        return value  # type: ignore[return-value]
