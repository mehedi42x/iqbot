"""App orchestration + CLI (run via bot.py in the repo root).

No args in a TTY opens the interactive Termux menu (main/design.py);
subcommands work as before:

Commands:
  doctor   config check, no network, secrets masked
  probe    connect + capture redacted frames for a bounded time
  assets   fetch + cache the live asset catalog, print it
  balance  fetch balances for the configured account mode
  trade    one manual trade; dry-run unless --live-order (guards apply)
  auto     strategy auto loop; dry-run unless IQ_DRY_RUN=false (guards apply)
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from . import design, orders
from .assets import AssetCatalog
from .client import ClientError, IQClient
from .config import Config, ConfigError
from .orders import TradeRequest
from .probe import run_probe
from .redact import redact, redact_text
from .trader import ClientBroker, Trader, other_balance, select_balance
from strategy import get_strategy


def _load_config(args: argparse.Namespace) -> Config:
    config = Config.from_env(env_file=args.env_file)
    if getattr(args, "asset", None):
        config.asset = args.asset.upper()
    if getattr(args, "trade_type", None):
        config.trade_type = args.trade_type
    if getattr(args, "amount", None) is not None:
        config.amount = args.amount
    if getattr(args, "duration", None) is not None:
        config.duration_minutes = args.duration
    config.validate()
    return config


@dataclass
class AccountSnapshot:
    """Account details for the startup card (never holds secrets)."""

    connected: bool = False
    error: Optional[str] = None
    balance: Optional[float] = None
    currency: str = "USD"
    other_mode: Optional[str] = None
    other_balance: Optional[float] = None
    other_currency: str = "USD"
    user_balance_id: Optional[int] = None


def load_account_details(config: Config) -> AccountSnapshot:
    """Log in once, read balances, disconnect.  Read-only: no orders.

    Any failure (missing credentials, login/connect/balance errors)
    becomes a friendly snapshot error instead of an exception, so the
    startup card + menu always show.
    """
    if not config.email or not config.password:
        return AccountSnapshot(
            error="credentials not set in .env (IQ_EMAIL/IQ_PASSWORD)")
    client = IQClient(config)
    try:
        client.connect()
        broker = ClientBroker(client, config)
        balances = broker.fetch_balances()
        selected = select_balance(balances, config.account_mode)
        other = other_balance(balances, config.account_mode)
        return AccountSnapshot(
            connected=True,
            balance=selected.amount if selected else None,
            currency=selected.currency if selected else "USD",
            other_mode=other.mode if other else None,
            other_balance=other.amount if other else None,
            other_currency=other.currency if other else "USD",
            user_balance_id=(selected.user_balance_id if selected
                             else broker.user_balance_id),
        )
    except Exception as exc:  # login/network/protocol: show, don't crash
        return AccountSnapshot(error=redact_text(str(exc))[:300])
    finally:
        try:
            client.close()
        except Exception:
            pass


def _as_snapshot(value: Any) -> AccountSnapshot:
    if isinstance(value, AccountSnapshot):
        return value
    if isinstance(value, dict):
        known = {f for f in AccountSnapshot.__dataclass_fields__}
        return AccountSnapshot(**{k: v for k, v in value.items()
                                  if k in known})
    return AccountSnapshot(error="account details unavailable")


def _account_card(config: Config,
                  snapshot: Optional[AccountSnapshot] = None) -> str:
    snapshot = snapshot or AccountSnapshot(
        error="balance not fetched yet")
    try:
        strategy = get_strategy(config.strategy)
        display = getattr(strategy, "display_name", config.strategy)
        params = getattr(strategy, "params_summary", "")
    except Exception as exc:
        display, params = config.strategy, str(exc)
    return design.account_card(
        connected=snapshot.connected,
        connection_error=snapshot.error,
        email=config.email,
        account_mode=config.account_mode,
        balance=snapshot.balance,
        currency=snapshot.currency,
        other_mode=snapshot.other_mode,
        other_balance=snapshot.other_balance,
        other_currency=snapshot.other_currency,
        user_balance_id=snapshot.user_balance_id,
        strategy_display=display,
        strategy_id=config.strategy,
        strategy_params=params,
        asset=config.asset,
        trade_type=config.trade_type,
        amount=config.amount,
        duration_minutes=config.duration_minutes,
        dry_run=config.dry_run,
        max_stake=config.max_stake,
        max_open_trades=config.max_open_trades,
        daily_loss_limit=config.daily_loss_limit,
        max_trades_per_day=config.max_trades_per_day,
        cooldown_seconds=config.cooldown_seconds,
        enable_margin=config.enable_margin,
        kill_switch_active=Path(config.kill_switch_file).exists(),
    )



def cmd_doctor(args: argparse.Namespace) -> int:
    config = _load_config(args)
    print(design.banner())
    print(_account_card(config, AccountSnapshot(
        error="not fetched - doctor is offline, run python bot.py")))
    print(json.dumps(config.safe_summary(), indent=2))
    try:
        config.assert_trading_allowed()
        print("trading guards: OK for current mode/dry-run settings")
    except ConfigError as exc:
        print(f"trading guards: BLOCKED - {exc}")
    if not config.email or not config.password:
        print("credentials: not set yet (put IQ_EMAIL/IQ_PASSWORD in local .env)")
    else:
        print("credentials: set (values never shown)")
    print("note: protocol shapes are UNVERIFIED until a live probe run.")
    return 0


def _connected_broker(config: Config) -> tuple[IQClient, ClientBroker]:
    config.require_credentials()
    client = IQClient(config)
    client.connect()
    broker = ClientBroker(client, config)
    broker.fetch_balances()
    return client, broker


def cmd_probe(args: argparse.Namespace) -> int:
    config = _load_config(args)
    config.require_credentials()
    client = IQClient(config)
    run_probe(client, duration_seconds=args.seconds)
    return 0


def cmd_assets(args: argparse.Namespace) -> int:
    config = _load_config(args)
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        path = catalog.save()
        print(design.success(f"{len(catalog)} assets cached to {path}"))
        print(design.table(
            ["SYMBOL", "ID", "PAYOUT", "STATE"],
            [[a.symbol, a.active_id,
              f"{a.payout_percent:.0f}%" if a.payout_percent else "?",
              "open" if a.is_open else "closed"] for a in catalog.assets]))
        return 0
    finally:
        client.close()


def cmd_balance(args: argparse.Namespace) -> int:
    config = _load_config(args)
    client, broker = _connected_broker(config)
    try:
        balances = broker.fetch_balances()
        print(json.dumps(redact(balances), indent=2))
        print(f"selected user_balance_id for {config.account_mode}: "
              f"{broker.user_balance_id}")
        return 0
    finally:
        client.close()


def cmd_trade(args: argparse.Namespace) -> int:
    config = _load_config(args)
    direction = orders.validate_direction(args.direction)
    if not args.live_order:
        # Dry-run preview: no login, no order frame.  active_id may be
        # unknown offline, so show the payload shape with a placeholder.
        request = TradeRequest(
            trade_type=config.trade_type,
            asset_symbol=config.asset,
            active_id=0,
            direction=direction,
            amount=config.amount,
            duration_minutes=config.duration_minutes,
            user_balance_id=0,
            instrument_id=args.instrument_id or "INSTRUMENT_FROM_PRICE_STREAM",
        )
        name, version, body = orders.build_payload(
            request, margin_enabled=config.enable_margin
        )
        print("[dry-run] no order sent. Would call:")
        print(json.dumps({"name": name, "version": version, "body": body}, indent=2))
        print("active_id/user_balance_id are placeholders; live run fills "
              "them from the catalog/balance. Add --live-order to really send "
              "(PRACTICE first; REAL guards apply).")
        return 0

    config.dry_run = False
    config.assert_trading_allowed()
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        catalog.save()
        asset = catalog.require(config.asset)
        if not asset.is_open:
            print(f"warning: {asset.symbol} looks closed in the catalog")
        request = TradeRequest(
            trade_type=config.trade_type,
            asset_symbol=asset.symbol,
            active_id=asset.active_id,
            direction=direction,
            amount=config.amount,
            duration_minutes=config.duration_minutes,
            user_balance_id=broker.user_balance_id,
            instrument_id=args.instrument_id,
            payout_percent=asset.payout_percent,
        )
        trade_id = broker.place_order(request)
        print(f"placed trade {trade_id}: {direction} {asset.symbol} "
              f"{config.trade_type} amount={config.amount} mode={config.account_mode}")
        return 0
    finally:
        client.close()


def cmd_auto(args: argparse.Namespace) -> int:
    config = _load_config(args)
    if args.live:
        config.dry_run = False
    if not config.dry_run:
        config.assert_trading_allowed()
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        catalog.save()
        asset = catalog.require(config.asset)
        print(
            f"auto: asset={asset.symbol} id={asset.active_id} "
            f"type={config.trade_type} mode={config.account_mode} "
            f"dry_run={config.dry_run} amount={config.amount} "
            f"strategy={config.strategy}"
        )
        trader = Trader(config, broker, asset)
        status = trader.run(max_iterations=args.iterations)
        print(status)
        return 0
    finally:
        client.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bot.py", description="IQ Option Termux bot")
    parser.add_argument("--env-file", default=".env", help="path to .env (default .env)")
    sub = parser.add_subparsers(dest="command")  # no command -> menu/help

    sub.add_parser("doctor", help="config check without network or secrets")

    probe = sub.add_parser("probe", help="capture redacted websocket frames")
    probe.add_argument("--seconds", type=float, default=60.0)

    sub.add_parser("assets", help="fetch and cache the live asset catalog")
    sub.add_parser("balance", help="fetch balances")

    trade = sub.add_parser("trade", help="one manual trade (dry-run by default)")
    trade.add_argument("--direction", required=True, choices=["call", "put"])
    trade.add_argument("--asset")
    trade.add_argument("--trade-type", choices=["turbo", "binary", "digital", "margin"])
    trade.add_argument("--amount", type=float)
    trade.add_argument("--duration", type=int, help="duration in minutes")
    trade.add_argument("--instrument-id", help="digital instrument_id from price stream")
    trade.add_argument(
        "--live-order",
        action="store_true",
        help="actually send the order (guards apply; PRACTICE first)",
    )

    auto = sub.add_parser("auto", help="strategy auto loop")
    auto.add_argument("--asset")
    auto.add_argument("--trade-type", choices=["turbo", "binary", "digital", "margin"])
    auto.add_argument("--amount", type=float)
    auto.add_argument("--duration", type=int)
    auto.add_argument("--iterations", type=int, default=None)
    auto.add_argument(
        "--live",
        action="store_true",
        help="disable dry-run for this run (guards apply; PRACTICE first)",
    )
    return parser


_COMMANDS = {
    "doctor": cmd_doctor,
    "probe": cmd_probe,
    "assets": cmd_assets,
    "balance": cmd_balance,
    "trade": cmd_trade,
    "auto": cmd_auto,
}

_MENU = [
    ("Doctor / config check", "doctor"),
    ("Probe capture (redacted frames)", "probe"),
    ("Assets list", "assets"),
    ("Balance", "balance"),
    ("Dry-run trade preview", "trade"),
    ("Auto trade (guards apply)", "auto"),
    ("Exit", None),
]


def _menu_args(command: str, env_file: str) -> argparse.Namespace:
    """Namespace with the same defaults the CLI parser would produce."""
    return argparse.Namespace(
        env_file=env_file, command=command, seconds=60.0,
        direction="call", asset=None, trade_type=None, amount=None,
        duration=None, instrument_id=None, live_order=False,
        iterations=None, live=False,
    )


def interactive_menu(env_file: str = ".env", input_fn=input,
                     account_loader: Optional[
                         Callable[[Config], Any]] = None) -> int:
    """Termux menu with the ACCOUNT DETAILS card at the top.

    On startup the account details are loaded once (login + balances,
    read-only, then disconnect) and cached; they are refreshed after
    actions that can change the balance (probe/balance/trade/auto),
    never on every loop iteration.  ``account_loader`` is injectable
    for tests.  Menu actions dispatch to the same cmd_* functions as
    the CLI, so PRACTICE/dry-run defaults and REAL guards are never
    bypassed.
    """
    loader = account_loader or load_account_details
    snapshot: Optional[AccountSnapshot] = None
    refresh = True  # fetch once at startup, then only after actions
    while True:
        print(design.banner())
        config: Optional[Config] = None
        try:
            config = Config.from_env(env_file=env_file)
        except Exception as exc:  # config problems shown, menu still works
            print(design.warning(f"config: {exc}"))
        if config is not None:
            if refresh:
                if config.email and config.password:
                    print(design.info("connecting to load account "
                                      "details..."))
                try:
                    snapshot = _as_snapshot(loader(config))
                except Exception as exc:  # loader must never crash menu
                    snapshot = AccountSnapshot(
                        error=redact_text(str(exc))[:300])
                refresh = False
            print(_account_card(config, snapshot))
        print(design.menu([label for label, _ in _MENU]))
        try:
            choice = input_fn(design.paint("  iqbot> ", design.BOLD,
                                           design.MAGENTA)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not choice.isdigit() or not (1 <= int(choice) <= len(_MENU)):
            print(design.error("invalid choice, type a menu number"))
            continue
        command = _MENU[int(choice) - 1][1]
        if command is None:
            print(design.info("bye — PRACTICE first, always."))
            return 0
        args = _menu_args(command, env_file)
        if command == "trade":
            direction = input_fn("  direction call/put [call]: ").strip().lower()
            args.direction = direction if direction in ("call", "put") else "call"
            args.live_order = False  # menu trade is dry-run preview only
        try:
            _COMMANDS[command](args)
        except (ConfigError, ClientError, orders.OrderError,
                KeyError, ValueError) as exc:
            print(design.error(str(exc)))
        except KeyboardInterrupt:
            print(design.warning("stopped by user"))
        if command in ("probe", "balance", "trade", "auto"):
            refresh = True  # balance may have changed; refetch next loop


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        if sys.stdin.isatty() and sys.stdout.isatty():
            return interactive_menu(env_file=args.env_file)
        print(design.banner())
        try:
            config = Config.from_env(env_file=args.env_file)
            print(_account_card(config, AccountSnapshot(
                error="not fetched - non-interactive run, "
                      "open in Termux: python bot.py")))
        except Exception as exc:
            print(design.warning(f"config: {exc}"))
        parser.print_help()
        return 0
    try:
        return _COMMANDS[args.command](args)
    except (ConfigError, ClientError, orders.OrderError,
            KeyError, ValueError) as exc:
        print(design.error(str(exc)), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped by user")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
