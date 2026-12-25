"""Self-tests for main.py: synthetic batches through the vendored shim.

Run: PYTHONHASHSEED=0 python3 -P -s test_main.py
"""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import makefun_bot as sdk  # noqa: E402
import main as bot  # noqa: E402

SOL = sdk.LAMPORTS_PER_SOL
VT0 = 1_073_000_000_000_000
RT0 = 793_100_000_000_000


def hello():
    return {
        "type": "hello", "protocol": sdk.PROTOCOL, "seed": "42",
        "universe": {"program": sdk.PUMP_PROGRAM_ID, "quote": "SOL",
                     "mayhem": "excluded", "exclude_cashback": True,
                     "sample": {"hash": "sha256", "modulus": 1, "residue": 0}},
        "capital": {"lamports": str(10 * SOL)},
        "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                 "max_orders_per_batch": 16, "shorts": False, "leverage": False},
        "latency_slots": 2,
        "fees": {"protocol_bps_fallback": 95, "creator_bps_fallback": 30,
                 "base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                 "failed_tx_bps": 200},
    }


def reserves(rq):
    vq = 30 * SOL + rq
    vt = 30 * SOL * VT0 // vq
    return vq, vt, vt - (VT0 - RT0)


def trade(mint, slot, rq, is_buy=True, sol=SOL // 2):
    vq, vt, rt = reserves(rq)
    return {"event": "TradeEvent", "mint": mint, "slot": slot,
            "virtual_token_reserves": str(vt), "virtual_quote_reserves": str(vq),
            "real_token_reserves": str(rt), "real_quote_reserves": str(rq),
            "sol_amount": str(sol), "is_buy": is_buy, "user": "u" * 40}


def create(mint, slot):
    return {"event": "CreateEvent", "mint": mint, "slot": slot,
            "virtual_token_reserves": str(VT0),
            "virtual_quote_reserves": str(30 * SOL),
            "real_token_reserves": str(RT0)}


def batch(seq, slot, events=(), positions=(), cash=10 * SOL):
    return {"type": "batch", "seq": seq, "slot": slot, "events": list(events),
            "marks": [], "fills": [],
            "account": {"cash_lamports": str(cash),
                        "positions": [{"mint": m, "token_amount": str(t),
                                       "cost_lamports": str(c)} for m, t, c in positions]}}


MINT = "A" * 40 + "pump"


def test_dip_entry_and_exit():
    state = sdk.BotState(hello())
    seq = 0
    # Run up to rq=40 SOL (price high), then dip to rq=16 (price ~-38%).
    state.apply_batch(batch(seq, 100, [create(MINT, 100)])); seq += 1
    orders = bot.on_batch(state, batch(seq - 1, 100))
    assert orders == [], orders
    for i, rq in enumerate([5, 12, 22, 32, 40, 38, 32, 27, 24, 24]):
        slot = 101 + i
        b = batch(seq, slot, [trade(MINT, slot, rq * SOL, is_buy=(i < 5 or i >= 7))])
        state.apply_batch(b)
        orders = bot.on_batch(state, b)
        seq += 1
    buys = [o for o in orders if o["side"] == "buy" and o["quote_lamports"] > 10_000_000]
    assert buys, f"expected a dip entry buy, got {orders}"
    assert buys[0]["quote_lamports"] <= 24 * SOL // 100  # 1% cap at rq=24
    # Position appears; price rebounds hard -> take-profit sell.
    tokens = 20_000_000_000_000
    slot = 200
    b = batch(seq, slot, [trade(MINT, slot, 30 * SOL)],
              positions=[(MINT, tokens, 160_000_000)], cash=9 * SOL)
    state.apply_batch(b)
    orders = bot.on_batch(state, b)
    sells = [o for o in orders if o["side"] == "sell"]
    assert sells and sells[0]["token_amount"] == tokens, orders
    print("dip entry + take-profit exit ok")


def test_no_entry_on_thin_curve():
    state = sdk.BotState(hello())
    mint = "B" * 40 + "pump"
    state.apply_batch(batch(0, 100, [create(mint, 100)]))
    bot.on_batch(state, batch(0, 100))
    orders = []
    for i, rq in enumerate([2, 4, 6, 5, 3, 2]):
        slot = 101 + i
        b = batch(1 + i, slot, [trade(mint, slot, rq * SOL)])
        state.apply_batch(b)
        orders = bot.on_batch(state, b)
    big = [o for o in orders if o["side"] == "buy" and o["quote_lamports"] > 10_000_000]
    assert not big, orders
    print("thin curve rejected ok")


def test_stdin_determinism():
    lines = [json.dumps(hello())]
    lines.append(json.dumps(batch(0, 100, [create(MINT, 100)])))
    for i, rq in enumerate([5, 12, 22, 32, 40, 38, 30, 22, 17, 16, 18, 20]):
        slot = 101 + i
        lines.append(json.dumps(batch(1 + i, slot, [trade(MINT, slot, rq * SOL)])))
    lines.append(json.dumps({"type": "done", "seq": 13, "reason": "end_of_data",
                              "account": {"cash_lamports": str(10 * SOL), "positions": []}}))
    payload = ("\n".join(lines) + "\n").encode()
    here = os.path.dirname(os.path.abspath(__file__))
    outs = []
    for _ in range(2):
        r = subprocess.run([sys.executable, "-P", "-s", os.path.join(here, "main.py")],
                           input=payload, capture_output=True,
                           env={**os.environ, "PYTHONHASHSEED": "0"})
        assert r.returncode == 0, r.stderr.decode()
        outs.append(r.stdout)
    assert outs[0] == outs[1] and outs[0], "replies must be byte-identical"
    replies = [json.loads(x) for x in outs[0].decode().splitlines()]
    assert len(replies) == 13, replies
    print("stdin determinism ok:", len(replies), "replies")


if __name__ == "__main__":
    test_dip_entry_and_exit()
    test_no_entry_on_thin_curve()
    test_stdin_determinism()
    print("all self-tests passed")
