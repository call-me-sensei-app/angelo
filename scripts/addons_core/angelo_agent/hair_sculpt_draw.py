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


def raycast_surface_hit(context, origin, direction, *, prefer_panels=True, clearance_m=0.0025):
    """Raycast onto Drawing Panels (when preferred) or scalp mesh with full hit metadata.

    Returns ``(point_xyz, hit_panel, hit_obj, hit_face_idx, hit_normal)`` or ``None``.
    """
    graph = context.evaluated_depsgraph_get()
    start = origin.copy()
    fallback_hit = None
    for _ in range(16):
        found, loc, norm, face_idx, obj, _mat = context.scene.ray_cast(graph, start, direction)
        if not found:
            break
        if obj.type == "MESH" and not obj.hide_viewport and not obj.hide_get():
            is_panel, is_wall = bool(obj.get(PANEL_TAG)), bool(obj.get(WALL_TAG))
            out_n = norm.normalized() if norm.length > 1e-6 else (-direction.normalized())
            if prefer_panels and is_panel:
                return tuple(loc), True, obj, int(face_idx), tuple(out_n)
            if not is_panel and not is_wall and fallback_hit is None:
                fallback_hit = (tuple(loc + out_n * clearance_m), False, obj, int(face_idx), tuple(out_n))
                if not prefer_panels:
                    return fallback_hit
        start = loc + direction * 1e-4
    return fallback_hit


def raycast_surface(context, origin, direction, *, prefer_panels=True, clearance_m=0.0025):
    """Raycast onto Drawing Panels (when preferred) or scalp mesh with outward clearance."""
    hit = raycast_surface_hit(context, origin, direction, prefer_panels=prefer_panels, clearance_m=clearance_m)
    if hit is None:
        return None
    return hit[0], hit[1]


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
        par = getattr(active_obj, "parent", None)
        if par is not None and par.type == "MESH" and not par.get(PANEL_TAG) and not par.get(WALL_TAG):
            return par
        ref_name = active_obj.get(SCALP_REF_PROP, "")
        if not ref_name and active_obj.get(PANEL_TAG):
            from . import hair_panel_workflow_ops as hpops
            owner = hpops.resolve_panel_owner_head(type("_Ctx", (), {"scene": scene})(), active_obj)
            if owner is not None and not owner.get(PANEL_TAG) and not owner.get(WALL_TAG):
                return owner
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
    "PANEL_SCULPT": n_("Panel Sculpt"), "PANEL_MARKER": n_("Panel Marker"), "SKETCH_REF": n_("3D Sketch"),
}
TIER_LABELS = {"TRUNK": n_("Trunk"), "BRANCH": n_("Branch"), "TWIG": n_("Twig")}
MODE_HINTS = {
    "DRAW": n_("Drag curves on head/panels · F bridge · E thicken · S shape panel · A marker"),
    "PANEL_SCULPT": n_("Drag green panel points · [ ] Soft reach · X symmetry · Backspace undo · Enter compile"),
    "PANEL_MARKER": n_("Paint root→tip · Q tier · RMB fill outline · Ctrl erase · Backspace undo · Enter compile"),
    "SKETCH_REF": n_("Sketch thin white hairstyle plan lines around the head · Backspace undo"),
    "CURVE_BRUSH": n_("Sweep to reshape active hair lock (island auto-masked)"),
    "BRUSH": n_("Drag to sculpt anchors · Shift smooth · Ctrl inflate"),
    "SCISSORS": n_("Drag across guides to slice cleanly"),
    "LOOP_GUIDE": n_("Click to insert a horizontal loop-alignment disc"),
}


def _surface_ring_3d(center, normal, radius, segments=40):
    """Build a 3D circle tangent to ``normal`` centered at ``center``."""
    nx, ny, nz = (float(normal[0]), float(normal[1]), float(normal[2]))
    n_len = math.sqrt(nx * nx + ny * ny + nz * nz)
    if n_len < 1e-6:
        nx, ny, nz = 0.0, -1.0, 0.0
    else:
        nx, ny, nz = nx / n_len, ny / n_len, nz / n_len
    ref = (0.0, 0.0, 1.0) if abs(nz) < 0.9 else (1.0, 0.0, 0.0)
    tx = ref[1] * nz - ref[2] * ny
    ty = ref[2] * nx - ref[0] * nz
    tz = ref[0] * ny - ref[1] * nx
    t_len = math.sqrt(tx * tx + ty * ty + tz * tz) or 1.0
    tx, ty, tz = tx / t_len, ty / t_len, tz / t_len
    bx = ny * tz - nz * ty
    by = nz * tx - nx * tz
    bz = nx * ty - ny * tx
    cx, cy, cz = float(center[0]) + nx * 0.0025, float(center[1]) + ny * 0.0025, float(center[2]) + nz * 0.0025
    r = max(0.005, float(radius))
    return [
        (
            cx + r * (math.cos(2.0 * math.pi * i / segments) * tx + math.sin(2.0 * math.pi * i / segments) * bx),
            cy + r * (math.cos(2.0 * math.pi * i / segments) * ty + math.sin(2.0 * math.pi * i / segments) * by),
            cz + r * (math.cos(2.0 * math.pi * i / segments) * tz + math.sin(2.0 * math.pi * i / segments) * bz),
        )
        for i in range(segments + 1)
    ]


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
    panel_pts = getattr(op, "_panel_points_cache", ())
    panel_strands = getattr(op, "_panel_strands_cache", ())
    pending_outline = getattr(op, "_pending_outline_3d", ())
    pending_fill = getattr(op, "_pending_outline_fill_3d", ((), ()))
    mirror_marker = getattr(op, "_marker_mirror_stroke_3d", ())
    hover_pt = getattr(op, "_sculpt_anchor_pt", None) or getattr(op, "_hover_panel_pt", None)
    hover_nrm = getattr(op, "_hover_panel_normal", (0.0, -1.0, 0.0))
    stroke = getattr(op, "_stroke", ())
    snap_pt = getattr(op, "_snap_point", None)
    mode = getattr(op, "tool_mode", "DRAW")
    ring_z = getattr(op, "_loop_disc_z", None)
    if (not older and not active and not partings and not panel_pts and not panel_strands
            and len(pending_outline) < 2 and len(stroke) < 2 and snap_pt is None and ring_z is None):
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
            if panel_strands or (pending_fill and pending_fill[0] and pending_fill[1]):
                fsh = gpu.shader.from_builtin("UNIFORM_COLOR")
                gpu.state.depth_test_set("LESS_EQUAL")
                gpu.state.depth_mask_set(False)
                show_all = bool(getattr(op, "_all_panels_silhouette", False))
                for entry in panel_strands:
                    verts, tris, col = entry[0], entry[1], entry[2]
                    is_active = entry[3] if len(entry) > 3 else True
                    if verts and tris:
                        alpha_mul = 1.0 if (is_active or show_all) else 0.42
                        fsh.uniform_float("color", (col[0], col[1], col[2], min(1.0, col[3] * alpha_mul)))
                        batch_for_shader(fsh, "TRIS", {"pos": verts}, indices=tris).draw(fsh)
                if mode == "PANEL_MARKER" and pending_fill and pending_fill[0] and pending_fill[1]:
                    fsh.uniform_float("color", (0.98, 0.86, 0.24, 0.28))
                    batch_for_shader(fsh, "TRIS", {"pos": pending_fill[0]}, indices=pending_fill[1]).draw(fsh)
                gpu.state.depth_mask_set(True)
            gpu.state.depth_test_set("LESS_EQUAL")
            if older:
                shader.uniform_float("lineWidth", 1.5)
                shader.uniform_float("color", older_col)
                for line in older:
                    if len(line) >= 2:
                        batch_for_shader(shader, "LINE_STRIP", {"pos": line}).draw(shader)
            gpu.state.depth_test_set("NONE")
            if mode == "PANEL_MARKER" and len(pending_outline) >= 3:
                loop = list(pending_outline) + [pending_outline[0]]
                shader.uniform_float("lineWidth", 3.0)
                shader.uniform_float("color", amber)
                batch_for_shader(shader, "LINE_STRIP", {"pos": loop}).draw(shader)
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
                if mode == "PANEL_MARKER" and getattr(op, "_marker_erase", False):
                    st_col = ui_tokens.CORAL
                elif mode == "CURVE_BRUSH":
                    st_col = (0.20, 0.88, 1.0, 0.95)
                elif mode == "SKETCH_REF":
                    st_col = (0.96, 0.98, 1.0, 0.96)
                else:
                    st_col = teal
                shader.uniform_float("color", st_col)
                batch_for_shader(shader, "LINE_STRIP", {"pos": stroke}).draw(shader)
                if mode == "DRAW" and getattr(op, "mirror_x", False):
                    cx = float(getattr(op, "_mirror_cx", 0.0))
                    m_stroke = hprof.mirror_polyline_x(stroke, center_x=cx)
                    shader.uniform_float("lineWidth", 2.2)
                    shader.uniform_float("color", ui_tokens.alpha(teal, 0.58))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": m_stroke}).draw(shader)
            if mode == "PANEL_MARKER" and getattr(op, "mirror_x", False) and len(mirror_marker) >= 2:
                shader.uniform_float("lineWidth", 2.4)
                m_col = ui_tokens.alpha(ui_tokens.CORAL if getattr(op, "_marker_erase", False) else teal, 0.65)
                shader.uniform_float("color", m_col)
                batch_for_shader(shader, "LINE_STRIP", {"pos": mirror_marker}).draw(shader)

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
            if mode == "PANEL_SCULPT" and panel_pts:
                soft_r = max(0.02, float(getattr(op, "brush_radius_px", 48.0)) * 0.0012)
                if hover_pt is not None:
                    ring_3d = _surface_ring_3d(hover_pt, hover_nrm, soft_r, segments=40)
                    shader.uniform_float("lineWidth", 2.4)
                    shader.uniform_float("color", (0.98, 0.86, 0.24, 0.95))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": ring_3d}).draw(shader)
                pt_sh = gpu.shader.from_builtin("UNIFORM_COLOR")
                gpu.state.depth_test_set("NONE")
                gpu.state.point_size_set(7.5)
                if hover_pt is not None:
                    inner_pts, outer_pts = [], []
                    hx, hy, hz = hover_pt
                    for p in panel_pts:
                        if math.dist(p, (hx, hy, hz)) <= soft_r:
                            inner_pts.append(p)
                        else:
                            outer_pts.append(p)
                    if outer_pts:
                        pt_sh.uniform_float("color", (0.28, 0.94, 0.44, 0.92))
                        batch_for_shader(pt_sh, "POINTS", {"pos": outer_pts}).draw(pt_sh)
                    if inner_pts:
                        gpu.state.point_size_set(9.0)
                        pt_sh.uniform_float("color", (1.0, 0.86, 0.24, 0.98))
                        batch_for_shader(pt_sh, "POINTS", {"pos": inner_pts}).draw(pt_sh)
                else:
                    pt_sh.uniform_float("color", (0.28, 0.94, 0.44, 0.95))
                    batch_for_shader(pt_sh, "POINTS", {"pos": panel_pts}).draw(pt_sh)
                gpu.state.point_size_set(1.0)
        finally:
            gpu.state.depth_test_set(prev_depth)
            gpu.state.blend_set("NONE")


def _draw_tag(chat_view, tag, tx, ty, scale):
    sz = 11.0 * scale
    tw = chat_view.measure(tag, sz, font=0, scale=1.0)
    chat_view.shape(tx - 5.0 * scale, ty - 4.0 * scale, tw + 10.0 * scale, sz + 8.0 * scale, ui_tokens.OVERLAY_FILL, 4.0 * scale)
    chat_view.text(tag, tx, ty, sz, ui_tokens.OVERLAY_TEXT, font=0)


def _draw_cursor_gizmos(op, scale):
    """Draw dual-ring brush cursor, yellow Soft-falloff circle for Panel Sculpt, Marker ring, or Scissors line."""
    from . import chat_view
    mode, (mx, my) = getattr(op, "tool_mode", "DRAW"), getattr(op, "_mouse_xy", (None, None))
    sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    if mode in ("BRUSH", "CURVE_BRUSH", "PANEL_SCULPT", "PANEL_MARKER") and mx is not None:
        rad = float(getattr(op, "brush_radius_px", 48.0)) * scale
        outer = [(mx + rad * math.cos(2 * math.pi * i / 36), my + rad * math.sin(2 * math.pi * i / 36)) for i in range(37)]
        if mode == "PANEL_SCULPT":
            sh.uniform_float("lineWidth", 2.2); sh.uniform_float("color", (0.98, 0.86, 0.24, 0.92))
            batch_for_shader(sh, "LINE_STRIP", {"pos": outer}).draw(sh)
            return _draw_tag(chat_view, iface_(n_("Soft")), mx + rad + 6.0 * scale, my + 4.0 * scale, scale)
        if mode == "PANEL_MARKER":
            erasing, mr = bool(getattr(op, "_marker_erase", False)), max(12.0 * scale, rad * 0.45)
            ring = [(mx + mr * math.cos(2 * math.pi * i / 32), my + mr * math.sin(2 * math.pi * i / 32)) for i in range(33)]
            sh.uniform_float("lineWidth", 2.0); sh.uniform_float("color", ui_tokens.CORAL if erasing else (0.30, 0.88, 0.78, 0.92))
            batch_for_shader(sh, "LINE_STRIP", {"pos": ring}).draw(sh)
            tier_key = getattr(op, "_marker_tier", "TRUNK")
            tag = iface_(n_("Erase")) if erasing else join([iface_(n_("Marker")), iface_(TIER_LABELS.get(tier_key, TIER_LABELS["TRUNK"]))], " · ")
            return _draw_tag(chat_view, tag, mx + mr + 6.0 * scale, my + 4.0 * scale, scale)
        inner = [(mx + rad * 0.42 * math.cos(2 * math.pi * i / 28), my + rad * 0.42 * math.sin(2 * math.pi * i / 28)) for i in range(29)]
        sh.uniform_float("lineWidth", 2.0); sh.uniform_float("color", (0.22, 0.78, 1.0, 0.90))
        batch_for_shader(sh, "LINE_STRIP", {"pos": outer}).draw(sh)
        sh.uniform_float("lineWidth", 1.2); sh.uniform_float("color", (0.68, 0.42, 1.0, 0.78))
        batch_for_shader(sh, "LINE_STRIP", {"pos": inner}).draw(sh)
        tag = iface_(MODE_LABELS.get(mode, mode))
        if getattr(op, "island_mask", True):
            tag = join([tag, iface_(n_("Island"))], " · ")
        _draw_tag(chat_view, tag, mx + rad + 6.0 * scale, my + 4.0 * scale, scale)
    elif mode == "SCISSORS":
        s0, s1 = getattr(op, "_scissors_start", None), getattr(op, "_scissors_end", None)
        if s0 is not None and s1 is not None:
            sh.uniform_float("lineWidth", 2.6); sh.uniform_float("color", ui_tokens.CORAL)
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
    if mode == "PANEL_MARKER":
        parts.append(iface_(TIER_LABELS.get(getattr(op, "_marker_tier", "TRUNK"), TIER_LABELS["TRUNK"])))
    if getattr(op, "mirror_x", False): parts.append(iface_(n_("Mirror X")))
    if getattr(op, "live_sync", True): parts.append(iface_(n_("Live")))
    parts.append(iface_(PANEL_ON if op.snap_panel else PANEL_OFF))
    if pose_lock.read_pose_lock(context.scene) is not None: parts.append(iface_(LOCK_ON))
    ready_n = len(getattr(op, "_unbridged_names", ()))
    if ready_n > 0: parts.append(iface_(READY_CURVES, curves=plural_(ready_n, "{count} curve", "{count} curves")))
    label = join(parts, " · ")

    size = ui_tokens.TYPE_SMALL * scale
    pad_x, pad_y = 12.0 * scale, 7.0 * scale
    box_w, box_h = chat_view.measure(label, size, font=0, scale=1.0) + 2.0 * pad_x, size * 1.4 + 2.0 * pad_y
    x, y = 64.0 * scale, max(16.0 * scale, region.height - 86.0 * scale - box_h)

    with ui_tokens.themed():
        canvas_rtl.begin(region.width)
        gpu.state.blend_set("ALPHA")
        try:
            chat_view.shape(x, y, box_w, box_h, ui_tokens.OVERLAY_FILL, box_h * 0.5)
            ui_kit.outline((x, y, box_w, box_h), box_h * 0.5, max(1.0, scale), ui_tokens.EDGE)
            chat_view.text(label, x + pad_x, y + pad_y + size * 0.18, size, ui_tokens.OVERLAY_TEXT, font=0)
            if (hint_msg := MODE_HINTS.get(mode)):
                h_txt, h_sz = iface_(hint_msg), ui_tokens.TYPE_MICRO * scale
                hw, hh = chat_view.measure(h_txt, h_sz, font=0, scale=1.0) + 18.0 * scale, h_sz * 1.4 + 8.0 * scale
                hy = max(8.0 * scale, y - hh - 5.0 * scale)
                chat_view.shape(x, hy, hw, hh, ui_tokens.alpha(ui_tokens.OVERLAY_FILL, 0.86), hh * 0.5)
                chat_view.text(h_txt, x + 9.0 * scale, hy + 4.0 * scale + h_sz * 0.14, h_sz, ui_tokens.OVERLAY_MUTED, font=0)
            _draw_cursor_gizmos(op, scale)
        finally:
            gpu.state.blend_set("NONE"); canvas_rtl.end()
