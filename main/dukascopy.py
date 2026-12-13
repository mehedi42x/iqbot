"""Dukascopy free historical tick data for footprint backtest."""
from __future__ import annotations
import json, urllib.request
from datetime import datetime, timezone

def ticks(symbol: str, day: datetime) -> list[dict]:
    pair = symbol.replace("-OTC", "").replace("-OP", "")
    url = (f"https://jetta.dukascopy.com/v1/ticks/{pair}/"
           f"{day.year}/{day.month:02d}/{day.day:02d}/00")
    req = urllib.request.Request(url, headers={"User-Agent": "iqbot"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    return data if isinstance(data, list) else []
