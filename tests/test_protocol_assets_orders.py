import json
import tempfile
import unittest
from pathlib import Path

from main import orders, protocol
from main.assets import AssetCatalog, normalize_symbol, parse_catalog
from main.orders import (
    MarginNotVerified,
    OrderTracker,
    TradeRequest,
    build_digital_payload,
    build_margin_payload,
    build_open_option_payload,
    expiry_for_duration,
    extract_digital_instrument,
)


class ProtocolTests(unittest.TestCase):
    def test_ssid_frame(self):
        self.assertEqual(
            protocol.ssid_frame("secret-ssid"),
            {"name": "ssid", "msg": "secret-ssid"},
        )
        with self.assertRaises(protocol.ProtocolError):
            protocol.ssid_frame("")

    def test_send_message_envelope_and_correlation(self):
        frame = protocol.send_message_frame(
            "binary-options.open-option", "1.0", {"amount": 1}, request_id="42"
        )
        self.assertEqual(frame["name"], "sendMessage")
        self.assertEqual(frame["request_id"], "42")
        self.assertEqual(frame["msg"]["name"], "binary-options.open-option")
        event = protocol.parse_frame(json.dumps(
            {"name": "option-opened", "request_id": "42", "msg": {"id": 7}}
        ))
        self.assertEqual(event.request_id, "42")
        self.assertTrue(event.is_broadcast)
        self.assertEqual(event.body(), {"id": 7})

    def test_subscribe_unsubscribe_frames(self):
        sub = protocol.subscribe_frame(
            "candle-generated", {"active_id": 1}, request_id="1"
        )
        self.assertEqual(sub["name"], "subscribeMessage")
        self.assertEqual(sub["msg"]["params"]["routingFilters"], {"active_id": 1})
        unsub = protocol.unsubscribe_frame("candle-generated", request_id="2")
        self.assertEqual(unsub["name"], "unsubscribeMessage")

    def test_time_sync_parsing_ms_and_seconds(self):
        ms = protocol.parse_frame({"name": "timeSync", "msg": 1_700_000_000_000})
        self.assertEqual(protocol.extract_server_time(ms), 1_700_000_000.0)
        sec = protocol.parse_frame({"name": "timeSync", "msg": {"time": 1_700_000_000}})
        self.assertEqual(protocol.extract_server_time(sec), 1_700_000_000.0)

    def test_bad_frame_rejected(self):
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_frame("not json")


CATALOG_PAYLOAD = {
    "binary": {
        "actives": {
            "1": {
                "id": 1, "name": "EURUSD", "enabled": True,
                "profit": {"commission": 20},
            },
            "2": {
                "id": 2, "name": "GBPUSD", "enabled": False,
                "profit": {"commission": 15},
            },
        }
    },
    "blitz": {
        "actives": [
            {"id": 1, "name": "EURUSD", "enabled": True,
             "profit": {"commission": 20}},
            {"id": 76, "name": "EURUSD-OTC", "enabled": True,
             "profit": {"commission": 10}},
        ]
    },
}


class AssetTests(unittest.TestCase):
    def test_normalize_symbol(self):
        self.assertEqual(normalize_symbol("eur/usd"), "EURUSD")
        self.assertEqual(normalize_symbol(" EURUSD-OTC "), "EURUSD-OTC")
        self.assertEqual(normalize_symbol("eurusdotc"), "EURUSD-OTC")

    def test_parse_catalog_merges_and_payout(self):
        catalog = AssetCatalog(parse_catalog(CATALOG_PAYLOAD))
        eurusd = catalog.require("EUR/USD")
        self.assertEqual(eurusd.active_id, 1)
        self.assertEqual(eurusd.payout_percent, 80.0)
        self.assertTrue(eurusd.is_open)
        self.assertEqual(set(eurusd.option_types), {"binary", "blitz"})
        self.assertFalse(catalog.require("GBPUSD").is_open)

    def test_otc_not_silently_substituted(self):
        catalog = AssetCatalog(parse_catalog(CATALOG_PAYLOAD))
        self.assertIsNotNone(catalog.lookup("EURUSD-OTC"))
        self.assertIsNone(catalog.lookup("USDJPY"))
        with self.assertRaises(KeyError):
            catalog.require("USDJPY")

    def test_catalog_cache_round_trip(self):
        catalog = AssetCatalog(parse_catalog(CATALOG_PAYLOAD))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "assets.json"
            catalog.save(path)
            loaded = AssetCatalog.load(path)
            self.assertEqual(loaded.require("EURUSD").active_id, 1)


class OrderTests(unittest.TestCase):
    def test_expiry_ladder_alignment(self):
        base = 12 * 3600
        # Blitz expiry is on the minute grid; purchasing stops
        # with 30s remaining (website-inspected, live rejection).
        self.assertEqual(expiry_for_duration(base + 20, 1, "blitz"),
                         base + 60)
        self.assertEqual(expiry_for_duration(base + 40, 1, "blitz"),
                         base + 120)
        self.assertEqual(expiry_for_duration(base + 57, 1, "blitz"),
                         base + 120)
        # Binary: ladder, purchasing stops with 30s remaining.
        self.assertEqual(expiry_for_duration(base + 20, 1, "binary"),
                         base + 60)
        self.assertEqual(expiry_for_duration(base + 40, 1, "binary"),
                         base + 120)

    def test_blitz_and_binary_payloads(self):
        for trade_type, type_id in (("blitz", 3), ("binary", 3)):  # 1-min wire id=3
            request = TradeRequest(
                trade_type=trade_type, asset_symbol="EURUSD", active_id=1,
                direction="CALL", amount=1.0, duration_minutes=1,
                user_balance_id=99, payout_percent=80,
            )
            name, version, body = build_open_option_payload(request, now_ts=3600 + 10)
            self.assertEqual(name, "binary-options.open-option")
            self.assertEqual(body["option_type_id"], type_id)
            self.assertEqual(body["direction"], "call")
            self.assertEqual(body["active_id"], 1)
            self.assertEqual(body["price"], 1.0)
            self.assertEqual(body["user_balance_id"], 99)
            self.assertEqual(body["expired"], 3600 + 60)

    def test_open_option_requires_ids(self):
        request = TradeRequest(
            trade_type="blitz", asset_symbol="EURUSD", active_id=None,
            direction="call", amount=1.0, user_balance_id=99,
        )
        with self.assertRaises(orders.OrderError):
            build_open_option_payload(request)

    def test_digital_payload_amount_is_string(self):
        request = TradeRequest(
            trade_type="digital", asset_symbol="EURUSD", active_id=1,
            direction="put", amount=2.0, user_balance_id=99,
            instrument_id="doEURUSD...",
        )
        name, version, body = build_digital_payload(request)
        self.assertEqual(name, "digital-options.place-digital-option")
        self.assertEqual(body["amount"], "2.0")
        self.assertEqual(body["instrument_id"], "doEURUSD...")

    def test_digital_requires_instrument_id(self):
        request = TradeRequest(
            trade_type="digital", asset_symbol="EURUSD", active_id=1,
            direction="call", amount=1.0, user_balance_id=99,
        )
        with self.assertRaises(orders.OrderError):
            build_digital_payload(request)

    def test_extract_digital_instrument(self):
        body = {"prices": [{"strike": 1.1, "call": {"symbol": "CALL-ID"},
                            "put": {"symbol": "PUT-ID"}}]}
        self.assertEqual(extract_digital_instrument(body, "call"), "CALL-ID")
        self.assertEqual(extract_digital_instrument(body, "put"), "PUT-ID")
        self.assertIsNone(extract_digital_instrument({}, "call"))

    def test_margin_disabled_by_default(self):
        request = TradeRequest(
            trade_type="margin", asset_symbol="EURUSD", active_id=1,
            direction="call", amount=10.0, user_balance_id=99,
        )
        with self.assertRaises(MarginNotVerified):
            build_margin_payload(request)
        _name, _version, body = build_margin_payload(
            request, leverage=10, enabled=True
        )
        self.assertEqual(body["direction"], "buy")

    def test_direction_validation(self):
        with self.assertRaises(orders.OrderError):
            TradeRequest(
                trade_type="blitz", asset_symbol="EURUSD", active_id=1,
                direction="up", amount=1.0,
            )

    def test_tracker_collects_result(self):
        tracker = OrderTracker()
        request = TradeRequest(
            trade_type="blitz", asset_symbol="EURUSD", active_id=1,
            direction="call", amount=1.0, user_balance_id=99,
        )
        tracker.register("7", request, placed_at=100.0)
        self.assertEqual(tracker.open_count, 1)
        # Heartbeat position-changed without profit keeps it open.
        heartbeat = protocol.parse_frame(
            {"name": "portfolio.position-changed", "msg": {"id": 7, "status": "open"}}
        )
        self.assertIsNone(tracker.handle_event(heartbeat))
        self.assertEqual(tracker.open_count, 1)
        closed = protocol.parse_frame(
            {"name": "option-closed", "msg": {"id": 7, "profit": 0.8}}
        )
        finished = tracker.handle_event(closed)
        self.assertIsNotNone(finished)
        self.assertEqual(finished.status, "won")
        self.assertEqual(finished.profit, 0.8)
        self.assertEqual(tracker.open_count, 0)
        self.assertEqual(len(tracker.drain_finished()), 1)


if __name__ == "__main__":
    unittest.main()
