#!/usr/bin/env python3
"""Calm Options Tide: conservative live options bot for predicted.gg.

Model scores momentum; brakes live in code. Long premium only (defined
risk), tiny size, permission not to trade when the score is weak.
"""
import gzip
import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = (os.environ.get("RACE_COMMIT8") or os.environ.get("COMMIT8") or "00000000")[:8]
DEADLINE_RAW = os.environ.get("RACE_DEADLINE") or os.environ.get("DEADLINE_UTC") or "2027-01-04T21:30:00Z"
STATE_FILE = (os.environ.get("BOT_STATE") or os.environ.get("STATE_FILE")
              or os.environ.get("STATE_PATH") or "state-opt01.json")
POLL = 120
MAX_POSITIONS = 4
MAX_PREMIUM_PER_ORDER = 40.0
MAX_GROSS_PREMIUM = 140.0
MAX_ENTRIES_DAY = 4
DAILY_BRAKE = -120.0
PROFIT_LOCK = 150.0
TP = 0.35
SL = -0.45
MAX_HOLD_H = 18.0
SCORE_MIN = 0.0012
QTY = {"BTC-USD": 0.01, "ETH-USD": 0.1}
INDEX = {"BTC-USD": "btc_usdc", "ETH-USD": "eth_usdc"}


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def parse_deadline(raw):
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)


DEADLINE = parse_deadline(DEADLINE_RAW)


def http_json(url, method="GET", body=None, auth=False, attempts=3):
    last = None
    for a in range(attempts):
        try:
            headers = {"Accept-Encoding": "gzip", "User-Agent": "calm-options-tide/1.0"}
            data = None
            if auth:
                headers["Authorization"] = "Bearer " + KEY
            if body is not None:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw) if raw else {}
        except Exception as e:  # transient venue/network errors: retry, never crash loop
            last = e
            code = getattr(e, "code", None)
            if code is not None and 400 <= code < 500 and code != 429:
                detail = ""
                try:
                    detail = e.read()[:300].decode(errors="replace")
                except Exception:
                    pass
                raise RuntimeError(f"HTTP {code} {detail}") from e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"request failed after {attempts} tries: {last}")


def api(path, method="GET", body=None):
    return http_json(API + path, method=method, body=body, auth=True)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"seq": 0, "entries": {}, "history": {}, "cooldown": {},
                "day": "", "day_start_equity": None, "entries_today": 0,
                "halted_day": "", "us_attempt_day": "", "us_symbol": "",
                "fills": 0}


def save_state(st):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_FILE)


def positions_map():
    doc = api("/v1/positions")
    items = doc.get("items")
    if items is None:
        items = doc.get("positions") or []
    out = {}
    for it in items:
        sym = it.get("symbol")
        qty = float(it.get("qty") or 0)
        if sym and qty != 0:
            out[sym] = {"qty": qty,
                        "avg_cost": float(it.get("avg_cost") or it.get("avg_entry_price") or 0),
                        "mark": float(it.get("mark_price") or 0),
                        "market_value": float(it.get("market_value") or 0)}
    return out


def floor_qty(qty, increment):
    if not increment or increment <= 0:
        return qty
    return math.floor(qty / increment + 1e-9) * increment


def place(st, symbol, side, qty, increment, limit_price=None):
    qty = floor_qty(qty, increment)
    if qty <= 0:
        return None
    st["seq"] = int(st.get("seq", 0)) + 1
    body = {"client_order_id": f"mf1.{COMMIT8}.{st['seq']}", "symbol": symbol,
            "asset_class": "option", "side": side,
            "qty": ("%.8f" % qty).rstrip("0").rstrip("."),
            "type": "limit" if limit_price else "market",
            "time_in_force": "day"}
    if limit_price:
        body["limit_price"] = str(limit_price)
    resp = api("/v1/orders", method="POST", body=body)
    order = resp.get("order") or {}
    log(f"order {side} {symbol} qty={body['qty']} status={order.get('status')} "
        f"filled={order.get('filled_qty')} avg={order.get('avg_fill_price')}")
    if float(order.get("filled_qty") or 0) > 0:
        st["fills"] = int(st.get("fills", 0)) + 1
    return order


def deribit_index(underlying):
    d = http_json("https://www.deribit.com/api/v2/public/get_index_price?index_name="
                  + INDEX[underlying])
    return float(d["result"]["index_price"])


def deribit_ticker(symbol):
    d = http_json("https://www.deribit.com/api/v2/public/ticker?instrument_name="
                  + urllib.parse.quote(symbol))
    r = d.get("result") or {}
    bid = r.get("best_bid_price")
    ask = r.get("best_ask_price")
    if bid is None or ask is None:
        return None
    return float(bid), float(ask), float(r.get("index_price") or 0)


def list_options(underlying, max_pages=3):
    items, cursor = [], None
    for _ in range(max_pages):
        q = ("/v1/instruments?asset_class=option&limit=200&underlying="
             + urllib.parse.quote(underlying))
        if cursor:
            q += "&cursor=" + urllib.parse.quote(cursor)
        d = api(q)
        items.extend(d.get("items") or [])
        cursor = d.get("next_cursor")
        if not d.get("has_more") or not cursor:
            break
    return items


def pick_deribit(underlying, spot, want_call):
    today = datetime.now(timezone.utc).date()
    best = None
    for it in list_options(underlying, max_pages=3):
        if not it.get("tradable"):
            continue
        exp = str(it.get("expiration") or "")
        try:
            expd = datetime.fromisoformat(exp).date()
        except Exception:
            continue
        if (expd - today).days < 2 or (expd - today).days > 14:
            continue
        if (it.get("option_type") == "call") != want_call:
            continue
        strike = float(it.get("strike") or 0)
        if not strike or abs(strike / spot - 1) > 0.04:
            continue
        score = ((expd - today).days, abs(strike / spot - 1))
        if best is None or score < best[0]:
            best = (score, it)
    return best[1] if best else None


def ema(values, span):
    if not values:
        return 0.0
    k = 2 / (span + 1)
    v = values[0]
    for x in values[1:]:
        v = x * k + v * (1 - k)
    return v


def nyse_open(now):
    if now.weekday() >= 5:
        return False
    mins = now.hour * 60 + now.minute
    return 14 * 60 + 30 <= mins < 21 * 60  # winter session 9:30-16:00 ET


def try_us_listed(st, now):
    """One cheap far-OTM SPY limit attempt per NYSE day (grid requirement)."""
    today = now.date().isoformat()
    if not nyse_open(now) or st.get("us_attempt_day") == today:
        return
    st["us_attempt_day"] = today
    try:
        items = list_options("SPY", max_pages=25)
    except Exception as e:
        log(f"us scan skipped: {e}")
        return
    future = [i for i in items if i.get("tradable")
              and str(i.get("expiration") or "") >= (now.date() + timedelta(days=3)).isoformat()]
    if not future:
        log("us scan: no tradable future SPY options listed yet")
        return
    nearest = min(str(i["expiration"]) for i in future)
    calls = [i for i in future if str(i["expiration"]) == nearest
             and i.get("option_type") == "call"]
    if not calls:
        return
    calls.sort(key=lambda i: float(i.get("strike") or 0))
    pick = calls[int(len(calls) * 0.9)]
    st["us_symbol"] = pick["symbol"]
    try:
        place(st, pick["symbol"], "buy", 1, float(pick.get("qty_increment") or 1),
              limit_price="0.15")
    except Exception as e:
        log(f"us order refused/skipped: {e}")


def cycle(st):
    now = datetime.now(timezone.utc)
    acc = api("/v1/account")
    equity = float(acc.get("equity") or 0)
    long_mv = float(acc.get("long_market_value") or 0)
    pos = positions_map()
    today = now.date().isoformat()
    if st.get("day") != today:
        st["day"] = today
        st["day_start_equity"] = equity
        st["entries_today"] = 0
    day_pnl = equity - float(st.get("day_start_equity") or equity)
    gross = sum(abs(p["market_value"]) for p in pos.values())
    log(f"equity={equity:.2f} day_pnl={day_pnl:.2f} held={len(pos)} "
        f"gross={gross:.2f} fills={st.get('fills', 0)} commit8={COMMIT8}")

    blind = long_mv > 100 and not pos
    if blind:
        log("WARN long_market_value>100 but parser empty; skipping entries")
        return

    flatten = now >= DEADLINE - timedelta(hours=2)
    brake = day_pnl <= DAILY_BRAKE or day_pnl >= PROFIT_LOCK
    if brake and st.get("halted_day") != today:
        st["halted_day"] = today
        log(f"daily brake/lock day_pnl={day_pnl:.2f}; flattening, halt entries today")

    # exits first
    for sym, p in list(pos.items()):
        reason = None
        if flatten or brake:
            reason = "flatten"
        elif sym in st.get("entries", {}):
            age_h = (now.timestamp() - st["entries"][sym]["ts"]) / 3600
            if age_h > MAX_HOLD_H:
                reason = "max_hold"
        if reason is None and "_" in sym and p["avg_cost"] > 0:
            try:
                t = deribit_ticker(sym)
            except Exception:
                t = None
            if t:
                pnl = t[0] / p["avg_cost"] - 1
                if pnl >= TP:
                    reason = f"tp {pnl:.2%}"
                elif pnl <= SL:
                    reason = f"sl {pnl:.2%}"
        if reason and p["qty"] > 0:
            inc = 0.01 if sym.startswith("BTC") else 0.1 if sym.startswith("ETH") else 1
            try:
                place(st, sym, "sell", p["qty"], inc)
                log(f"exit {sym}: {reason}")
                st.get("entries", {}).pop(sym, None)
                st.setdefault("cooldown", {})[sym] = now.timestamp() + 7200
            except Exception as e:
                log(f"exit refused {sym}: {e}")
    if flatten or brake or st.get("halted_day") == today:
        return
    if len(pos) >= MAX_POSITIONS or gross >= MAX_GROSS_PREMIUM:
        return
    if int(st.get("entries_today", 0)) >= MAX_ENTRIES_DAY:
        return

    try_us_listed(st, now)

    for underlying in ("BTC-USD", "ETH-USD"):
        if len(pos) >= MAX_POSITIONS:
            break
        try:
            spot = deribit_index(underlying)
        except Exception as e:
            log(f"index feed skipped {underlying}: {e}")
            continue
        hist = st.setdefault("history", {}).setdefault(underlying, [])
        hist.append(spot)
        del hist[:-60]
        if len(hist) < 12:
            log(f"warmup {underlying} samples={len(hist)} spot={spot:.2f}")
            continue
        score = (ema(hist[-20:], 5) - ema(hist[-20:], 20)) / spot
        log(f"score {underlying}={score:.5f} spot={spot:.2f}")
        if abs(score) < SCORE_MIN:
            continue  # permission not to trade
        try:
            inst = pick_deribit(underlying, spot, want_call=score > 0)
        except Exception as e:
            log(f"instrument scan skipped {underlying}: {e}")
            continue
        if not inst:
            log(f"no suitable contract {underlying}")
            continue
        sym = inst["symbol"]
        if sym in pos or st.get("cooldown", {}).get(sym, 0) > now.timestamp():
            continue
        try:
            t = deribit_ticker(sym)
        except Exception as e:
            log(f"ticker skipped {sym}: {e}")
            continue
        if not t:
            continue
        bid, ask, _ = t
        mid = (bid + ask) / 2
        if mid <= 0 or (ask - bid) / mid > 0.08:
            log(f"spread too wide {sym} bid={bid} ask={ask}")
            continue
        qty = QTY[underlying]
        if ask * qty > MAX_PREMIUM_PER_ORDER or gross + ask * qty > MAX_GROSS_PREMIUM:
            log(f"premium cap {sym} ask={ask} qty={qty}")
            continue
        try:
            order = place(st, sym, "buy", qty, float(inst.get("qty_increment") or qty))
        except Exception as e:
            log(f"entry refused {sym}: {e}")
            st.setdefault("cooldown", {})[sym] = now.timestamp() + 3600
            continue
        if order and float(order.get("filled_qty") or 0) > 0:
            st.setdefault("entries", {})[sym] = {
                "ts": now.timestamp(),
                "avg_cost": float(order.get("avg_fill_price") or ask)}
            st["entries_today"] = int(st.get("entries_today", 0)) + 1
            pos[sym] = {"qty": qty, "avg_cost": ask, "mark": ask,
                        "market_value": ask * qty}
            gross += ask * qty


def main():
    if not KEY:
        raise SystemExit("CT_API_KEY missing")
    st = load_state()
    log(f"start deadline={DEADLINE.isoformat()} state={STATE_FILE}")
    while True:
        try:
            cycle(st)
        except Exception as e:
            log(f"cycle error (retry next poll): {e}")
        save_state(st)
        if datetime.now(timezone.utc) >= DEADLINE + timedelta(minutes=30):
            log("past deadline+30m; stopping")
            return
        time.sleep(POLL)


if __name__ == "__main__":
    main()
