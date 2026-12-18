# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D surface-projected ring, selection markers, single-stamp ghost, and HUD overlays for Foliage Brush."""

import math

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from . import foliage_spec, foliage_stroke, foliage_system, ui_tokens
from .ui_text import iface_, n_

RING_SEGMENTS = 64
HUD_TEMPLATE = n_("{tool} · {species} · {size:.2f}m · {density:.1f}/m²")
HUD_SINGLE = n_("Single · {species} · scale {scale:.2f} · yaw {yaw:.0f}°")
HUD_SELECT = n_("Select · {count} selected · G move · R rotate · S scale · X delete")
HUD_XFORM_G = n_("Move selected · LMB/Enter confirm · Esc/RMB cancel")
HUD_XFORM_R = n_("Rotate selected · {deg:+.0f}° · LMB/Enter confirm · Esc/RMB cancel")
HUD_XFORM_S = n_("Scale selected · {scale:.2f}x · LMB/Enter confirm · Esc/RMB cancel")
HUD_RADIAL_SIZE = n_("Brush Size · {size:.2f}m ({px}px) · LMB/Enter confirm · Esc cancel")
HUD_RADIAL_DENSITY = n_("Brush Density · {density:.1f}/m² · LMB/Enter confirm · Esc cancel")
SPECIES_NONE = n_("No species")
SPECIES_MANY = n_("{count} species")

MODE_COLORS = {
    "PAINT": (0.95, 0.84, 0.24, 0.95),
    "ERASE": (0.95, 0.36, 0.32, 0.95),
    "SINGLE": (0.30, 0.88, 0.56, 0.95),
    "FILL": (0.34, 0.72, 0.98, 0.95),
    "SELECT": (0.28, 0.90, 0.94, 0.95),
    "REAPPLY": (0.98, 0.68, 0.24, 0.95),
}
TOOL_LABELS = {key: label for key, label, _tip in foliage_spec.TOOL_ITEMS}
tangent_basis = foliage_stroke.tangent_basis


def ring_points_3d(center, normal, radius, lift=0.015, segments=RING_SEGMENTS):
    """3D polyline lying on the tangent plane at ``center`` lifted slightly along ``normal``."""
    u, v, n = tangent_basis(normal)
    c = np.asarray(center, dtype=np.float64) + n * lift
    angles = np.linspace(0.0, 2.0 * math.pi, segments + 1)
    pts = c[None, :] + (np.cos(angles)[:, None] * u[None, :] + np.sin(angles)[:, None] * v[None, :]) * float(radius)
    return [tuple(p) for p in pts.astype(np.float32)]


def _valid_context(op, context):
    region = context.region
    if region is None or region.session_uid != op.region_uid:
        return False
    if context.scene is None or context.scene.session_uid != op.scene_uid:
        return False
    return context.view_layer is not None and context.view_layer.name == op.view_layer_name


def draw_view_3d(op):
    """POST_VIEW draw handler: 3D terrain-aligned brush ring, single-stamp arrow, and selected point markers."""
    context = bpy.context
    if not _valid_context(op, context):
        return
    region = context.region
    system = op.system_now(context.view_layer)
    if system is None:
        return
    settings = op.settings(context)
    mode = op.effective_mode(settings)
    color = MODE_COLORS.get(mode, MODE_COLORS["PAINT"])
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("NONE")
    try:
        shader.uniform_float("viewportSize", (region.width, region.height))
        single_hit = op.single_anchor if (op.single_dragging and op.single_anchor is not None) else op.hover_hit
        active_hit = single_hit if mode == "SINGLE" else op.hover_hit
        if active_hit is not None and mode in {"PAINT", "ERASE", "SINGLE", "FILL", "REAPPLY"}:
            center, normal = active_hit
            if mode == "SINGLE":
                r_ring = max(0.15, 0.35 * op.single_scale)
                outer = ring_points_3d(center, normal, r_ring)
                shader.uniform_float("lineWidth", 2.5)
                shader.uniform_float("color", color)
                batch_for_shader(shader, "LINE_STRIP", {"pos": outer}).draw(shader)
                u, v, n = tangent_basis(normal)
                fwd = u * math.cos(op.single_yaw) + v * math.sin(op.single_yaw)
                c = np.asarray(center, dtype=np.float64) + n * 0.02
                tip = c + fwd * (r_ring * 1.4)
                top = c + n * (0.45 * op.single_scale)
                batch_for_shader(shader, "LINES", {
                    "pos": [tuple(c.astype(np.float32)), tuple(tip.astype(np.float32)),
                            tuple(c.astype(np.float32)), tuple(top.astype(np.float32))]
                }).draw(shader)
            else:
                radius = op.current_world_radius(context, center)
                outer = ring_points_3d(center, normal, radius)
                inner = ring_points_3d(center, normal, radius * max(0.05, float(settings.hardness)))
                shader.uniform_float("lineWidth", 2.5)
                shader.uniform_float("color", color)
                batch_for_shader(shader, "LINE_STRIP", {"pos": outer}).draw(shader)
                if mode in {"PAINT", "ERASE", "REAPPLY"}:
                    shader.uniform_float("lineWidth", 1.2)
                    shader.uniform_float("color", (color[0], color[1], color[2], 0.45))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": inner}).draw(shader)
        sel_pts = foliage_system.selected_world_positions(system)
        if len(sel_pts) > 0:
            pts = [tuple(p) for p in sel_pts]
            pt_shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            gpu.state.point_size_set(8.0)
            pt_shader.bind()
            pt_shader.uniform_float("color", (1.0, 0.85, 0.15, 1.0))
            batch_for_shader(pt_shader, "POINTS", {"pos": pts}).draw(pt_shader)
            gpu.state.point_size_set(1.0)
    finally:
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)


def _species_label(op, palette, mode):
    if mode == "SINGLE":
        idx = op.single_species_index(palette)
        return palette[idx]["name"] if idx is not None else iface_(SPECIES_NONE)
    checked = [sp["name"] for sp in palette if sp.get("enabled", True)]
    if len(checked) == 1:
        return checked[0]
    if checked:
        return iface_(SPECIES_MANY, count=len(checked))
    return iface_(SPECIES_NONE)


def _hud_text(op, system, settings, mode, palette):
    if op.radial_mode == "SIZE":
        return iface_(HUD_RADIAL_SIZE, size=float(settings.radius_m), px=int(settings.radius_px))
    if op.radial_mode == "DENSITY":
        return iface_(HUD_RADIAL_DENSITY, density=float(settings.density))
    if op.xform_mode == "G":
        return iface_(HUD_XFORM_G)
    if op.xform_mode == "R":
        return iface_(HUD_XFORM_R, deg=math.degrees(op.xform_yaw))
    if op.xform_mode == "S":
        return iface_(HUD_XFORM_S, scale=op.xform_scale)
    species_label = _species_label(op, palette, mode)
    if mode == "SINGLE":
        return iface_(HUD_SINGLE, species=species_label, scale=op.single_scale,
                      yaw=math.degrees(op.single_yaw) % 360.0)
    if mode == "SELECT":
        return iface_(HUD_SELECT, count=len(foliage_system.selected_indices(system)))
    return iface_(HUD_TEMPLATE, tool=iface_(TOOL_LABELS.get(mode, mode)), species=species_label,
                  size=float(settings.radius_m), density=float(settings.density))


def draw_pixel_2d(op):
    """POST_PIXEL draw handler: lasso polygon, radial resize ring, screen fallback circle, and compact HUD."""
    context = bpy.context
    if op.pointer is None or not _valid_context(op, context):
        return
    region = context.region
    system = op.system_now(context.view_layer)
    if system is None:
        return
    from . import chat_view
    settings = op.settings(context)
    mode = op.effective_mode(settings)
    color = MODE_COLORS.get(mode, MODE_COLORS["PAINT"])
    x, y = op.pointer
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    prev_blend = gpu.state.blend_get()
    gpu.state.blend_set("ALPHA")
    try:
        shader.uniform_float("viewportSize", (region.width, region.height))
        if op.radial_mode is not None and op.radial_center is not None:
            cx, cy = op.radial_center
            rad = max(12.0, math.hypot(x - cx, y - cy))
            angles = np.linspace(0.0, 2.0 * math.pi, RING_SEGMENTS + 1)
            pts = [(cx + rad * math.cos(a), cy + rad * math.sin(a)) for a in angles]
            shader.uniform_float("lineWidth", 2.0)
            shader.uniform_float("color", color)
            batch_for_shader(shader, "LINE_STRIP", {"pos": pts}).draw(shader)
        elif op.lasso_points and len(op.lasso_points) >= 2:
            loop = list(op.lasso_points) + [op.lasso_points[0]]
            shader.uniform_float("lineWidth", 2.0)
            shader.uniform_float("color", MODE_COLORS["SELECT"])
            batch_for_shader(shader, "LINE_STRIP", {"pos": loop}).draw(shader)
        elif op.hover_hit is None and mode != "SELECT":
            rad = float(settings.radius_px)
            angles = np.linspace(0.0, 2.0 * math.pi, RING_SEGMENTS + 1)
            pts = [(x + rad * math.cos(a), y + rad * math.sin(a)) for a in angles]
            shader.uniform_float("lineWidth", 1.5)
            shader.uniform_float("color", (color[0], color[1], color[2], 0.55))
            batch_for_shader(shader, "LINE_STRIP", {"pos": pts}).draw(shader)
        with ui_tokens.themed():
            raw_scale = getattr(getattr(getattr(context, "preferences", None), "system", None), "ui_scale", 1.0)
            scale = float(raw_scale) if isinstance(raw_scale, (int, float)) and raw_scale > 0 else 1.0
            size = ui_tokens.TYPE_SMALL * scale
            palette = foliage_system.read_palette(system)
            text = _hud_text(op, system, settings, mode, palette)
            width = chat_view.measure(text, size, font=0, scale=1.0)
            pad_x, pad_y, margin = 8.0 * scale, 4.0 * scale, 8.0 * scale
            box_w, box_h = width + 2.0 * pad_x, size * 1.35 + 2.0 * pad_y
            bx = min(max(x - box_w * 0.5, margin), max(margin, region.width - box_w - margin))
            by = min(max(y + 34.0 * scale, margin), max(margin, region.height - box_h - margin))
            chat_view.shape(bx, by, box_w, box_h, ui_tokens.OVERLAY_FILL, box_h * 0.5)
            chat_view.text(text, bx + pad_x, by + pad_y + size * 0.15, size, ui_tokens.OVERLAY_TEXT, font=0)
    finally:
        gpu.state.blend_set(prev_blend)


def project_selection_pick(context, system, pointer, lasso_points):
    """Vectorized NumPy viewport projection for click/lasso selection respecting Alt+B clipping and depth order."""
    from . import scatter_paint_ui
    w_pos, _lay = foliage_system.painted_world_positions(system)
    if not len(w_pos):
        return []
    region, rv3d = context.region, context.region_data
    pmat = np.array(rv3d.perspective_matrix, dtype=np.float64)
    clip = np.c_[w_pos, np.ones(len(w_pos))] @ pmat.T
    valid = clip[:, 3] > 1e-6
    if scatter_paint_ui.clipping_enabled(rv3d, context.space_data):
        for pl in np.array(rv3d.clip_planes, dtype=np.float64)[:4]:
            valid &= (w_pos @ pl[:3] + pl[3]) > 0.0
    ids = np.nonzero(valid)[0]
    if not len(ids):
        return []
    ndc = clip[ids, :3] / clip[ids, 3:4]
    in_z = (ndc[:, 2] >= -1.0) & (ndc[:, 2] <= 1.0)
    ids, ndc = ids[in_z], ndc[in_z]
    if not len(ids):
        return []
    pts2 = np.c_[(ndc[:, 0] + 1.0) * 0.5 * region.width, (ndc[:, 1] + 1.0) * 0.5 * region.height]
    if len(lasso_points) <= 3:
        dists = np.linalg.norm(pts2 - np.asarray(pointer, dtype=np.float64), axis=1)
        hits = np.nonzero(dists <= 24.0)[0]
        if not len(hits):
            return []
        order = np.lexsort((dists[hits], ndc[hits, 2]))
        return [int(ids[hits[order[0]]])]
    inside = foliage_spec.lasso_contains(pts2, lasso_points)
    return ids[inside].tolist()


def camera_plane_delta(context, start_px, cur_px, anchor):
    """Project a 2D mouse drag onto the camera-facing plane through ``anchor`` (fallback when G leaves surface)."""
    from . import scatter_paint_ui
    r, v = context.region, context.region_data
    o1, d1 = scatter_paint_ui.rays(r, v, np.array(cur_px, dtype=np.float64)[None, :], lengths=False)
    o0, d0 = scatter_paint_ui.rays(r, v, np.array(start_px, dtype=np.float64)[None, :], lengths=False)
    view_n = d0[0]
    denom1, denom0 = float(np.dot(d1[0], view_n)), float(np.dot(d0[0], view_n))
    if abs(denom1) <= 1e-6 or abs(denom0) <= 1e-6:
        return np.zeros(3, dtype=np.float64)
    t1 = float(np.dot(anchor - o1[0], view_n)) / denom1
    t0 = float(np.dot(anchor - o0[0], view_n)) / denom0
    return (o1[0] + d1[0] * t1) - (o0[0] + d0[0] * t0)


def handle_brush_key(op, context, system, event):
    """Handle non-drag keyboard shortcuts for ``ANGELO_OT_foliage_brush``; returns True when consumed."""
    settings = op.settings(context)
    tool_keys = {"ONE": "PAINT", "TWO": "ERASE", "THREE": "SINGLE",
                 "FOUR": "FILL", "FIVE": "SELECT", "SIX": "REAPPLY"}
    if event.type in tool_keys:
        settings.tool = tool_keys[event.type]
        op._status(context)
        return True
    if event.type == "TAB":
        palette = foliage_system.read_palette(system)
        if palette:
            settings.active_species = (int(settings.active_species) + 1) % len(palette)
            op._status(context)
        return True
    if event.type == "F":
        op.radial_mode = "DENSITY" if event.shift else "SIZE"
        op.radial_center = op.pointer
        op.radial_orig = (float(settings.density) if event.shift
                          else (float(settings.radius_m), int(settings.radius_px)))
        return True
    if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"}:
        up = event.type == "RIGHT_BRACKET"
        if event.shift:
            settings.density = max(0.1, min(100.0, settings.density * (1.2 if up else 1.0 / 1.2)))
        else:
            settings.radius_m = max(0.05, min(50.0, settings.radius_m * (1.18 if up else 1.0 / 1.18)))
            settings.radius_px = max(6, min(600, int(round(settings.radius_px * (1.15 if up else 1.0 / 1.15)))))
        return True
    if settings.tool == "SELECT" and len(foliage_system.selected_indices(system)) > 0:
        if event.type in {"X", "DEL"}:
            if foliage_system.delete_selected_points(system):
                bpy.ops.ed.undo_push(message="Delete Foliage Instances")  # i18n: undo history entry, named in English
            return True
        if event.type in {"G", "R", "S"}:
            return op._begin_xform(system, event.type)
    if settings.tool == "SELECT" and event.type == "A":
        cur = foliage_system.selected_indices(system)
        foliage_system.set_selected_indices(
            system, () if len(cur) else range(len(system.data.vertices)), mode="CLEAR" if len(cur) else "REPLACE")
        return True
    return False


def step_radial_event(op, context, event):
    """Modal sub-loop while ``F`` / ``Shift+F`` radial brush adjust is active."""
    if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
        op.radial_mode = op.radial_center = op.radial_orig = None
    elif event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
        op._cancel_radial(context)
    elif event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
        op.pointer = (float(event.mouse_region_x), float(event.mouse_region_y))
        dist = max(8.0, math.hypot(op.pointer[0] - op.radial_center[0], op.pointer[1] - op.radial_center[1]))
        settings = op.settings(context)
        if op.radial_mode == "SIZE":
            settings.radius_px = max(6, min(600, int(round(dist))))
            settings.radius_m = max(0.05, min(50.0, op.radial_orig[0] * (dist / max(op.radial_orig[1], 6))))
        else:
            settings.density = max(0.1, min(100.0, op.radial_orig * (dist / 80.0)))
    context.area.tag_redraw()
    return {"RUNNING_MODAL"}


def step_xform_event(op, context, system, event):
    """Modal sub-loop while ``G`` / ``R`` / ``S`` instance transform is active."""
    if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
        if op.xform_changed:
            bpy.ops.ed.undo_push(message="Transform Foliage Instances")  # i18n: undo history entry, named in English
        op.xform_mode = op.xform_snap = None
    elif event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
        op._cancel_xform(system)
    elif event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
        op.pointer = (float(event.mouse_region_x), float(event.mouse_region_y))
        excl = foliage_stroke.excluded_for(context.evaluated_depsgraph_get(), system, op.settings(context).surface_filter)
        op.hover_hit = foliage_stroke.cast_center(context, op.pointer, excl, context.space_data)
        op._update_xform(context, system)
    context.area.tag_redraw()
    return {"RUNNING_MODAL"}
