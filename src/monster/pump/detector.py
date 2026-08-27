from __future__ import annotations

import math
import statistics
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Mapping, Sequence

from monster.common.fingerprint import fingerprint
from monster.market.models import Candle, Symbol
from monster.pump.models import (
    CrossExchangeState,
    PumpAssetEvidence,
    PumpDetection,
    PumpDirection,
    PumpEvent,
    PumpState,
)


DETECTOR_VERSION = "pump-detector-v1.0.0"
_NAMESPACE = uuid.UUID("89c405e8-d7a0-40fa-8a8f-82bb61d93c4f")


class FutureEvidenceError(ValueError):
    pass


def _decimal(value: float) -> Decimal:
    return Decimal(str(round(value, 12)))


def _return(closes: list[float], minutes: int) -> float:
    return closes[-1] / closes[-1 - minutes] - 1.0


def _std(values: list[float]) -> float:
    return statistics.pstdev(values) if len(values) > 1 else 0.0


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


class PumpDetector:
    """Preregistered price/volume/breadth detector. It never emits trade intent."""

    def __init__(self, configured_symbols: Sequence[Symbol]) -> None:
        self.configured_symbols = tuple(configured_symbols)

    def detect(
        self,
        candles: Mapping[Symbol, Sequence[Candle]],
        *,
        as_of: datetime,
        cross_exchange_state: CrossExchangeState = CrossExchangeState.NOT_AVAILABLE,
        regime: str | None = None,
        shock: str | None = None,
    ) -> PumpDetection:
        as_of = as_of.astimezone(UTC)
        future = [
            item for values in candles.values() for item in values
            if item.close_time > as_of or item.event_time > as_of
        ]
        if future:
            raise FutureEvidenceError("pump detector input contains evidence after as_of")
        evidence = tuple(
            value for symbol in self.configured_symbols
            if (value := self._asset(symbol, candles.get(symbol, ()), as_of)) is not None
        )
        configured = len(self.configured_symbols)
        eligible = len(evidence)
        minimum = max(3, math.ceil(configured * 2 / 3))
        if eligible < minimum:
            return PumpDetection(
                as_of=as_of, state=PumpState.UNKNOWN_DATA, direction=PumpDirection.MIXED,
                event=None, eligible_symbols=eligible, configured_symbols=configured,
                reason=f"only {eligible}/{configured} symbols have 61 closed point-in-time candles",
                asset_evidence=evidence,
            )

        returns15 = [float(item.return_15m_fraction) for item in evidence]
        median15 = _median(returns15)
        direction = (
            PumpDirection.UP if median15 > 0.0002 else
            PumpDirection.DOWN if median15 < -0.0002 else PumpDirection.MIXED
        )
        sign = 1 if direction is PumpDirection.UP else -1 if direction is PumpDirection.DOWN else 0
        participants = tuple(
            item for item in evidence
            if sign and sign * float(item.return_15m_fraction) >= 0.008
        )
        breadth = len(participants) / configured if configured else 0.0
        positive_pct = 100.0 * sum(float(item.return_15m_fraction) > 0 for item in evidence) / configured
        trend_pct = 100.0 * sum(item.above_short_trend for item in evidence) / configured
        volume_values = [float(item.volume_ratio) for item in evidence if item.volume_ratio is not None]
        vol_values = [float(item.realized_volatility_expansion_ratio) for item in evidence if item.realized_volatility_expansion_ratio is not None]
        volume_expansion = _median(volume_values) if volume_values else None
        volatility_expansion = _median(vol_values) if vol_values else None
        btc = next((item for item in evidence if item.symbol is Symbol.BTC_USDT), None)
        eth = next((item for item in evidence if item.symbol is Symbol.ETH_USDT), None)
        leaders = tuple(
            item.symbol for item in sorted(
                evidence, key=lambda item: abs(float(item.return_15m_fraction)), reverse=True
            )[:3]
        )
        btc_eth_confirm = all(
            item is not None and sign * float(item.return_15m_fraction) > 0
            for item in (btc, eth)
        )
        median_abs = abs(median15)
        breakout_share = (
            sum(item.recent_high_breakout if sign > 0 else item.recent_low_breakout for item in evidence)
            / configured
        )
        reversal_share = sum(
            sign * float(item.return_1m_fraction) < -0.004 for item in evidence
        ) / configured if sign else 0.0

        if sign and breadth >= 0.5 and reversal_share >= 0.5 and median_abs >= 0.006:
            state = PumpState.REVERSAL_RISK
        elif breadth >= 0.75 and median_abs >= 0.025 and (volume_expansion or 0) >= 1.5 and (volatility_expansion or 0) >= 1.2:
            state = PumpState.EXTREME_PUMP
        elif breadth >= 0.6 and median_abs >= 0.012 and btc_eth_confirm and ((volume_expansion or 0) >= 1.2 or breakout_share >= 0.5):
            state = PumpState.STRONG_PUMP
        elif breadth >= 0.5 and median_abs >= 0.006:
            state = PumpState.BROAD_MOVE
        elif any(sign * float(item.return_15m_fraction) >= 0.008 for item in evidence) if sign else False:
            state = PumpState.EARLY_EXPANSION
        else:
            state = PumpState.NONE

        event = None
        if state not in {PumpState.NONE, PumpState.UNKNOWN_DATA}:
            onset_minutes = self._onset_minutes(evidence, sign)
            started = as_of - timedelta(minutes=onset_minutes)
            body = {
                "detector_version": DETECTOR_VERSION, "detected_at": as_of,
                "started_at_estimate": started, "direction": direction.value,
                "severity": state.value, "leaders": leaders,
                "participants": [item.symbol for item in participants],
                "evidence_ids": [item.fingerprint for item in evidence],
            }
            event_id = str(uuid.uuid5(_NAMESPACE, fingerprint(body)))
            event_payload = {
                "event_id": event_id, "detector_version": DETECTOR_VERSION,
                "detected_at": as_of, "started_at_estimate": started,
                "direction": direction, "severity": state, "leader_assets": leaders,
                "participating_assets": tuple(item.symbol for item in participants),
                "configured_symbols": configured, "eligible_symbols": eligible,
                "participating_count": len(participants),
                "breadth_fraction": _decimal(breadth), "breadth_percent": _decimal(breadth * 100),
                "percent_universe_positive": _decimal(positive_pct),
                "percent_universe_above_short_trend": _decimal(trend_pct),
                "btc_return_15m_fraction": (btc.return_15m_fraction if btc else None),
                "eth_return_15m_fraction": (eth.return_15m_fraction if eth else None),
                "universe_median_return_15m_fraction": _decimal(median15),
                "volume_expansion_ratio": (_decimal(volume_expansion) if volume_expansion is not None else None),
                "volatility_expansion_ratio": (_decimal(volatility_expansion) if volatility_expansion is not None else None),
                "cross_exchange_state": cross_exchange_state,
                "derivatives_context": "NOT_AVAILABLE",
                "regime": regime, "shock": shock,
                "evidence_ids": tuple(item.fingerprint for item in evidence),
                "detection_latency_seconds": onset_minutes * 60,
                "breadth_denominator_explanation": (
                    f"{len(participants)}/{configured} means participating assets out of "
                    f"the {configured} configured symbols, not the whole crypto market"
                ),
            }
            event = PumpEvent(**event_payload, fingerprint=fingerprint(event_payload))
        return PumpDetection(
            as_of=as_of, state=state, direction=direction, event=event,
            eligible_symbols=eligible, configured_symbols=configured,
            reason=self._reason(state, len(participants), configured, median15),
            asset_evidence=evidence,
        )

    def detect_historical(self, candles: Mapping[Symbol, Sequence[Candle]], *, as_of: datetime, **kwargs) -> PumpDetection:
        point_in_time = {
            symbol: tuple(item for item in values if item.close_time <= as_of and item.event_time <= as_of)
            for symbol, values in candles.items()
        }
        return self.detect(point_in_time, as_of=as_of, **kwargs)

    @staticmethod
    def _asset(symbol: Symbol, values: Sequence[Candle], as_of: datetime) -> PumpAssetEvidence | None:
        closed = sorted((item for item in values if item.is_closed), key=lambda item: item.close_time)
        if len(closed) < 61:
            return None
        selected = closed[-61:]
        if any((right.open_time - left.open_time) != timedelta(minutes=1) for left, right in zip(selected, selected[1:])):
            return None
        closes = [float(item.close) for item in selected]
        highs = [float(item.high) for item in selected]
        lows = [float(item.low) for item in selected]
        volumes = [float(item.volume) for item in selected]
        r1, r5, r15, r60 = (_return(closes, value) for value in (1, 5, 15, 60))
        prior_volume = volumes[-21:-1]
        volume_mean = statistics.fmean(prior_volume) if prior_volume else 0.0
        volume_std = _std(prior_volume)
        volume_ratio = volumes[-1] / volume_mean if volume_mean else None
        volume_z = (volumes[-1] - volume_mean) / volume_std if volume_std else None
        log_returns = [math.log(closes[index] / closes[index - 1]) for index in range(1, len(closes))]
        current_rv = _std(log_returns[-15:])
        prior_rv = _std(log_returns[-30:-15])
        rv_expansion = current_rv / prior_rv if prior_rv else None
        true_ranges = [
            max(highs[index] - lows[index], abs(highs[index] - closes[index - 1]), abs(lows[index] - closes[index - 1]))
            for index in range(1, len(closes))
        ]
        current_atr = statistics.fmean(true_ranges[-14:])
        prior_atr = statistics.fmean(true_ranges[-28:-14])
        atr_expansion = current_atr / prior_atr if prior_atr else None
        body = {
            "symbol": symbol, "as_of": as_of, "return_1m_fraction": _decimal(r1),
            "return_5m_fraction": _decimal(r5), "return_15m_fraction": _decimal(r15),
            "return_60m_fraction": _decimal(r60), "acceleration_fraction": _decimal(r5 - r15 / 3),
            "volume_ratio": _decimal(volume_ratio) if volume_ratio is not None else None,
            "volume_z_score": _decimal(volume_z) if volume_z is not None else None,
            "realized_volatility_expansion_ratio": _decimal(rv_expansion) if rv_expansion is not None else None,
            "atr_expansion_ratio": _decimal(atr_expansion) if atr_expansion is not None else None,
            "recent_high_breakout": closes[-1] > max(highs[-21:-1]),
            "recent_low_breakout": closes[-1] < min(lows[-21:-1]),
            "above_short_trend": closes[-1] > statistics.fmean(closes[-20:]),
        }
        return PumpAssetEvidence(**body, fingerprint=fingerprint(body))

    @staticmethod
    def _onset_minutes(evidence: tuple[PumpAssetEvidence, ...], sign: int) -> int:
        # v1's earliest supported horizon; this is an estimate, not a post-event label.
        if sign and sum(sign * float(item.return_5m_fraction) >= 0.003 for item in evidence) >= len(evidence) / 2:
            return 5
        return 15

    @staticmethod
    def _reason(state: PumpState, participants: int, configured: int, median15: float) -> str:
        return (
            f"{state.value}: participating={participants}/{configured}; "
            f"configured-universe median 15m return={median15:.6f} fraction"
        )
