# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Spline Boolean (PCA planar projection), Parallel-Transport Sweep & Multi-Rail Loft surface builders."""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np


def _fit_plane_basis(pts):
    arr = np.array([(v.x, v.y, v.z) for v in pts], dtype=np.float64)
    origin = arr.mean(axis=0)
    centered = arr - origin
    if len(arr) < 3 or np.linalg.norm(centered) < 1e-8:
        return Vector(origin), Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0))
    _u, _s, vt = np.linalg.svd(centered, full_matrices=False)
    u_ax = Vector(vt[0]).normalized()
    v_ax = Vector(vt[1]).normalized()
    n_ax = u_ax.cross(v_ax).normalized()
    v_ax = n_ax.cross(u_ax).normalized()
    return Vector(origin), u_ax, v_ax, n_ax


def boolean_3d_loops(pts_a, pts_b, op, boolean_2d_fn):
    """Project two arbitrary 3D loops onto their shared best-fit plane, run 2D boolean, lift back to 3D."""
    origin, u_ax, v_ax, _n_ax = _fit_plane_basis(list(pts_a) + list(pts_b))
    poly_a = [((p - origin).dot(u_ax), (p - origin).dot(v_ax)) for p in pts_a]
    poly_b = [((p - origin).dot(u_ax), (p - origin).dot(v_ax)) for p in pts_b]
    loops_2d = boolean_2d_fn(poly_a, poly_b, op)
    out = []
    for ring_2d, cyc in loops_2d:
        ring_3d = [origin + u_ax * p.x + v_ax * p.y for p in ring_2d]
        out.append((ring_3d, cyc))
    return out


def _bishop_frames(path_pts, cyclic=False):
    """Compute twist-free parallel-transport (Bishop) frames (T, N, B) along an arbitrary 3D curve."""
    n = len(path_pts)
    tangents = []
    for i in range(n):
        if cyclic:
            t = path_pts[(i + 1) % n] - path_pts[(i - 1) % n]
        elif i == 0:
            t = path_pts[1] - path_pts[0]
        elif i == n - 1:
            t = path_pts[-1] - path_pts[-2]
        else:
            t = path_pts[i + 1] - path_pts[i - 1]
        tangents.append(t.normalized() if t.length > 1e-8 else Vector((0.0, 0.0, 1.0)))

    ref = Vector((0.0, 0.0, 1.0)) if abs(tangents[0].z) < 0.9 else Vector((1.0, 0.0, 0.0))
    n0 = (ref - tangents[0] * ref.dot(tangents[0])).normalized()
    b0 = tangents[0].cross(n0).normalized()
    frames = [(tangents[0], n0, b0)]
    for i in range(1, n):
        t_prev, n_prev, _b_prev = frames[-1]
        t_cur = tangents[i]
        axis = t_prev.cross(t_cur)
        if axis.length > 1e-7:
            ang = math.acos(max(-1.0, min(1.0, t_prev.dot(t_cur))))
            rot = Matrix.Rotation(ang, 3, axis.normalized())
            n_cur = (rot @ n_prev).normalized()
        else:
            n_cur = n_prev.copy()
        n_cur = (n_cur - t_cur * n_cur.dot(t_cur)).normalized()
        b_cur = t_cur.cross(n_cur).normalized()
        frames.append((t_cur, n_cur, b_cur))
    return frames


def sweep_profile_to_mesh(scene, name, profile_pts, profile_cyc, path_pts, path_cyc,
                          twist_deg=0.0, taper=1.0, cap_ends=True, context=None):
    """Sweep a 2D/3D profile spline along a 3D path using twist-free Bishop frames into a quad mesh."""
    if len(path_pts) < 2 or len(profile_pts) < 2:
        return None
    # Express profile relative to its centroid in XY
    p_ctr = sum(profile_pts, Vector((0, 0, 0))) / len(profile_pts)
    prof_2d = [(p.x - p_ctr.x, p.y - p_ctr.y) for p in profile_pts]
    frames = _bishop_frames(path_pts, cyclic=path_cyc)
    n_path, n_prof = len(path_pts), len(prof_2d)

    bm = bmesh.new()
    rings = []
    for i, (pt, (t_v, n_v, b_v)) in enumerate(zip(path_pts, frames)):
        u = i / float(max(1, n_path - 1))
        sc = 1.0 + (float(taper) - 1.0) * u
        ang = math.radians(float(twist_deg) * u)
        ca, sa = math.cos(ang), math.sin(ang)
        rn = n_v * ca + b_v * sa
        rb = -n_v * sa + b_v * ca
        ring = [bm.verts.new(pt + rn * (px * sc) + rb * (py * sc)) for px, py in prof_2d]
        rings.append(ring)

    u_segs = n_path if path_cyc else n_path - 1
    v_segs = n_prof if profile_cyc else n_prof - 1
    for i in range(u_segs):
        ni = (i + 1) % n_path
        for j in range(v_segs):
            nj = (j + 1) % n_prof
            try:
                bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))
            except ValueError:
                pass
    if cap_ends and not path_cyc and profile_cyc and n_prof >= 3:
        try:
            bm.faces.new(list(reversed(rings[0])))
        except ValueError:
            pass
        try:
            bm.faces.new(rings[-1])
        except ValueError:
            pass

    uv_lay = bm.loops.layers.uv.verify()
    for f in bm.faces:
        f.smooth = True
        for lp in f.loops:
            lp[uv_lay].uv = (lp.vert.co.x * 0.5 + 0.5, lp.vert.co.z * 0.5 + 0.5)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    if context is not None and hasattr(context, "track_id"):
        context.track_id(me)
        context.track_id(ob)
    if context is not None and hasattr(context, "add_object"):
        context.add_object(ob, name)
    else:
        scene.collection.objects.link(ob)
    return ob


def loft_multi_rail_to_mesh(scene, name, sections, rails, v_segments, cap_ends, resample_fn, context=None):
    """Build a multi-rail Loft quad surface across >=2 cross-sections guided by 0, 1, or 2+ rail curves."""
    if len(sections) < 2:
        return None
    n_u = max(8, max(len(pts) for pts, _ in sections))
    cyc = any(c for _, c in sections)
    resampled_secs = [resample_fn(pts, cyc, n_u) for pts, _ in sections]
    n_v = max(len(resampled_secs), int(v_segments))
    resampled_rails = [resample_fn(rpts, False, n_v) for rpts, _ in rails if len(rpts) >= 2]

    # Interpolate intermediate cross-sections across v in [0, 1]
    n_sec = len(resampled_secs)
    rows = []
    for vi in range(n_v):
        t = vi / float(max(1, n_v - 1))
        seg_f = t * (n_sec - 1)
        i0 = min(n_sec - 2, int(math.floor(seg_f)))
        frac = seg_f - i0
        base_row = [resampled_secs[i0][ui].lerp(resampled_secs[i0 + 1][ui], frac) for ui in range(n_u)]

        if len(resampled_rails) == 1:
            # 1-rail loft: shift cross-section along single guide rail curve
            r_pt = resampled_rails[0][vi]
            r_lin = resampled_rails[0][0].lerp(resampled_rails[0][-1], t)
            delta = r_pt - r_lin
            base_row = [p + delta for p in base_row]
        elif len(resampled_rails) >= 2:
            # Multi-rail loft: match midpoint AND span width between first two guide rails
            r0, r1 = resampled_rails[0][vi], resampled_rails[1][vi]
            r0_lin = resampled_rails[0][0].lerp(resampled_rails[0][-1], t)
            r1_lin = resampled_rails[1][0].lerp(resampled_rails[1][-1], t)
            lin_mid = (r0_lin + r1_lin) * 0.5
            rail_mid = (r0 + r1) * 0.5
            lin_span = max(1e-5, (r1_lin - r0_lin).length)
            rail_span = max(1e-5, (r1 - r0).length)
            scale_ratio = max(0.15, min(6.0, rail_span / lin_span))
            ctr_row = sum(base_row, Vector((0, 0, 0))) / n_u
            shift = rail_mid - lin_mid
            base_row = [ctr_row + (p - ctr_row) * scale_ratio + shift for p in base_row]
        rows.append(base_row)

    bm = bmesh.new()
    v_rings = [[bm.verts.new(pt) for pt in row] for row in rows]
    u_segs = n_u if cyc else n_u - 1
    for vi in range(n_v - 1):
        for ui in range(u_segs):
            nui = (ui + 1) % n_u
            try:
                bm.faces.new((v_rings[vi][ui], v_rings[vi + 1][ui], v_rings[vi + 1][nui], v_rings[vi][nui]))
            except ValueError:
                pass
    if cap_ends and cyc and n_u >= 3:
        try:
            bm.faces.new(list(reversed(v_rings[0])))
        except ValueError:
            pass
        try:
            bm.faces.new(v_rings[-1])
        except ValueError:
            pass

    uv_lay = bm.loops.layers.uv.verify()
    for vi, ring in enumerate(v_rings):
        for ui, v in enumerate(ring):
            v.index = vi * n_u + ui
    for f in bm.faces:
        f.smooth = True
        for lp in f.loops:
            idx = lp.vert.index
            r_i, c_i = divmod(idx, n_u)
            lp[uv_lay].uv = (c_i / float(max(1, n_u)), r_i / float(max(1, n_v - 1)))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    if context is not None and hasattr(context, "track_id"):
        context.track_id(me)
        context.track_id(ob)
    if context is not None and hasattr(context, "add_object"):
        context.add_object(ob, name)
    else:
        scene.collection.objects.link(ob)
    return ob
