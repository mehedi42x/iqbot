"""IQ Option WebSocket protocol framing.

=====================================================================
PROTOCOL RESEARCHED 2026-12-12, LIVE VALIDATION PENDING
=====================================================================
IQ Option has no public/official trading API.  The envelope shapes in
this module follow the generally-known community-documented framing
(ssid auth frame, sendMessage / subscribeMessage wrappers with
request_id correlation, broadcast events).  Researched from the live site flow and public client protocol
sources; final validation is the bot's first PRACTICE run on Termux
(frame names are logged, secrets redacted).

Everything wire-shaped lives in THIS file on purpose: after the first
``python bot.py probe`` run on Termux, any mismatch should be fixable
here without touching the rest of the bot.
=====================================================================
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Optional

# Broadcast event names we listen for (unverified, patch here if needed).
EVENT_OPTION_OPENED = "option-opened"
EVENT_OPTION_CLOSED = "option-closed"
EVENT_OPTION_REJECTED = "option-rejected"
EVENT_POSITION_CHANGED = "position-changed"
EVENT_BALANCE_CHANGED = "balance-changed"
EVENT_ORDER_CHANGED = "order-changed"
EVENT_CANDLE_GENERATED = "candle-generated"
EVENT_DIGITAL_PRICE = "digital-option-client-price-generated"
EVENT_TIME_SYNC = "timeSync"
EVENT_PROFILE = "profile"
EVENT_HEARTBEAT = "heartbeat"
EVENT_INITIALIZATION = "initialization-data"
EVENT_CANDLES = "candles"

KNOWN_BROADCAST_EVENTS = {
    EVENT_OPTION_OPENED,
    EVENT_OPTION_CLOSED,
    EVENT_OPTION_REJECTED,
    EVENT_POSITION_CHANGED,
    EVENT_BALANCE_CHANGED,
    EVENT_CANDLE_GENERATED,
    EVENT_DIGITAL_PRICE,
    EVENT_TIME_SYNC,
}

# Microservice names/versions. Researched 2026-12-12 from the live
# site flow + community protocol sources: balances arrive in the
# server-pushed "profile" event after the ssid frame (there is no
# reliable get-balances request), initialization is v3.0, candles
# v2.0, digital place v1.0, instruments v4.0.
SERVICE_OPEN_OPTION = ("binary-options.open-option", "1.0")
SERVICE_PLACE_DIGITAL = ("digital-options.place-digital-option", "2.0")
SERVICE_GET_BALANCES = ("get-balances", "1.0")
SERVICE_GET_POSITIONS = ("get-positions", None)
SERVICE_GET_CANDLES = ("get-candles", "2.0")
SERVICE_INITIALIZATION = ("get-initialization-data", "3.0")
SERVICE_GET_INSTRUMENTS = ("get-instruments", "4.0")
SERVICE_GET_UNDERLYING = ("get-underlying-list", "2.0")
SERVICE_STRIKE_LIST = ("get-strike-list", "4.0")


class ProtocolError(ValueError):
    pass


_request_counter = itertools.count(1)


def next_request_id() -> str:
    return str(next(_request_counter))


def ssid_frame(ssid: str) -> dict[str, Any]:
    """First frame after connecting: authenticate the socket with SSID."""
    if not ssid:
        raise ProtocolError("empty ssid")
    return {"name": "ssid", "msg": ssid}


def send_message_frame(
    name: str,
    version: str,
    body: Optional[dict[str, Any]] = None,
    request_id: Optional[str] = None,
) -> dict[str, Any]:
    """Request/response call wrapped in the sendMessage envelope."""
    msg: dict[str, Any] = {"name": name, "body": body or {}}
    if version:
        msg["version"] = version
    return {
        "name": "sendMessage",
        "request_id": request_id or next_request_id(),
        "msg": msg,
    }


def subscribe_frame(
    name: str,
    routing_filters: Optional[dict[str, Any]] = None,
    request_id: Optional[str] = None,
    version: Optional[str] = None,
) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "name": "subscribeMessage",
        "request_id": request_id or next_request_id(),
        "msg": {"name": name},
    }
    if version:
        frame["msg"]["version"] = version
    if routing_filters:
        frame["msg"]["params"] = {"routingFilters": routing_filters}
    return frame


def unsubscribe_frame(
    name: str,
    routing_filters: Optional[dict[str, Any]] = None,
    request_id: Optional[str] = None,
) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "name": "unsubscribeMessage",
        "request_id": request_id or next_request_id(),
        "msg": {"name": name},
    }
    if routing_filters:
        frame["msg"]["params"] = {"routingFilters": routing_filters}
    return frame


def encode(frame: dict[str, Any]) -> str:
    return json.dumps(frame, separators=(",", ":"))


@dataclass
class Event:
    """A parsed inbound frame."""

    name: str
    msg: Any = None
    request_id: Optional[str] = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_broadcast(self) -> bool:
        return self.name in KNOWN_BROADCAST_EVENTS

    @property
    def is_time_sync(self) -> bool:
        return self.name == EVENT_TIME_SYNC

    def body(self) -> dict[str, Any]:
        """Best-effort payload dict, whatever nesting the server used."""
        if isinstance(self.msg, dict):
            inner = self.msg.get("body")
            if isinstance(inner, dict):
                return inner
            return self.msg
        return {}


def parse_frame(text: str | bytes | dict[str, Any]) -> Event:
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", errors="replace")
    if isinstance(text, str):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"non-JSON frame: {text[:80]!r}") from exc
    else:
        data = text
    if not isinstance(data, dict):
        raise ProtocolError(f"frame is not an object: {type(data).__name__}")
    name = str(data.get("name") or "")
    request_id = data.get("request_id")
    if request_id is None and isinstance(data.get("msg"), dict):
        request_id = data["msg"].get("request_id")
    return Event(
        name=name,
        msg=data.get("msg"),
        request_id=str(request_id) if request_id is not None else None,
        raw=data,
    )


def extract_server_time(event: Event) -> Optional[float]:
    """timeSync frames carry server time in ms or s (unverified)."""
    candidates = [event.msg, event.raw.get("msg"), event.raw]
    for candidate in candidates:
        if isinstance(candidate, (int, float)):
            value = float(candidate)
            return value / 1000.0 if value > 1e11 else value
        if isinstance(candidate, dict):
            for key in ("time", "timestamp", "server_time", "serverTime"):
                value = candidate.get(key)
                if isinstance(value, (int, float)):
                    value = float(value)
                    return value / 1000.0 if value > 1e11 else value
    return None


def heartbeat_frame(heartbeat_time: Any, user_time_ms: int,
                    request_id: Any = "") -> dict[str, Any]:
    """Echo a server heartbeat verbatim (same msg + request_id)."""
    return {
        "name": "heartbeat",
        "msg": heartbeat_time,
        "request_id": request_id if request_id is not None else "",
    }
