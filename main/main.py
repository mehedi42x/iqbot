"""App orchestration + CLI (run via bot.py in the repo root).

No args in a TTY opens the interactive Termux menu (main/design.py);
subcommands work as before:

Commands:
  doctor   config check, no network, secrets masked
  probe    connect + capture redacted frames for a bounded time
  assets   fetch + cache the live asset catalog, print it
  balance  fetch balances for the configured account mode
  trade    one manual trade, sent live to the selected account
  auto     strategy auto loop, live orders (guards apply)

Orders are always live on the selected account (PRACTICE by default;
REAL needs the double guard).  Startup/doctor/probe/assets/balance
never place orders.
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
from .probe import attach_recorder, run_probe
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
            error="credentials not set in .env (EMAIL/PASSWORD)")
    client = IQClient(config)
    connected = False
    try:
        client.connect()
        connected = True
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
        prefix = "balance fetch failed: " if connected else ""
        return AccountSnapshot(
            connected=connected,
            error=prefix + redact_text(str(exc))[:300])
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
    except Exception:
        display = config.strategy
    return design.account_card(
        connected=snapshot.connected,
        connection_error=snapshot.error,
        account_mode=config.account_mode,
        balance=snapshot.balance,
        currency=snapshot.currency,
        other_mode=snapshot.other_mode,
        other_balance=snapshot.other_balance,
        other_currency=snapshot.other_currency,
        user_balance_id=snapshot.user_balance_id,
        strategy_display=display,
        strategy_id=config.strategy,
        asset=config.asset,
        trade_type=config.trade_type,
        amount=config.amount,
        duration_minutes=config.duration_minutes,
        max_open_trades=config.max_open_trades,
        daily_loss_limit=config.daily_loss_limit,
        cooldown_seconds=config.cooldown_seconds,
        kill_switch_active=Path(config.kill_switch_file).exists(),
        smart_mode=config.smart_mode,
    )



def cmd_doctor(args: argparse.Namespace) -> int:
    config = _load_config(args)
    design.animate_banner()
    print(_account_card(config, AccountSnapshot(
        error="not fetched - doctor is offline, run python bot.py")))
    print(json.dumps(config.safe_summary(), indent=2))
    try:
        config.assert_trading_allowed()
        print("trading guards: OK - orders go live on "
              f"{config.account_mode}")
    except ConfigError as exc:
        print(f"trading guards: BLOCKED - {exc}")
    if not config.email or not config.password:
        print("credentials: not set yet (put EMAIL/PASSWORD in local .env)")
    else:
        print("credentials: set (values never shown)")
    print("note: protocol shapes are UNVERIFIED until a live probe run.")
    return 0


def _connected_broker(config: Config) -> tuple[IQClient, ClientBroker]:
    config.require_credentials()
    client = IQClient(config)
    attach_recorder(client)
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
        for mode in ("blitz", "binary", "digital"):
            rows = catalog.by_mode(mode)
            print(design.section(f"{mode.upper()} ({len(rows)} assets)"))
            print(design.table(
                ["SYMBOL", "ACTIVE ID", "PAYOUT", "STATE"],
                [[a.symbol, a.active_id,
                  f"{a.payout_percent:.0f}%" if a.payout_percent else "?",
                  "open" if a.is_open else "closed"] for a in rows]))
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
    config.assert_trading_allowed()
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        catalog.save()
        asset = catalog.require(config.asset, config.trade_type)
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


_menu_config_override = [None]


def cmd_auto(args: argparse.Namespace) -> int:
    config = _menu_config_override[0] or _load_config(args)
    _menu_config_override[0] = None
    config.assert_trading_allowed()
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        catalog.save()
        # IQ_ASSET: one asset, comma list, or empty = all real market.
        # Real market only when list/empty; single OTC still allowed
        # only if explicitly named alone.
        wanted = [a.strip().upper() for a in config.asset.split(",")
                  if a.strip()]
        assets = []
        if len(wanted) == 1 and "OTC" in wanted[0]:
            assets = [catalog.require(wanted[0], config.trade_type)]
        elif wanted:
            for symbol in wanted:
                if "OTC" in symbol:
                    continue
                lookup = getattr(catalog, "lookup", None)
                if lookup is None:
                    found = catalog.require(symbol, config.trade_type)
                else:
                    found = (lookup(symbol, config.trade_type)
                             or lookup(symbol + "-OP",
                                       config.trade_type))
                if found is None or "OTC" in found.symbol:
                    continue
                if not found.is_open:
                    continue
                if config.min_payout and (
                        found.payout_percent is None
                        or found.payout_percent < config.min_payout):
                    continue
                assets.append(found)
        else:
            for found in catalog.by_mode(config.trade_type):
                if "OTC" in found.symbol or not found.is_open:
                    continue
                if config.min_payout and (
                        found.payout_percent is None
                        or found.payout_percent < config.min_payout):
                    continue
                assets.append(found)
        if not assets:
            print("No active real-market asset matches settings")
            return 1
        print("Assets: " + ", ".join(
            f"{a.symbol} {a.payout_percent}%" for a in assets[:20]))
        trader = Trader(config, broker, assets[0])
        trader.assets = assets
        trader.run(max_iterations=args.iterations)
        return 0
    finally:
        client.close()


def cmd_backtest(args: argparse.Namespace) -> int:
    """Backtest the .env-selected strategy on the .env asset."""
    from strategy import get_strategy
    from .backtest import (load_cached, merge_candles, resolve_asset,
                           run_backtest, save_cached)
    config = _load_config(args)
    print(design.paint("  Backtest", design.BOLD, design.CYAN))
    days = getattr(args, "days", None)
    if not days:
        raw = input("  How many days? (e.g. 7): ").strip()
        days = float(raw) if raw else 7
    client, broker = _connected_broker(config)
    try:
        catalog = broker.fetch_catalog()
        asset = resolve_asset(catalog, config.asset, config.trade_type)
        strategy = get_strategy(config.strategy)
        print(f"  {strategy.display_name} | {asset.symbol.removesuffix('-OP')} "
              f"({config.trade_type}) | {days:g} days")

        from rich.console import Console
        from rich.progress import (BarColumn, Progress, TextColumn,
                                   TimeElapsedColumn)
        console = Console()
        with Progress(TextColumn("  {task.description}"),
                      BarColumn(bar_width=None),
                      TextColumn("{task.percentage:>3.0f}%"),
                      TimeElapsedColumn(), console=console,
                      transient=True) as progress:
            cached = load_cached(asset.symbol,
                                 strategy.candle_size_seconds)
            need = int(days * 86400 / strategy.candle_size_seconds)
            if len(cached) >= need:
                candles = cached[-need:]
                print(f"  Using saved candles ({len(candles)})")
            else:
                dl = progress.add_task("Downloading", total=100)
                fresh = broker.get_candles_range(
                    asset, strategy.candle_size_seconds, days,
                    progress=lambda d, t: progress.update(
                        dl, completed=d / t * 100 if t else 100))
                candles = merge_candles(cached, fresh)
                save_cached(asset.symbol, strategy.candle_size_seconds,
                            candles)
                candles = candles[-need:]
            ts = progress.add_task("Testing    ", total=100)
            result = run_backtest(
                candles, strategy,
                payout_percent=asset.payout_percent or 86.0,
                amount=config.amount, config=config,
                progress=lambda d, t: progress.update(
                    ts, completed=d / t * 100 if t else 100))
        color = design.GREEN if result["profit"] >= 0 else design.RED
        print(f"  Candles: {result['candles']}")
        print(f"  Trades: {result['trades']}  Wins: {result['wins']}  "
              f"Losses: {result['losses']}  Draws: {result['ties']}")
        print(f"  Win rate: {result['win_rate']}%  "
              f"Breakeven: {result['breakeven']}%")
        print(f"  Best streak: {result['best_streak']} wins  "
              f"Worst streak: {result['worst_streak']} losses")
        print(f"  Max profit reached: ${result['max_profit']:+.2f}")
        print(f"  Max loss reached: ${result['max_loss']:+.2f}")
        print(f"  Max drawdown: ${result['max_drawdown']:.2f}")
        print(design.paint(f"  PnL: ${result['profit']:+.2f}",
                           design.BOLD, color))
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
    bt = sub.add_parser("backtest", help="backtest .env strategy/asset")
    bt.add_argument("--days", type=float, default=None)

    trade = sub.add_parser(
        "trade", help="one manual trade, sent live to the selected "
        "account (PRACTICE default)")
    trade.add_argument("--direction", required=True, choices=["call", "put"])
    trade.add_argument("--asset")
    trade.add_argument("--trade-type", choices=["blitz", "binary", "digital", "margin"])
    trade.add_argument("--amount", type=float)
    trade.add_argument("--duration", type=int, help="duration in minutes")
    trade.add_argument("--instrument-id", help="digital instrument_id from price stream")
    auto = sub.add_parser("auto", help="strategy auto loop")
    auto.add_argument("--asset")
    auto.add_argument("--trade-type", choices=["blitz", "binary", "digital", "margin"])
    auto.add_argument("--amount", type=float)
    auto.add_argument("--duration", type=int)
    auto.add_argument("--iterations", type=int, default=None)
    return parser


_COMMANDS = {
    "doctor": cmd_doctor,
    "probe": cmd_probe,
    "assets": cmd_assets,
    "balance": cmd_balance,
    "trade": cmd_trade,
    "auto": cmd_auto,
    "backtest": cmd_backtest,
}

_MENU = [
    ("▶ Start Trade", "auto"),
    ("⚙ Settings", "settings"),
    ("✕ Exit", None),
]
_SETTINGS_MENU = [
    ("Doctor / config check", "doctor"),
    ("Probe capture", "probe"),
    ("Assets list", "assets"),
    ("Balance", "balance"),
    ("Backtest", "backtest"),
    ("← Back", None),
]


def _clear() -> None:
    print("\033[2J\033[H", end="", flush=True)


def _menu_args(command: str, env_file: str) -> argparse.Namespace:
    """Namespace with the same defaults the CLI parser would produce."""
    return argparse.Namespace(
        env_file=env_file, command=command, seconds=60.0,
        direction="call", asset=None, trade_type=None, amount=None,
        duration=None, instrument_id=None,
        iterations=None, days=None,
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
    the CLI, so the PRACTICE default and REAL guards are never
    bypassed.  Menu trade/auto place live orders on the selected
    account.
    """
    loader = account_loader or load_account_details
    snapshot: Optional[AccountSnapshot] = None
    refresh = True  # fetch once at startup, then only after actions
    while True:
        _clear()
        print(design.paint("  ◆ IQBOT", design.BOLD, design.CYAN))
        config: Optional[Config] = None
        try:
            config = Config.from_env(env_file=env_file)
        except Exception as exc:  # config problems shown, menu still works
            print(design.warning(f"config: {exc}"))
        if config is not None:
            if refresh:
                try:
                    with design.connecting():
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
        if command == "auto":
            print(design.menu(["IQ Option Original", "Third Party API (Kraken)"]))
            try:
                sub = input_fn("  iqbot> ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if sub == "2" and config is not None:
                config.data_source = "thirdparty"
                config.strategy = "footprint"
            elif config is not None:
                config.data_source = "iqoption"
            _menu_config_override[0] = config
        _clear()
        if config is not None:
            print(_account_card(config, snapshot))
            if command == "auto":
                print(design.paint("  Trades", design.BOLD, design.CYAN))
        if command is None:
            return 0
        if command == "settings":
            print(design.menu([label for label, _ in _SETTINGS_MENU]))
            try:
                sub = input_fn("  iqbot> ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if not sub.isdigit() or not (1 <= int(sub) <= len(_SETTINGS_MENU)):
                continue
            command = _SETTINGS_MENU[int(sub) - 1][1]
            _clear()
            if command is None:
                continue
        args = _menu_args(command, env_file)
        try:
            _COMMANDS[command](args)
        except (ConfigError, ClientError, orders.OrderError,
                KeyError, ValueError, RuntimeError) as exc:
            print(design.error(str(exc)))
        except KeyboardInterrupt:
            print()  # Ctrl+C while running -> back to menu smoothly
            refresh = True
        if command in ("probe", "balance", "trade", "auto"):
            refresh = True  # balance may have changed; refetch next loop
        if command in ("doctor", "assets", "balance", "backtest"):
            try:
                input_fn("  Press Enter to return to menu...")
            except (EOFError, KeyboardInterrupt):
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        if sys.stdin.isatty() and sys.stdout.isatty():
            return interactive_menu(env_file=args.env_file)
        design.animate_banner()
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
            KeyError, ValueError, RuntimeError) as exc:
        print(design.error(str(exc)), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped by user")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
