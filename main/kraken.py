"""Kraken public market data: candles, executed trades, order book.

Free, no API key. Real EUR/USD etc. with pending orders and
buy/sell-tagged trades for footprint analysis.
"""
from __future__ import annotations
import json, urllib.request
from strategy.base import Candle

BASE = "https://api.kraken.com/0/public"

def _get(path: str) -> dict:
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "iqbot"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    if data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data["result"]

def _pair(symbol: str) -> str:
    return symbol.replace("-OTC", "").replace("-OP", "").replace("/", "")

def candles(symbol: str, size_seconds: int = 60, count: int = 100) -> list[Candle]:
    interval = max(1, size_seconds // 60)
    result = _get(f"/OHLC?pair={_pair(symbol)}&interval={interval}")
    rows = next(v for k, v in result.items() if k != "last")
    return [Candle(float(r[0]), float(r[1]), float(r[2]), float(r[3]),
                   float(r[4]), float(r[6])) for r in rows[-count:]]

def trades(symbol: str) -> list[dict]:
    result = _get(f"/Trades?pair={_pair(symbol)}")
    rows = next(v for k, v in result.items() if k != "last")
    return [{"price": float(r[0]), "volume": float(r[1]), "time": float(r[2]),
             "side": r[3]} for r in rows]  # side b=buy s=sell

def order_book(symbol: str, count: int = 100) -> dict:
    result = _get(f"/Depth?pair={_pair(symbol)}&count={count}")
    book = next(iter(result.values()))
    return {"asks": [(float(a[0]), float(a[1])) for a in book["asks"]],
            "bids": [(float(b[0]), float(b[1])) for b in book["bids"]]}
