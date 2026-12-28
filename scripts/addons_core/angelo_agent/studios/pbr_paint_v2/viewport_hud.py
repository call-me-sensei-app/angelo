# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D viewport GPU overlay for the interactive 3D PBR painterly brush (cursor ring, mirror ghost, tether & radial HUD)."""

import math

try:
    import bpy
except ImportError:  # Host-side tests run without bpy
    bpy = None

from ...ui_text import iface_

_RING_SEGMENTS = 48
_COLOR_PAINT = (0.96, 0.96, 0.98, 0.90)
_COLOR_ERASE = (0.96, 0.36, 0.32, 0.92)
_COLOR_MASK = (0.28, 0.85, 0.95, 0.92)
_COLOR_MIRROR = (0.62, 0.84, 1.0, 0.55)
_COLOR_TETHER = (1.0, 0.78, 0.28, 0.75)
_COLOR_SHADOW = (0.04, 0.05, 0.07, 0.65)
_COLOR_PILL_BG = (0.08, 0.09, 0.12, 0.84)


def _ellipse_ring_verts(cx, cy, rx, ry, angle_rad=0.0, segments=_RING_SEGMENTS):
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    pts = []
    for i in range(segments + 1):
        th = (2.0 * math.pi * i) / float(segments)
        lx, ly = math.cos(th) * rx, math.sin(th) * ry
        pts.append((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca))
    return pts


def _project_radius_px(context, obj, hit_loc, hit_nrm, rad_3d, fallback_px=28.0):
    try:
        from bpy_extras import view3d_utils
        from mathutils import Vector
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None or obj is None or hit_loc is None:
            return fallback_px
        mw = obj.matrix_world
        p_w = mw @ Vector(hit_loc)
        n_w = (mw.to_3x3() @ Vector(hit_nrm)).normalized()
        up = Vector((0.0, 0.0, 1.0)) if abs(n_w.z) < 0.9 else Vector((1.0, 0.0, 0.0))
        tan = n_w.cross(up).normalized()
        scale_w = max(1e-4, float((mw.to_3x3() @ Vector((1.0, 0.0, 0.0))).length))
        p2_w = p_w + tan * (float(rad_3d) * scale_w)
        s0 = view3d_utils.location_3d_to_region_2d(region, rv3d, p_w)
        s1 = view3d_utils.location_3d_to_region_2d(region, rv3d, p2_w)
        if s0 is not None and s1 is not None:
            return max(4.0, min(260.0, float((s1 - s0).length)))
    except Exception:
        pass
    return fallback_px


def _project_mirror_2d(context, obj, hit_loc):
    try:
        from bpy_extras import view3d_utils
        from mathutils import Vector
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None or obj is None or hit_loc is None:
            return None
        mp_w = obj.matrix_world @ Vector((-float(hit_loc[0]), float(hit_loc[1]), float(hit_loc[2])))
        pt = view3d_utils.location_3d_to_region_2d(region, rv3d, mp_w)
        return (float(pt.x), float(pt.y)) if pt is not None else None
    except Exception:
        return None


def _draw_line_strip(shader, pts, color, line_width=1.5):
    import gpu
    from gpu_extras.batch import batch_for_shader
    if len(pts) < 2:
        return
    gpu.state.line_width_set(line_width)
    shader.uniform_float("color", color)
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": pts})
    batch.draw(shader)


def _draw_pill_text(x, y, text):
    try:
        import blf
        import gpu
        from gpu_extras.batch import batch_for_shader
        blf.size(0, 12)
        tw, th = blf.dimensions(0, text)
        pad_x, pad_y = 8.0, 5.0
        x0, y0 = x - tw * 0.5 - pad_x, y - pad_y
        x1, y1 = x + tw * 0.5 + pad_x, y + th + pad_y
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        sh.bind()
        sh.uniform_float("color", _COLOR_PILL_BG)
        verts = ((x0, y0), (x1, y0), (x1, y1), (x0, y0), (x1, y1), (x0, y1))
        batch_for_shader(sh, "TRIS", {"pos": verts}).draw(sh)
        blf.color(0, 0.95, 0.96, 0.98, 0.98)
        blf.position(0, x - tw * 0.5, y, 0.0)
        blf.draw(0, text)
    except Exception:
        pass


class PbrBrushViewportHUD:
    """Manages SpaceView3D 2D brush cursor overlay and header shortcut bar for ANGELO_OT_pbr_brush_paint."""

    def __init__(self):
        self._handle = None
        self._area = None
        self._state = {
            "xy": None, "raw_xy": None, "radius_px": 24.0, "roundness": 1.0, "angle_rad": 0.0,
            "target": "CHANNELS", "fg": (0.85, 0.35, 0.25, 1.0), "mirror_xy": None,
            "tether": None, "radial_label": "", "radial_xy": None, "radial_px": 24.0,
        }

    def install(self, context):
        self._area = getattr(context, "area", None)
        if bpy is None or getattr(bpy.app, "background", False):
            return
        space_cls = getattr(bpy.types, "SpaceView3D", None)
        if space_cls is None or not hasattr(space_cls, "draw_handler_add"):
            return
        try:
            self._handle = space_cls.draw_handler_add(self._draw, (), "WINDOW", "POST_PIXEL")
        except Exception:
            self._handle = None

    def uninstall(self, context=None):
        if self._handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            except Exception:
                pass
            self._handle = None
        area = getattr(context, "area", None) or self._area
        if area is not None and hasattr(area, "header_text_set"):
            try:
                area.header_text_set(None)
                area.tag_redraw()
            except Exception:
                pass
        self._area = None

    def update(self, context, *, xy=None, raw_xy=None, obj=None, hit_loc=None, hit_nrm=None,
               rad_3d=0.05, brush_radius=0.06, roundness=1.0, angle_deg=0.0, target="CHANNELS",
               fg=(0.85, 0.35, 0.25, 1.0), mirror_x=False, tether=None,
               radial_label="", radial_xy=None, radial_px=None, header_text=None):
        fallback_px = max(8.0, min(180.0, float(brush_radius) * 420.0))
        rad_px = _project_radius_px(context, obj, hit_loc, hit_nrm, rad_3d, fallback_px=fallback_px)
        m_xy = _project_mirror_2d(context, obj, hit_loc) if (mirror_x and hit_loc is not None) else None
        self._state.update({
            "xy": xy, "raw_xy": raw_xy, "radius_px": rad_px,
            "roundness": max(0.05, min(1.0, float(roundness))),
            "angle_rad": math.radians(float(angle_deg)),
            "target": str(target or "CHANNELS").upper(),
            "fg": tuple(float(v) for v in fg[:4]),
            "mirror_xy": m_xy,
            "tether": tether,
            "radial_label": str(radial_label or ""),
            "radial_xy": radial_xy,
            "radial_px": float(radial_px if radial_px is not None else rad_px),
        })
        area = getattr(context, "area", None) or self._area
        if area is not None:
            if header_text is not None and hasattr(area, "header_text_set"):
                try:
                    area.header_text_set(header_text)
                except Exception:
                    pass
            if hasattr(area, "tag_redraw"):
                try:
                    area.tag_redraw()
                except Exception:
                    pass

    def _draw(self):
        st = self._state
        xy = st.get("radial_xy") or st.get("xy")
        if xy is None:
            return
        try:
            import gpu
            gpu.state.blend_set("ALPHA")
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            shader.bind()
            cx, cy = float(xy[0]), float(xy[1])
            rx = float(st["radial_px"] if st.get("radial_xy") else st["radius_px"])
            ry = max(3.0, rx * float(st["roundness"]))
            ang = float(st["angle_rad"])
            tgt = st["target"]
            ring_col = _COLOR_ERASE if tgt == "ERASE" else (_COLOR_MASK if tgt == "MASK" else _COLOR_PAINT)

            # High-contrast dark halo + colored cursor ring
            _draw_line_strip(shader, _ellipse_ring_verts(cx, cy, rx + 1.0, ry + 1.0, ang), _COLOR_SHADOW, 2.6)
            _draw_line_strip(shader, _ellipse_ring_verts(cx, cy, rx, ry, ang), ring_col, 1.5)
            # Subtle inner FG dot on Paint mode
            if tgt == "CHANNELS":
                fg = st["fg"]
                _draw_line_strip(shader, _ellipse_ring_verts(cx, cy, 3.0, 3.0, 0.0, 16), (fg[0], fg[1], fg[2], 0.92), 2.0)
            # -X Mirror ghost ring
            m_xy = st.get("mirror_xy")
            if m_xy is not None:
                _draw_line_strip(shader, _ellipse_ring_verts(m_xy[0], m_xy[1], rx, ry, -ang), _COLOR_MIRROR, 1.2)
            # Pulled-string smoothing tether
            tether = st.get("tether")
            if tether is not None:
                _draw_line_strip(shader, [tether[0], tether[1]], _COLOR_TETHER, 1.6)
            # Live radial resize / flow pill
            if st.get("radial_label"):
                _draw_pill_text(cx, cy + max(rx, ry) + 14.0, st["radial_label"])
            gpu.state.blend_set("NONE")
        except Exception:
            pass


def format_brush_header(*, target, preset, radius, flow, opacity, mirror_x, channels):
    mode_lbl = iface_("Erase") if target == "ERASE" else (iface_("Mask") if target == "MASK" else iface_("Paint"))
    ch_tag = f" [{channels}]" if target == "CHANNELS" and channels != "ALL" else ""
    mir = f" | {iface_('Mirror X')}" if mirror_x else ""
    pr = f" ({preset})" if preset else ""
    return (
        f"{mode_lbl}{ch_tag}{pr}  R:{radius:.3f}  F:{int(round(flow * 100))}%  O:{int(round(opacity * 100))}%{mir}"
        f"  |  [ ]/F {iface_('Size')} · Shift+F {iface_('Flow')} · E {iface_('Erase')} · M {iface_('Mask')}"
        f" · S {iface_('Mirror')} · X {iface_('FG/BG')} · Alt {iface_('Pick')} · Shift {iface_('Line')} · {iface_('Esc / RMB Exit')}"
    )


class PulledStringSmoother:
    """Screen-space pulled-string stabilizer (independent of OS/tablet event rate)."""

    def __init__(self, string_px=0.0):
        self.string_px = max(0.0, float(string_px))
        self._pos = None

    def reset(self, pt=None):
        self._pos = (float(pt[0]), float(pt[1])) if pt is not None else None

    def update(self, x, y):
        pt = (float(x), float(y))
        if self.string_px <= 1e-4 or self._pos is None:
            self._pos = pt
            return pt
        dx, dy = pt[0] - self._pos[0], pt[1] - self._pos[1]
        d = math.hypot(dx, dy)
        if d <= self.string_px:
            return self._pos
        pull = (d - self.string_px) / d
        self._pos = (self._pos[0] + dx * pull, self._pos[1] + dy * pull)
        return self._pos

    def catch_up(self, x, y, step_px=4.0):
        """Generate remaining path points up to mouse-up release position."""
        if self._pos is None:
            return [(float(x), float(y))]
        dx, dy = float(x) - self._pos[0], float(y) - self._pos[1]
        d = math.hypot(dx, dy)
        if d < 1e-3:
            return []
        n = max(1, min(32, int(math.ceil(d / max(1.0, float(step_px))))))
        pts = [(self._pos[0] + dx * (k / float(n)), self._pos[1] + dy * (k / float(n))) for k in range(1, n + 1)]
        self._pos = (float(x), float(y))
        return pts
