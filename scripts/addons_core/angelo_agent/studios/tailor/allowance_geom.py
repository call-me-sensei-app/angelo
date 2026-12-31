# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Analytic geometry helpers for Tailor seam allowances, triangle projection & rigid trim binding."""

import math
import numpy as np


def closest_point_on_tri(pt, a, b, c):
    """Exact closest point & clamped barycentric coordinates of ``pt`` on triangle ``(a, b, c)``."""
    ab, ac, ap = b - a, c - a, pt - a
    d1, d2 = float(np.dot(ab, ap)), float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0: return a, (1.0, 0.0, 0.0)
    bp = pt - b; d3, d4 = float(np.dot(ab, bp)), float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3: return b, (0.0, 1.0, 0.0)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(1e-12, d1 - d3); return a + v * ab, (1.0 - v, v, 0.0)
    cp = pt - c; d5, d6 = float(np.dot(ab, cp)), float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6: return c, (0.0, 0.0, 1.0)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(1e-12, d2 - d6); return a + w * ac, (1.0 - w, 0.0, w)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max(1e-12, (d4 - d3) + (d5 - d6)); return b + w * (c - b), (0.0, 1.0 - w, w)
    denom = 1.0 / max(1e-12, va + vb + vc); v, w = vb * denom, vc * denom
    return a + ab * v + ac * w, (1.0 - v - w, v, w)


def clip_poly_halfplane(poly, a_x, a_y, c_rhs):
    """Sutherland-Hodgman clip of 2D polygon ``[(x, y), ...]`` against ``a_x*x + a_y*y <= c_rhs``."""
    if not poly:
        return []
    out, n = [], len(poly)
    for i in range(n):
        p0, p1 = poly[i], poly[(i + 1) % n]
        d0 = a_x * p0[0] + a_y * p0[1] - c_rhs
        d1 = a_x * p1[0] + a_y * p1[1] - c_rhs
        in0, in1 = (d0 <= 1e-12), (d1 <= 1e-12)
        if in0 and in1:
            out.append(p1)
        elif in0 and not in1:
            t = d0 / (d0 - d1) if abs(d0 - d1) > 1e-15 else 0.0
            out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
        elif not in0 and in1:
            t = d0 / (d0 - d1) if abs(d0 - d1) > 1e-15 else 0.0
            out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
            out.append(p1)
    return out


def poly_area_2d(poly):
    if len(poly) < 3:
        return 0.0
    s, n = 0.0, len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return abs(0.5 * s)


def triangle_strip_area_fraction(p0, p1, p2, seg_a, seg_b, width_m):
    """Exact analytic area fraction of triangle (p0,p1,p2) inside ribbon of width ``width_m`` along (seg_a,seg_b)."""
    e_s = seg_b - seg_a
    L = float(np.linalg.norm(e_s))
    if L < 1e-9:
        return 0.0
    u_hat = e_s / L
    n_t = np.cross(p1 - p0, p2 - p0)
    area2 = float(np.linalg.norm(n_t))
    if area2 < 1e-12:
        return 0.0
    n_hat = n_t / area2
    h_plane = abs(float(np.dot(p0 - seg_a, n_hat)))
    if h_plane >= width_m:
        return 0.0
    w_eff = math.sqrt(max(0.0, width_m * width_m - h_plane * h_plane))
    u_p = u_hat - float(np.dot(u_hat, n_hat)) * n_hat
    un = float(np.linalg.norm(u_p))
    if un < 1e-7:
        return 0.0
    u_p /= un
    v_p = np.cross(n_hat, u_p)
    origin = seg_a + float(np.dot(p0 - seg_a, n_hat)) * n_hat
    poly = [(float(np.dot(pt - origin, u_p)), float(np.dot(pt - origin, v_p))) for pt in (p0, p1, p2)]
    tri_a2 = poly_area_2d(poly)
    if tri_a2 < 1e-12:
        return 0.0
    poly = clip_poly_halfplane(poly, -1.0, 0.0, 0.0)
    poly = clip_poly_halfplane(poly, 1.0, 0.0, L * un)
    poly = clip_poly_halfplane(poly, 0.0, -1.0, w_eff)
    poly = clip_poly_halfplane(poly, 0.0, 1.0, w_eff)
    return min(1.0, poly_area_2d(poly) / tri_a2)


def bind_trim_object_to_tri(garment_obj, trim_obj, v_ids, bary):
    """Bind a rigid 3D trim object onto cloth triangle via native Blender VERTEX_3 parent (zero frame handlers)."""
    if trim_obj is None or trim_obj == garment_obj:
        return False
    from mathutils import Matrix, Vector
    me = garment_obj.data
    if not v_ids or max(v_ids) >= len(me.vertices):
        return False
    p = [Vector(garment_obj.matrix_world @ me.vertices[i].co) for i in v_ids]
    pos_w = p[0] * float(bary[0]) + p[1] * float(bary[1]) + p[2] * float(bary[2])
    e1 = p[1] - p[0]
    n_vec = e1.cross(p[2] - p[0])
    if e1.length > 1e-7 and n_vec.length > 1e-7:
        t_hat, n_hat = e1.normalized(), n_vec.normalized()
        b_hat = n_hat.cross(t_hat).normalized()
        rot_m = Matrix((
            (t_hat.x, b_hat.x, n_hat.x, 0.0), (t_hat.y, b_hat.y, n_hat.y, 0.0),
            (t_hat.z, b_hat.z, n_hat.z, 0.0), (0.0, 0.0, 0.0, 1.0),
        ))
        scl = trim_obj.matrix_world.to_scale()
        trim_obj.matrix_world = Matrix.Translation(pos_w) @ rot_m @ Matrix.Diagonal((scl.x, scl.y, scl.z, 1.0))
    else:
        trim_obj.matrix_world.translation = pos_w
    saved_mw = trim_obj.matrix_world.copy()
    trim_obj.parent = garment_obj
    trim_obj.parent_type = "VERTEX_3"
    trim_obj.parent_vertices = (int(v_ids[0]), int(v_ids[1]), int(v_ids[2]))
    trim_obj.matrix_parent_inverse = garment_obj.matrix_world.inverted()
    trim_obj.matrix_world = saved_mw
    return True
