"""Footprint absorption + delta divergence strategy.

Uses real executed trades (buy/sell tagged) and the pending order
book from a third-party feed (Kraken). Signal only when aggressive
flow is absorbed at a big pending wall and delta flips.
"""
from __future__ import annotations
from .base import Candle, Signal

class FootprintAbsorption:
    name = "footprint"
    display_name = "Footprint Absorption"
    candle_size_seconds = 60
    min_candles = 20
    timeframes = (60,)
    expiry_minutes = 1

    def signal(self, candles: list[Candle]):
        return None  # needs footprint data; see footprint_signal

    def footprint_signal(self, candles, trades, book):
        if len(candles) < 20 or not trades or not book:
            return None
        price = candles[-1].close
        recent = trades[-200:]
        buy_vol = sum(t["volume"] for t in recent if t["side"] == "b")
        sell_vol = sum(t["volume"] for t in recent if t["side"] == "s")
        total = buy_vol + sell_vol
        if total <= 0:
            return None
        delta_ratio = (buy_vol - sell_vol) / total
        # Biggest pending walls near price (within 10 pips)
        pip = 0.0001
        bid_wall = max((v for p, v in book["bids"] if price - p <= 10 * pip), default=0)
        ask_wall = max((v for p, v in book["asks"] if p - price <= 10 * pip), default=0)
        avg_level = total / max(1, len(recent))
        # Absorption: heavy selling into a big bid wall, price holding
        if delta_ratio < -0.35 and bid_wall > avg_level * 50:
            if candles[-1].close >= candles[-2].close:
                return Signal("call", "footprint absorption: sell absorbed at bid wall, delta flip", 1)
        if delta_ratio > 0.35 and ask_wall > avg_level * 50:
            if candles[-1].close <= candles[-2].close:
                return Signal("put", "footprint absorption: buy absorbed at ask wall, delta flip", 1)
        # Stacked imbalance: strong one-sided flow with price moving
        if delta_ratio > 0.6 and candles[-1].close > candles[-1].open:
            return Signal("call", "footprint stacked buy imbalance", 1)
        if delta_ratio < -0.6 and candles[-1].close < candles[-1].open:
            return Signal("put", "footprint stacked sell imbalance", 1)
        return None
