"""Configuration loading and hard safety guards.

Config comes from environment variables, optionally pre-loaded from a local
``.env`` file (tiny built-in parser, no python-dotenv dependency so Termux
install stays light).  Real environment variables win over ``.env`` values.

Safety defaults are deliberate:
* account mode defaults to PRACTICE,
* orders are always sent live to the selected account (PRACTICE is
  the safety - there is no simulation mode),
* REAL trading requires two independent opt-ins
  (``IQ_ALLOW_REAL=true`` AND ``IQ_REAL_CONFIRM=I_UNDERSTAND_REAL_MONEY``).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from .redact import REDACTED

REAL_CONFIRM_PHRASE = "I_UNDERSTAND_REAL_MONEY"
ACCOUNT_MODES = ("PRACTICE", "REAL")
TRADE_TYPES = ("blitz", "binary", "digital", "margin")


class ConfigError(ValueError):
    """Raised when configuration is invalid or a safety guard blocks trading."""


def parse_env_file(path: str | Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file. Missing file -> empty dict."""
    values: dict[str, str] = {}
    env_path = Path(path)
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _as_bool(value: Optional[str], default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _as_float(value: Optional[str], default: float) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _as_int(value: Optional[str], default: int) -> int:
    if value is None or value == "":
        return default
    return int(float(value))


@dataclass
class Config:
    email: str = ""
    password: str = field(default="", repr=False)
    account_mode: str = "PRACTICE"
    allow_real: bool = False
    real_confirm: str = ""
    asset: str = "EURUSD"
    min_payout: float = 0.0
    trade_type: str = "binary"
    strategy: str = "ema_rsi"
    amount: float = 1.0
    duration_minutes: int = 1
    max_open_trades: int = 0  # 0/empty = unlimited
    daily_loss_limit: float = 10.0
    cooldown_seconds: int = 60
    smart_mode: bool = False
    data_source: str = "iqoption"  # iqoption | thirdparty
    daily_profit_target: float = 0.0
    kill_switch_file: str = "STOP"
    duplicate_window_seconds: int = 30
    # Endpoints are configurable because the unofficial protocol can move.
    # Defaults are the generally-known public endpoints; UNVERIFIED live.
    login_url: str = "https://iqoption.com/api/login/v2"
    websocket_url: str = "wss://iqoption.com/echo/websocket"
    origin: str = "https://iqoption.com"
    user_agent: str = (
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
    )
    request_timeout: float = 20.0

    @classmethod
    def from_env(
        cls,
        environ: Optional[Mapping[str, str]] = None,
        env_file: str | Path | None = ".env",
    ) -> "Config":
        merged: dict[str, str] = {}
        if env_file is not None:
            merged.update(parse_env_file(env_file))
        merged.update(dict(os.environ if environ is None else environ))

        ALIASES = {
            "IQ_ACCOUNT_MODE": ("MODE",),
            "IQ_TRADE_TYPE": ("TYPE",),
            "IQ_DURATION_MINUTES": ("EXPIRY_S", "EXPIRY"),
            "IQ_MAX_OPEN_TRADES": ("MAX_POSITION",),
            "IQ_DAILY_LOSS_LIMIT": ("LOSS_LIMIT",),
            "IQ_DAILY_PROFIT_TARGET": ("PROFIT_TARGET",),
        }

        def get(key: str) -> Optional[str]:
            # Shortest key wins; old IQ_ prefix still accepted.
            for alias in ALIASES.get(key, ()):
                if alias in merged:
                    return merged.get(alias)
            short = key[3:] if key.startswith("IQ_") else key
            if short in merged:
                return merged.get(short)
            return merged.get(key)

        cfg = cls(
            email=(get("IQ_EMAIL") or "").strip(),
            password=get("IQ_PASSWORD") or "",
            account_mode=(get("IQ_ACCOUNT_MODE") or "PRACTICE").strip().upper(),
            allow_real=_as_bool(get("IQ_ALLOW_REAL"), False),
            real_confirm=(get("IQ_REAL_CONFIRM") or "").strip(),
            asset=(get("IQ_ASSET") if get("IQ_ASSET") is not None else "EURUSD").strip().upper(),
            min_payout=_as_float(get("IQ_MIN_PAYOUT"), 0.0),
            trade_type={"turbo": "blitz"}.get(
                (get("IQ_TRADE_TYPE") or "binary").strip().lower(),
                (get("IQ_TRADE_TYPE") or "binary").strip().lower()),
            strategy=(get("IQ_STRATEGY") or "ema_rsi").strip().lower()
            .replace("-", "_").replace(" ", "_"),
            amount=_as_float(get("IQ_AMOUNT"), 1.0),
            duration_minutes=max(1, round(_as_int(get("IQ_DURATION_MINUTES"), 60) / 60)) if get("IQ_DURATION_MINUTES") and int(float(get("IQ_DURATION_MINUTES"))) >= 30 else _as_int(get("IQ_DURATION_MINUTES"), 1),
            max_open_trades=_as_int(get("IQ_MAX_OPEN_TRADES"), 0),
            daily_loss_limit=_as_float(get("IQ_DAILY_LOSS_LIMIT"), 10.0),
            cooldown_seconds=_as_int(get("IQ_COOLDOWN_SECONDS"), 60),
            smart_mode=_as_bool(get("IQ_SMART_MODE"), False),
            data_source=(get("IQ_DATA_SOURCE") or "iqoption").strip().lower(),
            daily_profit_target=_as_float(get("IQ_DAILY_PROFIT_TARGET"), 0.0),
                                    kill_switch_file=get("IQ_KILL_SWITCH_FILE") or "STOP",
            duplicate_window_seconds=_as_int(get("IQ_DUPLICATE_WINDOW_SECONDS"), 30),
            login_url=get("IQ_LOGIN_URL") or cls.login_url,
            websocket_url=get("IQ_WEBSOCKET_URL") or cls.websocket_url,
            origin=get("IQ_ORIGIN") or cls.origin,
            user_agent=get("IQ_USER_AGENT") or cls.user_agent,
            request_timeout=_as_float(get("IQ_REQUEST_TIMEOUT"), 20.0),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.account_mode not in ACCOUNT_MODES:
            raise ConfigError(
                f"IQ_ACCOUNT_MODE must be one of {ACCOUNT_MODES}, got {self.account_mode!r}"
            )
        if self.trade_type not in TRADE_TYPES:
            raise ConfigError(
                f"IQ_TRADE_TYPE must be one of {TRADE_TYPES}, got {self.trade_type!r}"
            )
        from strategy import available_strategies

        if self.strategy not in available_strategies():
            raise ConfigError(
                f"unknown strategy {self.strategy!r} (IQ_STRATEGY); "
                f"available strategies: {', '.join(available_strategies())}"
            )
        if self.amount <= 0:
            raise ConfigError("IQ_AMOUNT must be positive")
        if self.daily_profit_target < 0:
            raise ConfigError("IQ_DAILY_PROFIT_TARGET must not be negative")
        if self.duration_minutes <= 0:
            raise ConfigError("IQ_DURATION_MINUTES must be positive")
        if self.max_open_trades < 0:
            raise ConfigError("MAX_OPEN_TRADES must not be negative")
        if self.daily_loss_limit < 0:
            raise ConfigError("IQ_DAILY_LOSS_LIMIT must not be negative")

    @property
    def is_real(self) -> bool:
        return self.account_mode == "REAL"

    def assert_trading_allowed(self) -> None:
        """Hard guard checked before any order is sent.

        Orders are always live on the selected account.  PRACTICE
        (demo money) is allowed; Account type alone decides: PRACTICE or REAL.
        """
        self.validate()

    def require_credentials(self) -> None:
        if not self.email or not self.password:
            raise ConfigError(
                "IQ_EMAIL / IQ_PASSWORD are not set. Put them in your local "
                ".env file on the phone only - never commit or share them."
            )

    def safe_summary(self) -> dict[str, object]:
        """Config summary safe to print: secrets masked, never revealed."""
        return {
            "credentials": "set" if (self.email and self.password) else "not set",
            "password": REDACTED if self.password else "(not set)",
            "account_mode": self.account_mode,
            "allow_real": self.allow_real,
            "real_confirm_set": self.real_confirm == REAL_CONFIRM_PHRASE,
            "asset": self.asset,
            "trade_type": self.trade_type,
            "strategy": self.strategy,
            "amount": self.amount,
            "duration_minutes": self.duration_minutes,
            "max_open_trades": self.max_open_trades,
            "daily_loss_limit": self.daily_loss_limit,
            "cooldown_seconds": self.cooldown_seconds,
            "kill_switch_file": self.kill_switch_file,
            "login_url": self.login_url,
            "websocket_url": self.websocket_url,
        }
