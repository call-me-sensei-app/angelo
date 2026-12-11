# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only 3D viewport GPU overlay and HUD pill for Angelo's Stylized Hair draw tool.

Zero ``bpy`` mutations occur inside draw callbacks; all colors resolve dynamically under
``ui_tokens.themed()`` for full Light and Dark theme legibility.
"""

import json
import math

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import hair_pose_lock as pose_lock, hair_sculpt_core as core, hair_sculpt_profiles as hprof, ui_tokens
from .anime_char_common import LANDMARK_PROP
from .hair_sculpt_spec import GUIDE_TAG, PANEL_TAG, PARTING_TAG, SCALP_REF_PROP, WALL_TAG
from .refusal_codes import RefusalError
from .ui_text import iface_, join, n_, plural_


_ACTIVE_DRAW_HANDLES = set()


def track_draw_handle(handle):
    if handle is not None:
        _ACTIVE_DRAW_HANDLES.add(handle)
    return handle


def remove_draw_handle(handle):
    if handle is None:
        return
    _ACTIVE_DRAW_HANDLES.discard(handle)
    try:
        bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
    except (ValueError, ReferenceError, RuntimeError):
        pass


def clear_draw_handlers():
    """Remove any live viewport draw handlers registered by the hair draw tool."""
    for handle in list(_ACTIVE_DRAW_HANDLES):
        remove_draw_handle(handle)


def remove_created_objects(objs):
    """Unlink & delete created objects along with any orphaned single-user curve/mesh datablocks."""
    for obj in reversed(objs):
        data = getattr(obj, "data", None)
        obj_type = getattr(obj, "type", "")
        if obj.name in bpy.data.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and getattr(data, "users", 1) == 0:
            if obj_type == "CURVE" and data.name in bpy.data.curves:
                bpy.data.curves.remove(data)
            elif obj_type == "MESH" and data.name in bpy.data.meshes:
                bpy.data.meshes.remove(data)


def ray(context, event):
    region, view = context.region, context.region_data
    xy = (event.mouse_region_x, event.mouse_region_y)
    return (
        view3d_utils.region_2d_to_origin_3d(region, view, xy),
        view3d_utils.region_2d_to_vector_3d(region, view, xy),
    )


def raycast_surface(context, origin, direction, *, prefer_panels=True, clearance_m=0.0025):
    """Raycast onto Drawing Panels (when preferred) or scalp mesh with outward clearance."""
    graph = context.evaluated_depsgraph_get()
    start = origin.copy()
    fallback_hit = None
    for _ in range(16):
        found, loc, norm, _idx, obj, _mat = context.scene.ray_cast(graph, start, direction)
        if not found:
            break
        if obj.type == "MESH":
            is_panel, is_wall = bool(obj.get(PANEL_TAG)), bool(obj.get(WALL_TAG))
            if prefer_panels and is_panel:
                return tuple(loc), True
            if not is_panel and not is_wall and fallback_hit is None:
                out_n = norm.normalized() if norm.length > 1e-6 else (-direction.normalized())
                fallback_hit = (tuple(loc + out_n * clearance_m), False)
                if not prefer_panels:
                    return fallback_hit
        start = loc + direction * 1e-4
    return fallback_hit


def project_to_depth_plane(context, event, ref_point):
    xy = (event.mouse_region_x, event.mouse_region_y)
    pt = view3d_utils.region_2d_to_location_3d(context.region, context.region_data, xy, Vector(ref_point))
    return (float(pt.x), float(pt.y), float(pt.z))


def scene_guide_polylines(scene, names=()):
    """Read existing guide curve polylines as pure Python tuples for live weld & GPU overlay."""
    objs, seen = [], set()
    for name in names:
        obj = scene.objects.get(name)
        if obj is not None and obj.type == "CURVE" and obj.session_uid not in seen:
            seen.add(obj.session_uid)
            objs.append(obj)
    for obj in scene.objects:
        if obj.type == "CURVE" and obj.get(GUIDE_TAG) and obj.session_uid not in seen:
            seen.add(obj.session_uid)
            objs.append(obj)
    polylines, valid_objs = [], []
    for obj in objs:
        try:
            polylines.append(core.sample_curve_world(obj, samples_v=16))
            valid_objs.append(obj)
        except RefusalError:
            continue
    return valid_objs, polylines


def find_scalp_in_scene(scene, active_obj=None):
    """Resolve the scalp/head reference unambiguously; never pick an arbitrary first scene mesh."""
    if (active_obj is not None and active_obj.type == "MESH"
            and not active_obj.get(PANEL_TAG) and not active_obj.get(WALL_TAG)):
        return active_obj
    if scene is None:
        return None
    if active_obj is not None:
        ref_name = active_obj.get(SCALP_REF_PROP, "")
        ref_obj = scene.objects.get(ref_name) if ref_name else None
        if (ref_obj is not None and ref_obj.type == "MESH"
                and not ref_obj.get(PANEL_TAG) and not ref_obj.get(WALL_TAG)):
            return ref_obj
    lock_data = pose_lock.read_pose_lock(scene)
    if lock_data is not None:
        _arm, lock_target = pose_lock.resolve_pose_lock_objects(scene, lock_data)
        if lock_target is not None:
            return lock_target
    landmarks = [o for o in scene.objects if o.type == "MESH" and o.get(LANDMARK_PROP)
                 and not o.get(PANEL_TAG) and not o.get(WALL_TAG)]
    if len(landmarks) == 1:
        return landmarks[0]
    return None


def parse_headless_polylines(raw_json):
    try:
        parsed = json.loads(raw_json)
    except (ValueError, TypeError) as err:
        raise RefusalError(f"Invalid points_json payload: {err}", code="VALIDATION") from None
    if not isinstance(parsed, list) or not parsed:
        raise RefusalError("points_json must be a non-empty JSON list of 3D points or polylines", code="VALIDATION")
    if isinstance(parsed[0], (list, tuple)) and len(parsed[0]) == 3 and isinstance(parsed[0][0], (int, float)):
        polylines = [parsed]
    else:
        polylines = parsed
    out = []
    for line in polylines:
        if not isinstance(line, list) or len(line) < 2:
            raise RefusalError("Every guide polyline requires at least 2 3D points", code="VALIDATION")
        pts = []
        for pt in line:
            if not isinstance(pt, (list, tuple)) or len(pt) != 3:
                raise RefusalError("Every guide point must be a [x, y, z] triple", code="VALIDATION")
            pts.append((float(pt[0]), float(pt[1]), float(pt[2])))
        out.append(pts)
    return out

PANEL_ON = n_("Panel Snap On")
PANEL_OFF = n_("Panel Snap Off")
LOCK_ON = n_("Pose Locked")
READY_CURVES = n_("{curves} ready")
MODE_LABELS = {
    "DRAW": n_("Draw"), "CURVE_BRUSH": n_("Curve Brush"), "BRUSH": n_("Anchor Brush"),
    "SCISSORS": n_("Scissors"), "LOOP_GUIDE": n_("Loop Disc"),
}


def _same_view(op, context):
    if bpy.app.background or context is None:
        return False
    region = getattr(context, "region", None)
    scene = getattr(context, "scene", None)
    layer = getattr(context, "view_layer", None)
    if region is None or region.session_uid != getattr(op, "_region_uid", 0):
        return False
    if scene is None or scene.session_uid != getattr(op, "_scene_uid", 0):
        return False
    return layer is not None and layer.name == getattr(op, "_view_layer_name", "")


def draw_3d(op, context):
    """POST_VIEW 3D overlay: guides, parting lines, mirror ghost stroke, Curve Brush stroke & Loop Disc ring."""
    if not _same_view(op, context):
        return
    older = getattr(op, "_older_guide_cache", ())
    active = getattr(op, "_active_guide_cache", ())
    partings = getattr(op, "_parting_cache", ())
    stroke = getattr(op, "_stroke", ())
    snap_pt = getattr(op, "_snap_point", None)
    mode = getattr(op, "tool_mode", "DRAW")
    ring_z = getattr(op, "_loop_disc_z", None)
    if not older and not active and not partings and len(stroke) < 2 and snap_pt is None and ring_z is None:
        return

    with ui_tokens.themed():
        teal = ui_tokens.TEAL
        older_col = ui_tokens.alpha(teal, 0.45)
        amber = ui_tokens.AMBER
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        gpu.state.blend_set("ALPHA")
        prev_depth = gpu.state.depth_test_get()
        try:
            gpu.state.depth_test_set("LESS_EQUAL")
            if older:
                shader.uniform_float("lineWidth", 1.5)
                shader.uniform_float("color", older_col)
                for line in older:
                    if len(line) >= 2:
                        batch_for_shader(shader, "LINE_STRIP", {"pos": line}).draw(shader)
            gpu.state.depth_test_set("NONE")
            if partings:
                shader.uniform_float("lineWidth", 2.6)
                shader.uniform_float("color", amber)
                for line in partings:
                    if len(line) >= 2:
                        batch_for_shader(shader, "LINE_STRIP", {"pos": line}).draw(shader)
            if active:
                shader.uniform_float("lineWidth", 2.5)
                shader.uniform_float("color", teal)
                for line in active:
                    if len(line) >= 2:
                        batch_for_shader(shader, "LINE_STRIP", {"pos": line}).draw(shader)
            if len(stroke) >= 2:
                shader.uniform_float("lineWidth", 3.2 if mode == "CURVE_BRUSH" else 3.0)
                shader.uniform_float("color", (0.20, 0.88, 1.0, 0.95) if mode == "CURVE_BRUSH" else teal)
                batch_for_shader(shader, "LINE_STRIP", {"pos": stroke}).draw(shader)
                if mode == "DRAW" and getattr(op, "mirror_x", False):
                    cx = float(getattr(op, "_mirror_cx", 0.0))
                    m_stroke = hprof.mirror_polyline_x(stroke, center_x=cx)
                    shader.uniform_float("lineWidth", 2.2)
                    shader.uniform_float("color", ui_tokens.alpha(teal, 0.58))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": m_stroke}).draw(shader)

            if mode == "LOOP_GUIDE" and ring_z is not None:
                hc = getattr(op, "_head_center_cache", (0.0, 0.0, 0.0))
                rr = float(getattr(op, "_head_radius_cache", 0.12)) * 1.18
                ring = [(hc[0] + rr * math.cos(2.0 * math.pi * i / 36),
                         hc[1] + rr * math.sin(2.0 * math.pi * i / 36), float(ring_z)) for i in range(37)]
                shader.uniform_float("lineWidth", 2.6)
                shader.uniform_float("color", amber)
                batch_for_shader(shader, "LINE_STRIP", {"pos": ring}).draw(shader)

            endpoints = [pt for line in (*older, *active) if len(line) >= 2 for pt in (line[0], line[-1])]
            if endpoints:
                pt_shader = gpu.shader.from_builtin("UNIFORM_COLOR")
                gpu.state.point_size_set(6.0)
                pt_shader.uniform_float("color", ui_tokens.alpha(teal, 0.90))
                batch_for_shader(pt_shader, "POINTS", {"pos": endpoints}).draw(pt_shader)
                gpu.state.point_size_set(1.0)

            if snap_pt is not None:
                x, y, z = snap_pt
                r = max(0.008, min(0.025, float(op.weld_radius) * 0.85))
                cross = [(x - r, y, z), (x + r, y, z), (x, y - r, z), (x, y + r, z), (x, y, z - r), (x, y, z + r)]
                shader.uniform_float("lineWidth", 2.5)
                shader.uniform_float("color", amber)
                batch_for_shader(shader, "LINES", {"pos": cross}).draw(shader)
        finally:
            gpu.state.depth_test_set(prev_depth)
            gpu.state.blend_set("NONE")


def _draw_cursor_gizmos(op, scale):
    """Draw Nyanneco-style dual-ring brush cursor + inline mode label, or Scissors coral cut line."""
    from . import chat_view
    mode = getattr(op, "tool_mode", "DRAW")
    mx, my = getattr(op, "_mouse_xy", (None, None))
    sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    if mode in ("BRUSH", "CURVE_BRUSH") and mx is not None:
        rad = float(getattr(op, "brush_radius_px", 48.0)) * scale
        outer = [(mx + rad * math.cos(2 * math.pi * i / 36), my + rad * math.sin(2 * math.pi * i / 36)) for i in range(37)]
        inner = [(mx + rad * 0.42 * math.cos(2 * math.pi * i / 28), my + rad * 0.42 * math.sin(2 * math.pi * i / 28)) for i in range(29)]
        sh.uniform_float("lineWidth", 2.0)
        sh.uniform_float("color", (0.22, 0.78, 1.0, 0.90))
        batch_for_shader(sh, "LINE_STRIP", {"pos": outer}).draw(sh)
        sh.uniform_float("lineWidth", 1.2)
        sh.uniform_float("color", (0.68, 0.42, 1.0, 0.78))
        batch_for_shader(sh, "LINE_STRIP", {"pos": inner}).draw(sh)
        tag = iface_(MODE_LABELS.get(mode, mode))
        if getattr(op, "island_mask", True):
            tag = join([tag, iface_(n_("Island"))], " · ")
        chat_view.text(tag, mx + rad + 6.0 * scale, my + 4.0 * scale, 11.0 * scale, ui_tokens.OVERLAY_TEXT, font=0)
    elif mode == "SCISSORS":
        s0 = getattr(op, "_scissors_start", None)
        s1 = getattr(op, "_scissors_end", None)
        if s0 is not None and s1 is not None:
            sh.uniform_float("lineWidth", 2.6)
            sh.uniform_float("color", ui_tokens.CORAL)
            batch_for_shader(sh, "LINES", {"pos": [s0, s1]}).draw(sh)


def draw_hud(op, context, profile_labels):
    """POST_PIXEL compact corner HUD badge + dual-ring brush/scissors gizmo."""
    if not _same_view(op, context):
        return
    from . import canvas_rtl, chat_view, ui_kit

    region = context.region
    raw_scale = getattr(getattr(getattr(context, "preferences", None), "system", None), "ui_scale", 1.0)
    scale = (float(raw_scale) if isinstance(raw_scale, (int, float)) and not isinstance(raw_scale, bool)
             and math.isfinite(raw_scale) and raw_scale > 0 else 1.0)

    mode = getattr(op, "tool_mode", "DRAW")
    parts = [iface_(MODE_LABELS.get(mode, mode)), iface_(profile_labels[op.profile])]
    if getattr(op, "mirror_x", False):
        parts.append(iface_(n_("Mirror X")))
    if getattr(op, "live_sync", True):
        parts.append(iface_(n_("Live")))
    parts.append(iface_(PANEL_ON if op.snap_panel else PANEL_OFF))
    if pose_lock.read_pose_lock(context.scene) is not None:
        parts.append(iface_(LOCK_ON))
    ready_n = len(getattr(op, "_unbridged_names", ()))
    if ready_n > 0:
        parts.append(iface_(READY_CURVES, curves=plural_(ready_n, "{count} curve", "{count} curves")))
    label = join(parts, " · ")

    size = ui_tokens.TYPE_SMALL * scale
    text_w = chat_view.measure(label, size, font=0, scale=1.0)
    pad_x, pad_y = 12.0 * scale, 7.0 * scale
    box_w = text_w + 2.0 * pad_x
    box_h = size * 1.4 + 2.0 * pad_y
    x = 64.0 * scale
    y = max(16.0 * scale, region.height - 86.0 * scale - box_h)

    with ui_tokens.themed():
        canvas_rtl.begin(region.width)
        gpu.state.blend_set("ALPHA")
        try:
            chat_view.shape(x, y, box_w, box_h, ui_tokens.OVERLAY_FILL, box_h * 0.5)
            ui_kit.outline((x, y, box_w, box_h), box_h * 0.5, max(1.0, scale), ui_tokens.EDGE)
            chat_view.text(label, x + pad_x, y + pad_y + size * 0.18, size, ui_tokens.OVERLAY_TEXT, font=0)
            _draw_cursor_gizmos(op, scale)
        finally:
            gpu.state.blend_set("NONE")
            canvas_rtl.end()
