from __future__ import annotations

import math
import statistics
from collections.abc import Sequence


def _require(values: Sequence[float], count: int, name: str) -> None:
    if len(values) < count:
        raise ValueError(f"{name} requires at least {count} values")


def simple_return(closes: Sequence[float], periods: int) -> float:
    _require(closes, periods + 1, f"return_{periods}")
    return closes[-1] / closes[-periods - 1] - 1.0


def price_momentum(closes: Sequence[float], periods: int) -> float:
    _require(closes, periods + 1, f"momentum_{periods}")
    return closes[-1] - closes[-periods - 1]


def sma(values: Sequence[float], period: int) -> float:
    _require(values, period, f"sma_{period}")
    return statistics.fmean(values[-period:])


def ema(values: Sequence[float], period: int) -> float:
    _require(values, period, f"ema_{period}")
    result = statistics.fmean(values[:period])
    alpha = 2.0 / (period + 1.0)
    for value in values[period:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def rsi_wilder(closes: Sequence[float], period: int = 14) -> float:
    _require(closes, period + 1, f"rsi_{period}")
    changes = [current - previous for previous, current in zip(closes, closes[1:])]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    average_gain = statistics.fmean(gains[:period])
    average_loss = statistics.fmean(losses[:period])
    for gain, loss in zip(gains[period:], losses[period:]):
        average_gain = ((period - 1) * average_gain + gain) / period
        average_loss = ((period - 1) * average_loss + loss) / period
    if average_loss == 0.0:
        return 100.0 if average_gain > 0.0 else 50.0
    relative_strength = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def bollinger_bands(
    closes: Sequence[float], period: int = 20, standard_deviations: float = 2.0
) -> tuple[float, float, float, float, float]:
    _require(closes, period, "bollinger_bands")
    window = closes[-period:]
    middle = statistics.fmean(window)
    deviation = statistics.pstdev(window)
    upper = middle + standard_deviations * deviation
    lower = middle - standard_deviations * deviation
    bandwidth = (upper - lower) / middle if middle != 0.0 else 0.0
    width = upper - lower
    position = (closes[-1] - lower) / width if width != 0.0 else 0.5
    return middle, upper, lower, bandwidth, position


def realized_volatility(closes: Sequence[float], periods: int) -> float:
    _require(closes, periods + 1, f"realized_volatility_{periods}")
    window = closes[-periods - 1 :]
    log_returns = [math.log(current / previous) for previous, current in zip(window, window[1:])]
    return statistics.pstdev(log_returns)


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> float:
    if not (len(highs) == len(lows) == len(closes)):
        raise ValueError("ATR inputs must have equal lengths")
    _require(closes, period + 1, f"atr_{period}")
    true_ranges = [
        max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        )
        for index in range(1, len(closes))
    ]
    return statistics.fmean(true_ranges[-period:])


def rolling_mean_ratio_zscore(
    values: Sequence[float], period: int = 20
) -> tuple[float, float, float]:
    _require(values, period, "rolling_volume")
    window = values[-period:]
    average = statistics.fmean(window)
    deviation = statistics.pstdev(window)
    ratio = values[-1] / average if average != 0.0 else 0.0
    zscore = (values[-1] - average) / deviation if deviation != 0.0 else 0.0
    return average, ratio, zscore
