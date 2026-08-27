from __future__ import annotations

from datetime import datetime

from monster.common.fingerprint import fingerprint
from monster.regime.config import RegimeConfig
from monster.regime.indicators import clamp
from monster.regime.models import (
    DataAvailability,
    MarketRegimeSnapshot,
    RecommendedRiskAction,
    ShockState,
    ShockTransitionCheckpoint,
    SystemicShockSnapshot,
)


_SEVERITY = {
    ShockState.NORMAL: 0,
    ShockState.CAUTION: 1,
    ShockState.DEFENSIVE: 2,
    ShockState.HALT: 3,
}
_BY_SEVERITY = {value: key for key, value in _SEVERITY.items()}


class SystemicShockGuard:
    """Stateful deterministic hysteresis over a pure systemic stress score."""

    def __init__(self, config: RegimeConfig | None = None) -> None:
        self.config = config or RegimeConfig()
        self._state: ShockState | None = None
        self._dwell_steps = 0
        self._pending_state: ShockState | None = None
        self._pending_steps = 0
        self._last_as_of: datetime | None = None

    def evaluate(self, regime: MarketRegimeSnapshot) -> SystemicShockSnapshot:
        if self._last_as_of is not None and regime.as_of <= self._last_as_of:
            raise ValueError("shock observations must be strictly chronological")
        components = self._components(regime)
        raw_state, emergency = self._raw_state(regime, components)
        previous = self._state
        state, transitioned = self._transition(raw_state, emergency)
        self._last_as_of = regime.as_of
        self._dwell_steps = 1 if transitioned else self._dwell_steps + 1
        values = {
            "as_of": regime.as_of,
            "state": state,
            "raw_state": raw_state,
            "shock_score": components["shock_score"],
            "anchor_downside_score": components["anchor"],
            "breadth_collapse_score": components["breadth"],
            "correlation_spike_score": components["correlation"],
            "volatility_spike_score": components["volatility"],
            "liquidity_deterioration_score": components["liquidity"],
            "cross_exchange_confirmation_score": components["cross_exchange"],
            "data_failure_score": components["data_failure"],
            "recommended_risk_action": _risk_action(state),
            "new_risk_multiplier": _risk_multiplier(state),
            "allows_risk_reduction": True,
            "shadow_mode": self.config.shadow_mode,
            "availability": regime.availability,
            "version": self.config.shock_version,
            "config_fingerprint": self.config.config_fingerprint,
            "regime_fingerprint": regime.snapshot_fingerprint,
            "input_fingerprint": fingerprint(
                {
                    "regime": regime.snapshot_fingerprint,
                    "previous_state": previous,
                    "dwell": self._dwell_steps if not transitioned else 0,
                    "pending": self._pending_state,
                    "pending_steps": self._pending_steps,
                }
            ),
            "reason_codes": self._reasons(regime, components, state, raw_state),
            "previous_state": previous,
            "transition_applied": transitioned,
            "dwell_steps": self._dwell_steps,
        }
        return SystemicShockSnapshot(
            **values,
            snapshot_fingerprint=fingerprint(values),
        )

    def checkpoint(self) -> ShockTransitionCheckpoint:
        return ShockTransitionCheckpoint(
            state=self._state,
            dwell_steps=self._dwell_steps,
            pending_state=self._pending_state,
            pending_steps=self._pending_steps,
            last_as_of=self._last_as_of,
            config_fingerprint=self.config.config_fingerprint,
        )

    def restore(self, checkpoint: ShockTransitionCheckpoint) -> None:
        if checkpoint.config_fingerprint != self.config.config_fingerprint:
            raise ValueError("shock checkpoint config fingerprint mismatch")
        self._state = checkpoint.state
        self._dwell_steps = checkpoint.dwell_steps
        self._pending_state = checkpoint.pending_state
        self._pending_steps = checkpoint.pending_steps
        self._last_as_of = checkpoint.last_as_of

    def _components(self, regime: MarketRegimeSnapshot) -> dict[str, float | None]:
        anchor_values = []
        for anchor in (regime.btc_state, regime.eth_state):
            if anchor.availability is not DataAvailability.AVAILABLE:
                continue
            anchor_values.append(
                max(
                    clamp(-(anchor.return_1m or 0.0) / 0.03),
                    clamp(-(anchor.return_5m or 0.0) / 0.07),
                    clamp(-(anchor.return_15m or 0.0) / 0.10),
                    clamp(-(anchor.return_60m or 0.0) / 0.15),
                )
            )
        anchor_score = max(anchor_values, default=0.0)
        breadth_score = (
            max(
                clamp((0.50 - regime.breadth.positive_15m) / 0.50),
                regime.breadth.strong_negative_momentum,
                clamp(-regime.breadth_score),
            )
            if regime.breadth is not None
            else 0.0
        )
        negative_market = regime.trend_score < 0 or breadth_score >= 0.5
        correlation_score = regime.correlation_score if negative_market else 0.0
        volatility_score = regime.volatility_score
        liquidity_score = (
            1.0 - regime.liquidity_score
            if regime.liquidity_score is not None
            else None
        )
        cross_score = (
            regime.cross_exchange_score
            if regime.cross_exchange_score is not None and negative_market
            else None
        )
        weighted = [
            (anchor_score, 0.30),
            (breadth_score, 0.25),
            (correlation_score, 0.15),
            (volatility_score, 0.15),
        ]
        if liquidity_score is not None:
            weighted.append((liquidity_score, 0.05))
        if cross_score is not None:
            weighted.append((cross_score, 0.10))
        total_weight = sum(weight for _, weight in weighted)
        shock_score = sum(value * weight for value, weight in weighted) / total_weight
        return {
            "shock_score": clamp(shock_score),
            "anchor": anchor_score,
            "breadth": breadth_score,
            "correlation": correlation_score,
            "volatility": volatility_score,
            "liquidity": liquidity_score,
            "cross_exchange": cross_score,
            "data_failure": 1.0 - regime.data_quality_score,
        }

    def _raw_state(
        self,
        regime: MarketRegimeSnapshot,
        components: dict[str, float | None],
    ) -> tuple[ShockState, bool]:
        if (
            regime.regime.value == "UNCERTAIN"
            or regime.data_quality_score < 0.75
            or regime.availability.get("anchors") is not DataAvailability.AVAILABLE
        ):
            return ShockState.UNKNOWN, False
        score = float(components["shock_score"] or 0.0)
        emergency = (
            score >= self.config.halt_threshold
            and float(components["anchor"] or 0.0) >= 0.80
            and float(components["breadth"] or 0.0) >= 0.70
            and max(
                float(components["correlation"] or 0.0),
                float(components["volatility"] or 0.0),
            )
            >= 0.60
        )
        if emergency:
            return ShockState.HALT, True
        if score >= self.config.defensive_threshold:
            return ShockState.DEFENSIVE, False
        if score >= self.config.caution_threshold:
            return ShockState.CAUTION, False
        return ShockState.NORMAL, False

    def _transition(
        self, raw_state: ShockState, emergency: bool
    ) -> tuple[ShockState, bool]:
        if self._state is None or raw_state is ShockState.UNKNOWN:
            changed = self._state is not raw_state
            self._state = raw_state
            self._pending_state = None
            self._pending_steps = 0
            return raw_state, changed
        if self._state is ShockState.UNKNOWN:
            self._state = raw_state
            self._pending_state = None
            self._pending_steps = 0
            return raw_state, True
        if emergency:
            changed = self._state is not ShockState.HALT
            self._state = ShockState.HALT
            self._pending_state = None
            self._pending_steps = 0
            return self._state, changed
        current_level = _SEVERITY[self._state]
        target_level = _SEVERITY[raw_state]
        if target_level == current_level:
            self._pending_state = None
            self._pending_steps = 0
            return self._state, False
        if target_level < current_level:
            # raw state already encodes score below the normal entry threshold.
            if self._dwell_steps < self.config.minimum_dwell_steps:
                return self._state, False
            next_state = _BY_SEVERITY[current_level - 1]
        else:
            next_state = _BY_SEVERITY[current_level + 1]
        if self._pending_state is next_state:
            self._pending_steps += 1
        else:
            self._pending_state = next_state
            self._pending_steps = 1
        if self._pending_steps < self.config.confirmation_steps:
            return self._state, False
        self._state = next_state
        self._pending_state = None
        self._pending_steps = 0
        return self._state, True

    @staticmethod
    def _reasons(
        regime: MarketRegimeSnapshot,
        components: dict[str, float | None],
        state: ShockState,
        raw_state: ShockState,
    ) -> tuple[str, ...]:
        reasons = [f"SHOCK_{state.value}"]
        if raw_state is not state:
            reasons.append("HYSTERESIS_HELD_STATE")
        if float(components["anchor"] or 0.0) >= 0.5:
            reasons.append("BTC_ETH_FAST_DECLINE")
        if float(components["breadth"] or 0.0) >= 0.5:
            reasons.append("BREADTH_NEGATIVE")
        if float(components["correlation"] or 0.0) >= 0.7:
            reasons.append("CORRELATION_SPIKE")
        if float(components["volatility"] or 0.0) >= 0.65:
            reasons.append("VOLATILITY_SPIKE")
        if components["liquidity"] is None:
            reasons.append(
                "LIQUIDITY_NOT_APPLICABLE"
                if regime.availability.get("liquidity") is DataAvailability.NOT_APPLICABLE
                else "LIQUIDITY_NOT_AVAILABLE"
            )
        elif float(components["liquidity"]) >= 0.5:
            reasons.append("LIQUIDITY_DEGRADED")
        if components["cross_exchange"] is None:
            reasons.append(
                "MULTI_VENUE_NOT_APPLICABLE"
                if regime.availability.get("cross_exchange")
                is DataAvailability.AVAILABLE
                else "MULTI_VENUE_NOT_AVAILABLE"
            )
        elif float(components["cross_exchange"]) >= 0.75:
            reasons.append("MULTI_VENUE_CONFIRMED")
        else:
            reasons.append("VENUE_DIVERGENCE")
        if state is ShockState.UNKNOWN:
            reasons.append("CRITICAL_DATA_UNAVAILABLE")
        return tuple(reasons)


def _risk_action(state: ShockState) -> RecommendedRiskAction:
    return {
        ShockState.NORMAL: RecommendedRiskAction.ALLOW_NORMAL,
        ShockState.CAUTION: RecommendedRiskAction.REDUCE_NEW_RISK,
        ShockState.DEFENSIVE: RecommendedRiskAction.BLOCK_NEW_LONGS,
        ShockState.HALT: RecommendedRiskAction.NO_NEW_RISK,
        ShockState.UNKNOWN: RecommendedRiskAction.NO_NEW_RISK_RECOMMENDED,
    }[state]


def _risk_multiplier(state: ShockState) -> float:
    return {
        ShockState.NORMAL: 1.0,
        ShockState.CAUTION: 0.75,
        ShockState.DEFENSIVE: 0.0,
        ShockState.HALT: 0.0,
        ShockState.UNKNOWN: 0.0,
    }[state]
