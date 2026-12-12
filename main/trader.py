"""Auto-trading loop, broker adapter and trade journal.

The loop is broker-agnostic: anything implementing the small Broker
interface (get_candles / place_order / poll_results) can drive it, which
is how tests run offline.  ``ClientBroker`` adapts IQClient to that
interface using the unverified protocol shapes from protocol.py.

Dry-run is a hard guarantee here: when ``config.dry_run`` is true the
loop journals the would-be trade and NEVER calls place_order.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Protocol, Sequence

from . import orders, protocol
from .assets import Asset, AssetCatalog, parse_catalog
from .client import IQClient
from .config import Config
from .orders import OrderTracker, TradeRequest
from .redact import redact
from .risk import RiskBlocked, RiskManager
from strategy.base import Candle, Strategy
from strategy import get_strategy


class Broker(Protocol):
    def get_candles(self, asset: Asset, size_seconds: int, count: int) -> list[Candle]:
        ...

    def place_order(self, request: TradeRequest) -> str:
        """Place the order, return the broker trade id."""
        ...

    def poll_results(self) -> list[orders.OpenTrade]:
        """Return trades that finished since the last call."""
        ...


@dataclass
class BalanceInfo:
    """One parsed balance row (defensive: server spellings vary)."""

    mode: str  # PRACTICE | REAL | "" when unrecognised
    amount: Optional[float] = None
    currency: str = "USD"
    user_balance_id: Optional[int] = None


def _balance_mode(row: dict) -> str:
    raw = " ".join(
        str(row.get(key) or "")
        for key in ("type", "account_type", "kind", "name", "mode")
    ).upper()
    if "PRACTICE" in raw or "DEMO" in raw or "TEST" in raw:
        return "PRACTICE"
    if "REAL" in raw:
        return "REAL"
    return ""


def parse_balances(balances: Any) -> list[BalanceInfo]:
    """Parse raw balance rows; unknown shapes are skipped, never guessed."""
    if isinstance(balances, dict):
        balances = list(balances.values())
    parsed: list[BalanceInfo] = []
    for row in balances if isinstance(balances, list) else []:
        if not isinstance(row, dict):
            continue
        amount = None
        for key in ("amount", "balance", "value", "available", "total"):
            value = row.get(key)
            if isinstance(value, (int, float)):
                amount = float(value)
                break
            if isinstance(value, str):
                try:
                    amount = float(value)
                    break
                except ValueError:
                    continue
        bid = None
        for key in ("id", "user_balance_id", "balance_id"):
            if row.get(key) is not None:
                try:
                    bid = int(row[key])
                except (TypeError, ValueError):
                    bid = None
                break
        currency = str(
            row.get("currency") or row.get("currency_code") or "USD"
        ).upper()
        parsed.append(BalanceInfo(
            mode=_balance_mode(row), amount=amount,
            currency=currency, user_balance_id=bid,
        ))
    return parsed


def select_balance(balances: Any, mode: str) -> Optional[BalanceInfo]:
    """Balance matching *mode* (PRACTICE/REAL), or None."""
    wanted = (mode or "").upper()
    for info in parse_balances(balances):
        if info.mode == wanted:
            return info
    return None


def other_balance(balances: Any, mode: str) -> Optional[BalanceInfo]:
    """The opposite mode's balance (e.g. REAL while PRACTICE is active)."""
    wanted = (mode or "").upper()
    for info in parse_balances(balances):
        if info.mode and info.mode != wanted:
            return info
    return None


class ClientBroker:
    """IQClient-backed broker.  All wire shapes UNVERIFIED (protocol.py)."""

    def __init__(self, client: IQClient, config: Config) -> None:
        self.client = client
        self.config = config
        self.tracker = OrderTracker()
        self.user_balance_id: Optional[int] = None
        self.catalog = AssetCatalog()
        self.balances_info: list[BalanceInfo] = []
        previous = client.on_event

        def _on_event(event: protocol.Event) -> None:
            self.tracker.handle_event(event)
            if previous is not None:
                previous(event)

        client.on_event = _on_event

    def fetch_catalog(self) -> AssetCatalog:
        name, version = protocol.SERVICE_INITIALIZATION
        event = self.client.request(name, version, {})
        self.catalog = AssetCatalog(parse_catalog(event.body() or event.msg))
        return self.catalog

    def fetch_balances(self) -> list[dict[str, Any]]:
        name, version = protocol.SERVICE_GET_BALANCES
        event = self.client.request(name, version, {})
        body = event.body()
        balances = body.get("balances") or body.get("result") or []
        if isinstance(balances, dict):
            balances = list(balances.values())
        # Pick the balance matching the configured account mode.
        self.balances_info = parse_balances(balances)
        selected = select_balance(balances, self.config.account_mode)
        if selected is not None and selected.user_balance_id is not None:
            self.user_balance_id = selected.user_balance_id
        return balances if isinstance(balances, list) else []

    def get_candles(self, asset: Asset, size_seconds: int, count: int) -> list[Candle]:
        name, version = protocol.SERVICE_GET_CANDLES
        body = {
            "active_id": asset.active_id,
            "size": size_seconds,
            "count": count,
            "to": int(self.client.server_now()),
        }
        event = self.client.request(name, version, body)
        payload = event.body()
        rows = payload.get("candles") or payload.get("result") or []
        candles = [Candle.from_payload(r) for r in rows if isinstance(r, dict)]
        return sorted(candles, key=lambda c: c.timestamp)

    def place_order(self, request: TradeRequest) -> str:
        self.config.assert_trading_allowed()
        if request.user_balance_id is None:
            request.user_balance_id = self.user_balance_id
        name, version, body = orders.build_payload(
            request,
            now_ts=self.client.server_now(),
            margin_enabled=self.config.enable_margin,
        )
        event = self.client.request(name, version, body)
        reply = event.body()
        trade_id = None
        for key in ("id", "option_id", "position_id", "trade_id"):
            if reply.get(key) is not None:
                trade_id = str(reply[key])
                break
        if trade_id is None:
            raise RuntimeError(
                f"order reply had no trade id (unverified protocol?): {redact(reply)}"
            )
        self.tracker.register(trade_id, request, time.time())
        return trade_id

    def poll_results(self) -> list[orders.OpenTrade]:
        return self.tracker.drain_finished()

    @property
    def open_count(self) -> int:
        return self.tracker.open_count


@dataclass
class JournalEntry:
    time: float
    mode: str
    asset: str
    trade_type: str
    direction: str
    amount: float
    payout_percent: Optional[float]
    status: str
    profit: Optional[float]
    dry_run: bool
    reason: str = ""
    trade_id: Optional[str] = None


class TradeJournal:
    def __init__(self, path: str | Path = "data/trades.jsonl") -> None:
        self.path = Path(path)

    def append(self, entry: JournalEntry) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = redact(
            {
                "time": entry.time,
                "mode": entry.mode,
                "asset": entry.asset,
                "trade_type": entry.trade_type,
                "direction": entry.direction,
                "amount": entry.amount,
                "payout_percent": entry.payout_percent,
                "status": entry.status,
                "profit": entry.profit,
                "dry_run": entry.dry_run,
                "reason": entry.reason,
                "trade_id": entry.trade_id,
            }
        )
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")


class Trader:
    def __init__(
        self,
        config: Config,
        broker: Broker,
        asset: Asset,
        strategy: Optional[Strategy] = None,
        risk: Optional[RiskManager] = None,
        journal: Optional[TradeJournal] = None,
        candle_size_seconds: int = 60,
        candle_count: int = 100,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], float] = time.time,
        log_fn: Callable[[str], None] = print,
    ) -> None:
        self.config = config
        self.broker = broker
        self.asset = asset
        self.strategy = strategy or get_strategy(config.strategy)
        self.risk = risk or RiskManager(config)
        self.journal = journal or TradeJournal()
        self.candle_size_seconds = candle_size_seconds
        self.candle_count = candle_count
        self.sleep_fn = sleep_fn
        self.now_fn = now_fn
        self.log = log_fn

    @property
    def open_count(self) -> int:
        return int(getattr(self.broker, "open_count", 0))

    def collect_results(self) -> list[orders.OpenTrade]:
        finished = self.broker.poll_results()
        for trade in finished:
            profit = trade.profit or 0.0
            self.risk.record_result(profit, now_ts=self.now_fn())
            self.journal.append(
                JournalEntry(
                    time=self.now_fn(),
                    mode=self.config.account_mode,
                    asset=trade.request.asset_symbol,
                    trade_type=trade.request.trade_type,
                    direction=trade.request.direction,
                    amount=trade.request.amount,
                    payout_percent=trade.request.payout_percent,
                    status=trade.status,
                    profit=trade.profit,
                    dry_run=False,
                    trade_id=trade.trade_id,
                )
            )
            self.log(f"result {trade.trade_id}: {trade.status} profit={trade.profit}")
        return finished

    def step(self) -> str:
        """One loop iteration. Returns a short status string."""
        self.collect_results()
        stop = self.risk.should_stop(now_ts=self.now_fn())
        if stop:
            return f"stopped: {stop}"

        candles = self.broker.get_candles(
            self.asset, self.candle_size_seconds, self.candle_count
        )
        signal = self.strategy.signal(candles)
        if signal is None:
            return "no signal"

        request = TradeRequest(
            trade_type=self.config.trade_type,
            asset_symbol=self.asset.symbol,
            active_id=self.asset.active_id,
            direction=signal.direction,
            amount=self.config.amount,
            duration_minutes=self.config.duration_minutes,
            payout_percent=self.asset.payout_percent,
        )
        try:
            self.risk.check(
                amount=request.amount,
                asset_symbol=request.asset_symbol,
                direction=request.direction,
                trade_type=request.trade_type,
                open_trades=self.open_count,
                now_ts=self.now_fn(),
            )
        except RiskBlocked as exc:
            return f"blocked: {exc}"

        if self.config.dry_run:
            # Hard guarantee: dry-run never sends an order frame.
            self.risk.record_order(
                asset_symbol=request.asset_symbol,
                direction=request.direction,
                trade_type=request.trade_type,
                amount=request.amount,
                now_ts=self.now_fn(),
            )
            self.journal.append(
                JournalEntry(
                    time=self.now_fn(),
                    mode=self.config.account_mode,
                    asset=request.asset_symbol,
                    trade_type=request.trade_type,
                    direction=request.direction,
                    amount=request.amount,
                    payout_percent=request.payout_percent,
                    status="dry_run",
                    profit=None,
                    dry_run=True,
                    reason=signal.reason,
                )
            )
            self.log(
                f"[dry-run] would {request.direction} {request.asset_symbol} "
                f"{request.trade_type} amount={request.amount} ({signal.reason})"
            )
            return "dry-run order journaled"

        self.config.assert_trading_allowed()
        trade_id = self.broker.place_order(request)
        self.risk.record_order(
            asset_symbol=request.asset_symbol,
            direction=request.direction,
            trade_type=request.trade_type,
            amount=request.amount,
            now_ts=self.now_fn(),
        )
        self.journal.append(
            JournalEntry(
                time=self.now_fn(),
                mode=self.config.account_mode,
                asset=request.asset_symbol,
                trade_type=request.trade_type,
                direction=request.direction,
                amount=request.amount,
                payout_percent=request.payout_percent,
                status="placed",
                profit=None,
                dry_run=False,
                reason=signal.reason,
                trade_id=trade_id,
            )
        )
        self.log(f"placed {trade_id}: {request.direction} {request.asset_symbol}")
        return f"placed {trade_id}"

    def run(self, max_iterations: Optional[int] = None) -> str:
        """Auto loop with cooldown; stops on risk limits / kill switch."""
        if not self.config.dry_run:
            self.config.assert_trading_allowed()
        iteration = 0
        while max_iterations is None or iteration < max_iterations:
            iteration += 1
            status = self.step()
            self.log(status)
            if status.startswith("stopped:"):
                return status
            if max_iterations is not None and iteration >= max_iterations:
                break
            self.sleep_fn(self.config.cooldown_seconds)
        return "finished"
