"""Secret redaction helpers.

Every log line and probe capture must pass through here first.  Credentials,
session ids (SSID) and tokens must never reach disk or the terminal.
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "***REDACTED***"

_SENSITIVE_KEYS = {
    "password", "iq_password", "ssid", "token", "access_token",
    "refresh_token", "authorization", "cookie", "secret", "api_key",
    "session", "session_id",
}

# key=value / key: value / "key": "value" style fragments inside free text.
_TEXT_PATTERNS = [
    re.compile(r'(?i)["\']?\b(ssid|password|token|access_token|refresh_token|secret|api_key)\b["\']?(\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,;]+)'),
    re.compile(r'(?i)\b(cookie)\b(\s*[:=]\s*)([^\n\r]+)'),
]


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return lowered in _SENSITIVE_KEYS or any(
        marker in lowered for marker in ("password", "ssid", "token", "secret")
    )


def redact(obj: Any) -> Any:
    """Return a deep copy of *obj* with secret values replaced."""
    if isinstance(obj, dict):
        return {
            key: (REDACTED if _is_sensitive_key(key) else redact(value))
            for key, value in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [redact(item) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def redact_text(text: str) -> str:
    """Mask secret-looking fragments inside a plain string."""
    result = text
    for pattern in _TEXT_PATTERNS:
        result = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", result)
    return result


def mask_email(email: str) -> str:
    """Mask an email for display: mehedi42x@gmail.com -> me***@gmail.com."""
    email = (email or "").strip()
    if not email:
        return "(not set)"
    if "@" not in email:
        return email[:2] + "***" if len(email) > 2 else "***"
    local, _, domain = email.partition("@")
    shown = local[:2] if len(local) > 2 else local[:1]
    return f"{shown}***@{domain}"
