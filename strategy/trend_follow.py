"""Trend Following strategy: EMA20/50 trend + pullback entry.

Rules (previous closed candle):
- EMA20 > EMA50 (uptrend) and price pulled back below EMA20
  with a green candle -> CALL
- EMA20 < EMA50 (downtrend) and price pulled back above EMA20
  with a red candle -> PUT

Backtest EURUSD 1m 60d: ~50% win rate, below breakeven.
Use at your own risk; evening wick_reject tested better.

Select it in .env with:  IQ_STRATEGY=trend_follow
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal


def _ema(values: Sequence[float], period: int) -> float:
    k = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * k + result * (1 - k)
    return result


class TrendFollowStrategy:
    name = "trend_follow"
    display_name = "Trend Follow"
    candle_size_seconds = 60
    min_candles = 100
    timeframes = (60, 300)

    def __init__(self) -> None:
        self._last_signal_candle: float | None = None

    def _signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < 51:
            return None
        candle = candles[-2]
        if candle.timestamp == self._last_signal_candle:
            return None
        closes = [c.close for c in candles[:-1]]
        ema20 = _ema(closes, 20)
        ema50 = _ema(closes, 50)
        if ema20 > ema50 and candle.close < ema20 \
                and candle.close > candle.open:
            self._last_signal_candle = candle.timestamp
            return Signal("call", "trend_follow: uptrend pullback")
        if ema20 < ema50 and candle.close > ema20 \
                and candle.close < candle.open:
            self._last_signal_candle = candle.timestamp
            return Signal("put", "trend_follow: downtrend pullback")
        return None

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        return self._signal(candles)

    def signal_mtf(self, data: dict[int, list[Candle]]) -> Optional[Signal]:
        return self._signal(data.get(60) or [])
