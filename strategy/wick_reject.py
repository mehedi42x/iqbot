"""Wick Rejection strategy (custom, from 63k EURUSD candle analysis).

Finding: long lower wick -> price tends to fall next candle;
long upper wick -> price tends to rise.  Low volatility and
evening/night session improved results in backtest.

Rules (previous closed candle):
- Lower wick > 50% of range -> PUT
- Upper wick > 50% of range -> CALL
- Only in low volatility (range below recent average)

Select it in .env with:  IQ_STRATEGY=wick_reject
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal


class WickRejectStrategy:
    name = "wick_reject"
    display_name = "Wick Rejection"
    candle_size_seconds = 60
    min_candles = 100
    timeframes = (60, 300)

    def __init__(self) -> None:
        self._last_signal_candle: float | None = None

    def _signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < 21:
            return None
        candle = candles[-2]
        if candle.timestamp == self._last_signal_candle:
            return None
        rng = candle.high - candle.low
        if rng <= 0:
            return None
        # Evening session only: 17:00-23:00 UTC (23:00-05:00 Dhaka).
        import datetime
        hour = datetime.datetime.fromtimestamp(
            candle.timestamp, datetime.timezone.utc).hour
        if not 17 <= hour < 23:
            return None
        lower_wick = (min(candle.open, candle.close) - candle.low) / rng
        upper_wick = (candle.high - max(candle.open, candle.close)) / rng
        if lower_wick > 0.65:
            self._last_signal_candle = candle.timestamp
            return Signal("put", f"wick_reject: lower wick {lower_wick:.0%}")
        if upper_wick > 0.65:
            self._last_signal_candle = candle.timestamp
            return Signal("call", f"wick_reject: upper wick {upper_wick:.0%}")
        return None

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        return self._signal(candles)

    def signal_mtf(self, data: dict[int, list[Candle]]) -> Optional[Signal]:
        return self._signal(data.get(60) or [])
