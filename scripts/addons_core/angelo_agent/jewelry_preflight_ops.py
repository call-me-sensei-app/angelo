# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Casting & 3D-print preflight, inward-ray wall-thickness heatmap, thin-wall repair & multi-alloy weight audit."""

import json
import math

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

from .jewelry_export_ops import export_casting_mesh, generate_spec_report  # noqa: F401
from .jewelry_math import estimate_alloy_weights
from .jewelry_spec import (
    ALLOY_SPECS,
    HEATMAP_COLOR_ATTR,
    JEWELRY_GEM_PROP,
    JEWELRY_RING_PROP,
    JEWELRY_SETTING_PROP,
    THIN_WALL_RISK_ATTR,
    WALL_THICKNESS_ATTR,
)
from .refusal_codes import RefusalError


def _scene_mm_per_bu(scene):
    us = getattr(scene, "unit_settings", None)
    sl = float(us.scale_length) if (us is not None and us.system != "NONE" and us.scale_length > 0) else 1.0
    return 1000.0 * sl


def _scene_depsgraph(scene):
    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
    vl.update()
    dg = vl.depsgraph
    dg.update()
    return dg


def _eval_world_bmesh(scene, obj):
    """Build a world-space triangulated BMesh carrying each triangle's source polygon index."""
    dg = _scene_depsgraph(scene)
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.transform(obj.matrix_world)
        bm.faces.ensure_lookup_table()
        src_layer = bm.faces.layers.int.new("_src_poly")
        for idx, f in enumerate(bm.faces):
            f[src_layer] = idx
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.faces.ensure_lookup_table()
        bm.normal_update()
    finally:
        ev.to_mesh_clear()
    return bm


def _bmesh_invariants(bm):
    """Compute manifoldness, connected components & exact world-space signed volume on a triangulated BMesh."""
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    non_man = sum(1 for e in bm.edges if len(e.link_faces) != 2 and len(e.link_faces) != 1)
    visited = set()
    comps = 0
    for v in bm.verts:
        if v.index in visited:
            continue
        comps += 1
        stack = [v]
        visited.add(v.index)
        while stack:
            cur = stack.pop()
            for e in cur.link_edges:
                nxt = e.other_vert(cur)
                if nxt.index not in visited:
                    visited.add(nxt.index)
                    stack.append(nxt)
    return {
        "watertight": bool(len(bm.faces) > 0 and boundary == 0 and non_man == 0),
        "boundary_edges": boundary,
        "non_manifold_edges": non_man,
        "components": comps,
        "signed_volume": float(bm.calc_volume(signed=True)),
    }


def _count_self_intersections(bm):
    bvh = BVHTree.FromBMesh(bm)
    overlaps = bvh.overlap(bvh)
    bm.faces.ensure_lookup_table()
    bad = 0
    seen = set()
    for i, j in overlaps:
        if i >= j:
            continue
        pair = (i, j)
        if pair in seen:
            continue
        seen.add(pair)
        va = {v.index for v in bm.faces[i].verts}
        vb = {v.index for v in bm.faces[j].verts}
        if not (va & vb):
            bad += 1
    return bad, bvh


def _write_wall_heatmap(obj, poly_thickness_mm, min_wall_mm):
    """Write face thickness, risk mask, and ACTIVE corner color heatmap onto ``obj.data``."""
    me = obj.data
    n_poly = len(me.polygons)
    if n_poly == 0 or len(poly_thickness_mm) != n_poly:
        return

    def _ensure_attr(name, dtype, domain):
        attr = me.attributes.get(name)
        if attr is not None and (attr.data_type != dtype or attr.domain != domain):
            me.attributes.remove(attr)
            attr = None
        return attr or me.attributes.new(name=name, type=dtype, domain=domain)

    t_attr = _ensure_attr(WALL_THICKNESS_ATTR, "FLOAT", "FACE")
    r_attr = _ensure_attr(THIN_WALL_RISK_ATTR, "FLOAT", "FACE")
    c_attr = _ensure_attr(HEATMAP_COLOR_ATTR, "BYTE_COLOR", "CORNER")

    thr = max(0.05, float(min_wall_mm))
    t_vals, r_vals = [], []
    loop_colors = [0.0] * (len(me.loops) * 4)

    for poly, thick in zip(me.polygons, poly_thickness_mm):
        t_vals.append(float(thick))
        r_vals.append(max(0.0, min(1.0, (thr - thick) / thr)))
        if thick < thr:
            col = (0.95, 0.12, 0.10, 1.0)
        elif thick < thr * 1.5:
            u = (thick - thr) / max(1e-6, 0.5 * thr)
            col = (0.95 * (1.0 - 0.15 * u), 0.72 + 0.18 * u, 0.12, 1.0)
        else:
            col = (0.14, 0.78, 0.36, 1.0)
        for li in poly.loop_indices:
            base = li * 4
            loop_colors[base:base + 4] = col

    t_attr.data.foreach_set("value", t_vals)
    r_attr.data.foreach_set("value", r_vals)
    c_attr.data.foreach_set("color", loop_colors)
    ca_ref = me.color_attributes.get(HEATMAP_COLOR_ATTR)
    if ca_ref is not None:
        me.color_attributes.active_color = ca_ref
    me.update()


def _cluster_thin_spots(samples, cluster_mm=1.2, max_spots=8):
    """Spatially cluster thin-wall face samples [(center_mm, thick_mm, normal)] into actionable hot spots."""
    samples.sort(key=lambda s: s[1])
    spots = []
    for ctr, thick, nrm in samples:
        if any(math.dist(ctr, sp["center_mm"]) < cluster_mm for sp in spots):
            continue
        spots.append({
            "center_mm": [round(ctr[0], 2), round(ctr[1], 2), round(ctr[2], 2)],
            "min_thickness_mm": round(thick, 3),
            "normal": [round(nrm[0], 3), round(nrm[1], 3), round(nrm[2], 3)],
        })
        if len(spots) >= max_spots:
            break
    return spots


def _object_assigned_alloy(obj):
    for prop in (JEWELRY_RING_PROP, JEWELRY_SETTING_PROP):
        raw = obj.get(prop)
        if isinstance(raw, str):
            try:
                val = json.loads(raw).get("alloy")
                if val in ALLOY_SPECS:
                    return val
            except ValueError:
                pass
    return None


def _is_studio_helper(obj):
    nl = obj.name.lower()
    return (
        obj.display_type == "WIRE"
        or obj.hide_render
        or nl.endswith(("_cutter", "_cutters", "_cyclorama", "_floor"))
        or nl.startswith("studio_")
    )


def _select_metal_and_gem_objects(scene, target_objs=None):
    explicit = bool(target_objs)
    pool = list(target_objs) if explicit else [o for o in scene.objects if o.type == "MESH" and not o.hide_viewport]
    gems, metals = [], []
    for o in pool:
        if o.type != "MESH" or _is_studio_helper(o):
            continue
        if o.get(JEWELRY_GEM_PROP):
            gems.append(o)
        else:
            metals.append(o)
    return metals, gems


def analyze_mesh_castability(scene, obj, min_wall_mm=0.60, overhang_deg=45.0, shrinkage_pct=2.5, create_heatmap=True):
    """Audit watertightness, self-intersections, overhangs, inward-ray wall thickness, thin spots & solid weight."""
    mm_scale = _scene_mm_per_bu(scene)
    bm = _eval_world_bmesh(scene, obj)
    try:
        inv = _bmesh_invariants(bm)
        vol_mm3 = abs(float(inv.get("signed_volume", 0.0))) * (mm_scale ** 3)
        weights = estimate_alloy_weights(vol_mm3, shrinkage_pct=shrinkage_pct)
        self_intersections, bvh = _count_self_intersections(bm)

        sin_thr = math.sin(math.radians(max(5.0, min(85.0, float(overhang_deg)))))
        eps_bu = 0.015 / mm_scale
        src_layer = bm.faces.layers.int.get("_src_poly")
        eval_poly_min = {}

        thicknesses, thin_samples = [], []
        thin_faces = overhang_faces = 0
        overhang_area_mm2 = 0.0

        for f in bm.faces:
            area = f.calc_area()
            n = f.normal
            if area <= 1e-12 or n.length < 0.5:
                continue
            if n.z < -sin_thr:
                overhang_faces += 1
                overhang_area_mm2 += area * (mm_scale ** 2)
            center = f.calc_center_median()
            origin = center - n * eps_bu
            direction = -n
            thick_mm = 0.0
            traveled = eps_bu
            for _ in range(4):
                hit_loc, hit_nrm, _hit_idx, dist = bvh.ray_cast(origin, direction)
                if hit_loc is None or dist is None:
                    thick_mm = 0.0
                    break
                traveled += float(dist)
                if hit_nrm is not None and hit_nrm.dot(direction) > 0.0:
                    thick_mm = traveled * mm_scale
                    break
                origin = hit_loc + direction * eps_bu
                traveled += eps_bu
            thicknesses.append(thick_mm)
            if thick_mm < float(min_wall_mm):
                thin_faces += 1
                thin_samples.append(((center.x * mm_scale, center.y * mm_scale, center.z * mm_scale), thick_mm, (n.x, n.y, n.z)))
            if src_layer is not None:
                pidx = f[src_layer]
                prev = eval_poly_min.get(pidx)
                eval_poly_min[pidx] = thick_mm if prev is None else min(prev, thick_mm)

        if thicknesses:
            s_t = sorted(thicknesses)
            min_t = round(s_t[0], 3)
            p5_t = round(s_t[max(0, int(0.05 * len(s_t)))], 3)
            mean_t = round(sum(s_t) / float(len(s_t)), 3)
        else:
            min_t = p5_t = mean_t = 0.0

        if create_heatmap and len(obj.data.polygons) > 0:
            n_live = len(obj.data.polygons)
            if len(eval_poly_min) == n_live:
                poly_thicks = [eval_poly_min.get(i, 0.0) for i in range(n_live)]
            else:
                wmat = obj.matrix_world
                poly_thicks = []
                for p in obj.data.polygons:
                    loc, _hn, fidx, _d = bvh.find_nearest(wmat @ p.center)
                    poly_thicks.append(thicknesses[fidx] if (loc is not None and fidx is not None and 0 <= fidx < len(thicknesses)) else min_t)
            _write_wall_heatmap(obj, poly_thicks, min_wall_mm)

        issues = []
        if not inv["watertight"]:
            issues.append(f"Non-watertight ({inv['boundary_edges']} boundary, {inv['non_manifold_edges']} non-manifold edges)")
        if self_intersections > 0:
            issues.append(f"{self_intersections} self-intersecting triangle pair(s)")
        if thin_faces > 0:
            issues.append(f"{thin_faces} face(s) thinner than {min_wall_mm:.2f} mm (min {min_t:.3f} mm)")

        return {
            "object": obj.name,
            "assigned_alloy": _object_assigned_alloy(obj),
            "watertight": bool(inv["watertight"]),
            "boundary_edges": int(inv["boundary_edges"]),
            "non_manifold_edges": int(inv["non_manifold_edges"]),
            "components": int(inv["components"]),
            "self_intersections": int(self_intersections),
            "min_wall_mm": min_t,
            "p5_wall_mm": p5_t,
            "mean_wall_mm": mean_t,
            "thin_face_count": int(thin_faces),
            "thin_spots": _cluster_thin_spots(thin_samples),
            "overhang_face_count": int(overhang_faces),
            "overhang_area_mm2": round(overhang_area_mm2, 2),
            "volume_mm3": weights["volume_mm3"],
            "weights_g": weights["weights_g"],
            "wax_print_volume_mm3": weights["wax_print_volume_mm3"],
            "castable": len(issues) == 0,
            "issues": issues,
        }
    finally:
        bm.free()


def run_preflight_or_weight(scene, target_objs, alloy="GOLD_18K_YELLOW", min_wall_mm=0.60, overhang_deg=45.0,
                            shrinkage_pct=2.5, create_heatmap=True):
    """Run castability audit and total + per-alloy weight calculation across ``target_objs`` (or visible metal meshes)."""
    metals, gems = _select_metal_and_gem_objects(scene, target_objs)
    audits = [
        analyze_mesh_castability(scene, o, min_wall_mm=min_wall_mm, overhang_deg=overhang_deg,
                                 shrinkage_pct=shrinkage_pct, create_heatmap=create_heatmap)
        for o in metals
    ]
    total_vol_mm3 = sum(a["volume_mm3"] for a in audits)
    totals = estimate_alloy_weights(total_vol_mm3, shrinkage_pct=shrinkage_pct)
    alloy_u = str(alloy or "GOLD_18K_YELLOW").upper()

    by_assigned = {}
    for a in audits:
        ak = a.get("assigned_alloy") or alloy_u
        by_assigned[ak] = round(by_assigned.get(ak, 0.0) + a["weights_g"].get(ak, 0.0), 3)

    return {
        "metal_objects": len(audits),
        "gem_objects": len(gems),
        "alloy": alloy_u,
        "alloy_label": ALLOY_SPECS.get(alloy_u, ALLOY_SPECS["GOLD_18K_YELLOW"])["label"],
        "selected_alloy_weight_g": totals["weights_g"].get(alloy_u, 0.0),
        "by_assigned_alloy_g": by_assigned,
        "total_volume_mm3": totals["volume_mm3"],
        "wax_print_volume_mm3": totals["wax_print_volume_mm3"],
        "shrinkage_pct": totals["shrinkage_pct"],
        "weights_g": totals["weights_g"],
        "all_castable": bool(audits) and all(a["castable"] for a in audits),
        "audits": audits,
    }


def thicken_thin_walls(scene, target_objs, min_wall_mm=0.70):
    """Locally push vertices on faces thinner than ``min_wall_mm`` outward along vertex normals to make them castable."""
    mm_scale = _scene_mm_per_bu(scene)
    metals, _ = _select_metal_and_gem_objects(scene, target_objs)
    if not metals:
        raise RefusalError("THICKEN_THIN_WALLS found no editable metal mesh targets", code="VALIDATION")
    repaired = []
    for obj in metals:
        bm = _eval_world_bmesh(scene, obj)
        try:
            bvh = BVHTree.FromBMesh(bm)
            eps_bu = 0.015 / mm_scale
            inv_mat = obj.matrix_world.inverted_safe()
            me = obj.data
            bm_live = bmesh.new()
            try:
                bm_live.from_mesh(me)
                bm_live.verts.ensure_lookup_table()
                bm_live.normal_update()
                moved = 0
                for v in bm_live.verts:
                    w_co = obj.matrix_world @ v.co
                    w_n = (obj.matrix_world.to_3x3().inverted_safe().transposed() @ v.normal).normalized()
                    hit_loc, hit_nrm, _hi, dist = bvh.ray_cast(w_co - w_n * eps_bu, -w_n)
                    if hit_loc is not None and dist is not None and hit_nrm is not None and hit_nrm.dot(-w_n) > 0.1:
                        thick_mm = (float(dist) + eps_bu) * mm_scale
                        if thick_mm < float(min_wall_mm):
                            push_mm = 0.55 * (float(min_wall_mm) - thick_mm) + 0.04
                            v.co = inv_mat @ (w_co + w_n * (push_mm / mm_scale))
                            moved += 1
                if moved > 0:
                    bmesh.ops.recalc_face_normals(bm_live, faces=list(bm_live.faces))
                    bm_live.to_mesh(me)
                    me.update()
                repaired.append({"object": obj.name, "vertices_thickened": moved})
            finally:
                bm_live.free()
        finally:
            bm.free()
    return {
        "repaired": repaired,
        "modified": [r["object"] for r in repaired if r["vertices_thickened"] > 0],
        "min_wall_mm": float(min_wall_mm),
    }
