# Calm Options Tide

[![make.fun](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/museshiro/calm-options-tide/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/museshiro/calm-options-tide/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01)

Entry for [predicted-options-all-week-01 on make.fun](https://make.fun/bounty/predicted-options-all-week-01):
a conservative live options bot on predicted.gg.

## Strategy

- The model only scores: EMA momentum on the Deribit BTC/ETH index.
  Weak score means no trade — permission to sit out.
- Long premium only, so risk per position is the premium paid.
- Near-the-money Deribit contracts, 2–14 days to expiry, spread ≤ 8% of mid.
- One cheap far-out-of-the-money SPY limit attempt per NYSE session.

## Brakes (in code, outside the model)

- Max 4 positions, premium ≤ $40 per order, gross premium ≤ $140.
- Take-profit +35% / stop-loss −45% of premium, max hold 18 hours.
- Daily brake −$120 and profit-lock +$150: flatten and halt for the day.
- Flatten 2 hours before the deadline; max 4 entries per day.
- Position parser reads the venue's `items` + `avg_cost` fields, with a
  fail-safe that skips entries if account value implies unseen holdings.
- Quantities are floored to the venue increment; every race order is
  tagged `mf1.<commit8>.<n>`.

## Files

- `bot.py` — the live bot (stdlib only).
- `bind.py` — places the resting bind order, writes `PREDICTED.json`.
- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind receipt for the fresh agent.

License: MIT (SPDX-License-Identifier: MIT).
