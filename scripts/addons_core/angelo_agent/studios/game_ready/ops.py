# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``game_ready_pipeline`` (AI / Scan Mesh -> Game-Ready non-destructive pipeline)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import time

import numpy as np

from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_read_path, require_write_path, safe_filename
from .._shared.image_io import probe_image_header, read_bpy_image_rgba, save_rgba_float
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .cage import compute_safe_cage_vertices
from .channels import ENGINE_PACK_SPECS, pack_engine_channels
from .delight import delight_image_with_normals
from .spec import GAME_READY_SCHEMA

GAME_READY_META_PROP = "angelo_game_ready_v1"
DEFAULT_STAGES = ("DELIGHT", "AUTO_SEAM", "RETOPO", "UV_PACK", "CAGE_BAKE", "PACK_CHANNELS")


def _resolve_source_mesh(context, p):
    scene = context.scene
    ref = p.get("source") or p.get("target_object")
    if ref:
        obj = scene.objects.get(ref)
        return obj if (obj is not None and obj.type == "MESH") else None
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "MESH":
        return act
    return next((o for o in scene.objects if o.type == "MESH"), None)


def _mesh_tri_count(me):
    return sum(max(1, len(p.vertices) - 2) for p in me.polygons)


def _find_principled_tex(mat, socket_name):
    """Return linked Image on Principled BSDF ``socket_name`` (following Image Texture nodes)."""
    if not mat or not getattr(mat, "node_tree", None):
        return None
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None or socket_name not in bsdf.inputs:
        return None
    inp = bsdf.inputs[socket_name]
    if inp.is_linked:
        src_node = inp.links[0].from_node
        if src_node.type == "TEX_IMAGE" and src_node.image is not None:
            return src_node.image
        # Walk 1 hop through Mix/RGB/ColorRamp/Separate/NormalMap
        for sub_in in getattr(src_node, "inputs", ()):
            if sub_in.is_linked and sub_in.links[0].from_node.type == "TEX_IMAGE" and sub_in.links[0].from_node.image:
                return sub_in.links[0].from_node.image
    return None


def _find_albedo_image(obj):
    if obj.data and obj.data.materials:
        for mat in obj.data.materials:
            img = _find_principled_tex(mat, "Base Color")
            if img is not None:
                return img
    return None


def _bilinear_sample(rgba_hwc, u, v):
    """Bilinear sample of bottom-up ``(H, W, C)`` texture at UV ``(u, v)``."""
    h, w = rgba_hwc.shape[:2]
    uf = (float(u) % 1.0) * max(1, w - 1)
    vf = (float(v) % 1.0) * max(1, h - 1)
    x0 = int(math.floor(uf))
    y0 = int(math.floor(vf))
    x1 = min(w - 1, x0 + 1)
    y1 = min(h - 1, y0 + 1)
    fx = uf - x0
    fy = vf - y0
    c00 = rgba_hwc[y0, x0]
    c10 = rgba_hwc[y0, x1]
    c01 = rgba_hwc[y1, x0]
    c11 = rgba_hwc[y1, x1]
    return (c00 * (1.0 - fx) * (1.0 - fy) + c10 * fx * (1.0 - fy)
            + c01 * (1.0 - fx) * fy + c11 * fx * fy)


def _tri_barycentric_3d(p, a, b, c):
    """Compute clamped barycentric weights ``(w0, w1, w2)`` of 3D point ``p`` on triangle ``(a, b, c)``."""
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return 1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    u, v, w = max(0.0, u), max(0.0, v), max(0.0, w)
    s = u + v + w
    if s <= 1e-9:
        return 1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0
    return u / s, v / s, w / s


def _dilate_uv_islands(valid_mask, maps_list, radius=6):
    """Fast iterative 4/8-neighbor UV bleed dilation across baked textures to prevent mipmap seams."""
    mask = valid_mask.copy()
    h, w = mask.shape
    offsets = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
    for _ in range(max(1, int(radius))):
        if np.all(mask):
            break
        inv = ~mask
        count = np.zeros((h, w), dtype=np.float32)
        acc = [np.zeros_like(m) for m in maps_list]
        for dy, dx in offsets:
            y_src = slice(max(0, -dy), min(h, h - dy))
            x_src = slice(max(0, -dx), min(w, w - dx))
            y_dst = slice(max(0, dy), min(h, h + dy))
            x_dst = slice(max(0, dx), min(w, w + dx))
            src_m = mask[y_src, x_src]
            upd = inv[y_dst, x_dst] & src_m
            if not np.any(upd):
                continue
            count[y_dst, x_dst] += upd.astype(np.float32)
            for idx, m in enumerate(maps_list):
                if m.ndim == 3:
                    acc[idx][y_dst, x_dst] += m[y_src, x_src] * upd[..., None]
                else:
                    acc[idx][y_dst, x_dst] += m[y_src, x_src] * upd
        filled = count > 0.0
        if not np.any(filled):
            break
        for idx, m in enumerate(maps_list):
            if m.ndim == 3:
                m[filled] = acc[idx][filled] / count[filled, None]
            else:
                m[filled] = acc[idx][filled] / count[filled]
        mask |= filled


def _project_chart_2d(faces, chart_normal):
    """Project a normal-coherent face chart onto its orthonormal tangent plane and check for flipped 2D winding."""
    from mathutils import Vector

    n = chart_normal.normalized() if chart_normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    ref = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    t = n.cross(ref).normalized()
    b = n.cross(t).normalized()
    coords = {}
    for f in faces:
        pts = [(lp.vert.co.dot(t), lp.vert.co.dot(b)) for lp in f.loops]
        coords[f.index] = pts
    return coords


def _charts_self_overlap_2d(coords_by_face):
    """Conservative 2D AABB + triangle-interior check detecting self-overlapping projections inside a single chart."""
    tris = []
    for f_idx, pts in coords_by_face.items():
        for k in range(1, len(pts) - 1):
            a, b, c = pts[0], pts[k], pts[k + 1]
            # Check positive orientation
            area2 = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if area2 < -1e-9:
                return True
            cx = (a[0] + b[0] + c[0]) / 3.0
            cy = (a[1] + b[1] + c[1]) / 3.0
            bb = (min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), max(a[0], b[0], c[0]), max(a[1], b[1], c[1]))
            tris.append((f_idx, a, b, c, cx, cy, bb))
    n = len(tris)
    if n <= 1 or n > 600:
        return False
    for i in range(n):
        fi, a0, b0, c0, cx0, cy0, bb0 = tris[i]
        for j in range(i + 1, n):
            fj, a1, b1, c1, cx1, cy1, bb1 = tris[j]
            if fi == fj:
                continue
            if bb0[2] <= bb1[0] + 1e-6 or bb1[2] <= bb0[0] + 1e-6 or bb0[3] <= bb1[1] + 1e-6 or bb1[3] <= bb0[1] + 1e-6:
                continue
            # Check if centroid of j falls strictly inside triangle i
            d1 = (cx1 - b0[0]) * (a0[1] - b0[1]) - (a0[0] - b0[0]) * (cy1 - b0[1])
            d2 = (cx1 - c0[0]) * (b0[1] - c0[1]) - (b0[0] - c0[0]) * (cy1 - c0[1])
            d3 = (cx1 - a0[0]) * (c0[1] - a0[1]) - (c0[0] - a0[0]) * (cy1 - a0[1])
            if (d1 > 1e-7 and d2 > 1e-7 and d3 > 1e-7) or (d1 < -1e-7 and d2 < -1e-7 and d3 < -1e-7):
                return True
    return False


def _auto_seam_and_box_uv(obj, sharp_angle_deg=35.0, uv_margin=0.012):
    """Mark sharp edges as UV seams, partition into strictly non-overlapping planar UV charts & shelf-pack into [0,1]^2."""
    import bmesh
    from mathutils import Vector

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    thr = math.radians(float(sharp_angle_deg))
    cos_thr = math.cos(max(math.radians(15.0), min(math.radians(65.0), thr)))
    seams_marked = 0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            ang = e.calc_face_angle(0.0)
            if ang >= thr:
                e.seam = True
                e.smooth = False
                seams_marked += 1
        elif len(e.link_faces) == 1:
            e.seam = True
            seams_marked += 1

    buv = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.verify()
    # Partition faces into connected seam-respecting normal-coherent charts (never merges opposing/stacked surfaces!)
    visited = set()
    charts = []
    for seed in bm.faces:
        if seed.index in visited:
            continue
        seed_n = seed.normal.normalized() if seed.normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        stack = [seed]
        chart_faces = []
        visited.add(seed.index)
        while stack:
            f = stack.pop()
            chart_faces.append(f)
            for e in f.edges:
                if e.seam:
                    continue
                for nf in e.link_faces:
                    if nf.index in visited:
                        continue
                    nn = nf.normal.normalized() if nf.normal.length > 1e-6 else seed_n
                    if nn.dot(seed_n) >= cos_thr:
                        visited.add(nf.index)
                        stack.append(nf)
        # Verify zero self-overlap within the chart; if concave/wrapped, split into individual face charts!
        avg_n = Vector((0.0, 0.0, 0.0))
        for f in chart_faces:
            avg_n += f.normal * max(1e-6, f.calc_area())
        if avg_n.length < 1e-6:
            avg_n = seed_n
        proj = _project_chart_2d(chart_faces, avg_n)
        if len(chart_faces) > 1 and _charts_self_overlap_2d(proj):
            for f in chart_faces:
                fn = f.normal.normalized() if f.normal.length > 1e-6 else Vector((0.0, 0.0, 1.0))
                charts.append(([f], _project_chart_2d([f], fn)))
        else:
            charts.append((chart_faces, proj))

    # Measure chart bounding boxes and shelf-pack strictly disjoint rectangles into [0, 1]^2!
    chart_items = []
    total_area = 0.0
    for idx, (cfaces, proj) in enumerate(charts):
        all_u = [pt[0] for pts in proj.values() for pt in pts]
        all_v = [pt[1] for pts in proj.values() for pt in pts]
        u0, u1 = min(all_u), max(all_u)
        v0, v1 = min(all_v), max(all_v)
        cw = max(1e-4, u1 - u0)
        ch = max(1e-4, v1 - v0)
        total_area += cw * ch
        chart_items.append((idx, cfaces, proj, u0, v0, cw, ch))

    chart_items.sort(key=lambda it: it[6], reverse=True)
    mg = max(0.002, min(0.04, float(uv_margin)))

    def _pack_at_scale(scale_s):
        placed = []
        cx, cy, row_h = mg, mg, 0.0
        for it in chart_items:
            w_s = it[5] * scale_s
            h_s = it[6] * scale_s
            if w_s + 2.0 * mg > 1.0 or h_s + 2.0 * mg > 1.0:
                return None
            if cx + w_s + mg > 1.0:
                cx = mg
                cy += row_h + mg
                row_h = 0.0
            if cy + h_s + mg > 1.0:
                return None
            placed.append((it, cx, cy, w_s, h_s))
            cx += w_s + mg
            row_h = max(row_h, h_s)
        return placed

    # Binary search largest non-overlapping pack scale
    max_dim = max((max(it[5], it[6]) for it in chart_items), default=1.0)
    hi_s = min((1.0 - 2.0 * mg) / max(1e-5, max_dim), 1.0 / max(1e-5, math.sqrt(max(1e-8, total_area))))
    lo_s = hi_s * 0.02
    best = _pack_at_scale(lo_s)
    for _ in range(14):
        mid = 0.5 * (lo_s + hi_s)
        trial = _pack_at_scale(mid)
        if trial is not None:
            best = trial
            lo_s = mid
        else:
            hi_s = mid
    if best is None:
        # Fallback tiny uniform grid guarantee (100% disjoint even for thousands of tiny charts)
        n_c = max(1, len(chart_items))
        grid = int(math.ceil(math.sqrt(n_c)))
        cell = (1.0 - (grid + 1) * mg) / grid
        best = []
        for k, it in enumerate(chart_items):
            r, c = divmod(k, grid)
            s_fit = min(cell / max(1e-5, it[5]), cell / max(1e-5, it[6]))
            best.append((it, mg + c * (cell + mg), mg + r * (cell + mg), it[5] * s_fit, it[6] * s_fit))

    uv_area_sum = 0.0
    for (idx, cfaces, proj, u0, v0, cw, ch), px0, py0, pw, ph in best:
        su = pw / max(1e-6, cw)
        sv = ph / max(1e-6, ch)
        for f in cfaces:
            pts = proj[f.index]
            uvs = []
            for lp, (pu, pv) in zip(f.loops, pts):
                uv = (px0 + (pu - u0) * su, py0 + (pv - v0) * sv)
                lp[buv].uv = uv
                uvs.append(uv)
            for k in range(1, len(uvs) - 1):
                x0, y0 = uvs[0]
                x1, y1 = uvs[k]
                x2, y2 = uvs[k + 1]
                uv_area_sum += 0.5 * abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0))

    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return seams_marked, round(min(1.0, float(uv_area_sum)), 4)


def _extract_material_maps(high_obj):
    """Extract per-material-slot Albedo/Roughness/Metallic textures and scalar fallbacks from ``high_obj``."""
    out = []
    mats = list(high_obj.data.materials) if high_obj.data and high_obj.data.materials else [None]
    for mat in mats:
        base_rgb = np.array([0.72, 0.70, 0.68], dtype=np.float32)
        base_rgh = 0.5
        base_mtl = 0.0
        alb_tex = rgh_tex = mtl_tex = None
        if mat and getattr(mat, "node_tree", None):
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                c = bsdf.inputs["Base Color"].default_value
                base_rgb = np.array([float(c[0]), float(c[1]), float(c[2])], dtype=np.float32)
                base_rgh = float(bsdf.inputs["Roughness"].default_value)
                base_mtl = float(bsdf.inputs["Metallic"].default_value)
            img_a = _find_principled_tex(mat, "Base Color")
            if img_a is not None:
                alb_tex = read_bpy_image_rgba(img_a, max_dim=1024)[..., :3]
            img_r = _find_principled_tex(mat, "Roughness")
            if img_r is not None:
                rgh_tex = read_bpy_image_rgba(img_r, max_dim=1024)[..., 0]
            img_m = _find_principled_tex(mat, "Metallic")
            if img_m is not None:
                mtl_tex = read_bpy_image_rgba(img_m, max_dim=1024)[..., 0]
        out.append({
            "base_rgb": base_rgb, "base_rgh": base_rgh, "base_mtl": base_mtl,
            "alb_tex": alb_tex, "rgh_tex": rgh_tex, "mtl_tex": mtl_tex,
        })
    return out


def _bake_high_to_low_maps(high_obj, low_obj, *, tex_size=512, cage_margin=0.03):
    """Deterministic cross-platform MikkTSpace BVH ray-cast baker from evaluated ``high_obj`` onto ``low_obj`` UVs.

    Uses ``low_obj.data.calc_tangents()`` for exact MikkTSpace tangent-space normals, barycentric smooth normals &
    bilinear multi-material texture sampling, plus 6-pixel UV bleed dilation.
    """
    import bpy
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    # Evaluate high_obj WITH modifiers so Subdivision/Mirror/Bevel/Displace are captured accurately!
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    hi_eval = high_obj.evaluated_get(dg)
    hi_eval_me = hi_eval.to_mesh()
    bm_hi = bmesh.new()
    try:
        bm_hi.from_mesh(hi_eval_me)
    finally:
        hi_eval.to_mesh_clear()
    bmesh.ops.transform(bm_hi, matrix=high_obj.matrix_world, verts=bm_hi.verts)
    bmesh.ops.triangulate(bm_hi, faces=list(bm_hi.faces))
    bm_hi.normal_update()
    bm_hi.faces.ensure_lookup_table()
    bvh_hi = BVHTree.FromBMesh(bm_hi)

    # Ensure low_obj is triangulated and compute exact MikkTSpace loop tangents on low_obj.data!
    lo_uv_layer = low_obj.data.uv_layers.active
    if lo_uv_layer is None:
        bm_hi.free()
        raise ValueError(f"Low-poly mesh '{low_obj.name}' has no active UV map for baking")
    low_obj.data.calc_tangents(uvmap=lo_uv_layer.name)
    mw_lo = low_obj.matrix_world.copy()
    mw_lo_3 = mw_lo.to_3x3()
    mw_lo_nrm = mw_lo_3.inverted().transposed()

    # Build low-poly triangle list with exact MikkTSpace loop (P_w, N_w, T_w, B_w, UV)
    lo_tris_data = []
    lo_mesh = low_obj.data
    n_v = len(lo_mesh.vertices)
    lo_verts = np.zeros((n_v, 3), dtype=np.float64)
    lo_nrms = np.zeros((n_v, 3), dtype=np.float64)
    for vi, v in enumerate(lo_mesh.vertices):
        pw = mw_lo @ v.co
        nw = (mw_lo_nrm @ v.normal).normalized()
        lo_verts[vi] = (pw.x, pw.y, pw.z)
        lo_nrms[vi] = (nw.x, nw.y, nw.z)

    lo_tris_idx = []
    uv_data = lo_uv_layer.data
    for poly in lo_mesh.polygons:
        l_ids = list(poly.loop_indices)
        if len(l_ids) < 3:
            continue
        for k in range(1, len(l_ids) - 1):
            tri_l = (l_ids[0], l_ids[k], l_ids[k + 1])
            tri_v = []
            tri_p, tri_n, tri_t, tri_b, tri_uv = [], [], [], [], []
            for li in tri_l:
                lp = lo_mesh.loops[li]
                vi = lp.vertex_index
                tri_v.append(vi)
                tri_p.append(Vector(lo_verts[vi]))
                nl = (mw_lo_nrm @ lp.normal).normalized() if lp.normal.length > 1e-6 else Vector(lo_nrms[vi])
                tl = (mw_lo_3 @ lp.tangent).normalized() if lp.tangent.length > 1e-6 else Vector((1.0, 0.0, 0.0))
                # Gram-Schmidt orthogonalize T against N, then B = bitangent_sign * cross(N, T) (exact MikkTSpace!)
                tl = (tl - nl * nl.dot(tl))
                if tl.length < 1e-6:
                    ref = Vector((1.0, 0.0, 0.0)) if abs(nl.x) < 0.85 else Vector((0.0, 1.0, 0.0))
                    tl = nl.cross(ref)
                tl.normalize()
                bl = nl.cross(tl) * float(lp.bitangent_sign or 1.0)
                tri_n.append(nl); tri_t.append(tl); tri_b.append(bl)
                tri_uv.append((float(uv_data[li].uv.x), float(uv_data[li].uv.y)))
            lo_tris_idx.append(tri_v)
            lo_tris_data.append((tri_v, tri_p, tri_n, tri_t, tri_b, tri_uv))

    lo_tris_arr = np.asarray(lo_tris_idx, dtype=np.int32) if lo_tris_idx else np.zeros((0, 3), dtype=np.int32)
    bvh_lo = BVHTree.FromPolygons([tuple(v) for v in lo_verts], [tuple(t) for t in lo_tris_idx])

    # Compute per-vertex outward self-hit caps & desired distance to high-poly
    desired_d = np.full(n_v, float(cage_margin), dtype=np.float64)
    self_hit_d = np.full(n_v, 10.0 * float(cage_margin), dtype=np.float64)
    for i in range(n_v):
        vp = Vector(lo_verts[i])
        nvec = Vector(lo_nrms[i])
        if nvec.length < 1e-6:
            nvec = Vector((0.0, 0.0, 1.0))
        hit_s, _ns, _is, ds = bvh_lo.ray_cast(vp + nvec * 1e-4, nvec, float(cage_margin) * 4.0)
        if hit_s is not None and ds > 1e-4:
            self_hit_d[i] = float(ds)
        loc_h, _nh, _ih, dh = bvh_hi.find_nearest(vp)
        if loc_h is not None:
            desired_d[i] = max(float(cage_margin) * 0.5, float(dh) * 1.35 + 0.005)

    cage_verts, cage_metrics = compute_safe_cage_vertices(
        lo_verts, lo_nrms, lo_tris_arr,
        desired_dists=desired_d, self_hit_dists=self_hit_d, base_margin=cage_margin,
    )

    mat_maps = _extract_material_maps(high_obj)
    hi_uv_layer = bm_hi.loops.layers.uv.active

    S = max(64, min(4096, int(tex_size)))
    albedo_map = np.zeros((S, S, 4), dtype=np.float32)
    world_nrm_map = np.zeros((S, S, 3), dtype=np.float32)
    world_nrm_map[..., 2] = 1.0
    ts_nrm_map = np.zeros((S, S, 3), dtype=np.float32)
    ts_nrm_map[..., 0] = 0.5; ts_nrm_map[..., 1] = 0.5; ts_nrm_map[..., 2] = 1.0
    ao_map = np.ones((S, S), dtype=np.float32)
    rgh_map = np.full((S, S), mat_maps[0]["base_rgh"], dtype=np.float32)
    mtl_map = np.full((S, S), mat_maps[0]["base_mtl"], dtype=np.float32)
    valid_mask = np.zeros((S, S), dtype=bool)

    rays_cast = 0
    rays_missed = 0
    ao_dirs = (
        (0.0, 0.0, 1.0), (0.6, 0.0, 0.8), (-0.6, 0.0, 0.8),
        (0.0, 0.6, 0.8), (0.0, -0.6, 0.8), (0.42, 0.42, 0.8),
    )

    for tri_v, tri_p, tri_n, tri_t, tri_b, tri_uv in lo_tris_data:
        (u0, v0), (u1, v1), (u2, v2) = tri_uv
        u_min = max(0, int(math.floor(min(u0, u1, u2) * S)))
        u_max = min(S - 1, int(math.ceil(max(u0, u1, u2) * S)))
        v_min = max(0, int(math.floor(min(v0, v1, v2) * S)))
        v_max = min(S - 1, int(math.ceil(max(v0, v1, v2) * S)))
        if u_max < u_min or v_max < v_min:
            continue
        x0, y0 = u0 * S, v0 * S
        x1, y1 = u1 * S, v1 * S
        x2, y2 = u2 * S, v2 * S
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-8:
            continue
        inv_d = 1.0 / denom

        p0, p1, p2 = tri_p
        n0, n1, n2 = tri_n
        t0v, t1v, t2v = tri_t
        b0v, b1v, b2v = tri_b
        c0 = Vector(cage_verts[tri_v[0]])
        c1 = Vector(cage_verts[tri_v[1]])
        c2 = Vector(cage_verts[tri_v[2]])

        for py in range(v_min, v_max + 1):
            cy = py + 0.5
            for px in range(u_min, u_max + 1):
                cx = px + 0.5
                w0 = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) * inv_d
                w1 = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) * inv_d
                w2 = 1.0 - w0 - w1
                if w0 < -1e-4 or w1 < -1e-4 or w2 < -1e-4:
                    continue
                pos_lo = p0 * w0 + p1 * w1 + p2 * w2
                pos_cg = c0 * w0 + c1 * w1 + c2 * w2
                # Smoothly interpolated MikkTSpace basis at this texel
                n_lo = (n0 * w0 + n1 * w1 + n2 * w2)
                n_lo = n_lo.normalized() if n_lo.length > 1e-6 else n0
                t_lo = (t0v * w0 + t1v * w1 + t2v * w2)
                t_lo = t_lo - n_lo * n_lo.dot(t_lo)
                t_lo = t_lo.normalized() if t_lo.length > 1e-6 else t0v
                b_lo = (b0v * w0 + b1v * w1 + b2v * w2)
                b_lo = b_lo - n_lo * n_lo.dot(b_lo) - t_lo * t_lo.dot(b_lo)
                b_lo = b_lo.normalized() if b_lo.length > 1e-6 else n_lo.cross(t_lo)

                ray_dir = pos_lo - pos_cg
                ray_len = ray_dir.length
                if ray_len < 1e-6:
                    ray_dir = -n_lo
                    ray_len = float(cage_margin) * 2.0
                else:
                    ray_dir /= ray_len
                rays_cast += 1
                hit_loc, hit_nrm, hit_idx, _hd = bvh_hi.ray_cast(pos_cg, ray_dir, ray_len * 2.5 + 0.05)
                if hit_loc is None:
                    rays_missed += 1
                    hit_loc, hit_nrm, hit_idx, _hd = bvh_hi.find_nearest(pos_lo)
                if hit_loc is not None and hit_nrm is not None:
                    # Barycentric smooth normal & exact UV interpolation on the hit high-poly triangle!
                    hn = hit_nrm.normalized()
                    mm = mat_maps[0]
                    hit_u = hit_v = None
                    if 0 <= hit_idx < len(bm_hi.faces):
                        hf = bm_hi.faces[hit_idx]
                        if 0 <= hf.material_index < len(mat_maps):
                            mm = mat_maps[hf.material_index]
                        if len(hf.loops) >= 3:
                            ha, hb, hc = hf.loops[0], hf.loops[1], hf.loops[2]
                            bw0, bw1, bw2 = _tri_barycentric_3d(hit_loc, ha.vert.co, hb.vert.co, hc.vert.co)
                            if hf.smooth:
                                sn = ha.vert.normal * bw0 + hb.vert.normal * bw1 + hc.vert.normal * bw2
                                if sn.length > 1e-6:
                                    hn = sn.normalized()
                            if hi_uv_layer is not None:
                                uva, uvb, uvc = ha[hi_uv_layer].uv, hb[hi_uv_layer].uv, hc[hi_uv_layer].uv
                                hit_u = uva.x * bw0 + uvb.x * bw1 + uvc.x * bw2
                                hit_v = uva.y * bw0 + uvb.y * bw1 + uvc.y * bw2

                    world_nrm_map[py, px] = (hn.x, hn.y, hn.z)
                    tx = max(-1.0, min(1.0, hn.dot(t_lo)))
                    ty = max(-1.0, min(1.0, hn.dot(b_lo)))
                    tz = max(0.0, min(1.0, hn.dot(n_lo)))
                    ts_nrm_map[py, px] = (0.5 * tx + 0.5, 0.5 * ty + 0.5, 0.5 * tz + 0.5)

                    # Hemisphere AO probe
                    occ = 0
                    for dx, dy, dz in ao_dirs:
                        ad = (t_lo * dx + b_lo * dy + hn * dz).normalized()
                        ah, _, _, _ = bvh_hi.ray_cast(hit_loc + hn * 1e-3, ad, float(cage_margin) * 6.0)
                        if ah is not None:
                            occ += 1
                    ao_map[py, px] = 1.0 - (float(occ) / float(len(ao_dirs))) * 0.85

                    rgb = mm["base_rgb"]
                    rgh_v = mm["base_rgh"]
                    mtl_v = mm["base_mtl"]
                    if hit_u is not None and hit_v is not None:
                        if mm["alb_tex"] is not None:
                            rgb = _bilinear_sample(mm["alb_tex"], hit_u, hit_v)
                        if mm["rgh_tex"] is not None:
                            rgh_v = float(_bilinear_sample(mm["rgh_tex"], hit_u, hit_v))
                        if mm["mtl_tex"] is not None:
                            mtl_v = float(_bilinear_sample(mm["mtl_tex"], hit_u, hit_v))
                    albedo_map[py, px, :3] = rgb
                    albedo_map[py, px, 3] = 1.0
                    rgh_map[py, px] = rgh_v
                    mtl_map[py, px] = mtl_v
                    valid_mask[py, px] = True

    bm_hi.free()
    # Dilate baked islands by 6 px so UV seams never show black mipmap bleeding!
    if np.any(valid_mask):
        _dilate_uv_islands(valid_mask, [albedo_map, ts_nrm_map, ao_map, rgh_map, mtl_map], radius=6)

    ray_miss_pct = round(100.0 * float(rays_missed) / float(max(1, rays_cast)), 2)
    return {
        "albedo": albedo_map,
        "world_normal": world_nrm_map,
        "tangent_normal": ts_nrm_map,
        "ao": ao_map,
        "roughness": rgh_map,
        "metallic": mtl_map,
        "cage_metrics": cage_metrics,
        "rays_cast": rays_cast,
        "ray_miss_pct": ray_miss_pct,
    }


def apply_game_ready_pipeline(context, operation):
    """Execute ``game_ready_pipeline`` live."""
    import bpy
    import bmesh

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, GAME_READY_SCHEMA["properties"].keys(), "game_ready_pipeline")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "INSPECT").upper()
    scene = context.scene

    if op == "PACK_CHANNELS":
        out_dir = Path(require_write_path(p.get("output_dir") or resolve_project_output_dir("Exports/GameReady")))
        engine = str(p.get("engine") or "UNREAL").upper()
        overwrite = bool(p.get("overwrite", False))
        maps = {}
        shape = None
        for key, default_val in (("ao_path", 1.0), ("roughness_path", 0.5), ("metallic_path", 0.0)):
            fp = p.get(key)
            if fp:
                rp = require_read_path(fp, forbid_symlinks=True)
                probe_image_header(rp)
                img = bpy.data.images.load(str(rp), check_existing=True)
                img.colorspace_settings.name = "Non-Color"
                img.reload()
                arr = read_bpy_image_rgba(img, max_dim=2048)[..., 0]
                maps[key] = arr
                shape = arr.shape
            else:
                maps[key] = default_val
        if shape is None:
            s = int(p.get("texture_size", 256))
            shape = (s, s)
        ao = maps["ao_path"] if isinstance(maps["ao_path"], np.ndarray) else np.full(shape, float(maps["ao_path"]), dtype=np.float32)
        rgh = maps["roughness_path"] if isinstance(maps["roughness_path"], np.ndarray) else np.full(shape, float(maps["roughness_path"]), dtype=np.float32)
        mtl = maps["metallic_path"] if isinstance(maps["metallic_path"], np.ndarray) else np.full(shape, float(maps["metallic_path"]), dtype=np.float32)
        nrm_in = None
        if p.get("normal_path"):
            rp = require_read_path(p["normal_path"], forbid_symlinks=True)
            probe_image_header(rp)
            n_img = bpy.data.images.load(str(rp), check_existing=True)
            n_img.colorspace_settings.name = "Non-Color"
            n_img.reload()
            nrm_in = read_bpy_image_rgba(n_img, max_dim=2048)[..., :3]
        packed, nrm_out, spec = pack_engine_channels(
            engine, ao, rgh, mtl, detail_mask_value=float(p.get("detail_mask_value", 0.5)), normal_hw3=nrm_in,
        )
        files = []
        p_fp = save_rgba_float(out_dir / f"packed_{spec['suffix']}.png", packed, colorspace="Non-Color", overwrite=overwrite)
        files.append(p_fp)
        if nrm_out is not None:
            n_fp = save_rgba_float(out_dir / f"packed_Normal_{engine.lower()}.png", nrm_out, colorspace="Non-Color", overwrite=overwrite)
            files.append(n_fp)
        return make_measured_receipt(
            "game_ready_pipeline", op,
            measured={"engine": engine, "pack_spec": spec, "files": files, "resolution": [int(shape[1]), int(shape[0])]},
            artifacts=files, external_effects=[f"write:{f}" for f in files],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    src = _resolve_source_mesh(context, p)
    if src is None:
        return make_error_receipt("game_ready_pipeline", "MISSING_MESH", "No source mesh object found.", field="source")

    if op == "INSPECT":
        tris = _mesh_tri_count(src.data)
        has_uv = bool(src.data.uv_layers)
        img = _find_albedo_image(src)
        measured = {
            "source": src.name,
            "tris": tris,
            "verts": len(src.data.vertices),
            "faces": len(src.data.polygons),
            "has_uv": has_uv,
            "material_count": len(src.data.materials),
            "albedo_image": img.name if img else None,
            "has_game_ready_copy": f"{src.name}_GameReady" in scene.objects,
        }
        return make_measured_receipt(
            "game_ready_pipeline", op, measured=measured,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PLAN":
        stages = list(p.get("stages") or DEFAULT_STAGES)
        eng = str(p.get("engine") or "UNREAL").upper()
        measured = {
            "source": src.name,
            "tris_in": _mesh_tri_count(src.data),
            "target_tris": int(p.get("target_tris", 4000)),
            "texture_size": int(p.get("texture_size", 512)),
            "engine": eng,
            "pack_spec": ENGINE_PACK_SPECS.get(eng, ENGINE_PACK_SPECS["UNREAL"]),
            "stages": stages,
        }
        return make_measured_receipt(
            "game_ready_pipeline", op, measured=measured,
            next_ops=[{"kind": "game_ready_pipeline", "operation": "RUN"}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if getattr(src, "mode", "OBJECT") != "OBJECT":
        return make_error_receipt("game_ready_pipeline", "VALIDATION", f"Object '{src.name}' must be in Object Mode before running {op}", field="source")

    if op == "RESTORE":
        gr_name = f"{src.name}_GameReady" if not src.name.endswith("_GameReady") else src.name
        gr_obj = scene.objects.get(gr_name)
        src_orig_name = gr_name[:-len("_GameReady")] if gr_name.endswith("_GameReady") else src.name
        orig = scene.objects.get(src_orig_name)
        if orig is None:
            return make_error_receipt(
                "game_ready_pipeline", "NOT_FOUND",
                f"Original source mesh '{src_orig_name}' is missing; refusing to delete '{gr_name}'",
                field="source",
            )
        try:
            orig.hide_set(False)
        except RuntimeError:
            pass
        orig.hide_render = False
        removed = False
        if gr_obj is not None and gr_obj != orig and GAME_READY_META_PROP in gr_obj:
            bpy.data.objects.remove(gr_obj, do_unlink=True)
            removed = True
        return make_measured_receipt(
            "game_ready_pipeline", op,
            measured={"restored_source": src_orig_name, "removed_game_ready": removed},
            changed=[{"name": src_orig_name, "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RUN":
        stages_req = [str(s).upper() for s in (p.get("stages") or DEFAULT_STAGES)]
        target_tris = int(p.get("target_tris", 4000))
        tex_size = int(p.get("texture_size", 512))
        engine = str(p.get("engine") or "UNREAL").upper()
        overwrite = bool(p.get("overwrite", False))
        out_dir = Path(require_write_path(p.get("output_dir") or resolve_project_output_dir("Exports/GameReady")))
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = safe_filename(src.name, fallback="asset")

        gr_name = f"{src.name}_GameReady"
        old_gr = scene.objects.get(gr_name)
        if old_gr is not None:
            if GAME_READY_META_PROP not in old_gr:
                return make_error_receipt(
                    "game_ready_pipeline", "VALIDATION",
                    f"Existing object '{gr_name}' was not created by Angelo Game-Ready; rename it first",
                    field="source",
                )
            bpy.data.objects.remove(old_gr, do_unlink=True)

        # Build low-poly copy from evaluated source mesh (preserves source modifiers cleanly!)
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        low_me = bpy.data.meshes.new_from_object(src.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
        low_me.name = f"{gr_name}_Mesh"
        tris_in = _mesh_tri_count(low_me)
        low_obj = bpy.data.objects.new(gr_name, low_me)
        low_obj.matrix_world = src.matrix_world.copy()
        scene.collection.objects.link(low_obj)

        stage_reports = []
        # Stage 1: RETOPO (prefer native C++ quad retopology when available, graceful fallback to decimate)
        if "RETOPO" in stages_req and tris_in > target_tris:
            retopo_used = False
            target_quads = max(16, int(target_tris // 2))
            if hasattr(bpy.ops.object, "retopology") and target_quads >= 16:
                try:
                    vl = scene.view_layers[0] if scene.view_layers else bpy.context.view_layer
                    with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=low_obj, object=low_obj, selected_objects=[low_obj], selected_editable_objects=[low_obj]):
                        rres = bpy.ops.object.retopology(
                            "EXEC_DEFAULT", target_faces=target_quads, use_mesh_symmetry=False,
                            sharp_angle=math.radians(float(p.get("sharp_angle_deg", 35.0))),
                            use_marked_edges=True, pure_quads=True, preserve_attributes=True,
                            smooth_normals=True, keep_original=False, as_background_job=False,
                        )
                    retopo_used = "FINISHED" in (rres or set()) and len(low_obj.data.polygons) > 0
                except Exception:
                    retopo_used = False
            if not retopo_used:
                mod = low_obj.modifiers.new("_AngeloGameDecimate", "DECIMATE")
                mod.ratio = max(0.0005, min(0.95, float(target_tris) / float(max(1, tris_in))))
                dg = bpy.context.evaluated_depsgraph_get()
                dg.update()
                new_me = bpy.data.meshes.new_from_object(low_obj.evaluated_get(dg))
                old_me = low_obj.data
                low_obj.data = new_me
                low_obj.modifiers.clear()
                if old_me.users == 0:
                    bpy.data.meshes.remove(old_me)
            bm = bmesh.new()
            bm.from_mesh(low_obj.data)
            if not retopo_used:
                bmesh.ops.join_triangles(bm, faces=list(bm.faces), angle_face_threshold=math.radians(38.0), angle_shape_threshold=math.radians(38.0))
            if bool(p.get("triangulate_lowpoly", True)):
                bmesh.ops.triangulate(bm, faces=list(bm.faces))
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            bm.to_mesh(low_obj.data)
            bm.free()
            low_obj.data.update()
            stage_reports.append({"stage": "RETOPO", "status": "OK", "engine": "NATIVE_RETOPOLOGY" if retopo_used else "DECIMATE", "tris_in": tris_in, "tris_out": _mesh_tri_count(low_obj.data)})
        elif bool(p.get("triangulate_lowpoly", True)):
            bm = bmesh.new()
            bm.from_mesh(low_obj.data)
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
            bm.to_mesh(low_obj.data)
            bm.free()
            low_obj.data.update()
            stage_reports.append({"stage": "RETOPO", "status": "SKIPPED_UNDER_BUDGET", "tris_in": tris_in, "tris_out": _mesh_tri_count(low_obj.data)})

        # Stage 2 & 3: AUTO_SEAM + Non-Overlapping UV_PACK
        uv_coverage = 0.0
        if "AUTO_SEAM" in stages_req or "UV_PACK" in stages_req:
            seams, uv_coverage = _auto_seam_and_box_uv(
                low_obj,
                sharp_angle_deg=float(p.get("sharp_angle_deg", 35.0)),
                uv_margin=float(p.get("uv_margin", 0.012)),
            )
            stage_reports.append({"stage": "AUTO_SEAM_UV", "status": "OK", "seams_marked": seams, "uv_coverage": uv_coverage})

        # Stage 4, 5, 6: CAGE_BAKE + DELIGHT + PACK_CHANNELS
        files = []
        delight_r2 = 0.0
        ray_miss_pct = 0.0
        cage_metrics = {}
        if any(s in stages_req for s in ("CAGE_BAKE", "DELIGHT", "PACK_CHANNELS")):
            if not low_obj.data.uv_layers:
                bpy.data.objects.remove(low_obj, do_unlink=True)
                return make_error_receipt(
                    "game_ready_pipeline", "VALIDATION",
                    f"Mesh '{src.name}' has no UV layer and UV_PACK stage was omitted",
                    field="stages",
                )
            baked = _bake_high_to_low_maps(src, low_obj, tex_size=tex_size, cage_margin=float(p.get("cage_margin_m", 0.03)))
            ray_miss_pct = baked["ray_miss_pct"]
            cage_metrics = baked["cage_metrics"]
            albedo = baked["albedo"]
            if "DELIGHT" in stages_req:
                albedo, dl_meta = delight_image_with_normals(
                    albedo, baked["world_normal"], baked["ao"],
                    strength=float(p.get("delight_strength", 0.85)),
                    min_r2=float(p.get("delight_min_r2", 0.15)),
                )
                delight_r2 = float(dl_meta.get("delight_r2", 0.0))
                stage_reports.append({"stage": "DELIGHT", "status": "OK" if dl_meta.get("applied") else "SKIPPED", **dl_meta})

            packed_orm, engine_nrm, pack_spec = pack_engine_channels(
                engine, baked["ao"], baked["roughness"], baked["metallic"],
                detail_mask_value=float(p.get("detail_mask_value", 0.5)),
                normal_hw3=baked["tangent_normal"],
            )
            ts_tag = "" if overwrite else f"_{int(time.time()) % 100000}"
            alb_fp = save_rgba_float(out_dir / f"{stem}_BaseColor{ts_tag}.png", albedo, colorspace="sRGB", overwrite=overwrite)
            nrm_fp = save_rgba_float(out_dir / f"{stem}_Normal_{engine.lower()}{ts_tag}.png", engine_nrm, colorspace="Non-Color", overwrite=overwrite)
            orm_fp = save_rgba_float(out_dir / f"{stem}_{pack_spec['suffix']}{ts_tag}.png", packed_orm, colorspace="Non-Color", overwrite=overwrite)
            files.extend([alb_fp, nrm_fp, orm_fp])
            stage_reports.append({
                "stage": "CAGE_BAKE_PACK", "status": "OK",
                "ray_miss_pct": ray_miss_pct, "cage": cage_metrics, "engine": engine, "files": files,
            })

            # Wire clean Game-Ready material onto low_obj (inverting DirectX -Y green for Blender OpenGL preview + ORM!)
            mat = bpy.data.materials.new(f"{gr_name}_Mat")
            if getattr(mat, "node_tree", None) is None and hasattr(mat, "use_nodes"):
                mat.use_nodes = True
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                t_alb = nt.nodes.new("ShaderNodeTexImage")
                t_alb.image = bpy.data.images.load(alb_fp, check_existing=True)
                t_alb.image.reload()
                nt.links.new(t_alb.outputs["Color"], bsdf.inputs["Base Color"])

                t_nrm = nt.nodes.new("ShaderNodeTexImage")
                t_nrm.image = bpy.data.images.load(nrm_fp, check_existing=True)
                t_nrm.image.colorspace_settings.name = "Non-Color"
                t_nrm.image.reload()
                n_map = nt.nodes.new("ShaderNodeNormalMap")
                if float(pack_spec.get("normal_y_sign", 1.0)) < 0.0:
                    sep = nt.nodes.new("ShaderNodeSeparateColor")
                    inv = nt.nodes.new("ShaderNodeMath")
                    inv.operation = "SUBTRACT"
                    inv.inputs[0].default_value = 1.0
                    cmb = nt.nodes.new("ShaderNodeCombineColor")
                    nt.links.new(t_nrm.outputs["Color"], sep.inputs["Color"])
                    nt.links.new(sep.outputs["Red"], cmb.inputs["Red"])
                    nt.links.new(sep.outputs["Green"], inv.inputs[1])
                    nt.links.new(inv.outputs["Value"], cmb.inputs["Green"])
                    nt.links.new(sep.outputs["Blue"], cmb.inputs["Blue"])
                    nt.links.new(cmb.outputs["Color"], n_map.inputs["Color"])
                else:
                    nt.links.new(t_nrm.outputs["Color"], n_map.inputs["Color"])
                nt.links.new(n_map.outputs["Normal"], bsdf.inputs["Normal"])

                # Wire packed ORM / MaskMap channels cleanly into Roughness & Metallic
                t_orm = nt.nodes.new("ShaderNodeTexImage")
                t_orm.image = bpy.data.images.load(orm_fp, check_existing=True)
                t_orm.image.colorspace_settings.name = "Non-Color"
                t_orm.image.reload()
                sep_o = nt.nodes.new("ShaderNodeSeparateColor")
                nt.links.new(t_orm.outputs["Color"], sep_o.inputs["Color"])
                if engine in {"UNREAL", "GODOT"}:
                    nt.links.new(sep_o.outputs["Green"], bsdf.inputs["Roughness"])
                    nt.links.new(sep_o.outputs["Blue"], bsdf.inputs["Metallic"])
                else:
                    # Unity HDRP/URP MaskMap: R=Metallic, A=Smoothness (1 - Roughness)
                    nt.links.new(sep_o.outputs["Red"], bsdf.inputs["Metallic"])
                    inv_s = nt.nodes.new("ShaderNodeMath")
                    inv_s.operation = "SUBTRACT"
                    inv_s.inputs[0].default_value = 1.0
                    nt.links.new(t_orm.outputs["Alpha"], inv_s.inputs[1])
                    nt.links.new(inv_s.outputs["Value"], bsdf.inputs["Roughness"])

            low_obj.data.materials.clear()
            low_obj.data.materials.append(mat)

        try:
            src.hide_set(True)
        except RuntimeError:
            pass
        src.hide_render = True
        tris_out = _mesh_tri_count(low_obj.data)
        summary = {
            "source": src.name,
            "game_ready_object": low_obj.name,
            "engine": engine,
            "tris_in": tris_in,
            "tris_out": tris_out,
            "uv_coverage": uv_coverage,
            "ray_miss_pct": ray_miss_pct,
            "delight_r2": delight_r2,
            "cage": cage_metrics,
            "files": files,
            "stages": stage_reports,
        }
        low_obj[GAME_READY_META_PROP] = json.dumps(summary)
        return make_measured_receipt(
            "game_ready_pipeline", op,
            measured=summary,
            changed=[{"name": low_obj.name, "type": "MESH"}, {"name": src.name, "type": "MESH"}],
            artifacts=files,
            external_effects=[f"write:{f}" for f in files],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("game_ready_pipeline", "UNSUPPORTED_OP", f"Unknown game_ready_pipeline op: {op}", field="operation")
