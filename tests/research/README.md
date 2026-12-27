# Simple SPY rules against buy-and-hold

Run on 2026-12-27 with Yahoo Finance data. Research only: no orders, no broker.

```bash
python3 tests/research/spy_backtest.py fetch --data /tmp/spy
python3 tests/research/spy_backtest.py daily /tmp/spy/SPY-1d.json --grid
python3 tests/research/spy_backtest.py orb /tmp/spy/SPY-60m.json --range-minutes 60
```

**Result: no rule earned more than buying SPY and holding it on the unseen years.**

Parameters were picked on 1994 to 2012 by Sharpe ratio, then scored on
2013-01-02 to 2026-12-24. Costs are 2 basis points per side. Prices are
adjusted for dividends and idle cash earns nothing.

| rule | % a year | worst fall % | Sharpe | trades |
| --- | --- | --- | --- | --- |
| buy and hold | 14.3 | -33.7 | 0.88 | 1 |
| 50/200-day average cross | 9.6 | -33.7 | 0.70 | 7 |
| above the 250-day average | 8.6 | -25.5 | 0.72 | 38 |
| 100-day high breakout | 2.7 | -15.6 | 0.39 | 37 |
| buy the dip (RSI 2) | 2.1 | -34.9 | 0.26 | 110 |
| hold overnight only | -0.9 | -38.1 | -0.03 | 3,516 |
| buy the open, sell the close | -5.7 | -61.0 | -0.39 | 3,517 |

Opening-range breakout, $500 account, $5 at risk per trade, not tuned. The
three figures are for a 1R target, a 2R target and holding to the close.

| range | period | trades | total at 2 bp | total at 0.5 bp |
| --- | --- | --- | --- | --- |
| 60 min | 2024-01-30 to 2026-12-23 | 361 | -$56, -$54, -$55 | -$2, $0, -$2 |
| 15 min | 2026-10-01 to 2026-12-23 | 40 | -$15, -$4, -$10 | -$9, +$2, -$4 |

What to keep in mind:

- Costs decide the day trades. At 0.5 bp per side they roughly break even or
  still trail buy-and-hold. At 2 bp they lose.
- Some parameter choices the tuning years did not pick had a Sharpe ratio
  slightly above buy-and-hold later (100-day trend and 20/10-day breakout,
  both 0.93). They still earned less. Choosing them now would be hindsight.
- 2013 to 2026 was mostly a rising market, which favours holding.
- 40 trades on the 15-minute range are too few to prove anything. The hourly
  test uses hourly bars, so it cannot see the order of moves inside a bar and
  assumes the stop came first.
- Taxes are not included. They would hurt the frequent rules more.
