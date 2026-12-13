"""Selective momentum-breakout bot for the pump.fun paper replay (agent-fun/replay/v2).

Idea, in one line: only buy coins that are already established and are breaking
out right now on broad, buy-dominated flow; leave fast when the move stalls.

This is deliberately NOT a dip-buyer. A coin must clear every gate before a
momentum entry is even considered:

  * established curve: at least 1.5 SOL of real quote reserve (so the 1%-of-reserve
    order cap still allows a meaningful ticket), at least 18 distinct buyers
    seen, and either at least ~6 minutes old or already trading when the
    window opened with a long trade history;
  * live breakout in the current ~5-minute flow window: at least 10 trades,
    at least 65% of the window's SOL volume on the buy side, at least 0.35 SOL
    of net buying, and the real reserve up at least 6% across the window.

Ticket size scales with signal strength (0.05 SOL base, up to 0.20 SOL on the
strongest breakouts), always inside the harness order cap. At most five
positions (the harness cap) and never the same mint twice: every entry is a
fresh coin, which also keeps the distinct-coin guardrail honest.

Exits are mechanical and quick: sell half into a +30% pop, a hard stop at
-15%, a trailing exit once a +15% peak retraces 10%, and time stops so a dead
position never squats on a slot. Fees on this venue run about 1.25% a side, so
anything that cannot clear roughly 3% quickly is not worth holding.

Guardrail filler: the rules want a >=0.01 SOL round trip on at least 20 coins.
Momentum entries normally cover that; if the pace falls behind the schedule
that finishes 24 distinct coins well inside a 6-hour window, the bot takes
minimum-size (0.011-0.02 SOL) entries in the most established, buy-leaning
coins available, with tighter exits. Filler never overrides the momentum
gates for full-size tickets, and new entries shrink late in the window.

Deterministic: no clock, no environment, no randomness; candidates are ranked
by explicit scores with mint-string tie-breaks, never by set order.
Standard library only; the wire protocol lives in vendor/makefun_bot.py.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- momentum gates -------------------------------------------------------
MIN_RESERVE = 3 * SOL // 2            # real quote reserve for a momentum entry
MIN_BUYERS = 18                  # distinct buyers seen on the coin
MIN_AGE_SLOTS = 900            # ~10 min at nominal slot time
PREEXISTING_TRADES = 30          # trades needed if the coin predates the window
WINDOW_SLOTS = 750               # flow window, ~5 min nominal
MIN_WINDOW_TRADES = 10
MIN_BUY_SHARE = 0.65             # buy SOL / total SOL inside the window
MIN_NET_BUY = 350_000_000           # 0.5 SOL net buying inside the window
MIN_RESERVE_GROWTH = 0.06        # real reserve up 8% across the window

# --- sizing ---------------------------------------------------------------
BASE_TICKET = SOL // 20          # 0.05 SOL
STRONG_TICKET = SOL // 5         # 0.20 SOL ceiling on the best signals
MIN_TICKET = 15_000_000          # 0.015 SOL; below this the fees eat the idea
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 1_000

# --- exits ----------------------------------------------------------------
TAKE_HALF_AT = 0.30              # sell half once spot value is +30% over cost
HARD_STOP = -0.15
TRAIL_ARM = 0.15                 # trailing exit arms after a +15% peak
TRAIL_GIVEBACK = 0.10            # ...and fires on a 10% retrace from that peak
STALL_SLOTS = 4_500              # ~30 min: leave if still under +3%
STALL_GAIN = 0.03
MAX_HOLD_SLOTS = 9_000           # ~1 h absolute cap on any position

# --- guardrail filler -----------------------------------------------------
GUARDRAIL_TARGET = 24            # distinct round trips to aim for (bar is 20)
PACE_HORIZON_SLOTS = 36_000      # schedule that finishes inside a 6 h window
FILLER_MIN_RESERVE = 1_150_000_000
FILLER_MIN_BUYERS = 6
FILLER_MIN_BUY_SHARE = 0.45
FILLER_TICKET = 20_000_000       # 0.02 SOL, shrinking to 0.011 late
FILLER_TAKE = 0.08
FILLER_STOP = -0.08
FILLER_MAX_HOLD = 1_500

# --- window shape ---------------------------------------------------------
SHRINK_AFTER = 48_000            # past here only strong signals, half size
STOP_NEW_AFTER = 85_000          # no fresh entries past here
FLATTEN_AFTER = 95_000           # sell everything still held past here


class Coin:
    """Per-mint flow statistics gathered from the event stream."""

    __slots__ = (
        "created_slot", "first_slot", "trades", "buyers", "window_start",
        "window_trades", "window_buy", "window_sell", "window_buyers",
        "window_reserve0", "last_reserve",
    )

    def __init__(self, slot, created_slot):
        self.created_slot = created_slot
        self.first_slot = slot
        self.trades = 0
        self.buyers = set()
        self.window_start = slot
        self.window_trades = 0
        self.window_buy = 0
        self.window_sell = 0
        self.window_buyers = set()
        self.window_reserve0 = 0
        self.last_reserve = 0

    def roll_window(self, slot):
        if slot - self.window_start >= WINDOW_SLOTS:
            self.window_start = slot
            self.window_trades = 0
            self.window_buy = 0
            self.window_sell = 0
            self.window_buyers = set()
            self.window_reserve0 = self.last_reserve

    def buy_share(self):
        total = self.window_buy + self.window_sell
        return self.window_buy / total if total else 0.0

    def reserve_growth(self):
        if self.window_reserve0 <= 0:
            return 0.0
        return self.last_reserve / self.window_reserve0 - 1.0


class Position:
    """Bookkeeping for one open (or pending) entry of ours."""

    __slots__ = ("entry_slot", "filler", "peak_gain", "half_sold", "sell_pending")

    def __init__(self, slot, filler):
        self.entry_slot = slot
        self.filler = filler
        self.peak_gain = 0.0
        self.half_sold = False
        self.sell_pending = False


coins = {}
positions = {}        # mint -> Position, for every mint we have ever entered
entered = set()       # mints already traded; never re-entered
first_slot = None


def observe(batch):
    """Fold this batch's events into the per-coin flow statistics."""
    for e in batch["events"]:
        mint = e["mint"]
        slot = e["slot"]
        kind = e["event"]
        coin = coins.get(mint)
        if coin is None:
            coin = Coin(slot, slot if kind == "CreateEvent" else None)
            coins[mint] = coin
        if kind == "CreateEvent":
            coin.created_slot = slot
        elif kind == "TradeEvent":
            coin.roll_window(slot)
            amount = int(e.get("sol_amount") or 0)
            coin.trades += 1
            coin.window_trades += 1
            if e.get("is_buy"):
                coin.window_buy += amount
                user = e.get("user")
                if user:
                    coin.buyers.add(user)
                    coin.window_buyers.add(user)
            else:
                coin.window_sell += amount
            reserve = e.get("real_quote_reserves") or e.get("real_sol_reserves")
            if reserve is not None:
                coin.last_reserve = int(reserve)
                if coin.window_reserve0 == 0:
                    coin.window_reserve0 = coin.last_reserve


def established(coin, slot):
    if coin.created_slot is not None:
        return slot - coin.created_slot >= MIN_AGE_SLOTS
    return coin.trades >= PREEXISTING_TRADES


def momentum_score(coin, curve, slot):
    """Signal strength if the coin clears every breakout gate, else None."""
    if curve is None or curve.complete:
        return None
    if curve.real_quote_reserves < MIN_RESERVE:
        return None
    if len(coin.buyers) < MIN_BUYERS or not established(coin, slot):
        return None
    if coin.window_trades < MIN_WINDOW_TRADES or len(coin.window_buyers) < 6:
        return None
    share = coin.buy_share()
    net = coin.window_buy - coin.window_sell
    growth = coin.reserve_growth()
    if share < MIN_BUY_SHARE or net < MIN_NET_BUY or growth < MIN_RESERVE_GROWTH:
        return None
    # Rank by how one-sided and how broad the flow is; reserve depth breaks
    # near-ties toward coins we can actually exit.
    return share * 2.0 + min(growth, 1.0) + min(len(coin.window_buyers), 40) / 40.0 \
        + min(curve.real_quote_reserves, 40 * SOL) / (40 * SOL)


def filler_score(coin, curve, slot):
    """Established, buy-leaning coins for minimum-size guardrail entries."""
    if curve is None or curve.complete:
        return None
    if curve.real_quote_reserves < FILLER_MIN_RESERVE:
        return None
    if len(coin.buyers) < FILLER_MIN_BUYERS:
        return None
    age_ok = established(coin, slot) or coin.trades >= 10 or (
        coin.created_slot is not None and slot - coin.created_slot >= 300)
    if not age_ok:
        return None
    if coin.window_trades < 3 or coin.buy_share() < FILLER_MIN_BUY_SHARE:
        return None
    return coin.buy_share() + min(curve.real_quote_reserves, 40 * SOL) / (40 * SOL)


def spot_gain(state, mint):
    """Estimated gain of the held position at the curve's spot price."""
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if holding is None or curve is None or holding.cost_lamports <= 0:
        return None
    if curve.virtual_token_reserves <= 0:
        return None
    value = holding.token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves
    return value / holding.cost_lamports - 1.0


def exit_orders(state, slot, elapsed, budget):
    """Mechanical exits first: they free slots and lock in (or cut) PnL."""
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}
    for mint in sorted(state.positions):
        if len(orders) >= budget:
            break
        pos = positions.get(mint)
        if pos is None or pos.sell_pending or mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is not None and curve.complete:
            continue  # the harness closes completed curves itself
        gain = spot_gain(state, mint)
        if gain is None:
            continue
        pos.peak_gain = max(pos.peak_gain, gain)
        held = slot - pos.entry_slot
        holding = state.positions[mint]
        sell_all = False
        sell_half = False
        if elapsed >= FLATTEN_AFTER:
            sell_all = True
        elif pos.filler:
            sell_all = gain >= FILLER_TAKE or gain <= FILLER_STOP or held >= FILLER_MAX_HOLD
        elif gain <= HARD_STOP:
            sell_all = True
        elif pos.peak_gain >= TRAIL_ARM and gain <= pos.peak_gain - TRAIL_GIVEBACK:
            sell_all = True
        elif held >= MAX_HOLD_SLOTS:
            sell_all = True
        elif held >= STALL_SLOTS and gain < STALL_GAIN:
            sell_all = True
        elif gain >= TAKE_HALF_AT and not pos.half_sold:
            sell_half = True
        if sell_all or sell_half:
            amount = holding.token_amount if sell_all else holding.token_amount // 2
            if amount <= 0:
                continue
            orders.append({
                "side": "sell", "mint": mint, "token_amount": amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
            pos.sell_pending = True
            if sell_half:
                pos.half_sold = True
    return orders


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    elapsed = slot - first_slot
    observe(batch)
    # A sell we sent that came back rejected must not wedge the position.
    for f in batch["fills"]:
        pos = positions.get(f["mint"])
        if pos is not None and f["side"] == "sell":
            pos.sell_pending = False
            if f["status"] != "filled":
                pos.half_sold = False

    caps = state.hello["caps"]
    budget = caps["max_orders_per_batch"]
    orders = exit_orders(state, slot, elapsed, budget)
    if elapsed >= STOP_NEW_AFTER or len(orders) >= budget:
        return orders

    slots_free = caps["max_open_positions"] - state.committed_position_count()
    if slots_free <= 0:
        return orders
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    # Rank fresh breakout candidates; only coins that traded in this batch can
    # have changed their window stats, but a full scan is cheap and simple.
    ranked = []
    for mint, coin in coins.items():
        if mint in entered or mint in pending_mints or mint in state.positions:
            continue
        score = momentum_score(coin, state.curves.get(mint), slot)
        if score is not None:
            ranked.append((score, mint))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    late = elapsed >= SHRINK_AFTER
    for score, mint in ranked:
        if slots_free <= 0 or len(orders) >= budget:
            break
        if late and score < 2.6:
            continue  # late window: only the clearest breakouts, half size
        cap = state.max_buy_lamports(mint)
        ticket = STRONG_TICKET if score >= 3.0 else BASE_TICKET * 2 if score >= 2.6 else BASE_TICKET
        if late:
            ticket //= 2
        amount = min(ticket, cap)
        if amount < MIN_TICKET or free < amount + tx:
            continue
        orders.append({
            "side": "buy", "mint": mint, "quote_lamports": amount,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
        entered.add(mint)
        positions[mint] = Position(slot, filler=False)
        free -= amount + tx
        slots_free -= 1

    # Guardrail pace: distinct coins entered versus the schedule.
    expected = GUARDRAIL_TARGET * min(elapsed, PACE_HORIZON_SLOTS) / PACE_HORIZON_SLOTS
    if len(entered) + 2 < expected and slots_free > 0 and len(orders) < budget:
        ranked = []
        for mint, coin in coins.items():
            if mint in entered or mint in pending_mints or mint in state.positions:
                continue
            score = filler_score(coin, state.curves.get(mint), slot)
            if score is not None:
                ranked.append((score, mint))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        ticket = FILLER_TICKET if elapsed < SHRINK_AFTER else 11_000_000
        for _score, mint in ranked:
            if slots_free <= 0 or len(orders) >= budget:
                break
            if len(entered) + 2 >= expected:
                break
            amount = min(ticket, state.max_buy_lamports(mint))
            if amount < 11_000_000 or free < amount + tx:
                continue
            orders.append({
                "side": "buy", "mint": mint, "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            entered.add(mint)
            positions[mint] = Position(slot, filler=True)
            free -= amount + tx
            slots_free -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
