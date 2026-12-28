# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform GPU modal 4-corner & curved-edge Photo Peel Quad Picker with vectorized 4x loupe."""

import math
import os

import bpy
from bpy.props import StringProperty
import gpu
from gpu_extras.batch import batch_for_shader
import numpy as np

from ... import card_host, image_to_pbr_blender as ibl
from ...image_to_pbr_filters import linear_to_srgb, sanitize_rgba
from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_
from ...v300_path_guard import require_read_path
from . import geometry as geom

# Exact match with geometry.py Coons edges:
# top: u in [0,1] (0->1), right: v in [0,1] (1->2), bottom: u in [0,1] (3->2), left: v in [0,1] (0->3)
_EDGE_PAIRS = (("top", 0, 1), ("right", 1, 2), ("bottom", 3, 2), ("left", 0, 3))
_EDGE_UV_FN = {
    "top": lambda t: (t, 0.0),
    "right": lambda t: (1.0, t),
    "bottom": lambda t: (t, 1.0),
    "left": lambda t: (0.0, t),
}


def _ui_scale(context):
    try:
        return max(0.75, min(3.0, float(context.preferences.system.ui_scale)))
    except Exception:  # noqa: BLE001
        return 1.0


def _shader_2d(kind="UNIFORM_COLOR"):
    return gpu.shader.from_builtin(kind)


def _draw_polyline(pts_2d, color, width=2.0, region=None):
    if len(pts_2d) < 2:
        return
    try:
        sh = _shader_2d("POLYLINE_UNIFORM_COLOR")
        sh.bind()
        if region is not None:
            sh.uniform_float("viewportSize", (float(region.width), float(region.height)))
        sh.uniform_float("lineWidth", float(width))
        sh.uniform_float("color", color)
        batch_for_shader(sh, "LINE_STRIP", {"pos": pts_2d}).draw(sh)
    except Exception:  # noqa: BLE001
        sh = _shader_2d("UNIFORM_COLOR")
        sh.bind()
        sh.uniform_float("color", color)
        gpu.state.line_width_set(float(width))
        batch_for_shader(sh, "LINE_STRIP", {"pos": pts_2d}).draw(sh)


def _draw_disc(cx, cy, r, color, segs=20):
    verts = [(cx, cy)]
    for i in range(segs + 1):
        a = 2.0 * math.pi * i / float(segs)
        verts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    sh = _shader_2d("UNIFORM_COLOR")
    sh.bind()
    sh.uniform_float("color", color)
    batch_for_shader(sh, "TRI_FAN", {"pos": verts}).draw(sh)


def _draw_textured_rect(tex, x0, y0, x1, y1):
    sh = _shader_2d("IMAGE")
    sh.bind()
    sh.uniform_sampler("image", tex)
    pos = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    uv = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    batch_for_shader(sh, "TRI_FAN", {"pos": pos, "texCoord": uv}).draw(sh)


def _upload_gpu_texture(rgba_f32):
    """Upload a bottom-up float32 (H, W, 4) array to a GPUTexture without expensive .tolist() conversion."""
    arr = np.ascontiguousarray(rgba_f32, dtype=np.float32)
    h, w = int(arr.shape[0]), int(arr.shape[1])
    buf = gpu.types.Buffer("FLOAT", arr.size, arr.ravel())
    return gpu.types.GPUTexture((w, h), format="RGBA8", data=buf)


def _get_active_pbr_card():
    try:
        from ... import image_to_pbr_ui as i2ui
        return i2ui._active_i2pbr_card()
    except Exception:  # noqa: BLE001
        return None


class ANGELO_OT_image_to_pbr_pick_quad(bpy.types.Operator):
    """Mark 4 perspective corners & optional curved-edge bends on a photo with a vectorized 4x magnifier loupe."""

    bl_idname = "angelo.image_to_pbr_pick_quad"
    bl_label = "Photo Peel: Pick 4-Corner Surface Quad"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="Photo Path", default="", subtype="FILE_PATH")

    def _region_photo_rect(self, region, scale):
        rw, rh = max(1, region.width), max(1, region.height)
        pad = int(round(48 * scale))
        avail_w = max(64, rw - 2 * pad)
        avail_h = max(64, rh - 2 * pad - int(round(28 * scale)))
        img_aspect = float(self._img_w) / float(max(self._img_h, 1))
        if avail_w / float(avail_h) >= img_aspect:
            dh = avail_h
            dw = dh * img_aspect
        else:
            dw = avail_w
            dh = dw / max(img_aspect, 1e-4)
        x0 = 0.5 * (rw - dw)
        y0 = 0.5 * (rh - dh)
        return x0, y0, x0 + dw, y0 + dh

    def _norm_to_screen(self, nx, ny, rect):
        x0, y0, x1, y1 = rect
        return x0 + nx * (x1 - x0), y1 - ny * (y1 - y0)

    def _screen_to_norm(self, mx, my, rect):
        x0, y0, x1, y1 = rect
        nx = (mx - x0) / max(x1 - x0, 1.0)
        ny = (y1 - my) / max(y1 - y0, 1.0)
        return max(-0.25, min(1.25, nx)), max(-0.25, min(1.25, ny))

    def _handle_screen_pos(self, ename, t_val, rect):
        """Evaluate exact perspective + Coons position on photo for bend handle ``(ename, t_val)``."""
        u_pt, v_pt = _EDGE_UV_FN[ename](t_val)
        try:
            sx, sy = geom.map_uv_to_photo(
                np.array([u_pt], dtype=np.float32),
                np.array([v_pt], dtype=np.float32),
                self._corners,
                edge_bends=self._bends,
                preserve_rotation=True,
            )
            return self._norm_to_screen(float(sx[0]), float(sy[0]), rect)
        except ValueError:
            _, i0, i1 = next(e for e in _EDGE_PAIRS if e[0] == ename)
            c0, c1 = self._corners[i0], self._corners[i1]
            return self._norm_to_screen(c0[0] + t_val * (c1[0] - c0[0]), c0[1] + t_val * (c1[1] - c0[1]), rect)

    def _update_loupe(self, nx, ny, region, scale):
        """Vectorized true-4x magnifier patch centered at ``(nx, ny)``."""
        if self._rgba_preview is None:
            return
        rect = self._region_photo_rect(region, scale)
        disp_w = max(1.0, rect[2] - rect[0])
        disp_h = max(1.0, rect[3] - rect[1])
        loupe_px = int(round(128 * scale))
        # True 4x screen-space magnification -> sample window spans (loupe_px / 4) screen pixels in normalized photo coords
        half_u = 0.5 * (loupe_px / 4.0) / disp_w
        half_v = 0.5 * (loupe_px / 4.0) / disp_h

        ih, iw = self._rgba_preview.shape[:2]
        n = 64
        us = np.linspace(nx - half_u, nx + half_u, n, dtype=np.float32)
        vs = np.linspace(ny + half_v, ny - half_v, n, dtype=np.float32)  # bottom-up row order for GPU texture
        xs = np.clip(np.round(us * float(iw) - 0.5).astype(np.int32), 0, iw - 1)
        ys = np.clip(np.round((1.0 - vs) * float(ih) - 0.5).astype(np.int32), 0, ih - 1)
        patch = self._rgba_preview[ys[:, None], xs[None, :]].copy()
        # Subtle crosshair in center
        mid = n // 2
        patch[mid, :, :3] = np.clip(patch[mid, :, :3] * 0.5 + 0.5, 0.0, 1.0)
        patch[:, mid, :3] = np.clip(patch[:, mid, :3] * 0.5 + 0.5, 0.0, 1.0)
        self._loupe_tex = _upload_gpu_texture(patch)

    def _draw_overlay(self):
        region = getattr(bpy.context, "region", None)
        if region is None or self._gpu_tex is None:
            return
        scale = _ui_scale(bpy.context)
        rect = self._region_photo_rect(region, scale)
        x0, y0, x1, y1 = rect

        gpu.state.blend_set("ALPHA")
        try:
            sh_bg = _shader_2d("UNIFORM_COLOR")
            sh_bg.bind()
            sh_bg.uniform_float("color", (0.04, 0.05, 0.07, 0.86))
            rw, rh = float(region.width), float(region.height)
            batch_for_shader(sh_bg, "TRI_FAN", {"pos": ((0, 0), (rw, 0), (rw, rh), (0, rh))}).draw(sh_bg)

            _draw_textured_rect(self._gpu_tex, x0, y0, x1, y1)

            ts = np.linspace(0.0, 1.0, 25, dtype=np.float32)
            degenerate = False
            try:
                # Rule-of-thirds perspective interior grid
                for frac in (1.0 / 3.0, 2.0 / 3.0):
                    sx, sy = geom.map_uv_to_photo(ts, np.full_like(ts, frac), self._corners, edge_bends=self._bends, preserve_rotation=True)
                    _draw_polyline([self._norm_to_screen(float(a), float(b), rect) for a, b in zip(sx, sy)], (1.0, 1.0, 1.0, 0.45), 1.2 * scale, region)
                    sx2, sy2 = geom.map_uv_to_photo(np.full_like(ts, frac), ts, self._corners, edge_bends=self._bends, preserve_rotation=True)
                    _draw_polyline([self._norm_to_screen(float(a), float(b), rect) for a, b in zip(sx2, sy2)], (1.0, 1.0, 1.0, 0.45), 1.2 * scale, region)

                # Outer curved boundary
                for ename in ("top", "right", "bottom", "left"):
                    u_v, v_v = _EDGE_UV_FN[ename](ts)
                    u_arr = np.full_like(ts, u_v) if isinstance(u_v, float) else u_v
                    v_arr = np.full_like(ts, v_v) if isinstance(v_v, float) else v_v
                    sx, sy = geom.map_uv_to_photo(u_arr, v_arr, self._corners, edge_bends=self._bends, preserve_rotation=True)
                    _draw_polyline([self._norm_to_screen(float(a), float(b), rect) for a, b in zip(sx, sy)], (0.28, 0.78, 1.0, 0.96), 2.5 * scale, region)
            except ValueError:
                degenerate = True
                ring_pts = [self._norm_to_screen(c[0], c[1], rect) for c in self._corners]
                ring_pts.append(ring_pts[0])
                _draw_polyline(ring_pts, (1.0, 0.25, 0.25, 0.95), 2.5 * scale, region)

            # 4 Corner handles (amber/cyan ring)
            r_outer = 9.0 * scale
            r_inner = 6.5 * scale
            for idx, (cx, cy) in enumerate(self._corners):
                px, py = self._norm_to_screen(cx, cy, rect)
                active = self._drag_kind == "corner" and self._drag_idx == idx
                _draw_disc(px, py, r_outer if active else r_inner + 1.5 * scale, (0.05, 0.06, 0.08, 0.95))
                col = (1.0, 0.35, 0.35, 1.0) if degenerate else ((1.0, 0.82, 0.22, 1.0) if active else (0.35, 0.85, 1.0, 1.0))
                _draw_disc(px, py, r_inner, col)

            # Curved-edge bend handles positioned directly on the perspective-warped curve!
            r_bend = 6.0 * scale
            for ename, _, _ in _EDGE_PAIRS:
                for bi, pt in enumerate(self._bends.get(ename) or ()):
                    px, py = self._handle_screen_pos(ename, float(pt[0]), rect)
                    active = self._drag_kind == "bend" and self._drag_edge == ename and self._drag_idx == bi
                    _draw_disc(px, py, r_bend + 2.0 * scale if active else r_bend + 1.0 * scale, (0.05, 0.06, 0.08, 0.95))
                    _draw_disc(px, py, r_bend, (1.0, 0.56, 0.18, 1.0))

            # Crisp 4x magnifier loupe while dragging any corner or bend handle
            if self._drag_kind and self._loupe_tex is not None:
                lsize = 128.0 * scale
                margin = 20.0 * scale
                lx = min(rw - lsize - margin, max(margin, self._mouse_x + 28.0 * scale))
                ly = min(rh - lsize - margin, max(margin, self._mouse_y + 28.0 * scale))
                _draw_textured_rect(self._loupe_tex, lx, ly, lx + lsize, ly + lsize)
                _draw_polyline(
                    [(lx, ly), (lx + lsize, ly), (lx + lsize, ly + lsize), (lx, ly + lsize), (lx, ly)],
                    (1.0, 0.85, 0.25, 0.95), 2.0 * scale, region,
                )
        finally:
            gpu.state.blend_set("NONE")

    def _cleanup(self, context):
        if getattr(self, "_draw_handle", None) is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._draw_handle, "WINDOW")
            except Exception:  # noqa: BLE001
                pass
            self._draw_handle = None
        area = getattr(self, "_area", None) or getattr(context, "area", None)
        if area is not None:
            try:
                area.header_text_set(None)
                area.tag_redraw()
            except Exception:  # noqa: BLE001
                pass
        self._gpu_tex = None
        self._loupe_tex = None
        self._rgba_preview = None

    def cancel(self, context):
        self._cleanup(context)

    def _start_modal_with_path(self, context, fp):
        try:
            resolved_fp = str(require_read_path(fp, forbid_symlinks=True))
            img = bpy.data.images.load(resolved_fp, check_existing=True)
            rgba_raw, is_lin = ibl.read_blender_image_rgba(img)
            rgba, is_lin = sanitize_rgba(rgba_raw, is_linear=is_lin)
            if is_lin:
                rgba = rgba.copy()
                rgba[..., :3] = linear_to_srgb(rgba[..., :3])
            self._resolved_filepath = resolved_fp
            self._img_h, self._img_w = int(rgba.shape[0]), int(rgba.shape[1])
            step = max(1, max(self._img_h, self._img_w) // 1024)
            prev = np.ascontiguousarray(rgba[::step, ::step], dtype=np.float32)
            self._rgba_preview = prev
            self._gpu_tex = _upload_gpu_texture(prev)
        except (RefusalError, OSError, RuntimeError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        card = _get_active_pbr_card()
        if card is not None and getattr(card, "peel_quad", None):
            self._corners = [list(pt) for pt in card.peel_quad]
            bends_src = getattr(card, "peel_edge_bends", None) or {}
            self._bends = {k: [list(p) for p in bends_src.get(k, [])] for k in ("top", "right", "bottom", "left")}
        else:
            self._corners = [[0.12, 0.12], [0.88, 0.12], [0.88, 0.88], [0.12, 0.88]]
            self._bends = {"top": [], "right": [], "bottom": [], "left": []}

        self._drag_kind = None
        self._drag_idx = -1
        self._drag_edge = ""
        self._mouse_x, self._mouse_y = 0.0, 0.0
        self._loupe_tex = None
        try:
            from ... import connect_hero
            connect_hero._dismissed = True
            connect_hero.fade_out()
        except Exception:  # noqa: BLE001
            pass
        self._area = context.area
        self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_overlay, (), "WINDOW", "POST_PIXEL")
        if context.area:
            context.area.header_text_set(iface_(n_(
                "Photo Peel Quad: Drag 4 corners  |  B: Add curved edge bend  |  Backspace: Clear bends  |  Enter: Confirm  |  Esc: Cancel"
            )))
            context.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        """Invoked after standalone Blender file browser confirms a photo path."""
        fp = (self.filepath or "").strip()
        if not fp or not os.path.isfile(fp):
            self.report({"WARNING"}, iface_(n_("Select a photo file to mark a 4-corner quad.")))
            return {"CANCELLED"}
        return self._start_modal_with_path(context, fp)

    def invoke(self, context, _event):
        card = _get_active_pbr_card()
        fp = (self.filepath or "").strip()
        if not fp and card is not None and hasattr(card, "photo_field"):
            fp = (card.photo_field.text or "").strip()
        if not fp:
            # Standalone invocation (F3 / View > Angelo) -> open native file selector cleanly!
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self._start_modal_with_path(context, fp)

    def modal(self, context, event):
        try:
            region = context.region
            if region is None:
                self._cleanup(context)
                return {"CANCELLED"}
            scale = _ui_scale(context)
            rect = self._region_photo_rect(region, scale)
            mx, my = float(event.mouse_region_x), float(event.mouse_region_y)
            self._mouse_x, self._mouse_y = mx, my

            if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
                self._cleanup(context)
                return {"CANCELLED"}

            if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
                try:
                    ordered, remapped_bends = geom.order_quad_with_bends(self._corners, self._bends, preserve_rotation=True)
                    corners_out = [[round(float(x), 5), round(float(y), 5)] for x, y in ordered]
                    bends_out = remapped_bends if any((remapped_bends or {}).get(k) for k in ("top", "right", "bottom", "left")) else None
                except ValueError as exc:
                    self.report({"WARNING"}, str(exc))
                    return {"RUNNING_MODAL"}
                fp_out = getattr(self, "_resolved_filepath", self.filepath)
                self._cleanup(context)
                card = _get_active_pbr_card()
                if card is None and fp_out:
                    try:
                        bpy.ops.angelo.image_to_pbr_card("INVOKE_DEFAULT", filepath=fp_out, target_tab="PEEL")
                        card = _get_active_pbr_card()
                    except Exception:  # noqa: BLE001
                        card = None
                if card is not None and hasattr(card, "set_peel_quad"):
                    card.set_peel_quad(corners_out, bends_out)
                    card_host.refresh(card.kind)
                self.report({"INFO"}, iface_(n_("Photo Peel 4-corner quad updated.")))
                return {"FINISHED"}

            if event.type in {"BACK_SPACE", "DEL"} and event.value == "PRESS":
                self._bends = {"top": [], "right": [], "bottom": [], "left": []}
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.type == "B" and event.value == "PRESS":
                nx, ny = self._screen_to_norm(mx, my, rect)
                best_edge, best_t, best_d = None, 0.5, 1e9
                for ename, i0, i1 in _EDGE_PAIRS:
                    c0, c1 = self._corners[i0], self._corners[i1]
                    vx, vy = c1[0] - c0[0], c1[1] - c0[1]
                    l2 = max(vx * vx + vy * vy, 1e-8)
                    t = max(0.08, min(0.92, ((nx - c0[0]) * vx + (ny - c0[1]) * vy) / l2))
                    px, py = c0[0] + t * vx, c0[1] + t * vy
                    d = math.hypot(nx - px, ny - py)
                    if d < best_d:
                        best_d, best_edge, best_t = d, ename, t
                if best_edge is not None and len(self._bends[best_edge]) < 12:
                    u_pt, v_pt = _EDGE_UV_FN[best_edge](best_t)
                    try:
                        bx_a, by_a = geom.map_uv_to_photo(
                            np.array([u_pt], dtype=np.float32), np.array([v_pt], dtype=np.float32),
                            self._corners, edge_bends=None, preserve_rotation=True,
                        )
                        bx, by = float(bx_a[0]), float(by_a[0])
                    except ValueError:
                        _, i0, i1 = next(e for e in _EDGE_PAIRS if e[0] == best_edge)
                        c0, c1 = self._corners[i0], self._corners[i1]
                        bx, by = c0[0] + best_t * (c1[0] - c0[0]), c0[1] + best_t * (c1[1] - c0[1])
                    self._bends[best_edge].append([round(best_t, 4), round(nx - bx, 4), round(ny - by, 4)])
                    self._drag_kind = "bend"
                    self._drag_edge = best_edge
                    self._drag_idx = len(self._bends[best_edge]) - 1
                    self._update_loupe(nx, ny, region, scale)
                    if context.area:
                        context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                hit_r = 16.0 * scale
                for idx, (cx, cy) in enumerate(self._corners):
                    px, py = self._norm_to_screen(cx, cy, rect)
                    if math.hypot(mx - px, my - py) <= hit_r:
                        self._drag_kind, self._drag_idx = "corner", idx
                        self._update_loupe(cx, cy, region, scale)
                        if context.area:
                            context.area.tag_redraw()
                        return {"RUNNING_MODAL"}
                for ename, _, _ in _EDGE_PAIRS:
                    for bi, pt in enumerate(self._bends.get(ename) or ()):
                        px, py = self._handle_screen_pos(ename, float(pt[0]), rect)
                        if math.hypot(mx - px, my - py) <= hit_r:
                            self._drag_kind, self._drag_edge, self._drag_idx = "bend", ename, bi
                            nx, ny = self._screen_to_norm(mx, my, rect)
                            self._update_loupe(nx, ny, region, scale)
                            if context.area:
                                context.area.tag_redraw()
                            return {"RUNNING_MODAL"}
                return {"RUNNING_MODAL"}

            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._drag_kind = None
                self._drag_idx = -1
                self._loupe_tex = None
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.type == "MOUSEMOVE" and self._drag_kind:
                nx, ny = self._screen_to_norm(mx, my, rect)
                if self._drag_kind == "corner" and 0 <= self._drag_idx < 4:
                    self._corners[self._drag_idx] = [round(nx, 5), round(ny, 5)]
                elif self._drag_kind == "bend" and self._drag_edge in self._bends:
                    _, i0, i1 = next(e for e in _EDGE_PAIRS if e[0] == self._drag_edge)
                    c0, c1 = self._corners[i0], self._corners[i1]
                    t = float(self._bends[self._drag_edge][self._drag_idx][0])
                    # Compute displacement relative to the unbent projective curve point at (ename, t)
                    u_pt, v_pt = _EDGE_UV_FN[self._drag_edge](t)
                    try:
                        bx_a, by_a = geom.map_uv_to_photo(
                            np.array([u_pt], dtype=np.float32), np.array([v_pt], dtype=np.float32),
                            self._corners, edge_bends=None, preserve_rotation=True,
                        )
                        bx, by = float(bx_a[0]), float(by_a[0])
                    except ValueError:
                        bx, by = c0[0] + t * (c1[0] - c0[0]), c0[1] + t * (c1[1] - c0[1])
                    self._bends[self._drag_edge][self._drag_idx] = [t, round(nx - bx, 5), round(ny - by, 5)]
                self._update_loupe(nx, ny, region, scale)
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            return {"RUNNING_MODAL"}
        except Exception:
            self._cleanup(context)
            raise
