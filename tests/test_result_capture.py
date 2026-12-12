"""Result capture: position-changed events + balance-delta fallback."""
import time
import unittest

from main import protocol
from main.orders import OrderTracker, TradeRequest


def make_request():
    return TradeRequest(trade_type="binary", asset_symbol="EURUSD-OTC",
                        active_id=76, direction="call", amount=1.0,
                        duration_minutes=1, payout_percent=84.0)


class ResultCaptureTests(unittest.TestCase):
    def test_position_changed_win(self):
        tracker = OrderTracker()
        tracker.register("111", make_request(), placed_at=time.time())
        event = protocol.Event(name="position-changed",
                               msg={"id": 111, "status": "closed",
                                    "pnl_realized": 0.84})
        finished = tracker.handle_event(event)
        self.assertIsNotNone(finished)
        self.assertEqual(finished.status, "won")
        self.assertAlmostEqual(finished.profit, 0.84)
        self.assertEqual(tracker.open_count, 0)

    def test_order_changed_loss(self):
        tracker = OrderTracker()
        tracker.register("222", make_request(), placed_at=time.time())
        event = protocol.Event(name="order-changed",
                               msg={"id": 222, "status": "lost"})
        finished = tracker.handle_event(event)
        self.assertEqual(finished.status, "lost")
        self.assertAlmostEqual(finished.profit, -1.0)

    def test_open_position_event_keeps_trade(self):
        tracker = OrderTracker()
        tracker.register("333", make_request(), placed_at=time.time())
        event = protocol.Event(name="position-changed",
                               msg={"id": 333, "status": "open"})
        self.assertIsNone(tracker.handle_event(event))
        self.assertEqual(tracker.open_count, 1)

    def test_stale_balance_delta_fallback(self):
        tracker = OrderTracker()
        trade = tracker.register("444", make_request(),
                                 placed_at=time.time() - 600)
        trade.raw["balance_before"] = 9990.58
        done = tracker.expire_stale(time.time(), 9991.42)
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0].status, "won")
        self.assertAlmostEqual(done[0].profit, 0.84)
        self.assertEqual(tracker.open_count, 0)


if __name__ == "__main__":
    unittest.main()
