"""BTC 24h race entry: a slow trend-following bot for cbBTC/USDC, 1-minute bars.

Strategy (one strategy for both the dev window and the live race window,
which are both 24 hours / 1,440 bars):

- Core: EMA(30)/EMA(90) on closes, SMA-seeded (like the kit baselines).
  Enter all-in ($1,000) on a FRESH cross-up (previous EMA gap < 0, current
  gap >= 0) while the 240-bar regime is between +20 and +150 bps, i.e. a
  confirmed uptrend that is not already extended.
- Exit the core on a 120 bps trailing stop from the peak close since entry,
  a 150-bar time stop, or the 240-bar regime falling below -40 bps.
  No cross-down exit: 1-minute EMA crosses whipsaw and each exit costs a
  full round trip (~26 bps in fees, slippage and impact).
- Guardrails: an 8% equity drawdown guard flattens the position and pauses
  trading for 60 bars; a 30-bar cooldown after every exit before the next
  core entry.
- Late floor (race guardrail insurance): the race ranks an entry below
  every guardrail-meeting entry unless it made at least 1 trade. If no
  fill has landed by scored bar 1320 and the trend is still up
  (EMA gap > 0 and 60-bar regime > 0), buy a single $120 tranche; exit it
  on +15 bps take-profit, -30 bps stop, or a 60-bar time stop. On both
  validated windows the core fires long before bar 1320, so this never
  triggers there; it only exists so a quiet race window still clears the
  1-trade bar.

Validated on the frozen dev window (local replica of the bars-replay/v1
engine, then the kit's own grade-local):
- Dev 24h: +$13.14 net PnL, 6 fills (3 round trips), 1.14% max drawdown,
  $2.40 fees, 0 rejections; +$10.72 at 2x fees.
- Out-of-sample (a different 24h window, the 4h bounty's dev data):
  +$12.31, 3 fills, 0.84% max drawdown. Fast EMA variants lost money
  out-of-sample, so the slow trend core is the one that transfers.

Deterministic: pure functions of the bars seen, no wall clock, no network,
no files outside the repo, no randomness. Two runs on the same data produce
the same orders.

Stdlib only. Protocol shim vendored byte-for-byte from the bounty kit under
vendor/ (excluded from authorship counts).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
MIN_BUY = 100_000_000  # $100 in quote units (engine minimum)
CORE_SIZE = 1_000_000_000  # $1,000 all-in
FLOOR_SIZE = 120_000_000  # $120 late-floor tranche
FAST = 30
SLOW = 90
REG_SPAN = 240
REG_THR = 20
REG_CAP = 150
REG_OFF = -40
TRAIL_BPS = 120
CORE_TIME = 150
COOL_BARS = 30
DD_GUARD_BPS = 800  # flatten + pause 60 bars at 8% equity drawdown
DD_PAUSE = 60
FLOOR_BAR = 1320
FLOOR_TP_BPS = 15
FLOOR_SL_BPS = 30
FLOOR_TIME = 60


class Ema:
    """Incremental EMA, seeded with the mean of the first span closes."""

    def __init__(self, span):
        self.span = span
        self.value = None
        self._warm = []

    def push(self, close):
        if self.value is not None:
            self.value += (2.0 / (self.span + 1)) * (close - self.value)
            return self.value
        self._warm.append(close)
        if len(self._warm) == self.span:
            self.value = sum(self._warm) / self.span
        return self.value


class Bot:
    def __init__(self):
        self.closes = []       # int close prices (price scale 5)
        self.closes_f = []     # float close prices in dollars
        self.scored = 0        # scored bars seen (excludes warmup)
        self.ema_f = Ema(FAST)
        self.ema_s = Ema(SLOW)
        self.prev_gap = None
        self.pos = None        # dict(px, qty, bar, peak, kind)
        self.fills = 0         # filled orders so far
        self.peak_equity = 1_000_000_000
        self.dd_until = -1
        self.dd_done = False
        self.cool_until = -1
        self._next_client = 1

    def new_client(self, prefix):
        cid = "%s%d" % (prefix, self._next_client)
        self._next_client += 1
        return cid

    def pos_qty(self, state):
        h = state.positions.get(SYMBOL)
        return h.qty if h is not None else 0

    def regime_bps(self, span):
        if len(self.closes) <= span:
            return None
        c = self.closes[-1]
        old = self.closes[-1 - span]
        return (c - old) / old * 1e4

    def fold_fills(self, batch):
        for f in batch.get("fills") or []:
            if f.get("status") != "filled":
                continue
            self.fills += 1
            if f["side"] == "buy":
                self.pos = dict(px=int(f["price"]) / 1e5, qty=int(f["qty"]),
                                bar=self.scored, peak=int(f["price"]) / 1e5,
                                kind="floor" if int(f["notional_quote_units"]) < 300_000_000 else "core")
            else:
                self.pos = None

    def on_batch(self, state, batch):
        if state.close(SYMBOL) is None:
            return []
        c_int = state.close(SYMBOL)
        c = c_int / 1e5
        self.closes.append(c_int)
        self.closes_f.append(c)
        self.scored += 1
        self.fold_fills(batch)

        ef = self.ema_f.push(c)
        es = self.ema_s.push(c)
        gap = None if (ef is None or es is None) else (ef - es) / es * 1e4
        reg = self.regime_bps(REG_SPAN)
        reg60 = self.regime_bps(60)

        # --- equity drawdown guard (one-shot): flatten + pause 60 bars ---
        eq = state.equity
        if eq > self.peak_equity:
            self.peak_equity = eq
        if not self.dd_done:
            dd_bps = (self.peak_equity - eq) * 10000 // self.peak_equity
            if dd_bps >= DD_GUARD_BPS:
                self.dd_done = True
                self.dd_until = self.scored + DD_PAUSE
                if self.pos_qty(state) > 0:
                    self.pos = None
                    return [dict(side="sell", symbol=SYMBOL,
                                 qty=str(self.pos_qty(state)),
                                 max_slippage_bps=100,
                                 client_id=self.new_client("x"))]
        if self.scored < self.dd_until:
            return []

        if self.pos_qty(state) <= 0:
            self.pos = None
        if gap is None:
            return []

        # --- exit ---
        pos = self.pos
        if pos is not None:
            if c > pos["peak"]:
                pos["peak"] = c
            trail_hit = (pos["peak"] - c) / pos["peak"] * 1e4 >= TRAIL_BPS
            aged = self.scored - pos["bar"] >= (FLOOR_TIME if pos["kind"] == "floor" else CORE_TIME)
            reg_off = reg is not None and reg < REG_OFF
            gain = (c - pos["px"]) / pos["px"] * 1e4
            floor_tp = pos["kind"] == "floor" and gain >= FLOOR_TP_BPS
            floor_sl = pos["kind"] == "floor" and gain <= -FLOOR_SL_BPS
            if trail_hit or aged or reg_off or floor_tp or floor_sl:
                self.cool_until = self.scored + COOL_BARS
                return [dict(side="sell", symbol=SYMBOL,
                             qty=str(self.pos_qty(state)),
                             max_slippage_bps=100,
                             client_id=self.new_client("x"))]
            return []

        # --- core entry: fresh cross-up, regime +20..+150 bps ---
        prev = self.prev_gap
        self.prev_gap = gap
        if self.scored >= self.cool_until:
            if (prev is not None and prev < 0 and gap >= 0
                    and reg is not None and REG_THR <= reg <= REG_CAP
                    and int(state.cash) >= MIN_BUY):
                amt = min(int(state.cash), CORE_SIZE)
                if amt >= MIN_BUY:
                    return [dict(side="buy", symbol=SYMBOL,
                                 notional_quote_units=str(amt),
                                 max_slippage_bps=100,
                                 client_id=self.new_client("c"))]
            # --- late floor: guarantee the 1-trade race guardrail ---
            if (self.fills == 0 and self.scored >= FLOOR_BAR
                    and gap > 0 and reg60 is not None and reg60 > 0
                    and int(state.cash) >= FLOOR_SIZE):
                return [dict(side="buy", symbol=SYMBOL,
                             notional_quote_units=str(FLOOR_SIZE),
                             max_slippage_bps=100,
                             client_id=self.new_client("f"))]
        return []


_BOT = None


def on_hello(state):
    global _BOT
    _BOT = Bot()


def on_batch(state, batch):
    if _BOT is None:
        return []
    if state.warming_up:
        # Update indicators on warmup bars, but send no orders.
        if state.close(SYMBOL) is None:
            return []
        c = state.close(SYMBOL) / 1e5
        _BOT.closes.append(state.close(SYMBOL))
        _BOT.closes_f.append(c)
        _BOT.ema_f.push(c)
        _BOT.ema_s.push(c)
        return []
    return _BOT.on_batch(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
