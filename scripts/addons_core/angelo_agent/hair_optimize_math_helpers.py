# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python ring-scoring and strand-rebuilding helpers for ``hair_optimize_math`` (NO_NUMPY_OK)."""

import math

from .hair_strand_math import (
    v_add,
    v_dist,
    v_dot,
    v_norm,
    v_scale,
    v_sub,
)


def _face_tri_count(faces):
    return sum(max(0, len(f) - 2) for f in faces)


def _is_closed_ring(strand, faces):
    if strand.topology in ("CLOSED_TUBE", "THICK_STRIP"):
        return True
    if not strand.rings or len(strand.rings[0]) < 3:
        return False
    r0 = strand.rings[0]
    wrap = (r0[-1], r0[0]) if r0[-1] < r0[0] else (r0[0], r0[-1])
    for fi in strand.face_indices:
        f = faces[fi]
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            if ((a, b) if a < b else (b, a)) == wrap:
                return True
    return False


def _ring_turn_deg(c_prev, c_cur, c_next):
    d1 = v_norm(v_sub(c_cur, c_prev), (0.0, 0.0, -1.0))
    d2 = v_norm(v_sub(c_next, c_cur), d1)
    dot = max(-1.0, min(1.0, v_dot(d1, d2)))
    return math.degrees(math.acos(dot))


def _ring_removal_cost(verts, strand, alive_list, pos_in_alive, *, max_centerline_err_frac, max_angle_deg):
    """Score removing ``alive_list[pos_in_alive]``; returns ``None`` if protected/unsafe."""
    if pos_in_alive <= 0 or pos_in_alive >= len(alive_list) - 1:
        return None
    ri = alive_list[pos_in_alive]
    if ri in strand.protected_rings:
        return None
    r_prev = alive_list[pos_in_alive - 1]
    r_next = alive_list[pos_in_alive + 1]

    c_prev = strand.centerline[r_prev]
    c_cur = strand.centerline[ri]
    c_next = strand.centerline[r_next]
    turn = _ring_turn_deg(c_prev, c_cur, c_next)
    if turn > max_angle_deg:
        return None

    seg_prev = v_dist(c_prev, c_cur)
    seg_next = v_dist(c_cur, c_next)
    tot_seg = max(1e-9, seg_prev + seg_next)
    t = seg_prev / tot_seg
    c_interp = (
        c_prev[0] + (c_next[0] - c_prev[0]) * t,
        c_prev[1] + (c_next[1] - c_prev[1]) * t,
        c_prev[2] + (c_next[2] - c_prev[2]) * t,
    )
    cl_err = v_dist(c_cur, c_interp) / max(1e-5, strand.length)
    if cl_err > max_centerline_err_frac:
        return None

    # Cross-section width & thickness interpolation error
    max_w = max(1e-5, strand.max_width)
    max_th = max(1e-5, max(strand.thickness_profile) if strand.thickness_profile else 1e-4)
    w_interp = strand.width_profile[r_prev] * (1.0 - t) + strand.width_profile[r_next] * t
    th_interp = strand.thickness_profile[r_prev] * (1.0 - t) + strand.thickness_profile[r_next] * t
    w_err = abs(strand.width_profile[ri] - w_interp) / max_w
    th_err = abs(strand.thickness_profile[ri] - th_interp) / max_th

    # Twist error between adjacent transported frames
    n_prev = strand.frames[r_prev][1]
    n_cur = strand.frames[ri][1]
    n_next = strand.frames[r_next][1]
    n_mid = v_norm(v_add(v_scale(n_prev, 1.0 - t), v_scale(n_next, t)), n_cur)
    twist_err = 1.0 - max(-1.0, min(1.0, v_dot(n_cur, n_mid)))

    # Penalize overly long resulting edge spans so mesh stays smooth for physics skinning
    span_ratio = v_dist(c_prev, c_next) / max(1e-5, strand.length)
    score = cl_err * 10.0 + (turn / 45.0) * 1.8 + w_err * 1.5 + th_err * 1.0 + twist_err * 3.0 + span_ratio * 0.6
    return score, cl_err


def _rebuild_strand_faces(verts, orig_faces, orig_uvs, strand, kept_ring_indices, is_closed):
    """Reconstruct clean quad-strip + optional apex-tri faces & UVs for one optimized strand."""
    rings = [strand.rings[ri] for ri in kept_ring_indices]
    n_r = len(rings)
    n_c = len(rings[0])
    # Collect per-vertex UV from original faces of this strand (handling seam duplicates via column index)
    vert_uv = {}
    if orig_uvs is not None:
        for fi in strand.face_indices:
            if fi < len(orig_uvs) and orig_uvs[fi]:
                for vi, uv in zip(orig_faces[fi], orig_uvs[fi]):
                    vert_uv.setdefault(vi, uv)

    # Determine original winding sign from first original quad in this strand
    want_ccw = True
    r0_set = set(strand.rings[0])
    r1_set = set(strand.rings[1]) if len(strand.rings) > 1 else set()
    for fi in strand.face_indices:
        f = orig_faces[fi]
        if len(f) == 4 and any(v in r0_set for v in f) and any(v in r1_set for v in f):
            a0, b0 = strand.rings[0][0], strand.rings[0][1]
            if a0 in f and b0 in f:
                ia, ib = f.index(a0), f.index(b0)
                want_ccw = ((ia + 1) % 4 == ib)
                break

    new_faces = []
    new_uvs = []
    col_steps = n_c if is_closed else (n_c - 1)
    for idx in range(n_r - 1):
        ra, rb = rings[idx], rings[idx + 1]
        for ci in range(col_steps):
            cj = (ci + 1) % n_c
            v00, v01 = ra[ci], ra[cj]
            v11, v10 = rb[cj], rb[ci]
            quad = (v00, v01, v11, v10) if want_ccw else (v00, v10, v11, v01)
            new_faces.append(quad)
            if orig_uvs is not None:
                # Re-map seam-wrap U cleanly if closed
                uv_q = []
                for v in quad:
                    u, vv = vert_uv.get(v, (ci / max(1.0, float(col_steps)), idx / max(1.0, float(n_r - 1))))
                    uv_q.append((u, vv))
                new_uvs.append(uv_q)

    # Re-attach terminal triangle fan apex if present
    if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
        rlast = rings[-1]
        apex = strand.tip_vertex
        for ci in range(col_steps):
            cj = (ci + 1) % n_c
            v0, v1 = rlast[ci], rlast[cj]
            tri = (v0, v1, apex) if want_ccw else (v1, v0, apex)
            new_faces.append(tri)
            if orig_uvs is not None:
                new_uvs.append([vert_uv.get(v, (0.5, 1.0)) for v in tri])
    elif strand.tip_kind == "CLOSED_CAP" and is_closed:
        cap = tuple(rings[-1]) if want_ccw else tuple(reversed(rings[-1]))
        new_faces.append(cap)
        if orig_uvs is not None:
            new_uvs.append([vert_uv.get(v, (0.5, 1.0)) for v in cap])

    # Preserve root cap if closed mesh had one
    if is_closed:
        r0_set_exact = set(strand.rings[0])
        for fi in strand.face_indices:
            if set(orig_faces[fi]) == r0_set_exact:
                new_faces.append(tuple(orig_faces[fi]))
                if orig_uvs is not None and fi < len(orig_uvs):
                    new_uvs.append(list(orig_uvs[fi]))
                break

    return new_faces, (new_uvs if orig_uvs is not None else None)
