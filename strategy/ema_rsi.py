"""EMA + RSI starter strategy — complete signal generation lives here.

All indicator parameters (EMA periods, RSI period/bands, timeframe,
candle count) are internal to this file: the bot never sees, shows
or configures them.  The strategy only hands the bot a finished
Signal(direction, reason) or None.

No strategy here is claimed profitable: binary/turbo payouts mean
the win rate must beat the payout breakeven (e.g. >55.6% at 80%
payout) just to break even.
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal


def ema(values: Sequence[float], period: int) -> list[float]:
    if period <= 0:
        raise ValueError("period must be positive")
    if not values:
        return []
    k = 2.0 / (period + 1)
    result = [float(values[0])]
    for value in values[1:]:
        result.append(float(value) * k + result[-1] * (1 - k))
    return result


def rsi(values: Sequence[float], period: int = 14) -> Optional[float]:
    """Wilder-style RSI of the last value; None when not enough data."""
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) < period + 1:
        return None
    gains, losses = [], []
    for prev, cur in zip(values, values[1:]):
        change = float(cur) - float(prev)
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


class EmaRsiStrategy:
    """Starter trend-following signal: fast EMA above slow EMA with RSI
    in a healthy (not overbought) band -> call; mirror image -> put."""

    name = "ema_rsi"
    display_name = "EMA + RSI"
    candle_size_seconds = 60  # timeframe this strategy trades on

    def __init__(
        self,
        fast_period: int = 9,
        slow_period: int = 21,
        rsi_period: int = 14,
        rsi_call_band: tuple[float, float] = (52.0, 70.0),
        rsi_put_band: tuple[float, float] = (30.0, 48.0),
    ) -> None:
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.rsi_period = rsi_period
        self.rsi_call_band = rsi_call_band
        self.rsi_put_band = rsi_put_band

    @property
    def min_candles(self) -> int:
        # Enough history for the indicators to warm up properly;
        # the bot fetches exactly this many candles.
        return max(100, self.slow_period + 2, self.rsi_period + 3)

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < self.min_candles:
            return None
        closes = [c.close for c in candles]
        fast = ema(closes, self.fast_period)[-1]
        slow = ema(closes, self.slow_period)[-1]
        current_rsi = rsi(closes, self.rsi_period)
        if current_rsi is None:
            return None
        if fast > slow and self.rsi_call_band[0] <= current_rsi <= self.rsi_call_band[1]:
            return Signal("call", f"EMA{self.fast_period}>EMA{self.slow_period}, RSI={current_rsi:.1f}")
        if fast < slow and self.rsi_put_band[0] <= current_rsi <= self.rsi_put_band[1]:
            return Signal("put", f"EMA{self.fast_period}<EMA{self.slow_period}, RSI={current_rsi:.1f}")
        return None
