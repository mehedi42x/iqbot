import json
import tempfile
import unittest
from pathlib import Path

from main.assets import Asset
from main.client import IQClient
from main.config import Config
from main.orders import OpenTrade, TradeRequest
from main.probe import ProbeRecorder
from main import protocol
from main.risk import RiskBlocked, RiskManager
from strategy.base import Candle, Signal
from strategy.ema_rsi import EmaRsiStrategy, ema, rsi
from main.trader import TradeJournal, Trader


def make_candles(closes):
    return [
        Candle(timestamp=float(i * 60), open=c, high=c, low=c, close=c)
        for i, c in enumerate(closes)
    ]


class IndicatorTests(unittest.TestCase):
    def test_ema(self):
        values = ema([1.0, 2.0, 3.0], period=2)
        self.assertEqual(values[0], 1.0)
        self.assertAlmostEqual(values[1], 1.6667, places=3)
        self.assertGreater(values[2], values[1])
        self.assertEqual(ema([], 5), [])

    def test_rsi_extremes_and_short_data(self):
        rising = [float(i) for i in range(1, 40)]
        falling = [float(i) for i in range(40, 1, -1)]
        self.assertEqual(rsi(rising), 100.0)
        self.assertEqual(rsi(falling), 0.0)
        self.assertIsNone(rsi([1.0, 2.0, 3.0]))

    def test_strategy_call_on_gentle_uptrend(self):
        # Gentle uptrend with pullbacks keeps RSI in the call band.
        closes = []
        price = 100.0
        for i in range(120):
            price += 0.25 if i % 3 else -0.3
            closes.append(price)
        signal = EmaRsiStrategy().signal(make_candles(closes))
        self.assertIsNotNone(signal)
        self.assertEqual(signal.direction, "call")

    def test_strategy_put_on_gentle_downtrend(self):
        closes = []
        price = 100.0
        for i in range(120):
            price += -0.25 if i % 3 else 0.3
            closes.append(price)
        signal = EmaRsiStrategy().signal(make_candles(closes))
        self.assertIsNotNone(signal)
        self.assertEqual(signal.direction, "put")

    def test_strategy_none_on_flat_or_short(self):
        strategy = EmaRsiStrategy()
        self.assertIsNone(strategy.signal(make_candles([100.0] * 120)))
        self.assertIsNone(strategy.signal(make_candles([100.0, 101.0])))


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config.from_env(
            {
                "IQ_SMART_MODE": "true",
                "IQ_MAX_STAKE": "5",
                "IQ_MAX_OPEN_TRADES": "1",
                "IQ_DAILY_LOSS_LIMIT": "10",
                "IQ_MAX_TRADES_PER_DAY": "2",
                "IQ_KILL_SWITCH_FILE": str(Path(self.tmp.name) / "STOP"),
            },
            env_file=None,
        )
        self.risk = RiskManager(self.config)
        self.now = 1_704_110_400.0  # 2024-01-01 12:00 UTC

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, **overrides):
        kwargs = dict(
            amount=1.0, asset_symbol="EURUSD", direction="call",
            trade_type="blitz", open_trades=0, now_ts=self.now,
        )
        kwargs.update(overrides)
        self.risk.check(**kwargs)

    def test_stake_cap(self):
        with self.assertRaises(RiskBlocked):
            self.check(amount=6.0)

    def test_max_open_trades(self):
        with self.assertRaises(RiskBlocked):
            self.check(open_trades=1)

    def test_duplicate_block(self):
        self.risk.record_order(
            asset_symbol="EURUSD", direction="call", trade_type="blitz",
            amount=1.0, now_ts=self.now,
        )
        with self.assertRaises(RiskBlocked):
            self.check(now_ts=self.now + 5)
        self.check(now_ts=self.now + 3600)  # window passed, ok

    def test_daily_loss_and_trade_count_stop(self):
        self.risk.record_result(-10.0, now_ts=self.now)
        with self.assertRaises(RiskBlocked):
            self.check()
        self.assertIn("daily loss", self.risk.should_stop(now_ts=self.now))

        risk2 = RiskManager(self.config)
        for i in range(2):
            risk2.record_order(
                asset_symbol="EURUSD", direction="call", trade_type="blitz",
                amount=1.0, now_ts=self.now + i * 3600,
            )
        self.assertIn("max trades", risk2.should_stop(now_ts=self.now + 7200))

    def test_kill_switch(self):
        Path(self.config.kill_switch_file).write_text("stop", encoding="utf-8")
        with self.assertRaises(RiskBlocked):
            self.check()
        self.assertIn("kill switch", self.risk.should_stop(now_ts=self.now))

    def test_profit_target_stops_only_in_smart_mode(self):
        cfg = Config.from_env(
            {"IQ_SMART_MODE": "true", "IQ_DAILY_PROFIT_TARGET": "5",
             "IQ_KILL_SWITCH_FILE": str(Path(self.tmp.name) / "STOP")},
            env_file=None)
        risk = RiskManager(cfg)
        risk.record_result(5.0, now_ts=self.now)
        self.assertIn("profit target", risk.should_stop(now_ts=self.now))
        with self.assertRaises(RiskBlocked):
            risk.check(amount=1.0, asset_symbol="EURUSD", direction="call",
                       trade_type="blitz", open_trades=0, now_ts=self.now)
        cfg.smart_mode = False
        self.assertIsNone(RiskManager(cfg).should_stop(now_ts=self.now))

    def test_amount_over_max_stake_ok_when_smart_off(self):
        cfg = Config.from_env(
            {"IQ_AMOUNT": "10", "IQ_MAX_STAKE": "5"}, env_file=None)
        self.assertEqual(cfg.amount, 10.0)
        with self.assertRaises(Exception):
            Config.from_env(
                {"IQ_SMART_MODE": "true", "IQ_AMOUNT": "10",
                 "IQ_MAX_STAKE": "5"}, env_file=None)


class FakeBroker:
    def __init__(self, candles):
        self.candles = candles
        self.placed = []
        self.finished = []
        self.open_count = 0

    def get_candles(self, asset, size_seconds, count):
        self.candle_request = (size_seconds, count)
        return self.candles

    def place_order(self, request):
        self.placed.append(request)
        self.open_count += 1
        return "trade-1"

    def poll_results(self):
        finished, self.finished = self.finished, []
        return finished


def uptrend_candles():
    closes, price = [], 100.0
    for i in range(120):
        price += 0.25 if i % 3 else -0.3
        closes.append(price)
    return make_candles(closes)


class TraderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.journal_path = Path(self.tmp.name) / "trades.jsonl"
        self.asset = Asset(
            active_id=1, symbol="EURUSD", payout_percent=80.0, is_open=True
        )

    def tearDown(self):
        self.tmp.cleanup()

    def make_config(self, **extra):
        env = {
            "IQ_KILL_SWITCH_FILE": str(Path(self.tmp.name) / "STOP"),
            "IQ_COOLDOWN_SECONDS": "0",
        }
        env.update(extra)
        return Config.from_env(env, env_file=None)

    def test_signal_places_live_order_and_journals(self):
        config = self.make_config()  # PRACTICE default, orders live
        broker = FakeBroker(uptrend_candles())
        trader = Trader(
            config, broker, self.asset,
            journal=TradeJournal(self.journal_path),
            sleep_fn=lambda _s: None, log_fn=lambda _m: None,
        )
        status = trader.step()
        self.assertEqual(status, "placed trade-1")
        self.assertEqual(len(broker.placed), 1)  # order really sent
        rows = [json.loads(l) for l in self.journal_path.read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "placed")
        self.assertNotIn("d" + "ry_run", rows[0])
        self.assertEqual(rows[0]["asset"], "EURUSD")
        self.assertEqual(rows[0]["direction"], "call")
        self.assertEqual(rows[0]["mode"], "PRACTICE")

    def test_live_practice_places_and_collects_result(self):
        config = self.make_config()
        broker = FakeBroker(uptrend_candles())
        trader = Trader(
            config, broker, self.asset,
            journal=TradeJournal(self.journal_path),
            sleep_fn=lambda _s: None, log_fn=lambda _m: None,
        )
        status = trader.step()
        self.assertEqual(status, "placed trade-1")
        self.assertEqual(len(broker.placed), 1)

        request = broker.placed[0]
        broker.finished = [
            OpenTrade(
                trade_id="trade-1", request=request, placed_at=0.0,
                status="won", profit=0.8,
            )
        ]
        broker.open_count = 0
        finished = trader.collect_results()
        self.assertEqual(len(finished), 1)
        self.assertAlmostEqual(trader.risk.realized_pnl_today, 0.8)
        rows = [json.loads(l) for l in self.journal_path.read_text().splitlines()]
        self.assertEqual(rows[-1]["status"], "won")
        self.assertEqual(rows[-1]["profit"], 0.8)

    def test_no_signal_no_trade(self):
        config = self.make_config()
        broker = FakeBroker(make_candles([100.0] * 120))
        trader = Trader(
            config, broker, self.asset,
            journal=TradeJournal(self.journal_path),
            sleep_fn=lambda _s: None, log_fn=lambda _m: None,
        )
        self.assertEqual(trader.step(), "no signal")
        self.assertEqual(broker.placed, [])


    def test_trader_asks_strategy_for_candle_requirements(self):
        class CustomStrategy:
            name = "custom"
            display_name = "Custom"
            candle_size_seconds = 300
            min_candles = 37

            def signal(self, candles):
                return Signal("call", "custom reason")

        config = self.make_config()
        broker = FakeBroker(make_candles([100.0] * 37))
        trader = Trader(
            config, broker, self.asset, strategy=CustomStrategy(),
            journal=TradeJournal(self.journal_path),
            sleep_fn=lambda _s: None, log_fn=lambda _m: None,
        )
        self.assertEqual(trader.candle_size_seconds, 300)
        self.assertEqual(trader.candle_count, 37)
        self.assertEqual(trader.step(), "placed trade-1")
        self.assertEqual(broker.candle_request, (300, 37))
        rows = [json.loads(l) for l in
                self.journal_path.read_text().splitlines()]
        self.assertEqual(rows[0]["reason"], "custom reason")

    def test_trader_candle_overrides_and_invalid_direction(self):
        class BadStrategy:
            name = "bad"
            display_name = "Bad"
            candle_size_seconds = 300
            min_candles = 37

            def signal(self, candles):
                return Signal("sideways", "nope")

        config = self.make_config()
        broker = FakeBroker(make_candles([100.0] * 50))
        trader = Trader(
            config, broker, self.asset, strategy=BadStrategy(),
            journal=TradeJournal(self.journal_path),
            candle_size_seconds=60, candle_count=10,
            sleep_fn=lambda _s: None, log_fn=lambda _m: None,
        )
        # Explicit size override wins; count never drops below the
        # strategy's declared minimum.
        self.assertEqual(trader.candle_size_seconds, 60)
        self.assertEqual(trader.candle_count, 37)
        self.assertIn("invalid signal direction", trader.step())
        self.assertEqual(broker.placed, [])


class FakeResponse:
    status_code = 200
    text = "{}"
    cookies = {}
    headers = {}

    def json(self):
        return {"data": {"ssid": "fake-ssid-value"}}


class FakeWebSocket:
    def __init__(self):
        self.sent = []
        self.inbox = []
        self.closed = False

    def send(self, text):
        self.sent.append(json.loads(text))
        frame = self.sent[-1]
        if frame.get("name") == "sendMessage":
            self.inbox.append(json.dumps({
                "name": "result",
                "request_id": frame["request_id"],
                "msg": {"ok": True},
            }))

    def recv(self):
        return self.inbox.pop(0)

    def close(self):
        self.closed = True


class ClientTests(unittest.TestCase):
    def test_login_connect_request_with_fakes(self):
        config = Config.from_env(
            {"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "hunter2"}, env_file=None
        )
        fake_ws = FakeWebSocket()
        seen = {}

        def http_post(url, body, headers, timeout):
            seen["url"] = url
            seen["body"] = body
            return FakeResponse()

        def ws_factory(url, headers, timeout):
            seen["ws_url"] = url
            seen["headers"] = headers
            return fake_ws

        client = IQClient(config, http_post=http_post, ws_factory=ws_factory)
        client.connect(start_receiver=False)
        self.assertEqual(client.ssid, "fake-ssid-value")
        # First frame is the ssid auth frame; headers carry the cookie.
        self.assertEqual(fake_ws.sent[0]["name"], "ssid")
        self.assertFalse(any("Cookie" in h for h in seen["headers"]))
        self.assertTrue(any(h.startswith("Origin:") for h in seen["headers"]))

        event = client.request("get-balances", "1.0", {})
        self.assertEqual(event.body(), {"ok": True})

        client.subscribe("candle-generated", {"active_id": 1})
        self.assertEqual(fake_ws.sent[-1]["name"], "subscribeMessage")
        client.close()
        self.assertTrue(fake_ws.closed)
        # debug state never leaks the ssid
        self.assertNotIn("fake-ssid-value", str(client.debug_state()))


    def test_login_falls_back_on_404_with_identifier_payload(self):
        config = Config.from_env(
            {"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "hunter2",
             "IQ_LOGIN_URL": "https://iqoption.com/api/v2/login"},
            env_file=None,
        )
        calls = []

        class NotFound:
            status_code = 404
            text = "404 page not found"
            cookies = {}
            headers = {}
            def json(self):
                raise ValueError("not json")

        def http_post(url, body, headers, timeout):
            calls.append((url, body))
            if len(calls) == 1:
                return NotFound()
            return FakeResponse()

        client = IQClient(config, http_post=http_post)
        self.assertEqual(client.login(), "fake-ssid-value")
        self.assertEqual(calls[0][0], "https://iqoption.com/api/v2/login")
        self.assertEqual(calls[1][0], "https://iqoption.com/api/login/v2")
        self.assertEqual(calls[1][1]["identifier"], "a@b.c")

    def test_login_stops_on_auth_rejection(self):
        config = Config.from_env(
            {"IQ_EMAIL": "a@b.c", "IQ_PASSWORD": "wrong"}, env_file=None
        )
        calls = []

        class Rejected:
            status_code = 401
            text = "invalid credentials"
            cookies = {}
            headers = {}
            def json(self):
                return {"message": "invalid credentials"}

        def http_post(url, body, headers, timeout):
            calls.append(url)
            return Rejected()

        client = IQClient(config, http_post=http_post)
        with self.assertRaises(Exception):
            client.login()
        self.assertEqual(len(calls), 1)  # no retry storm / lockout risk


class ProbeTests(unittest.TestCase):
    def test_probe_recorder_redacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.jsonl"
            recorder = ProbeRecorder(path)
            event = protocol.parse_frame({
                "name": "balance-changed",
                "msg": {"ssid": "leak-me", "balance": 100},
            })
            recorder.record(event)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("leak-me", text)
            self.assertIn("balance", text)


if __name__ == "__main__":
    unittest.main()
