import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "research"))
import spy_backtest as sb  # noqa: E402


def bars(rows):
    t = datetime.datetime(2026, 1, 5, 9, 30)
    return [(t + datetime.timedelta(minutes=5 * i),) + r for i, r in enumerate(rows)]


class Engine(unittest.TestCase):
    O, C = [10.0, 11.0, 12.0, 9.0], [10.5, 11.5, 10.0, 9.9]

    def test_buy_and_hold_is_last_close_over_first_open(self):
        rets, trades, used = sb.run(self.O, self.C, [1] * 4, [1] * 4, 0, 4, 0.0)
        self.assertAlmostEqual(sb.stats(rets)["end"], 9.9 / 10.0)
        self.assertEqual((len(trades), used), (1, 1.0))

    def test_night_and_day_multiply_to_buy_and_hold(self):
        night, _, _ = sb.run(self.O, self.C, [1] * 4, [0] * 4, 0, 4, 0.0)
        day, _, _ = sb.run(self.O, self.C, [0] * 4, [1] * 4, 0, 4, 0.0)
        self.assertAlmostEqual(sb.stats(night)["end"] * sb.stats(day)["end"], 0.99)

    def test_cost_is_paid_on_every_side(self):
        rets, trades, _ = sb.run(self.O, self.O, [0] * 4, [1] * 4, 0, 4, 0.01)
        self.assertAlmostEqual(sb.stats(rets)["end"], 0.99 ** 8)
        self.assertEqual(len(trades), 4)

    def test_signal_trades_at_the_next_open(self):
        night, day = sb.held_from_signal([0, 1, 0, 0])
        self.assertEqual((night, day), ([0, 0, 0, 1], [0, 0, 1, 0]))
        rets, trades, _ = sb.run(self.O, self.C, night, day, 0, 4, 0.0)
        self.assertAlmostEqual(trades[0], 9.0 / 12.0 - 1)

    def test_rules_do_not_look_ahead(self):
        c = [100 + (i * 37 % 23) + i * 0.05 for i in range(400)]
        h, l = [x + 1 for x in c], [x - 1 for x in c]
        for rule, params in sb.RULES.values():
            for p in sb.grid(params):
                full = rule(c, h, l, c, **p)
                self.assertEqual(rule(c[:300], h[:300], l[:300], c[:300], **p), full[:300])


class OpeningRange(unittest.TestCase):
    RANGE = [(100, 102, 98, 101)] * 3
    BREAK = (101, 103.5, 101, 103)

    def test_enters_next_open_and_hits_target(self):
        t = sb.orb_trade(bars(self.RANGE + [self.BREAK, (103, 107, 102, 106), (106, 106, 105, 105)]), 15, 1)
        self.assertEqual(t, (103, 106, 100))

    def test_stop_wins_when_a_bar_touches_both(self):
        t = sb.orb_trade(bars(self.RANGE + [self.BREAK, (103, 107, 99, 106)]), 15, 1)
        self.assertEqual(t, (103, 100, 100))

    def test_gap_through_stop_fills_at_the_open(self):
        t = sb.orb_trade(bars(self.RANGE + [self.BREAK, (103, 104, 102, 103), (97, 98, 96, 97)]), 15, 2)
        self.assertEqual(t, (103, 97, 100))

    def test_no_breakout_no_trade(self):
        self.assertIsNone(sb.orb_trade(bars(self.RANGE * 3), 15, 1))


if __name__ == "__main__":
    unittest.main()
