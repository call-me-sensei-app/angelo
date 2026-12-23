# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib Three.js preview HTTP site for ``angelo-server`` (``/v1/preview/<token>/``, ``NO_NUMPY_OK``)."""

import base64
import json
from pathlib import Path
import secrets
import threading
import time
import urllib.parse

from . import web_preview_frame
from .web_preview_server import (
    EVENT_WAIT,
    MAX_CAPTURE,
    MAX_COMPARE,
    MAX_FEEDBACK,
    PAGE_ROOT,
    PNG,
    page_policy,
    static_file,
)

MAX_PREVIEW_STREAMS = 16
MAX_STREAM_SECONDS = 3600.0

DEFAULT_PAGE_STRINGS = {
    "title": "Headless Live Preview",
    "live": "Live",
    "parked": "Sleeping · Scene saved",
    "waking": "Restoring scene...",
    "updating": "Updating...",
    "offline": "Angelo closed the preview",
    "failed": "The last export failed; showing the previous preview",
    "budget": "Size budget",
    "download": "Download",
    "triangles": "Triangles",
    "draw_calls": "Draw calls",
    "textures": "Textures",
    "merged": "Merged objects",
    "carry": "What doesn't carry over",
    "none": "Nothing found that won't carry over",
    "fix": "Fix",
    "settings": "Export settings",
    "meshes": "Meshes",
    "images": "Images",
    "disclaimer": (
        "This is Three.js in your browser streamed from headless Angelo: "
        "lighting, shadows and reflections differ from Cycles renders."
    ),
    "empty": "The scene has nothing the web preview can show yet",
    "updated": "Updated {time}",
    "fold": "Hide details",
    "unfold": "Show details",
    "hide": "Hide the report",
    "show": "Show the report",
    "tone": "Tone mapping",
    "exposure": "Exposure",
    "world": "World",
    "world_color": "Colour",
    "world_hdri": "HDRI {size}",
    "world_baked": "Baked {size}",
    "world_pending": "Making the World's picture...",
    "world_none": "None",
    "light_world": "World light",
    "light_studio": "Studio light",
    "background": "Background",
    "compare": "Compare with Angelo",
    "compare_done": "Done",
    "wipe": "Wipe",
    "difference": "Difference",
    "capturing": "Drawing Angelo's render...",
    "angelo_side": "Angelo render",
    "web_side": "Three.js",
    "average_difference": "Average difference {value}%",
    "compare_failed": "Angelo couldn't render a comparison: {reason}",
    "frame_camera": "Camera",
    "frame_selection": "Selection",
    "frame_all": "All",
    "frame_follow": "Follow Angelo's selection",
    "frame_missing": "The selection isn't in the preview",
}


def default_wordmark():
    try:
        from .team_page_art import WORDMARK
        return WORDMARK
    except Exception:  # noqa: BLE001
        return "<span>Angelo</span>"


def default_fonts():
    """Resolve bundled Inter.woff2 without importing ``bpy`` (works in supervisor & worker)."""
    here = Path(__file__).resolve()
    candidates = []
    if len(here.parents) > 3:
        ver_root = here.parents[3]
        candidates.append(ver_root / "datafiles" / "fonts" / "Inter.woff2")
        candidates.append(ver_root / "release" / "datafiles" / "fonts" / "Inter.woff2")
    for cand in candidates:
        if cand.is_file():
            return {"fonts/Inter.woff2": str(cand)}
    return {}


def validate_frame_ancestors(raw):
    """Validate optional ``frame-ancestors`` origins (strict explicit ``https://`` origins only)."""
    if not raw:
        return ()
    items = raw.replace(",", " ").split() if isinstance(raw, str) else list(raw)
    valid = []
    for item in items:
        s = str(item or "").strip().rstrip("/")
        if not s:
            continue
        pu = urllib.parse.urlparse(s)
        if pu.scheme != "https" or not pu.netloc or pu.path or pu.query or pu.fragment or "*" in pu.netloc:
            raise ValueError(f"Invalid preview frame-ancestors origin (explicit https:// origin required): {s!r}")
        origin = f"https://{pu.netloc}"
        if origin not in valid:
            valid.append(origin)
    return tuple(valid)


class HeadlessPreviewSite:
    """Thread-safe Three.js live preview site mountable on ``angelo_server`` (``/v1/preview/<token>/``).

    Pure standard library (zero ``bpy`` dependency). Enforces strict CSP, token isolation,
    bounded SSE streams (automatically closed when parked for serverless scale-to-zero), and
    live reloads without exposing any other session or server route.
    """

    def __init__(self, *, token=None, extra_files=None, marks=None, session_id="",
                 max_streams=MAX_PREVIEW_STREAMS, max_stream_seconds=MAX_STREAM_SECONDS,
                 frame_ancestors=None):
        self.token = str(token or secrets.token_urlsafe(18))
        self.session_id = str(session_id or "")
        self.max_streams = max(1, int(max_streams))
        self.max_stream_seconds = max(1.0, float(max_stream_seconds))
        self.frame_ancestors = validate_frame_ancestors(frame_ancestors)
        html = (PAGE_ROOT / "index.html").read_text(encoding="utf-8")
        applied_marks = {"<!--WORDMARK-->": default_wordmark()}
        if marks:
            applied_marks.update(marks)
        for mark, value in applied_marks.items():
            html = html.replace(mark, value)
        self._page = html.encode("utf-8")
        base_policy = page_policy(html)
        if self.frame_ancestors:
            anc = " ".join(self.frame_ancestors)
            self.policy = base_policy.replace("frame-ancestors 'none'", f"frame-ancestors 'self' {anc}")
        else:
            self.policy = base_policy
        self._extra = dict(default_fonts() if extra_files is None else extra_files)
        self.closed = False
        self._parked = False
        self._waking = False
        self._changed = threading.Condition()
        self._version = 0
        self._scene = b""
        self._headless_caps = {"compare": False, "pins": False, "diff": False}
        self._report = json.dumps(
            {"status": "ok", "version": 0, "scene_version": 0, "lang": "en",
             "capabilities": self._headless_caps,
             "strings": DEFAULT_PAGE_STRINGS, "budget": {}, "findings": [], "settings": {}},
            ensure_ascii=False,
        ).encode("utf-8")
        self._focus = {"selected": [], "active": None, "camera": None}
        self._viewport = b""
        self._viewport_report = b"{}"
        self.focuses = 0
        self.viewports = 0
        self.captures_asked = 0
        self._capture = None
        self.feedback = {}
        self._frame = None
        self.streams = 0

    @property
    def version(self):
        return self._version

    def publish(self, scene_bytes, report=None, *, focus=None):
        """Publish new ``scene.glb`` bytes and report; wakes all open SSE browser clients."""
        with self._changed:
            if self.closed:
                return self._version
            next_v = self._version + 1
            self._parked = False
            self._waking = False
            if scene_bytes is not None:
                self._scene = bytes(scene_bytes)
            if report is not None:
                merged = dict(report)
                merged.setdefault("strings", DEFAULT_PAGE_STRINGS)
                merged.setdefault("lang", "en")
                merged.setdefault("capabilities", self._headless_caps)
                merged["version"] = next_v
                self._report = json.dumps(merged, ensure_ascii=False).encode("utf-8")
            if isinstance(focus, dict) and set(focus) >= {"selected", "active", "camera"}:
                clean_focus = {
                    "selected": [str(s) for s in (focus.get("selected") or [])],
                    "active": None if focus.get("active") is None else str(focus["active"]),
                    "camera": None if focus.get("camera") is None else str(focus["camera"]),
                }
                if clean_focus != self._focus:
                    self._focus = clean_focus
                    self.focuses += 1
            self._version = next_v
            self._changed.notify_all()
            return next_v

    def publish_from_result(self, export_result):
        """Publish directly from ``export_headless_preview`` result dict (path or base64)."""
        if not isinstance(export_result, dict):
            return self._version
        glb_bytes = None
        if export_result.get("glb_b64"):
            glb_bytes = base64.b64decode(str(export_result["glb_b64"]).encode("ascii"))
        elif export_result.get("glb_path"):
            p = Path(str(export_result["glb_path"]))
            if p.is_file():
                glb_bytes = p.read_bytes()
        if glb_bytes is None and not export_result.get("report"):
            return self._version
        return self.publish(glb_bytes, export_result.get("report"), focus=export_result.get("focus"))

    def publish_viewport(self, png_bytes, report):
        with self._changed:
            body = json.dumps(dict(report or {}, version=self.viewports + 1), ensure_ascii=False).encode("utf-8")
            self._viewport = bytes(png_bytes) if png_bytes else b""
            self._viewport_report = body
            self.viewports += 1
            self._changed.notify_all()

    def _send(self, handler, status, body=b"", kind="text/plain; charset=utf-8", head=False, *, close=False):
        if close:
            handler.close_connection = True
        handler.send_response(int(status))
        handler.send_header("Content-Type", kind)
        handler.send_header("Content-Length", str(len(body)))
        if close:
            handler.send_header("Connection", "close")
        self._security_headers(handler)
        handler.end_headers()
        if not head and body:
            handler.wfile.write(body)

    def snapshot_bytes(self):
        """Return ``(scene_glb_bytes, report_json_bytes)`` for durable parked-session persistence."""
        with self._changed:
            return bytes(self._scene), bytes(self._report)

    def mark_parked(self, *, parked_at=None):
        """Mark preview as parked/sleeping and close open SSE streams so serverless instances scale to zero."""
        with self._changed:
            if self.closed:
                return
            self._parked = True
            self._waking = False
            try:
                rep = json.loads(self._report.decode("utf-8"))
            except Exception:  # noqa: BLE001
                rep = {}
            rep["status"] = "parked"
            rep["parked_at"] = float(parked_at) if parked_at is not None else time.time()
            rep.setdefault("strings", DEFAULT_PAGE_STRINGS)
            rep.setdefault("capabilities", self._headless_caps)
            rep["scene_available"] = bool(self._scene)
            self._report = json.dumps(rep, ensure_ascii=False).encode("utf-8")
            self._changed.notify_all()

    def mark_waking(self):
        """Announce that a parked session is restoring its Blender worker."""
        with self._changed:
            if self.closed:
                return
            self._waking = True
            try:
                rep = json.loads(self._report.decode("utf-8"))
            except Exception:  # noqa: BLE001
                rep = {}
            rep["status"] = "waking"
            rep.setdefault("strings", DEFAULT_PAGE_STRINGS)
            rep.setdefault("capabilities", self._headless_caps)
            self._report = json.dumps(rep, ensure_ascii=False).encode("utf-8")
            self._changed.notify_all()

    def _security_headers(self, handler):
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Security-Policy", self.policy)
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Referrer-Policy", "no-referrer")
        corp = "cross-origin" if self.frame_ancestors else "same-origin"
        handler.send_header("Cross-Origin-Resource-Policy", corp)

    def static(self, name):
        if name in ("", "index.html"):
            return self._page, "text/html; charset=utf-8"
        return static_file(PAGE_ROOT, name, self._extra)

    def serve_http(self, handler, name, head=False):
        """Serve GET/HEAD requests for ``name`` inside this preview site."""
        if self.closed:
            return self._send(handler, 404, b"Preview closed", head=head)
        clean = str(name or "").lstrip("/") or "index.html"
        if clean == "events":
            if head:
                return self._send(handler, 200, b"", "text/event-stream", head=True)
            return self._stream_events(handler)
        if clean == "report.json":
            with self._changed:
                body = self._report
            return self._send(handler, 200, body, "application/json; charset=utf-8", head=head)
        if clean == "scene.glb":
            with self._changed:
                body = self._scene
            return self._send(handler, 200 if body else 404, body, "model/gltf-binary", head=head)
        if clean == "focus.json":
            with self._changed:
                body = json.dumps(dict(self._focus, version=self.focuses), ensure_ascii=False).encode("utf-8")
            return self._send(handler, 200, body, "application/json; charset=utf-8", head=head)
        if clean == "viewport.png":
            with self._changed:
                body = self._viewport
            return self._send(handler, 200 if body else 404, body, "image/png", head=head)
        if clean == "viewport.json":
            with self._changed:
                body = self._viewport_report
            return self._send(handler, 200, body, "application/json; charset=utf-8", head=head)
        body, kind = self.static(clean)
        if body is None:
            return self._send(handler, 404, b"Not found", head=head)
        return self._send(handler, 200, body, kind, head=head)

    def receive_http(self, handler, name):
        """Accept bounded browser POST callbacks (``feedback``, ``frame``, ``capture``, ``compare``)."""
        if self.closed:
            return self._send(handler, 404, b"Preview closed", close=True)
        clean = str(name or "").lstrip("/")
        limit = {
            "capture": MAX_CAPTURE,
            "feedback": MAX_FEEDBACK,
            "compare": MAX_COMPARE,
            "frame": web_preview_frame.MAX_BYTES,
        }.get(clean)
        if limit is None:
            return self._send(handler, 404, b"Not found", close=True)
        try:
            length = int(handler.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if not 0 < length <= limit:
            return self._send(handler, 413, b"Payload too large", close=True)
        body = handler.rfile.read(length)
        if clean == "capture":
            if not body.startswith(PNG):
                return self._send(handler, 400, b"Not a PNG")
            with self._changed:
                self._capture = body
                self._changed.notify_all()
        elif clean == "frame":
            parsed = web_preview_frame.parse(body)
            if parsed is None:
                return self._send(handler, 400, b"Invalid frame")
            with self._changed:
                self._frame = parsed
        else:
            try:
                obj = json.loads(body.decode("utf-8"))
            except (UnicodeError, ValueError):
                return self._send(handler, 400, b"Invalid JSON")
            if not isinstance(obj, dict):
                return self._send(handler, 400, b"JSON object required")
            if clean == "feedback":
                with self._changed:
                    self.feedback = obj
            elif clean == "compare":
                self.publish_viewport(None, {
                    "ok": False,
                    "request": obj.get("id"),
                    "error": "Compare render is not active for this headless session",
                })
        return self._send(handler, 204)

    def _stream_events(self, handler):
        with self._changed:
            if self.closed:
                return self._send(handler, 404, b"Preview closed", close=True)
            if self.streams >= self.max_streams:
                return self._send(handler, 503, b"Too many preview event streams", close=True)
            self.streams += 1
        handler.close_connection = True
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Connection", "close")
        self._security_headers(handler)
        handler.end_headers()
        seen, asked, drawn, focused = None, self.captures_asked, self.viewports, self.focuses
        deadline = time.monotonic() + self.max_stream_seconds
        try:
            while not self.closed and time.monotonic() < deadline:
                with self._changed:
                    if (self._version == seen and self.captures_asked == asked
                            and self.viewports == drawn and self.focuses == focused
                            and not self.closed and not self._parked):
                        remaining = max(0.05, min(EVENT_WAIT, deadline - time.monotonic()))
                        self._changed.wait(remaining)
                    version = self._version
                    wanted = self.captures_asked
                    viewport = self.viewports
                    focus_v = self.focuses
                    closed = self.closed
                    parked = self._parked
                if closed:
                    handler.wfile.write(b"event: closed\ndata: {}\n\n")
                    handler.wfile.flush()
                    break
                if parked:
                    handler.wfile.write(b'event: parked\ndata: {"state":"parked"}\n\n')
                    handler.wfile.flush()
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
                elif focus_v != focused:
                    focused = focus_v
                    handler.wfile.write(b"event: focus\ndata: %d\n\n" % focus_v)
                else:
                    handler.wfile.write(b": keep-alive\n\n")
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self._changed:
                self.streams = max(0, self.streams - 1)

    def close(self):
        with self._changed:
            if self.closed:
                return
            self.closed = True
            self._changed.notify_all()
