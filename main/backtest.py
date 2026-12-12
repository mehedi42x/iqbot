"""Backtest only.  Asks the main bot/broker ONLY for candle data;
everything else (asset resolve, strategy run, result) is done here.
Main bot code is not changed for backtest."""
from __future__ import annotations

from strategy.base import Candle


def run_backtest(candles: list[Candle], strategy, payout_percent: float = 86.0,
                 amount: float = 1.0, progress=None, config=None) -> dict:
    wins = losses = ties = 0
    profit = 0.0
    stake = amount
    step = 0
    day = None
    day_trades = 0
    day_profit = 0.0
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
        if (signal.direction == "call") == (exit_price > entry):
            wins += 1
            gain = stake * payout_percent / 100
            profit += gain
            day_profit += gain
            stake, step = amount, 0
        else:
            losses += 1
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
    total = wins + losses
    return {
        "trades": total, "wins": wins, "losses": losses, "ties": ties,
        "win_rate": round(wins / total * 100, 1) if total else 0.0,
        "profit": round(profit, 2),
        "breakeven": round(100 / (1 + payout_percent / 100), 2),
    }


def resolve_asset(catalog, symbol: str, mode: str):
    """EURUSD (real) is EURUSD-OP on server; OTC stays separate."""
    asset = catalog.lookup(symbol, mode)
    if asset is not None:
        return asset
    return catalog.require(symbol + "-OP", mode)
