"""Demo strategy — test only, NOT a real trading strategy.

Rule (Mehedi's test rule):
- Running candle GREEN (close > open) -> next trade BUY (call)
- Running candle RED   (close < open) -> next trade SELL (put)
- Flat candle (close == open)         -> no signal

Select it in .env with:  IQ_STRATEGY=demo
"""
from __future__ import annotations

from typing import Optional, Sequence

from .base import Candle, Signal


class DemoStrategy:
    name = "demo"
    display_name = "Demo (candle colour)"
    candle_size_seconds = 60
    min_candles = 1

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        if not candles:
            return None
        running = candles[-1]
        if running.close > running.open:
            return Signal("call",
                          f"demo: running candle green "
                          f"({running.open} -> {running.close}), buy")
        if running.close < running.open:
            return Signal("put",
                          f"demo: running candle red "
                          f"({running.open} -> {running.close}), sell")
        return None
