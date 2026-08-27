import math

import pytest

from monster.features.indicators import (
    atr,
    bollinger_bands,
    ema,
    price_momentum,
    realized_volatility,
    rolling_mean_ratio_zscore,
    rsi_wilder,
    simple_return,
    sma,
)


def test_sma_and_ema_on_linear_series() -> None:
    values = [float(value) for value in range(100, 161)]

    assert sma(values, 20) == pytest.approx(150.5)
    assert sma(values, 50) == pytest.approx(135.5)
    assert ema(values, 20) == pytest.approx(150.5)
    assert ema(values, 50) == pytest.approx(135.5)


def test_rsi_for_strictly_rising_prices_is_100() -> None:
    closes = [float(value) for value in range(100, 161)]

    assert rsi_wilder(closes, 14) == 100.0


def test_bollinger_bands_use_population_deviation() -> None:
    closes = [float(value) for value in range(100, 161)]
    middle, upper, lower, bandwidth, position = bollinger_bands(closes)
    deviation = math.sqrt(33.25)

    assert middle == pytest.approx(150.5)
    assert upper == pytest.approx(150.5 + 2 * deviation)
    assert lower == pytest.approx(150.5 - 2 * deviation)
    assert bandwidth == pytest.approx((4 * deviation) / 150.5)
    assert position == pytest.approx((160 - lower) / (upper - lower))


def test_atr_uses_last_14_true_ranges() -> None:
    closes = [float(value) for value in range(100, 161)]
    highs = [value + 1 for value in closes]
    lows = [value - 1 for value in closes]

    assert atr(highs, lows, closes, 14) == pytest.approx(2.0)


def test_returns_and_absolute_momentum() -> None:
    closes = [float(value) for value in range(100, 161)]

    assert simple_return(closes, 1) == pytest.approx(160 / 159 - 1)
    assert simple_return(closes, 60) == pytest.approx(0.6)
    assert price_momentum(closes, 5) == pytest.approx(5.0)
    assert price_momentum(closes, 60) == pytest.approx(60.0)


def test_realized_volatility_of_constant_log_returns_is_zero() -> None:
    closes = [100.0 * (1.01**index) for index in range(61)]

    assert realized_volatility(closes, 60) == pytest.approx(0.0, abs=1e-15)


def test_volume_ratio_and_zscore() -> None:
    volumes = [float(value) for value in range(1, 62)]
    average, ratio, zscore = rolling_mean_ratio_zscore(volumes, 20)

    assert average == pytest.approx(51.5)
    assert ratio == pytest.approx(61 / 51.5)
    assert zscore == pytest.approx((61 - 51.5) / math.sqrt(33.25))
