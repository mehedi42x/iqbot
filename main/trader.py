"""Auto-trading loop, broker adapter and trade journal.

The loop is broker-agnostic: anything implementing the small Broker
interface (get_candles / place_order / poll_results) can drive it, which
is how tests run offline.  ``ClientBroker`` adapts IQClient to that
interface using the unverified protocol shapes from protocol.py.

Orders are always live on the selected account: when a signal passes
the risk checks the loop calls place_order on the broker (PRACTICE by
default, REAL only behind the double guard in main/config.py).

The bot generates NO signals.  The strategy (strategy/ folder) owns
all signal logic and declares the candle timeframe/count it needs;
this loop fetches those candles, receives a finished Signal, then
validates the direction, applies risk guards, places/tracks the
order and journals the strategy's reason.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Protocol, Sequence

from . import design, orders, protocol
from .assets import (Asset, AssetCatalog, load_asset_ids_file,
                     parse_catalog, save_asset_ids_file)
from .client import ClientError, IQClient
from .config import Config
from .orders import OrderTracker, TradeRequest
from .redact import redact, redact_text
from .risk import RiskBlocked, RiskManager
from strategy.base import Candle, Strategy
from strategy import get_strategy


class Broker(Protocol):
    def get_candles(self, asset: Asset, size_seconds: int, count: int) -> list[Candle]:
        ...

    def get_candles_range(self, asset: Asset, size_seconds: int,
                          days: float, progress=None) -> list[Candle]:
        """Download historical candles for backtest, chunk by chunk."""
        import time as _time
        total = int(days * 86400 / size_seconds)
        end = int(self.client.server_now())
        rows: dict[float, Candle] = {}
        while len(rows) < total:
            name, version = protocol.SERVICE_GET_CANDLES
            body = {"active_id": asset.active_id, "size": size_seconds,
                    "count": min(1000, total - len(rows) + 10), "to": end}
            event = self.client.request(name, version, body,
                                        expect_names=("candles", "result"))
            payload = event.body()
            batch = [Candle.from_payload(r) for r in
                     (payload.get("candles") or payload.get("result") or [])
                     if isinstance(r, dict)]
            if not batch:
                break
            for candle in batch:
                rows[candle.timestamp] = candle
            if progress:
                progress(min(len(rows), total), total)
            oldest = min(c.timestamp for c in batch)
            if oldest >= end:
                break
            end = int(oldest) - 1
            _time.sleep(0.3)
        return sorted(rows.values(), key=lambda c: c.timestamp)[-total:]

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
    # Numeric enum seen live in profile payloads: 1=REAL, 4=PRACTICE.
    for key in ("type", "balance_type", "account_type"):
        value = row.get(key)
        if value == 1 or value == "1":
            return "REAL"
        if value == 4 or value == "4":
            return "PRACTICE"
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


def extract_balances(payload: Any) -> list[dict[str, Any]]:
    """Find real balance rows in WS/profile payloads (nested wrappers).

    Handles {"balances": [...]}, {"data": {"balances": [...]}} and a
    bare profile {"balance": x, "balance_id": y, "balance_type": 4,
    "currency": "USD", "demo": 1}.
    """
    if isinstance(payload, list):
        rows = [r for r in payload if isinstance(r, dict)]
        return rows
    if not isinstance(payload, dict):
        return []
    balances = payload.get("balances")
    if isinstance(balances, list) and balances:
        return [r for r in balances if isinstance(r, dict)]
    if isinstance(balances, dict) and balances:
        return [r for r in balances.values() if isinstance(r, dict)]
    for key in ("data", "result", "profile", "msg", "body"):
        nested = extract_balances(payload.get(key))
        if nested:
            return nested
    if isinstance(payload.get("balance"), (int, float)):
        return [{
            "id": payload.get("balance_id"),
            "type": payload.get("balance_type"),
            "amount": payload.get("balance"),
            "currency": payload.get("currency") or "USD",
        }]
    return []


def _find_record_by_id(node: Any, trade_id: str) -> Optional[dict]:
    """Walk a nested reply for a dict whose id == trade_id."""
    if isinstance(node, dict):
        for key in ("id", "option_id", "position_id", "trade_id",
                        "external_id", "position_external_id"):
            if str(node.get(key)) == str(trade_id):
                return node
        for value in node.values():
            found = _find_record_by_id(value, trade_id)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_record_by_id(item, trade_id)
            if found is not None:
                return found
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

    def ensure_result_subscriptions(self) -> None:
        """Subscribe to the streams results actually arrive on.

        Website-inspected frames: portfolio.position-changed v3.0
        routingFilters {user_id, user_balance_id, instrument_type},
        portfolio.order-changed v2.0 {user_id, instrument_type}.
        Without user_id/version the server pushes nothing.
        """
        if getattr(self, "_result_subscribed", False):
            return
        profile = getattr(self.client, "profile_msg", None) or {}
        user_id = profile.get("user_id") or profile.get("id")
        self._result_subscribed = True
        try:
            for instrument in ("turbo-option", "binary-option",
                               "digital-option"):
                filters: dict[str, Any] = {"instrument_type": instrument}
                if user_id is not None:
                    filters["user_id"] = user_id
                if self.user_balance_id is not None:
                    filters["user_balance_id"] = self.user_balance_id
                self.client.subscribe("portfolio.position-changed",
                                      filters, version="3.0")
            for instrument in ("turbo", "binary", "digital"):
                filters = {"instrument_type": instrument}
                if user_id is not None:
                    filters["user_id"] = user_id
                self.client.subscribe("portfolio.order-changed",
                                      filters, version="2.0")
            self.client.subscribe("internal-billing.balance-changed",
                                  {}, version="1.0")
        except Exception:
            self._result_subscribed = False

    def fetch_catalog(self) -> AssetCatalog:
        name, version = protocol.SERVICE_INITIALIZATION
        try:
            event = self.client.request(
                name, version, {}, timeout=15.0,
                expect_names=("initialization-data", "result"))
            live = parse_catalog(event.body() or event.msg)
        except Exception:
            live = []  # fall back to collected asset_ids.json
        # Collect from main/asset_ids.json too, live data wins.
        merged = {a.normalized: a for a in load_asset_ids_file()}
        for asset in live:
            existing = merged.get(asset.normalized)
            if existing is not None:
                asset.mode_ids = {**existing.mode_ids, **asset.mode_ids}
                asset.mode_payouts = {**existing.mode_payouts,
                                      **asset.mode_payouts}
            merged[asset.normalized] = asset
        self.catalog = AssetCatalog(merged.values())
        try:
            save_asset_ids_file(self.catalog)
        except Exception:
            pass
        return self.catalog

    def fetch_balances(self, timeout: float = 10.0, force_fresh: bool = False) -> list[dict[str, Any]]:
        """Real balances, in researched order:

        1. Server-pushed "profile" event after ssid auth (balances[]).
        2. HTTP profile endpoint with the SSID cookie.
        3. WS internal-billing.get-balances (timed out live; last resort).
        """
        errors: list[str] = []
        balances: list[dict[str, Any]] = []
        try:
            self.client.wait_for_events(("profile",), timeout=timeout)
        except Exception:
            pass
        balances = [] if force_fresh else list(
            getattr(self.client, "pushed_balances", []) or [])
        if not balances or select_balance(
                balances, self.config.account_mode) is None:
            try:
                profile = self.client.get_profile(timeout=8.0)
                profile_balances = extract_balances(profile)
                if profile_balances:
                    balances = profile_balances
                else:
                    errors.append("profile: no balances in payload")
            except Exception as exc:  # noqa: BLE001
                errors.append(redact_text(str(exc))[:200])
        if not balances:
            name, version = protocol.SERVICE_GET_BALANCES
            try:
                event = self.client.request(
                    name, version, {}, timeout=6.0,
                    expect_names=("balances", "result", name))
                balances = extract_balances(event.body() or event.msg)
                if not balances:
                    errors.append("ws get-balances: empty reply")
            except Exception as exc:  # noqa: BLE001
                errors.append(redact_text(str(exc))[:160])
        if not balances:
            seen = ",".join(getattr(self.client, "seen_event_names", [])[:20])
            raise ClientError(
                "could not fetch real balances (" + "; ".join(errors)
                + f"; events seen: {seen or 'none'})")
        self.balances_info = parse_balances(balances)
        selected = select_balance(balances, self.config.account_mode)
        if selected is not None and selected.user_balance_id is not None:
            self.user_balance_id = selected.user_balance_id
        return balances

    def get_candles(self, asset: Asset, size_seconds: int, count: int) -> list[Candle]:
        name, version = protocol.SERVICE_GET_CANDLES
        body = {
            "active_id": asset.active_id,
            "size": size_seconds,
            "count": count,
            "to": int(self.client.server_now()),
        }
        event = self.client.request(
            name, version, body, expect_names=("candles", "result"))
        payload = event.body()
        rows = payload.get("candles") or payload.get("result") or []
        candles = [Candle.from_payload(r) for r in rows if isinstance(r, dict)]
        return sorted(candles, key=lambda c: c.timestamp)

    def get_candles_range(self, asset: Asset, size_seconds: int,
                          days: float, progress=None) -> list[Candle]:
        """Download historical candles for backtest, chunk by chunk."""
        import time as _time
        total = int(days * 86400 / size_seconds)
        end = int(self.client.server_now())
        rows: dict[float, Candle] = {}
        while len(rows) < total:
            name, version = protocol.SERVICE_GET_CANDLES
            body = {"active_id": asset.active_id, "size": size_seconds,
                    "count": min(1000, total - len(rows) + 10), "to": end}
            event = self.client.request(name, version, body,
                                        expect_names=("candles", "result"))
            payload = event.body()
            batch = [Candle.from_payload(r) for r in
                     (payload.get("candles") or payload.get("result") or [])
                     if isinstance(r, dict)]
            if not batch:
                break
            for candle in batch:
                rows[candle.timestamp] = candle
            if progress:
                progress(min(len(rows), total), total)
            oldest = min(c.timestamp for c in batch)
            if oldest >= end:
                break
            end = int(oldest) - 1
            _time.sleep(0.3)
        return sorted(rows.values(), key=lambda c: c.timestamp)[-total:]

    def place_order(self, request: TradeRequest) -> str:
        self.config.assert_trading_allowed()
        if not self.balances_info:
            try:
                self.fetch_balances()
            except Exception:
                pass
        if request.user_balance_id is None:
            request.user_balance_id = self.user_balance_id
        self.ensure_result_subscriptions()
        name, version, body = orders.build_payload(
            request,
            now_ts=self.client.server_now(),
            margin_enabled=True,
        )
        event = self.client.request(
            name, version, body, timeout=15.0,
            expect_names=("option", "buyComplete", "result",
                          "digital-option-placed", "position-changed"))
        reply = event.body()
        # Server rejection, e.g. {"message": "Time for purchasing..."}
        if reply.get("isSuccessful") is False or (
                reply.get("message") and not reply.get("id")):
            raise orders.OrderError(
                f"server rejected order: {reply.get('message') or redact(reply)}")
        candidates = []
        nodes = [reply, reply.get("result") or {}, event.msg or {}]
        for node in nodes:
            if isinstance(node, dict):
                for key in ("id", "option_id", "position_id", "trade_id",
                        "external_id", "position_external_id"):
                    if node.get(key) is not None:
                        candidates.append(str(node[key]))
        # Prefer numeric / B-prefixed position id over hash ids.
        trade_id = next(
            (c for c in candidates if c.lstrip("B").isdigit()),
            candidates[0] if candidates else None)
        if trade_id is None:
            raise orders.OrderError(
                f"order reply had no trade id: {redact(reply)}")
        trade = self.tracker.register(trade_id, request, time.time())
        selected = select_balance(self.balances_info,
                                  self.config.account_mode)
        if selected is not None and selected.amount is not None:
            trade.raw["balance_before"] = selected.amount
        self.ensure_result_subscriptions()
        return trade_id

    def fetch_result_by_trade_id(self, trade_id: str) -> bool:
        """Search the server for this exact trade ID's result.

        Tries get-positions and portfolio.get-orders, walks the
        reply for a record with our trade id, and feeds it to the
        tracker.  Returns True when the trade is finished.
        """
        bodies = [
            ("get-positions", None,
             {"user_balance_id": self.user_balance_id}),
            ("portfolio.get-orders", "2.0",
             {"user_balance_id": self.user_balance_id, "kind": "closed"}),
            ("portfolio.get-orders", "2.0",
             {"user_balance_id": self.user_balance_id, "kind": "deferred"}),
            ("portfolio.get-positions", "3.0",
             {"user_balance_id": self.user_balance_id}),
            ("portfolio.get-orders", "2.0",
             {"user_balance_id": self.user_balance_id}),
        ]
        for name, version, body in bodies:
            try:
                event = self.client.request(
                    name, version, body, timeout=8.0,
                    expect_names=("positions", "orders", "result", name))
            except Exception:
                continue
            record = _find_record_by_id(event.msg, trade_id)
            if record is None:
                continue
            finished = self.tracker.handle_event(protocol.Event(
                name="position-changed", msg=record))
            if finished is not None:
                return True
        return False

    def poll_results(self) -> list[orders.OpenTrade]:
        """Result ONLY from the server, searched by collected trade ID.

        No balance calculation: if the server record for this trade
        ID has not arrived yet, the trade stays open and we keep
        searching.  Accurate server data or nothing.
        """
        for trade in list(self.tracker.open_trades.values()):
            if time.time() > trade.placed_at \
                    + trade.request.duration_minutes * 60:
                self.fetch_result_by_trade_id(trade.trade_id)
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
        candle_size_seconds: Optional[int] = None,
        candle_count: Optional[int] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], float] = time.time,
        log_fn: Callable[[str], None] = print,
    ) -> None:
        self.config = config
        self.broker = broker
        self.asset = asset
        self.assets = [asset]
        self.strategy = strategy or get_strategy(config.strategy)
        self.risk = risk or RiskManager(config)
        self.journal = journal or TradeJournal()
        # Explicit overrides only; by default the strategy decides
        # the timeframe and how many candles it needs.
        self._candle_size_override = candle_size_seconds
        self._candle_count_override = candle_count
        self.sleep_fn = sleep_fn
        self.now_fn = now_fn
        self.log = log_fn
        self.current_amount = config.amount

    @property
    def open_count(self) -> int:
        return int(getattr(self.broker, "open_count", 0))

    @property
    def candle_size_seconds(self) -> int:
        if self._candle_size_override is not None:
            return self._candle_size_override
        return int(getattr(self.strategy, "candle_size_seconds", 60))

    @property
    def candle_count(self) -> int:
        needed = int(getattr(self.strategy, "min_candles", 1))
        if self._candle_count_override is not None:
            return max(self._candle_count_override, needed)
        return needed

    def refresh_balance(self, log: bool = True) -> Optional[float]:
        """Fetch the REAL balance again and log it (after every trade)."""
        fetch = getattr(self.broker, "fetch_balances", None)
        if fetch is None:
            return None
        try:
            balances = fetch()
        except Exception as exc:  # noqa: BLE001 - report, don't crash loop
            self.log(f"balance update failed: {exc}")
            return None
        selected = select_balance(balances, self.config.account_mode)
        if selected is not None and selected.amount is not None:
            if log:
                self.log(design.balance_line(
                    selected.amount, selected.currency,
                    self.config.account_mode))
            return selected.amount
        return None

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
                    trade_id=trade.trade_id,
                )
            )
        if finished:
            balance = self.refresh_balance(log=False)
            for trade in finished:
                from datetime import datetime as _dt
                line = design.trade_line(
                    _dt.fromtimestamp(trade.placed_at).strftime("%H:%M:%S"),
                    trade.request.asset_symbol,
                    trade.request.direction,
                    profit=trade.profit or 0.0, balance=balance)
                print("\r\033[K" + line, flush=True)
        return finished

    def step(self) -> str:
        """One loop iteration. Returns a short status string."""
        self.collect_results()
        if self.open_count and (not self.config.max_open_trades or self.open_count >= self.config.max_open_trades):
            return "waiting-result"
        stop = self.risk.should_stop(now_ts=self.now_fn())
        if stop:
            return f"stopped: {stop}"

        signal = None
        candles = []
        for asset in self.assets:
            # Skip offline/closed or low-payout assets in multi mode.
            if len(self.assets) > 1:
                if not asset.is_open:
                    continue
                if self.config.min_payout and (
                        asset.payout_percent is None
                        or asset.payout_percent < self.config.min_payout):
                    continue
            self.asset = asset
            if getattr(self.config, "data_source", "iqoption") == "thirdparty":
                from . import kraken
                candles = kraken.candles(asset.symbol, self.candle_size_seconds, self.candle_count)
                if hasattr(self.strategy, "footprint_signal"):
                    signal = self.strategy.footprint_signal(
                        candles, kraken.trades(asset.symbol),
                        kraken.order_book(asset.symbol))
                else:
                    signal = self.strategy.signal(candles)
                if signal is not None:
                    break
                continue
            timeframes = tuple(getattr(self.strategy, "timeframes", ()) or ())
            if timeframes and hasattr(self.strategy, "signal_mtf"):
                data = {tf: self.broker.get_candles(
                            asset, tf, self.candle_count)
                        for tf in timeframes}
                candles = data.get(timeframes[0]) or []
                signal = self.strategy.signal_mtf(data)
            else:
                candles = self.broker.get_candles(
                    asset, self.candle_size_seconds, self.candle_count)
                signal = self.strategy.signal(candles)
            if signal is not None:
                break
        if signal is None:
            return "no signal"
        try:
            direction = orders.validate_direction(signal.direction)
        except Exception:
            return f"invalid signal direction: {signal.direction!r}"

        request = TradeRequest(
            trade_type=self.config.trade_type,
            asset_symbol=self.asset.symbol,
            active_id=self.asset.active_id,
            direction=direction,
            amount=self.current_amount,
            duration_minutes=(signal.duration_minutes or getattr(self.strategy, 'expiry_minutes', None) or self.config.duration_minutes),
            payout_percent=self.asset.payout_percent,
            asset_price=candles[-1].close if candles else None,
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

        self.config.assert_trading_allowed()
        # Maintain selected account/asset IDs through the order.
        if request.user_balance_id is None:
            request.user_balance_id = getattr(
                self.broker, "user_balance_id", None)
        try:
            trade_id = self.broker.place_order(request)
        except orders.OrderError as exc:
            if "purchasing" not in str(exc).lower():
                raise
            # Expiry ladder moved: retry once on the next expiry.
            self.log(design.warning(
                "expiry closed — retrying on next expiry..."))
            request.expiry_override = orders.expiry_for_duration(
                time.time(), request.duration_minutes + 1,
                request.trade_type)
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
                reason=signal.reason,
                trade_id=trade_id,
            )
        )
        from datetime import datetime as _dt
        print("\r\033[K" + design.trade_line(
            _dt.now().strftime("%H:%M:%S"), request.asset_symbol,
            request.direction), end="", flush=True)
        self.refresh_balance(log=False)
        return f"placed {trade_id}"

    def live_tracking_line(self) -> str:
        """Live state of the open trade: winning/losing right now.

        Works for every mode (binary/digital/blitz/margin): entry
        price vs current price, direction, seconds to expiry.  The
        strategy can use the same data to decide early close.
        """
        tracker = getattr(self.broker, "tracker", None)
        trades = list(tracker.open_trades.values()) if tracker else []
        if not trades:
            return design.waiting_line("trade open — waiting for result...")
        trade = trades[0]
        req = trade.request
        expiry = trade.placed_at + req.duration_minutes * 60
        left = max(0.0, expiry - time.time())
        current = None
        try:
            candles = self.broker.get_candles(self.asset, 60, 1)
            if candles:
                current = candles[-1].close
        except Exception:
            pass
        state = {
            "trade_id": trade.trade_id, "mode": req.trade_type,
            "asset": req.asset_symbol, "direction": req.direction,
            "entry": req.asset_price, "current": current,
            "seconds_left": left, "server": trade.live,
        }
        hook = getattr(self.strategy, "on_open_trade", None)
        if hook is not None:
            try:
                decision = hook(state)
                if decision == "close":
                    self.log(design.warning(
                        "strategy asked close; early-close flow is "
                        "unverified, not executed"))
            except Exception:
                pass
        from datetime import datetime as _dt
        return design.live_trade_line(
            req.asset_symbol, req.direction, req.asset_price,
            current, left,
            time_text=_dt.fromtimestamp(trade.placed_at).strftime("%H:%M:%S"))

    def run(self, max_iterations: Optional[int] = None) -> str:
        """Auto loop with cooldown; stops on risk limits / kill switch."""
        self.config.assert_trading_allowed()
        iteration = 0
        while max_iterations is None or iteration < max_iterations:
            try:
                status = self.step()
            except orders.OrderError as exc:
                status = f"rejected: {exc}"
            if status != "waiting-result":
                iteration += 1
            if status == "waiting-result":
                # Update the SAME line the loading trade line is on;
                # a new line here would leave "loading..." behind and
                # the result would overwrite the live line instead.
                print("\r\033[K" + self.live_tracking_line(),
                      end="", flush=True)
            elif status == "no signal":
                print("\r\033[K" + design.waiting_line(
                    "no signal — waiting for next candle..."),
                    end="", flush=True)
            elif status.startswith("blocked:"):
                print("\r\033[K" + design.warning(status), flush=True)
            elif status.startswith("stopped:"):
                print("\r\033[K" + status, flush=True)
            elif not status.startswith("placed "):
                print("\r\033[K" + status, flush=True)
            self.collect_results()
            if status.startswith("stopped:"):
                return status
            if status == "waiting-result":
                self.sleep_fn(0.5)  # live dots animate every half second
                continue
            if max_iterations is not None and iteration >= max_iterations:
                break
            if status.startswith("placed "):
                # Poll for the result promptly; sleeping the full
                # cooldown here delays the result line past expiry.
                self.sleep_fn(1)
            elif status == "no signal":
                self.sleep_fn(5)  # check again soon, don't miss candle
            else:
                self.sleep_fn(self.config.cooldown_seconds)
        return "finished"
