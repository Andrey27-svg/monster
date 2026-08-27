from __future__ import annotations

from monster.features.models import FeatureSnapshot
from monster.scanner.models import ScoreComponents


def generate_reasons(
    snapshot: FeatureSnapshot,
    components: ScoreComponents,
    *,
    interesting_score: float,
) -> tuple[str, ...]:
    features = snapshot.features
    if features is None:
        return ()
    reasons: list[str] = []
    close = features.market_structure.current_close

    momentum_15_pct = features.momentum.momentum_15m / close
    momentum_60_pct = features.momentum.momentum_60m / close
    if abs(momentum_15_pct) >= 0.005:
        direction = "positive" if momentum_15_pct > 0 else "negative"
        reasons.append(f"momentum_15m_strong_{direction}")
    if abs(momentum_60_pct) >= 0.01:
        direction = "positive" if momentum_60_pct > 0 else "negative"
        reasons.append(f"momentum_60m_strong_{direction}")

    if features.volume.volume_ratio >= 1.5:
        reasons.append("volume_ratio_elevated")
    if abs(features.volume.volume_zscore) >= 2.0:
        reasons.append("volume_zscore_extreme")
    if (
        features.volume.quote_volume_ratio is not None
        and features.volume.quote_volume_ratio >= 1.5
    ):
        reasons.append("quote_volume_ratio_elevated")

    if features.volatility.realized_60m >= 0.001:
        reasons.append("realized_volatility_60m_elevated")
    if features.volatility.atr_14 / close >= 0.002:
        reasons.append("atr_relative_elevated")

    structure = features.market_structure
    if abs(structure.ema_20_vs_ema_50) >= 0.005:
        direction = "positive" if structure.ema_20_vs_ema_50 > 0 else "negative"
        reasons.append(f"ema_separation_{direction}")
    if abs(structure.distance_from_recent_20_high) <= 0.01:
        reasons.append("price_near_recent_20_high")
    if abs(structure.distance_from_recent_20_low) <= 0.01:
        reasons.append("price_near_recent_20_low")

    if features.bollinger.position > 1.0:
        reasons.append("price_above_upper_bollinger_band")
    elif features.bollinger.position < 0.0:
        reasons.append("price_below_lower_bollinger_band")
    if features.bollinger.bandwidth >= 0.05:
        reasons.append("bollinger_bandwidth_wide")

    if features.rsi_14 >= 70.0:
        reasons.append("rsi_overbought")
    elif features.rsi_14 <= 30.0:
        reasons.append("rsi_oversold")

    if sum(components.model_dump().values()) >= interesting_score and not reasons:
        reasons.append("multiple_moderate_anomalies")
    return tuple(reasons)
