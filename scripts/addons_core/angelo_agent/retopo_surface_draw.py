# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive manual surface-snapped retopology mode (BVH live snap, quad fill, loop insert, relax)."""

import bmesh
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import canvas_rtl, card_scene, input_policy, ui_tokens as tk, viewport_hud
from .ui_text import iface_, n_, plural_, rpt_

HUD_TITLE_FMT = n_("Manual Retopo ({quads} quads, {dots} dots)")
HUD_HINT = n_("Click: Place Dot (4 = Quad) | Backspace: Undo | L: Loop | E: Extend Strip | R: Relax | M: Mirror ({mirror}) | Enter: Finish | Esc: Cancel")
HUD_ON = n_("On")
HUD_OFF = n_("Off")


def build_source_bvh(source_obj):
    """Build a world-space triangle ``BVHTree`` from ``source_obj``."""
    deps = bpy.context.evaluated_depsgraph_get()
    ev = source_obj.evaluated_get(deps)
    em = ev.to_mesh()
    try:
        em.calc_loop_triangles()
        mw = source_obj.matrix_world
        verts = [mw @ v.co for v in em.vertices]
        tris = [tuple(t.vertices) for t in em.loop_triangles]
        if not verts or not tris:
            raise ValueError("Source retopology mesh has no faces")
        return BVHTree.FromPolygons(verts, tris, all_triangles=True)
    finally:
        ev.to_mesh_clear()


def snap_points_to_surface(source_bvh, points_world, clearance_m=0.0002):
    """Project each 3D world point onto ``source_bvh`` offset slightly outward along surface normal."""
    snapped, normals = [], []
    up = Vector((0.0, 0.0, 1.0))
    for pt in points_world:
        v = Vector(pt)
        loc, norm, _idx, _dist = source_bvh.find_nearest(v)
        n = up if loc is None else (norm.normalized() if norm.length > 1e-6 else up)
        snapped.append(v if loc is None else (loc + n * float(clearance_m)))
        normals.append(n)
    return snapped, normals


def _find_or_create_vert(bm, co, merge_tol=0.004):
    best_v = min((v for v in bm.verts if (v.co - co).length < float(merge_tol)),
                 key=lambda v: (v.co - co).length, default=None)
    return best_v if best_v is not None else bm.verts.new(co)


def build_quad_from_dots(bm, source_bvh, pts_world, *, mirror_x=False, clearance_m=0.0002, merge_tol=0.004):
    """Create a surface-snapped quad from 4 ordered points (and optional X-mirrored twin)."""
    if len(pts_world) != 4:
        raise ValueError("build_quad_from_dots requires exactly 4 points")
    snapped, nrms = snap_points_to_surface(source_bvh, pts_world, clearance_m=clearance_m)
    avg_n = sum(nrms, Vector((0.0, 0.0, 0.0)))
    avg_n = avg_n.normalized() if avg_n.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    # Ensure CCW winding matches outward surface normal.
    if (snapped[1] - snapped[0]).cross(snapped[2] - snapped[0]).dot(avg_n) < 0.0:
        snapped = [snapped[0], snapped[3], snapped[2], snapped[1]]

    created = []
    def _add_quad(pts, exclude=None):
        vq = [_find_or_create_vert(bm, p, merge_tol=merge_tol) for p in pts]
        if len(set(vq)) == 4 and (exclude is None or set(vq) != exclude):
            try:
                f = bm.faces.new(tuple(vq))
                f.smooth = True
                created.append(f)
            except ValueError:
                pass
        return vq

    v_quad = _add_quad(snapped)
    if mirror_x:
        m_pts = [Vector((-p.x if abs(p.x) > merge_tol else 0.0, p.y, p.z)) for p in snapped]
        m_snapped, _ = snap_points_to_surface(source_bvh, m_pts, clearance_m=clearance_m)
        # Reverse order on mirror to keep outward CCW winding.
        _add_quad([m_snapped[0], m_snapped[3], m_snapped[2], m_snapped[1]], exclude=set(v_quad))
    return created


def insert_surface_edge_loop(bm, source_bvh, seed_edge, *, clearance_m=0.0002):
    """Subdivide the quad ring containing ``seed_edge`` and project all inserted vertices onto ``source_bvh``."""
    ring = {seed_edge}
    queue = [seed_edge]
    while queue:
        e = queue.pop()
        for f in e.link_faces:
            if len(f.verts) != 4:
                continue
            ev = set(e.verts)
            for oe in f.edges:
                if oe not in ring and not (set(oe.verts) & ev):
                    ring.add(oe)
                    queue.append(oe)

    res = bmesh.ops.subdivide_edges(bm, edges=list(ring), cuts=1, use_grid_fill=True)
    new_verts = [g for g in res["geom_inner"] if isinstance(g, bmesh.types.BMVert)]
    if new_verts:
        snapped, _ = snap_points_to_surface(source_bvh, [v.co for v in new_verts], clearance_m=clearance_m)
        for v, co in zip(new_verts, snapped):
            v.co = co
    return len(new_verts)


def extend_boundary_strip(bm, source_bvh, boundary_edges, delta_world, *, clearance_m=0.0002):
    """Extrude a chain of boundary edges by ``delta_world`` and snap the new strip onto ``source_bvh``."""
    if not boundary_edges:
        return 0
    res = bmesh.ops.extrude_edge_only(bm, edges=list(boundary_edges))
    new_verts = [g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)]
    dv = Vector(delta_world)
    snapped, _ = snap_points_to_surface(source_bvh, [v.co + dv for v in new_verts], clearance_m=clearance_m)
    for v, co in zip(new_verts, snapped):
        v.co = co
    return len(new_verts)


def relax_surface_locked(bm, source_bvh, *, iterations=3, strength=0.45, preserve_boundaries=True, clearance_m=0.0002):
    """Relax quad vertices toward neighbor centroids while re-projecting onto ``source_bvh`` every step."""
    s = max(0.0, min(1.0, float(strength)))
    iters = max(1, min(12, int(iterations)))
    for _ in range(iters):
        updates = {}
        for v in bm.verts:
            if preserve_boundaries and v.is_boundary:
                continue
            nbrs = [e.other_vert(v).co for e in v.link_edges]
            if len(nbrs) < 2:
                continue
            avg = sum(nbrs, Vector((0.0, 0.0, 0.0))) / float(len(nbrs))
            updates[v] = v.co.lerp(avg, s)
        if not updates:
            break
        verts_u = list(updates.keys())
        snapped, _ = snap_points_to_surface(source_bvh, [updates[v] for v in verts_u], clearance_m=clearance_m)
        for v, co in zip(verts_u, snapped):
            v.co = co
    return len(bm.verts)


def _hovered_boundary_strip(bm, hit_world):
    """Collect the continuous boundary edge strip nearest to ``hit_world`` (stops at sharp corners)."""
    b_edges = [ed for ed in bm.edges if ed.is_boundary]
    if not b_edges:
        return []
    seed = (
        min(b_edges, key=lambda ed: (((ed.verts[0].co + ed.verts[1].co) * 0.5) - hit_world).length)
        if hit_world is not None else b_edges[0]
    )
    b_set = set(b_edges)
    strip = {seed}
    queue = [seed]
    while queue:
        cur = queue.pop()
        cur_dir = cur.verts[1].co - cur.verts[0].co
        if cur_dir.length < 1e-6:
            continue
        cur_dir.normalize()
        for v in cur.verts:
            for nb in v.link_edges:
                if nb in strip or nb not in b_set:
                    continue
                nb_dir = nb.verts[1].co - nb.verts[0].co
                if nb_dir.length > 1e-6 and abs(cur_dir.dot(nb_dir.normalized())) > 0.35:
                    strip.add(nb)
                    queue.append(nb)
    return list(strip)


def draw_retopo_hud(op, context):
    """RTL-safe glass HUD pill for interactive Manual Retopology mode."""
    region = getattr(context, "region", None)
    if region is None:
        return
    mirror_txt = iface_(HUD_ON if op._mirror else HUD_OFF)
    n_quads = len(op._bm.faces) if getattr(op, "_bm", None) is not None else 0
    line1 = iface_(HUD_TITLE_FMT, quads=n_quads, dots=len(op._dots))
    line2 = iface_(HUD_HINT, mirror=mirror_txt)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(line1), canvas_rtl.visual(line2))
    finally:
        canvas_rtl.end()


def _draw_retopo_3d(op):
    setters = (gpu.state.blend_set, gpu.state.depth_test_set, gpu.state.line_width_set, gpu.state.point_size_set)
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        for fn, val in zip(setters, ("ALPHA", "NONE", 2.0, 8.0)):
            fn(val)
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        sh.bind()
        def _emit(kind, pts, col):
            if pts:
                sh.uniform_float("color", col)
                batch_for_shader(sh, kind, {"pos": pts}).draw(sh)
        with tk.themed():
            bm = getattr(op, "_bm", None)
            if bm is not None:
                tris = [p for f in bm.faces for vs in ([tuple(v.co) for v in f.verts],)
                        for k in range(1, len(vs) - 1) for p in (vs[0], vs[k], vs[k + 1])]
                _emit("TRIS", tris, tk.alpha(tk.TEAL, 0.24))
                _emit("LINES", [tuple(v.co) for e in bm.edges for v in e.verts], tk.alpha(tk.TEAL, 0.95))
            dots = [tuple(p) for p in (getattr(op, "_dots", None) or ())]
            hover = getattr(op, "_hover_pt", None)
            if len(dots) == 3 and hover is not None:
                hp = tuple(hover)
                _emit("TRIS", [dots[0], dots[1], dots[2], dots[0], dots[2], hp], tk.alpha(tk.AMBER, 0.26))
                _emit("LINE_STRIP", [dots[0], dots[1], dots[2], hp, dots[0]], tk.alpha(tk.AMBER, 0.90))
            elif dots and hover is not None:
                _emit("LINE_STRIP", dots + [tuple(hover)], tk.alpha(tk.AMBER, 0.85))
            _emit("POINTS", dots, tk.AMBER)
            if hover is not None:
                _emit("POINTS", [tuple(hover)], tk.FOCUS)
    finally:
        for fn, val in zip(setters, prev):
            fn(val)


class ANGELO_OT_retopo_surface_draw(bpy.types.Operator):
    bl_idname = "angelo.retopo_surface_draw"
    bl_label = "Manual Surface Retopology"
    bl_description = "Draw clean surface-snapped quads directly on a high-poly mesh with live symmetry and relax"
    bl_options = {"REGISTER", "UNDO"}

    mirror_x: bpy.props.BoolProperty(name="Mirror X", default=True)
    clearance_mm: bpy.props.FloatProperty(name="Surface Offset (mm)", default=0.2, min=0.0, max=5.0)

    def _sync_status(self, context):
        viewport_hud.set_status(context, iface_(HUD_HINT, mirror=iface_(HUD_ON if self._mirror else HUD_OFF)))

    def _cleanup(self, context=None):
        for attr in ("_h2d", "_h3d"):
            h = getattr(self, attr, None)
            if h is not None:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
                setattr(self, attr, None)
        if getattr(self, "_bm", None) is not None:
            self._bm.free()
            self._bm = None
        viewport_hud.clear_status(context or bpy.context)
        viewport_hud.tag_3d_redraw(context)

    def cancel(self, context):
        self._cleanup(context)

    def invoke(self, context, _event):
        from . import agent_tool_scope
        if agent_tool_scope.agent_acting():
            return {"CANCELLED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, rpt_("Run Manual Surface Retopology from a 3D Viewport"))
            return {"CANCELLED"}
        src = context.active_object
        if src is None or src.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a target high-poly mesh first"))
            return {"CANCELLED"}
        self._source, self._bvh, self._bm = src, build_source_bvh(src), bmesh.new()
        self._dots, self._quad_history, self._hover_pt, self._mirror = [], [], None, bool(self.mirror_x)
        self._esc_confirm = False
        self._armed = False
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_retopo_3d, (self,), "WINDOW", "POST_VIEW")
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(draw_retopo_hud, (self, context), "WINDOW", "POST_PIXEL")
        self._sync_status(context)
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _raycast_cursor(self, context, event):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None
        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        loc, nrm, _idx, _dist = self._bvh.ray_cast(origin, direction)
        if loc is None:
            return None
        n = nrm.normalized() if nrm.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        return loc + n * (self.clearance_mm * 0.001)

    def _undo_step(self):
        if self._dots:
            self._dots.pop()
            return
        if self._bm is None or not self._bm.faces:
            return
        to_del = []
        while self._quad_history and not to_del:
            to_del = [f for f in self._quad_history.pop() if f.is_valid]
        bmesh.ops.delete(self._bm, geom=to_del or [list(self._bm.faces)[-1]], context="FACES_ONLY")
        for seq, ctx in ((self._bm.edges, "EDGES"), (self._bm.verts, "VERTS")):
            loose = [g for g in seq if g.is_valid and not g.link_faces]
            if loose:
                bmesh.ops.delete(self._bm, geom=loose, context=ctx)

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager) or event.type in viewport_hud.NAV_EVENTS:
            return {"PASS_THROUGH"}
        if context.area:
            context.area.tag_redraw()
        if event.type == "MOUSEMOVE":
            self._armed = True
            self._hover_pt = self._raycast_cursor(context, event)
            return {"RUNNING_MODAL"}
        if event.value != "PRESS":
            return {"PASS_THROUGH"}
        if event.type == "RIGHTMOUSE":
            # Never discard drawn quads/dots on an accidental right-click (especially in right-click-select keymaps).
            if self._bm is not None and (len(self._bm.faces) > 0 or len(self._dots) > 0):
                self._esc_confirm = False
                self._sync_status(context)
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            return {"CANCELLED"}
        if event.type == "ESC":
            if self._bm is not None and len(self._bm.faces) > 0 and not getattr(self, "_esc_confirm", False):
                self._esc_confirm = True
                viewport_hud.set_status(context, plural_(
                    len(self._bm.faces), "Press Esc again to discard {count} retopo quad, or Enter to keep it",
                    "Press Esc again to discard {count} retopo quads, or Enter to keep them",
                ))
                return {"RUNNING_MODAL"}
            self._cleanup(context)
            return {"CANCELLED"}
        if getattr(self, "_esc_confirm", False):
            self._esc_confirm = False
            self._sync_status(context)
        if event.type == "BACK_SPACE":
            self._undo_step()
            return {"RUNNING_MODAL"}
        if event.type == "M":
            self._mirror = not self._mirror
            self._sync_status(context)
            return {"RUNNING_MODAL"}
        if event.type == "R":
            relax_surface_locked(self._bm, self._bvh, iterations=2, clearance_m=self.clearance_mm * 0.001)
            return {"RUNNING_MODAL"}
        if event.type == "L" and len(self._bm.edges) > 0:
            hit = self._raycast_cursor(context, event)
            seed = min(self._bm.edges, key=lambda edge: (((edge.verts[0].co + edge.verts[1].co) * 0.5) - hit).length if hit is not None else edge.index)
            insert_surface_edge_loop(self._bm, self._bvh, seed, clearance_m=self.clearance_mm * 0.001)
            return {"RUNNING_MODAL"}
        if event.type == "E":
            hit = self._raycast_cursor(context, event)
            if b_edges := _hovered_boundary_strip(self._bm, hit):
                mid = sum(((be.verts[0].co + be.verts[1].co) * 0.5 for be in b_edges), Vector((0, 0, 0))) / len(b_edges)
                diff = (hit - mid) if hit is not None else Vector((0.0, 0.0, 0.02))
                step = diff.normalized() * min(0.06, max(0.008, diff.length)) if diff.length > 1e-5 else Vector((0, 0, 0.02))
                extend_boundary_strip(self._bm, self._bvh, b_edges, step, clearance_m=self.clearance_mm * 0.001)
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER"}:
            if not getattr(self, "_armed", False):
                return {"RUNNING_MODAL"}
            bm, self._bm = self._bm, None
            self._cleanup(context)
            if len(bm.faces) == 0:
                bm.free()
                self.report({"WARNING"}, rpt_("Create at least one quad before finishing retopology"))
                return {"CANCELLED"}
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            mesh = bpy.data.meshes.new(self._source.name + "_Retopo_Mesh")
            bm.to_mesh(mesh)
            bm.free()
            obj = bpy.data.objects.new(self._source.name + "_Retopo", mesh)
            context.scene.collection.objects.link(obj)
            context.view_layer.objects.active = obj
            return {"FINISHED"}
        if event.type == "LEFTMOUSE":
            if (loc := self._raycast_cursor(context, event)) is not None:
                self._hover_pt = loc
                self._dots.append(loc)
                if len(self._dots) == 4:
                    if created := build_quad_from_dots(self._bm, self._bvh, self._dots[-4:], mirror_x=self._mirror, clearance_m=self.clearance_mm * 0.001):
                        self._quad_history.append(created)
                    self._dots.clear()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


def _resolve_retopo_pair(context, object_name, source_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    retopo_obj = scene.objects.get(object_name) if object_name else scope.active()
    if retopo_obj is None or retopo_obj.type != "MESH":
        raise ValueError(rpt_("Select a retopology mesh first"))
    src_obj = scene.objects.get(source_name) if source_name else None
    if src_obj is None:
        src_obj = next((o for o in scope.selected() if o.type == "MESH" and o != retopo_obj), None)
    if src_obj is None or src_obj.type != "MESH":
        raise ValueError(rpt_("Select a high-poly source mesh to snap onto"))
    scope.take([retopo_obj, src_obj])
    return retopo_obj, src_obj, layer


def _run_retopo_world_edit(context, object_name, source_name, edit_fn):
    from .cloth_refit_ops import check_writable_targets
    retopo_obj, src_obj, layer = _resolve_retopo_pair(context, object_name, source_name)
    check_writable_targets([retopo_obj])
    bvh = build_source_bvh(src_obj)
    bm = bmesh.new()
    try:
        bm.from_mesh(retopo_obj.data)
        bm.edges.ensure_lookup_table()
        from . import mesh_transform
        mw = retopo_obj.matrix_world.copy()
        mesh_transform.bake(bm, mw)
        added = edit_fn(bm, bvh)
        mesh_transform.bake(bm, mw.inverted())
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(retopo_obj.data)
    finally:
        bm.free()
    retopo_obj.data.update()
    if layer is not None:
        layer.update()
    return added


class ANGELO_OT_retopo_insert_loop(bpy.types.Operator):
    bl_idname = "angelo.retopo_insert_loop"
    bl_label = "Retopo Insert Surface Loop"
    bl_description = "Insert a quad edge loop across a retopology mesh and snap new vertices onto the source surface"
    bl_options = {"REGISTER", "UNDO"}

    object_name: bpy.props.StringProperty(name="Retopo Mesh", default="")
    source_name: bpy.props.StringProperty(name="Source Mesh", default="")
    edge_index: bpy.props.IntProperty(name="Seed Edge", default=-1)
    clearance_mm: bpy.props.FloatProperty(name="Surface Offset (mm)", default=0.2, min=0.0, max=5.0)

    def execute(self, context):
        def _op(bm, bvh):
            if not bm.edges:
                raise ValueError(rpt_("Retopology mesh has no edges"))
            seed = bm.edges[self.edge_index] if 0 <= self.edge_index < len(bm.edges) else next((e for e in bm.edges if e.select), bm.edges[0])
            return insert_surface_edge_loop(bm, bvh, seed, clearance_m=self.clearance_mm * 0.001)
        try:
            added = _run_retopo_world_edit(context, self.object_name, self.source_name, _op)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Inserted surface loop ({n} vertices snapped)", n=added))
        return {"FINISHED"}


class ANGELO_OT_retopo_extend_strip(bpy.types.Operator):
    bl_idname = "angelo.retopo_extend_strip"
    bl_label = "Retopo Extend Boundary Strip"
    bl_description = "Extend selected or open boundary edges of a retopology mesh and snap onto the source surface"
    bl_options = {"REGISTER", "UNDO"}

    object_name: bpy.props.StringProperty(name="Retopo Mesh", default="")
    source_name: bpy.props.StringProperty(name="Source Mesh", default="")
    delta: bpy.props.FloatVectorProperty(name="Direction Delta", size=3, default=(0.0, 0.0, 0.02))
    clearance_mm: bpy.props.FloatProperty(name="Surface Offset (mm)", default=0.2, min=0.0, max=5.0)

    def execute(self, context):
        def _op(bm, bvh):
            b_edges = [e for e in bm.edges if e.is_boundary and e.select] or [e for e in bm.edges if e.is_boundary]
            if not b_edges:
                raise ValueError(rpt_("Retopology mesh has no boundary edges to extend"))
            return extend_boundary_strip(bm, bvh, b_edges, tuple(self.delta), clearance_m=self.clearance_mm * 0.001)
        try:
            added = _run_retopo_world_edit(context, self.object_name, self.source_name, _op)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Extended boundary strip ({n} vertices snapped)", n=added))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_retopo_surface_draw, ANGELO_OT_retopo_insert_loop, ANGELO_OT_retopo_extend_strip)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
