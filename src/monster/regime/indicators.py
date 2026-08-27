from __future__ import annotations

import math
from statistics import median
from collections.abc import Sequence


def clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return min(upper, max(lower, value))


def safe_return(values: Sequence[float], periods: int) -> float | None:
    if periods < 1 or len(values) <= periods or values[-periods - 1] <= 0:
        return None
    return values[-1] / values[-periods - 1] - 1.0


def minute_returns(values: Sequence[float]) -> list[float]:
    return [current / previous - 1.0 for previous, current in zip(values, values[1:])]


def pearson(left: Sequence[float], right: Sequence[float]) -> float | None:
    count = min(len(left), len(right))
    if count < 3:
        return None
    x = left[-count:]
    y = right[-count:]
    mx = sum(x) / count
    my = sum(y) / count
    numerator = sum((a - mx) * (b - my) for a, b in zip(x, y))
    dx = sum((a - mx) ** 2 for a in x)
    dy = sum((b - my) ** 2 for b in y)
    denominator = math.sqrt(dx * dy)
    return None if denominator == 0 else clamp(numerator / denominator, -1.0, 1.0)


def population_volatility(returns: Sequence[float]) -> float | None:
    if not returns:
        return None
    mean = sum(returns) / len(returns)
    return math.sqrt(sum((item - mean) ** 2 for item in returns) / len(returns))


def rolling_volatilities(returns: Sequence[float], window: int) -> list[float]:
    if window < 1 or len(returns) < window:
        return []
    current = list(returns[:window])
    total = sum(current)
    total_squared = sum(item * item for item in current)
    result = [_volatility_from_sums(total, total_squared, window)]
    for index in range(window, len(returns)):
        removed = returns[index - window]
        added = returns[index]
        total += added - removed
        total_squared += added * added - removed * removed
        result.append(_volatility_from_sums(total, total_squared, window))
    return result


def _volatility_from_sums(total: float, total_squared: float, count: int) -> float:
    variance = max(0.0, total_squared / count - (total / count) ** 2)
    return math.sqrt(variance)


def mad(values: Sequence[float]) -> float | None:
    if not values:
        return None
    center = median(values)
    return median(abs(item - center) for item in values)


def percentile(values: Sequence[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def robust_zscore(value: float, baseline: Sequence[float]) -> tuple[float | None, float | None, float | None]:
    if not baseline:
        return None, None, None
    center = median(baseline)
    deviation = mad(baseline)
    if deviation is None or deviation == 0:
        return center, deviation, 0.0 if value == center else None
    return center, deviation, 0.67448975 * (value - center) / deviation


def signed_tanh(value: float, scale: float) -> float:
    return math.tanh(value / scale)
