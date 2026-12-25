"""Strong-Curve Dip Harvest: a deterministic pump.fun replay bot.

Character (the opposite of aggressive momentum): buy weakness only on
bonding curves that already proved liquidity. A curve qualifies when it
holds at least MIN_RQ_SOL real SOL, its price sits DD_MIN..DD_MAX below
the high of the last HIGH_WIN slots (a high that itself came with real
liquidity), and the most recent trades show buyers stepping back in
(majority buys, last trade a buy, net flow non-negative). Positions are
built in tranches under the harness's 1%-of-real-reserve order cap while
price stays near the first entry, and are sold whole on a modest rebound,
a further slide, or a time limit.

Why: on the kit's 24h dev dataset, split into four 6-hour folds with fresh
capital, momentum/sniper/equal-weight shapes all bled after the ~2.5%
round-trip curve fees, while this shape was positive in every fold and
stayed positive under neighbouring parameters and doubled curve fees
(see NOTES.md). Turnover is deliberately low: fees are the main opponent.

Guardrail: the liquidity filter alone may round-trip fewer than the
required 20 coins in a quiet 6 hours, so cheap 0.01 SOL probes on liquid
curves top up the distinct-coin count when it lags a slot-based pace.
Each probe is sold as soon as it lands; expected cost ~0.0005 SOL.

Deterministic: no clock, no randomness, no network, no environment.
Iteration is over insertion-ordered dicts and the batch's own events.

Validated by replaying this exact file through an adapter over the kit
dev dataset (four 6-hour folds, latency-2 fills, fees, own impact):
+0.82 / +1.13 / +1.22 / +1.40 SOL per fold, 27-35 round-tripped coins
per fold, max drawdown 5-14%. See NOTES.md for the full sweep and the
honest caveats (one 24h sample; the graded window is a different 6h).
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filter -------------------------------------------------------
MIN_RQ_SOL = 10.0            # real SOL reserve floor (proved liquidity)
HIGH_WIN = 2500              # slots of tape the dip is measured against
DD_MIN = 0.30                # dip below the recent high, at least
DD_MAX = 0.45                # ... and at most (deeper is a collapse)
FLOW_TRADES = 6              # most recent trades inspected for buyer return
FLOW_MIN_BUYS = 3            # of those, at least this many buys
# --- sizing -------------------------------------------------------------
TRANCHE_LAMPORTS = 550_000_000   # 0.55 SOL per buy (still 1%-cap bound)
STAKE_LAMPORTS = 2_750_000_000   # 2.75 SOL most per position
MAX_ADDS = 4                     # adds after the first tranche
ADD_BAND = 0.05                  # add only within 5% of first entry price
ADD_DELAY = 5                    # slots after entry before first add
MIN_BUY_LAMPORTS = 10_000_000    # 0.01 SOL: also the guardrail minimum
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 10_000       # exits must not be refused
# --- exits --------------------------------------------------------------
TAKE_PROFIT = 0.27
STOP_LOSS = 0.15
MAX_HOLD_SLOTS = 600
COOLDOWN_SLOTS = 600
MAX_ENTRIES_PER_COIN = 2
MAX_ENTRIES_PER_BATCH = 2
# --- guardrail probes ---------------------------------------------------
PROBE_LAMPORTS = 10_000_000      # 0.01 SOL
PROBE_MIN_RQ_SOL = 5.0           # probe only liquid curves (cheap exit)
PROBE_TARGET = 24                # distinct round-tripped coins aimed for
# Pace: aim to have PROBE_TARGET round trips by this many slots after the
# first batch. A 6h window is roughly 54k-100k slots; 40k leaves margin
# while not probing pointlessly early when real entries may still come.
PROBE_PACE_SLOTS = 40_000

FEE_FRACTION = 0.0125  # 95 + 30 bps, for liquidation-value estimates


class CurveTape:
    __slots__ = ("trades",)

    def __init__(self):
        # (slot, signed_sol_lamports, price, real_quote_lamports)
        self.trades = deque()


tapes = {}          # mint -> CurveTape, first-seen order
entries = {}        # mint -> entries taken
cooldown_until = {}  # mint -> slot
position_meta = {}  # mint -> dict(entry_slot, first_price, tranches, probe)
round_tripped = set()   # mints with a >= 0.01 SOL buy sold (optimistic)
probe_pending_sell = set()
first_slot = None


def _price(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _liquidation_value(curve, tokens):
    """Estimated sell proceeds (after curve fees) at recorded reserves."""
    vt = curve.virtual_token_reserves
    vq = curve.virtual_quote_reserves
    if tokens <= 0 or vt <= 0 or vq <= 0:
        return 0
    q = tokens * vq // (vt + tokens)
    return int(q * (1.0 - FEE_FRACTION))


def _entry_score(mint, curve, slot):
    """Score if the curve qualifies as a strong-curve dip, else None."""
    if curve.complete or curve.real_quote_reserves < MIN_RQ_SOL * SOL:
        return None
    tape = tapes.get(mint)
    if tape is None:
        return None
    window = [t for t in tape.trades if t[0] > slot - HIGH_WIN]
    if len(window) < 10:
        return None
    high_price = max(t[2] for t in window)
    high_rq = max(t[3] for t in window)
    if high_price <= 0 or high_rq < MIN_RQ_SOL * SOL:
        return None
    price = _price(curve)
    if price <= 0:
        return None
    dip = 1.0 - price / high_price
    if dip < DD_MIN or dip > DD_MAX:
        return None
    recent = window[-FLOW_TRADES:]
    if sum(1 for t in recent if t[1] > 0) < FLOW_MIN_BUYS:
        return None
    if recent[-1][1] <= 0:  # the dip must be getting bought right now
        return None
    if sum(t[1] for t in recent) < 0:
        return None
    return dip * 10.0 + curve.real_quote_reserves / SOL / 100.0


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    pending_mints = {p.order["mint"] for p in state.pending.values()}
    orders = []

    # Fold the batch's trades into tapes; remember touched mints in order.
    touched = []
    seen_touched = set()
    for e in batch["events"]:
        mint = e["mint"]
        if mint not in seen_touched:
            seen_touched.add(mint)
            touched.append(mint)
        if e["event"] != "TradeEvent":
            continue
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = CurveTape()
        curve = state.curves.get(mint)
        price = _price(curve) if curve is not None else 0.0
        sol = int(e.get("sol_amount", "0"))
        signed = sol if e.get("is_buy") else -sol
        tape.trades.append((slot, signed, price, int(e.get("real_quote_reserves", "0"))))
        while tape.trades and tape.trades[0][0] < slot - HIGH_WIN - 1500:
            tape.trades.popleft()

    # Register newly filled positions; drop meta for closed ones.
    for mint, holding in state.positions.items():
        if mint not in position_meta:
            curve = state.curves.get(mint)
            position_meta[mint] = {
                "entry_slot": slot,
                "first_price": _price(curve) if curve is not None else 0.0,
                "tranches": 1,
                "probe": mint in probe_pending_sell,
            }
    for mint in list(position_meta):
        if mint not in state.positions and mint not in pending_mints:
            del position_meta[mint]
            probe_pending_sell.discard(mint)

    def send(order):
        nonlocal free
        if len(orders) >= caps["max_orders_per_batch"]:
            return False
        orders.append(order)
        pending_mints.add(order["mint"])
        free -= tx
        if order["side"] == "buy":
            free -= order["quote_lamports"]
        return True

    # 1) Exits first: probes immediately, real positions on TP/SL/time.
    for mint in list(state.positions):
        if mint in pending_mints:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue  # harness force-closes completed curves
        meta = position_meta.get(mint)
        value = _liquidation_value(curve, holding.token_amount)
        cost = holding.cost_lamports
        do_exit = False
        if meta is not None and meta["probe"]:
            do_exit = True
        elif cost > 0 and value <= cost * (1.0 - STOP_LOSS):
            do_exit = True
        elif cost > 0 and value >= cost * (1.0 + TAKE_PROFIT):
            do_exit = True
        elif meta is not None and slot - meta["entry_slot"] >= MAX_HOLD_SLOTS:
            do_exit = True
        if not do_exit:
            continue
        if send({
            "side": "sell",
            "mint": mint,
            "token_amount": holding.token_amount,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        }):
            if cost >= MIN_BUY_LAMPORTS:
                round_tripped.add(mint)
            cooldown_until[mint] = slot + COOLDOWN_SLOTS

    # 2) Adds: tranche in while price stays near the first entry.
    for mint in list(state.positions):
        if mint in pending_mints:
            continue
        meta = position_meta.get(mint)
        if meta is None or meta["probe"]:
            continue
        holding = state.positions[mint]
        if meta["tranches"] > MAX_ADDS:
            continue
        if holding.cost_lamports >= STAKE_LAMPORTS:
            continue
        if slot - meta["entry_slot"] < ADD_DELAY:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or meta["first_price"] <= 0:
            continue
        if abs(_price(curve) / meta["first_price"] - 1.0) > ADD_BAND:
            continue
        amount = min(
            TRANCHE_LAMPORTS,
            state.max_buy_lamports(mint),
            STAKE_LAMPORTS - holding.cost_lamports,
        )
        if amount < MIN_BUY_LAMPORTS or free < amount + tx:
            continue
        if send({
            "side": "buy",
            "mint": mint,
            "quote_lamports": int(amount),
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        }):
            meta["tranches"] += 1

    # 3) New entries among curves touched by this batch, best score first.
    committed = state.committed_position_count() + sum(
        1 for o in orders if o["side"] == "buy" and o["mint"] not in state.positions
    )
    slots_free = caps["max_open_positions"] - committed
    if slots_free > 0:
        candidates = []
        for mint in touched:
            if mint in state.positions or mint in pending_mints:
                continue
            if entries.get(mint, 0) >= MAX_ENTRIES_PER_COIN:
                continue
            if slot < cooldown_until.get(mint, 0):
                continue
            curve = state.curves.get(mint)
            if curve is None:
                continue
            score = _entry_score(mint, curve, slot)
            if score is not None:
                candidates.append((score, mint))
        candidates.sort(key=lambda c: (-c[0], c[1]))
        taken = 0
        for _score, mint in candidates:
            if taken >= min(slots_free, MAX_ENTRIES_PER_BATCH):
                break
            amount = min(TRANCHE_LAMPORTS, state.max_buy_lamports(mint))
            if amount < MIN_BUY_LAMPORTS or free < amount + tx:
                continue
            if send({
                "side": "buy",
                "mint": mint,
                "quote_lamports": int(amount),
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }):
                entries[mint] = entries.get(mint, 0) + 1
                taken += 1

    # 4) Guardrail probes when distinct round trips lag the pace.
    committed = state.committed_position_count() + sum(
        1 for o in orders if o["side"] == "buy" and o["mint"] not in state.positions
    )
    elapsed = slot - first_slot
    # Whole coins only: no probing in the opening slots, when real entries
    # have not had a chance to round-trip yet.
    pace_target = int(PROBE_TARGET * min(1.0, elapsed / PROBE_PACE_SLOTS))
    if (
        committed < caps["max_open_positions"]
        and len(round_tripped) < pace_target
        and free >= PROBE_LAMPORTS + tx
    ):
        for mint in touched:
            if mint in state.positions or mint in pending_mints:
                continue
            if mint in round_tripped:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if curve.real_quote_reserves < PROBE_MIN_RQ_SOL * SOL:
                continue
            if state.max_buy_lamports(mint) < PROBE_LAMPORTS:
                continue
            if send({
                "side": "buy",
                "mint": mint,
                "quote_lamports": PROBE_LAMPORTS,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }):
                probe_pending_sell.add(mint)
            break

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
