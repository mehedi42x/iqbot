"""Bollinger Band fade + RSI filter, 1-minute timeframe.

Backtest/research candidate (not guaranteed):
- Close below lower Bollinger(10,2.5) band and RSI(14) < 35 -> CALL
- Close above upper Bollinger(10,2.5) band and RSI(14) > 65 -> PUT
- Otherwise no trade. One trade per candle.

Select it in .env with:  IQ_STRATEGY=bb_fade
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

from .base import Candle, Signal


def _rsi(closes: Sequence[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains = losses = 0.0
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        if i <= period:
            gains += max(diff, 0) / period
            losses += max(-diff, 0) / period
        else:
            gains = (gains * (period - 1) + max(diff, 0)) / period
            losses = (losses * (period - 1) + max(-diff, 0)) / period
    if losses == 0:
        return 100.0
    return 100 - 100 / (1 + gains / losses)


class BbFadeStrategy:
    name = "bb_fade"
    display_name = "BB Fade + RSI"
    candle_size_seconds = 60
    min_candles = 100

    def __init__(self) -> None:
        self._last_signal_candle: float | None = None

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < 21:
            return None
        candle = candles[-2] if len(candles) >= 2 else candles[-1]
        if candle.timestamp == self._last_signal_candle:
            return None
        closes = [c.close for c in candles[:-1]]
        window = closes[-10:]
        mean = sum(window) / 10
        sd = math.sqrt(sum((x - mean) ** 2 for x in window) / 10)
        upper, lower = mean + 2.5 * sd, mean - 2.5 * sd
        rsi = _rsi(closes)
        if candle.close < lower and rsi < 45:
            self._last_signal_candle = candle.timestamp
            return Signal("call", f"bb_fade: below lower band, RSI {rsi:.0f}")
        if candle.close > upper and rsi > 55:
            self._last_signal_candle = candle.timestamp
            return Signal("put", f"bb_fade: above upper band, RSI {rsi:.0f}")
        return None
