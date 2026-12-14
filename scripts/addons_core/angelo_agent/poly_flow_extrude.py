# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Curvature-preserving Set Flow loop fitting and manifold Smart Extrude operators.

Clean-room BMesh implementations:
- ``compute_catmull_rom_flow_point``: centripetal Catmull-Rom cubic interpolation across
  surrounding cross-ring vertices so adjusted edge loops follow natural surface curvature.
- ``apply_set_flow``: fits selected or explicitly indexed edge loops onto surrounding cross-ring
  curvature with optional boundary pinning and X-axis symmetry.
- ``apply_smart_extrude``: push-pull extrusion that merges coplanar side walls, strips zero-area
  and interior lamina faces, welds touching geometry within tolerance, and recalculates outward
  normals cleanly.
"""

import math

try:
    import bmesh
    import bpy
    from mathutils import Vector
except ImportError:
    bmesh = bpy = Vector = None

from . import card_scene
from .ui_text import rpt_

_LAST_POLY_RECEIPT = {}


def last_poly_receipt():
    return dict(_LAST_POLY_RECEIPT)


def compute_catmull_rom_flow_point(p0, p1, p2, p3, alpha=0.5):
    """Evaluate centripetal Catmull-Rom spline midpoint between ``p1`` and ``p2`` using ``p0, p3``."""
    import numpy as np

    a0 = np.asarray(p0, dtype=np.float64)
    a1 = np.asarray(p1, dtype=np.float64)
    a2 = np.asarray(p2, dtype=np.float64)
    a3 = np.asarray(p3, dtype=np.float64)

    def _dt(u, v):
        d = float(np.linalg.norm(v - u))
        return max(1e-6, d ** float(alpha))

    t0 = 0.0
    t1 = t0 + _dt(a0, a1)
    t2 = t1 + _dt(a1, a2)
    t3 = t2 + _dt(a2, a3)
    t = 0.5 * (t1 + t2)

    A1 = ((t1 - t) / (t1 - t0)) * a0 + ((t - t0) / (t1 - t0)) * a1
    A2 = ((t2 - t) / (t2 - t1)) * a1 + ((t - t1) / (t2 - t1)) * a2
    A3 = ((t3 - t) / (t3 - t2)) * a2 + ((t - t2) / (t3 - t2)) * a3
    B1 = ((t2 - t) / (t2 - t0)) * A1 + ((t - t0) / (t2 - t0)) * A2
    B2 = ((t3 - t) / (t3 - t1)) * A2 + ((t - t1) / (t3 - t1)) * A3
    return ((t2 - t) / (t2 - t1)) * B1 + ((t - t1) / (t2 - t1)) * B2


def _cross_ring_chain(vert, loop_edges):
    """Find the two opposite cross-edges leaving ``vert`` perpendicular to ``loop_edges``."""
    cross_verts = []
    for e in vert.link_edges:
        if e in loop_edges:
            continue
        cross_verts.append(e.other_vert(vert))
    if len(cross_verts) != 2:
        return None
    v_prev, v_next = cross_verts[0], cross_verts[1]

    def _step_outer(cur, back):
        # Continue across a quad-regular valence-4 vertex along the opposite edge.
        if len(cur.link_edges) == 4:
            cur_dir = (cur.co - back.co).normalized() if (cur.co - back.co).length > 1e-8 else Vector((0, 0, 1))
            best_v, best_dot = None, -2.0
            for e in cur.link_edges:
                ov = e.other_vert(cur)
                if ov == back:
                    continue
                dv = ov.co - cur.co
                if dv.length > 1e-8:
                    dot = float(dv.normalized().dot(cur_dir))
                    if dot > best_dot:
                        best_dot = dot
                        best_v = ov
            if best_v is not None and best_dot > 0.15:
                return best_v.co.copy()
        # Extrapolate mirror point when outer ring is a boundary or pole.
        return cur.co * 2.0 - back.co

    p0 = _step_outer(v_prev, vert)
    p3 = _step_outer(v_next, vert)
    return (p0, v_prev.co.copy(), v_next.co.copy(), p3)


def _open_bmesh(mesh_obj):
    mesh = mesh_obj.data
    in_edit = getattr(mesh_obj, "mode", "OBJECT") == "EDIT"
    if in_edit:
        bm = bmesh.from_edit_mesh(mesh)
    else:
        bm = bmesh.new()
        bm.from_mesh(mesh)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.edges.index_update()
    return bm, in_edit


def _commit_bmesh(mesh_obj, bm, in_edit, *, loop_triangles=True, destructive=False):
    mesh = mesh_obj.data
    if in_edit:
        bmesh.update_edit_mesh(mesh, loop_triangles=loop_triangles, destructive=destructive)
    else:
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()


def _release_bmesh(bm, in_edit):
    if not in_edit:
        bm.free()


def apply_set_flow(mesh_obj, *, edge_indices=None, strength=1.0, iterations=2, preserve_boundaries=True, respect_symmetry=False):
    """Fit selected or explicitly indexed edge loops onto local centripetal Catmull-Rom surface curvature."""
    import numpy as np

    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("Set Flow requires a MESH object")
    bm, in_edit = _open_bmesh(mesh_obj)
    if len(bm.edges) == 0:
        _release_bmesh(bm, in_edit)
        raise ValueError("Target mesh has no edges")

    if edge_indices:
        loop_edges = {bm.edges[i] for i in edge_indices if 0 <= int(i) < len(bm.edges)}
    else:
        loop_edges = {e for e in bm.edges if e.select}
    if not loop_edges:
        _release_bmesh(bm, in_edit)
        raise ValueError("Select at least one edge loop or provide edge_indices for Set Flow")

    loop_verts = sorted({v for e in loop_edges for v in e.verts}, key=lambda v: v.index)
    s = max(0.0, min(1.5, float(strength)))
    iters = max(1, min(8, int(iterations)))
    total_moved = 0
    max_disp = 0.0

    for _ in range(iters):
        targets = {}
        for v in loop_verts:
            if preserve_boundaries and v.is_boundary:
                continue
            chain = _cross_ring_chain(v, loop_edges)
            if chain is None:
                continue
            p0, p1, p2, p3 = chain
            flow_pt = compute_catmull_rom_flow_point(tuple(p0), tuple(p1), tuple(p2), tuple(p3), alpha=0.5)
            cur = np.array((v.co.x, v.co.y, v.co.z), dtype=np.float64)
            new_pt = cur + (flow_pt - cur) * s
            targets[v] = Vector((float(new_pt[0]), float(new_pt[1]), float(new_pt[2])))
        for v, co in targets.items():
            disp = (co - v.co).length
            if disp > 1e-7:
                total_moved += 1
                max_disp = max(max_disp, float(disp))
                v.co = co

    if respect_symmetry and targets:
        # Snap mirrored counterpart vertices on the opposite side of X=0 for clean bilateral loops.
        all_co = np.array([(v.co.x, v.co.y, v.co.z) for v in bm.verts], dtype=np.float64)
        for v in targets:
            if abs(v.co.x) < 1e-4:
                v.co.x = 0.0
                continue
            mir = np.array([-v.co.x, v.co.y, v.co.z], dtype=np.float64)
            d2 = np.sum((all_co - mir[None, :]) ** 2, axis=1)
            j = int(np.argmin(d2))
            if float(d2[j]) < 1e-4 and bm.verts[j] != v:
                bm.verts[j].co = Vector((-v.co.x, v.co.y, v.co.z))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    _commit_bmesh(mesh_obj, bm, in_edit, loop_triangles=True, destructive=False)
    return {
        "object": mesh_obj.name,
        "loop_edges": len(loop_edges),
        "loop_verts": len(loop_verts),
        "verts_adjusted": total_moved,
        "max_disp_mm": round(max_disp * 1000.0, 4),
        "iterations": iters,
    }


def flow_connect_edges(mesh_obj, *, edge_indices=None, cuts=1, strength=1.0, iterations=2, preserve_boundaries=True, respect_symmetry=False):
    """Subdivide the selected edge ring and project inserted loop(s) onto Catmull-Rom surface flow."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("Flow Connect requires a MESH object")
    bm, in_edit = _open_bmesh(mesh_obj)
    if len(bm.edges) == 0:
        _release_bmesh(bm, in_edit)
        raise ValueError("Target mesh has no edges")
    if edge_indices:
        seeds = [bm.edges[i] for i in edge_indices if 0 <= int(i) < len(bm.edges)]
    else:
        seeds = [e for e in bm.edges if e.select]
    if not seeds:
        _release_bmesh(bm, in_edit)
        raise ValueError("Select at least one edge or provide edge_indices for Flow Connect")

    ring = set(seeds)
    if len(ring) == 1:
        queue = list(seeds)
        while queue:
            e = queue.pop()
            ev = set(e.verts)
            for f in e.link_faces:
                if len(f.verts) != 4:
                    continue
                for oe in f.edges:
                    if oe not in ring and not (set(oe.verts) & ev):
                        ring.add(oe)
                        queue.append(oe)

    n_cuts = max(1, min(8, int(cuts)))
    res = bmesh.ops.subdivide_edges(bm, edges=list(ring), cuts=n_cuts, use_grid_fill=True)
    inner_edges = {g for g in res["geom_inner"] if isinstance(g, bmesh.types.BMEdge)}
    bm.edges.index_update()
    inserted_indices = [e.index for e in bm.edges if e in inner_edges]
    if in_edit and inner_edges:
        for e in bm.edges:
            e.select = e in inner_edges
    _commit_bmesh(mesh_obj, bm, in_edit, loop_triangles=True, destructive=True)
    if not inserted_indices:
        return {"object": mesh_obj.name, "cuts": n_cuts, "ring_edges": len(ring), "inserted_edges": 0, "verts_adjusted": 0, "max_disp_mm": 0.0}
    flow = apply_set_flow(
        mesh_obj,
        edge_indices=inserted_indices,
        strength=strength,
        iterations=iterations,
        preserve_boundaries=preserve_boundaries,
        respect_symmetry=respect_symmetry,
    )
    return {
        "object": mesh_obj.name,
        "cuts": n_cuts,
        "ring_edges": len(ring),
        "inserted_edges": len(inserted_indices),
        "verts_adjusted": flow["verts_adjusted"],
        "max_disp_mm": flow["max_disp_mm"],
    }


def apply_smart_extrude(mesh_obj, *, face_indices=None, distance=0.05, direction=None, merge_threshold_mm=1.0, dissolve_coplanar=True):
    """Push-pull extrude with automatic wall welding, internal-face removal, and manifold cleanup."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("Smart Extrude requires a MESH object")
    if abs(float(distance)) < 1e-6:
        raise ValueError("Smart Extrude requires a nonzero distance")
    bm, in_edit = _open_bmesh(mesh_obj)
    if len(bm.faces) == 0:
        _release_bmesh(bm, in_edit)
        raise ValueError("Target mesh has no faces")

    if face_indices:
        sel_faces = [bm.faces[i] for i in face_indices if 0 <= int(i) < len(bm.faces)]
    else:
        sel_faces = [f for f in bm.faces if f.select]
    if not sel_faces:
        _release_bmesh(bm, in_edit)
        raise ValueError("Select at least one face or provide face_indices for Smart Extrude")

    # Compute extrusion translation vector (explicit direction or area-weighted average face normal).
    if direction is not None:
        dvec = Vector((float(direction[0]), float(direction[1]), float(direction[2])))
        if dvec.length < 1e-7:
            _release_bmesh(bm, in_edit)
            raise ValueError("Smart Extrude direction must be nonzero")
        axis = dvec.normalized()
    else:
        acc = Vector((0.0, 0.0, 0.0))
        for f in sel_faces:
            acc += f.normal * max(1e-6, f.calc_area())
        axis = acc.normalized() if acc.length > 1e-7 else Vector((0.0, 0.0, 1.0))

    delta = axis * float(distance)
    merge_dist = max(0.00005, float(merge_threshold_mm) * 0.001)

    # Record original face count & perform clean BMesh face-region extrusion (removing the old interior cap).
    pre_faces = len(bm.faces)
    res = bmesh.ops.extrude_face_region(bm, geom=sel_faces)
    ext_geom = res["geom"]
    ext_verts = [g for g in ext_geom if isinstance(g, bmesh.types.BMVert)]
    ext_faces = [g for g in ext_geom if isinstance(g, bmesh.types.BMFace)]
    bmesh.ops.delete(bm, geom=sel_faces, context="FACES_ONLY")

    bmesh.ops.translate(bm, vec=delta, verts=ext_verts)
    # Remove coinciding opposite cap faces before remove_doubles so flush pass-through punches a clean hole.
    ext_vset = set(ext_verts)
    cap_faces = [f for f in bm.faces if f.is_valid and all(v in ext_vset for v in f.verts)]
    cap_set = set(cap_faces)
    flush_cancel = []
    for cf in cap_faces:
        cmid = cf.calc_center_median()
        for of in bm.faces:
            if not of.is_valid or of in cap_set or len(of.verts) != len(cf.verts):
                continue
            if (of.calc_center_median() - cmid).length > merge_dist * 1.5:
                continue
            if all(min((cv.co - ov.co).length for ov in of.verts) <= merge_dist for cv in cf.verts) and all(
                min((ov.co - cv.co).length for cv in cf.verts) <= merge_dist for ov in of.verts
            ):
                flush_cancel.extend((cf, of))
                break
    if flush_cancel:
        bmesh.ops.delete(bm, geom=list(set(flush_cancel)), context="FACES_ONLY")
    # Weld vertices that met existing walls or opposite surfaces (clean push-through / flush merge).
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=merge_dist)
    bmesh.ops.dissolve_degenerate(bm, dist=max(1e-6, merge_dist * 0.2), edges=list(bm.edges))
    # Remove interior lamina / duplicate-vertex-set faces left behind by flush push-through.
    bm.verts.index_update()
    seen_sets, dup_faces = {}, []
    for f in list(bm.faces):
        if not f.is_valid:
            continue
        key = frozenset(v.index for v in f.verts)
        if len(key) < 3 or f.calc_area() <= 1e-10:
            dup_faces.append(f)
        elif key in seen_sets:
            dup_faces.extend((f, seen_sets[key]))
        else:
            seen_sets[key] = f
    if dup_faces:
        bmesh.ops.delete(bm, geom=list({f for f in dup_faces if f.is_valid}), context="FACES_ONLY")

    # Optionally dissolve coplanar seam edges between extruded side walls and flush neighbors.
    dissolved_edges = 0
    if dissolve_coplanar:
        coplanar_edges = []
        for e in bm.edges:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.normal.dot(f1.normal) > 0.9995 and len(f0.verts) == 4 and len(f1.verts) == 4:
                # Only dissolve edges adjacent to extruded faces so unrelated quads stay intact.
                if (f0 in ext_faces or f1 in ext_faces) and all(len(v.link_edges) >= 3 for v in e.verts):
                    coplanar_edges.append(e)
        if coplanar_edges:
            dissolved_edges = len(coplanar_edges)
            bmesh.ops.dissolve_edges(bm, edges=coplanar_edges, use_verts=True, use_face_split=False)

    # Remove any isolated loose vertices or wire edges left after pass-through face removal.
    loose_edges = [e for e in bm.edges if e.is_valid and not e.link_faces]
    if loose_edges:
        bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
    loose_verts = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    non_manifold = sum(1 for e in bm.edges if e.is_valid and not e.is_manifold and not e.is_boundary)
    post_faces = len(bm.faces)
    post_verts = len(bm.verts)
    _commit_bmesh(mesh_obj, bm, in_edit, loop_triangles=True, destructive=True)
    return {
        "object": mesh_obj.name,
        "pre_faces": pre_faces,
        "post_faces": post_faces,
        "post_verts": post_verts,
        "distance_m": round(float(distance), 5),
        "dissolved_coplanar_edges": dissolved_edges,
        "non_manifold_edges": non_manifold,
    }


def _resolve_active_mesh(context, object_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(object_name) if object_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(rpt_("Select a mesh object first"))
    scope.take([obj])
    return scope, scene, layer, obj


if bpy is not None:
    class ANGELO_OT_mesh_set_flow(bpy.types.Operator):
        bl_idname = "angelo.mesh_set_flow"
        bl_label = "Set Loop Flow"
        bl_description = "Fit selected edge loops smoothly onto surrounding cubic surface curvature"
        bl_options = {"REGISTER", "UNDO"}

        object_name: bpy.props.StringProperty(name="Object", default="")
        strength: bpy.props.FloatProperty(name="Strength", default=1.0, min=0.0, max=1.5)
        iterations: bpy.props.IntProperty(name="Iterations", default=2, min=1, max=8)
        preserve_boundaries: bpy.props.BoolProperty(name="Preserve Boundaries", default=True)
        respect_symmetry: bpy.props.BoolProperty(name="Mirror X Symmetry", default=False)

        def execute(self, context):
            try:
                from .cloth_refit_ops import check_writable_targets

                _scope, _scene, layer, obj = _resolve_active_mesh(context, self.object_name)
                check_writable_targets([obj])
                rec = apply_set_flow(
                    obj, strength=self.strength, iterations=self.iterations,
                    preserve_boundaries=self.preserve_boundaries, respect_symmetry=self.respect_symmetry,
                )
                if layer is not None:
                    layer.update()
            except (ValueError, card_scene.Refused) as err:
                self.report({"ERROR"}, str(err))
                return {"CANCELLED"}
            _LAST_POLY_RECEIPT.clear()
            _LAST_POLY_RECEIPT.update(rec)
            self.report({"INFO"}, rpt_("Set Flow adjusted {n} vertices (max {mm} mm)", n=rec["verts_adjusted"], mm=rec["max_disp_mm"]))
            return {"FINISHED"}


    class ANGELO_OT_mesh_smart_extrude(bpy.types.Operator):
        bl_idname = "angelo.mesh_smart_extrude"
        bl_label = "Smart Extrude"
        bl_description = "Push-pull extrude selected faces with automatic wall welding and internal face cleanup"
        bl_options = {"REGISTER", "UNDO"}

        object_name: bpy.props.StringProperty(name="Object", default="")
        distance: bpy.props.FloatProperty(name="Distance (m)", default=0.05, min=-10.0, max=10.0)
        merge_threshold_mm: bpy.props.FloatProperty(name="Weld Tolerance (mm)", default=1.0, min=0.05, max=50.0)
        dissolve_coplanar: bpy.props.BoolProperty(name="Merge Coplanar Walls", default=True)

        def execute(self, context):
            try:
                from .cloth_refit_ops import check_writable_targets

                _scope, _scene, layer, obj = _resolve_active_mesh(context, self.object_name)
                check_writable_targets([obj])
                rec = apply_smart_extrude(
                    obj, distance=self.distance, merge_threshold_mm=self.merge_threshold_mm,
                    dissolve_coplanar=self.dissolve_coplanar,
                )
                if layer is not None:
                    layer.update()
            except (ValueError, card_scene.Refused) as err:
                self.report({"ERROR"}, str(err))
                return {"CANCELLED"}
            _LAST_POLY_RECEIPT.clear()
            _LAST_POLY_RECEIPT.update(rec)
            self.report({"INFO"}, rpt_("Smart Extrude completed ({faces} faces, {nm} non-manifold)", faces=rec["post_faces"], nm=rec["non_manifold_edges"]))
            return {"FINISHED"}

    class ANGELO_OT_mesh_flow_connect(bpy.types.Operator):
        bl_idname = "angelo.mesh_flow_connect"
        bl_label = "Flow Connect"
        bl_description = "Subdivide the selected edge ring and fit inserted loops onto cubic surface curvature"
        bl_options = {"REGISTER", "UNDO"}

        object_name: bpy.props.StringProperty(name="Object", default="")
        cuts: bpy.props.IntProperty(name="Cuts", default=1, min=1, max=8)
        strength: bpy.props.FloatProperty(name="Strength", default=1.0, min=0.0, max=1.5)
        iterations: bpy.props.IntProperty(name="Iterations", default=2, min=1, max=8)
        preserve_boundaries: bpy.props.BoolProperty(name="Preserve Boundaries", default=True)
        respect_symmetry: bpy.props.BoolProperty(name="Mirror X Symmetry", default=False)

        def execute(self, context):
            try:
                from .cloth_refit_ops import check_writable_targets
                _scope, _scene, layer, obj = _resolve_active_mesh(context, self.object_name)
                check_writable_targets([obj])
                rec = flow_connect_edges(
                    obj, cuts=self.cuts, strength=self.strength, iterations=self.iterations,
                    preserve_boundaries=self.preserve_boundaries, respect_symmetry=self.respect_symmetry,
                )
                if layer is not None:
                    layer.update()
            except (ValueError, card_scene.Refused) as err:
                self.report({"ERROR"}, str(err))
                return {"CANCELLED"}
            _LAST_POLY_RECEIPT.clear()
            _LAST_POLY_RECEIPT.update(rec)
            self.report({"INFO"}, rpt_("Flow Connect inserted {e} edges ({n} vertices fitted)", e=rec["inserted_edges"], n=rec["verts_adjusted"]))
            return {"FINISHED"}

    CLASSES = (ANGELO_OT_mesh_set_flow, ANGELO_OT_mesh_flow_connect, ANGELO_OT_mesh_smart_extrude)
else:
    CLASSES = ()


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
