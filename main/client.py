"""HTTPS login + WebSocket client.

Network code is isolated behind injectable factories (``http_post`` and
``ws_factory``) so unit tests run fully offline with fakes.  Login and
frame shapes are UNVERIFIED against the live server (see protocol.py);
they follow the generally-known flow: POST credentials -> SSID ->
websocket with Cookie/Origin/User-Agent -> ssid auth frame.

Credentials are read from Config (environment/.env on the user's phone)
and are never logged; SSID is never printed.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional

from . import protocol
from .config import Config
from .redact import redact, redact_text

EventCallback = Callable[[protocol.Event], None]


class ClientError(Exception):
    pass


def _default_http_post(url: str, json_body: dict, headers: dict, timeout: float):
    import requests  # local import: tests never need the dependency

    return requests.post(url, json=json_body, headers=headers, timeout=timeout)


def _default_http_get(url: str, headers: dict, timeout: float):
    import requests

    return requests.get(url, headers=headers, timeout=timeout)


def _default_ws_factory(url: str, headers: list[str], timeout: float):
    import websocket  # websocket-client, local import for testability

    return websocket.create_connection(url, header=headers, timeout=timeout)


class IQClient:
    def __init__(
        self,
        config: Config,
        http_post: Optional[Callable] = None,
        http_get: Optional[Callable] = None,
        ws_factory: Optional[Callable] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        on_event: Optional[EventCallback] = None,
    ) -> None:
        self.config = config
        self._http_post = http_post or _default_http_post
        self._http_get = http_get or _default_http_get
        self.seen_event_names: list[str] = []
        self.profile_msg: dict[str, Any] = {}
        self.pushed_balances: list[dict[str, Any]] = []
        self._ws_factory = ws_factory or _default_ws_factory
        self._sleep = sleep_fn
        self.on_event = on_event
        self.ssid: Optional[str] = None
        self.ws = None
        self.server_time_offset: float = 0.0
        self._pending: dict[str, dict[str, Any]] = {}
        self._pending_lock = threading.Lock()
        self._subscriptions: dict[str, tuple[dict, Optional[EventCallback]]] = {}
        self._receiver: Optional[threading.Thread] = None
        self._closed = threading.Event()

    # Known login endpoints, tried in order when one answers 404/405.
    # The unofficial protocol moves: /api/v2/login answered 404 in the
    # first live Termux run (2026-12-12), while community clients use
    # /api/login/v2 with an {"identifier", "password"} payload.
    LOGIN_FALLBACK_URLS = (
        "https://iqoption.com/api/login/v2",
        "https://iqoption.com/api/login",
        "https://auth.iqoption.com/api/v2/login",
        "https://iqoption.com/api/v2/login",
    )

    # -- login ---------------------------------------------------------
    def login(self) -> str:
        """POST credentials, extract SSID. Never logs either secret.

        Tries the configured URL first, then known fallbacks, but only
        moves on when the endpoint itself is missing (404/405).  An
        auth rejection (400/401/403) stops immediately so repeated
        attempts cannot lock the account.
        """
        self.config.require_credentials()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": self.config.origin,
            "Referer": self.config.origin + "/en/login",
            "User-Agent": self.config.user_agent,
        }
        body = {
            "identifier": self.config.email,
            "password": self.config.password,
        }
        urls = []
        for url in (self.config.login_url, *self.LOGIN_FALLBACK_URLS):
            if url and url not in urls:
                urls.append(url)
        last_status = None
        last_detail = ""
        for url in urls:
            response = self._http_post(
                url, body, headers, self.config.request_timeout
            )
            status = getattr(response, "status_code", None)
            ssid = self._extract_ssid(response)
            if ssid:
                self.ssid = ssid
                return ssid
            last_status = status
            try:
                last_detail = redact_text(str(response.text))[:200]
            except Exception:
                last_detail = ""
            if status not in (404, 405):
                break
        raise ClientError(
            f"login failed (HTTP {last_status}); no SSID in response. "
            f"{last_detail} Check IQ_EMAIL/IQ_PASSWORD in .env, and "
            "whether the account needs 2FA/email verification in the "
            "browser first."
        )

    @staticmethod
    def _extract_ssid(response: Any) -> Optional[str]:
        # JSON body shapes: {"ssid": ...} or {"data": {"ssid": ...}}
        try:
            data = response.json()
        except Exception:
            data = None
        if isinstance(data, dict):
            for node in (data, data.get("data") or {}):
                if isinstance(node, dict) and node.get("ssid"):
                    return str(node["ssid"])
        cookies = getattr(response, "cookies", None)
        if cookies is not None:
            try:
                value = cookies.get("ssid")
                if value:
                    return str(value)
            except Exception:
                pass
        headers = getattr(response, "headers", {}) or {}
        set_cookie = headers.get("Set-Cookie", "") if hasattr(headers, "get") else ""
        for part in str(set_cookie).split(";"):
            part = part.strip()
            if part.lower().startswith("ssid="):
                return part.split("=", 1)[1]
        return None

    # -- connection ----------------------------------------------------
    def connect(self, start_receiver: bool = True) -> None:
        if not self.ssid:
            self.login()
        # Public clients send no cookie on the socket; auth is the
        # in-band ssid frame. Origin/Referer/UA only.
        headers = [
            f"Origin: {self.config.origin}",
            f"Referer: {self.config.origin}/",
            f"User-Agent: {self.config.user_agent}",
        ]
        self.ws = self._ws_factory(
            self.config.websocket_url, headers, self.config.request_timeout
        )
        self._closed.clear()
        self.send_frame(protocol.ssid_frame(self.ssid or ""))
        # Re-apply subscriptions after a reconnect.
        for frame, _cb in list(self._subscriptions.values()):
            self.send_frame(frame)
        if start_receiver:
            self._receiver = threading.Thread(
                target=self._recv_loop, name="iqbot-recv", daemon=True
            )
            self._receiver.start()

    def reconnect(self, attempts: int = 5, base_delay: float = 2.0) -> None:
        """Reconnect with exponential backoff; subscriptions resubscribe."""
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                self.close_socket_only()
                self.ssid = None  # force fresh login; old SSID may be dead
                self.connect()
                return
            except Exception as exc:  # noqa: BLE001 - retry any transport error
                last_error = exc
                self._sleep(min(base_delay * (2 ** attempt), 60.0))
        raise ClientError(f"reconnect failed after {attempts} attempts: {last_error}")

    def close_socket_only(self) -> None:
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None

    def close(self) -> None:
        self._closed.set()
        self.close_socket_only()

    # -- sending / receiving -------------------------------------------
    def send_frame(self, frame: dict[str, Any]) -> None:
        if self.ws is None:
            raise ClientError("websocket is not connected")
        self.ws.send(protocol.encode(frame))

    def subscribe(
        self,
        name: str,
        routing_filters: Optional[dict[str, Any]] = None,
        callback: Optional[EventCallback] = None,
        version: Optional[str] = None,
    ) -> None:
        frame = protocol.subscribe_frame(name, routing_filters,
                                         version=version)
        self._subscriptions[name + str(routing_filters)] = (frame, callback)
        if self.ws is not None:
            self.send_frame(frame)

    def unsubscribe(self, name: str) -> None:
        self._subscriptions.pop(name, None)
        if self.ws is not None:
            self.send_frame(protocol.unsubscribe_frame(name))

    def _dispatch(self, event: protocol.Event) -> None:
        self.seen_event_names.append(event.name)
        # Server pushes the full profile (with real balances[]) right
        # after the ssid auth frame; balance-changed pushes updates.
        if event.name == "profile" and isinstance(event.msg, dict):
            self.profile_msg = event.msg
            balances = event.msg.get("balances")
            if isinstance(balances, list):
                self.pushed_balances = [b for b in balances
                                        if isinstance(b, dict)]
        elif event.name == "balance-changed" and isinstance(event.msg, dict):
            current = event.msg.get("current_balance")
            if isinstance(current, dict):
                self.pushed_balances = [
                    b for b in self.pushed_balances
                    if b.get("id") != current.get("id")] + [current]
        elif event.name == "heartbeat":
            try:
                self.send_frame(protocol.heartbeat_frame(
                    event.msg, int(self.server_now() * 1000),
                    request_id=event.request_id))
            except Exception:
                pass
        if event.is_time_sync:
            server_time = protocol.extract_server_time(event)
            if server_time:
                self.server_time_offset = server_time - time.time()
        with self._pending_lock:
            slot = self._pending.get(event.request_id or "")
            if slot is None:
                # Some services reply without our request_id; match by
                # the expected event name while that request is pending.
                for pending in self._pending.values():
                    if event.name in pending.get("expect_names", ()):
                        slot = pending
                        break
        if slot is not None:
            slot["event"] = event
            slot["done"].set()
            return
        callback_entry = self._subscriptions.get(event.name)
        if callback_entry and callback_entry[1] is not None:
            callback_entry[1](event)
        if self.on_event is not None:
            self.on_event(event)

    def poll_once(self) -> Optional[protocol.Event]:
        """Read and dispatch one frame synchronously (tests / probe)."""
        if self.ws is None:
            raise ClientError("websocket is not connected")
        raw = self.ws.recv()
        if raw is None or raw == "":
            return None
        event = protocol.parse_frame(raw)
        self._dispatch(event)
        return event

    def _recv_loop(self) -> None:
        while not self._closed.is_set() and self.ws is not None:
            try:
                self.poll_once()
            except Exception:
                if self._closed.is_set():
                    return
                # Transport died: try to come back, then keep receiving.
                try:
                    self.reconnect()
                except ClientError:
                    return

    def request(
        self,
        name: str,
        version: str,
        body: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
        expect_names: tuple[str, ...] = (),
    ) -> protocol.Event:
        """Send a sendMessage request and wait for its correlated reply."""
        request_id = protocol.next_request_id()
        frame = protocol.send_message_frame(name, version, body, request_id)
        slot: dict[str, Any] = {"done": threading.Event(), "event": None,
                                "expect_names": tuple(expect_names)}
        with self._pending_lock:
            self._pending[request_id] = slot
        try:
            self.send_frame(frame)
            deadline = time.time() + (timeout or self.config.request_timeout)
            if self._receiver is not None and self._receiver.is_alive():
                remaining = max(0.0, deadline - time.time())
                if not slot["done"].wait(remaining):
                    raise ClientError(f"request {name} timed out")
            else:
                # No receiver thread: pump frames synchronously.
                while not slot["done"].is_set():
                    if time.time() > deadline:
                        raise ClientError(f"request {name} timed out")
                    self.poll_once()
            return slot["event"]
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)

    def wait_for_events(self, names: tuple[str, ...],
                        timeout: float = 2.0) -> bool:
        """Brief wait for auth/profile broadcasts after the ssid frame."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if any(name in self.seen_event_names for name in names):
                return True
            self._sleep(0.1)
        return any(name in self.seen_event_names for name in names)

    def get_profile(self, timeout: float = 8.0) -> dict[str, Any]:
        """HTTP profile (contains real balances) using the SSID cookie.

        Fallback when the WS get-balances service does not answer.
        SSID is sent only as the cookie to iqoption.com, never logged.
        """
        if not self.ssid:
            self.login()
        headers = {
            "Accept": "application/json",
            "Cookie": f"ssid={self.ssid}",
            "Origin": self.config.origin,
            "Referer": self.config.origin + "/en/trade",
            "User-Agent": self.config.user_agent,
        }
        errors = []
        for path in ("/api/getprofile", "/api/profile"):
            url = self.config.origin.rstrip("/") + path
            try:
                response = self._http_get(url, headers, timeout)
                status = getattr(response, "status_code", None)
                data = response.json()
            except Exception as exc:  # noqa: BLE001 - try next endpoint
                errors.append(f"{path}: {redact_text(str(exc))[:120]}")
                continue
            if isinstance(data, dict) and status in (None, 200):
                return data
            errors.append(f"{path}: HTTP {status}")
        raise ClientError("profile fetch failed (" + "; ".join(errors) + ")")

    def server_now(self) -> float:
        return time.time() + self.server_time_offset

    def __enter__(self) -> "IQClient":
        self.connect()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def debug_state(self) -> dict[str, Any]:
        return redact(
            {
                "connected": self.ws is not None,
                "ssid": self.ssid,
                "subscriptions": list(self._subscriptions),
                "server_time_offset": self.server_time_offset,
            }
        )
