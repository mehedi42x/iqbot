"""Result capture: position-changed events."""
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



if __name__ == "__main__":
    unittest.main()


class FinalityTests(unittest.TestCase):
    def _tracker(self):
        from main.orders import OrderTracker, TradeRequest
        t = OrderTracker()
        req = TradeRequest(trade_type="binary", asset_symbol="EURJPY-OTC",
                           active_id=79, direction="put", amount=1.0,
                           duration_minutes=1, payout_percent=86)
        t.register("123", req, 0)
        return t

    def test_open_snapshot_zero_stays_open(self):
        from main import protocol
        t = self._tracker()
        self.assertIsNone(t.handle_event(protocol.Event(
            name="position-changed",
            msg={"id": 123, "status": "open", "pnl_realized": 0})))
        self.assertEqual(t.open_count, 1)

    def test_open_snapshot_nonzero_stays_open_live(self):
        from main import protocol
        t = self._tracker()
        self.assertIsNone(t.handle_event(protocol.Event(
            name="position-changed",
            msg={"id": 123, "status": "open", "pnl_realized": 0.5})))
        self.assertEqual(t.open_count, 1)
        self.assertEqual(t.open_trades["123"].live["pnl"], 0.5)

    def test_closed_zero_is_draw(self):
        from main import protocol
        t = self._tracker()
        trade = t.handle_event(protocol.Event(
            name="position-changed",
            msg={"id": 123, "status": "closed", "pnl_realized": 0}))
        self.assertEqual(trade.status, "draw")

    def test_closed_positive_is_won(self):
        from main import protocol
        t = self._tracker()
        trade = t.handle_event(protocol.Event(
            name="position-changed",
            msg={"id": 123, "status": "closed", "pnl_realized": 0.86}))
        self.assertEqual(trade.status, "won")


class LiveOptionChangedTests(unittest.TestCase):
    """Real server format from Mehedi's auto log (2026-12-12):
    option-changed, result win/loose, profit_amount = total returned."""

    def _tracker(self, payout=86):
        t = OrderTracker()
        req = TradeRequest(trade_type="binary", asset_symbol="EURJPY-OTC",
                           active_id=79, direction="put", amount=1.0,
                           duration_minutes=1, payout_percent=payout)
        t.register("123", req, 0)
        return t

    def test_win_profit_amount_is_total_returned(self):
        trade = self._tracker().handle_event(protocol.Event(
            name="option-changed",
            msg={"id": 123, "result": "win", "profit_amount": 1.86}))
        self.assertEqual(trade.status, "won")
        self.assertAlmostEqual(trade.profit, 0.86)

    def test_loose_profit_amount_zero(self):
        trade = self._tracker().handle_event(protocol.Event(
            name="option-changed",
            msg={"id": 123, "result": "loose", "profit_amount": 0}))
        self.assertEqual(trade.status, "lost")
        self.assertAlmostEqual(trade.profit, -1.0)

    def test_loose_without_profit_amount_still_finishes(self):
        t = self._tracker()
        trade = t.handle_event(protocol.Event(
            name="option-changed", msg={"id": 123, "result": "loose"}))
        self.assertEqual(trade.status, "lost")
        self.assertAlmostEqual(trade.profit, -1.0)
        self.assertEqual(t.open_count, 0)

    def test_equal_without_profit_finishes_as_draw(self):
        trade = self._tracker().handle_event(protocol.Event(
            name="option-changed", msg={"id": 123, "result": "equal"}))
        self.assertEqual(trade.status, "draw")
        self.assertAlmostEqual(trade.profit, 0.0)

    def test_closed_profit_amount_total_returned_no_payout(self):
        trade = self._tracker(payout=None).handle_event(protocol.Event(
            name="option-changed",
            msg={"id": 123, "status": "closed", "profit_amount": 1.86}))
        self.assertEqual(trade.status, "won")
        self.assertAlmostEqual(trade.profit, 0.86)
