"""Trendline Touch strategy (Mehedi's rule), 1-minute timeframe.

- Draw support trendline through the last two swing lows and
  resistance trendline through the last two swing highs.
- Price touches support line + green confirmation candle -> BUY
- Price touches resistance line + red confirmation candle -> SELL
- Trending market only: uptrend support-line touch buy,
downtrend resistance-line touch sell. No sideways S/R.

Backtest EURUSD 1m 60d: ~49% win rate, below breakeven.

Select it in .env with:  IQ_STRATEGY=trendline_touch
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal

LOOKBACK = 60
TOLERANCE = 0.00005


def _line_value(p1, p2, x: int) -> float:
    if p2[0] == p1[0]:
        return p1[1]
    return p1[1] + (p2[1] - p1[1]) * (x - p1[0]) / (p2[0] - p1[0])


class TrendlineTouchStrategy:
    name = "trendline_touch"
    display_name = "Trendline Touch"
    candle_size_seconds = 60
    min_candles = 100

    def __init__(self) -> None:
        self._last_signal_candle: float | None = None

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < LOOKBACK + 5:
            return None
        hist = list(candles[:-1])
        candle = hist[-1]
        if candle.timestamp == self._last_signal_candle:
            return None
        i = len(hist) - 1
        lows = [c.low for c in hist]
        highs = [c.high for c in hist]
        swing_lows = [(j, lows[j]) for j in range(i - LOOKBACK, i - 2)
                      if lows[j] == min(lows[j - 2:j + 3])]
        swing_highs = [(j, highs[j]) for j in range(i - LOOKBACK, i - 2)
                       if highs[j] == max(highs[j - 2:j + 3])]
        closes = [c.close for c in hist]
        def _ema(vals, period):
            k = 2.0 / (period + 1); r = vals[0]
            for v in vals[1:]: r = v * k + r * (1 - k)
            return r
        uptrend = _ema(closes, 20) > _ema(closes, 50)
        if uptrend and len(swing_lows) >= 2:
            support = _line_value(swing_lows[-2], swing_lows[-1], i)
            if candle.low <= support + TOLERANCE \
                    and candle.close > candle.open \
                    and candle.close > support:
                self._last_signal_candle = candle.timestamp
                return Signal("call",
                              "trendline_touch: support touch + green")
        if not uptrend and len(swing_highs) >= 2:
            resistance = _line_value(swing_highs[-2], swing_highs[-1], i)
            if candle.high >= resistance - TOLERANCE \
                    and candle.close < candle.open \
                    and candle.close < resistance:
                self._last_signal_candle = candle.timestamp
                return Signal("put",
                              "trendline_touch: resistance touch + red")
        return None
