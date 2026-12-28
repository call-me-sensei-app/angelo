# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Gated local HTTP/HTTPS LAN Companion Server for webcam, multi-phone, WebXR headset & VCam.

Security properties:
- Requires an explicit ``lan_server`` (or ``camera`` on ``127.0.0.1``) grant via ``CaptureGate``.
- Validates ``Host`` and ``Origin`` headers on every request against the pairing session's allowlist.
- Pairs via 128-bit single-use token in URL fragment (never logged in HTTP request path/query).
- Enforces upload byte caps and idle session expiry.
- Serves HTTPS with ephemeral IP-SAN TLS when binding LAN interfaces; falls back cleanly to
  ``http://127.0.0.1`` (a browser secure context on macOS, Windows, and Linux) for local webcam.
"""

from __future__ import annotations

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

from ..protocols.types import BASIS_RH_YUP, JointTransform, PoseFrame
from .gate import CaptureGate, default_gate
from .pairing import PairingSession, create_pairing_session
from .qr import qr_to_ascii, qr_to_svg
from .tls import TlsBundle, generate_ephemeral_lan_tls
from .web.companion_html import COMPANION_HTML

MAX_IN_MEMORY_UPLOADS = 8


def discover_lan_ipv4_addresses() -> list[str]:
    """Discover non-loopback local IPv4 interface addresses for LAN QR / SAN / Host allowlist."""
    found: list[str] = []
    # 1. Primary outbound interface (UDP connect sends zero packets)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                found.append(ip)
        finally:
            s.close()
    except OSError:
        pass
    # 2. Additional host interfaces
    try:
        for fam, _st, _pr, _cn, sa in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            if fam == socket.AF_INET and sa:
                ip = str(sa[0])
                if ip and not ip.startswith("127.") and ip != "0.0.0.0" and ip not in found:
                    found.append(ip)
    except OSError:
        pass
    return found or ["127.0.0.1"]


class _HardenedCompanionHTTPServer(ThreadingHTTPServer):
    """Cross-platform hardened HTTP/TLS server: Windows SO_EXCLUSIVEADDRUSE + per-thread TLS handshake."""

    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True

    def __init__(self, server_address, handler_cls, *, ssl_context=None):
        self._ssl_ctx = ssl_context
        super().__init__(server_address, handler_cls)

    def server_bind(self):
        if sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(10.0)
            if self._ssl_ctx is not None:
                request = self._ssl_ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                request.settimeout(5.0)
                request.do_handshake()
                request.settimeout(10.0)
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)


class CompanionServer:
    """Thread-safe local companion server receiving webcam, multi-phone, WebXR & VCam frames."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        lan_ips: list[str] | None = None,
        use_tls: bool | None = None,
        allow_insecure_lan: bool = False,
        gate: CaptureGate | None = None,
        upload_dir: str | Path | None = None,
        mode: str = "webcam",
    ):
        raw_host = str(host or "").strip()
        self.host = "0.0.0.0" if not raw_host else raw_host
        self.requested_port = int(port)
        self.port = int(port)
        if lan_ips is not None:
            cleaned = [str(ip).strip() for ip in lan_ips if str(ip).strip() and str(ip).strip() != "0.0.0.0"]
            self.lan_ips = cleaned
        elif self.host in ("127.0.0.1", "localhost"):
            self.lan_ips = []
        elif self.host == "0.0.0.0":
            self.lan_ips = discover_lan_ipv4_addresses()
        else:
            self.lan_ips = [self.host]
        self.use_tls = (self.host not in ("127.0.0.1", "localhost")) if use_tls is None else bool(use_tls)
        self.allow_insecure_lan = bool(allow_insecure_lan)
        self.gate = default_gate() if gate is None else gate
        self.upload_dir = Path(upload_dir) if upload_dir is not None else None
        self.mode = str(mode or "webcam")

        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._tls: TlsBundle | None = None
        self.pairing: PairingSession | None = None
        self._lock = threading.Lock()
        self._latest_vcam: dict | None = None
        self._latest_pose: PoseFrame | None = None
        self._frame_queue: deque[PoseFrame] = deque(maxlen=64)
        self._uploads: dict[str, dict] = {}
        self.frames_received = 0
        self.last_error = ""

    @property
    def running(self) -> bool:
        return self._httpd is not None and self._thread is not None and self._thread.is_alive()

    @property
    def scheme(self) -> str:
        return "https" if self._tls is not None else "http"

    def base_url(self, *, advertise_ip: str | None = None) -> str:
        ip = advertise_ip or (self.lan_ips[0] if self.lan_ips else "127.0.0.1")
        return f"{self.scheme}://{ip}:{self.port}"

    def start(self) -> dict:
        """Start server after verifying ``CaptureGate`` grant; returns pairing URL + QR SVG/ASCII."""
        is_loopback = self.host in ("127.0.0.1", "localhost")
        grant_class = "camera" if is_loopback else "lan_server"
        self.gate.require(grant_class, interface=self.host, port=self.requested_port)

        ssl_ctx = None
        if self.use_tls:
            self._tls = generate_ephemeral_lan_tls(self.lan_ips or ["127.0.0.1"])
            if self._tls is None:
                if not is_loopback and not self.allow_insecure_lan:
                    raise RuntimeError(
                        "LAN Companion requires HTTPS TLS (neither 'cryptography' nor 'openssl' was available). "
                        "Install 'cryptography'/'openssl' or explicitly pass allow_insecure_lan=True on a trusted LAN."
                    )
            else:
                ssl_ctx = self._tls.build_server_context()

        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            timeout = 10

            def log_message(self, _fmt, *_args):  # Silence stdout spam in Blender console
                return

            def _send_json(self, status: int, obj: dict) -> None:
                data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _check_origin(self) -> bool:
                sess = server_ref.pairing
                if sess is None or sess.is_expired():
                    self._send_json(403, {"ok": False, "error": "session_expired"})
                    return False
                host_hdr = self.headers.get("Host")
                orig_hdr = self.headers.get("Origin")
                if not sess.validate_host_and_origin(host_hdr, orig_hdr):
                    self._send_json(403, {"ok": False, "error": "invalid_host_or_origin"})
                    return False
                return True

            def _check_bearer(self) -> bool:
                auth = self.headers.get("Authorization") or ""
                token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
                if not server_ref.pairing or not server_ref.pairing.verify_bearer(token):
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return False
                return True

            def _read_json_body(self, max_bytes: int) -> dict | None:
                try:
                    clen = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad_content_length"})
                    return None
                if clen < 0 or clen > max_bytes:
                    self._send_json(413, {"ok": False, "error": "payload_too_large"})
                    return None
                raw = self.rfile.read(clen) if clen else b"{}"
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return None
                return obj if isinstance(obj, dict) else None

            def do_GET(self):
                if not self._check_origin():
                    return
                if self.path in ("/", "/index.html"):
                    body = COMPANION_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/api/health":
                    self._send_json(200, {"ok": True, "mode": server_ref.mode, "tls": server_ref._tls is not None})
                    return
                self._send_json(404, {"ok": False, "error": "not_found"})

            def do_POST(self):
                if not self._check_origin():
                    return
                if self.path == "/api/pair":
                    body = self._read_json_body(4096)
                    if body is None:
                        return
                    bearer = server_ref.pairing.exchange_pair_token(
                        str(body.get("token") or ""),
                        device_id=str(body.get("device_id") or ""),
                    )
                    if not bearer:
                        self._send_json(403, {"ok": False, "error": "invalid_or_used_token"})
                        return
                    self._send_json(200, {"ok": True, "bearer": bearer, "session_id": server_ref.pairing.session_id})
                    return

                if not self._check_bearer():
                    return

                if self.path == "/api/ping":
                    t1 = time.monotonic()
                    _ = self._read_json_body(2048)
                    t2 = time.monotonic()
                    self._send_json(200, {"ok": True, "t1": t1, "t2": t2})
                    return

                if self.path == "/api/frame":
                    body = self._read_json_body(256 * 1024)
                    if body is None:
                        return
                    server_ref._ingest_frame(body)
                    self._send_json(200, {"ok": True})
                    return

                if self.path == "/api/upload":
                    cap = server_ref.pairing.max_upload_bytes if server_ref.pairing else 16 * 1024 * 1024
                    body = self._read_json_body(cap)
                    if body is None:
                        return
                    uid = server_ref._store_upload(body)
                    self._send_json(200, {"ok": True, "upload_id": uid})
                    return

                self._send_json(404, {"ok": False, "error": "not_found"})

        httpd = _HardenedCompanionHTTPServer((self.host, self.requested_port), _Handler, ssl_context=ssl_ctx)
        self.port = int(httpd.server_address[1])
        self.pairing = create_pairing_session(self.lan_ips, self.port)
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever, name="angelo-mocap-companion", daemon=True)
        self._thread.start()

        pair_url = self.pairing.pairing_url(self.base_url(), mode=self.mode)
        return {
            "running": True,
            "url": pair_url,
            "base_url": self.base_url(),
            "scheme": self.scheme,
            "port": self.port,
            "tls_active": self._tls is not None,
            "tls_notice": (
                "Self-signed LAN TLS enables mobile sensor APIs on trusted home/studio Wi-Fi; "
                "do not use click-through TLS on untrusted public networks."
                if self._tls is not None
                else "Localhost HTTP (127.0.0.1 secure context for local webcam)."
            ),
            "qr_svg": qr_to_svg(pair_url),
            "qr_ascii": qr_to_ascii(pair_url),
        }

    @staticmethod
    def _parse_actor_entry(entry: dict, *, now_ns: int, mode: str, fallback_actor: str) -> PoseFrame | None:
        face = entry.get("face") if isinstance(entry.get("face"), dict) else {}
        joints_raw = entry.get("joints") if isinstance(entry.get("joints"), dict) else {}
        trackers_raw = entry.get("trackers") if isinstance(entry.get("trackers"), dict) else {}

        joints = {}
        for role, item in joints_raw.items():
            if isinstance(item, dict) and isinstance(item.get("quat_wxyz"), list) and len(item["quat_wxyz"]) == 4:
                pos = tuple(float(c) for c in item["pos"][:3]) if isinstance(item.get("pos"), list) and len(item["pos"]) >= 3 else None
                joints[str(role)] = JointTransform(quat_wxyz=tuple(float(c) for c in item["quat_wxyz"]), pos=pos)

        trackers = {}
        for role, item in trackers_raw.items():
            if isinstance(item, dict):
                q = tuple(float(c) for c in item["quat_wxyz"]) if isinstance(item.get("quat_wxyz"), list) and len(item["quat_wxyz"]) == 4 else (1.0, 0.0, 0.0, 0.0)
                pos = tuple(float(c) for c in item["pos"][:3]) if isinstance(item.get("pos"), list) and len(item["pos"]) >= 3 else None
                trackers[str(role)] = JointTransform(quat_wxyz=q, pos=pos)

        if not (joints or face or trackers):
            return None
        aid = str(entry.get("actor_id") or entry.get("device_id") or fallback_actor)[:48]
        return PoseFrame(
            t_ns=now_ns,
            source=f"companion_{mode}",
            basis=BASIS_RH_YUP if mode == "headset" else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            scale=1.0,
            space="world",
            actor_id=aid,
            joints=joints,
            face={str(k): float(v) for k, v in face.items() if isinstance(v, (int, float))},
            trackers=trackers,
        )

    def _ingest_frame(self, body: dict) -> None:
        now_ns = time.monotonic_ns()
        mode = str(body.get("mode") or "webcam")
        vcam = body.get("vcam")
        dev_id = str(body.get("device_id") or "companion_0")[:48]

        parsed: list[PoseFrame] = []
        raw_actors = body.get("actors")
        if isinstance(raw_actors, list) and raw_actors:
            for idx, item in enumerate(raw_actors):
                if isinstance(item, dict):
                    pf = self._parse_actor_entry(item, now_ns=now_ns, mode=mode, fallback_actor=f"{dev_id}_actor_{idx}")
                    if pf is not None:
                        parsed.append(pf)
        else:
            pf = self._parse_actor_entry(body, now_ns=now_ns, mode=mode, fallback_actor=dev_id)
            if pf is not None:
                parsed.append(pf)

        with self._lock:
            self.frames_received += 1
            if isinstance(vcam, dict):
                self._latest_vcam = dict(vcam)
            for pf in parsed:
                self._latest_pose = pf
                self._frame_queue.append(pf)

    def _store_upload(self, body: dict) -> str:
        uid = secrets.token_hex(8)
        with self._lock:
            while len(self._uploads) >= MAX_IN_MEMORY_UPLOADS:
                oldest = next(iter(self._uploads))
                self._uploads.pop(oldest, None)
            self._uploads[uid] = body
        if self.upload_dir is not None:
            self.upload_dir.mkdir(parents=True, exist_ok=True)
            (self.upload_dir / f"upload_{uid}.json").write_text(json.dumps(body), encoding="utf-8")
        return uid

    def latest_vcam(self) -> dict | None:
        with self._lock:
            return dict(self._latest_vcam) if self._latest_vcam else None

    def latest_pose(self) -> PoseFrame | None:
        with self._lock:
            return self._latest_pose

    def drain_poses(self) -> list[PoseFrame]:
        with self._lock:
            out = list(self._frame_queue)
            self._frame_queue.clear()
            return out

    def uploads(self) -> dict[str, dict]:
        with self._lock:
            return dict(self._uploads)

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        tls = self._tls
        self._tls = None
        if tls is not None:
            tls.cleanup()
