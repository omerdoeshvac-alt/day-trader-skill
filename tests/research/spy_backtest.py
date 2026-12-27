#!/usr/bin/env python3
"""Backtest a few simple long-only rules on SPY against buy-and-hold.

Standard library only (Python 3.9+). Research only: it places no orders and
talks to no broker.

    python3 spy_backtest.py fetch --data DIR            # save SPY charts from Yahoo
    python3 spy_backtest.py daily DIR/SPY-1d.json       # rules on daily bars
    python3 spy_backtest.py orb DIR/SPY-5m.json         # opening-range breakout
    python3 spy_backtest.py orb DIR/SPY-60m.json --range-minutes 60

How the daily test stays honest:
  * A rule reads prices up to a day's close and trades at the NEXT open.
    The two calendar-free exceptions need no signal at all: "overnight" (buy
    the close, sell the open) and "daytime" (buy the open, sell the close).
  * Parameters are picked on the years before --split only, by Sharpe ratio.
    The years from --split on are then scored once with that choice.
  * Every buy and every sell pays --cost basis points of slippage and fees.
  * Prices are adjusted for dividends. Idle cash earns nothing, which is a
    little harsh on rules that are often out of the market.

How the opening-range test works: the range is the first --range-minutes. The
first bar that closes above it buys at the next bar's open. The stop is the
middle of the range, checked before the target in every bar, and a gap through
the stop fills at the bar's open. Whatever is left is sold at the last bar's
close. Nothing is tuned here.
"""

import argparse
import csv
import datetime
import itertools
import json
import math
import os
import statistics
import sys
import time
import urllib.request
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
YEAR = 252
WARMUP = 252
CHARTS = {"1d": "period1=728200000&period2=%d&interval=1d", "5m": "range=60d&interval=5m",
          "60m": "range=730d&interval=60m"}


# ------------------------------------------------------------------ data

def fetch(folder):
    os.makedirs(folder, exist_ok=True)
    for name, query in CHARTS.items():
        if "%d" in query:
            query = query % int(time.time())
        url = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?" + query
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
        path = os.path.join(folder, "SPY-%s.json" % name)
        with open(path, "wb") as fh:
            fh.write(body)
        print("%s  %d bytes" % (path, len(body)))
        time.sleep(1)


def read_yahoo(path):
    """Yahoo chart JSON -> rows of (New York datetime, o, h, l, c), dividend-adjusted if it can be."""
    with open(path, encoding="utf-8") as fh:
        res = json.load(fh)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        bar = [q[k][i] for k in ("open", "high", "low", "close")]
        if None in bar or (adj and adj[i] is None):
            continue
        f = adj[i] / bar[3] if adj else 1.0
        rows.append((datetime.datetime.fromtimestamp(ts, NY),) + tuple(x * f for x in bar))
    return rows


def read_csv(path):
    """CSV with Date, Open, High, Low, Close and optionally Adj Close."""
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            bar = [float(r[k]) for k in ("Open", "High", "Low", "Close")]
            f = float(r.get("Adj Close") or bar[3]) / bar[3]
            rows.append((datetime.datetime.fromisoformat(r["Date"]),) + tuple(x * f for x in bar))
    return rows


# ------------------------------------------------------------------ rules: signal at each close

def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def rsi(x, n):
    """Wilder's RSI."""
    out, up, dn = [None] * len(x), 0.0, 0.0
    for i in range(1, len(x)):
        d = x[i] - x[i - 1]
        u, v = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            up += u / n
            dn += v / n
        else:
            up = (up * (n - 1) + u) / n
            dn = (dn * (n - 1) + v) / n
        if i >= n:
            out[i] = 100.0 * up / (up + dn) if up + dn else 50.0
    return out


def trend(o, h, l, c, n):
    m = sma(c, n)
    return [int(a is not None and x > a) for x, a in zip(c, m)]


def cross(o, h, l, c, fast, slow):
    f, s = sma(c, fast), sma(c, slow)
    return [int(b is not None and a > b) for a, b in zip(f, s)]


def dip(o, h, l, c, level, exit_n):
    """Buy a short-term dip inside an uptrend, sell the bounce."""
    r, m, e = rsi(c, 2), sma(c, 200), sma(c, exit_n)
    out, held = [], 0
    for i, x in enumerate(c):
        if m[i] is not None:
            if held and x > e[i]:
                held = 0
            elif not held and x > m[i] and r[i] < level:
                held = 1
        out.append(held)
    return out


def breakout(o, h, l, c, high_n, low_n):
    out, held = [], 0
    for i, x in enumerate(c):
        if i >= high_n:
            if held and x < min(l[i - low_n:i]):
                held = 0
            elif not held and x > max(h[i - high_n:i]):
                held = 1
        out.append(held)
    return out


RULES = {
    "trend": (trend, {"n": (100, 150, 200, 250)}),
    "cross": (cross, {"fast": (20, 50), "slow": (100, 200)}),
    "dip": (dip, {"level": (5, 10, 20), "exit_n": (5, 10)}),
    "breakout": (breakout, {"high_n": (20, 50, 100), "low_n": (10, 20)}),
}


# ------------------------------------------------------------------ engine

def held_from_signal(sig):
    """Signal at close i-1 -> held over night i (prev close to open) and day i (open to close)."""
    day = [0] + sig[:-1]
    return [0] + day[:-1], day


def run(o, c, night, day, lo, hi, cost):
    """Daily returns for days lo..hi-1, starting and ending flat. cost is a fraction per side.
    Returns (returns, trade returns, share of days held)."""
    rets, trades, equity = [], [], 1.0
    held, entry = 0, None
    keep = 1.0 - cost
    for i in range(lo, hi):
        start = equity
        # The overnight leg into the first day belongs to the period before it.
        want = night[i] if i > lo else 0
        if want != held:                         # traded at yesterday's close
            raise ValueError("unbooked close trade on day %d" % i)
        if held:
            equity *= o[i] / c[i - 1]
        if day[i] != held:                       # trade at the open
            equity *= keep
            if day[i]:
                entry = equity / keep
            else:
                trades.append(equity / entry - 1)
            held = day[i]
        if held:
            equity *= c[i] / o[i]
        after = night[i + 1] if i + 1 < hi else 0
        if after != held:                        # trade at the close
            equity *= keep
            if after:
                entry = equity / keep
            else:
                trades.append(equity / entry - 1)
            held = after
        rets.append(equity / start - 1)
    used = sum(1 for i in range(lo, hi) if day[i] or (i > lo and night[i])) / (hi - lo)
    return rets, trades, used


def stats(rets):
    eq = peak = 1.0
    worst = 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        worst = min(worst, eq / peak - 1)
    sd = statistics.pstdev(rets)
    return {"cagr": eq ** (YEAR / len(rets)) - 1, "dd": worst, "end": eq,
            "sharpe": statistics.fmean(rets) / sd * math.sqrt(YEAR) if sd else 0.0}


def tvalue(a, b):
    """t value of the mean daily difference; beyond about 2 is unlikely to be luck."""
    d = [x - y for x, y in zip(a, b)]
    sd = statistics.stdev(d)
    return statistics.fmean(d) / sd * math.sqrt(len(d)) if sd else 0.0


def grid(params):
    return [dict(zip(params, v)) for v in itertools.product(*params.values())]


def daily(rows, split, cost, show_grid=False):
    dates = [r[0].date() for r in rows]
    o, h, l, c = (list(x) for x in list(zip(*rows))[1:])
    n = len(rows)
    cut = next(i for i, d in enumerate(dates) if d >= split)
    if cut <= WARMUP:
        raise SystemExit("not enough data before %s" % split)
    ones, zeros = [1] * n, [0] * n
    books = [("buy & hold", "", ones, ones), ("overnight", "", ones, zeros), ("daytime", "", zeros, ones)]
    for name, (rule, params) in RULES.items():
        scored = []
        for p in grid(params):
            night, day = held_from_signal(rule(o, h, l, c, **p))
            scored.append((stats(run(o, c, night, day, WARMUP, cut, cost)[0])["sharpe"], p, night, day))
            if show_grid:
                late = stats(run(o, c, night, day, cut, n, cost)[0])
                print("  grid %-9s %-28s tuning sharpe %.2f   unseen sharpe %.2f, %.1f %%/yr" % (
                    name, p, scored[-1][0], late["sharpe"], 100 * late["cagr"]))
        best = max(scored, key=lambda s: s[0])
        books.append((name, " ".join("%s=%s" % kv for kv in best[1].items()), best[2], best[3]))
    for title, lo, hi in (("Tuning years", WARMUP, cut), ("Unseen years", cut, n)):
        print("\n%s: %s to %s, %.1f bp per side" % (title, dates[lo], dates[hi - 1], cost * 1e4))
        print("%-11s %-20s %7s %7s %7s %7s %7s %6s %7s" % (
            "rule", "chosen", "%/yr", "worst%", "sharpe", "inmkt%", "trades", "win%", "t vs bh"))
        base = None
        for name, chosen, night, day in books:
            rets, trades, used = run(o, c, night, day, lo, hi, cost)
            base = base or rets
            s = stats(rets)
            print("%-11s %-20s %7.1f %7.1f %7.2f %7.0f %7d %6.0f %7.2f" % (
                name, chosen, 100 * s["cagr"], 100 * s["dd"], s["sharpe"], 100 * used, len(trades),
                100 * sum(t > 0 for t in trades) / max(1, len(trades)), tvalue(rets, base)))


# ------------------------------------------------------------------ opening-range breakout

def sessions(rows):
    """Full regular sessions only: the same number of bars as the usual day."""
    days = {}
    for r in rows:
        if datetime.time(9, 30) <= r[0].time() < datetime.time(16, 0):
            days.setdefault(r[0].date(), []).append(r)
    usual = statistics.mode(len(b) for b in days.values())
    return {d: b for d, b in sorted(days.items()) if len(b) == usual}


def orb_trade(bars, range_minutes, target_r):
    """(entry, exit, stop) for one session, or None if the breakout never came."""
    start = bars[0][0]
    k = sum(1 for b in bars if (b[0] - start).total_seconds() < range_minutes * 60)
    high, low = max(b[2] for b in bars[:k]), min(b[3] for b in bars[:k])
    stop = (high + low) / 2
    for i in range(k, len(bars) - 1):
        if bars[i][4] <= high:
            continue
        entry = bars[i + 1][1]
        if entry <= stop:
            return None
        target = entry + target_r * (entry - stop) if target_r else math.inf
        for b in bars[i + 1:]:
            if b[3] <= stop:
                return entry, min(stop, b[1]), stop
            if b[2] >= target:
                return entry, target, stop
        return entry, bars[-1][4], stop
    return None


def orb(rows, range_minutes, cost, account, risk):
    days = sessions(rows)
    ds = list(days)
    print("Opening range %d minutes, %d full sessions, %s to %s, %.1f bp per side, $%g account, $%g risk" % (
        range_minutes, len(ds), ds[0], ds[-1], cost * 1e4, account, risk))
    first, last = days[ds[0]][0][1], days[ds[-1]][-1][4]
    print("Buy & hold, same days: %+.2f %% = $%+.2f (price only)" % (
        100 * (last / first - 1), account * (last / first - 1)))
    for target_r in (1, 2, None):
        pnl, rs = [], []
        for d in ds:
            t = orb_trade(days[d], range_minutes, target_r)
            if t is None:
                continue
            entry, out, stop = t
            each = out - entry - cost * (out + entry)
            shares = min(risk / (entry - stop + cost * (entry + stop)), account / entry)
            pnl.append(shares * each)
            rs.append(each / (entry - stop))
        if not pnl:
            print("  no trades")
            continue
        se = statistics.stdev(rs) / math.sqrt(len(rs)) if len(rs) > 1 else 0.0
        print("  target %-5s trades %4d  win %3.0f %%  avg %+.3f R (t %+.2f)  total $%+.2f  worst trade $%.2f" % (
            "%dR" % target_r if target_r else "close", len(pnl), 100 * sum(p > 0 for p in pnl) / len(pnl),
            statistics.fmean(rs), statistics.fmean(rs) / se if se else 0.0, sum(pnl), min(pnl)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Simple SPY rules against buy-and-hold. Research only.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--data", required=True)
    for name in ("daily", "orb"):
        p = sub.add_parser(name)
        p.add_argument("file", help="Yahoo chart .json, or .csv")
        p.add_argument("--cost", type=float, default=2.0, help="basis points per side (default 2)")
        if name == "daily":
            p.add_argument("--split", type=datetime.date.fromisoformat, default=datetime.date(2013, 1, 1))
            p.add_argument("--grid", action="store_true", help="show every parameter choice")
        else:
            p.add_argument("--range-minutes", type=int, default=15)
            p.add_argument("--account", type=float, default=500.0)
            p.add_argument("--risk", type=float, default=5.0)
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        return fetch(a.data)
    rows = (read_csv if a.file.endswith(".csv") else read_yahoo)(a.file)
    if a.cmd == "daily":
        daily(rows, a.split, a.cost / 1e4, a.grid)
    else:
        orb(rows, a.range_minutes, a.cost / 1e4, a.account, a.risk)


if __name__ == "__main__":
    sys.exit(main())
