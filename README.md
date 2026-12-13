# Pump Sprint — Selective Momentum Breakout

[![make.fun · u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/benzplay/makefun-pump-sprint-sharpest-6h/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/benzplay/makefun-pump-sprint-sharpest-6h/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Entry for the make.fun bounty **Pump.fun Paper Sprint: Sharpest 6h Trader
Wins** (paper money only, 10 SOL, ranked on net PnL after fees; deadline
2026-12-14T14:30:00Z). Bounty:
https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe

## Strategy

Selective, low-churn momentum breakout — the opposite of dip-buying:

- **Established coins only**: at least 1.5 SOL of real quote reserve, at
  least 18 distinct buyers seen, and either ~6 minutes old or already trading
  when the window opened.
- **Live breakout gate**: in the current ~5-minute flow window, at least 10
  trades from at least 6 distinct buyers, at least 65% of SOL volume on the
  buy side, at least 0.35 SOL of net buying, and the real reserve up at
  least 6% across the window.
- **Sizing**: 0.05 SOL base ticket, up to 0.20 SOL on the strongest signals,
  always inside the harness cap of 1% of real reserve; at most 5 open
  positions; never the same mint twice.
- **Mechanical exits that let winners run**: sell half at +30%, hard stop at
  -15%, trailing exit after a +15% peak retraces 10%, plus stall and
  maximum-hold time stops.
- **Guardrail filler**: if the pace toward 24 distinct round-trip coins falls
  behind schedule, minimum-size (0.011–0.02 SOL) entries in established,
  buy-leaning coins with tighter exits keep the 20-coin bar covered. New
  entries shrink late in the window.

## Run

Python 3.13, standard library only. The grader runs it as
`python3 -P -s main.py`; locally:

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It speaks the `agent-fun/replay/v2` protocol on stdin/stdout via the vendored
shim in `vendor/makefun_bot.py`. Deterministic: no clock, no environment, no
randomness.

MIT license (see `LICENSE`).
