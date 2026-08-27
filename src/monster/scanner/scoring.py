from __future__ import annotations

from dataclasses import dataclass

from monster.features.models import FeatureSnapshot, FeatureState
from monster.scanner.explanations import generate_reasons
from monster.scanner.models import ScanResult, ScanState, ScoreComponents


@dataclass(frozen=True)
class ScannerThresholds:
    quiet_max: float = 30.0
    normal_max: float = 55.0
    interesting_max: float = 75.0

    def classify(self, score: float) -> ScanState:
        if score < self.quiet_max:
            return ScanState.QUIET
        if score < self.normal_max:
            return ScanState.NORMAL
        if score < self.interesting_max:
            return ScanState.INTERESTING
        return ScanState.HIGH_ATTENTION


def _intensity(value: float, full_scale: float) -> float:
    return min(abs(value) / full_scale, 1.0)


def _positive_intensity(value: float, baseline: float, full_excess: float) -> float:
    return min(max(value - baseline, 0.0) / full_excess, 1.0)


class OpportunityScorer:
    """Scores unusualness/attention, never trade direction or expected return."""

    def __init__(self, thresholds: ScannerThresholds | None = None) -> None:
        self.thresholds = thresholds or ScannerThresholds()

    def score(self, snapshot: FeatureSnapshot) -> ScanResult:
        unavailable_reason = self._unavailable_reason(snapshot)
        if unavailable_reason is not None:
            return ScanResult(
                symbol=snapshot.symbol,
                timeframe=snapshot.timeframe,
                snapshot_timestamp=snapshot.timestamp,
                score=None,
                rank=None,
                state=ScanState.UNAVAILABLE,
                components=None,
                reasons=(unavailable_reason,),
                unavailable_reason=unavailable_reason,
            )

        features = snapshot.features
        assert features is not None
        close = features.market_structure.current_close

        momentum = (
            5.0 * _intensity(features.momentum.momentum_5m / close, 0.005)
            + 7.0 * _intensity(features.momentum.momentum_15m / close, 0.012)
            + 8.0 * _intensity(features.momentum.momentum_60m / close, 0.025)
        )
        quote_ratio = features.volume.quote_volume_ratio
        quote_zscore = features.volume.quote_volume_zscore
        quote_intensity = 0.0
        if quote_ratio is not None and quote_zscore is not None:
            quote_intensity = (
                _positive_intensity(quote_ratio, 1.0, 2.0)
                + _intensity(quote_zscore, 3.0)
            ) / 2.0
        volume = (
            8.0 * _positive_intensity(features.volume.volume_ratio, 1.0, 2.0)
            + 7.0 * _intensity(features.volume.volume_zscore, 3.0)
            + 5.0 * quote_intensity
        )
        volatility = (
            5.0 * _intensity(features.volatility.realized_15m, 0.002)
            + 5.0 * _intensity(features.volatility.realized_60m, 0.002)
            + 5.0 * _intensity(features.volatility.atr_14 / close, 0.005)
        )
        structure = features.market_structure
        proximity = min(
            abs(structure.distance_from_recent_20_high),
            abs(structure.distance_from_recent_20_low),
        )
        trend = (
            7.0 * _intensity(structure.ema_20_vs_ema_50, 0.02)
            + 4.0 * _intensity(structure.distance_from_sma_20, 0.03)
            + 4.0 * _intensity(structure.distance_from_sma_50, 0.05)
            + 5.0 * max(0.0, 1.0 - proximity / 0.03)
        )
        bollinger = (
            10.0 * _intensity(features.bollinger.position - 0.5, 0.75)
            + 5.0 * _intensity(features.bollinger.bandwidth, 0.08)
        )
        rsi = 10.0 * min(max(abs(features.rsi_14 - 50.0) - 10.0, 0.0) / 30.0, 1.0)

        components = ScoreComponents(
            momentum=round(momentum, 2),
            volume=round(volume, 2),
            volatility=round(volatility, 2),
            trend=round(trend, 2),
            bollinger=round(bollinger, 2),
            rsi=round(rsi, 2),
        )
        total = round(sum(components.model_dump().values()), 2)
        state = self.thresholds.classify(total)
        reasons = generate_reasons(
            snapshot,
            components,
            interesting_score=self.thresholds.normal_max,
        )
        return ScanResult(
            symbol=snapshot.symbol,
            timeframe=snapshot.timeframe,
            snapshot_timestamp=snapshot.timestamp,
            score=total,
            rank=None,
            state=state,
            components=components,
            reasons=reasons,
            unavailable_reason=None,
        )

    @staticmethod
    def _unavailable_reason(snapshot: FeatureSnapshot) -> str | None:
        if snapshot.data_quality.state is not FeatureState.READY:
            return f"feature_state_{snapshot.data_quality.state.value}"
        if not snapshot.data_quality.is_fresh:
            return "stale_feature_snapshot"
        if snapshot.features is None:
            return "feature_values_missing"
        return None
