# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only Low-LoD SubD & Topology Quality Auditor with curved-region defect & Hausdorff checks."""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np


def _bbox_diag(obj) -> float:
    if not obj.bound_box:
        return 1.0
    pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return max(1e-5, (mx - mn).length)


def _sample_world_points(obj, max_pts: int = 2500) -> list[Vector]:
    """Deterministic stride-sampled world vertices + face centers for two-sided Hausdorff check."""
    dg = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(dg)
    me = eval_obj.to_mesh()
    try:
        nv = len(me.vertices)
        nf = len(me.polygons)
        mw = eval_obj.matrix_world
        pts = []
        if nv > 0:
            step = max(1, nv // max(1, max_pts // 2))
            for i in range(0, nv, step):
                pts.append(mw @ me.vertices[i].co)
        if nf > 0:
            step_f = max(1, nf // max(1, max_pts // 2))
            for i in range(0, nf, step_f):
                pts.append(mw @ me.polygons[i].center)
        return pts[:max_pts]
    finally:
        eval_obj.to_mesh_clear()


def compute_two_sided_hausdorff(obj_a, obj_b, max_samples: int = 2000) -> dict:
    """Measure two-sided surface deviation between evaluated ``obj_a`` and ``obj_b`` in world meters."""
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    bvh_a = BVHTree.FromObject(obj_a, dg)
    bvh_b = BVHTree.FromObject(obj_b, dg)
    inv_a = obj_a.matrix_world.inverted_safe()
    inv_b = obj_b.matrix_world.inverted_safe()
    pts_a = _sample_world_points(obj_a, max_pts=max_samples)
    pts_b = _sample_world_points(obj_b, max_pts=max_samples)

    dists = []
    for p in pts_a:
        hit_loc, _n, _idx, _d = bvh_b.find_nearest(inv_b @ p)
        if hit_loc is not None:
            dists.append((p - (obj_b.matrix_world @ hit_loc)).length)
    for p in pts_b:
        hit_loc, _n, _idx, _d = bvh_a.find_nearest(inv_a @ p)
        if hit_loc is not None:
            dists.append((p - (obj_a.matrix_world @ hit_loc)).length)

    if not dists:
        return {"max_error_m": 0.0, "mean_error_m": 0.0, "p95_error_m": 0.0, "max_pct_diag": 0.0, "mean_pct_diag": 0.0}
    arr = np.asarray(dists, dtype=np.float64)
    diag = _bbox_diag(obj_b)
    return {
        "max_error_m": round(float(arr.max()), 6),
        "mean_error_m": round(float(arr.mean()), 6),
        "p95_error_m": round(float(np.percentile(arr, 95.0)), 6),
        "max_pct_diag": round(100.0 * float(arr.max()) / diag, 3),
        "mean_pct_diag": round(100.0 * float(arr.mean()) / diag, 3),
        "samples": int(len(arr)),
    }


def _read_float_edge_attr(me, name: str) -> np.ndarray:
    ne = len(me.edges)
    out = np.zeros(ne, dtype=np.float32)
    attr = me.attributes.get(name)
    if attr is not None and attr.domain == "EDGE" and attr.data_type == "FLOAT" and len(attr.data) == ne:
        attr.data.foreach_get("value", out)
    return out


def audit_subd_topology(obj, *, reference_obj=None, sharp_angle_deg: float = 32.0) -> dict:
    """Comprehensive read-only SubD & Low-LoD topology quality audit."""
    me = obj.data
    diag = _bbox_diag(obj)
    sharp_rad = math.radians(float(sharp_angle_deg))
    curved_rad = math.radians(8.0)
    warp_rad = math.radians(12.0)
    coplanar_rad = math.radians(1.0)

    crease_vals = _read_float_edge_attr(me, "crease_edge")
    bevel_vals = _read_float_edge_attr(me, "bevel_weight_edge")

    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        nv = len(bm.verts)
        ne = len(bm.edges)
        nf = len(bm.faces)

        quads = tris = ngons = 0
        curved_tris = planar_tris = 0
        curved_ngons = planar_ngons = 0
        non_planar_quads = sliver_quads = 0
        max_quad_warp_deg = 0.0

        for f in bm.faces:
            n_v = len(f.verts)
            # Local curvature proxy: ignore intentionally sharp/creased/beveled rim edges so planar caps
            # on cylinders and sharp boxes are classified as planar rather than curved N-gons.
            max_ang = 0.0
            for e in f.edges:
                if len(e.link_faces) == 2:
                    ang = e.calc_face_angle(0.0)
                    ei = e.index
                    is_hard_rim = (
                        not e.smooth
                        or ang >= sharp_rad
                        or (0 <= ei < len(crease_vals) and float(crease_vals[ei]) >= 0.1)
                        or (0 <= ei < len(bevel_vals) and float(bevel_vals[ei]) >= 0.1)
                    )
                    if not is_hard_rim and ang > max_ang:
                        max_ang = ang
            is_curved = max_ang >= curved_rad

            if n_v == 4:
                quads += 1
                v0, v1, v2, v3 = (v.co for v in f.verts)
                n1 = (v1 - v0).cross(v2 - v0)
                n2 = (v2 - v0).cross(v3 - v0)
                if n1.length > 1e-9 and n2.length > 1e-9:
                    warp = n1.angle(n2, 0.0)
                    warp_d = math.degrees(warp)
                    if warp_d > max_quad_warp_deg:
                        max_quad_warp_deg = warp_d
                    if warp > warp_rad:
                        non_planar_quads += 1
                elens = [e.calc_length() for e in f.edges]
                if min(elens) > 1e-9 and max(elens) / min(elens) > 10.0:
                    sliver_quads += 1
            elif n_v == 3:
                tris += 1
                if is_curved:
                    curved_tris += 1
                else:
                    planar_tris += 1
            else:
                ngons += 1
                if is_curved:
                    curved_ngons += 1
                else:
                    planar_ngons += 1

        # Vertex valence histogram & curved pole hotspots
        poles_3 = poles_5 = poles_6_plus = border_poles = curved_poles = loose_verts = 0
        for v in bm.verts:
            deg = len(v.link_edges)
            if deg == 0:
                loose_verts += 1
                continue
            is_border = any(len(e.link_faces) <= 1 for e in v.link_edges)
            if is_border:
                if deg not in (2, 3):
                    border_poles += 1
                continue
            if deg == 3:
                poles_3 += 1
            elif deg == 5:
                poles_5 += 1
            elif deg >= 6:
                poles_6_plus += 1
            if deg >= 5:
                # Curved pole hotspot: adjacent faces have strong normal variation
                if len(v.link_faces) >= 2:
                    fn0 = v.link_faces[0].normal
                    if any(fn0.angle(lf.normal, 0.0) >= math.radians(15.0) for lf in v.link_faces[1:]):
                        curved_poles += 1

        # Edge checks: non-manifold, coplanar redundant waste, unsupported sharp edges (world-space lengths!)
        mw = obj.matrix_world
        non_manifold_edges = 0
        coplanar_interior_edges = 0
        interior_edges = 0
        sharp_edges = 0
        supported_sharp_edges = 0
        active_bevels = [m for m in obj.modifiers if m.type == "BEVEL" and (m.show_render or m.show_viewport)]
        hold_dist = 0.08 * diag
        min_edge_len = 1e9

        def _world_elen(edge):
            return ((mw @ edge.verts[1].co) - (mw @ edge.verts[0].co)).length

        for idx, e in enumerate(bm.edges):
            elen = _world_elen(e)
            if elen > 1e-9 and elen < min_edge_len:
                min_edge_len = elen
            lf = len(e.link_faces)
            if lf != 2:
                if lf > 2 or lf == 0:
                    non_manifold_edges += 1
                continue
            interior_edges += 1
            ang = e.calc_face_angle(0.0)
            if ang < coplanar_rad and e.link_faces[0].material_index == e.link_faces[1].material_index:
                coplanar_interior_edges += 1
            if ang >= sharp_rad or not e.smooth:
                sharp_edges += 1
                has_cr = idx < len(crease_vals) and float(crease_vals[idx]) >= 0.1
                has_bw = idx < len(bevel_vals) and float(bevel_vals[idx]) >= 0.1
                bevel_mod_supports = False
                for bm_m in active_bevels:
                    lm = str(getattr(bm_m, "limit_method", "NONE"))
                    if lm == "NONE":
                        bevel_mod_supports = True
                    elif lm == "ANGLE" and ang >= float(getattr(bm_m, "angle_limit", 0.5236)):
                        bevel_mod_supports = True
                    elif lm == "WEIGHT" and has_bw:
                        bevel_mod_supports = True
                has_hold = False
                if not (has_cr or bevel_mod_supports):
                    short_sides = 0
                    for face in e.link_faces:
                        other_lens = [_world_elen(fe) for fe in face.edges if fe is not e and (e.verts[0] in fe.verts or e.verts[1] in fe.verts)]
                        if other_lens and min(other_lens) <= hold_dist:
                            short_sides += 1
                    has_hold = short_sides >= 2
                if has_cr or bevel_mod_supports or has_hold:
                    supported_sharp_edges += 1
    finally:
        bm.free()

    # Modifier stack & live C++ GPU subdivision inspection (refresh depsgraph first!)
    subsurf_mods = [m for m in obj.modifiers if m.type == "SUBSURF"]
    bevel_mods = [m for m in obj.modifiers if m.type == "BEVEL"]
    if subsurf_mods:
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
        except Exception:
            pass
    enabled_mods = [m for m in obj.modifiers if m.show_viewport or m.show_render]
    last_mod = enabled_mods[-1] if enabled_mods else (obj.modifiers[-1] if obj.modifiers else None)
    subd_is_last = bool(subsurf_mods and last_mod == subsurf_mods[-1])
    subd_info = []
    has_vp_render_split = False
    gpu_subd_status = "NO_SUBSURF"
    gpu_subd_reason = ""
    for sm in subsurf_mods:
        st = str(getattr(sm, "gpu_subdivision_status", "UNKNOWN"))
        rs = str(getattr(sm, "gpu_subdivision_fallback_reason", ""))
        gpu_subd_status = st
        gpu_subd_reason = rs
        if int(sm.levels) < int(sm.render_levels):
            has_vp_render_split = True
        subd_info.append({
            "name": sm.name, "viewport_levels": int(sm.levels), "render_levels": int(sm.render_levels),
            "subdivision_type": str(sm.subdivision_type), "gpu_subdivision_status": st, "gpu_fallback_reason": rs,
        })

    bevel_health = []
    for bm_mod in bevel_mods:
        clamp_risk = bool(bm_mod.use_clamp_overlap and min_edge_len < 1e8 and bm_mod.width > min_edge_len * 0.45)
        bevel_health.append({
            "name": bm_mod.name, "limit_method": str(bm_mod.limit_method),
            "width_m": round(float(bm_mod.width), 5), "segments": int(bm_mod.segments),
            "clamp_overlap": bool(bm_mod.use_clamp_overlap), "clamp_collapse_risk": clamp_risk,
        })

    quad_ratio = round(quads / float(max(1, nf)), 4)
    coplanar_waste = round(coplanar_interior_edges / float(max(1, interior_edges)), 4)
    unsupported_sharp = max(0, sharp_edges - supported_sharp_edges)

    # Compute 0..100 SubD readiness score
    score = 100.0
    score -= min(35.0, (1.0 - quad_ratio) * 60.0)
    score -= min(25.0, curved_ngons * 5.0 + curved_tris * 1.5)
    score -= min(15.0, poles_6_plus * 2.5)
    score -= min(10.0, non_manifold_edges * 3.0)
    if sharp_edges > 0 and unsupported_sharp > 0:
        score -= min(12.0, 12.0 * (unsupported_sharp / float(sharp_edges)))
    if subsurf_mods and not subd_is_last:
        score -= 8.0
    if coplanar_waste > 0.35 and nf > 100:
        score -= min(12.0, (coplanar_waste - 0.35) * 20.0)
    subd_score = max(0, min(100, int(round(score))))

    warnings = []
    if curved_ngons > 0:
        warnings.append({"code": "SUBD_CURVED_NGONS", "severity": "warn",
                         "msg": f"{curved_ngons} N-gon(s) on curved regions will pinch under Catmull-Clark SubD.",
                         "fix": {"kind": "subd_cage_ops", "operation": "RECONSTRUCT_CAGE", "target_object": obj.name, "dry_run": False}})
    if curved_tris > 0 and quad_ratio < 0.9:
        warnings.append({"code": "SUBD_CURVED_TRIS", "severity": "warn",
                         "msg": f"{curved_tris} triangle(s) on curved regions (quad ratio {quad_ratio:.1%}).",
                         "fix": {"kind": "subd_cage_ops", "operation": "RECONSTRUCT_CAGE", "target_object": obj.name, "dry_run": False}})
    if poles_6_plus > 0:
        warnings.append({"code": "SUBD_HIGH_VALENCE_POLES", "severity": "warn",
                         "msg": f"{poles_6_plus} high-valence (6+) pole(s) detected ({curved_poles} on curved surfaces)."})
    if unsupported_sharp > 0:
        warnings.append({"code": "SUBD_UNSUPPORTED_SHARP", "severity": "warn",
                         "msg": f"{unsupported_sharp}/{sharp_edges} sharp edge(s) lack crease, bevel weight, or holding loops.",
                         "fix": {"kind": "subd_cage_ops", "operation": "SET_BEVEL_WEIGHT", "target_object": obj.name, "dry_run": False}})
    if subsurf_mods and not subd_is_last:
        warnings.append({"code": "SUBD_STACK_ORDER", "severity": "warn",
                         "msg": "Subsurf modifier is not last in stack; GPU subdivision acceleration is disabled."})
    if any(b["clamp_collapse_risk"] for b in bevel_health):
        warnings.append({"code": "SUBD_BEVEL_CLAMP_RISK", "severity": "warn",
                         "msg": f"Bevel width exceeds half shortest edge ({min_edge_len:.4f} m); clamp overlap may collapse bevels."})
    if coplanar_waste > 0.35 and nf > 250:
        warnings.append({"code": "SUBD_OVERDENSE_COPLANAR", "severity": "info",
                         "msg": f"{coplanar_waste:.0%} interior edges are redundant coplanar subdivisions (candidate for low-LoD cage).",
                         "fix": {"kind": "subd_cage_ops", "operation": "RECONSTRUCT_CAGE", "target_object": obj.name, "dry_run": False}})

    ref_fidelity = compute_two_sided_hausdorff(obj, reference_obj) if reference_obj is not None else None

    return {
        "object": obj.name,
        "subd_score": subd_score,
        "verts": nv,
        "edges": ne,
        "faces": nf,
        "quads": quads,
        "tris": tris,
        "ngons": ngons,
        "quad_ratio": quad_ratio,
        "curved_ngons": curved_ngons,
        "planar_ngons": planar_ngons,
        "curved_tris": curved_tris,
        "planar_tris": planar_tris,
        "non_planar_quads": non_planar_quads,
        "max_quad_warp_deg": round(max_quad_warp_deg, 2),
        "sliver_quads": sliver_quads,
        "poles": {"3": poles_3, "5": poles_5, "6+": poles_6_plus, "border": border_poles, "curved_hotspots": curved_poles},
        "non_manifold_edges": non_manifold_edges,
        "loose_verts": loose_verts,
        "coplanar_waste_ratio": coplanar_waste,
        "sharp_edges": sharp_edges,
        "unsupported_sharp_edges": unsupported_sharp,
        "bevel_health": bevel_health,
        "subd_stack": {
            "has_subsurf": bool(subsurf_mods),
            "is_last_in_stack": subd_is_last,
            "has_viewport_render_split": has_vp_render_split,
            "gpu_subdivision_status": gpu_subd_status,
            "gpu_fallback_reason": gpu_subd_reason,
            "modifiers": subd_info,
        },
        "reference_fidelity": ref_fidelity,
        "warnings": warnings,
    }
