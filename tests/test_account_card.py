import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from main import design  # noqa: E402
from main.config import Config, ConfigError  # noqa: E402
from main.main import AccountSnapshot, interactive_menu  # noqa: E402
from main.trader import (  # noqa: E402
    Trader, other_balance, parse_balances, select_balance,
)
from strategy import available_strategies, get_strategy  # noqa: E402


def full_card(**overrides):
    kwargs = dict(
        connected=True,
        account_mode="PRACTICE", balance=9990.58, currency="USD",
        other_mode="REAL", other_balance=0.0, user_balance_id=12345,
        strategy_display="EMA + RSI", strategy_id="ema_rsi",
        asset="EURUSD",
        trade_type="digital", amount=1.0, duration_minutes=1,
        max_stake=5.0, max_open_trades=1,
        daily_loss_limit=10.0, max_trades_per_day=20,
        cooldown_seconds=60, enable_margin=False,
        kill_switch_active=False, width=64, color=False,
    )
    kwargs.update(overrides)
    return design.account_card(**kwargs)


class AccountCardTests(unittest.TestCase):
    def test_card_shows_everything(self):
        out = full_card()
        for needle in (
            "ACCOUNT DETAILS", "● Connected",
            "PRACTICE", "safe demo", "$9,990.58", "REAL", "$0.00",
            "12345", "Strategy   : EMA + RSI (ema_rsi)",
            "EURUSD", "digital", "Per trade", "$1.00", "Expiry: 1 min",
            "LIVE ORDERS", "max stake $5.00", "Loss limit", "$10.00",
            "Trades/day", "max 20", "Cooldown", "60s",
            "Margin: disabled", "Kill switch: off",
        ):
            self.assertIn(needle, out)
        # Strategy parameters are internal to the strategy: the
        # bot's card must never show them.
        self.assertNotIn("Params", out)
        self.assertNotIn("EMA 9/21", out)
        self.assertNotIn("RSI 14", out)
        self.assertNotIn("mehedi42x@gmail.com", out)  # masked
        self.assertNotIn("D" + "RY-RUN", out)  # legacy badge is gone

    def test_card_real_live_and_unknown_balance(self):
        out = full_card(account_mode="REAL", balance=None,
                        connected=False,
                        connection_error="login failed (HTTP 401)")
        self.assertIn("REAL MONEY", out)
        self.assertIn("LIVE ORDERS", out)
        self.assertIn("unknown - not fetched", out)
        self.assertIn("○ Not connected", out)
        self.assertIn("login failed", out)

    def test_card_narrow_and_no_color(self):
        out = full_card(width=40)
        for line in out.splitlines():
            self.assertLessEqual(len(line), 40)
        self.assertNotIn("\033[", out)
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertNotIn("\033[", design.account_card(width=64))


class StrategyConfigTests(unittest.TestCase):
    def test_strategy_default_and_env(self):
        self.assertEqual(Config.from_env({}, env_file=None).strategy,
                         "ema_rsi")
        cfg = Config.from_env({"IQ_STRATEGY": "ema-rsi"}, env_file=None)
        self.assertEqual(cfg.strategy, "ema_rsi")
        self.assertEqual(cfg.safe_summary()["strategy"], "ema_rsi")

    def test_unknown_strategy_clear_error(self):
        with self.assertRaises(ConfigError) as ctx:
            Config.from_env({"IQ_STRATEGY": "magic"}, env_file=None)
        self.assertIn("available strategies: demo, ema_rsi", str(ctx.exception))
        with self.assertRaises(ValueError):
            get_strategy("magic")

    def test_registry_and_metadata(self):
        self.assertEqual(available_strategies(), ("demo", "ema_rsi"))
        strategy = get_strategy("ema_rsi")
        self.assertEqual(strategy.display_name, "EMA + RSI")
        # Protocol: strategy declares its candle needs; no parameter
        # summary is exposed to the bot.
        self.assertEqual(strategy.candle_size_seconds, 60)
        self.assertGreaterEqual(strategy.min_candles, 23)
        self.assertFalse(hasattr(strategy, "params_summary"))

    def test_trader_uses_configured_strategy(self):
        cfg = Config.from_env({}, env_file=None)

        class FakeBroker:
            open_count = 0

        class FakeAsset:
            symbol = "EURUSD"
            active_id = 1
            payout_percent = 87

        trader = Trader(cfg, FakeBroker(), FakeAsset())
        self.assertEqual(trader.strategy.name, "ema_rsi")
        injected = get_strategy("ema_rsi")
        trader2 = Trader(cfg, FakeBroker(), FakeAsset(), strategy=injected)
        self.assertIs(trader2.strategy, injected)


class BalanceParsingTests(unittest.TestCase):
    ROWS = [
        {"type": "PRACTICE", "amount": 9990.58, "currency": "USD", "id": 111},
        {"account_type": "REAL", "balance": "0.00",
         "currency_code": "USD", "user_balance_id": 222},
        {"type": "demo", "value": 5},
        "junk", {"type": "PRACTICE", "amount": "oops"},
    ]

    def test_parse_and_select(self):
        parsed = parse_balances(self.ROWS)
        self.assertEqual(parsed[0].mode, "PRACTICE")
        self.assertEqual(parsed[0].amount, 9990.58)
        selected = select_balance(self.ROWS, "PRACTICE")
        self.assertEqual(selected.user_balance_id, 111)
        other = other_balance(self.ROWS, "PRACTICE")
        self.assertEqual((other.mode, other.amount), ("REAL", 0.0))
        self.assertIsNone(select_balance([], "REAL"))
        self.assertEqual(parse_balances({"a": self.ROWS[0]})[0].amount,
                         9990.58)


class MenuStartupTests(unittest.TestCase):
    def _env_file(self, tmp, text="IQ_EMAIL=mehedi42x@gmail.com\n"
                                   "IQ_PASSWORD=hunter2\n"):
        path = Path(tmp) / ".env"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_menu_shows_card_before_menu_connected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = self._env_file(tmp)
            calls = []

            def loader(config):
                calls.append(config.account_mode)
                return AccountSnapshot(
                    connected=True, balance=9990.58, currency="USD",
                    other_mode="REAL", other_balance=0.0,
                    user_balance_id=12345)

            inputs = iter(["7"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = interactive_menu(
                    env_file=env_file,
                    input_fn=lambda prompt="": next(inputs),
                    account_loader=loader)
            out = buf.getvalue()
            self.assertEqual(code, 0)
            self.assertEqual(calls, ["PRACTICE"])  # fetched once
            self.assertLess(out.index("ACCOUNT DETAILS"),
                            out.index("MENU"))
            self.assertIn("$9,990.58", out)
            self.assertIn("Strategy   : EMA + RSI (ema_rsi)", out)
            self.assertNotIn("Params", out)
            self.assertNotIn("EMA 9/21", out)
            self.assertNotIn("gmail.com", out)
            self.assertNotIn("Email", out)
            self.assertNotIn("hunter2", out)
            self.assertNotIn("mehedi42x@gmail.com", out)

    def test_menu_failed_login_still_shows_card_and_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = self._env_file(tmp)

            def loader(config):
                raise RuntimeError("login failed (HTTP 401) ssid=leak")

            inputs = iter(["7"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = interactive_menu(
                    env_file=env_file,
                    input_fn=lambda prompt="": next(inputs),
                    account_loader=loader)
            out = buf.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("ACCOUNT DETAILS", out)
            self.assertIn("○ Not connected", out)
            self.assertIn("login failed", out)
            self.assertNotIn("Traceback", out)
            self.assertNotIn("leak", out)  # redacted
            self.assertIn("MENU", out)

    def test_menu_no_credentials_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = self._env_file(tmp, text="")
            inputs = iter(["7"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = interactive_menu(
                    env_file=env_file,
                    input_fn=lambda prompt="": next(inputs))
            out = buf.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("credentials not set", out)
            self.assertIn("unknown - not fetched", out)




class RealBalanceFetchTests(unittest.TestCase):
    def test_numeric_balance_types_and_profile_extract(self):
        from main.trader import extract_balances, select_balance, other_balance
        profile = {"data": {"balance": 9990.58, "balance_id": 555,
                            "balance_type": 4, "currency": "USD",
                            "balances": [
                                {"id": 555, "type": 4, "amount": 9990.58,
                                 "currency": "USD"},
                                {"id": 777, "type": 1, "amount": 0.0,
                                 "currency": "USD"}]}}
        rows = extract_balances(profile)
        self.assertEqual(select_balance(rows, "PRACTICE").amount, 9990.58)
        self.assertEqual(select_balance(rows, "PRACTICE").user_balance_id, 555)
        self.assertEqual(other_balance(rows, "PRACTICE").mode, "REAL")

    def test_fetch_balances_profile_fallback_after_ws_timeout(self):
        from main.config import Config
        from main.trader import ClientBroker
        from main.client import ClientError

        class FakeClient:
            on_event = None
            def wait_for_events(self, names, timeout=2.0):
                return False
            def request(self, *a, **k):
                raise ClientError("request internal-billing.get-balances timed out")
            def get_profile(self, timeout=8.0):
                return {"balances": [
                    {"id": 555, "type": 4, "amount": 9990.58, "currency": "USD"},
                    {"id": 777, "type": 1, "amount": 0.0, "currency": "USD"}]}

        cfg = Config.from_env({"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "x"},
                              env_file=None)
        broker = ClientBroker(FakeClient(), cfg)
        rows = broker.fetch_balances(timeout=1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(broker.user_balance_id, 555)

    def test_banner_no_backslashes_and_card_no_email(self):
        from main import design
        self.assertNotIn("\\", design.banner(width=80, color=False))
        self.assertNotIn("Email", design.account_card(width=64, color=False))

    def test_fetch_balances_uses_pushed_profile_event(self):
        from main.config import Config
        from main.trader import ClientBroker

        class FakeClient:
            on_event = None
            pushed_balances = [
                {"id": 555, "type": 4, "amount": 9990.58, "currency": "USD"},
                {"id": 777, "type": 1, "amount": 0.0, "currency": "USD"}]
            seen_event_names = ["timeSync", "profile"]
            def wait_for_events(self, names, timeout=2.0):
                return True

        cfg = Config.from_env({"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "x"},
                              env_file=None)
        broker = ClientBroker(FakeClient(), cfg)
        rows = broker.fetch_balances(timeout=1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(broker.user_balance_id, 555)


if __name__ == "__main__":
    unittest.main()
