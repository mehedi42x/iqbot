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
from typing import Optional, Sequence

from . import design, orders
from .assets import AssetCatalog
from .client import ClientError, IQClient
from .config import Config, ConfigError
from .orders import TradeRequest
from .probe import run_probe
from .redact import redact
from .trader import ClientBroker, Trader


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


def cmd_doctor(args: argparse.Namespace) -> int:
    config = _load_config(args)
    print(design.banner())
    print(design.status_panel(
        account_mode=config.account_mode, asset=config.asset,
        trade_type=config.trade_type, amount=config.amount,
        dry_run=config.dry_run))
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
            f"dry_run={config.dry_run} amount={config.amount}"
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


def interactive_menu(env_file: str = ".env", input_fn=input) -> int:
    """Termux menu. Dispatches to the same cmd_* functions as the CLI,
    so PRACTICE/dry-run defaults and REAL guards are never bypassed."""
    while True:
        print(design.banner())
        try:
            config = Config.from_env(env_file=env_file)
            print(design.status_panel(
                account_mode=config.account_mode, asset=config.asset,
                trade_type=config.trade_type, amount=config.amount,
                dry_run=config.dry_run))
        except Exception as exc:  # config problems shown, menu still works
            print(design.warning(f"config: {exc}"))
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
        except (ConfigError, ClientError, orders.OrderError, KeyError) as exc:
            print(design.error(str(exc)))
        except KeyboardInterrupt:
            print(design.warning("stopped by user"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        if sys.stdin.isatty() and sys.stdout.isatty():
            return interactive_menu(env_file=args.env_file)
        print(design.banner())
        parser.print_help()
        return 0
    try:
        return _COMMANDS[args.command](args)
    except (ConfigError, ClientError, orders.OrderError, KeyError) as exc:
        print(design.error(str(exc)), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped by user")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
