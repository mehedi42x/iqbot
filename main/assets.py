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
    # Active ID can differ per mode: {"blitz": 76, "binary": 76,
    # "digital": 76} collected separately from each mode section.
    mode_ids: dict[str, int] = field(default_factory=dict)
    mode_payouts: dict[str, float] = field(default_factory=dict)
    raw_schedule: Any = None

    def for_mode(self, mode: str) -> "Asset":
        """Copy with the active_id/payout for the selected mode."""
        import copy
        asset = copy.copy(self)
        if mode in self.mode_ids:
            asset.active_id = self.mode_ids[mode]
        if mode in self.mode_payouts:
            asset.payout_percent = self.mode_payouts[mode]
        return asset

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
    option = node.get("option")
    if isinstance(option, dict) and isinstance(option.get("profit"), dict):
        commission = option["profit"].get("commission")
        if isinstance(commission, (int, float)):
            return 100.0 - float(commission)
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
    under binary/blitz/digital sections.  Duplicates merge option types.
    """
    found: dict[str, Asset] = {}

    def visit(node: Any, option_type: str = "") -> None:
        if isinstance(node, dict):
            section = option_type
            for key, mode in (("binary", "binary"), ("blitz", "blitz"),
                              ("digital", "digital"),
                              ("turbo", "binary"),  # turbo section = Binary minute expiries
                              ("binary-option", "binary"),
                              ("turbo-option", "binary"),
                              ("digital-option", "digital")):
                if key in node and isinstance(node[key], (dict, list)):
                    visit(node[key], mode)
            if _looks_like_asset(node):
                asset = _asset_from_node(node, section)
                key = asset.normalized
                if section:
                    asset.mode_ids[section] = asset.active_id
                    if asset.payout_percent is not None:
                        asset.mode_payouts[section] = asset.payout_percent
                if key in found:
                    existing = found[key]
                    for ot in asset.option_types:
                        if ot not in existing.option_types:
                            existing.option_types.append(ot)
                    existing.mode_ids.update(asset.mode_ids)
                    for _m, _p in asset.mode_payouts.items():
                        existing.mode_payouts.setdefault(_m, _p)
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

    def by_mode(self, mode: str) -> list[Asset]:
        return [a.for_mode(mode) for a in self.assets
                if mode in a.mode_ids or not a.mode_ids]

    def lookup(self, symbol: str, mode: str = "") -> Optional[Asset]:
        wanted = normalize_symbol(symbol)
        for asset in self.assets:
            if asset.normalized == wanted:
                return asset.for_mode(mode) if mode else asset
        # EURUSD requested but only EURUSD-OTC listed (or vice versa):
        # do NOT silently substitute - OTC is a different instrument.
        return None

    def require(self, symbol: str, mode: str = "") -> Asset:
        asset = self.lookup(symbol, mode)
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
        grouped = {mode: [{"symbol": a.symbol,
                            "active_id": a.mode_ids.get(mode, a.active_id),
                            "payout_percent": a.mode_payouts.get(
                                mode, a.payout_percent),
                            "is_open": a.is_open}
                           for a in self.assets
                           if mode in a.mode_ids or not a.mode_ids]
                   for mode in ("blitz", "binary", "digital")}
        data = {"modes": grouped,
                "assets": [asdict(a) for a in self.assets]}
        target.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path = "data/assets.json") -> "AssetCatalog":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = data.get("assets", data) if isinstance(data, dict) else data
        return cls(Asset(**row) for row in rows)


ASSET_IDS_FILE = Path(__file__).with_name("asset_ids.json")


def load_asset_ids_file(path: str | Path = ASSET_IDS_FILE) -> list[Asset]:
    """Read main/asset_ids.json: ONE active_id per asset (same in
    blitz/binary/digital), payouts per mode.  Old per-mode format
    is still accepted."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    by_symbol: dict[str, Asset] = {}
    for row in data.get("assets") or []:
        symbol = normalize_symbol(str(row.get("symbol") or ""))
        if not symbol or not isinstance(row.get("active_id"), int):
            continue
        asset = Asset(active_id=row["active_id"], symbol=symbol,
                      is_open=bool(row.get("is_open", False)))
        for mode in row.get("modes") or ["blitz", "binary", "digital"]:
            asset.mode_ids[mode] = row["active_id"]
            if mode not in asset.option_types:
                asset.option_types.append(mode)
        for mode, payout in (row.get("payouts") or {}).items():
            if isinstance(payout, (int, float)):
                asset.mode_payouts[mode] = float(payout)
        by_symbol[symbol] = asset
    for mode, rows in (data.get("modes") or {}).items():
        for row in rows or []:
            symbol = normalize_symbol(str(row.get("symbol") or ""))
            if not symbol or not isinstance(row.get("active_id"), int):
                continue
            asset = by_symbol.setdefault(symbol, Asset(
                active_id=row["active_id"], symbol=symbol))
            asset.mode_ids[mode] = row["active_id"]
            if mode not in asset.option_types:
                asset.option_types.append(mode)
            if isinstance(row.get("payout_percent"), (int, float)):
                asset.mode_payouts[mode] = float(row["payout_percent"])
    return list(by_symbol.values())


def save_asset_ids_file(catalog: "AssetCatalog",
                        path: str | Path = ASSET_IDS_FILE) -> Path:
    """Write every collected asset with its single active_id."""
    rows = [{"symbol": a.symbol, "active_id": a.active_id,
             "modes": sorted(a.mode_ids) or a.option_types,
             "payouts": a.mode_payouts, "is_open": a.is_open}
            for a in catalog.assets]
    target = Path(path)
    target.write_text(json.dumps({"assets": rows}, indent=2),
                      encoding="utf-8")
    return target
