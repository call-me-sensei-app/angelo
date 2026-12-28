# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-use 128-bit LAN companion pairing tokens, Host/Origin validation & upload caps."""

from __future__ import annotations

from dataclasses import dataclass, field
import hmac
import secrets
import threading
import time
from urllib.parse import urlparse

DEFAULT_MAX_UPLOAD_BYTES = 128 * 1024 * 1024  # 128 MiB per phone recording upload
DEFAULT_IDLE_TTL_S = 1800.0                    # 30 min idle expiry
DEFAULT_MAX_SESSION_S = 4.0 * 3600.0           # 4 hour absolute session cap


@dataclass
class PairingSession:
    """Thread-safe authenticated phone/browser/headset pairing session with per-device bearer tokens."""

    session_id: str
    pair_token: str              # Single-use 128-bit URL-fragment token
    bearer_token: str            # Most recently issued bearer token (per-device tokens stored in _device_tokens)
    allowed_hosts: frozenset[str]
    created_at: float
    last_activity: float
    idle_ttl_s: float = DEFAULT_IDLE_TTL_S
    max_session_s: float = DEFAULT_MAX_SESSION_S
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    pair_consumed: bool = False
    connected_devices: dict[str, dict] = field(default_factory=dict)
    _device_tokens: dict[str, str] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def _is_expired_unlocked(self, t: float) -> bool:
        return (t - self.last_activity) > self.idle_ttl_s or (t - self.created_at) > self.max_session_s

    def is_expired(self, *, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            return self._is_expired_unlocked(t)

    def touch(self, *, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            self.last_activity = t

    def pairing_url(self, base_url: str, *, mode: str = "webcam") -> str:
        """Build URL carrying the 128-bit single-use token strictly in the URL fragment (never query)."""
        clean = base_url.rstrip("/")
        with self._lock:
            tok = self.pair_token
        return f"{clean}/#mode={mode}&token={tok}"

    def validate_host_and_origin(self, host_header: str | None, origin_header: str | None = None) -> bool:
        """Prevent DNS-rebinding and cross-origin LAN attacks by checking Host and Origin headers."""
        if not host_header:
            return False
        host_clean = host_header.strip().lower()
        if host_clean not in self.allowed_hosts:
            return False
        if origin_header:
            parsed = urlparse(origin_header.strip())
            if parsed.scheme not in ("http", "https"):
                return False
            origin_host = parsed.netloc.lower()
            if origin_host not in self.allowed_hosts:
                return False
        return True

    def mint_additional_pair_token(self, *, now: float | None = None) -> str:
        """Issue a fresh single-use 128-bit pair token to pair an extra phone or headset."""
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            self.pair_token = secrets.token_urlsafe(16)
            self.pair_consumed = False
            self.last_activity = t
            return self.pair_token

    def exchange_pair_token(self, token: str, *, device_id: str = "", now: float | None = None) -> str | None:
        """Consume single-use pair token once and return a fresh per-device bearer token (or None if invalid/used)."""
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._is_expired_unlocked(t) or self.pair_consumed:
                return None
            if not token or not hmac.compare_digest(str(token), self.pair_token):
                return None
            self.pair_consumed = True
            self.last_activity = t
            dev_token = secrets.token_urlsafe(24)  # 192-bit per-device bearer
            did = str(device_id or f"anon_{secrets.token_hex(4)}")[:48]
            self._device_tokens[did] = dev_token
            if device_id:
                self.connected_devices[did] = {"paired_at": self.last_activity}
            self.bearer_token = dev_token
            return dev_token

    def revoke_device(self, device_id: str) -> bool:
        """Revoke one paired device's bearer token immediately without disconnecting other devices."""
        did = str(device_id or "")[:48]
        with self._lock:
            removed_tok = self._device_tokens.pop(did, None) is not None
            removed_dev = self.connected_devices.pop(did, None) is not None
            return removed_tok or removed_dev

    def verify_bearer(self, token: str | None, *, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        if not token:
            return False
        tok_s = str(token)
        with self._lock:
            if self._is_expired_unlocked(t):
                return False
            matched = False
            for active_tok in self._device_tokens.values():
                if hmac.compare_digest(tok_s, active_tok):
                    matched = True
            if matched:
                self.last_activity = t
            return matched


def create_pairing_session(
    host_ips: list[str],
    port: int,
    *,
    idle_ttl_s: float = DEFAULT_IDLE_TTL_S,
    max_session_s: float = DEFAULT_MAX_SESSION_S,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> PairingSession:
    """Create a fresh pairing session with 128-bit single-use fragment token."""
    allowed = set()
    for ip in list(host_ips) + ["127.0.0.1", "localhost"]:
        h = str(ip).strip().lower()
        if h and h != "0.0.0.0":
            allowed.add(f"{h}:{int(port)}")
            if int(port) in (80, 443):
                allowed.add(h)
    now = time.monotonic()
    return PairingSession(
        session_id=secrets.token_hex(8),
        pair_token=secrets.token_urlsafe(16),    # 128 bits
        bearer_token=secrets.token_urlsafe(24),  # 192 bits
        allowed_hosts=frozenset(allowed),
        created_at=now,
        last_activity=now,
        idle_ttl_s=float(idle_ttl_s),
        max_session_s=float(max_session_s),
        max_upload_bytes=int(max_upload_bytes),
    )
