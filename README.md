# Strong-Curve Dip Harvest

[![make.fun bounty](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)
[![rank](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280/vedreal/clean-pump-dec25-01/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)
[![reward](https://make.fun/badge/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280/vedreal/clean-pump-dec25-01/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-pump-fun-6h-paper-trading-02211280)

A deterministic paper-trading bot for the make.fun Pump.fun 6-hour replay
benchmark. It buys weakness only on bonding curves that already proved
liquidity (large real SOL reserve, a real dip from a liquid high, buyers
stepping back in), tranches in under the 1%-of-reserve order cap, takes a
modest rebound, cuts a further slide, and rotates. Cheap 0.01 SOL probes
on liquid curves keep the 20-coin round-trip guardrail satisfied in quiet
windows.

`main.py` is the entrypoint (Python 3.13, standard library only) using the
kit's vendored shim in `vendor/makefun_bot.py`. Strategy rationale,
backtest folds and parameter robustness are in `NOTES.md`. Paper money
only; no network, no clock, no randomness.
