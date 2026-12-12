"""Strategy interface: candles in, call/put/None signal out.

Only strategies live in the strategy/ folder.  Everything else (config,
client, orders, risk, trader, design) lives in main/.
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
    direction: str  # call | put
    reason: str


class Strategy(Protocol):
    name: str
    display_name: str

    @property
    def params_summary(self) -> str:
        ...

    def signal(self, candles: Sequence[Candle]) -> Optional[Signal]:
        ...
