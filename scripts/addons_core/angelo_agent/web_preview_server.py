# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's one local web server: loopback only, each page behind its own random path. No Blender dependency.

It serves sites (2.0.1): the live web preview (``PreviewServer``, ``/<token>/``) and each app session's live page
(``session_page_site``, ``/s/<token>/``), on one listener that starts with the first site and stops with the last.
Every site shares the guards below (the Host check, ``no-store``, ``nosniff``, no referrer, a strict policy).

It serves the branded page and the Three.js build bundled with the add-on (``web_preview/``, nothing from a CDN),
the latest export (``scene.glb``), its report (``report.json``), Angelo's viewport from the page's camera for the
Compare view (``viewport.png``, ``viewport.json``) and a server-sent event stream that says when a new export (or
viewport picture) is ready, so the page reloads it. Every URL starts with a random token, and a request whose Host
header is not this loopback address is refused, so another site in the browser (DNS rebinding included) cannot read the
scene. Threads never touch Blender: the main thread publishes each export with ``publish``.
"""

import base64
import errno
import hashlib
import json
import mimetypes
import re
import secrets
import socket
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from . import thread_start, web_preview_frame

PAGE_ROOT = Path(__file__).with_name("web_preview")
EVENT_WAIT = 15.0          # Seconds between keep-alive comments on an idle event stream.
MAX_CAPTURE = 8 * 1024 * 1024   # Bytes of the PNG the page sends when Angelo asks for a picture.
MAX_FEEDBACK = 64 * 1024        # Bytes of the page's report on its web shaders.
MAX_COMPARE = 4 * 1024          # Bytes of the page's camera when the person asks to compare (web_compare).
PNG = b"\x89PNG\r\n\x1a\n"
CONNECTION_TIMEOUT = 30.0
# Connections the kernel holds until the accept thread takes them. That thread needs Python's lock, which Blender's
# main thread keeps through long C calls (an export, an image encode) while a World bake loads every core, and a
# browser opens a page's files over several connections at once. Past the backlog Windows refuses a connection
# (ERR_CONNECTION_REFUSED) and macOS and Linux drop it for a second; socketserver's default is 5.
BACKLOG = 128
# A browser that reloads or closes the page aborts its requests: the reply's write then fails, which is no error.
ABORTED = {errno.EPIPE, errno.ECONNRESET, errno.ECONNABORTED, errno.ESHUTDOWN, errno.ENOTCONN,
           getattr(errno, "EPROTOTYPE", errno.EPIPE)}   # macOS: a write racing the peer's close.
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html",
         ".wasm": "application/wasm", ".json": "application/json", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
# The page's one inline script is its import map, allowed by its hash; WebAssembly decoders need wasm-unsafe-eval,
# the loaders' workers and embedded images blob: URLs.
POLICY = ("default-src 'none'; script-src 'self' 'sha256-%s' 'wasm-unsafe-eval'; style-src 'self'; "
          "img-src 'self' blob: data:; connect-src 'self' blob: data:; worker-src 'self' blob:; font-src 'self'; "
          "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
IMPORT_MAP = re.compile(r'<script type="importmap">(.*?)</script>', re.S)


def page_policy(html):
    """The Content-Security-Policy for ``html``: its import map's hash in script-src."""
    found = IMPORT_MAP.search(html)
    digest = hashlib.sha256((found.group(1) if found else "").encode("utf-8")).digest()
    return POLICY % base64.b64encode(digest).decode("ascii")


def aborted(error):
    """True when ``error`` only says the browser went away (WinError 10053, EPIPE, ECONNRESET, a timeout)."""
    return isinstance(error, (ConnectionError, TimeoutError)) or (
        isinstance(error, OSError) and error.errno in ABORTED)


class _Server(socketserver.ThreadingTCPServer):
    address_family = socket.AF_INET
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = BACKLOG

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)

    def server_bind(self):
        from . import addon_servers
        # Angelo's own server: AllowAddOnServers never refuses it. Only this exact class, handler and loopback port:
        # a subclass or another handler an add-on brings is an add-on's server (delta review of 1cf0673c950, N1).
        if type(self) is _Server and self.RequestHandlerClass is _Handler and self.server_address == ("127.0.0.1", 0):
            addon_servers.permit(self.socket)
        super().server_bind()

    def handle_error(self, request, client_address):
        """One request's error ends that request only; an aborted connection says nothing, anything else is kept."""
        if not aborted(sys.exc_info()[1]):
            super().handle_error(request, client_address)


_host_lock = threading.Lock()
_host = {"server": None, "thread": None, "sites": {}}
NO_SITE_POLICY = "default-src 'none'; frame-ancestors 'none'"


def open_site(prefix, site):
    """Serve ``site`` under ``/<prefix>/`` on the one server (started for the first site); returns the server."""
    with _host_lock:
        if _host["server"] is None:
            server = _Server()
            thread = threading.Thread(target=server.serve_forever, name="Angelo web pages", daemon=True)
            thread_start.start(thread, server.server_close)   # Never a bound port that nobody serves.
            _host.update(server=server, thread=thread)
        _host["sites"][prefix] = site
        return _host["server"]


def close_site(prefix):
    """Stop serving ``/<prefix>/``; the server stops with its last site. Idempotent."""
    with _host_lock:
        _host["sites"].pop(prefix, None)
        if _host["sites"] or _host["server"] is None:
            return
        server, thread = _host["server"], _host["thread"]
        _host.update(server=None, thread=None)
    # Off the caller's thread: the loop notices a shutdown at its next poll (up to half a second), and the caller may
    # be an app's send or new chat on the main thread. Every path under the prefix answers 404 already.
    threading.Thread(target=_stop, args=(server, thread), name="Angelo web pages stop", daemon=True).start()


def _stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _route(path):
    """(site, name within it) for a request path: ``/<token>/name`` is the preview's, ``/s/<token>/name`` a session
    page's; (None, None) for anything else."""
    path = path.split("?", 1)[0]
    parts = path.split("/", 3)
    if len(parts) >= 3 and parts[1] == "s" and len(parts) == 4:
        prefix, name = "s/" + parts[2], parts[3]
    elif len(parts) >= 3 and parts[1] != "s":
        prefix, name = parts[1], "/".join(parts[2:])
    else:
        return None, None
    with _host_lock:
        site = _host["sites"].get(prefix)
    return (site, name) if site is not None and not site.closed else (None, None)


def static_file(root, name, extra=None):
    """(bytes, content type) of ``name`` under ``root`` (or ``extra``'s published name), or (None, None): never a
    path outside ``root``, a hidden part or an empty one."""
    extra = extra or {}
    if name in extra:
        path = Path(extra[name])
    else:
        if "\\" in name or any(part in {"", ".", ".."} or part.startswith(".") for part in name.split("/")):
            return None, None
        path = root.joinpath(*name.split("/"))
        try:
            if not path.resolve().is_relative_to(root.resolve()):
                return None, None
        except OSError:
            return None, None
    if not path.is_file():
        return None, None
    suffix = path.suffix.lower()
    kind = TYPES.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if kind.startswith("text/") or kind in {"application/json", "image/svg+xml"}:
        kind += "; charset=utf-8"
    try:
        return path.read_bytes(), kind
    except OSError:
        return None, None


class _Handler(BaseHTTPRequestHandler):
    timeout = CONNECTION_TIMEOUT
    server_version = "Angelo"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler's signature.
        pass   # The page polls and streams; a line per request would flood the console.

    def _send(self, status, body=b"", kind="text/plain; charset=utf-8", head=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self._common()
        self.end_headers()
        if not head:
            self.wfile.write(body)

    site = None   # The site this request reached (its policy), once routed.

    def _common(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", self.site.policy if self.site is not None else NO_SITE_POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def do_HEAD(self):  # noqa: N802 - BaseHTTPRequestHandler's naming.
        self._get(head=True)

    def do_GET(self):  # noqa: N802
        self._get(head=False)

    def do_POST(self):  # noqa: N802 - only a site that takes posts (the preview's capture, report and camera).
        if not self.own_host():   # Before any route: another name never learns which paths exist.
            return self._send(403, b"Forbidden")
        site, name = _route(self.path)
        if site is None or getattr(site, "receive", None) is None:
            return self._send(405 if site is not None else 404, b"Not allowed" if site is not None else b"Not found")
        self.site = site
        return site.receive(self, name)

    def own_host(self):
        """Whether the request names this loopback server as its Host (DNS rebinding: another name is refused)."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in {"127.0.0.1:%d" % port, "localhost:%d" % port}

    def _get(self, head):
        if not self.own_host():
            return self._send(403, b"Forbidden", head=head)
        site, name = _route(self.path)
        if site is None:
            return self._send(404, b"Not found", head=head)
        self.site = site
        return site.serve(self, name, head)


class PreviewServer:
    """The live preview, one site on the server (``/<token>/``); ``url`` is what the browser opens. Thread-safe."""

    def __init__(self, extra_files=None, marks=None):
        self.token = secrets.token_urlsafe(16)
        html = (PAGE_ROOT / "index.html").read_text(encoding="utf-8")
        for mark, value in (marks or {}).items():   # The wordmark, inline so the theme colours it.
            html = html.replace(mark, value)
        self._page = html.encode("utf-8")
        self.policy = page_policy(html)
        self.closed = False
        self._changed = threading.Condition()
        self._version = 0
        self._scene = b""
        self._report = b"{}"
        self._extra = dict(extra_files or {})   # Published name -> absolute file (the bundled fonts).
        self.streams = 0                # Open event streams: pages showing the preview now.
        self.captures_asked = 0
        self._capture = None
        self.feedback = {}              # The page's latest report on its web shaders.
        self.viewports = 0              # Viewport pictures published for the page's Compare view.
        self._viewport = b""
        self._viewport_report = b"{}"
        self._compare = None            # The page's latest Compare request, until the main thread takes it.
        self.focuses = 0                # Focus messages published: what Angelo shows, for the page's framing.
        self._frame = None              # What the page frames now, as it last reported it (web_preview_frame).
        self._focus = {"selected": [], "active": None, "camera": None}
        self._server = open_site(self.token, self)   # The one server, shared with session pages (2.0.1).

    @property
    def port(self):
        return self._server.server_address[1]

    @property
    def url(self):
        return "http://127.0.0.1:%d/%s/" % (self.port, self.token)

    @property
    def version(self):
        return self._version

    def publish(self, scene_bytes, report):
        """A new export (or only a new report, with ``scene_bytes`` None): the page reloads it."""
        body = json.dumps(dict(report, version=self._version + 1), ensure_ascii=False).encode("utf-8")
        with self._changed:
            if scene_bytes is not None:
                self._scene = scene_bytes
            self._report = body
            self._version += 1
            self._changed.notify_all()

    def wait_for_change(self, seen, asked, timeout, drawn=None, focused=None):
        """(version, captures asked, viewports) once one moves past what a stream has sent (or the focus, when
        ``focused`` is given), or after ``timeout``."""
        with self._changed:
            if self._version == seen and self.captures_asked == asked and self.viewports == (
                    self.viewports if drawn is None else drawn) and self.focuses == (
                    self.focuses if focused is None else focused) and not self.closed:
                self._changed.wait(timeout)
            return self._version, self.captures_asked, self.viewports

    def receive_compare(self, request):
        """The page's camera for a Compare picture; the main thread takes it (``take_compare``) and draws it."""
        with self._changed:
            self._compare = request

    def take_compare(self):
        with self._changed:
            request, self._compare = self._compare, None
            return request

    def publish_viewport(self, png, report):
        """Angelo's viewport from the page's camera (``png`` None when it couldn't be drawn, with the reason)."""
        body = json.dumps(dict(report, version=self.viewports + 1), ensure_ascii=False).encode("utf-8")
        with self._changed:
            self._viewport = png or b""
            self._viewport_report = body
            self.viewports += 1
            self._changed.notify_all()

    def publish_focus(self, focus):
        """What Angelo shows now, by object name: ``selected`` (names), ``active`` and ``camera`` (a name or None).
        The page frames it on request or while it follows; the scene is not exported again. An unchanged focus is
        not a change. ValueError for anything but these names (never a path or other data)."""
        if not isinstance(focus, dict) or set(focus) != {"selected", "active", "camera"}:
            raise ValueError("a focus has exactly selected, active and camera")
        selected = focus["selected"]
        if not isinstance(selected, list) or not all(isinstance(name, str) for name in selected):
            raise ValueError("selected must be a list of names")
        for field in ("active", "camera"):
            if focus[field] is not None and not isinstance(focus[field], str):
                raise ValueError(field + " must be a name or None")
        focus = {"selected": list(selected), "active": focus["active"], "camera": focus["camera"]}
        with self._changed:
            if focus == self._focus:
                return
            self._focus = focus
            self.focuses += 1
            self._changed.notify_all()

    def page_frame(self):
        """What the page frames, as it last reported it (``web_preview_frame``), or None before its first report."""
        with self._changed:
            return None if self._frame is None else dict(self._frame)

    def focus_bytes(self):
        with self._changed:
            return json.dumps(dict(self._focus, version=self.focuses), ensure_ascii=False).encode("utf-8")

    def viewport_bytes(self):
        with self._changed:
            return self._viewport

    def viewport_report(self):
        with self._changed:
            return self._viewport_report

    def capture(self, timeout):
        """A PNG of the page as the browser shows it now, or None when no page answers within ``timeout``."""
        with self._changed:
            self._capture = None
            self.captures_asked += 1
            self._changed.notify_all()
            self._changed.wait_for(lambda: self._capture is not None or self.closed, timeout)
            return self._capture

    def receive_capture(self, png):
        with self._changed:
            self._capture = png
            self._changed.notify_all()

    def receive_feedback(self, report):
        with self._changed:
            self.feedback = report

    def scene_bytes(self):
        with self._changed:
            return self._scene

    def report_bytes(self):
        with self._changed:
            return self._report

    def static(self, name):
        """(bytes, content type) of a page file, or (None, None): only files inside ``web_preview``."""
        if name == "index.html":
            return self._page, "text/html; charset=utf-8"
        return static_file(PAGE_ROOT, name, self._extra)

    def serve(self, handler, name, head):
        """A GET or HEAD under this preview's path (the server checked its Host)."""
        name = name or "index.html"
        if name == "events":
            return self._events(handler) if not head else handler._send(200, kind="text/event-stream", head=True)
        if name == "report.json":
            return handler._send(200, self.report_bytes(), "application/json; charset=utf-8", head)
        if name == "scene.glb":
            body = self.scene_bytes()
            return handler._send(200 if body else 404, body or b"", "model/gltf-binary", head)
        if name == "viewport.png":
            body = self.viewport_bytes()
            return handler._send(200 if body else 404, body or b"", "image/png", head)
        if name == "focus.json":
            return handler._send(200, self.focus_bytes(), "application/json; charset=utf-8", head)
        if name == "viewport.json":
            return handler._send(200, self.viewport_report(), "application/json; charset=utf-8", head)
        body, kind = self.static(name)
        if body is None:
            return handler._send(404, b"Not found", head=head)
        return handler._send(200, body, kind, head)

    def receive(self, handler, name):
        """The page's capture, shader report and Compare camera: from this page only (its own Host and Origin)."""
        port = handler.server.server_address[1]
        origins = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}
        if not handler.own_host() or handler.headers.get("Origin") not in origins:
            return handler._send(403, b"Forbidden")
        limit = {"capture": MAX_CAPTURE, "feedback": MAX_FEEDBACK, "compare": MAX_COMPARE,
                 "frame": web_preview_frame.MAX_BYTES}.get(name)
        try:
            length = int(handler.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if limit is None:
            return handler._send(404, b"Not found")
        if not 0 < length <= limit:
            return handler._send(413, b"Too large")
        body = handler.rfile.read(length)
        if name == "capture":
            if not body.startswith(PNG):
                return handler._send(400, b"Not a PNG")
            self.receive_capture(body)
        elif name == "frame":   # What the page frames (web_preview_frame): kept only in its checked shape.
            frame = web_preview_frame.parse(body)
            if frame is None:
                return handler._send(400, b"Not a frame report")
            with self._changed:
                self._frame = frame
        else:
            try:
                report = json.loads(body.decode("utf-8"))
            except (UnicodeError, ValueError):
                return handler._send(400, b"Not JSON")
            if not isinstance(report, dict):
                return handler._send(400, b"Not an object")
            if name == "compare":
                self.receive_compare(report)
            else:
                self.receive_feedback(report)
        return handler._send(204)

    def _events(self, handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler._common()
        handler.end_headers()
        seen, asked, drawn, focused = None, self.captures_asked, self.viewports, self.focuses
        self.streams += 1
        try:
            while not self.closed:
                version, wanted, viewport = self.wait_for_change(seen, asked, EVENT_WAIT, drawn, focused)
                if self.closed:
                    handler.wfile.write(b"event: closed\ndata: {}\n\n")
                    break
                if version != seen:
                    seen = version
                    handler.wfile.write(b"event: version\ndata: %d\n\n" % version)
                elif wanted != asked:
                    asked = wanted
                    handler.wfile.write(b"event: capture\ndata: %d\n\n" % wanted)
                elif viewport != drawn:
                    drawn = viewport
                    handler.wfile.write(b"event: viewport\ndata: %d\n\n" % viewport)
                elif self.focuses != focused:
                    focused = self.focuses
                    handler.wfile.write(b"event: focus\ndata: %d\n\n" % focused)
                else:
                    handler.wfile.write(b": keep-alive\n\n")
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.streams -= 1

    def withdraw(self):
        """The person's tab ends (their Stop) while apps' pages keep the exporter: this path answers 404 and its event
        streams end; the export stays for the pages (``scene_bytes``)."""
        if self.closed:
            return
        self.closed = True
        with self._changed:
            self._changed.notify_all()
        close_site(self.token)

    def reopen(self):
        """Served again for the person's next start, under a new token: their old tab stays ended."""
        if not self.closed:
            return
        self.token = secrets.token_urlsafe(16)
        self.closed = False
        self._server = open_site(self.token, self)

    def close(self):
        """Stop serving now; open event streams end; the server stops with its last site. Idempotent."""
        if self.closed:
            return
        self.closed = True
        with self._changed:
            self._changed.notify_all()
        close_site(self.token)

