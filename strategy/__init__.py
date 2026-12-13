"""Strategies only. Add new strategy modules here, nothing else.

Registry: ``IQ_STRATEGY`` in .env selects a strategy by id
(e.g. ``ema_rsi``).  ``get_strategy(name)`` builds it;
``available_strategies()`` lists the ids for config validation/errors.
"""
from .base import Candle, Signal, Strategy
from .bb_fade import BbFadeStrategy
from .demo import DemoStrategy
from .ema_minmax import EmaMinMaxStrategy
from .trend_follow import TrendFollowStrategy
from .trendline_touch import TrendlineTouchStrategy
from .wick_reject import WickRejectStrategy
from .footprint import FootprintAbsorption
from .ema_rsi import EmaRsiStrategy, ema, rsi

_REGISTRY = {
    "footprint": FootprintAbsorption,
    EmaRsiStrategy.name: EmaRsiStrategy,
    DemoStrategy.name: DemoStrategy,
    EmaMinMaxStrategy.name: EmaMinMaxStrategy,
    BbFadeStrategy.name: BbFadeStrategy,
    WickRejectStrategy.name: WickRejectStrategy,
    TrendFollowStrategy.name: TrendFollowStrategy,
    TrendlineTouchStrategy.name: TrendlineTouchStrategy,
}


class UnknownStrategyError(ValueError):
    """Raised when IQ_STRATEGY names a strategy that does not exist."""


def _normalize(name: str) -> str:
    return (name or "").strip().lower().replace("-", "_").replace(" ", "_")


def available_strategies() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def get_strategy(name: str) -> Strategy:
    key = _normalize(name)
    cls = _REGISTRY.get(key)
    if cls is None:
        raise UnknownStrategyError(
            f"unknown strategy {name!r} (IQ_STRATEGY); "
            f"available strategies: {', '.join(available_strategies())}"
        )
    return cls()


__all__ = [
    "Candle", "Signal", "Strategy", "EmaRsiStrategy", "DemoStrategy",
    "EmaMinMaxStrategy", "BbFadeStrategy", "WickRejectStrategy", "TrendFollowStrategy", "TrendlineTouchStrategy",
    "ema", "rsi",
    "UnknownStrategyError", "available_strategies", "get_strategy",
]
