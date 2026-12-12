"""Order payload builders, expiry alignment and open-trade tracking.

Wire shapes are UNVERIFIED against the live server (see protocol.py).
Blitz/binary share the open-option service with different
``option_type_id`` values (blitz=3, binary=1, generally-known values).
Digital uses a separate place-digital-option flow whose instrument_id
comes from the digital price stream.  Margin is interface-only and
disabled by default: its flow differs and is unverified.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from . import protocol

DIRECTIONS = ("call", "put")
OPTION_TYPE_IDS = {"binary": 1, "blitz": 3}


def option_type_id(trade_type: str, duration_minutes: int) -> int:
    """Wire option_type_id by mode + duration (website-checked).

    The site labels minute expiries Binary/Blitz, but on the wire
    1-5 minute options are option_type_id=3; id=1 is the longer
    binary ladder (15m+).  Sending id=1 with a 1-minute expiry is
    rejected: "Time for purchasing options is over" (live).
    """
    if duration_minutes <= 5:
        return 3
    return 1


class OrderError(ValueError):
    pass


class MarginNotVerified(OrderError):
    """Margin flow is unverified and disabled until live-checked."""


def validate_direction(direction: str) -> str:
    value = direction.strip().lower()
    if value not in DIRECTIONS:
        raise OrderError(f"direction must be call or put, got {direction!r}")
    return value


def next_expiry(now_ts: float, duration_minutes: int,
                trade_type: str = "blitz") -> int:
    return expiry_for_duration(now_ts, duration_minutes, trade_type)


def expiry_for_duration(now_ts: float, duration_minutes: int,
                        trade_type: str = "blitz") -> int:
    """Expiry on the server minute grid (website-inspected).

    Blitz/Binary expiries sit on whole-minute boundaries and
    purchasing for an expiry stops when 30s remain.  So a nominal
    1-minute Blitz taken at second :20 expires at the next boundary
    (40s trade); taken at :40 it expires one boundary later
    (~1m30s trade).  Arbitrary now+60 timestamps are rejected with
    "Time for purchasing options is over" (live, 2026-12-12).
    Longer binary durations use the 15-minute ladder.
    """
    if duration_minutes <= 0:
        raise OrderError("duration_minutes must be positive")
    now = int(now_ts)
    if duration_minutes <= 5:
        floor_minute = now - (now % 60)
        if now % 60 > 30:
            return floor_minute + 60 * (duration_minutes + 1)
        return floor_minute + 60 * duration_minutes
    period = int(round(duration_minutes / 15)) or 1
    quarter = now - (now % 900)
    if now - quarter > 5 * 60:
        return quarter + (period + 1) * 900
    return quarter + period * 900


@dataclass
class TradeRequest:
    trade_type: str  # blitz | binary | digital | margin
    asset_symbol: str
    active_id: Optional[int]
    direction: str
    amount: float
    duration_minutes: int = 1
    user_balance_id: Optional[int] = None
    instrument_id: Optional[str] = None  # digital only, from strike list
    instrument_index: Optional[int] = None  # digital only, from strike list
    payout_percent: Optional[float] = None
    asset_price: Optional[float] = None  # last price, for wire 'value'
    expiry_override: Optional[int] = None  # retry with next expiry

    def __post_init__(self) -> None:
        self.trade_type = {"turbo": "blitz"}.get(
            self.trade_type.strip().lower(),
            self.trade_type.strip().lower())
        self.direction = validate_direction(self.direction)
        if self.amount <= 0:
            raise OrderError("amount must be positive")
        if self.trade_type not in ("blitz", "binary", "digital", "margin"):
            raise OrderError(f"unknown trade_type {self.trade_type!r}")


def build_open_option_payload(
    request: TradeRequest, now_ts: Optional[float] = None
) -> tuple[str, str, dict[str, Any]]:
    """Blitz/binary payload. Returns (service_name, version, body)."""
    if request.trade_type not in ("blitz", "binary"):
        raise OrderError("open-option payload only for blitz/binary")
    if request.active_id is None:
        raise OrderError("active_id is required (discover it from the live catalog)")
    expired = request.expiry_override or expiry_for_duration(
        now_ts or time.time(), request.duration_minutes,
        request.trade_type)
    # Researched wire shape: price (not amount), no user_balance_id —
    # the account is implied by the authenticated socket/profile.
    body: dict[str, Any] = {
        "price": float(request.amount),
        "refund_value": 0,
        "active_id": int(request.active_id),
        "option_type_id": option_type_id(request.trade_type,
                                         request.duration_minutes),
        "direction": request.direction,
        "expired": int(expired),
    }
    if request.user_balance_id is not None:
        body["user_balance_id"] = int(request.user_balance_id)
    if request.payout_percent is not None:
        body["profit_percent"] = int(request.payout_percent)
    if request.asset_price:
        # Wire 'value' is the asset price with the decimal point
        # removed (e.g. EURUSD 1.06875 -> 106875), not the amount.
        body["value"] = int(str(request.asset_price).replace(".", ""))
    name, version = protocol.SERVICE_OPEN_OPTION
    return name, version, body


def build_digital_payload(request: TradeRequest) -> tuple[str, str, dict[str, Any]]:
    """Digital payload: instrument_id comes from the price stream, amount
    is sent as a string in the generally-known contract (unverified)."""
    if request.trade_type != "digital":
        raise OrderError("digital payload only for digital trades")
    if not request.instrument_id:
        raise OrderError(
            "digital instrument_id is required - it must come from the "
            "digital price stream for the chosen strike/direction"
        )
    if request.user_balance_id is None:
        raise OrderError("user_balance_id is required (from account/balance data)")
    body: dict[str, Any] = {
        "user_balance_id": int(request.user_balance_id),
        "instrument_id": str(request.instrument_id),
        "amount": str(request.amount),
    }
    if request.instrument_index is not None:
        body["instrument_index"] = int(request.instrument_index)
    if request.active_id is not None:
        body["asset_id"] = int(request.active_id)
    name, version = protocol.SERVICE_PLACE_DIGITAL
    return name, version, body


def extract_digital_instrument(
    price_event_body: dict[str, Any], direction: str, asset_symbol: str = ""
) -> Optional[str]:
    """Pull a call/put instrument symbol out of a digital price payload.

    Expected (unverified) shape: prices[] each with strike and
    call/put dicts containing symbol/instrument_id.  Returns None when
    the shape does not match, so callers fail loudly instead of guessing.
    """
    direction = validate_direction(direction)
    prices = price_event_body.get("prices")
    if not isinstance(prices, list):
        return None
    for entry in prices:
        if not isinstance(entry, dict):
            continue
        leg = entry.get(direction)
        if isinstance(leg, dict):
            for key in ("symbol", "instrument_id", "id"):
                if leg.get(key):
                    return str(leg[key])
        elif isinstance(leg, str) and leg:
            return leg
    return None


def build_margin_payload(
    request: TradeRequest,
    leverage: int = 1,
    stop_loss: Optional[float] = None,
    take_profit: Optional[float] = None,
    enabled: bool = False,
) -> tuple[str, str, dict[str, Any]]:
    """Margin interface only.  Disabled unless explicitly enabled after
    live verification; even then the shape below is UNVERIFIED."""
    if not enabled:
        raise MarginNotVerified(
            "Margin trading is disabled: the margin order flow is unverified. "
            "Verify it with a probe capture first, then set IQ_ENABLE_MARGIN=true."
        )
    if request.active_id is None or request.user_balance_id is None:
        raise OrderError("margin needs active_id and user_balance_id")
    body: dict[str, Any] = {
        "user_balance_id": int(request.user_balance_id),
        "active_id": int(request.active_id),
        "direction": "buy" if request.direction == "call" else "sell",
        "amount": float(request.amount),
        "leverage": int(leverage),
    }
    if stop_loss is not None:
        body["stop_loss"] = float(stop_loss)
    if take_profit is not None:
        body["take_profit"] = float(take_profit)
    return "marginal.open-position", "1.0", body


def build_payload(
    request: TradeRequest,
    now_ts: Optional[float] = None,
    margin_enabled: bool = False,
) -> tuple[str, str, dict[str, Any]]:
    if request.trade_type in ("blitz", "binary"):
        return build_open_option_payload(request, now_ts=now_ts)
    if request.trade_type == "digital":
        return build_digital_payload(request)
    return build_margin_payload(request, enabled=margin_enabled)


@dataclass
class OpenTrade:
    trade_id: str
    request: TradeRequest
    placed_at: float
    status: str = "open"  # open | won | lost | draw | rejected | closed
    profit: Optional[float] = None
    live: dict[str, Any] = field(default_factory=dict)  # server snapshot
    raw: dict[str, Any] = field(default_factory=dict)


class OrderTracker:
    """Tracks open trades and folds broadcast events into results."""

    def __init__(self) -> None:
        self.open_trades: dict[str, OpenTrade] = {}
        self.finished: list[OpenTrade] = []

    def register(self, trade_id: str, request: TradeRequest, placed_at: float) -> OpenTrade:
        trade = OpenTrade(trade_id=str(trade_id), request=request, placed_at=placed_at)
        self.open_trades[trade.trade_id] = trade
        return trade

    @property
    def open_count(self) -> int:
        return len(self.open_trades)

    def handle_event(self, event: protocol.Event) -> Optional[OpenTrade]:
        """Apply an option-closed / position-changed style event.

        Returns the finished trade when an event closes a tracked trade.
        Field names are unverified; several spellings are accepted.
        """
        if event.name not in (
            protocol.EVENT_OPTION_CLOSED,
            protocol.EVENT_POSITION_CHANGED,
            "portfolio.position-changed",
            "order-changed",
            "portfolio.order-changed",
            protocol.EVENT_OPTION_REJECTED,
            "option-changed", "socket-option-closed",
        ):
            return None
        body = event.body()
        trade_id = None
        for key in ("id", "option_id", "position_id", "trade_id",
                        "external_id", "position_external_id"):
            if body.get(key) is not None:
                trade_id = str(body[key])
                break
        if trade_id is not None and trade_id not in self.open_trades:
            trade_id = trade_id.lstrip("B")  # B14535313589 -> numeric
        if trade_id is None or trade_id not in self.open_trades:
            return None
        trade = self.open_trades.pop(trade_id)
        trade.raw = body
        if event.name == protocol.EVENT_OPTION_REJECTED:
            trade.status = "rejected"
            trade.profit = 0.0
        else:
            profit = None
            for key in ("profit", "pnl", "pnl_realized", "pnl_net",
                            "net_pnl", "profit_amount", "pnl_close",
                            "close_pnl", "result_amount"):
                if isinstance(body.get(key), (int, float)):
                    profit = float(body[key])
                    break
            if profit is None:
                for key in ("win_amount", "amount_win"):
                    if isinstance(body.get(key), (int, float)):
                        # total returned incl. stake -> profit part
                        profit = float(body[key]) - trade.request.amount
                        break
            status = str(body.get("status") or body.get("result")
                         or body.get("win") or "").lower()
            if profit is None and status in ("win", "won"):
                payout = trade.request.payout_percent or 0
                profit = trade.request.amount * payout / 100.0
            if profit is None and status in ("lose", "lost", "loss", "loose"):
                profit = -trade.request.amount
            if profit is None and status in ("draw", "equal"):
                profit = 0.0
            final = status in ("win", "won", "lose", "lost", "loss",
                               "loose", "closed", "draw", "equal") or bool(
                body.get("close_time") or body.get("closed_at")) or (
                event.name == protocol.EVENT_OPTION_CLOSED)
            if not final or profit is None:
                # Open-position snapshot: NOT a result whatever the
                # pnl value.  Keep live state, wait for final record.
                trade.live = {
                    "trade_id": trade_id, "status": status or "open",
                    "pnl": profit,
                    "entry_price": body.get("open_quote") or body.get("entry_price"),
                    "current_price": body.get("close_quote") or body.get("current_price"),
                }
                self.open_trades[trade_id] = trade
                return None
            if status in ("win", "won", "loose", "lose", "lost", "loss",
                          "equal", "draw", "closed") and \
                    isinstance(body.get("profit_amount"), (int, float)):
                # Live format: profit_amount = total returned
                # (1.86 win / 0 loose on $1), so P/L = that - stake.
                profit = float(body["profit_amount"]) - trade.request.amount
            # Some records put total returned (stake+profit) in the
            # profit field: 1.86 on a $1 86% win means +0.86 profit.
            if profit > trade.request.amount and trade.request.payout_percent:
                expected = trade.request.amount * trade.request.payout_percent / 100.0
                if abs((profit - trade.request.amount) - expected) < 0.02:
                    profit = profit - trade.request.amount
            trade.profit = profit
            trade.status = "won" if profit > 0 else "lost" if profit < 0 else "draw"
        self.finished.append(trade)
        return trade

    def drain_finished(self) -> list[OpenTrade]:
        finished, self.finished = self.finished, []
        return finished
