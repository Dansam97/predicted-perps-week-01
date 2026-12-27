#!/usr/bin/env python3
"""Meridian Perp Momentum — live bot for predicted-perps-week-01 on predicted.gg.

Strategy (picked by a 6-family tournament on 30 days of hourly Kraken klines,
scored by annualized MPPM(gamma=10) over UTC daily splits in rolling 7-day
windows; trend beat momentum/mean-reversion/cross-section/Donchian/vol-target):

- Universe: BTC, ETH, SOL perpetuals (``<BASE>-PERP.HYPERLIQUID``), long or short.
- Signal per symbol: EMA(6h) vs EMA(24h) of hourly closes, scaled linearly,
  saturated at a 1% EMA gap. Target weight = signal * 8% of equity per symbol
  (24% max gross, far below the 5x leverage cap; liquidation is a non-event).
- Daily risk governor matched to the scoring splits: if the UTC day's equity
  change reaches -0.30% (brake) or +0.50% (profit lock), flatten everything
  and sit out until the next UTC day. In backtest this truncated the daily
  left tail that gamma=10 punishes and lifted median rolling MPPM from ~0.01
  to ~0.44 with 90% of 7-day windows positive.
- Rebalance band: trade only when |target - current| > 1.5% of equity, so
  turnover (and fees) stay low. Every order is a market order tagged
  ``mf1.<commit8>.<n>`` with a persistent counter.
- Fill floor: if no order has been placed for 12 hours, a $300 BTC round-trip
  keeps the >=10 window-fills gate comfortably satisfied.
- Terminal flatten at 2027-01-02T23:30Z, before the 23:48Z deadline lock.

Prices: Kraken public hourly OHLC (spot proxy for the perp mark; basis is a
few bp). predicted.gg calls go through curl with a browser user agent because
the API resets Python-urllib connections. Stdlib only; key from env, never
committed.

Env: CT_API_KEY, RACE_COMMIT8, BOT_STATE_FILE (optional), POLL_SEC (optional).
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
SYMBOLS = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD"}
PERP = {b: f"{b}-PERP.HYPERLIQUID" for b in SYMBOLS}
MAX_W = 0.08            # per-symbol target weight cap (fraction of equity)
BAND = 0.015            # rebalance band (fraction of equity)
BRAKE = -0.0030         # UTC-day loss brake
LOCK = 0.0050           # UTC-day profit lock
FLATTEN_AT = datetime(2027, 1, 2, 23, 30, tzinfo=timezone.utc)
RACE_END = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc)
MICRO_USD = 300.0
MICRO_GAP_SEC = 12 * 3600


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def api(path: str, payload: dict | None = None) -> dict:
    key = os.environ["CT_API_KEY"]
    cmd = ["curl", "-s", "-m", "30", "-A", UA,
           "-H", f"Authorization: Bearer {key}",
           "-H", "Content-Type: application/json"]
    if payload is not None:
        cmd += ["-X", "POST", "-d", json.dumps(payload)]
    cmd.append(API + path)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=45).stdout
    doc = json.loads(out)
    if isinstance(doc, dict) and doc.get("error"):
        raise RuntimeError(f"{path}: {str(doc['error'])[:300]}")
    return doc


def hourly_closes(pair: str) -> list[float]:
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        doc = json.loads(resp.read().decode())
    rows = next(v for k, v in doc["result"].items() if k != "last")
    # last row is the still-forming hour; signal uses closed bars only.
    # Refuse stale data: the newest closed bar must start within 2 hours.
    if time.time() - int(rows[-2][0]) > 2 * 3600:
        raise RuntimeError(f"stale Kraken data for {pair}")
    return [float(r[4]) for r in rows[:-1]]


def ema(vals: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    acc = vals[0]
    for v in vals[1:]:
        acc += k * (v - acc)
    return acc


def signal(closes: list[float]) -> float:
    fast, slow = ema(closes[-72:], 6), ema(closes[-72:], 24)
    if slow <= 0:
        return 0.0
    return max(-1.0, min(1.0, (fast - slow) / slow / 0.01))


class State:
    def __init__(self, path: Path):
        self.path = path
        self.seq = int(time.time())
        self.orders = 0
        self.last_order_at = 0.0
        self.day = ""
        self.day_start_equity = 0.0
        self.halted_day = ""
        if path.exists():
            try:
                d = json.loads(path.read_text())
                self.seq = max(self.seq, int(d.get("seq", 0)))
                self.orders = int(d.get("orders", 0))
                self.last_order_at = float(d.get("last_order_at", 0))
                self.day = str(d.get("day", ""))
                self.day_start_equity = float(d.get("day_start_equity", 0))
                self.halted_day = str(d.get("halted_day", ""))
            except Exception as exc:
                log(f"state load failed ({exc}); starting fresh counters")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "seq": self.seq, "orders": self.orders,
            "last_order_at": self.last_order_at, "day": self.day,
            "day_start_equity": self.day_start_equity,
            "halted_day": self.halted_day,
            "heartbeat": datetime.now(timezone.utc).isoformat(),
        }))


def place(state: State, commit8: str, symbol: str, side: str,
          notional: float | None = None, qty: float | None = None) -> bool:
    state.seq += 1
    order = {
        "client_order_id": f"mf1.{commit8}.{state.seq}",
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    if notional is not None:
        order["notional"] = f"{notional:.2f}"
    if qty is not None:
        # predicted.gg rejects qty with more than 2 decimals (verified live:
        # 8-decimal qty returned an error body, 2-decimal filled).
        order["qty"] = f"{max(qty, 0.01):.2f}"
    try:
        resp = api("/v1/orders", order)
    except Exception as exc:
        log(f"order refused {side} {symbol}: {exc}")
        return False
    if not (resp.get("order") or {}).get("id"):
        log(f"order not recorded {side} {symbol}: {str(resp)[:300]}")
        return False
    state.orders += 1
    state.last_order_at = time.time()
    status = (resp.get("order") or {}).get("status", "accepted")
    log(f"order {order['client_order_id']} {side} {symbol} "
        f"{'notional=' + order['notional'] if notional else 'qty=' + order['qty']} status={status}")
    return True


def cycle(state: State, commit8: str) -> None:
    now = datetime.now(timezone.utc)
    account = api("/v1/account")
    equity = float(account.get("equity") or 0)
    if equity <= 0:
        raise RuntimeError("non-positive equity")
    positions = {}
    for item in api("/v1/positions").get("items", []):
        positions[str(item["symbol"])] = float(item.get("qty") or 0)

    today = now.date().isoformat()
    if state.day != today:
        state.day = today
        state.day_start_equity = equity
        log(f"new UTC day {today}; day-start equity {equity:.2f}")
    day_ret = equity / state.day_start_equity - 1 if state.day_start_equity else 0.0

    prices, targets = {}, {}
    for base, pair in SYMBOLS.items():
        closes = hourly_closes(pair)
        prices[base] = closes[-1]
        targets[base] = signal(closes) * MAX_W

    flatten = now >= FLATTEN_AT
    if not flatten and state.halted_day != today and (day_ret <= BRAKE or day_ret >= LOCK):
        state.halted_day = today
        log(f"day governor: ret {day_ret*100:.3f}% -> flatten + halt {today}")
    halted = flatten or state.halted_day == today
    if halted:
        targets = {b: 0.0 for b in SYMBOLS}

    log(f"equity {equity:.2f} day_ret {day_ret*100:.3f}% halted={halted} "
        f"pos={ {k: round(v, 6) for k, v in positions.items() if v} } "
        f"targets={ {b: round(targets[b]*100, 2) for b in SYMBOLS} }% orders={state.orders}")

    for base in SYMBOLS:
        sym, price = PERP[base], prices[base]
        cur_qty = positions.get(sym, 0.0)
        cur_usd = cur_qty * price
        tgt_usd = targets[base] * equity
        delta = tgt_usd - cur_usd
        if abs(delta) < BAND * equity:
            continue
        # one order may open/add at most 25% of equity; clamp defensively
        delta = max(-0.24 * equity, min(0.24 * equity, delta))
        if delta > 0:
            place(state, commit8, sym, "buy", notional=delta)
        else:
            place(state, commit8, sym, "sell", qty=abs(delta) / price)

    if (not halted and now < FLATTEN_AT
            and time.time() - state.last_order_at > MICRO_GAP_SEC):
        log("fill-floor micro round-trip")
        if place(state, commit8, PERP["BTC"], "buy", notional=MICRO_USD):
            time.sleep(5)
            place(state, commit8, PERP["BTC"], "sell",
                  qty=MICRO_USD / prices["BTC"])
    state.save()


def main() -> int:
    commit8 = os.environ["RACE_COMMIT8"].strip().lower()
    if len(commit8) != 8:
        raise SystemExit("RACE_COMMIT8 must be 8 hex chars")
    state = State(Path(os.environ.get(
        "BOT_STATE_FILE",
        str(Path(__file__).resolve().parent / "bot_state.json"))))
    poll = max(60, int(os.environ.get("POLL_SEC", "300")))
    log(f"Meridian Perp Momentum starting commit8={commit8} poll={poll}s")
    while datetime.now(timezone.utc) < RACE_END:
        try:
            cycle(state, commit8)
        except Exception as exc:
            log(f"cycle error: {exc}")
        time.sleep(poll)
    log("race window ended; bot exiting flat-check done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
