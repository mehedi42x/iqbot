"""EMA Min/Max strategy (Mehedi's rule), 1-minute timeframe.

Two EMA(3) lines:
- GREEN line = EMA 3 of candle MINIMUM (low)
- RED line   = EMA 3 of candle MAXIMUM (high)

Rules:
- Green candle AND whole candle above green EMA line, no touch
  (candle low > green line)
  -> BUY (call) for the next candle.
- Red candle AND whole candle below red EMA line, no touch
  (candle high < red line)
  -> SELL (put) for the next candle.
- Otherwise no trade.

Select it in .env with:  IQ_STRATEGY=ema_minmax
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal

EMA_PERIOD = 3


def _ema(values: Sequence[float], period: int = EMA_PERIOD) -> float:
    k = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * k + result * (1 - k)
    return result


class EmaMinMaxStrategy:
    name = "ema_minmax"
    display_name = "EMA Min/Max"
    candle_size_seconds = 60
    min_candles = 10

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if len(candles) < 3:
            return None
        green_line = _ema([c.low for c in candles])    # minimum EMA
        red_line = _ema([c.high for c in candles])     # maximum EMA
        candle = candles[-1]
        if candle.close > candle.open and candle.low > green_line:
            return Signal(
                "call",
                f"ema_minmax: green candle above green EMA3(min) "
                f"{green_line:.5f}, buy")
        if candle.close < candle.open and candle.high < red_line:
            return Signal(
                "put",
                f"ema_minmax: red candle below red EMA3(max) "
                f"{red_line:.5f}, sell")
        return None
