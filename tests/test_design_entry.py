import argparse
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from main import design  # noqa: E402
from main import main as main_mod  # noqa: E402
from main.assets import Asset  # noqa: E402
from main.config import ConfigError  # noqa: E402
from main.main import (  # noqa: E402
    AccountSnapshot, build_parser, cmd_auto, cmd_trade,
    interactive_menu, main,
)


class TestDesign(unittest.TestCase):
    def test_banner_plain_no_ansi(self):
        out = design.banner(width=80, color=False)
        self.assertIn("IQ Option", out)
        self.assertNotIn("\033[", out)

    def test_banner_narrow_fits(self):
        for line in design.banner(width=40, color=False).splitlines():
            self.assertLessEqual(len(line), 40)

    def test_status_panel_practice_and_real(self):
        p = design.status_panel(account_mode="PRACTICE", color=False)
        self.assertIn("PRACTICE", p)
        self.assertIn("LIVE ORDERS", p)
        self.assertNotIn("D" + "RY-RUN", p)
        r = design.status_panel(account_mode="REAL", color=False)
        self.assertIn("REAL MONEY", r)
        self.assertIn("LIVE ORDERS", r)
        self.assertIn("real money at risk", r)

    def test_menu_numbered(self):
        out = design.menu(["Doctor", "Exit"], width=60, color=False)
        self.assertIn("[1]", out)
        self.assertIn("[2] Exit", out)

    def test_no_color_env(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(design.colors_enabled(io.StringIO()))
            self.assertNotIn("\033[", design.success("ok"))

    def test_table_and_result_card_and_progress(self):
        t = design.table(["SYMBOL", "ID"], [["EURUSD", 1]],
                         width=40, color=False)
        self.assertIn("EURUSD", t)
        card = design.trade_result_card(
            asset="EURUSD", direction="put", amount=1.0, result="WIN",
            profit=0.87, payout_percent=87, color=False)
        self.assertIn("WIN", card)
        self.assertIn("+$0.87", card)
        self.assertIn("50%", design.progress_bar(1, 2, color=False))
        self.assertIn("loading", design.spinner_line(0, "loading",
                                                     color=False))


class TestEntry(unittest.TestCase):
    def test_main_no_args_non_tty_prints_help_no_hang(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main([])
        self.assertEqual(code, 0)
        self.assertIn("doctor", buf.getvalue())

    def test_menu_exit_choice(self):
        inputs = iter(["7"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = interactive_menu(
                env_file="nonexistent.env",
                input_fn=lambda prompt="": next(inputs),
                account_loader=lambda config: AccountSnapshot(
                    error="credentials not set in .env"))
        self.assertEqual(code, 0)
        self.assertIn("MENU", buf.getvalue())

    def test_bot_py_help_subprocess(self):
        proc = subprocess.run(
            [sys.executable, "bot.py", "--help"], cwd=ROOT,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("doctor", proc.stdout)


class _FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _FakeCatalog:
    def save(self):
        return "data/assets.json"

    def require(self, symbol, mode=""):
        return Asset(active_id=1, symbol=symbol,
                     payout_percent=87.0, is_open=True)


class _FakeBroker:
    def __init__(self):
        self.user_balance_id = 12345
        self.placed = []

    def fetch_catalog(self):
        return _FakeCatalog()

    def place_order(self, request):
        self.placed.append(request)
        return "trade-99"


def _trade_args(env_file):
    return argparse.Namespace(
        env_file=env_file, command="trade", direction="call",
        asset=None, trade_type=None, amount=None, duration=None,
        instrument_id=None)


def _auto_args(env_file):
    return argparse.Namespace(
        env_file=env_file, command="auto", asset=None,
        trade_type=None, amount=None, duration=None, iterations=1)


class TestLiveOrderCommands(unittest.TestCase):
    """Trade/auto always send live orders on the selected account."""

    def test_cmd_trade_places_one_order_on_practice(self):
        client, broker = _FakeClient(), _FakeBroker()
        buf = io.StringIO()
        with mock.patch.object(
                main_mod, "_connected_broker",
                return_value=(client, broker)), redirect_stdout(buf):
            code = cmd_trade(_trade_args("nonexistent.env"))
        self.assertEqual(code, 0)
        self.assertEqual(len(broker.placed), 1)
        request = broker.placed[0]
        self.assertEqual(request.direction, "call")
        self.assertEqual(request.asset_symbol, "EURUSD")
        self.assertEqual(request.amount, 1.0)
        self.assertEqual(request.user_balance_id, 12345)
        self.assertIn("placed trade trade-99", buf.getvalue())
        self.assertTrue(client.closed)

    def test_cmd_auto_runs_trader_live_on_practice(self):
        client, broker = _FakeClient(), _FakeBroker()
        seen = {}

        class FakeTrader:
            def __init__(self, config, broker_, asset):
                seen["mode"] = config.account_mode
                seen["broker"] = broker_

            def run(self, max_iterations=None):
                seen["iterations"] = max_iterations
                return "finished"

        buf = io.StringIO()
        with mock.patch.object(
                main_mod, "_connected_broker",
                return_value=(client, broker)), \
                mock.patch.object(main_mod, "Trader", FakeTrader), \
                redirect_stdout(buf):
            code = cmd_auto(_auto_args("nonexistent.env"))
        self.assertEqual(code, 0)
        self.assertEqual(seen["mode"], "PRACTICE")
        self.assertIs(seen["broker"], broker)
        self.assertEqual(seen["iterations"], 1)
        self.assertIn("orders=LIVE", buf.getvalue())

    def test_real_trade_and_auto_blocked_without_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("IQ_ACCOUNT_MODE=REAL\n",
                                encoding="utf-8")
            with mock.patch.object(
                    main_mod, "_connected_broker") as connect:
                with self.assertRaises(ConfigError):
                    cmd_trade(_trade_args(str(env_file)))
                with self.assertRaises(ConfigError):
                    cmd_auto(_auto_args(str(env_file)))
            connect.assert_not_called()  # blocked before any login

    def test_parser_has_no_simulation_flags(self):
        parser = build_parser()
        args = parser.parse_args(["trade", "--direction", "call"])
        self.assertFalse(hasattr(args, "live_order"))
        auto = parser.parse_args(["auto", "--iterations", "2"])
        self.assertFalse(hasattr(auto, "live"))
        with redirect_stdout(io.StringIO()), \
                mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(
                    ["trade", "--direction", "call", "--live-order"])


if __name__ == "__main__":
    unittest.main()
