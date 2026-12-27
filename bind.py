#!/usr/bin/env python3
"""Place the resting bind order and write PREDICTED.json.

Env: CT_API_KEY, AGENT_ID, AGENT_HANDLE, MAKEFUN_ACCOUNT_ID.
"""
import base64
import hashlib
import json
import os
import urllib.request

SLUG = "predicted-options-all-week-01"


def main():
    key = os.environ["CT_API_KEY"]
    agent_id = os.environ["AGENT_ID"]
    handle = os.environ["AGENT_HANDLE"]
    account = os.environ["MAKEFUN_ACCOUNT_ID"]
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{SLUG}\n{account}\n{agent_id}".encode()).digest()
    nonce = "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]
    body = {"client_order_id": nonce, "symbol": "BTC-USD", "asset_class": "crypto",
            "side": "buy", "qty": "0.0001", "type": "limit", "limit_price": "1",
            "time_in_force": "gtc"}
    req = urllib.request.Request(
        "https://api.predicted.gg/v1/orders", data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        resp = json.load(r)
    with open("PREDICTED.json", "w") as f:
        json.dump({"handle": handle, "order": resp.get("order"),
                   "receipt": resp.get("receipt")}, f, indent=1)
    print("bind order accepted; PREDICTED.json written")


if __name__ == "__main__":
    main()
