# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive 3D surface panel drawing tool for Garment Studio.

Projects clicked 3D viewport points directly onto the avatar body mesh via BVH raycast, previews the
panel outline and optional L/R mirrored panel in 3D, draws an RTL-safe corner status HUD pill, and
generates a clean all-quad 2D-parameterized garment panel mesh with 1:1 metric pattern UVs ready for
``garment_sew_drape``.
"""

import json
import math

import bmesh
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import canvas_rtl, input_policy, ui_tokens as tk, viewport_hud
from .garment_quad_transfer import compute_packed_pattern_uvs
from .garment_studio_spec import PATTERN_META_PROP, UV_METRIC_NAME, UV_PACKED_NAME
from .ui_text import iface_, n_, rpt_

HUD_TITLE_COUNT = n_("Garment Panel Draw ({count} pts)")
HUD_HINT = n_("Click surface · Backspace: Undo · M: Mirror ({mirror}) · Enter: Build Panel · Esc: Cancel")
HUD_MIRROR_ON = n_("On")
HUD_MIRROR_OFF = n_("Off")


def _fit_panel_uv_frame(points_3d):
    """Project 3D panel contour points onto their best-fit local tangent plane in real-world meters."""
    import numpy as np

    pts = np.asarray(points_3d, dtype=np.float64)
    cent = pts.mean(axis=0)
    rel = pts - cent[None, :]
    _u, _s, vt = np.linalg.svd(rel, full_matrices=False)
    t1 = vt[0]
    t2 = vt[1] if len(vt) > 1 else np.array([0.0, 0.0, 1.0])
    # Prefer vertical alignment for t2 (+Z upward).
    if abs(t1[2]) > abs(t2[2]):
        t1, t2 = t2, t1
    if t2[2] < 0.0:
        t2 = -t2
    uv = np.column_stack([rel @ t1, rel @ t2])
    uv -= uv.min(axis=0)[None, :]
    nrm = np.cross(t1, t2)
    nlen = float(np.linalg.norm(nrm))
    nrm = (nrm / nlen) if nlen > 1e-8 else np.array([0.0, -1.0, 0.0])
    return cent, t1, t2, nrm, uv


def _sample_closed_poly(pts, nrms, s_frac):
    """Arc-length sample ``(point, normal)`` along closed polyline ``pts`` for ``s_frac in [0, 1]``."""
    n = len(pts)
    lens = [(pts[(i + 1) % n] - pts[i]).length for i in range(n)]
    total = sum(lens)
    if total < 1e-8:
        return pts[0].copy(), nrms[0].copy()
    target = (s_frac % 1.0) * total
    acc = 0.0
    for i, seg_len in enumerate(lens):
        if acc + seg_len >= target or i == n - 1:
            t = max(0.0, min(1.0, (target - acc) / max(seg_len, 1e-8)))
            j = (i + 1) % n
            p = pts[i].lerp(pts[j], t)
            nm = nrms[i].lerp(nrms[j], t)
            return p, (nm.normalized() if nm.length > 1e-6 else Vector((0.0, -1.0, 0.0)))
        acc += seg_len
    return pts[0].copy(), nrms[0].copy()


def build_drawn_panel_mesh(
    name,
    points_3d,
    normals_3d,
    *,
    body_obj=None,
    mirror_x=False,
    clearance_mm=3.5,
    subdiv_u=6,
    subdiv_v=6,
):
    """Build a clean all-quad surface-conforming garment panel mesh preserving all >= 3 clicked contour points."""
    import numpy as np

    if len(points_3d) < 3:
        raise ValueError(rpt_("Place at least 3 points on the avatar surface to build a garment panel"))
    pts = [Vector(p) for p in points_3d]
    nrms = [Vector(n).normalized() if Vector(n).length > 1e-6 else Vector((0.0, -1.0, 0.0)) for n in normals_3d]
    if len(pts) == 3:
        pts = [pts[0], pts[1], pts[2], (pts[0] + pts[2]) * 0.5]
        nrms = [nrms[0], nrms[1], nrms[2], (nrms[0] + nrms[2]).normalized()]

    su = max(2, min(20, int(subdiv_u)))
    sv = max(2, min(20, int(subdiv_v)))
    clr_m = max(0.001, float(clearance_mm) * 0.001)
    cx = float(body_obj.location.x) if body_obj is not None else 0.0

    # Coons patch boundaries arc-length sampled over the ENTIRE clicked polyline (preserves >4 points faithfully).
    c_bot = [_sample_closed_poly(pts, nrms, 0.25 * (i / float(su))) for i in range(su + 1)]
    c_right = [_sample_closed_poly(pts, nrms, 0.25 + 0.25 * (j / float(sv))) for j in range(sv + 1)]
    c_top = [_sample_closed_poly(pts, nrms, 0.75 - 0.25 * (i / float(su))) for i in range(su + 1)]
    c_left = [_sample_closed_poly(pts, nrms, 1.0 - 0.25 * (j / float(sv))) for j in range(sv + 1)]
    p00, p10, p11, p01 = c_bot[0][0], c_bot[-1][0], c_top[-1][0], c_top[0][0]
    n00, n10, n11, n01 = c_bot[0][1], c_bot[-1][1], c_top[-1][1], c_top[0][1]

    body_bvh = None
    if body_obj is not None and body_obj.type == "MESH" and len(body_obj.data.polygons) > 0:
        bmw = body_obj.matrix_world
        body_obj.data.calc_loop_triangles()
        body_bvh = BVHTree.FromPolygons(
            [bmw @ v.co for v in body_obj.data.vertices],
            [tuple(t.vertices) for t in body_obj.data.loop_triangles],
            all_triangles=True,
        )

    def _grid_for(flip_x=False):
        out_v = np.zeros((sv + 1, su + 1, 3), dtype=np.float64)
        for j in range(sv + 1):
            v_t = j / float(sv)
            for i in range(su + 1):
                u_t = i / float(su)
                p = (
                    c_bot[i][0] * (1.0 - v_t) + c_top[i][0] * v_t
                    + c_left[j][0] * (1.0 - u_t) + c_right[j][0] * u_t
                    - (p00 * ((1.0 - u_t) * (1.0 - v_t)) + p10 * (u_t * (1.0 - v_t)) + p11 * (u_t * v_t) + p01 * ((1.0 - u_t) * v_t))
                )
                n_v = (
                    c_bot[i][1] * (1.0 - v_t) + c_top[i][1] * v_t
                    + c_left[j][1] * (1.0 - u_t) + c_right[j][1] * u_t
                    - (n00 * ((1.0 - u_t) * (1.0 - v_t)) + n10 * (u_t * (1.0 - v_t)) + n11 * (u_t * v_t) + n01 * ((1.0 - u_t) * v_t))
                )
                n_v = n_v.normalized() if n_v.length > 1e-6 else Vector((0.0, -1.0, 0.0))
                if flip_x:
                    p = Vector((2.0 * cx - p.x, p.y, p.z))
                    n_v = Vector((-n_v.x, n_v.y, n_v.z)).normalized()
                if body_bvh is not None:
                    loc, bnrm, _idx, _dist = body_bvh.find_nearest(p)
                    if loc is not None and bnrm.length > 1e-6:
                        p_off = loc + bnrm.normalized() * clr_m
                    else:
                        p_off = p + n_v * clr_m
                else:
                    p_off = p + n_v * clr_m
                out_v[j, i] = (p_off.x, p_off.y, p_off.z)
        if flip_x:
            out_v = out_v[:, ::-1, :].copy()
        return out_v

    grids = [_grid_for(flip_x=False)]
    if mirror_x:
        grids.append(_grid_for(flip_x=True))

    bm = bmesh.new()
    uv_metric = bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_packed = bm.loops.layers.uv.new(UV_PACKED_NAME)
    all_verts_list = []
    all_uvs_list = []
    hem_indices, seam_indices = [], []
    u_cursor = 0.0

    for g_i, grid in enumerate(grids):
        rows, cols = grid.shape[:2]
        flat = grid.reshape(-1, 3)
        _c, _t1, _t2, _n, uv2 = _fit_panel_uv_frame(flat)
        uv2[:, 0] += u_cursor
        u_cursor = float(uv2[:, 0].max()) + 0.04
        uv2_grid = uv2.reshape(rows, cols, 2)
        base = len(all_verts_list)
        bm_grid = [[bm.verts.new(Vector(grid[r, c])) for c in range(cols)] for r in range(rows)]
        for r in range(rows):
            for c in range(cols):
                all_verts_list.append(grid[r, c])
                all_uvs_list.append(uv2_grid[r, c])
        for r in range(rows - 1):
            for c in range(cols - 1):
                f = bm.faces.new((bm_grid[r][c], bm_grid[r][c + 1], bm_grid[r + 1][c + 1], bm_grid[r + 1][c]))
                f.material_index = g_i
                f.smooth = True
                for loop, (rr, cc) in zip(f.loops, ((r, c), (r, c + 1), (r + 1, c + 1), (r + 1, c))):
                    loop[uv_metric].uv = (float(uv2_grid[rr, cc, 0]), float(uv2_grid[rr, cc, 1]))
        hem_indices.extend(base + c for c in range(cols))
        seam_indices.extend(base + r * cols for r in range(rows))
        seam_indices.extend(base + r * cols + (cols - 1) for r in range(rows))

    uv_arr = np.asarray(all_uvs_list, dtype=np.float64)
    packed_arr, _scale = compute_packed_pattern_uvs(uv_arr)
    bm.verts.index_update()
    for f in bm.faces:
        for loop in f.loops:
            vi = loop.vert.index
            loop[uv_packed].uv = (float(packed_arr[vi, 0]), float(packed_arr[vi, 1]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.vertex_groups.new(name="angelo_hem").add(sorted(set(hem_indices)), 1.0, "REPLACE")
    obj.vertex_groups.new(name="angelo_seam").add(sorted(set(seam_indices)), 1.0, "REPLACE")
    obj.data[PATTERN_META_PROP] = json.dumps({
        "block": "CUSTOM_DRAWN", "fabric_preset": "COTTON_POPLIN", "layer_order": 1, "seam_pairs": [],
    })
    return obj


def draw_panel_hud(op, context):
    """Theme-aware RTL-safe glass HUD pill showing panel draw instructions and point count."""
    region = getattr(context, "region", None)
    if region is None:
        return
    mirror_txt = iface_(HUD_MIRROR_ON if op._mirror else HUD_MIRROR_OFF)
    title = iface_(HUD_TITLE_COUNT, count=len(op._points))
    hint = iface_(HUD_HINT, mirror=mirror_txt)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(hint))
    finally:
        canvas_rtl.end()


def _draw_panel_3d(op):
    hover = getattr(op, "_hover", None)
    if not op._points and hover is None:
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    prev_depth, prev_blend = gpu.state.depth_test_get(), gpu.state.blend_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0)
        gpu.state.point_size_set(9.0)
        shader.bind()
        with tk.themed():
            coords = [tuple(p) for p in op._points]
            if len(coords) >= 2:
                loop = coords + ([coords[0]] if len(coords) >= 3 else [])
                shader.uniform_float("color", tk.TEAL)
                batch_for_shader(shader, "LINE_STRIP", {"pos": loop}).draw(shader)
                if getattr(op, "_mirror", False):
                    cx = float(op._body.location.x) if getattr(op, "_body", None) is not None else 0.0
                    m_loop = [(2.0 * cx - p[0], p[1], p[2]) for p in loop]
                    shader.uniform_float("color", tk.alpha(tk.TEAL_HOVER, 0.55))
                    batch_for_shader(shader, "LINE_STRIP", {"pos": m_loop}).draw(shader)
            if hover is not None and coords:
                shader.uniform_float("color", tk.alpha(tk.TEAL_HOVER, 0.85))
                batch_for_shader(shader, "LINE_STRIP", {"pos": [coords[-1], tuple(hover)]}).draw(shader)
            if coords:
                shader.uniform_float("color", tk.AMBER)
                batch_for_shader(shader, "POINTS", {"pos": coords}).draw(shader)
            if hover is not None:
                shader.uniform_float("color", tk.TEXT)
                batch_for_shader(shader, "POINTS", {"pos": [tuple(hover)]}).draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.point_size_set(1.0)
        gpu.state.depth_test_set(prev_depth)
        gpu.state.blend_set(prev_blend)


def _raycast_surface(context, body, coord):
    region, rv3d = context.region, context.region_data
    if region is None or rv3d is None:
        return None, None, None
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
    deps = context.evaluated_depsgraph_get()
    if body is not None and body.type == "MESH":
        mw = body.matrix_world
        try:
            mw_inv = mw.inverted()
            ev = body.evaluated_get(deps)
            hit, loc_l, nrm_l, _idx = ev.ray_cast(mw_inv @ origin, (mw_inv.to_3x3() @ direction).normalized())
            if hit:
                return mw @ Vector(loc_l), (mw.to_3x3() @ Vector(nrm_l)).normalized(), body
        except ValueError:
            pass
    hit, loc, nrm, _idx, hit_obj, _mat = context.scene.ray_cast(deps, origin, direction)
    if hit:
        return loc.copy(), nrm.copy(), hit_obj
    return None, None, None


class ANGELO_OT_garment_draw_panel(bpy.types.Operator):
    bl_idname = "angelo.garment_draw_panel"
    bl_label = "Draw Garment Panel on Surface"
    bl_description = "Click points directly on an avatar mesh to draw a 2D-parameterized quad garment panel"
    bl_options = {"REGISTER", "UNDO"}

    mirror_x: bpy.props.BoolProperty(name="Mirror L/R", default=True)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.5, min=0.5, max=25.0)

    def _cleanup(self, context=None):
        viewport_hud.clear_status(context)
        if getattr(self, "_h2d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h2d, "WINDOW")
            self._h2d = None
        if getattr(self, "_h3d", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._h3d, "WINDOW")
            self._h3d = None
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Garment Panel Draw from a 3D Viewport"))
            return {"CANCELLED"}
        self._points, self._normals, self._hover, self._armed = [], [], None, False
        self._mirror = bool(self.mirror_x)
        self._body = context.active_object if (context.active_object and context.active_object.type == "MESH") else None
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_panel_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(draw_panel_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(HUD_HINT, mirror=iface_(HUD_MIRROR_ON if self._mirror else HUD_MIRROR_OFF)))
        context.window_manager.modal_handler_add(self)
        viewport_hud.tag_3d_redraw(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type in viewport_hud.NAV_EVENTS or input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type == "MOUSEMOVE":
            self._armed = True
            loc, _nrm, _obj = _raycast_surface(context, self._body, (event.mouse_region_x, event.mouse_region_y))
            self._hover = loc
            return {"PASS_THROUGH"}
        if event.type == "BACK_SPACE" and event.value == "PRESS":
            if self._points:
                self._points.pop()
                self._normals.pop()
            return {"RUNNING_MODAL"}
        if event.type == "M" and event.value == "PRESS":
            self._mirror = not self._mirror
            viewport_hud.set_status(context, iface_(HUD_HINT, mirror=iface_(HUD_MIRROR_ON if self._mirror else HUD_MIRROR_OFF)))
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and event.value == "PRESS":
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            if len(self._points) < 3:
                self.report({"WARNING"}, rpt_("Place at least 3 points before finishing a garment panel"))
                return {"CANCELLED"}
            obj = build_drawn_panel_mesh(
                "Drawn_Garment_Panel", self._points, self._normals,
                body_obj=self._body, mirror_x=self._mirror, clearance_mm=self.clearance_mm,
            )
            context.view_layer.objects.active = obj
            return {"FINISHED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            loc, nrm, hit_obj = _raycast_surface(context, self._body, (event.mouse_region_x, event.mouse_region_y))
            if loc is not None:
                self._points.append(loc)
                self._normals.append(nrm)
                self._hover = loc
                if self._body is None and hit_obj is not None and hit_obj.type == "MESH":
                    self._body = hit_obj
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


CLASSES = (ANGELO_OT_garment_draw_panel,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
