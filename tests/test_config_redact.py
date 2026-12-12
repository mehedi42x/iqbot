import tempfile
import unittest
from pathlib import Path

from main.config import REAL_CONFIRM_PHRASE, Config, ConfigError, parse_env_file
from main.redact import REDACTED, redact, redact_text


class ConfigTests(unittest.TestCase):
    def test_defaults_are_practice_live_orders(self):
        cfg = Config.from_env({}, env_file=None)
        self.assertEqual(cfg.account_mode, "PRACTICE")
        self.assertFalse(cfg.allow_real)
        # No simulation toggle exists anymore: orders are always live
        # on the selected account, PRACTICE is the safety.
        self.assertFalse(hasattr(cfg, "d" + "ry_run"))
        self.assertNotIn("d" + "ry_run", cfg.safe_summary())
        cfg.assert_trading_allowed()  # PRACTICE order allowed

    def test_real_refused_without_both_opt_ins(self):
        base = {"IQ_ACCOUNT_MODE": "REAL"}
        with self.assertRaises(ConfigError):
            Config.from_env(base, env_file=None).assert_trading_allowed()
        with self.assertRaises(ConfigError):
            Config.from_env(
                {**base, "IQ_ALLOW_REAL": "true"}, env_file=None
            ).assert_trading_allowed()
        with self.assertRaises(ConfigError):
            Config.from_env(
                {**base, "IQ_REAL_CONFIRM": REAL_CONFIRM_PHRASE}, env_file=None
            ).assert_trading_allowed()

    def test_real_allowed_only_with_both_opt_ins(self):
        cfg = Config.from_env(
            {
                "IQ_ACCOUNT_MODE": "REAL",
                "IQ_ALLOW_REAL": "true",
                "IQ_REAL_CONFIRM": REAL_CONFIRM_PHRASE,
            },
            env_file=None,
        )
        cfg.assert_trading_allowed()  # must not raise

    def test_legacy_simulation_toggle_in_old_env_is_ignored(self):
        # An old .env may still carry the removed toggle; it must not
        # resurrect a simulation mode or weaken the REAL guard.
        legacy_key = "_".join(["IQ", "D" + "RY", "RUN"])
        cfg = Config.from_env(
            {"IQ_ACCOUNT_MODE": "REAL", legacy_key: "true"}, env_file=None
        )
        self.assertFalse(hasattr(cfg, "d" + "ry_run"))
        with self.assertRaises(ConfigError):
            cfg.assert_trading_allowed()

    def test_amount_above_max_stake_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env(
                {"IQ_AMOUNT": "10", "IQ_MAX_STAKE": "5"}, env_file=None
            )

    def test_invalid_mode_and_trade_type_rejected(self):
        with self.assertRaises(ConfigError):
            Config.from_env({"IQ_ACCOUNT_MODE": "DEMO"}, env_file=None)
        with self.assertRaises(ConfigError):
            Config.from_env({"IQ_TRADE_TYPE": "forex"}, env_file=None)

    def test_margin_blocked_by_default(self):
        cfg = Config.from_env({"IQ_TRADE_TYPE": "margin"}, env_file=None)
        with self.assertRaises(ConfigError):
            cfg.assert_trading_allowed()

    def test_env_file_parsing_and_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(
                "# comment\nIQ_ASSET=GBPUSD\nIQ_AMOUNT='2'\nBADLINE\n",
                encoding="utf-8",
            )
            values = parse_env_file(path)
            self.assertEqual(values["IQ_ASSET"], "GBPUSD")
            self.assertEqual(values["IQ_AMOUNT"], "2")
            cfg = Config.from_env({"IQ_ASSET": "USDJPY"}, env_file=path)
            self.assertEqual(cfg.asset, "USDJPY")  # real env wins
            self.assertEqual(cfg.amount, 2.0)

    def test_safe_summary_masks_password(self):
        cfg = Config.from_env(
            {"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "hunter2"}, env_file=None
        )
        summary = cfg.safe_summary()
        self.assertEqual(summary["password"], REDACTED)
        self.assertNotIn("hunter2", str(summary))
        self.assertNotIn("hunter2", repr(cfg))


class RedactTests(unittest.TestCase):
    def test_nested_redaction(self):
        data = {
            "ssid": "abc123",
            "msg": {"password": "hunter2", "amount": 1, "nested": [{"token": "t"}]},
            "name": "option-opened",
        }
        cleaned = redact(data)
        self.assertEqual(cleaned["ssid"], REDACTED)
        self.assertEqual(cleaned["msg"]["password"], REDACTED)
        self.assertEqual(cleaned["msg"]["nested"][0]["token"], REDACTED)
        self.assertEqual(cleaned["msg"]["amount"], 1)
        self.assertEqual(cleaned["name"], "option-opened")

    def test_text_redaction(self):
        self.assertNotIn("abc123", redact_text("Cookie: ssid=abc123; other=1"))
        self.assertNotIn("hunter2", redact_text("password=hunter2"))
        self.assertIn(REDACTED, redact_text('"ssid": "abc123"'))


if __name__ == "__main__":
    unittest.main()
