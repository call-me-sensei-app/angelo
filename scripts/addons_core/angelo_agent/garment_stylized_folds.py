# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stylized planar cloth-fold engine: polygon fold cutting, physics-drape planar finish, and normal baking.

Supports ``SKETCH_CUT`` (BMesh bisection, peak/valley shaping, clearance clamp, bevel + cleanup, WeightedNormal/Subsurf
or baked split normals), ``PHYSICS_PLANAR_FINISH`` (dihedral crest/valley detection + bevel + planar finish), and
``STACK_ONLY`` (WeightedNormal -> Subsurf or baked split normals on an already-modeled fold mesh).
"""

import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .garment_clean_polish import write_garment_bake_attributes
from .garment_studio_spec import (
    FOLD_EDGE_ATTR, FOLD_STROKE_ROLES, STYLIZED_FOLD_MODES, SUBSURF_MOD_NAME, WEIGHTED_NORMAL_MOD_NAME,
)

_LOCKED_BOUNDARY_GROUPS = ("angelo_hem", "angelo_cuff", "angelo_collar")


def _locked_vert_indices(obj):
    indices = set()
    for gname in _LOCKED_BOUNDARY_GROUPS:
        vg = obj.vertex_groups.get(gname)
        if vg is None:
            continue
        gi = vg.index
        indices.update(v.index for v in obj.data.vertices if any(gr.group == gi and gr.weight > 0.25 for gr in v.groups))
    return indices


def _build_body_world_bvh(body_obj):
    if body_obj is None or body_obj.type != "MESH" or body_obj.data is None or not body_obj.data.polygons:
        return None
    bm_b = bmesh.new()
    bm_b.from_mesh(body_obj.data)
    from . import mesh_transform
    mesh_transform.bake(bm_b, body_obj.matrix_world)
    bmesh.ops.triangulate(bm_b, faces=bm_b.faces)
    bm_b.normal_update()
    bvh = BVHTree.FromBMesh(bm_b)
    bm_b.free()
    return bvh


def _clamp_bmesh_to_body(bm, obj_matrix_world, body_bvh, min_clearance_m):
    """Push any vertex closer than ``min_clearance_m`` (or inside) the body surface strictly outward."""
    if body_bvh is None or min_clearance_m <= 0.0:
        return 0
    inv_mat = obj_matrix_world.inverted()
    total_clamped = 0
    # Up to 4 passes clear concave shoulder/armpit wedges cleanly where one face normal dips into a neighbor.
    for _pass in range(4):
        moved = 0
        for v in bm.verts:
            pw = obj_matrix_world @ v.co
            loc, nrm, _idx, _dist = body_bvh.find_nearest(pw)
            if loc is None or nrm is None or nrm.length < 1e-6:
                continue
            n_u = nrm.normalized()
            if (pw - loc).dot(n_u) < min_clearance_m:
                v.co = inv_mat @ (loc + n_u * (min_clearance_m + 0.0004))
                moved += 1
        total_clamped += moved
        if moved == 0:
            break
    return total_clamped


def _expand_mirrored_strokes(strokes, pivot_x, mirror_x):
    expanded = []
    for raw in strokes:
        role = str(raw.get("role", "PEAK")).upper()
        if role not in FOLD_STROKE_ROLES:
            raise ValueError("Unsupported fold stroke role %r" % role)
        pts = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in raw.get("points", ())]
        if len(pts) < 2:
            continue
        expanded.append((role, pts))
        if mirror_x:
            expanded.append((role, [Vector((2.0 * pivot_x - p.x, p.y, p.z)) for p in pts]))
    return expanded


def _estimate_segment_surface_normal(bvh, bm, p0, p1):
    mid = (p0 + p1) * 0.5
    acc = Vector((0.0, 0.0, 0.0))
    for sample in (p0, mid, p1):
        loc, nrm, _idx, _dist = bvh.find_nearest(sample)
        if loc is not None and nrm is not None and nrm.length > 1e-6:
            acc += nrm.normalized()
    if acc.length > 1e-6:
        return acc.normalized()
    cent = sum((v.co for v in bm.verts), Vector((0.0, 0.0, 0.0))) / max(1, len(bm.verts))
    rad = mid - cent
    return rad.normalized() if rad.length > 1e-6 else Vector((0.0, -1.0, 0.0))


def _seg_dist_t(pt, p0, seg_dir, seg_len):
    proj = (pt - p0).dot(seg_dir)
    closest = p0 + seg_dir * max(0.0, min(seg_len, proj))
    return (pt - closest).length, proj / max(seg_len, 1e-8)


def _cut_fold_strokes_bmesh(bm, obj_matrix_world, strokes, fold_layer):
    """Cut PEAK/VALLEY polylines across front-facing mesh corridors via scoped ``bisect_plane``."""
    inv_mat = obj_matrix_world.inverted()
    cut_edges = 0
    for role, w_pts in strokes:
        role_val = 1 if role == "PEAK" else -1
        l_pts = [inv_mat @ p for p in w_pts]
        for idx in range(len(l_pts) - 1):
            p0, p1 = l_pts[idx], l_pts[idx + 1]
            seg = p1 - p0
            seg_len = seg.length
            if seg_len < 1e-4:
                continue
            seg_dir = seg / seg_len
            bm.normal_update()
            bvh = BVHTree.FromBMesh(bm)
            surf_n = _estimate_segment_surface_normal(bvh, bm, p0, p1)
            plane_no = seg_dir.cross(surf_n)
            if plane_no.length < 1e-6:
                continue
            plane_no.normalize()

            edge_lens = [e.calc_length() for e in bm.edges if e.calc_length() > 1e-6]
            med_e = sorted(edge_lens)[len(edge_lens) // 2] if edge_lens else 0.05
            corridor_r = max(med_e * 1.45, seg_len * 0.25, 0.025)

            corridor_faces = []
            for f in bm.faces:
                if f.normal.dot(surf_n) < 0.12:
                    continue
                d_fc, t_fc = _seg_dist_t(f.calc_center_median(), p0, seg_dir, seg_len)
                if (d_fc <= corridor_r and -0.25 <= t_fc <= 1.25) or any(
                    _seg_dist_t(v.co, p0, seg_dir, seg_len)[0] <= corridor_r * 0.75
                    and -0.15 <= _seg_dist_t(v.co, p0, seg_dir, seg_len)[1] <= 1.15
                    for v in f.verts
                ):
                    corridor_faces.append(f)
            if not corridor_faces:
                continue

            geom = list(corridor_faces)
            seen_e, seen_v = set(), set()
            for f in corridor_faces:
                for e in f.edges:
                    if e not in seen_e:
                        seen_e.add(e)
                        geom.append(e)
                for v in f.verts:
                    if v not in seen_v:
                        seen_v.add(v)
                        geom.append(v)

            res = bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-5, plane_co=p0, plane_no=plane_no,
                                         use_snap_center=False, clear_outer=False, clear_inner=False)
            for el in res.get("geom_cut", ()):
                if isinstance(el, bmesh.types.BMEdge) and el.is_valid and not el.is_boundary:
                    mid = (el.verts[0].co + el.verts[1].co) * 0.5
                    if -0.12 <= _seg_dist_t(mid, p0, seg_dir, seg_len)[1] <= 1.12:
                        el[fold_layer] = role_val
                        cut_edges += 1

            for e in bm.edges:
                if not e.is_valid or e.is_boundary or e[fold_layer] != 0:
                    continue
                v0, v1 = e.verts[0].co, e.verts[1].co
                if abs((v0 - p0).dot(plane_no)) <= med_e * 0.08 and abs((v1 - p0).dot(plane_no)) <= med_e * 0.08:
                    d_m, t_m = _seg_dist_t((v0 + v1) * 0.5, p0, seg_dir, seg_len)
                    if d_m <= corridor_r * 0.5 and -0.05 <= t_m <= 1.05:
                        if any(f.normal.dot(surf_n) >= 0.12 for f in e.link_faces):
                            e[fold_layer] = role_val
                            cut_edges += 1
    return cut_edges


def _shape_peaks_and_valleys(bm, fold_layer, peak_m, valley_m):
    """Push PEAK vertices outward and VALLEY vertices inward with soft 1-ring wedge support."""
    bm.normal_update()
    peak_v, valley_v = set(), set()
    for e in bm.edges:
        if e.is_valid:
            if e[fold_layer] > 0:
                peak_v.update(e.verts)
            elif e[fold_layer] < 0:
                valley_v.update(e.verts)
    if not peak_v and not valley_v:
        return 0, 0

    normals = {v: (v.normal.normalized() if v.normal.length > 1e-6 else Vector((0.0, -1.0, 0.0))) for v in bm.verts}
    offsets = {}
    for v in bm.verts:
        in_p, in_v = (v in peak_v), (v in valley_v)
        if in_p and in_v:
            offsets[v] = (peak_m - valley_m) * 0.35
        elif in_p:
            offsets[v] = peak_m
        elif in_v:
            offsets[v] = -valley_m

    ring_acc = {}
    for v, off in offsets.items():
        for e in v.link_edges:
            nb = e.other_vert(v)
            if nb not in offsets:
                ring_acc.setdefault(nb, []).append(off * 0.28)
    for nb, vals in ring_acc.items():
        offsets[nb] = sum(vals) / len(vals)

    for v, off in offsets.items():
        v.co += normals[v] * (off * 0.45 if v.is_boundary else off)
    bm.normal_update()
    return len(peak_v), len(valley_v)


def _detect_physics_fold_edges(bm, fold_layer, crease_angle_deg, locked_indices):
    """Detect real physics-draped crest and valley fold chains from interior dihedral curvature."""
    bm.normal_update()
    bm.verts.index_update()
    thresh_rad = math.radians(max(2.0, float(crease_angle_deg)))
    scored = []
    for e in bm.edges:
        if not e.is_valid or e.is_boundary or len(e.link_faces) != 2:
            continue
        if e.verts[0].index in locked_indices and e.verts[1].index in locked_indices:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.normal.length < 1e-6 or f1.normal.length < 1e-6:
            continue
        angle = f0.normal.angle(f1.normal)
        if angle < math.radians(4.0):
            continue
        role_val = -1 if (f1.calc_center_median() - f0.calc_center_median()).dot(f0.normal) > 0.0 else 1
        scored.append((angle, role_val, e))

    selected = [row for row in scored if row[0] >= thresh_rad]
    if len(selected) < 4 and scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        selected = scored[:max(4, min(len(scored), int(math.ceil(len(scored) * 0.12))))]

    peaks = valleys = 0
    for _ang, role_val, e in selected:
        e[fold_layer] = role_val
        if role_val > 0:
            peaks += 1
        else:
            valleys += 1
    return peaks, valleys


def _bevel_and_clean_folds(bm, fold_layer, bevel_width_mm, bevel_segments):
    """Apply clamped BMesh bevel to fold edges and resolve pinched corner overlap artifacts."""
    fold_edges = [
        e for e in bm.edges
        if e.is_valid and e[fold_layer] != 0 and not e.is_boundary and len(e.link_faces) == 2
        and not e.verts[0].is_boundary and not e.verts[1].is_boundary
    ]
    if not fold_edges:
        fold_edges = [
            e for e in bm.edges
            if e.is_valid and e[fold_layer] != 0 and not e.is_boundary and len(e.link_faces) == 2
        ]
    bevel_m = max(0.0, float(bevel_width_mm) * 0.001)
    if not fold_edges or bevel_m <= 1e-6:
        return 0, 0

    lens = [e.calc_length() for e in fold_edges if e.calc_length() > 1e-6]
    med_len = sorted(lens)[len(lens) // 2] if lens else bevel_m * 4.0
    eff_bevel = min(bevel_m, max(0.0004, med_len * 0.32))
    res = bmesh.ops.bevel(bm, geom=fold_edges, offset=eff_bevel, offset_type="OFFSET", segments=max(1, min(4, int(bevel_segments))),
                          profile=0.5, affect="EDGES", clamp_overlap=True, miter_outer="SHARP", miter_inner="SHARP")
    beveled_faces = len(res.get("faces", ()))

    before_v = len(bm.verts)
    micro_dist = min(1e-4, max(1e-5, eff_bevel * 0.03))
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=micro_dist)
    bmesh.ops.dissolve_degenerate(bm, dist=micro_dist, edges=bm.edges[:])
    tiny_faces = [f for f in bm.faces if f.is_valid and f.calc_area() < 1e-10]
    if tiny_faces:
        bmesh.ops.delete(bm, geom=tiny_faces, context="FACES")
    loose_v = [v for v in bm.verts if v.is_valid and not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")
    return beveled_faces, max(0, before_v - len(bm.verts)) + len(tiny_faces)


def _recalc_outward_normals(bm):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if bm.verts and bm.faces:
        cx, cy = sum(v.co.x for v in bm.verts) / len(bm.verts), sum(v.co.y for v in bm.verts) / len(bm.verts)
        if sum(1 if ((f.calc_center_median().x - cx) * f.normal.x + (f.calc_center_median().y - cy) * f.normal.y) >= 0.0 else -1
               for f in bm.faces if f.is_valid) < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)


def _remove_fold_modifiers(obj):
    for mod_name in (WEIGHTED_NORMAL_MOD_NAME, SUBSURF_MOD_NAME):
        mod = obj.modifiers.get(mod_name)
        if mod is not None:
            obj.modifiers.remove(mod)


def _install_fold_modifier_stack(obj, *, weighted_normal_weight=50, weighted_normal_thresh=0.01, keep_sharp=True, viewport_levels=1, render_levels=2):
    """Install ordered ``WeightedNormal (Face Area & Angle)`` -> ``Subdivision Surface`` stack."""
    _remove_fold_modifiers(obj)
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    wn = obj.modifiers.new(WEIGHTED_NORMAL_MOD_NAME, "WEIGHTED_NORMAL")
    wn.mode = "FACE_AREA_WITH_ANGLE"
    wn.weight = max(1, min(100, int(weighted_normal_weight)))
    wn.thresh = max(0.001, min(0.2, float(weighted_normal_thresh)))
    wn.keep_sharp = bool(keep_sharp)
    wn.use_face_influence = False

    sub = None
    vp_l, rn_l = max(0, min(3, int(viewport_levels))), max(0, min(4, int(render_levels)))
    if vp_l > 0 or rn_l > 0:
        sub = obj.modifiers.new(SUBSURF_MOD_NAME, "SUBSURF")
        sub.subdivision_type = "CATMULL_CLARK"
        sub.levels = vp_l
        sub.render_levels = max(vp_l, rn_l)
        sub.show_only_control_edges = True
    # Keep inverted-hull outline Solidify last so it offsets the subdivided smooth garment cleanly.
    out_idx = next((i for i, m in enumerate(obj.modifiers) if m.name == "Angelo_Garment_Outline"), None)
    if out_idx is not None and out_idx < len(obj.modifiers) - 1:
        obj.modifiers.move(out_idx, len(obj.modifiers) - 1)
    return wn, sub


def _bake_evaluated_planar_normals(obj, scene, view_layer=None, *, apply_subdiv=False, body_bvh=None, min_clr_m=0.0):
    """Bake Blender's evaluated ``WeightedNormal`` (and optional Catmull-Clark quads) directly onto ``obj.data``."""
    vl = view_layer or (scene.view_layers[0] if scene is not None and scene.view_layers else None)
    sub = obj.modifiers.get(SUBSURF_MOD_NAME)
    if sub is not None and not apply_subdiv:
        sub.show_viewport = False
    if vl is not None:
        vl.update()
        depsgraph = vl.depsgraph
    else:
        depsgraph = bpy.context.evaluated_depsgraph_get()

    eval_obj = obj.evaluated_get(depsgraph)
    eval_mesh = eval_obj.to_mesh()
    baked_loops = 0
    try:
        if apply_subdiv:
            bm = bmesh.new()
            bm.from_mesh(eval_mesh)
            if body_bvh is not None and min_clr_m > 0.0:
                _clamp_bmesh_to_body(bm, obj.matrix_world, body_bvh, min_clr_m)
                _recalc_outward_normals(bm)
            bm.to_mesh(obj.data)
            bm.free()
            obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
            obj.data.update()
            eval_obj.to_mesh_clear()
            if sub is not None:
                obj.modifiers.remove(sub)
            if vl is not None:
                vl.update()
                depsgraph = vl.depsgraph
            else:
                depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
        corner_normals = [tuple(float(c) for c in cn.vector) for cn in eval_mesh.corner_normals]
        if len(corner_normals) == len(obj.data.loops) and corner_normals:
            obj.data.normals_split_custom_set(corner_normals)
            obj.data.update()
            baked_loops = len(corner_normals)
    finally:
        eval_obj.to_mesh_clear()
        _remove_fold_modifiers(obj)
    return baked_loops


def apply_stylized_folds(
    garment_obj, *, mode="PHYSICS_PLANAR_FINISH", body_obj=None, strokes=(), mirror_x=False,
    peak_offset_mm=10.0, valley_offset_mm=8.0, bevel_width_mm=4.5, bevel_segments=1,
    crease_angle_deg=14.0, min_clearance_mm=1.8, weighted_normal_weight=50,
    weighted_normal_thresh=0.01, keep_sharp=True, viewport_levels=1, render_levels=2,
    bake_game_normals=False, apply_subdiv_for_game=False, scene=None, view_layer=None,
):
    """Run the full stylized cloth-fold pipeline on ``garment_obj`` and return quantitative metrics."""
    if garment_obj is None or garment_obj.type != "MESH" or garment_obj.data is None:
        raise ValueError("Stylized folds requires a MESH target")
    mode_u = str(mode or "PHYSICS_PLANAR_FINISH").strip().upper()
    if mode_u not in STYLIZED_FOLD_MODES:
        raise ValueError("Unsupported stylized fold mode %r" % mode)
    if not garment_obj.data.polygons:
        raise ValueError("Target mesh %r has no faces" % garment_obj.name)

    pivot_x = float(body_obj.location.x) if body_obj is not None else float(garment_obj.location.x)
    expanded = _expand_mirrored_strokes(strokes, pivot_x, bool(mirror_x)) if mode_u == "SKETCH_CUT" else []
    if mode_u == "SKETCH_CUT" and not expanded:
        raise ValueError("SKETCH_CUT mode requires at least 1 fold stroke with >= 2 points")

    body_bvh = _build_body_world_bvh(body_obj)
    min_clr_m = max(0.0005, float(min_clearance_mm) * 0.001)
    cut_edges = peak_count = valley_count = beveled_faces = cleaned_artifacts = body_clamped = 0

    if mode_u in ("SKETCH_CUT", "PHYSICS_PLANAR_FINISH", "BEVEL_SELECTED"):
        bm = bmesh.new()
        bm.from_mesh(garment_obj.data)
        fold_layer = bm.edges.layers.int.get(FOLD_EDGE_ATTR) or bm.edges.layers.int.new(FOLD_EDGE_ATTR)
        for e in bm.edges:
            e[fold_layer] = 0
        if mode_u == "SKETCH_CUT":
            cut_edges = _cut_fold_strokes_bmesh(bm, garment_obj.matrix_world, expanded, fold_layer)
            peak_count, valley_count = _shape_peaks_and_valleys(bm, fold_layer, float(peak_offset_mm) * 0.001, float(valley_offset_mm) * 0.001)
            body_clamped += _clamp_bmesh_to_body(bm, garment_obj.matrix_world, body_bvh, min_clr_m)
        elif mode_u == "BEVEL_SELECTED":
            sel = [e for e in bm.edges if e.select and not e.is_boundary and len(e.link_faces) == 2]
            if not sel:
                bm.free()
                raise ValueError("BEVEL_SELECTED mode requires at least 1 selected interior fold edge")
            for e in sel:
                e[fold_layer] = 1
            peak_count = len(sel)
        else:
            peak_count, valley_count = _detect_physics_fold_edges(bm, fold_layer, float(crease_angle_deg), _locked_vert_indices(garment_obj))
        beveled_faces, cleaned_artifacts = _bevel_and_clean_folds(bm, fold_layer, float(bevel_width_mm), int(bevel_segments))
        body_clamped += _clamp_bmesh_to_body(bm, garment_obj.matrix_world, body_bvh, min_clr_m)
        _recalc_outward_normals(bm)
        bm.to_mesh(garment_obj.data)
        bm.free()
        garment_obj.data.update()

    try:
        garment_obj.data.normals_split_custom_set_from_vertices([])
    except (RuntimeError, TypeError, ValueError):
        pass

    wn, _sub = _install_fold_modifier_stack(
        garment_obj, weighted_normal_weight=weighted_normal_weight,
        weighted_normal_thresh=weighted_normal_thresh, keep_sharp=keep_sharp,
        viewport_levels=viewport_levels, render_levels=render_levels,
    )
    baked_loops = 0
    if bake_game_normals:
        baked_loops = _bake_evaluated_planar_normals(
            garment_obj, scene or getattr(bpy.context, "scene", None),
            view_layer=view_layer, apply_subdiv=bool(apply_subdiv_for_game),
            body_bvh=body_bvh, min_clr_m=min_clr_m,
        )

    write_garment_bake_attributes(garment_obj)
    bm_chk = bmesh.new()
    bm_chk.from_mesh(garment_obj.data)
    non_manifold = sum(1 for e in bm_chk.edges if not e.is_manifold and not e.is_boundary)
    degenerate = sum(1 for f in bm_chk.faces if f.calc_area() < 1e-10)
    quads = sum(1 for f in bm_chk.faces if len(f.verts) == 4)
    tris = sum(max(1, len(f.verts) - 2) for f in bm_chk.faces)
    max_pen_mm = 0.0
    if body_bvh is not None:
        mw = garment_obj.matrix_world
        for v in bm_chk.verts:
            pw = mw @ v.co
            loc, nrm, _i, _d = body_bvh.find_nearest(pw)
            if loc is not None and nrm is not None and nrm.length > 1e-6:
                signed = (pw - loc).dot(nrm.normalized())
                if signed < 0.0:
                    max_pen_mm = max(max_pen_mm, -signed * 1000.0)
    bm_chk.free()

    mod_order = [m.name for m in garment_obj.modifiers if m.name in (WEIGHTED_NORMAL_MOD_NAME, SUBSURF_MOD_NAME)]
    return {
        "mode": mode_u, "cut_edges": int(cut_edges), "peak_count": int(peak_count),
        "valley_count": int(valley_count), "beveled_faces": int(beveled_faces),
        "cleaned_artifacts": int(cleaned_artifacts), "body_clamped_verts": int(body_clamped),
        "max_body_penetration_mm": round(max_pen_mm, 4), "modifiers_installed": mod_order,
        "weighted_normal_mode": wn.mode if (not bake_game_normals and wn is not None) else "BAKED_FACE_AREA_WITH_ANGLE",
        "baked_split_normal_loops": int(baked_loops), "quads": int(quads), "tri_count": int(tris),
        "non_manifold_edges": int(non_manifold), "degenerate_faces": int(degenerate),
    }
