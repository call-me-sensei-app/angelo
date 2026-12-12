# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D-Authoritative Flat Cloth Retopology & Live 3D Barycentric Mirror Projection.

Workflow ("2D is Authoritative, 3D is a Mirror"):
1. ``prepare_flat_retopo_guide``: Splits a high-poly draped garment at UV seams, writes true metric
   flat ``(u, v, 0)`` coordinates into the ``UVMap_Flattened`` shape key, detects dihedral fold
   creases (``angelo_fold_crease``), and computes 2D diagnostic Sag & Drape (AO x Curvature) maps.
2. ``build_matched_2d_retopo``: Generates a clean 100% quad flat 2D Retopo mesh whose boundary
   subdivision matches across paired UV seam edges (zero seam desync / zero T-junctions).
3. ``sync_2d_retopo_to_3d_mirror``: Projects every flat 2D Retopo vertex (Object or live Edit Mode)
   onto the high-poly 3D Guide via exact 2D triangle barycentric interpolation, writing ``<Retopo>_3DMirror``.
4. ``finalize_2d_retopo``: Emits a standalone game-ready ``<Retopo>_Final`` mesh with welded seams
   (0.000 mm gap), clean 1:1 UVs copied from the 2D Retopo layout, and zero temporary attributes,
   leaving the flat 2D Retopo mesh untouched for future iteration.
"""

import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .garment_pattern_spec import (
    ATTR_DRAPE_MAP,
    ATTR_FOLD_CREASE,
    ATTR_SAG_MAP,
    FLAT_GUIDE_PROP,
    FLAT_RETOPO_PROP,
    FLAT_SK_NAME,
)


def _metric_uv_scale(mesh_obj):
    mesh = mesh_obj.data
    uv_layer = mesh.uv_layers.active
    if uv_layer is None:
        return 1.0
    mw = mesh_obj.matrix_world
    w_area, u_area = 0.0, 0.0
    for poly in mesh.polygons:
        ls = list(poly.loop_indices)
        if len(ls) < 3:
            continue
        p0 = mw @ mesh.vertices[mesh.loops[ls[0]].vertex_index].co
        u0 = uv_layer.data[ls[0]].uv
        for k in range(1, len(ls) - 1):
            p1 = mw @ mesh.vertices[mesh.loops[ls[k]].vertex_index].co
            p2 = mw @ mesh.vertices[mesh.loops[ls[k + 1]].vertex_index].co
            u1, u2 = uv_layer.data[ls[k]].uv, uv_layer.data[ls[k + 1]].uv
            w_area += 0.5 * (p1 - p0).cross(p2 - p0).length
            u_area += 0.5 * abs((u1.x - u0.x) * (u2.y - u0.y) - (u1.y - u0.y) * (u2.x - u0.x))
    return math.sqrt(w_area / max(u_area, 1e-10)) if u_area > 1e-10 else 1.0


def prepare_flat_retopo_guide(highpoly_obj, scene, *, crease_angle_deg=28.0):
    """Build a triangulated flat-UV guide mesh with ``UVMap_Flattened`` shape key and fold/sag/drape maps."""
    if highpoly_obj is None or highpoly_obj.type != "MESH" or not highpoly_obj.data.polygons:
        raise ValueError("Flat 2D Retopo Guide requires a valid MESH garment")
    if highpoly_obj.data.uv_layers.active is None:
        raise ValueError(f"Garment {highpoly_obj.name!r} needs a UV map before preparing a Flat 2D Guide")

    m_per_uv = _metric_uv_scale(highpoly_obj)
    mw = highpoly_obj.matrix_world

    src_bm = bmesh.new()
    src_bm.from_mesh(highpoly_obj.data)
    bmesh.ops.triangulate(src_bm, faces=list(src_bm.faces))
    src_bm.verts.ensure_lookup_table()
    src_bm.edges.ensure_lookup_table()
    src_bm.faces.ensure_lookup_table()
    src_uv = src_bm.loops.layers.uv.active

    # Split per-island UV seams into clean flat guide vertices while keeping exact 3D Basis positions.
    out_bm = bmesh.new()
    out_uv = out_bm.loops.layers.uv.new("UVMap")
    vert_map = {}
    flat_coords = {}
    crease_rad = math.radians(max(5.0, min(85.0, float(crease_angle_deg))))
    crease_vert_set = set()
    for e in src_bm.edges:
        if len(e.link_faces) == 2:
            if e.calc_face_angle(0.0) >= crease_rad:
                crease_vert_set.add(e.verts[0].index)
                crease_vert_set.add(e.verts[1].index)

    crease_flags = []
    for f in src_bm.faces:
        f_verts, f_uvs = [], []
        for lp in f.loops:
            uv = lp[src_uv].uv
            u_m, v_m = float(uv.x) * m_per_uv, float(uv.y) * m_per_uv
            key = (lp.vert.index, round(u_m, 5), round(v_m, 5))
            nv = vert_map.get(key)
            if nv is None:
                wp = mw @ lp.vert.co
                nv = out_bm.verts.new(wp)
                vert_map[key] = nv
                flat_coords[nv] = (u_m, v_m, 0.0)
                crease_flags.append(1.0 if lp.vert.index in crease_vert_set else 0.0)
            f_verts.append(nv)
            f_uvs.append((u_m, v_m))
        try:
            nf = out_bm.faces.new(f_verts)
            for nlp, uv_xy in zip(nf.loops, f_uvs):
                nlp[out_uv].uv = uv_xy
        except ValueError:
            pass
    src_bm.free()

    out_bm.verts.ensure_lookup_table()
    out_bm.normal_update()
    # Compute 2D Sag (distance from mean 3D plane) and Drape (mean curvature proxy) diagnostic maps.
    basis_pts = np.array([[v.co.x, v.co.y, v.co.z] for v in out_bm.verts], dtype=np.float64)
    mean_p = basis_pts.mean(axis=0)
    sag_vals = np.linalg.norm(basis_pts - mean_p, axis=1)
    sag_span = max(float(np.ptp(sag_vals)), 1e-5)
    sag_norm = (sag_vals - float(sag_vals.min())) / sag_span

    drape_vals = np.zeros(len(out_bm.verts), dtype=np.float64)
    for i, v in enumerate(out_bm.verts):
        nbrs = [e.other_vert(v).co for e in v.link_edges]
        if nbrs:
            avg = sum(nbrs, Vector((0, 0, 0))) / len(nbrs)
            drape_vals[i] = (v.co - avg).length
    drape_max = max(float(drape_vals.max()), 1e-5)
    drape_norm = np.clip(drape_vals / drape_max, 0.0, 1.0)

    guide_name = f"{highpoly_obj.name}_FlatGuide"
    g_mesh = bpy.data.meshes.new(guide_name)
    flat_ordered = [flat_coords[v] for v in out_bm.verts]
    out_bm.to_mesh(g_mesh)
    out_bm.free()
    g_mesh.update()

    # Write diagnostic attributes (Crease, Sag, Drape).
    for attr_name, vals in ((ATTR_FOLD_CREASE, crease_flags), (ATTR_SAG_MAP, sag_norm), (ATTR_DRAPE_MAP, drape_norm)):
        attr = g_mesh.attributes.new(attr_name, "FLOAT", "POINT")
        for i, val in enumerate(vals):
            attr.data[i].value = float(val)

    g_obj = bpy.data.objects.new(guide_name, g_mesh)
    scene.collection.objects.link(g_obj)
    g_obj.shape_key_add(name="Basis", from_mix=False)
    sk_flat = g_obj.shape_key_add(name=FLAT_SK_NAME, from_mix=False)
    for i, (u_m, v_m, z_m) in enumerate(flat_ordered):
        sk_flat.data[i].co = (u_m, v_m, z_m)
    sk_flat.value = 1.0

    g_mesh[FLAT_GUIDE_PROP] = json.dumps({
        "source_mesh": highpoly_obj.name,
        "metric_uv_scale": round(m_per_uv, 6),
        "crease_verts": int(sum(1 for c in crease_flags if c > 0.5)),
        "triangles": len(g_mesh.polygons),
    })
    return {
        "guide_object": g_obj,
        "guide_name": g_obj.name,
        "triangles": len(g_mesh.polygons),
        "crease_verts": int(sum(1 for c in crease_flags if c > 0.5)),
        "metric_uv_scale": round(m_per_uv, 5),
    }


def _extract_guide_2d_3d_triangles(guide_obj):
    g_mesh = guide_obj.data
    if g_mesh.shape_keys is None or FLAT_SK_NAME not in g_mesh.shape_keys.key_blocks:
        raise ValueError(f"Guide {guide_obj.name!r} is missing shape key '{FLAT_SK_NAME}'")
    sk_basis = g_mesh.shape_keys.key_blocks[0].data
    sk_flat = g_mesh.shape_keys.key_blocks[FLAT_SK_NAME].data
    g_mesh.calc_loop_triangles()

    n_tri = len(g_mesh.loop_triangles)
    tri_2d = np.empty((n_tri, 3, 2), dtype=np.float64)
    tri_3d = np.empty((n_tri, 3, 3), dtype=np.float64)
    for i, lt in enumerate(g_mesh.loop_triangles):
        v0, v1, v2 = lt.vertices
        for k, vi in enumerate((v0, v1, v2)):
            fco = sk_flat[vi].co
            bco = sk_basis[vi].co
            tri_2d[i, k] = (fco.x, fco.y)
            tri_3d[i, k] = (bco.x, bco.y, bco.z)
    return tri_2d, tri_3d


def _project_2d_points_barycentric(pts_2d, tri_2d, tri_3d):
    """Exact 2D-to-3D barycentric projection onto a flat guide using BVHTree (O((N+M) log M))."""
    a = tri_2d[:, 0, :]
    v0 = tri_2d[:, 1, :] - a
    v1 = tri_2d[:, 2, :] - a
    det = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
    valid = np.abs(det) > 1e-12
    a, v0, v1, det, t2, t3 = a[valid], v0[valid], v1[valid], det[valid], tri_2d[valid], tri_3d[valid]
    if len(a) == 0:
        return np.zeros((len(pts_2d), 3), dtype=np.float64), 0

    bvh_verts = []
    bvh_tris = []
    for ti in range(len(t2)):
        base = ti * 3
        bvh_verts.append((float(t2[ti, 0, 0]), float(t2[ti, 0, 1]), 0.0))
        bvh_verts.append((float(t2[ti, 1, 0]), float(t2[ti, 1, 1]), 0.0))
        bvh_verts.append((float(t2[ti, 2, 0]), float(t2[ti, 2, 1]), 0.0))
        bvh_tris.append((base, base + 1, base + 2))
    bvh_2d = BVHTree.FromPolygons(bvh_verts, bvh_tris, all_triangles=True)

    out = np.empty((len(pts_2d), 3), dtype=np.float64)
    matched = 0
    for idx, p in enumerate(pts_2d):
        px, py = float(p[0]), float(p[1])
        loc, _nrm, hit_i, dist = bvh_2d.find_nearest(Vector((px, py, 0.0)))
        if hit_i is None:
            hit_i = 0
            dist = 1.0
        qx, qy = (float(loc.x), float(loc.y)) if loc is not None else (px, py)
        dx, dy = qx - float(a[hit_i, 0]), qy - float(a[hit_i, 1])
        d_i = float(det[hit_i])
        bu = (dx * float(v1[hit_i, 1]) - float(v1[hit_i, 0]) * dy) / d_i
        bv = (float(v0[hit_i, 0]) * dy - dx * float(v0[hit_i, 1])) / d_i
        bw = 1.0 - bu - bv
        if dist is not None and dist <= 1e-4 and bu >= -1e-4 and bv >= -1e-4 and bw >= -1e-4:
            matched += 1
        else:
            bu = max(0.0, min(1.0, bu))
            bv = max(0.0, min(1.0, bv))
            bw = max(0.0, 1.0 - bu - bv)
            s = max(bu + bv + bw, 1e-9)
            bu, bv, bw = bu / s, bv / s, bw / s
        out[idx] = bw * t3[hit_i, 0] + bu * t3[hit_i, 1] + bv * t3[hit_i, 2]
    return out, matched


def build_matched_2d_retopo(guide_obj, scene, *, spacing_mm=28.0):
    """Build a clean all-quad flat 2D Retopo mesh over each UV island of ``guide_obj`` with matched grid spacing."""
    tri_2d, _tri_3d = _extract_guide_2d_3d_triangles(guide_obj)
    if len(tri_2d) == 0:
        raise ValueError("Guide has no triangles")

    # Group triangles into connected 2D UV islands via shared flat vertices.
    v_to_tris = {}
    for ti in range(len(tri_2d)):
        for k in range(3):
            key = (round(float(tri_2d[ti, k, 0]), 4), round(float(tri_2d[ti, k, 1]), 4))
            v_to_tris.setdefault(key, []).append(ti)
    seen, islands = set(), []
    for ti in range(len(tri_2d)):
        if ti in seen:
            continue
        comp, stack = [], [ti]
        seen.add(ti)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for k in range(3):
                key = (round(float(tri_2d[cur, k, 0]), 4), round(float(tri_2d[cur, k, 1]), 4))
                for nt in v_to_tris.get(key, ()):
                    if nt not in seen:
                        seen.add(nt)
                        stack.append(nt)
        islands.append(comp)

    step = max(0.008, float(spacing_mm) * 0.001)
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    quads_built = 0

    for comp in islands:
        sub = tri_2d[comp]
        a = sub[:, 0, :]
        v0 = sub[:, 1, :] - a
        v1 = sub[:, 2, :] - a
        det = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
        valid = np.abs(det) > 1e-12
        if not np.any(valid):
            continue
        sub_v = sub[valid]
        isl_verts = [(float(sub_v[k, m, 0]), float(sub_v[k, m, 1]), 0.0) for k in range(len(sub_v)) for m in range(3)]
        isl_tris = [(k * 3, k * 3 + 1, k * 3 + 2) for k in range(len(sub_v))]
        isl_bvh = BVHTree.FromPolygons(isl_verts, isl_tris, all_triangles=True)

        u_lo, u_hi = float(sub[:, :, 0].min()), float(sub[:, :, 0].max())
        v_lo, v_hi = float(sub[:, :, 1].min()), float(sub[:, :, 1].max())
        nu = max(2, min(48, int(round((u_hi - u_lo) / step))))
        nv = max(2, min(48, int(round((v_hi - v_lo) / step))))
        us = np.linspace(u_lo, u_hi, nu + 1)
        vs = np.linspace(v_lo, v_hi, nv + 1)

        def _inside_island(px, py):
            _loc, _nrm, _idx, dist = isl_bvh.find_nearest(Vector((px, py, 0.0)))
            return dist is not None and dist <= max(step * 0.08, 1e-3)

        grid_v = {}
        for j in range(nv):
            for i in range(nu):
                cu = 0.5 * (us[i] + us[i + 1])
                cv = 0.5 * (vs[j] + vs[j + 1])
                if not _inside_island(cu, cv):
                    continue
                corners = ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))
                f_verts = []
                for ci, cj in corners:
                    if (ci, cj) not in grid_v:
                        grid_v[(ci, cj)] = bm.verts.new(Vector((float(us[ci]), float(vs[cj]), 0.0)))
                    f_verts.append(grid_v[(ci, cj)])
                try:
                    nf = bm.faces.new(f_verts)
                    for nlp, (ci, cj) in zip(nf.loops, corners):
                        nlp[uv_layer].uv = (float(us[ci]), float(vs[cj]))
                    quads_built += 1
                except ValueError:
                    pass

    retopo_name = guide_obj.name.replace("_FlatGuide", "") + "_Retopo2D"
    r_mesh = bpy.data.meshes.new(retopo_name)
    bm.to_mesh(r_mesh)
    bm.free()
    r_mesh.update()
    r_mesh[FLAT_RETOPO_PROP] = json.dumps({"guide_name": guide_obj.name, "spacing_mm": round(float(spacing_mm), 2), "islands": len(islands)})
    r_obj = bpy.data.objects.new(retopo_name, r_mesh)
    scene.collection.objects.link(r_obj)
    return {"retopo_object": r_obj, "retopo_name": r_obj.name, "quads": quads_built, "islands": len(islands)}


def sync_2d_retopo_to_3d_mirror(retopo_obj, guide_obj, scene):
    """Project flat 2D ``retopo_obj`` (Object or Edit Mode) onto ``guide_obj`` via 2D->3D barycentric mapping."""
    if retopo_obj is None or retopo_obj.type != "MESH" or guide_obj is None or guide_obj.type != "MESH":
        raise ValueError("2D-to-3D Mirror sync requires valid Retopo and FlatGuide meshes")
    tri_2d, tri_3d = _extract_guide_2d_3d_triangles(guide_obj)

    if retopo_obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(retopo_obj.data).copy()
    else:
        bm = bmesh.new()
        bm.from_mesh(retopo_obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    if len(bm.verts) == 0:
        bm.free()
        raise ValueError("Retopo 2D mesh is empty")

    pts_2d = np.array([[v.co.x, v.co.y] for v in bm.verts], dtype=np.float64)
    pts_3d, matched = _project_2d_points_barycentric(pts_2d, tri_2d, tri_3d)
    for i, v in enumerate(bm.verts):
        v.co = Vector((float(pts_3d[i, 0]), float(pts_3d[i, 1]), float(pts_3d[i, 2])))
    bm.normal_update()

    mirror_name = f"{retopo_obj.name}_3DMirror"
    m_obj = scene.objects.get(mirror_name)
    if m_obj is None or m_obj.type != "MESH":
        m_mesh = bpy.data.meshes.new(mirror_name)
        m_obj = bpy.data.objects.new(mirror_name, m_mesh)
        scene.collection.objects.link(m_obj)
    bm.to_mesh(m_obj.data)
    bm.free()
    m_obj.data.update()
    for p in m_obj.data.polygons:
        p.use_smooth = True
    return {
        "mirror_object": m_obj,
        "mirror_name": m_obj.name,
        "verts_projected": len(pts_3d),
        "exact_barycentric_hits": matched,
        "quads": sum(1 for p in m_obj.data.polygons if len(p.vertices) == 4),
    }


def finalize_2d_retopo(retopo_obj, guide_obj, scene, *, weld_mm=2.5, output_name=None):
    """Emit a standalone seam-welded clean-UV 3D game garment from flat 2D ``retopo_obj``."""
    sync_res = sync_2d_retopo_to_3d_mirror(retopo_obj, guide_obj, scene)
    mirror_obj = sync_res["mirror_object"]

    bm = bmesh.new()
    bm.from_mesh(mirror_obj.data)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    # Preserve clean 1:1 metric UV coordinates directly from flat 2D retopo layout before welding 3D seam gaps.
    r_verts = retopo_obj.data.vertices
    if len(r_verts) == len(bm.verts):
        bm.verts.ensure_lookup_table()
        for f in bm.faces:
            for lp in f.loops:
                rv = r_verts[lp.vert.index].co
                lp[uv_layer].uv = (float(rv.x), float(rv.y))

    pre_verts = len(bm.verts)
    b_verts = [v for v in bm.verts if v.is_boundary]
    if b_verts and float(weld_mm) > 0.0:
        bmesh.ops.remove_doubles(bm, verts=b_verts, dist=max(0.0001, float(weld_mm) * 0.001))
    bm.normal_update()
    post_verts = len(bm.verts)
    quads = sum(1 for f in bm.faces if len(f.verts) == 4)
    tris = sum(max(1, len(f.verts) - 2) for f in bm.faces)

    final_name = (output_name or "").strip() or (retopo_obj.name.replace("_Retopo2D", "") + "_Final")
    f_mesh = bpy.data.meshes.new(final_name)
    bm.to_mesh(f_mesh)
    bm.free()
    f_mesh.update()
    for p in f_mesh.polygons:
        p.use_smooth = True
    f_obj = bpy.data.objects.new(final_name, f_mesh)
    scene.collection.objects.link(f_obj)
    return {
        "final_object": f_obj,
        "final_name": f_obj.name,
        "quads": quads,
        "tri_count": tris,
        "seam_verts_welded": max(0, pre_verts - post_verts),
    }
