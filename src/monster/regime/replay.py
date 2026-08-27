from __future__ import annotations

import inspect
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from monster.common.fingerprint import fingerprint
from monster.market.models import Symbol
from monster.market.venue import CrossExchangeSnapshot
from monster.regime.config import RegimeConfig
from monster.regime.engine import MarketRegimeEngine
from monster.regime.models import (
    RegimeShockObservation,
    ShockTransitionCheckpoint,
)
from monster.regime.repository import RegimeShockRepository
from monster.regime.service import make_observation
from monster.regime.shock import SystemicShockGuard
from monster.replay.clock import SimulationClock
from monster.replay.source import ReplayMarketDataset


CrossProvider = Callable[
    [datetime, Mapping[Symbol, Sequence[Any]]],
    Mapping[Symbol, CrossExchangeSnapshot]
    | Awaitable[Mapping[Symbol, CrossExchangeSnapshot]],
]


class RegimeReplayCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    current_time: datetime
    steps: int = Field(ge=0)
    dataset_fingerprint: str = Field(min_length=64, max_length=64)
    manifest_fingerprint: str = Field(min_length=64, max_length=64)
    config_fingerprint: str = Field(min_length=64, max_length=64)
    transition: ShockTransitionCheckpoint
    last_observation_fingerprint: str | None = None
    regime_minutes: dict[str, int] = Field(default_factory=dict)
    shock_minutes: dict[str, int] = Field(default_factory=dict)
    reason_frequency: dict[str, int] = Field(default_factory=dict)
    dimension_sums: dict[str, float] = Field(default_factory=dict)
    dimension_counts: dict[str, int] = Field(default_factory=dict)
    availability_minutes: dict[str, int] = Field(default_factory=dict)
    regime_transitions: int = 0
    shock_escalations: int = 0
    shock_recoveries: int = 0
    previous_regime: str | None = None
    previous_shock: str | None = None
    sequence_fingerprint: str = Field(min_length=64, max_length=64)
    checkpoint_fingerprint: str = Field(min_length=64, max_length=64)


class RegimeReplayReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    completed: bool
    steps: int = Field(ge=0)
    regime_minutes: dict[str, int]
    shock_minutes: dict[str, int]
    regime_transitions: int = Field(ge=0)
    shock_escalations: int = Field(ge=0)
    shock_recoveries: int = Field(ge=0)
    reason_frequency: dict[str, int]
    dimension_means: dict[str, float]
    availability_minutes: dict[str, int]
    dataset_fingerprint: str
    manifest_fingerprint: str
    sequence_fingerprint: str
    checkpoint: RegimeReplayCheckpoint
    captures: dict[datetime, RegimeShockObservation]
    telemetry: dict[str, Any]


class RegimeReplayRunner:
    """Bounded market-only replay. It never calls Decision, Risk or Paper."""

    def __init__(self, config: RegimeConfig | None = None) -> None:
        self.config = config or RegimeConfig()

    async def run(
        self,
        dataset: ReplayMarketDataset,
        *,
        cross_provider: CrossProvider | None = None,
        repository: RegimeShockRepository | None = None,
        persist: bool = False,
        capture_times: set[datetime] | None = None,
        checkpoint: RegimeReplayCheckpoint | None = None,
        max_steps: int | None = None,
        resource_governor: Any | None = None,
    ) -> RegimeReplayReport:
        if dataset.config.warmup_candles < self.config.required_candles:
            raise ValueError("replay warmup is below regime requirement")
        clock = SimulationClock(
            start_time=dataset.config.start_time,
            end_time=dataset.config.end_time,
            step=dataset.config.step,
        )
        guard = SystemicShockGuard(self.config)
        if checkpoint is not None:
            self._validate_checkpoint(checkpoint, dataset)
            clock.restore(current_time=checkpoint.current_time, steps=checkpoint.steps)
            guard.restore(checkpoint.transition)
        engine = MarketRegimeEngine(self.config)
        regime_counts: Counter[str] = Counter(
            checkpoint.regime_minutes if checkpoint else {}
        )
        shock_counts: Counter[str] = Counter(
            checkpoint.shock_minutes if checkpoint else {}
        )
        reason_counts: Counter[str] = Counter(
            checkpoint.reason_frequency if checkpoint else {}
        )
        dimension_sums = dict(checkpoint.dimension_sums if checkpoint else {})
        dimension_counts: Counter[str] = Counter(
            checkpoint.dimension_counts if checkpoint else {}
        )
        availability_counts: Counter[str] = Counter(
            checkpoint.availability_minutes if checkpoint else {}
        )
        sequence_fingerprint = (
            checkpoint.sequence_fingerprint if checkpoint else fingerprint([])
        )
        captures: dict[datetime, RegimeShockObservation] = {}
        previous_regime = checkpoint.previous_regime if checkpoint else None
        previous_shock = checkpoint.previous_shock if checkpoint else None
        regime_transitions = checkpoint.regime_transitions if checkpoint else 0
        shock_escalations = checkpoint.shock_escalations if checkpoint else 0
        shock_recoveries = checkpoint.shock_recoveries if checkpoint else 0
        processed = 0
        last_observation: RegimeShockObservation | None = None
        while not clock.finished and (max_steps is None or processed < max_steps):
            if resource_governor is not None and processed % 60 == 0:
                await resource_governor.adaptive_pause_if_needed()
            as_of = clock.current_time
            await dataset.prepare(
                as_of=as_of,
                history_limit=self.config.required_candles,
            )
            candles = {
                symbol: dataset.visible_candles(
                    symbol, as_of=as_of, limit=self.config.required_candles
                )
                for symbol in dataset.config.symbols
            }
            cross = await _cross_values(cross_provider, as_of, candles)
            regime = engine.calculate(candles, as_of=as_of, cross_exchange=cross)
            shock = guard.evaluate(regime)
            observation = make_observation(
                regime,
                shock,
                dataset_fingerprint=dataset.fingerprint,
                manifest_fingerprint=dataset.manifest.manifest_fingerprint,
            )
            if persist and repository is not None:
                await repository.save(observation)
            if capture_times and as_of in capture_times:
                captures[as_of] = observation
            regime_counts[regime.regime.value] += 1
            shock_counts[shock.state.value] += 1
            reason_counts.update(regime.reason_codes)
            reason_counts.update(shock.reason_codes)
            dimensions = {
                "trend_score": regime.trend_score,
                "breadth_score": regime.breadth_score,
                "volatility_score": regime.volatility_score,
                "correlation_score": regime.correlation_score,
                "dispersion_score": regime.dispersion_score,
                "data_quality_score": regime.data_quality_score,
                "cross_exchange_score": regime.cross_exchange_score,
                "liquidity_score": regime.liquidity_score,
                "btc_return_15m": regime.btc_state.return_15m,
                "eth_return_15m": regime.eth_state.return_15m,
            }
            for name, value in dimensions.items():
                if value is not None:
                    dimension_sums[name] = dimension_sums.get(name, 0.0) + value
                    dimension_counts[name] += 1
            availability_counts.update(
                f"{name}:{state.value}" for name, state in regime.availability.items()
            )
            if previous_regime is not None and previous_regime != regime.regime.value:
                regime_transitions += 1
            if previous_shock is not None and previous_shock != shock.state.value:
                before = _shock_order(previous_shock)
                after = _shock_order(shock.state.value)
                if after > before:
                    shock_escalations += 1
                elif after < before:
                    shock_recoveries += 1
            previous_regime = regime.regime.value
            previous_shock = shock.state.value
            sequence_fingerprint = fingerprint(
                {
                    "previous": sequence_fingerprint,
                    "observation": observation.observation_fingerprint,
                }
            )
            last_observation = observation
            processed += 1
            clock.advance()
        verify = getattr(dataset, "verify_unchanged", None)
        if clock.finished and verify is not None:
            await verify()
        final_checkpoint = _make_checkpoint(
            clock,
            dataset,
            self.config,
            guard.checkpoint(),
            last_observation.observation_fingerprint if last_observation else None,
            regime_minutes=dict(regime_counts),
            shock_minutes=dict(shock_counts),
            reason_frequency=dict(reason_counts),
            dimension_sums=dimension_sums,
            dimension_counts=dict(dimension_counts),
            availability_minutes=dict(availability_counts),
            regime_transitions=regime_transitions,
            shock_escalations=shock_escalations,
            shock_recoveries=shock_recoveries,
            previous_regime=previous_regime,
            previous_shock=previous_shock,
            sequence_fingerprint=sequence_fingerprint,
        )
        telemetry = dataset.telemetry.model_dump(mode="json")
        return RegimeReplayReport(
            completed=clock.finished,
            steps=clock.steps,
            regime_minutes=dict(sorted(regime_counts.items())),
            shock_minutes=dict(sorted(shock_counts.items())),
            regime_transitions=regime_transitions,
            shock_escalations=shock_escalations,
            shock_recoveries=shock_recoveries,
            reason_frequency=dict(sorted(reason_counts.items())),
            dimension_means={
                name: dimension_sums[name] / dimension_counts[name]
                for name in sorted(dimension_sums)
                if dimension_counts[name]
            },
            availability_minutes=dict(sorted(availability_counts.items())),
            dataset_fingerprint=dataset.fingerprint,
            manifest_fingerprint=dataset.manifest.manifest_fingerprint,
            sequence_fingerprint=sequence_fingerprint,
            checkpoint=final_checkpoint,
            captures=captures,
            telemetry=telemetry,
        )

    def _validate_checkpoint(
        self, checkpoint: RegimeReplayCheckpoint, dataset: ReplayMarketDataset
    ) -> None:
        semantic = checkpoint.model_dump(exclude={"checkpoint_fingerprint"})
        if fingerprint(semantic) != checkpoint.checkpoint_fingerprint:
            raise ValueError("regime replay checkpoint fingerprint mismatch")
        if checkpoint.dataset_fingerprint != dataset.fingerprint:
            raise ValueError("regime replay dataset mutation detected")
        if checkpoint.manifest_fingerprint != dataset.manifest.manifest_fingerprint:
            raise ValueError("regime replay manifest mutation detected")
        if checkpoint.config_fingerprint != self.config.config_fingerprint:
            raise ValueError("regime replay config mismatch")


def _make_checkpoint(
    clock: SimulationClock,
    dataset: ReplayMarketDataset,
    config: RegimeConfig,
    transition: ShockTransitionCheckpoint,
    last_observation: str | None,
    *,
    regime_minutes: dict[str, int],
    shock_minutes: dict[str, int],
    reason_frequency: dict[str, int],
    dimension_sums: dict[str, float],
    dimension_counts: dict[str, int],
    availability_minutes: dict[str, int],
    regime_transitions: int,
    shock_escalations: int,
    shock_recoveries: int,
    previous_regime: str | None,
    previous_shock: str | None,
    sequence_fingerprint: str,
) -> RegimeReplayCheckpoint:
    values = {
        "current_time": clock.current_time,
        "steps": clock.steps,
        "dataset_fingerprint": dataset.fingerprint,
        "manifest_fingerprint": dataset.manifest.manifest_fingerprint,
        "config_fingerprint": config.config_fingerprint,
        "transition": transition,
        "last_observation_fingerprint": last_observation,
        "regime_minutes": regime_minutes,
        "shock_minutes": shock_minutes,
        "reason_frequency": reason_frequency,
        "dimension_sums": dimension_sums,
        "dimension_counts": dimension_counts,
        "availability_minutes": availability_minutes,
        "regime_transitions": regime_transitions,
        "shock_escalations": shock_escalations,
        "shock_recoveries": shock_recoveries,
        "previous_regime": previous_regime,
        "previous_shock": previous_shock,
        "sequence_fingerprint": sequence_fingerprint,
    }
    return RegimeReplayCheckpoint(**values, checkpoint_fingerprint=fingerprint(values))


async def _cross_values(
    provider: CrossProvider | None,
    as_of: datetime,
    candles: Mapping[Symbol, Sequence[Any]],
) -> Mapping[Symbol, CrossExchangeSnapshot]:
    if provider is None:
        return {}
    result = provider(as_of, candles)
    return await result if inspect.isawaitable(result) else result


def _shock_order(value: str) -> int:
    return {
        "UNKNOWN": -1,
        "NORMAL": 0,
        "CAUTION": 1,
        "DEFENSIVE": 2,
        "HALT": 3,
    }[value]
