"""Dynamic asset catalog.

Asset/active IDs are discovered from the server's initialization payload
at runtime and cached to ``data/assets.json``.  There is deliberately NO
hardcoded ID table treated as truth: IDs, payouts and schedules change,
and a stale table silently places orders on the wrong instrument.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

# Intentionally empty.  If a future verified seed is ever added it must be
# labelled unverified and always overridden by the live catalog.
FALLBACK_SEED: dict[str, int] = {}


def normalize_symbol(symbol: str) -> str:
    """EUR/USD, eur-usd, EURUSD -> EURUSD ; EURUSD-OTC stays EURUSD-OTC."""
    text = symbol.strip().upper().replace("/", "").replace(" ", "")
    text = text.replace("_", "-")
    if text.endswith("OTC") and not text.endswith("-OTC"):
        text = text[:-3] + "-OTC"
    return text


@dataclass
class Asset:
    active_id: int
    symbol: str
    name: str = ""
    payout_percent: Optional[float] = None
    is_open: bool = False
    option_types: list[str] = field(default_factory=list)
    raw_schedule: Any = None

    @property
    def normalized(self) -> str:
        return normalize_symbol(self.symbol)


def _payout_from(node: dict[str, Any]) -> Optional[float]:
    # Common shapes: {"profit": {"commission": 20}} -> payout 80%,
    # or explicit profit_percent / payout fields.  All unverified.
    for key in ("payout_percent", "profit_percent", "payout"):
        value = node.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    profit = node.get("profit")
    if isinstance(profit, dict):
        commission = profit.get("commission")
        if isinstance(commission, (int, float)):
            return 100.0 - float(commission)
        for key in ("percent", "value"):
            value = profit.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    return None


def _is_open(node: dict[str, Any]) -> bool:
    if isinstance(node.get("is_open"), bool):
        return node["is_open"]
    if isinstance(node.get("enabled"), bool) and node.get("schedule") is None:
        return bool(node["enabled"])
    schedule = node.get("schedule")
    if isinstance(schedule, dict):
        # e.g. {"open": [[start, end], ...]} - presence of windows only
        # proves it trades sometime; exact "open now" needs server time,
        # so be conservative and require an explicit flag when available.
        if isinstance(schedule.get("is_open"), bool):
            return schedule["is_open"]
    return bool(node.get("enabled", False))


def _looks_like_asset(node: dict[str, Any]) -> bool:
    has_id = any(isinstance(node.get(k), int) for k in ("id", "active_id"))
    has_name = any(isinstance(node.get(k), str) and node[k] for k in ("name", "symbol"))
    return has_id and has_name


def _asset_from_node(node: dict[str, Any], option_type: str = "") -> Asset:
    active_id = node.get("active_id", node.get("id"))
    symbol = str(node.get("symbol") or node.get("name") or "")
    # Names sometimes arrive like "front.EURUSD" - keep the tail.
    if "." in symbol and not re.search(r"\d", symbol.split(".")[-1]):
        symbol = symbol.split(".")[-1]
    return Asset(
        active_id=int(active_id),
        symbol=normalize_symbol(symbol),
        name=str(node.get("name") or symbol),
        payout_percent=_payout_from(node),
        is_open=_is_open(node),
        option_types=[option_type] if option_type else [],
        raw_schedule=node.get("schedule"),
    )


def parse_catalog(payload: Any) -> list[Asset]:
    """Walk an initialization payload and collect every asset-looking node.

    Handles the common shapes: actives as dict keyed by id, as list, nested
    under binary/turbo/digital sections.  Duplicates merge option types.
    """
    found: dict[tuple[int, str], Asset] = {}

    def visit(node: Any, option_type: str = "") -> None:
        if isinstance(node, dict):
            section = option_type
            for key in ("binary", "turbo", "digital", "blitz"):
                if key in node and isinstance(node[key], (dict, list)):
                    visit(node[key], key)
            if _looks_like_asset(node):
                asset = _asset_from_node(node, section)
                key = (asset.active_id, asset.symbol)
                if key in found:
                    existing = found[key]
                    for ot in asset.option_types:
                        if ot not in existing.option_types:
                            existing.option_types.append(ot)
                    if existing.payout_percent is None:
                        existing.payout_percent = asset.payout_percent
                    existing.is_open = existing.is_open or asset.is_open
                else:
                    found[key] = asset
            for value in node.values():
                if isinstance(value, (dict, list)):
                    visit(value, section)
        elif isinstance(node, list):
            for item in node:
                visit(item, option_type)

    visit(payload)
    return sorted(found.values(), key=lambda a: (a.symbol, a.active_id))


class AssetCatalog:
    def __init__(self, assets: Iterable[Asset] = ()): 
        self.assets = list(assets)

    def __len__(self) -> int:
        return len(self.assets)

    def lookup(self, symbol: str) -> Optional[Asset]:
        wanted = normalize_symbol(symbol)
        for asset in self.assets:
            if asset.normalized == wanted:
                return asset
        # EURUSD requested but only EURUSD-OTC listed (or vice versa):
        # do NOT silently substitute - OTC is a different instrument.
        return None

    def require(self, symbol: str) -> Asset:
        asset = self.lookup(symbol)
        if asset is None:
            known = ", ".join(a.symbol for a in self.assets[:20]) or "(empty catalog)"
            raise KeyError(
                f"asset {symbol!r} not in live catalog. Known (first 20): {known}"
            )
        return asset

    def open_assets(self) -> list[Asset]:
        return [a for a in self.assets if a.is_open]

    def save(self, path: str | Path = "data/assets.json") -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(a) for a in self.assets]
        target.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path = "data/assets.json") -> "AssetCatalog":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(Asset(**row) for row in data)
