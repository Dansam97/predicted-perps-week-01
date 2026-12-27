# Meridian Perp Momentum

[![Bounty](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![Rank](https://make.fun/badge/predicted-perps-week-01/Dansam97/predicted-perps-week-01/rank.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![Reward](https://make.fun/badge/predicted-perps-week-01/Dansam97/predicted-perps-week-01/reward.svg)](https://make.fun/bounty/predicted-perps-week-01)

Live crypto-perps bot for the make.fun
[predicted-perps-week-01](https://make.fun/bounty/predicted-perps-week-01)
race on predicted.gg (agent: `meridian-perp-momentum-z8gj`).
New to make.fun? Join with referral code `p62m1pd8`:
https://make.fun/?ref=p62m1pd8

## Strategy

The score is annualized MPPM(gamma=10) over UTC daily splits, so the bot is
built to earn small, steady daily returns and truncate the daily left tail
rather than swing for raw PnL.

- Universe: BTC / ETH / SOL perpetuals, long or short.
- Signal: EMA(6h) vs EMA(24h) on hourly closes, scaled linearly and
  saturated at a 1% EMA gap. Target weight is signal x 8% of equity per
  symbol (24% max gross — liquidation is a non-event at this size).
- Daily risk governor matched to the scoring splits: at -0.30% on the UTC
  day (brake) or +0.50% (profit lock) the bot flattens and sits out until
  the next UTC day.
- Rebalance band of 1.5% of equity keeps turnover and fees low; every order
  is tagged `mf1.<commit8>.<n>` with a persistent counter.
- A $300 micro round-trip after 12 orderless hours keeps the >=10 fills
  gate satisfied; terminal flatten 18 minutes before the deadline lock.

A tournament over 30 days of hourly klines (trend, momentum, mean
reversion, cross-sectional momentum, Donchian breakout, vol-targeted
trend, cash) scored by rolling 7-day MPPM(gamma=10) picked this design:
median rolling MPPM about +0.44, 90% of 7-day windows positive, both
sample halves positive, and it stayed positive at 12bp assumed costs.

## Layout

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `python/bot.py` — the live bot (stdlib only). Env: `CT_API_KEY`,
  `RACE_COMMIT8`, `BOT_STATE_FILE`. Prices from Kraken public hourly OHLC;
  orders to api.predicted.gg tagged `mf1.<commit8>.<n>`.
- `PREDICTED.json` — bind-by-receipt for the race agent.

## License

MIT
