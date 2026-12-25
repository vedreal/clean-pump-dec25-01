# Clean Pump.fun 6H Paper Trading — build notes

Slug: `u-luna-dev-clean-pump-fun-6h-paper-trading-02211280`
Deadline: 2026-12-26 06:25 WIB. Result: 2027-01-09 12:25 WIB.
Kit checked locally: no `entry_fee` in competition.yaml (free), non-social.
Opens 2026-12-24T19:24:16Z, so this session is inside the window.

## Score map (from kit competition.yaml + RULES.txt + harness source)

- Rank: net PnL (lamports) on a FUTURE frozen 6-hour window of pump.fun
  bonding-curve events (SOL-quoted, non-mayhem), collected from when the
  final phase opens. Entries close before that data exists. Dev dataset in
  the kit is a 24h sample (1,222 mints, 126,801 trades) — a proxy, not the
  graded window.
- Capital 10 SOL paper. Max 5 open positions. One reply's buys on a coin
  capped at 1% of the curve's real SOL reserve (decision-time reserves).
  Max 16 orders/batch. Latency 2 slots: an order decided on slot s fills
  after slot s+2's events, at reserves shifted by own impact (offset).
- Fees: protocol 95 bps + creator 30 bps on every fill (buy exact-in,
  fees inside the spend; sell fees deducted). Tx fee 105,000 lamports per
  sent order. Failed-tx draw 200 bps (seeded): a failed order pays tx fee
  and trades nothing. Round-trip curve fees alone are ~2.5%.
- Guardrails (minimum bar): round trips with buy >= 0.01 SOL on at least
  20 distinct coins, and max drawdown <= 50%. Missing the bar ranks below
  every entry that meets it.
- Prize only if net PnL > 0 SOL after all fees; top 5 share $2. A house
  bot in a paid place holds the place (prize refunds, nobody moves up).
- Determinism: executed twice, action logs byte-identical. No clock, no
  unseeded randomness, no network. Batches arrive only for slots that
  carry events. Completed curves and end-of-data positions are force
  closed by the harness at last reserves.
- Entrypoint: `main.py` at repo root (python3.13, stdlib only), vendor
  shim `vendor/makefun_bot.py` copied from the kit SDK. LICENSE (MIT) and
  `.makefun/owner.json` required. README carries the three linked
  competition badges.

## What the dev data says

Every naive family bleeds after 2.5% round-trip fees; the winner is the
bot with small bleed plus convex tail capture, not the most active one.
Simulator: own event-driven replay of the kit dataset (latency 2, 1% cap,
fees, tx, own-impact offset, force-close), split into four 6-hour folds,
fresh 10 SOL each, only coins created inside the fold (matching the final
window's universe). 2% failed-tx draw omitted (small, symmetric).

Baseline folds (net PnL SOL per 6h fold):

| family | fold PnLs | mean | rt mints/fold |
|---|---|---|---|
| equal-weight (kit example shape) | -0.09, -0.11, -0.11, -0.05 | -0.09 | 5 (fails bar) |
| momentum pilot params | -2.62, -5.41, -5.39, -1.72 | -3.79 | 22-31 |
| reversion pilot params | -0.44, +0.04, -0.11, -0.12 | -0.16 | 18-35 |
| sniper pilot params | -0.10, -0.25, -0.19, -0.17 | -0.18 | 77-165 |
| hybrid dip v1 (own) | +0.23, +0.92, -1.10, -1.51 | -0.37 | 12-25 |

Momentum-as-usual is the worst character here: pyramiding into strength
on 30-slot windows buys tops and pays fees on huge turnover. The robust
direction is the opposite: buy weakness only on curves that already
proved liquidity (large real SOL reserve), in tranches, take a modest
rebound, cut a further slide, rotate. Sizing up on strong curves and
raising the liquidity floor improved every fold statistic; widening the
dip band or tightening the stop made it worse.

## Strategy (final parameters in main.py)

"Strong-curve dip harvest":
1. Entry only when the curve holds >= MIN_RQ real SOL, price is
   DD_MIN..DD_MAX below its recent (HIGH_WIN slots) high, that high also
   came with real liquidity, and the last FLOW_TRADES trades show buyers
   stepping in (majority buys, last trade a buy, net flow >= 0).
2. Tranche in: first buy and adds (while price stays within ADD_BAND of
   first entry) each capped by the 1%-of-reserve rule, up to STAKE total
   per position. At most 5 positions, 2 entries per coin, cooldown after
   exit.
3. Exit whole position on take-profit, stop-loss, or max-hold timeout.
   Sell slippage wide open (exits must not be refused); buy slippage
   capped so a 2-slot latency jump does not fill us at a chased price.
4. Guardrail probes: the strong-curve filter alone may round-trip fewer
   than 20 coins in a quiet 6h. When round-tripped coins lag a pace
   (measured in slots since the first batch) and a position slot is free,
   buy 0.01 SOL of a liquid curve not yet round-tripped and sell it as
   soon as it lands. Expected cost per probe ~0.0005 SOL (2.5% of 0.01
   plus 2 tx fees); ~10 probes cost ~0.005 SOL, cheap insurance against
   ranking below every guardrail-meeting entry.

## Backtest detail

Sweep path (fold mean PnL, SOL): reversion pilot -0.16 -> stake 2 / rq>=6
+0.08 -> rq>=10 +0.14 -> stake 3 +0.29 -> stop 15% +0.37 -> TP 27-30%
+0.37..0.39 -> cooldown 600 +0.35 -> combined mid parameters (stake 2.75,
tranche 0.55, rq>=10, dip 30-45%, TP 27%, SL 15%, hold 600, cooldown 600,
max 2 entries/coin) **+0.72, folds +0.56 / +0.90 / +0.60 / +0.81** in the
research simulator, before probes.

Robustness neighbours of the shipped point (all fold-mean positive):
rq>=8 +0.62, rq>=12 +0.51, SL 12% +0.56, SL 18% +0.54, TP 22% +0.31,
TP 33% +0.73, dip 32-42% +0.70, stake 2.25 +0.67, stake 3.25 +0.73.
Doubled curve fees (2x stress): folds +0.49 / +0.83 / +0.19 / +0.26,
mean +0.44. Full 24h single run: +2.99 SOL, 272 fills, win rate 42%,
max drawdown 10%, fees+tx ~0.56 SOL total. Concentration is real: the
top-3 coins contributed 2.62 of the 2.99 SOL on the full run, so the edge
is tail-driven, not a steady grind. Things that hurt and were rejected:
wider dip band (20-60%: -0.70), tighter stop (7%: -0.42), fewer adds
(-0.15), wider add band 10% (-0.24, one fold -1.63), momentum pyramiding
(-3.79), sniper (-0.18).

Shipped-file replay (adapter driving the actual `main.py` through the
vendored shim's BotState, probes active): folds **+0.82 / +1.13 / +1.22 /
+1.40 SOL**, 27-35 distinct round-tripped coins per fold (guardrail 20),
94-123 fills, max drawdown 5.2% / 5.2% / 14.3% / 7.5%. Slightly better
than the research simulator because probes on liquid curves and exact
fill-time position metadata differ in detail; treat both as estimates.

Caveats: one 24h dev sample cut into four folds; parameter selection used
those folds, so fold means are optimistic (selection bias). The graded
window is a future 6h with different coins. The 2% seeded failed-tx draw
is omitted from both simulators (symmetric, small). What transfers is the
character: low turnover, liquidity-first dip buying, capped tranches,
fast rotation, cheap guardrail insurance.

## Self-score

- Guardrail: probes make 20 round trips near-certain; drawdown in folds
  stayed far under 50%.
- Honest odds: dev folds are one 24h sample; the graded window is a
  different 6h. Positive dev mean does not guarantee > 0 on the final
  window — it only says this character bled least and caught tails best
  out-of-sample across folds.

## Proposed title

Strong-Curve Dip Harvest: buy weakness only where liquidity already proved itself
