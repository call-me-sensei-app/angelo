# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Central security gate for MoCap hardware, sockets, LAN servers & remote uploads.

Only this module opens UDP/HTTP sockets, camera streams, or capture subprocesses.
Every widening capability requires an explicit, time-bounded ``CaptureGrant`` bound to
``(grant_class, interface, port, session_id, expires_at)``.

- In production, grants are minted ONLY from direct user UI clicks (``grant_guard`` enforced;
  AI agents receive ``grant_required`` and cannot silently open cameras or network ports).
- In automated tests, a ``CaptureGate`` accepts an injected grant via constructor/method on a
  dedicated instance — never via environment-variable backdoors.
"""

from __future__ import annotations

from dataclasses import dataclass
import secrets
import socket
import sys
import threading
import time

from ..spec import GRANT_CLASSES


class GrantDeniedError(PermissionError):
    """Raised when an operation lacks a valid, unexpired user grant."""

    def __init__(self, grant_class: str, message: str, *, interface: str = "", port: int = 0):
        super().__init__(message)
        self.grant_class = grant_class
        self.interface = interface
        self.port = int(port)


@dataclass(frozen=True)
class CaptureGrant:
    """Immutable user-issued capability token for one MoCap capture resource."""

    grant_id: str
    grant_class: str
    interface: str
    port: int
    session_id: str
    issued_at: float
    expires_at: float
    issued_by: str = "user_ui"

    def is_valid(self, *, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        return self.grant_class in GRANT_CLASSES and t < self.expires_at


class CaptureGate:
    """Holds active user grants and mediates every socket/server/camera/process open."""

    def __init__(self, *, initial_grants: list[CaptureGrant] | None = None, session_id: str | None = None):
        self.session_id = session_id or secrets.token_hex(8)
        lock = threading.Lock()
        grants: dict[str, CaptureGrant] = {}
        pending: list[dict] = []
        if initial_grants:
            for g in initial_grants:
                grants[g.grant_id] = g

        # Keep grants and pending requests inside private closures (never exposed as mutable instance attributes)
        def _store_put(grant: CaptureGrant) -> None:
            with lock:
                grants[grant.grant_id] = grant

        def _store_revoke(grant_id: str | None, grant_class: str | None) -> int:
            with lock:
                if grant_id is not None:
                    return 1 if grants.pop(grant_id, None) is not None else 0
                if grant_class is not None:
                    keys = [k for k, v in grants.items() if v.grant_class == grant_class]
                    for k in keys:
                        grants.pop(k, None)
                    return len(keys)
                n = len(grants)
                grants.clear()
                return n

        def _store_active(now: float) -> list[dict]:
            with lock:
                expired = [k for k, g in grants.items() if not g.is_valid(now=now)]
                for k in expired:
                    grants.pop(k, None)
                return [
                    {
                        "grant_id": g.grant_id,
                        "grant_class": g.grant_class,
                        "interface": g.interface,
                        "port": g.port,
                        "remaining_s": round(max(0.0, g.expires_at - now), 1),
                    }
                    for g in grants.values()
                ]

        def _store_match(grant_class: str, req_iface: str, port: int, now: float) -> CaptureGrant | None:
            with lock:
                for g in grants.values():
                    if not g.is_valid(now=now):
                        continue
                    if g.grant_class != grant_class:
                        continue
                    if g.session_id != self.session_id:
                        continue
                    g_iface = str(g.interface or "").strip()
                    if req_iface == "0.0.0.0":
                        if g_iface not in ("", "0.0.0.0"):
                            continue
                    elif req_iface and g_iface not in ("", "0.0.0.0", req_iface):
                        continue
                    if port and g.port not in (0, int(port)):
                        continue
                    return g
            return None

        def _pending_push(req: dict) -> dict:
            with lock:
                key = (req.get("grant_class"), req.get("interface"), int(req.get("port") or 0))
                for existing in pending:
                    if (existing.get("grant_class"), existing.get("interface"), int(existing.get("port") or 0)) == key:
                        existing["reason"] = req["reason"]
                        existing["requested_at"] = req["requested_at"]
                        return dict(existing)
                pending.append(req)
                if len(pending) > 8:
                    del pending[:-8]
                return dict(req)

        def _pending_list() -> list[dict]:
            with lock:
                return [dict(r) for r in pending]

        def _pending_find(rid: str) -> dict | None:
            with lock:
                hit = next((r for r in pending if r.get("request_id") == rid), None)
                return dict(hit) if hit is not None else None

        def _pending_drop(rid: str) -> None:
            with lock:
                pending[:] = [r for r in pending if r.get("request_id") != rid]

        self._store_put = _store_put
        self._store_revoke = _store_revoke
        self._store_active = _store_active
        self._store_match = _store_match
        self._pending_push = _pending_push
        self._pending_list = _pending_list
        self._pending_find = _pending_find
        self._pending_drop = _pending_drop

    def mint_user_grant(
        self,
        grant_class: str,
        *,
        interface: str = "127.0.0.1",
        port: int = 0,
        ttl_s: float = 3600.0,
    ) -> CaptureGrant:
        """Mint a session-bound grant (unconditionally enforces Angelo's ``grant_guard``; fail-closed)."""
        gc = str(grant_class)
        if gc not in GRANT_CLASSES:
            raise ValueError(f"Unknown grant_class: {gc!r}")
        try:
            from .... import grant_guard
        except Exception as exc:
            raise GrantDeniedError(
                gc,
                "Cannot verify Angelo UI grant guard; MoCap camera/network grant denied (fail-closed).",
                interface=interface,
                port=port,
            ) from exc
        if grant_guard.script_running() or grant_guard.inside_agent_code():
            raise GrantDeniedError(
                gc,
                "Only a direct user click in Angelo can grant MoCap camera/network access.",
                interface=interface,
                port=port,
            )
        now = time.monotonic()
        grant = CaptureGrant(
            grant_id=secrets.token_hex(12),
            grant_class=gc,
            interface=str(interface),
            port=int(port),
            session_id=self.session_id,
            issued_at=now,
            expires_at=now + max(1.0, float(ttl_s)),
        )
        self._store_put(grant)
        return grant

    def revoke(self, grant_id: str | None = None, *, grant_class: str | None = None) -> int:
        return self._store_revoke(grant_id, grant_class)

    def request_from_agent(self, grant_class: str, *, interface: str = "127.0.0.1", port: int = 0, reason: str = "") -> dict:
        """Record a user-visible prompt request from an agent without granting capability."""
        gc = str(grant_class)
        if gc not in GRANT_CLASSES:
            raise ValueError(f"Unknown grant_class: {gc!r}")
        req = {
            "request_id": secrets.token_hex(6),
            "grant_class": gc,
            "interface": str(interface),
            "port": int(port),
            "reason": str(reason or f"Allow Angelo MoCap {gc} access"),
            "requested_at": time.monotonic(),
        }
        return self._pending_push(req)

    def pending_requests(self) -> list[dict]:
        return self._pending_list()

    def resolve_pending_request(
        self,
        request_id: str,
        *,
        approve: bool,
        ttl_s: float = 3600.0,
    ) -> CaptureGrant | None:
        """Approve (minting a user-guarded grant) or dismiss one pending agent request."""
        rid = str(request_id or "").strip()
        req = self._pending_find(rid)
        if req is None:
            return None
        grant = None
        if approve:
            grant = self.mint_user_grant(
                req["grant_class"],
                interface=str(req.get("interface") or "127.0.0.1"),
                port=int(req.get("port") or 0),
                ttl_s=ttl_s,
            )
        self._pending_drop(rid)
        return grant

    def active_grants(self, *, now: float | None = None) -> list[dict]:
        t = time.monotonic() if now is None else float(now)
        return self._store_active(t)

    def require(
        self,
        grant_class: str,
        *,
        interface: str = "",
        port: int = 0,
        now: float | None = None,
    ) -> CaptureGrant:
        """Return matching active ``CaptureGrant`` or raise ``GrantDeniedError``."""
        t = time.monotonic() if now is None else float(now)
        is_net = str(grant_class) in ("udp_listen", "lan_server", "camera")
        req_iface = str(interface or "").strip()
        if is_net and not req_iface:
            # Empty host binds 0.0.0.0 (wildcard all interfaces) — require explicit wildcard grant!
            req_iface = "0.0.0.0"
        hit = self._store_match(grant_class, req_iface, int(port), t)
        if hit is not None:
            return hit
        raise GrantDeniedError(
            grant_class,
            f"User grant required for MoCap '{grant_class}' (interface={req_iface or 'any'}, port={port}).",
            interface=req_iface,
            port=port,
        )

    def open_udp_socket(self, host: str, port: int, *, timeout: float = 0.2) -> socket.socket:
        """Open a bound UDP socket strictly after verifying ``udp_listen`` grant.

        On Windows uses ``SO_EXCLUSIVEADDRUSE`` instead of ``SO_REUSEADDR`` to prevent port
        hijacking by co-resident processes.
        """
        bind_host = "0.0.0.0" if not str(host or "").strip() else str(host).strip()
        self.require("udp_listen", interface=bind_host, port=port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((bind_host, int(port)))
            sock.settimeout(float(timeout))
            return sock
        except Exception:
            sock.close()
            raise


_GLOBAL_GATE = CaptureGate()


def default_gate() -> CaptureGate:
    """Return the process-wide default ``CaptureGate`` (tests should construct isolated gates)."""
    return _GLOBAL_GATE
