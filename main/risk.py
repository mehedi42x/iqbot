"""Risk manager: stake cap, daily limits, duplicate block, kill switch."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from .config import Config


class RiskBlocked(Exception):
    """Raised when a risk rule forbids placing another trade."""


@dataclass
class RiskManager:
    config: Config
    trades_today: int = 0
    realized_pnl_today: float = 0.0
    _day: date = field(default_factory=date.today)
    _last_order_key: Optional[tuple] = None
    _last_order_at: float = 0.0

    def _roll_day(self, now_ts: float) -> None:
        today = date.fromtimestamp(now_ts)
        if today != self._day:
            self._day = today
            self.trades_today = 0
            self.realized_pnl_today = 0.0

    def kill_switch_active(self) -> bool:
        return Path(self.config.kill_switch_file).exists()

    def check(
        self,
        *,
        amount: float,
        asset_symbol: str,
        direction: str,
        trade_type: str,
        open_trades: int,
        now_ts: Optional[float] = None,
    ) -> None:
        """Raise RiskBlocked if any rule forbids this order."""
        now = time.time() if now_ts is None else now_ts
        self._roll_day(now)
        if self.kill_switch_active():
            raise RiskBlocked(
                f"kill switch file {self.config.kill_switch_file!r} exists - "
                "delete it to allow trading again"
            )
        if amount <= 0:
            raise RiskBlocked("amount must be positive")
        if self.config.smart_mode and amount > self.config.max_stake:
            raise RiskBlocked(
                f"amount {amount} exceeds max stake {self.config.max_stake}"
            )
        if open_trades >= self.config.max_open_trades:
            raise RiskBlocked(
                f"already {open_trades} open trade(s), limit is "
                f"{self.config.max_open_trades}"
            )
        if self.config.smart_mode and self.trades_today >= self.config.max_trades_per_day:
            raise RiskBlocked(
                f"max trades per day reached ({self.config.max_trades_per_day})"
            )
        if (
            self.config.smart_mode
            and self.config.daily_loss_limit > 0
            and self.realized_pnl_today <= -abs(self.config.daily_loss_limit)
        ):
            raise RiskBlocked(
                f"daily loss limit hit (pnl {self.realized_pnl_today:.2f}, "
                f"limit -{self.config.daily_loss_limit:.2f})"
            )
        if (
            self.config.smart_mode
            and self.config.daily_profit_target > 0
            and self.realized_pnl_today >= self.config.daily_profit_target
        ):
            raise RiskBlocked(
                f"daily profit target hit (pnl "
                f"{self.realized_pnl_today:.2f}, target "
                f"{self.config.daily_profit_target:.2f})"
            )
        key = (asset_symbol.upper(), direction.lower(), trade_type.lower(), amount)
        if (
            key == self._last_order_key
            and now - self._last_order_at < self.config.duplicate_window_seconds
        ):
            raise RiskBlocked(
                "duplicate order blocked: identical order placed "
                f"{now - self._last_order_at:.0f}s ago "
                f"(window {self.config.duplicate_window_seconds}s)"
            )

    def record_order(
        self,
        *,
        asset_symbol: str,
        direction: str,
        trade_type: str,
        amount: float,
        now_ts: Optional[float] = None,
    ) -> None:
        now = time.time() if now_ts is None else now_ts
        self._roll_day(now)
        self.trades_today += 1
        self._last_order_key = (
            asset_symbol.upper(), direction.lower(), trade_type.lower(), amount
        )
        self._last_order_at = now

    def record_result(self, profit: float, now_ts: Optional[float] = None) -> None:
        now = time.time() if now_ts is None else now_ts
        self._roll_day(now)
        self.realized_pnl_today += float(profit)

    def should_stop(self, now_ts: Optional[float] = None) -> Optional[str]:
        """Return a stop reason for the auto loop, or None to continue."""
        now = time.time() if now_ts is None else now_ts
        self._roll_day(now)
        if self.kill_switch_active():
            return "kill switch file present"
        if self.config.smart_mode and self.trades_today >= self.config.max_trades_per_day:
            return "max trades per day reached"
        if (
            self.config.smart_mode
            and self.config.daily_loss_limit > 0
            and self.realized_pnl_today <= -abs(self.config.daily_loss_limit)
        ):
            return "daily loss limit hit"
        if (
            self.config.smart_mode
            and self.config.daily_profit_target > 0
            and self.realized_pnl_today >= self.config.daily_profit_target
        ):
            return "daily profit target hit"
        return None
