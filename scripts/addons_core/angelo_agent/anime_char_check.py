# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quantitative deterministic read-only QC verifier for Wave 4 anime characters."""

import math

import bmesh
from mathutils import Vector
from mathutils.kdtree import KDTree

from .anime_char_common import build_local_bvh, read_landmarks


def _mesh_topology_metrics(mesh):
    """Compute quad_ratio, manifold edge count, outward normal sanity, and UV coverage."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        n_faces = len(bm.faces)
        n_quads = sum(1 for f in bm.faces if len(f.verts) == 4)
        quad_ratio = (n_quads / n_faces) if n_faces > 0 else 0.0
        non_manifold = sum(1 for e in bm.edges if len(e.link_faces) != 2)
        is_manifold = (n_faces > 0 and non_manifold == 0)
        signed_vol = bm.calc_volume(signed=True) if is_manifold else 0.0
        # Also verify average face normal points outward relative to mesh centroid
        if n_faces > 0:
            center = sum((f.calc_center_median() for f in bm.faces), Vector()) / n_faces
            out_ok_cnt = sum(1 for f in bm.faces if f.normal.dot(f.calc_center_median() - center) > -1e-4)
            outward_ok = (signed_vol > 1e-6) if is_manifold else (out_ok_cnt >= 0.7 * n_faces)
        else:
            outward_ok = False
    finally:
        bm.free()

    uv_ok = False
    if mesh.uv_layers and len(mesh.loops) > 0:
        uv_data = mesh.uv_layers.active.data
        us, vs = [], []
        finite = True
        for item in uv_data:
            u, v = float(item.uv[0]), float(item.uv[1])
            if not (math.isfinite(u) and math.isfinite(v)):
                finite = False
                break
            us.append(u)
            vs.append(v)
        if finite and us:
            in_bounds = (min(us) >= -0.02 and max(us) <= 1.02 and min(vs) >= -0.02 and max(vs) <= 1.02)
            span_u = max(us) - min(us)
            span_v = max(vs) - min(vs)
            uv_ok = in_bounds and span_u > 0.25 and span_v > 0.25
    return quad_ratio, is_manifold, non_manifold, outward_ok, uv_ok


def _face_normal_smoothness(obj, lm):
    """Compute average adjacent-face normal cosine alignment in [0, 1] across the face region."""
    mesh = obj.data
    face_vg = obj.vertex_groups.get('angelo_face')
    face_ids = ({v.index for v in mesh.vertices if any(g.group == face_vg.index and g.weight > 0.5 for g in v.groups)}
                if face_vg is not None else None)
    hc = Vector(lm['head_center'])
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        dots = []
        for e in bm.edges:
            if len(e.link_faces) != 2:
                continue
            if face_ids is not None:
                if e.verts[0].index not in face_ids or e.verts[1].index not in face_ids:
                    continue
            else:
                mid = 0.5 * (e.verts[0].co + e.verts[1].co)
                if mid.y >= hc.y + 0.02 or mid.z < hc.z - float(lm['head_height']) * 0.6:
                    continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            dots.append(0.5 * (1.0 + max(-1.0, min(1.0, f0.normal.dot(f1.normal)))))
    finally:
        bm.free()
    return (sum(dots) / len(dots)) if dots else 1.0


def _points_symmetry_error_mm(left_pts, right_pts):
    """Return bilateral X-mirror symmetry error in mm between ``left_pts`` and ``right_pts``."""
    if not left_pts or not right_pts:
        return 0.0
    mirrored_r = [Vector((-p.x, p.y, p.z)) for p in right_pts]
    kd = KDTree(len(mirrored_r))
    for i, p in enumerate(mirrored_r):
        kd.insert(p, i)
    kd.balance()
    dists = [kd.find(p)[2] for p in left_pts]
    # Also check centroid difference
    c_l = sum(left_pts, Vector()) / len(left_pts)
    c_r = sum(mirrored_r, Vector()) / len(mirrored_r)
    mean_d = sum(dists) / len(dists)
    return max(mean_d, (c_l - c_r).length) * 1000.0


def _measure_eye_symmetry_mm(base_obj, eye_objs):
    """Measure left/right eye symmetry error in mm on attached eye kits or base eye sockets."""
    inv_base = base_obj.matrix_world.inverted()
    if eye_objs:
        max_err = 0.0
        for e_obj in eye_objs:
            if e_obj.type != 'MESH' or not len(e_obj.data.vertices):
                continue
            rel = inv_base @ e_obj.matrix_world
            vg_l = e_obj.vertex_groups.get('eye_l') or e_obj.vertex_groups.get('iris_l')
            vg_r = e_obj.vertex_groups.get('eye_r') or e_obj.vertex_groups.get('iris_r')
            if vg_l is not None and vg_r is not None:
                l_pts = [rel @ v.co for v in e_obj.data.vertices if any(g.group == vg_l.index and g.weight > 0.5 for g in v.groups)]
                r_pts = [rel @ v.co for v in e_obj.data.vertices if any(g.group == vg_r.index and g.weight > 0.5 for g in v.groups)]
            else:
                pts = [rel @ v.co for v in e_obj.data.vertices]
                l_pts = [p for p in pts if p.x > 0.002]
                r_pts = [p for p in pts if p.x < -0.002]
            max_err = max(max_err, _points_symmetry_error_mm(l_pts, r_pts))
        return max_err

    vg_l = base_obj.vertex_groups.get('angelo_eye_socket_l')
    vg_r = base_obj.vertex_groups.get('angelo_eye_socket_r')
    if vg_l is not None and vg_r is not None:
        l_pts = [v.co.copy() for v in base_obj.data.vertices if any(g.group == vg_l.index and g.weight > 0.5 for g in v.groups)]
        r_pts = [v.co.copy() for v in base_obj.data.vertices if any(g.group == vg_r.index and g.weight > 0.5 for g in v.groups)]
        return _points_symmetry_error_mm(l_pts, r_pts)
    return 0.0


def _measure_hair_penetration_mm(base_obj, base_bvh, hair_objs):
    """Measure maximum inward penetration depth (mm) of hair vertices into target head/body."""
    if not hair_objs:
        return 0.0
    inv_base = base_obj.matrix_world.inverted()
    max_pen_m = 0.0
    for h_obj in hair_objs:
        if h_obj.type != 'MESH':
            continue
        rel = inv_base @ h_obj.matrix_world
        for v in h_obj.data.vertices:
            p = rel @ v.co
            loc, norm, _idx, _dist = base_bvh.find_nearest(p)
            if loc is None:
                continue
            signed = (p - loc).dot(norm)
            if signed < -1e-5:
                max_pen_m = max(max_pen_m, -signed)
    return 0.0 if max_pen_m <= 1e-6 else max_pen_m * 1000.0


def _measure_garment_poke_through(base_obj, base_bvh, garment_objs):
    """Measure fraction of garment triangles/faces clipping inside the body (0.0 = zero poke-through)."""
    if not garment_objs:
        return 0.0
    inv_base = base_obj.matrix_world.inverted()
    total_faces = 0
    clipping_faces = 0
    for g_obj in garment_objs:
        if g_obj.type != 'MESH' or not len(g_obj.data.polygons):
            continue
        rel = inv_base @ g_obj.matrix_world
        verts_local = [rel @ v.co for v in g_obj.data.vertices]
        for poly in g_obj.data.polygons:
            total_faces += 1
            pts = [verts_local[vi] for vi in poly.vertices]
            centroid = sum(pts, Vector()) / len(pts)
            clipped = False
            for p in (*pts, centroid):
                loc, norm, _idx, _dist = base_bvh.find_nearest(p)
                if loc is not None and (p - loc).dot(norm) < -1e-4:
                    clipped = True
                    break
            if clipped:
                clipping_faces += 1
    return 0.0 if (total_faces == 0 or clipping_faces == 0) else (clipping_faces / total_faces)


def evaluate_anime_character_check(base_obj, eye_objs=(), hair_objs=(), garment_objs=()):
    """Run quantitative anime character QC across base, eyes, hair & garments and return receipt."""
    lm = read_landmarks(base_obj)
    part = lm.get('part', 'FULL_BODY')
    total_h = float(lm.get('total_height', 1.58))
    head_h = max(float(lm.get('head_height', 0.26)), 1e-4)
    head_to_body = 1.0 if part == 'HEAD_ONLY' else (total_h / head_h)

    quad_ratio, is_manifold, non_manifold, outward_ok, uv_ok = _mesh_topology_metrics(base_obj.data)
    face_smooth = _face_normal_smoothness(base_obj, lm)
    eye_sym_mm = _measure_eye_symmetry_mm(base_obj, eye_objs)

    base_bvh = build_local_bvh(base_obj) if (hair_objs or garment_objs) else None
    hair_pen_mm = _measure_hair_penetration_mm(base_obj, base_bvh, hair_objs) if base_bvh else 0.0
    garment_poke = _measure_garment_poke_through(base_obj, base_bvh, garment_objs) if base_bvh else 0.0

    issues = []
    if part == 'FULL_BODY' and not (2.2 <= head_to_body <= 8.5):
        issues.append(f'head_to_body_ratio {head_to_body:.2f} outside stylized anime bounds [2.2, 8.5]')
    if quad_ratio < 0.95:
        issues.append(f'quad_ratio {quad_ratio:.4f} below required 0.95')
    if not is_manifold:
        issues.append(f'mesh is non-manifold ({non_manifold} non-manifold edges)')
    if not outward_ok:
        issues.append('mesh normals are not consistently outward-facing')
    if not uv_ok:
        issues.append('UVMap is missing, out of [0,1] bounds, or has insufficient coverage')
    if eye_sym_mm >= 0.5:
        issues.append(f'eye_symmetry_error_mm {eye_sym_mm:.3f} >= 0.5 mm')
    if hair_pen_mm > 0.0:
        issues.append(f'hair_face_penetration_mm {hair_pen_mm:.3f} > 0.0 mm')
    if garment_poke > 0.0:
        issues.append(f'garment_poke_through_ratio {garment_poke:.4f} > 0.0')
    if face_smooth < 0.80:
        issues.append(f'face_normal_smoothness {face_smooth:.4f} < 0.80')

    return {
        'head_to_body_ratio': round(head_to_body, 4),
        'quad_ratio': round(quad_ratio, 5),
        'is_manifold': bool(is_manifold),
        'non_manifold_edges': int(non_manifold),
        'outward_normals_ok': bool(outward_ok),
        'uv_coverage_ok': bool(uv_ok),
        'eye_symmetry_error_mm': round(eye_sym_mm, 4),
        'hair_face_penetration_mm': round(hair_pen_mm, 4),
        'garment_poke_through_ratio': round(garment_poke, 5),
        'face_normal_smoothness': round(face_smooth, 5),
        'pass': len(issues) == 0,
        'issues': issues,
    }
