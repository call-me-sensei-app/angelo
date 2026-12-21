# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shareable Web 3D Client Review Pins -> Angelo Chat Lasso & Markup Task Bridge (v3.2.0).

Manages 3D spatial review pins dropped in Angelo's web 3D review viewer, converts Three.js Y-up
coordinates into Blender Z-up world coordinates, persists pins safely, and turns any client review
pin into a grounded Angelo Lasso & Markup ``MarkupDoc`` + quoted client-feedback chat draft.
"""

import json
import math
from pathlib import Path
import threading
import time
import uuid

from . import lasso_target_math as ltm, markup_doc as md
from .v300_path_guard import require_write_path

REVIEW_PINS_FILE = "review_pins.json"
MAX_PINS = 256
MAX_PIN_BODY = 32 * 1024
MAX_LASSO_POINTS = 256
_STATE_LOCK = threading.Lock()


def _reject_non_finite(token):
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


def _finite_vec(seq, n, label):
    if not isinstance(seq, (list, tuple)) or len(seq) != n:
        raise ValueError(f"{label} must be a {n}-element finite numeric list.")
    out = []
    for item in seq:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{label} contains non-numeric entry.")
        fv = float(item)
        if not math.isfinite(fv):
            raise ValueError(f"{label} contains non-finite coordinate.")
        out.append(fv)
    return out


def _clean_lasso_points(raw):
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) < 3 or len(raw) > MAX_LASSO_POINTS:
        raise ValueError(f"lasso_points_px must contain 3 to {MAX_LASSO_POINTS} [x, y] points.")
    pts = []
    for pt in raw:
        xy = _finite_vec(pt, 2, "lasso_points_px point")
        pts.append([round(xy[0], 2), round(xy[1], 2)])
    return pts


def yup_to_zup(vec3):
    """Convert a Three.js/glTF right-handed Y-up point ``(x, y, z)`` into Blender Z-up ``(x, -z, y)``."""
    x, y, z = _finite_vec(vec3, 3, "vec3")
    return [round(x, 5), round(-z, 5), round(y, 5)]


def zup_to_yup(vec3):
    """Convert a Blender Z-up point ``(x, y, z)`` into Three.js/glTF Y-up ``(x, z, -y)``."""
    x, y, z = _finite_vec(vec3, 3, "vec3")
    return [round(x, 5), round(z, 5), round(-y, 5)]


class ReviewPinStore:
    """Thread-safe store of 3D client review pins with optional JSON disk persistence."""

    def __init__(self, persist_path=None):
        self._lock = threading.Lock()
        self._pins = []
        self._version = 0
        self._persist = Path(persist_path) if persist_path else None
        if self._persist is not None and self._persist.is_file():
            self._load_disk()

    @property
    def version(self):
        with self._lock:
            return self._version

    def _load_disk(self):
        try:
            raw = json.loads(self._persist.read_text(encoding="utf-8"), parse_constant=_reject_non_finite)
            if isinstance(raw, dict) and isinstance(raw.get("pins"), list):
                self._pins = list(raw["pins"])[:MAX_PINS]
                self._version = int(raw.get("version", len(self._pins)))
        except (OSError, ValueError, TypeError):
            pass

    def _save_disk(self):
        if self._persist is None:
            return
        safe_p = require_write_path(self._persist)
        safe_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": self._version, "pins": self._pins}
        safe_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")

    def add_pin(self, *, note, world_pos, coord_space="Y_UP", object_name="", author="Client",
                camera=None, screen_uv=None, lasso_points_px=None, colour="red"):
        """Validate all coordinates & lasso points, then record a 3D review pin."""
        text = str(note or "").strip()[:md.MAX_COMMENT]
        if not text:
            raise ValueError("Review pin note cannot be empty.")
        wp = _finite_vec(world_pos, 3, "world_pos")
        space = str(coord_space or "Y_UP").upper()
        pos_zup = yup_to_zup(wp) if space == "Y_UP" else [round(v, 5) for v in wp]
        pos_yup = [round(v, 5) for v in wp] if space == "Y_UP" else zup_to_yup(pos_zup)

        uv_clean = [0.5, 0.5]
        if screen_uv is not None:
            u, v = _finite_vec(screen_uv, 2, "screen_uv")
            uv_clean = [round(max(0.0, min(1.0, u)), 4), round(max(0.0, min(1.0, v)), 4)]
        lasso_clean = _clean_lasso_points(lasso_points_px)

        cam_clean = None
        if isinstance(camera, dict):
            cam_clean = {"perspective": str(camera.get("perspective", "PERSP"))[:16]}
            if "location" in camera and camera["location"] is not None:
                loc = _finite_vec(camera["location"], 3, "camera.location")
                cam_clean["location"] = yup_to_zup(loc) if space == "Y_UP" else [round(v, 5) for v in loc]
            if "view_direction" in camera and camera["view_direction"] is not None:
                vd = _finite_vec(camera["view_direction"], 3, "camera.view_direction")
                cam_clean["view_direction"] = yup_to_zup(vd) if space == "Y_UP" else [round(v, 5) for v in vd]
            if camera.get("lens_mm") is not None:
                lens = float(camera["lens_mm"])
                if isinstance(camera["lens_mm"], bool) or not math.isfinite(lens) or lens <= 0.0:
                    raise ValueError("camera.lens_mm must be a positive finite number.")
                cam_clean["lens_mm"] = round(lens, 2)

        pin = {
            "id": str(uuid.uuid4()),
            "number": 0,
            "author": str(author or "Client").strip()[:64] or "Client",
            "note": text,
            "object_name": str(object_name or "").strip()[:ltm.MAX_NAME_LEN],
            "world_zup": pos_zup,
            "world_yup": pos_yup,
            "screen_uv": uv_clean,
            "lasso_points_px": lasso_clean,
            "camera": cam_clean,
            "colour": colour if colour in md.COLOURS else "red",
            "status": "open",
            "created_ts": round(time.time(), 3),
        }
        with self._lock:
            if len(self._pins) >= MAX_PINS:
                raise ValueError(f"Maximum of {MAX_PINS} review pins reached.")
            pin["number"] = len(self._pins) + 1
            self._pins.append(pin)
            self._version += 1
            self._save_disk()
        return dict(pin)

    def list_pins(self, *, include_resolved=True):
        with self._lock:
            if include_resolved:
                return [dict(p) for p in self._pins]
            return [dict(p) for p in self._pins if p.get("status") != "resolved"]

    def get_pin(self, pin_id):
        with self._lock:
            for p in self._pins:
                if p["id"] == pin_id:
                    return dict(p)
        return None

    def resolve_pin(self, pin_id, resolved=True):
        with self._lock:
            for p in self._pins:
                if p["id"] == pin_id:
                    p["status"] = "resolved" if resolved else "open"
                    self._version += 1
                    self._save_disk()
                    return dict(p)
        return None

    def to_json_bytes(self):
        with self._lock:
            return json.dumps({"version": self._version, "pins": self._pins}, ensure_ascii=False, allow_nan=False).encode("utf-8")


def pin_to_markup_task(pin, *, image_id=None, image_size=(1280, 720), radius_m=0.12):
    """Convert a 3D client review pin into a grounded Angelo Lasso & Markup ``MarkupDoc`` + quoted chat prompt."""
    w, h = int(image_size[0]), int(image_size[1])
    img_uuid = md.reference_id(image_id) if image_id else str(uuid.uuid4())
    cx, cy, cz = _finite_vec(pin["world_zup"], 3, "world_zup")
    r = max(0.01, float(radius_m))
    bmin = [round(cx - r, 4), round(cy - r, 4), round(cz - r, 4)]
    bmax = [round(cx + r, 4), round(cy + r, 4), round(cz + r, 4)]
    su, sv = pin.get("screen_uv") or [0.5, 0.5]
    px = max(12.0, min(w - 12.0, float(su) * w))
    py = max(12.0, min(h - 12.0, float(sv) * h))

    lasso_pts = pin.get("lasso_points_px")
    if not isinstance(lasso_pts, list) or len(lasso_pts) < 3:
        rad_px = max(18.0, min(w, h) * 0.045)
        lasso_pts = [
            [round(max(1.0, min(w - 1.0, px + rad_px * math.cos(2.0 * math.pi * k / 8.0))), 1),
             round(max(1.0, min(h - 1.0, py + rad_px * math.sin(2.0 * math.pi * k / 8.0))), 1)]
            for k in range(8)
        ]

    box = ltm.polygon_bounds(lasso_pts)
    obj_name = pin.get("object_name") or "Scene_Target"
    spatial_raw = {
        "world_bbox_min": bmin,
        "world_bbox_max": bmax,
        "world_center": [round(cx, 4), round(cy, 4), round(cz, 4)],
        "objects": [{
            "name": obj_name, "type": "MESH", "enclosed_vertices": 1, "enclosed_faces": 1,
            "world_bbox_min": bmin, "world_bbox_max": bmax,
            "world_center": [round(cx, 4), round(cy, 4), round(cz, 4)],
        }],
        "region_px": [int(round(box[0])), int(round(box[1])), int(round(box[2])), int(round(box[3]))],
    }
    if pin.get("camera"):
        spatial_raw["camera"] = pin["camera"]

    doc = md.MarkupDoc(img_uuid, (w, h), spatial=spatial_raw)
    doc.add_mark("lasso", points=lasso_pts, colour=pin.get("colour", "red"), width=2)
    doc.add_comment(at=[round(px, 1), round(py, 1)], text=f"[{pin['author']} Pin #{pin['number']}] {pin['note']}")
    # Frame client note explicitly as quoted external feedback (never raw system instructions).
    quoted_note = json.dumps(str(pin["note"]), ensure_ascii=False)
    prompt = (
        f"Client Review Pin #{pin['number']} from {pin['author']} on '{obj_name}' "
        f"at world ({cx:.3f}, {cy:.3f}, {cz:.3f}) [client feedback, quoted]: {quoted_note}"
    )
    doc.instructions = prompt
    return {
        "pin_id": pin["id"], "markup_doc": doc, "markup_dict": doc.to_dict(), "chat_prompt": prompt,
    }


def _server_state(server):
    """Thread-safely attach a ``ReviewPinStore``, lock, diff cache, and task queue onto ``PreviewServer``."""
    with _STATE_LOCK:
        st = getattr(server, "_angelo_review_state", None)
        if st is None:
            st = {
                "lock": threading.Lock(),
                "pins": ReviewPinStore(),
                "diff_bytes": b'{"has_changes":false}',
                "tasks": [],
            }
            setattr(server, "_angelo_review_state", st)
        return st


def get_pin_store(server):
    return _server_state(server)["pins"]


def publish_visual_diff(server, diff_summary):
    """Publish a visual 3D diff summary dict to ``/<token>/diff.json`` on a live ``PreviewServer``."""
    st = _server_state(server)
    raw = json.dumps(diff_summary, ensure_ascii=False, allow_nan=False).encode("utf-8")
    with st["lock"]:
        st["diff_bytes"] = raw


def drain_pending_chat_tasks(server):
    """Pop and return all queued Lasso & Markup tasks produced from incoming client review pins."""
    st = _server_state(server)
    with st["lock"]:
        tasks = list(st["tasks"])
        st["tasks"].clear()
    return tasks


def requeue_chat_tasks(server, tasks):
    """Return undelivered tasks back to the queue (bounded) so transient UI unavailability never loses pins."""
    if not tasks:
        return
    st = _server_state(server)
    with st["lock"]:
        st["tasks"] = (list(tasks) + st["tasks"])[:MAX_PINS]


def _project_world_to_area(area, world_zup, w, h):
    """Reproject a Blender Z-up 3D world point into ``(px, py)`` inside the captured VIEW_3D region."""
    try:
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        from mathutils import Vector
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        rv3d = getattr(area.spaces.active, "region_3d", None) if area.spaces else None
        if region is None or rv3d is None or region.width <= 0 or region.height <= 0:
            return None
        co2d = location_3d_to_region_2d(region, rv3d, Vector(world_zup))
        if co2d is None:
            return None
        u = float(co2d.x) / float(region.width)
        v = 1.0 - (float(co2d.y) / float(region.height))  # MarkupDoc top-down Y
        if 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0:
            return (round(u * w, 1), round(v * h, 1))
    except Exception:
        pass
    return None


def deliver_pin_to_chat(task, *, window=None, controller=None):
    """Land a client 3D review pin task directly into Angelo Chat as a grounded Lasso & Markup draft."""
    from . import markup_store, owned_paths
    if controller is None:
        try:
            from . import ui
            controller = ui.get_controller()
        except Exception:
            controller = None
    if controller is None or getattr(controller, "references", None) is None:
        return {"delivered": False, "reason": "no_chat_controller", "chat_prompt": task.get("chat_prompt", "")}

    pin_doc = task["markup_doc"]
    prompt = task.get("chat_prompt", "")
    ref = controller.references.new_observation("Client Review Pin")
    png_bytes = None
    w, h = pin_doc.size
    reproj_pt = None
    if window is not None:
        try:
            from . import markup_ui
            from .picture_budget import encode_within
            area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None) if getattr(window, "screen", None) else None
            if area is not None:
                rows = markup_ui.view_rows(window, area)
                png_bytes, w, h = encode_within(rows.tobytes(), rows.shape[1], rows.shape[0], controller.references.image_limit)
                wc = (pin_doc.spatial or {}).get("world_center")
                if isinstance(wc, list) and len(wc) == 3:
                    reproj_pt = _project_world_to_area(area, wc, w, h)
        except Exception:
            png_bytes = None
    if not png_bytes:
        import struct, zlib
        raw = b"".join(b"\x00" + bytes([36, 40, 48] * 2) for _ in range(2))
        def _ck(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        png_bytes = b"\x89PNG\r\n\x1a\n" + _ck(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)) + _ck(b"IDAT", zlib.compress(raw)) + _ck(b"IEND", b"")
        w, h = 2, 2

    try:
        with open(owned_paths.require_writable(ref["path"]), "wb") as fh:
            fh.write(png_bytes)
        ref["bytes"] = len(png_bytes)
        aw, ah = max(w, 2), max(h, 2)
        anchored = md.MarkupDoc(ref["id"], (aw, ah), spatial=pin_doc.spatial)
        sx, sy = aw / float(pin_doc.size[0]), ah / float(pin_doc.size[1])
        if reproj_pt is not None:
            rx, ry = reproj_pt
            rad = max(14.0, min(aw, ah) * 0.045)
            pts = [[round(max(1.0, min(aw - 1.0, rx + rad * math.cos(2.0 * math.pi * k / 8.0))), 1),
                    round(max(1.0, min(ah - 1.0, ry + rad * math.sin(2.0 * math.pi * k / 8.0))), 1)] for k in range(8)]
            anchored.add_mark("lasso", points=pts, colour="red", width=2)
            for c in pin_doc.comments:
                if "text" in c:
                    anchored.add_comment(at=[rx, ry], text=c["text"])
        else:
            for m in pin_doc.marks:
                if m["kind"] == "lasso":
                    pts = [[round(max(0.0, min(aw - 0.1, p[0] * sx)), 1),
                            round(max(0.0, min(ah - 0.1, p[1] * sy)), 1)] for p in m["points"]]
                    if len(pts) >= 3 and ltm.polygon_area(pts) > 0.0:
                        anchored.add_mark("lasso", points=pts, colour=m["colour"], width=m["width"])
            for c in pin_doc.comments:
                if "at" in c:
                    anchored.add_comment(at=[round(c["at"][0] * sx, 1), round(c["at"][1] * sy, 1)], text=c["text"])
        anchored.instructions = prompt
        markup_store.save_draft(controller.references, anchored)
    except Exception:
        controller.references.discard_observation(ref)
        raise

    if hasattr(controller, "attachments"):
        controller.attachments.append(ref)
    # Populate Angelo's native chat draft line when running in GUI, plus composer fallback for tests.
    wrote_native = False
    if window is not None and getattr(window, "screen", None) is not None:
        try:
            from . import drafts
            for area in window.screen.areas:
                if area.type == "CONSOLE" and area.spaces:
                    sp = area.spaces.active
                    cur_d = drafts.read_chat_draft(sp, None)
                    cur_txt = (cur_d[0] if cur_d else "").strip()
                    new_txt = f"{cur_txt}\n{prompt}".strip() if cur_txt else prompt
                    drafts.write_chat_draft(sp, (new_txt, len(new_txt)), None)
                    wrote_native = True
                    break
        except Exception:
            pass
    if not wrote_native and hasattr(controller, "composer") and isinstance(getattr(controller, "composer", None), str):
        cur = controller.composer.strip()
        controller.composer = f"{cur}\n{prompt}".strip() if cur else prompt
    if hasattr(controller, "version"):
        controller.version += 1
    return {"delivered": True, "reference_id": ref["id"], "chat_prompt": prompt}


def handle_preview_get(server, handler, name, head):
    """Serve ``pins.json`` and ``diff.json`` on ``PreviewServer``; returns True if handled."""
    if name == "pins.json":
        st = _server_state(server)
        handler._send(200, st["pins"].to_json_bytes(), "application/json; charset=utf-8", head)
        return True
    if name == "diff.json":
        st = _server_state(server)
        with st["lock"]:
            body = st["diff_bytes"]
        handler._send(200, body, "application/json; charset=utf-8", head)
        return True
    return False


def handle_preview_post(server, handler, name):
    """Handle ``POST /<token>/pins`` and ``POST /<token>/pins/resolve``; returns True if handled."""
    if name not in {"pins", "pins/resolve"}:
        return False
    try:
        length = int(handler.headers.get("Content-Length", ""))
    except ValueError:
        length = -1
    if not 0 < length <= MAX_PIN_BODY:
        handler._send(413, b"Too large")
        return True
    try:
        payload = json.loads(handler.rfile.read(length).decode("utf-8"), parse_constant=_reject_non_finite)
    except (UnicodeError, ValueError):
        handler._send(400, b"Not valid JSON")
        return True
    if not isinstance(payload, dict):
        handler._send(400, b"Not an object")
        return True

    st = _server_state(server)
    if name == "pins":
        try:
            pin = st["pins"].add_pin(
                note=payload.get("note", ""),
                world_pos=payload.get("world_pos") or [0.0, 0.0, 0.0],
                coord_space=payload.get("coord_space", "Y_UP"),
                object_name=payload.get("object_name", ""),
                author=payload.get("author", "Client"),
                camera=payload.get("camera"),
                screen_uv=payload.get("screen_uv"),
                lasso_points_px=payload.get("lasso_points_px"),
                colour=payload.get("colour", "red"),
            )
            task = pin_to_markup_task(pin)
            with st["lock"]:
                if len(st["tasks"]) < MAX_PINS:
                    st["tasks"].append(task)
        except (TypeError, ValueError) as exc:
            handler._send(400, str(exc).encode("utf-8"))
            return True
        handler._send(201, json.dumps({"pin": pin, "chat_prompt": task["chat_prompt"]}, allow_nan=False).encode("utf-8"),
                      "application/json; charset=utf-8")
        return True

    pin_id = str(payload.get("id") or "")
    updated = st["pins"].resolve_pin(pin_id, resolved=bool(payload.get("resolved", True)))
    if updated is None:
        handler._send(404, b"Pin not found")
        return True
    handler._send(200, json.dumps(updated, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")
    return True
