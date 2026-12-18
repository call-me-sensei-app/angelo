# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""GPU 3D/2D viewport rendering and HUD/speed-badge drawing for Motion Trails & Speed Ghosts (Metal/OpenGL safe)."""

try:
    import blf
    import bpy
    import gpu
    from bpy_extras import view3d_utils
    from gpu_extras.batch import batch_for_shader
    from mathutils import Vector
except ImportError:
    blf = bpy = gpu = view3d_utils = batch_for_shader = Vector = None

from . import canvas_rtl, ui_tokens as tk, viewport_hud
from .ui_text import iface_, n_

HUD_TRAIL_TITLE = n_("Edit 3D Motion Trail — {target} | Knots: {count} | Active: {active}")
HUD_TRAIL_HINT = n_(
    "LMB Drag: Move Knot/Handle (Shift: Aligned, Alt: Pull Handle) | X/Y/Z: Axis | L: Speed | RMB: Undo Drag | Enter: Commit | Esc: Cancel"
)
HUD_TRAIL_AXIS_SUFFIX = n_("[Axis: {axis}]")
HUD_TRAIL_SPEED_SUFFIX = n_("· {speed:.2f} m/s")
HUD_TRAIL_DELTA_SUFFIX = n_("· Δ{dist:.3f} m")
HUD_HANDLE_IN = n_("In")
HUD_HANDLE_OUT = n_("Out")
HUD_HANDLE_LABEL = n_("F{frame} ({side})")
HUD_FRAME_LABEL = n_("F{frame}")
BADGE_SPEED_FMT = n_("F{frame} · {speed:.2f} m/s")
BADGE_FRAME_ONLY = n_("F{frame}")

# Lazy GPU batch cache keyed by overlay["gpu_rev"] so viewport navigation never rebuilds geometry each frame.
_GPU_CACHE = {"rev": -1, "batches": {}}

_OVERLAY_LIST_KEYS = (
    "ghost_lines_past", "ghost_lines_future", "ghost_colored_lines", "ghost_line_colors",
    "ghost_tris", "ghost_tri_colors", "ghost_points", "ghost_point_colors",
    "trail_lines", "trail_colors", "trail_beads", "trail_knots",
    "trail_handle_lines", "trail_handle_points", "trail_labels", "ghost_labels", "speed_labels",
)


def make_default_overlay():
    state = {k: [] for k in _OVERLAY_LIST_KEYS}
    state.update(
        handler=None, handler_2d=None, gpu_rev=0,
        hover_pick_point=None, active_pick_point=None, show_speed_labels=True,
        trail_space="WORLD", trail_cfg=None, ghost_cfg=None,
        live_target="", live_bone="", live_range=(1, 24), live_space="WORLD",
        live_enabled=False, live_busy=False, live_dirty=False,
        live_dirty_at=0.0, live_last_refresh=0.0, live_scene_name="",
    )
    return state


def reset_overlay_state(overlay):
    for key in _OVERLAY_LIST_KEYS:
        overlay[key] = []
    overlay.update(
        handler=None, handler_2d=None, hover_pick_point=None, active_pick_point=None,
        trail_space="WORLD", trail_cfg=None, ghost_cfg=None,
    )
    invalidate_gpu_cache(overlay)


def update_overlay_data(overlay, **kwargs):
    key_map = (
        ("ghost_lines_past", "past_lines"), ("ghost_lines_future", "future_lines"),
        ("ghost_colored_lines", "ghost_colored_lines"), ("ghost_line_colors", "ghost_line_colors"),
        ("ghost_tris", "ghost_tris"), ("ghost_tri_colors", "ghost_tri_colors"),
        ("ghost_points", "ghost_points"), ("ghost_point_colors", "ghost_point_colors"),
        ("trail_lines", "trail_lines"), ("trail_colors", "trail_colors"),
        ("trail_beads", "trail_beads"), ("trail_knots", "trail_knots"),
        ("trail_handle_lines", "trail_handle_lines"), ("trail_handle_points", "trail_handle_points"),
        ("trail_labels", "trail_labels"), ("ghost_labels", "ghost_labels"), ("speed_labels", "speed_labels"),
    )
    for dst_key, arg_key in key_map:
        val = kwargs.get(arg_key)
        if val is not None:
            overlay[dst_key] = list(val)
    if kwargs.get("trail_labels") is not None or kwargs.get("ghost_labels") is not None:
        overlay["speed_labels"] = list(overlay["trail_labels"]) + list(overlay["ghost_labels"])
    elif kwargs.get("speed_labels") is not None:
        overlay["trail_labels"] = list(kwargs["speed_labels"])
    if kwargs.get("trail_space") is not None:
        overlay["trail_space"] = str(kwargs["trail_space"]).upper()
    if kwargs.get("show_speed_labels") is not None:
        overlay["show_speed_labels"] = bool(kwargs["show_speed_labels"])
    if kwargs.get("trail_cfg") is not None:
        overlay["trail_cfg"] = dict(kwargs["trail_cfg"])
    if kwargs.get("ghost_cfg") is not None:
        overlay["ghost_cfg"] = dict(kwargs["ghost_cfg"])
    invalidate_gpu_cache(overlay)


def apply_live_trail_sample(overlay, res, t_now):
    for key in (
        "trail_lines", "trail_colors", "trail_beads", "trail_knots",
        "trail_handle_lines", "trail_handle_points",
    ):
        overlay[key] = list(res.get(key, ()))
    labels = list(res.get("speed_labels", ()))
    overlay["trail_labels"] = labels
    overlay["speed_labels"] = labels
    overlay["live_last_refresh"] = t_now
    invalidate_gpu_cache(overlay)


def invalidate_gpu_cache(overlay):
    overlay["gpu_rev"] = int(overlay.get("gpu_rev", 0)) + 1
    _GPU_CACHE["rev"] = -1
    _GPU_CACHE["batches"] = {}


def _get_cached_batch(overlay, key, shader, prim_type, data_dict):
    rev = overlay["gpu_rev"]
    if _GPU_CACHE["rev"] != rev:
        _GPU_CACHE["rev"] = rev
        _GPU_CACHE["batches"] = {}
    batch = _GPU_CACHE["batches"].get(key)
    if batch is None:
        batch = batch_for_shader(shader, prim_type, data_dict)
        _GPU_CACHE["batches"][key] = batch
    return batch


def _draw_polyline_uniform(overlay, shader, batch_key, pts, color, line_width, vp_size):
    if not pts:
        return
    shader.bind()
    shader.uniform_float("viewportSize", vp_size)
    shader.uniform_float("lineWidth", float(line_width))
    shader.uniform_float("color", color)
    _get_cached_batch(overlay, batch_key, shader, "LINES", {"pos": pts}).draw(shader)


def _draw_polyline_smooth(overlay, shader, batch_key, pts, colors, line_width, vp_size):
    if not pts or len(colors) != len(pts):
        return
    shader.bind()
    shader.uniform_float("viewportSize", vp_size)
    shader.uniform_float("lineWidth", float(line_width))
    _get_cached_batch(overlay, batch_key, shader, "LINES", {"pos": pts, "color": colors}).draw(shader)


def _draw_points_uniform(overlay, shader, batch_key, pts, color, size, *, cache=True):
    if not pts:
        return
    shader.bind()
    shader.uniform_float("color", color)
    shader.uniform_float("size", float(size))
    batch = (
        _get_cached_batch(overlay, batch_key, shader, "POINTS", {"pos": pts})
        if cache else batch_for_shader(shader, "POINTS", {"pos": pts})
    )
    batch.draw(shader)


def draw_overlay_3d(overlay):
    """Render cached 3D Speed Ghosts, velocity-colored motion trails, knots & Bezier handles (Metal/OpenGL safe)."""
    if gpu is None or batch_for_shader is None:
        return
    ctx = getattr(bpy, "context", None) if bpy is not None else None
    region = getattr(ctx, "region", None)
    vp_w = float(getattr(region, "width", 1280) or 1280)
    vp_h = float(getattr(region, "height", 720) or 720)
    vp_size = (vp_w, vp_h)
    scale = viewport_hud.ui_scale(ctx) if ctx is not None else 1.0

    # Note: Blender 5.3's gpu.state exposes blend/depth_test/depth_mask/line_width getters (no point_size_get).
    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    prev_depth_mask = gpu.state.depth_mask_get()
    try:
        smooth_sh = gpu.shader.from_builtin("SMOOTH_COLOR")
        poly_u = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        poly_s = gpu.shader.from_builtin("POLYLINE_SMOOTH_COLOR")
        pt_u = gpu.shader.from_builtin("POINT_UNIFORM_COLOR")
        pt_c = gpu.shader.from_builtin("POINT_FLAT_COLOR")

        gpu.state.blend_set("ALPHA")
        with tk.themed():
            # Translucent Speed Ghost pass: keep depth writes disabled across all translucent ghost geometry.
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.depth_mask_set(False)

            if overlay["ghost_tris"] and len(overlay["ghost_tri_colors"]) == len(overlay["ghost_tris"]):
                gpu.state.face_culling_set("BACK")
                try:
                    smooth_sh.bind()
                    _get_cached_batch(
                        overlay, "ghost_tris", smooth_sh, "TRIS",
                        {"pos": overlay["ghost_tris"], "color": overlay["ghost_tri_colors"]},
                    ).draw(smooth_sh)
                finally:
                    gpu.state.face_culling_set("NONE")

            if overlay["ghost_points"] and len(overlay["ghost_point_colors"]) == len(overlay["ghost_points"]):
                pt_c.bind()
                pt_c.uniform_float("size", 3.6 * scale)
                _get_cached_batch(
                    overlay, "ghost_points", pt_c, "POINTS",
                    {"pos": overlay["ghost_points"], "color": overlay["ghost_point_colors"]},
                ).draw(pt_c)

            if (
                overlay["ghost_colored_lines"]
                and len(overlay["ghost_line_colors"]) == len(overlay["ghost_colored_lines"])
            ):
                _draw_polyline_smooth(
                    overlay, poly_s, "ghost_col_lines",
                    overlay["ghost_colored_lines"], overlay["ghost_line_colors"],
                    1.35 * scale, vp_size,
                )
            else:
                _draw_polyline_uniform(
                    overlay, poly_u, "ghost_past", overlay["ghost_lines_past"],
                    tk.alpha(tk.TEAL, 0.45), 1.25 * scale, vp_size,
                )
                _draw_polyline_uniform(
                    overlay, poly_u, "ghost_future", overlay["ghost_lines_future"],
                    tk.alpha(tk.AMBER, 0.45), 1.25 * scale, vp_size,
                )

            # Foreground Motion Trail, Knots & 3D Bezier Handles (always readable over geometry).
            gpu.state.depth_test_set("NONE")
            if overlay["trail_lines"]:
                if overlay["trail_colors"] and len(overlay["trail_colors"]) == len(overlay["trail_lines"]):
                    _draw_polyline_smooth(
                        overlay, poly_s, "trail_col_lines",
                        overlay["trail_lines"], overlay["trail_colors"],
                        2.5 * scale, vp_size,
                    )
                else:
                    _draw_polyline_uniform(
                        overlay, poly_u, "trail_u_lines", overlay["trail_lines"],
                        tk.alpha(tk.FOCUS, 0.94), 2.5 * scale, vp_size,
                    )

            if overlay["trail_handle_lines"]:
                _draw_polyline_uniform(
                    overlay, poly_u, "trail_handle_lines", overlay["trail_handle_lines"],
                    tk.alpha(tk.AMBER, 0.88), 1.75 * scale, vp_size,
                )

            if overlay["trail_beads"]:
                _draw_points_uniform(
                    overlay, pt_u, "trail_beads", overlay["trail_beads"],
                    tk.alpha(tk.TEAL, 0.82), 4.2 * scale,
                )

            if overlay["trail_knots"]:
                # Crisp dark halo behind coral knots for high contrast against any background or trail hue.
                _draw_points_uniform(
                    overlay, pt_u, "trail_knots_bg", overlay["trail_knots"],
                    tk.alpha(tk.CARD, 0.92), 11.0 * scale,
                )
                _draw_points_uniform(
                    overlay, pt_u, "trail_knots_fg", overlay["trail_knots"],
                    tk.CORAL, 7.8 * scale,
                )

            if overlay["trail_handle_points"]:
                _draw_points_uniform(
                    overlay, pt_u, "trail_handles_bg", overlay["trail_handle_points"],
                    tk.alpha(tk.CARD, 0.90), 8.6 * scale,
                )
                _draw_points_uniform(
                    overlay, pt_u, "trail_handles_fg", overlay["trail_handle_points"],
                    tk.AMBER, 5.8 * scale,
                )

            if overlay["hover_pick_point"] is not None:
                _draw_points_uniform(
                    overlay, pt_u, "hover_pick", [overlay["hover_pick_point"]],
                    tk.alpha(tk.FOCUS, 0.95), 13.0 * scale, cache=False,
                )

            if overlay["active_pick_point"] is not None:
                _draw_points_uniform(
                    overlay, pt_u, "active_pick_bg", [overlay["active_pick_point"]],
                    tk.alpha(tk.CARD, 0.95), 14.5 * scale, cache=False,
                )
                _draw_points_uniform(
                    overlay, pt_u, "active_pick_fg", [overlay["active_pick_point"]],
                    tk.TEXT, 10.5 * scale, cache=False,
                )
    finally:
        gpu.state.face_culling_set("NONE")
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)
        gpu.state.depth_mask_set(prev_depth_mask)


def _rects_overlap(ax, ay, aw, ah, bx, by, bw, bh, margin=3.0):
    return not (
        ax + aw + margin <= bx
        or bx + bw + margin <= ax
        or ay + ah + margin <= by
        or by + bh + margin <= ay
    )


def draw_overlay_2d(overlay):
    """Draw projected 2D frame and physical ``m/s`` velocity micro-badges with exact AABB collision avoidance (RTL-safe)."""
    if bpy is None or gpu is None or blf is None or view3d_utils is None:
        return
    if not overlay["show_speed_labels"]:
        return
    combined = list(overlay.get("trail_labels") or ()) + list(overlay.get("ghost_labels") or ())
    if not combined:
        combined = list(overlay.get("speed_labels") or ())
    if not combined:
        return
    ctx = getattr(bpy, "context", None)
    region = getattr(ctx, "region", None)
    rv3d = getattr(ctx, "region_data", None)
    if region is None or rv3d is None or region.width < 120 or region.height < 80:
        return

    scale = viewport_hud.ui_scale(ctx)
    font_id = 0
    font_sz = max(9, int(round(10.5 * scale)))
    blf.size(font_id, font_sz)
    pad_x = 6.0 * scale
    pad_y = 3.0 * scale
    text_h = max(font_sz * 1.15, blf.dimensions(font_id, "0m/s")[1])
    bh = text_h + pad_y * 2.0
    edge_pad = 8.0 * scale

    placed_rects = []
    draw_items = []
    seen_frames = set()
    for item in combined:
        pos = item.get("pos")
        if pos is None:
            continue
        frm = int(item.get("frame", 0))
        if frm in seen_frames:
            continue
        p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(pos))
        if p2d is None:
            continue
        spd = item.get("speed_mps")
        raw_txt = (
            iface_(BADGE_SPEED_FMT, frame=frm, speed=float(spd))
            if spd is not None else iface_(BADGE_FRAME_ONLY, frame=frm)
        )
        vis_txt = canvas_rtl.visual(raw_txt)
        tw = blf.dimensions(font_id, vis_txt)[0]
        bw = tw + pad_x * 2.0 + 5.0 * scale

        # Try top-right offset first, then top-left / bottom-right fallback to dodge nearby badges.
        px_base, py_base = float(p2d.x), float(p2d.y)
        candidates = (
            (px_base + 8.0 * scale, py_base + 8.0 * scale),
            (px_base - bw - 8.0 * scale, py_base + 8.0 * scale),
            (px_base + 8.0 * scale, py_base - bh - 8.0 * scale),
        )
        chosen_xy = None
        for cx, cy in candidates:
            if cx < edge_pad or cy < edge_pad or cx + bw > region.width - edge_pad or cy + bh > region.height - edge_pad:
                continue
            if any(_rects_overlap(cx, cy, bw, bh, rx, ry, rw, rh, margin=3.0 * scale) for rx, ry, rw, rh in placed_rects):
                continue
            chosen_xy = (cx, cy)
            break
        if chosen_xy is None:
            continue
        seen_frames.add(frm)
        sx, sy = chosen_xy
        placed_rects.append((sx, sy, bw, bh))
        col = item.get("color") or (0.18, 0.80, 0.78, 0.95)
        draw_items.append((sx, sy, bw, bh, vis_txt, col))

    if not draw_items:
        return

    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    canvas_rtl.begin(region.width)
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        with tk.themed():
            with canvas_rtl.unmirrored():
                for sx, sy, bw, bh, vis_txt, accent in draw_items:
                    viewport_hud._draw_rounded_box(
                        shader, sx, sy, bw, bh, 4.0 * scale,
                        tk.alpha(tk.CARD, 0.86), tk.alpha(tk.LINE, 0.75),
                    )
                    viewport_hud._draw_rounded_box(
                        shader, sx + 2.0 * scale, sy + 2.0 * scale, 2.5 * scale, max(4.0, bh - 4.0 * scale),
                        1.0 * scale, accent,
                    )
                    blf.size(font_id, font_sz)
                    blf.color(font_id, *tk.TEXT)
                    blf.position(font_id, sx + pad_x + 3.0 * scale, sy + pad_y + 1.0 * scale, 0)
                    blf.draw(font_id, vis_txt)
    finally:
        canvas_rtl.end()
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)


def draw_trail_edit_hud_body(op, region):
    """Draw the interactive 3D motion-trail edit HUD pill inside an active RTL mirror block."""
    label = f"{op._target.name}:{op._bone_name}" if op._bone_name else (op._target.name if op._target else "—")
    if op._active_kind == "HANDLE" and op._active_frame is not None:
        side_lbl = iface_(HUD_HANDLE_IN) if op._active_side == "LEFT" else iface_(HUD_HANDLE_OUT)
        active_txt = iface_(HUD_HANDLE_LABEL, frame=op._active_frame, side=side_lbl)
    elif op._active_frame is not None:
        active_txt = iface_(HUD_FRAME_LABEL, frame=op._active_frame)
    else:
        active_txt = "—"
    title = iface_(HUD_TRAIL_TITLE, target=label, count=len(op._knot_frames), active=active_txt)
    if op._active_frame is not None and op._cur_speeds:
        spd = op._cur_speeds.get(op._active_frame)
        if spd is not None:
            title = f"{title} {iface_(HUD_TRAIL_SPEED_SUFFIX, speed=float(spd))}"
    if op._dragging and op._drag_dist_m > 1e-4:
        title = f"{title} {iface_(HUD_TRAIL_DELTA_SUFFIX, dist=float(op._drag_dist_m))}"
    if op._axis_lock:
        title = f"{title} {iface_(HUD_TRAIL_AXIS_SUFFIX, axis=op._axis_lock)}"
    viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(HUD_TRAIL_HINT)))
