"""Probe mode: capture REDACTED websocket frames for protocol fixes.

Mehedi runs this once on Termux with his own login; the resulting
logs/probe-*.jsonl contains no password/SSID/token, so it is safe to
share for debugging the unverified protocol shapes.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import protocol
from .client import IQClient
from .redact import redact

PROBE_STREAMS = [
    protocol.EVENT_TIME_SYNC,
    protocol.EVENT_BALANCE_CHANGED,
    protocol.EVENT_POSITION_CHANGED,
    protocol.EVENT_OPTION_OPENED,
    protocol.EVENT_OPTION_CLOSED,
    protocol.EVENT_CANDLE_GENERATED,
    protocol.EVENT_DIGITAL_PRICE,
]


class ProbeRecorder:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self.names: dict[str, int] = {}

    def record(self, event: protocol.Event) -> None:
        self.names[event.name] = self.names.get(event.name, 0) + 1
        if event.name == protocol.EVENT_DIGITAL_PRICE:
            return  # price spam: count only, do not write 10k frames
        row = redact(
            {
                "received_at": time.time(),
                "name": event.name,
                "request_id": event.request_id,
                "msg": event.msg,
            }
        )
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        self.count += 1


def default_probe_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("logs") / f"probe-{stamp}.jsonl"


def run_probe(
    client: IQClient,
    duration_seconds: float = 60.0,
    out_path: Optional[str | Path] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    log_fn: Callable[[str], None] = print,
) -> Path:
    recorder = ProbeRecorder(out_path or default_probe_path())
    previous = client.on_event

    def _on_event(event: protocol.Event) -> None:
        recorder.record(event)
        if previous is not None:
            previous(event)

    client.on_event = _on_event
    try:
        client.connect()
        try:
            client.wait_for_events(("profile",), timeout=10)
        except Exception:
            pass
        profile = getattr(client, "profile_msg", None) or {}
        user_id = profile.get("user_id") or profile.get("id")
        balances = profile.get("balances") or []
        balance_id = balances[0].get("id") if balances else None
        for instrument in ("turbo-option", "binary-option",
                           "digital-option"):
            client.subscribe(
                "portfolio.position-changed",
                {"instrument_type": instrument, "user_id": user_id,
                 "user_balance_id": balance_id}, version="3.0")
        for instrument in ("turbo", "binary", "digital"):
            client.subscribe(
                "portfolio.order-changed",
                {"instrument_type": instrument, "user_id": user_id},
                version="2.0")
        client.subscribe("internal-billing.balance-changed", {},
                         version="1.0")
        # Also ask for the catalog + balances so those reply shapes land
        # in the capture; failures are recorded, not fatal.
        for service in (protocol.SERVICE_INITIALIZATION,):
            try:
                event = client.request(service[0], service[1], {})
                recorder.record(event)
            except Exception as exc:  # noqa: BLE001 - probe must not die
                log_fn(f"probe request {service[0]} failed: {exc}")
        log_fn(
            f"probing for {duration_seconds:.0f}s -> {recorder.path} "
            "(secrets are redacted)"
        )
        sleep_fn(duration_seconds)
    finally:
        client.on_event = previous
        client.close()
    summary = ", ".join(f"{k} x{v}" for k, v in
                        sorted(recorder.names.items())) or "none"
    log_fn(f"probe done: {recorder.count} frames in {recorder.path}")
    log_fn(f"probe events: {summary}")
    return recorder.path


def attach_recorder(client, prefix: str = "auto") -> Path:
    """Record every non-price frame during auto/trade for debugging."""
    from datetime import datetime as _dt
    path = Path("logs") / f"{prefix}-{_dt.now():%Y%m%d-%H%M%S}.jsonl"
    recorder = ProbeRecorder(path)
    previous = client.on_event

    def _on_event(event):
        recorder.record(event)
        if previous is not None:
            previous(event)

    client.on_event = _on_event
    return path
