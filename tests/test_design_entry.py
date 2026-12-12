import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from main import design  # noqa: E402
from main.main import AccountSnapshot, interactive_menu, main  # noqa: E402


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
        self.assertIn("DRY-RUN", p)
        r = design.status_panel(account_mode="REAL", dry_run=False,
                                color=False)
        self.assertIn("REAL MONEY", r)
        self.assertIn("LIVE ORDERS", r)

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


if __name__ == "__main__":
    unittest.main()
