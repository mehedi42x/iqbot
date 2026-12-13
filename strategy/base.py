"""Strategy interface: candles in, call/put/None signal out.

Architecture split (Mehedi's rule): the strategy generates the
COMPLETE signal — every indicator and parameter lives inside the
strategy/ folder and is never shown in the bot's card or config.
The bot (main/) generates no signals; it only fetches the candles
the strategy asks for, then validates, risk-checks, places, tracks
and journals the order.  Everything else (config, client, orders,
risk, trader, design) lives in main/.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol, Sequence


@dataclass
class Candle:
    timestamp: float
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @classmethod
    def from_payload(cls, row: dict) -> "Candle":
        # Server field spellings vary (unverified): accept common aliases.
        def pick(*keys: str, default: float = 0.0) -> float:
            for key in keys:
                if isinstance(row.get(key), (int, float)):
                    return float(row[key])
            return default

        return cls(
            timestamp=pick("timestamp", "time", "from", "at"),
            open=pick("open", "o"),
            high=pick("high", "max", "h"),
            low=pick("low", "min", "l"),
            close=pick("close", "c"),
            volume=pick("volume", "v"),
        )


@dataclass
class Signal:
    direction: str  # call | put | close
    reason: str
    # Strategy is free/independent: it decides expiry itself.
    # None = use strategy.expiry_minutes, else config default.
    duration_minutes: int | None = None


class Strategy(Protocol):
    """What the bot needs from a strategy — nothing about indicators.

    ``candle_size_seconds`` is the timeframe the strategy wants and
    ``min_candles`` is how many candles it needs (including any
    indicator warm-up, which only the strategy knows about).  The
    bot fetches exactly that and hands the candles to ``signal()``.
    """

    name: str
    display_name: str
    candle_size_seconds: int
    min_candles: int
    # Optional multi-timeframe: e.g. timeframes = (60, 300, 900)
    # Strategy then gets signal_mtf({60: [...], 300: [...], ...}).
    timeframes: tuple[int, ...] = ()
    # Strategy decides trade expiry (minutes); bot obeys.
    expiry_minutes: int = 1

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        """Return Signal(direction, reason) or None for no trade."""
        ...
