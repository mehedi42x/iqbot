"""Backtest only.  Asks the main bot/broker ONLY for candle data;
everything else (asset resolve, strategy run, result) is done here.
Main bot code is not changed for backtest."""
from __future__ import annotations

import json
from pathlib import Path

from strategy.base import Candle


def cache_path(asset_symbol: str, size_seconds: int) -> Path:
    name = asset_symbol.replace("/", "").replace("-", "_")
    return Path("data") / f"candles-{name}-{size_seconds}s.json"


def load_cached(asset_symbol: str, size_seconds: int) -> list[Candle]:
    path = cache_path(asset_symbol, size_seconds)
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [Candle(**row) for row in rows]


def save_cached(asset_symbol: str, size_seconds: int,
                candles: list[Candle]) -> None:
    path = cache_path(asset_symbol, size_seconds)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"timestamp": c.timestamp, "open": c.open, "high": c.high,
             "low": c.low, "close": c.close, "volume": c.volume}
            for c in candles]
    path.write_text(json.dumps(rows), encoding="utf-8")


def merge_candles(old: list[Candle], new: list[Candle]) -> list[Candle]:
    merged = {c.timestamp: c for c in old}
    for candle in new:
        merged[candle.timestamp] = candle
    return sorted(merged.values(), key=lambda c: c.timestamp)


def run_backtest(candles: list[Candle], strategy, payout_percent: float = 86.0,
                 amount: float = 1.0, progress=None, config=None) -> dict:
    wins = losses = ties = 0
    profit = 0.0
    stake = amount
    step = 0
    day = None
    day_trades = 0
    day_profit = 0.0
    peak = trough = max_drawdown = 0.0
    max_stake_used = amount
    best_streak = worst_streak = streak = 0
    # Fresh strategy instance state per run if possible.
    try:
        strategy = type(strategy)()
    except Exception:
        pass
    warmup = max(100, getattr(strategy, "min_candles", 100))
    for i in range(warmup, len(candles) - 1):
        if progress and i % 200 == 0:
            progress(i - warmup, max(1, len(candles) - warmup))
        window = candles[max(0, i - 199):i + 2]
        timeframes = tuple(getattr(strategy, "timeframes", ()) or ())
        if timeframes and hasattr(strategy, "signal_mtf"):
            signal = strategy.signal_mtf(
                {tf: resample(window, tf) for tf in timeframes})
        else:
            signal = strategy.signal(window)
        if signal is None:
            continue
        # Settings exactly as live: Smart Mode limits + Martingale.
        candle_day = int(candles[i].timestamp // 86400)
        if candle_day != day:
            day, day_trades, day_profit = candle_day, 0, 0.0
        if config is not None and config.smart_mode:
            if day_trades >= config.max_trades_per_day:
                continue
            if day_profit <= -abs(config.daily_loss_limit):
                continue
            if config.daily_profit_target and \
                    day_profit >= config.daily_profit_target:
                continue
            stake = min(stake, config.max_stake)
        entry = candles[i + 1].open or candles[i].close
        exit_price = candles[i + 1].close
        if exit_price == entry:
            ties += 1
            continue
        day_trades += 1
        max_stake_used = max(max_stake_used, stake)
        if (signal.direction == "call") == (exit_price > entry):
            wins += 1
            streak = streak + 1 if streak > 0 else 1
            best_streak = max(best_streak, streak)
            gain = stake * payout_percent / 100
            profit += gain
            day_profit += gain
            stake, step = amount, 0
        else:
            losses += 1
            streak = streak - 1 if streak < 0 else -1
            worst_streak = min(worst_streak, streak)
            profit -= stake
            day_profit -= stake
            if config is not None and config.martingale:
                step += 1
                if config.martingale_max_steps and \
                        step > config.martingale_max_steps:
                    stake, step = amount, 0
                else:
                    stake = stake * config.martingale_multiplier
            else:
                stake = amount
        peak = max(peak, profit)
        trough = min(trough, profit)
        max_drawdown = max(max_drawdown, peak - profit)
    total = wins + losses
    return {
        "trades": total, "wins": wins, "losses": losses, "ties": ties,
        "win_rate": round(wins / total * 100, 1) if total else 0.0,
        "profit": round(profit, 2),
        "breakeven": round(100 / (1 + payout_percent / 100), 2),
        "max_profit": round(peak, 2),
        "max_loss": round(trough, 2),
        "max_drawdown": round(max_drawdown, 2),
        "max_stake_used": round(max_stake_used, 2),
        "best_streak": best_streak,
        "worst_streak": abs(worst_streak),
        "candles": len(candles),
    }


def resolve_asset(catalog, symbol: str, mode: str):
    """EURUSD (real) is EURUSD-OP on server; OTC stays separate."""
    asset = catalog.lookup(symbol, mode)
    if asset is not None:
        return asset
    return catalog.require(symbol + "-OP", mode)


def resample(candles: list[Candle], size_seconds: int) -> list[Candle]:
    """Aggregate 1-minute candles into a higher timeframe."""
    buckets: dict[int, list[Candle]] = {}
    for candle in candles:
        key = int(candle.timestamp // size_seconds) * size_seconds
        buckets.setdefault(key, []).append(candle)
    out = []
    for key in sorted(buckets):
        rows = buckets[key]
        out.append(Candle(timestamp=float(key), open=rows[0].open,
                          high=max(r.high for r in rows),
                          low=min(r.low for r in rows),
                          close=rows[-1].close,
                          volume=sum(r.volume for r in rows)))
    return out
