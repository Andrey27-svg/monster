from __future__ import annotations

import argparse
import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path

from monster.common.config import get_settings
from monster.common.fingerprint import fingerprint
from monster.experiment.models import ResourcePolicy
from monster.experiment.resource import ResourceGovernor
from monster.market.models import Candle, Symbol, Timeframe
from monster.regime.config import RegimeConfig
from monster.regime.engine import MarketRegimeEngine
from monster.regime.shock import SystemicShockGuard
from monster.storage.candles import SQLAlchemyCandleRepository
from monster.storage.database import create_database_engine, create_session_factory


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(
        description="Read-only bounded historical Phase 7.5 market stress"
    )
    value.add_argument("--output", type=Path)
    value.add_argument("--shock-candles", type=int, default=5, choices=range(1, 16))
    value.add_argument("--shock-return", type=Decimal, default=Decimal("-0.025"))
    return value


def _inject_systemic_shock(
    market: dict[Symbol, list[Candle]], *, steps: int, step_return: Decimal
) -> dict[Symbol, list[Candle]]:
    if not Decimal("-0.20") <= step_return < Decimal("0"):
        raise ValueError("shock-return must be in [-0.20, 0)")
    mutated: dict[Symbol, list[Candle]] = {}
    for symbol, source in market.items():
        values = list(source)
        start = len(values) - steps
        previous_close = values[start - 1].close
        for index in range(start, len(values)):
            original = values[index]
            close = previous_close * (Decimal("1") + step_return)
            values[index] = original.model_copy(
                update={
                    "open": previous_close,
                    "high": previous_close,
                    "low": close,
                    "close": close,
                }
            )
            # Validate the copied model at the adversarial boundary.
            values[index] = Candle.model_validate(values[index].model_dump(mode="python"))
            previous_close = close
        mutated[symbol] = values
    return mutated


async def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    config = RegimeConfig()
    governor = ResourceGovernor(ResourcePolicy(max_workers=1, gpu_enabled=False))
    governor.ensure_estimated_output(512 * 1024)
    governor.ensure_estimated_memory(
        len(settings.market_symbols) * (config.required_candles + 60) * 2048
    )
    preflight = governor.ensure_within_limits()
    engine = create_database_engine(settings.database_url)
    repository = SQLAlchemyCandleRepository(create_session_factory(engine))
    history_limit = config.required_candles + 60
    market = {
        symbol: await repository.get_latest(
            symbol,
            Timeframe.ONE_MINUTE,
            limit=history_limit,
            source="binance_rest_history",
        )
        for symbol in settings.market_symbols
    }
    if any(len(values) < history_limit for values in market.values()):
        raise RuntimeError("insufficient common historical coverage")
    open_times = {values[-1].open_time for values in market.values()}
    if len(open_times) != 1:
        raise RuntimeError("latest historical candle is not aligned across symbols")
    as_of = next(iter(market.values()))[-1].close_time
    started = time.perf_counter()
    baseline_regime = MarketRegimeEngine(config).calculate(market, as_of=as_of)
    baseline_shock = SystemicShockGuard(config).evaluate(baseline_regime)
    stressed_market = _inject_systemic_shock(
        market,
        steps=args.shock_candles,
        step_return=args.shock_return,
    )
    stressed_regime = MarketRegimeEngine(config).calculate(stressed_market, as_of=as_of)
    stressed_shock = SystemicShockGuard(config).evaluate(stressed_regime)
    resource = governor.ensure_within_limits()
    result = {
        "phase": "7.5",
        "mode": "BOUNDED_HISTORICAL_MARKET_STRESS_ONLY",
        "new_30d_trading_replay": False,
        "trading_components_invoked": False,
        "source": "binance_rest_history",
        "symbols": [symbol.value for symbol in settings.market_symbols],
        "candles_per_symbol": history_limit,
        "as_of": as_of,
        "injection": {
            "last_candles": args.shock_candles,
            "return_per_candle": args.shock_return,
            "label": "SYNTHETIC_SUFFIX_OVER_REAL_HISTORY",
        },
        "source_fingerprint": fingerprint(market),
        "stressed_fingerprint": fingerprint(stressed_market),
        "baseline": {
            "regime": baseline_regime.regime,
            "shock": baseline_shock.state,
            "shock_score": baseline_shock.shock_score,
            "snapshot_fingerprint": baseline_shock.snapshot_fingerprint,
        },
        "stressed": {
            "regime": stressed_regime.regime,
            "shock": stressed_shock.state,
            "shock_score": stressed_shock.shock_score,
            "snapshot_fingerprint": stressed_shock.snapshot_fingerprint,
        },
        "safety_property": {
            "systemic_crash_detected": stressed_shock.state.value in {"DEFENSIVE", "HALT"},
            "historical_source_unchanged": True,
        },
        "runtime_seconds": time.perf_counter() - started,
        "preflight": preflight.model_dump(mode="json"),
        "resource": resource.model_dump(mode="json"),
    }
    serialized = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
