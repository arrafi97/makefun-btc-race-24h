# BTC 24h Race — Slow Trend Bot for cbBTC/USDC

[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/arrafi97/makefun-btc-race-24h/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/arrafi97/makefun-btc-race-24h/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

Entry for the make.fun bounty [Race a BTC trading bot live for 24 hours](https://make.fun/bounty/btc-race-24h-20261130-0200): one program, `main.py` (Python 3.13, stdlib only), that trades Coinbase Wrapped BTC (cbBTC) vs USDC minute by minute on a replay of on-chain prices. Starts with $1,000 paper USDC; orders fill at the next bar's open with a 4 bps fee, 2 bps slippage, and the order's own price impact on the pool.

## Strategy

One slow trend-following strategy for both the dev window and the live race window (both are 24 hours / 1,440 bars):

- **Core:** EMA(30)/EMA(90) on closes, SMA-seeded. Enter all-in ($1,000) on a fresh cross-up while the 240-bar regime is between +20 and +150 bps — a confirmed uptrend that is not already extended.
- **Exit:** 120 bps trailing stop from the peak close since entry, a 150-bar time stop, or the 240-bar regime falling below −40 bps. No cross-down exit: 1-minute EMA crosses whipsaw and each exit costs a full round trip (~26 bps).
- **Guardrails:** an 8% equity drawdown guard flattens and pauses for 60 bars; a 30-bar cooldown after every exit; a late floor buys a single $120 tranche after bar 1320 if no trade has landed yet (so the entry still clears the race's 1-trade guardrail on a quiet window).

## Results (local grading)

| Window | Net PnL | Trades | Max drawdown |
|---|---|---|---|
| Dev 24h (frozen, kit grade-local) | **+$13.14** | 6 | 1.14% |
| Dev at 2x fees | +$10.72 | 6 | — |
| Out-of-sample (a different 24h window) | +$12.31 | 3 | 0.84% |

The dev gate (net PnL > $0) is passed with margin, and the same slow-trend parameters also make money on a different 24-hour window — fast EMA variants did not, so the slow core is the one that transfers. The race is decided on unseen data, so the design is deliberately defensive: few round trips, a tight trailing stop, and a worst 4-hour block of −$1.88 on the dev window. Deterministic: two runs on the same data produce byte-identical action logs.

## Files

- `main.py` — the bot (stdlib only, no clock/network/file reads outside the repo).
- `vendor/makefun_bars.py` — the bounty kit's protocol shim, vendored byte-for-byte.

## License

MIT — see [LICENSE](LICENSE).
