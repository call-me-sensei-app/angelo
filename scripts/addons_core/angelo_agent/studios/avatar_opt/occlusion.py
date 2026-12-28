# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy face-adjacency erosion & Blender BVH hemisphere ray-cast occluded body-face detector."""

from __future__ import annotations

import math
import numpy as np


def erode_face_mask_by_rings(face_mask, face_adj, rings=2):
    """Erode boolean ``face_mask`` by ``rings`` topological face rings so boundaries stay safely visible."""
    mask = np.asarray(face_mask, dtype=bool).copy()
    n = len(mask)
    if n == 0 or int(rings) <= 0:
        return mask
    for _ in range(int(rings)):
        if not np.any(mask):
            break
        nxt = mask.copy()
        for fi in range(n):
            if not mask[fi]:
                continue
            for nb in face_adj[fi]:
                if not mask[nb]:
                    nxt[fi] = False
                    break
        mask = nxt
    return mask


def _is_garment_material_translucent(mat):
    """Exclude alpha/blended/lace garments as occluders so skin underneath stays visible."""
    if mat is None:
        return False
    if str(getattr(mat, "surface_render_method", "DITHERED")).upper() == "BLENDED":
        return True
    name_l = mat.name.lower()
    if any(tok in name_l for tok in ("lace", "sheer", "transparent", "alpha", "glass", "tulle", "mesh_net")):
        return True
    if mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and "Alpha" in bsdf.inputs:
            if bsdf.inputs["Alpha"].is_linked:
                return True
            if float(bsdf.inputs["Alpha"].default_value) < 0.95:
                return True
    return False


def detect_occluded_body_faces(body_obj, garment_objs, *, margin_mm=18.0, hit_threshold=0.85, erode_rings=2):
    """Detect body faces reliably occluded under opaque ``garment_objs`` using outward hemisphere raycasts + ring erosion."""
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    margin_m = max(0.0005, float(margin_mm) * 1e-3)
    # Build merged world-space BVH of opaque garment faces only
    bm_g = bmesh.new()
    excluded_mats = []
    opaque_faces = 0
    for gobj in garment_objs:
        if gobj is None or gobj.type != "MESH" or gobj == body_obj:
            continue
        tmp = bmesh.new()
        tmp.from_mesh(gobj.data)
        bmesh.ops.transform(tmp, matrix=gobj.matrix_world, verts=tmp.verts)
        mats = list(gobj.data.materials)
        keep_faces = []
        for f in tmp.faces:
            mat = mats[f.material_index] if 0 <= f.material_index < len(mats) else None
            if _is_garment_material_translucent(mat):
                if mat is not None and mat.name not in excluded_mats:
                    excluded_mats.append(mat.name)
                continue
            keep_faces.append(f)
        if keep_faces:
            opaque_faces += len(keep_faces)
            vert_map = {}
            for f in keep_faces:
                nv = []
                for v in f.verts:
                    if v.index not in vert_map:
                        vert_map[v.index] = bm_g.verts.new(v.co)
                    nv.append(vert_map[v.index])
                try:
                    bm_g.faces.new(nv)
                except ValueError:
                    pass
        tmp.free()

    n_body_faces = len(body_obj.data.polygons)
    if opaque_faces == 0 or n_body_faces == 0:
        bm_g.free()
        return {
            "occluded_face_indices": [],
            "occluded_vertex_indices": [],
            "total_body_faces": n_body_faces,
            "occluded_face_count": 0,
            "raw_occluded_before_erosion": 0,
            "excluded_translucent_materials": excluded_mats,
        }

    bvh_g = BVHTree.FromBMesh(bm_g)
    bm_g.free()

    bm_b = bmesh.new()
    bm_b.from_mesh(body_obj.data)
    bmesh.ops.transform(bm_b, matrix=body_obj.matrix_world, verts=bm_b.verts)
    bm_b.faces.ensure_lookup_table()
    bm_b.verts.ensure_lookup_table()

    # Build topological face adjacency for safe 2-ring erosion
    face_adj = [set() for _ in range(len(bm_b.faces))]
    for e in bm_b.edges:
        lfs = e.link_faces
        for i in range(len(lfs)):
            for j in range(i + 1, len(lfs)):
                a, b = lfs[i].index, lfs[j].index
                face_adj[a].add(b)
                face_adj[b].add(a)

    # 7 outward hemisphere probe directions (center + 6 tilted 35 deg around normal)
    tilt = math.sin(math.radians(35.0))
    up = math.cos(math.radians(35.0))
    hemi_local = [(0.0, 0.0, 1.0)] + [
        (tilt * math.cos(k * math.pi / 3.0), tilt * math.sin(k * math.pi / 3.0), up)
        for k in range(6)
    ]

    raw_mask = np.zeros(len(bm_b.faces), dtype=bool)
    thr = max(0.4, min(1.0, float(hit_threshold)))
    for f in bm_b.faces:
        fn = f.normal.normalized() if f.normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        ref = Vector((1.0, 0.0, 0.0)) if abs(fn.x) < 0.9 else Vector((0.0, 1.0, 0.0))
        t_vec = fn.cross(ref).normalized()
        b_vec = fn.cross(t_vec).normalized()
        origin = f.calc_center_median() - fn * 0.001
        hits = 0
        for dx, dy, dz in hemi_local:
            rdir = (t_vec * dx + b_vec * dy + fn * dz).normalized()
            loc, _hn, _hi, _dist = bvh_g.ray_cast(origin, rdir, margin_m + 0.002)
            if loc is not None:
                hits += 1
        if (float(hits) / float(len(hemi_local))) >= thr:
            raw_mask[f.index] = True

    eroded = erode_face_mask_by_rings(raw_mask, face_adj, rings=int(erode_rings))
    occ_faces = [int(i) for i in np.nonzero(eroded)[0]]
    # Vertex is strictly hidden only when ALL its linked faces are occluded (prevents holes at cuff borders!)
    occ_face_set = set(occ_faces)
    occ_verts = []
    for v in bm_b.verts:
        lfs = v.link_faces
        if lfs and all(f.index in occ_face_set for f in lfs):
            occ_verts.append(int(v.index))
    bm_b.free()

    return {
        "occluded_face_indices": occ_faces,
        "occluded_vertex_indices": occ_verts,
        "total_body_faces": n_body_faces,
        "occluded_face_count": len(occ_faces),
        "occluded_vertex_count": len(occ_verts),
        "raw_occluded_before_erosion": int(np.sum(raw_mask)),
        "erode_rings": int(erode_rings),
        "excluded_translucent_materials": excluded_mats,
    }
