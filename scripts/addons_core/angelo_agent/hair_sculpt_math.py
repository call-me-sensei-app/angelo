# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python curve-to-wall geometry math for Angelo's Stylized Hair Toolkit (no bpy, no numpy)."""

import math

from .hair_sculpt_braid_math import (
    build_braid_link_data as _build_braid_link_data,
    lbs_compose_matrix,
    lbs_invert_matrix,
    lbs_invert_point,
    mat3_det,
    mat4_identity,
    mat4_inv,
    mat4_mul,
    mat4_transform_point,
)

__all__ = (
    "v_add", "v_sub", "v_scale", "v_dot", "v_cross", "v_len", "v_dist", "v_norm", "v_lerp",
    "clamp", "taper_envelope", "resample_polyline", "evaluate_nurbs_spline", "weld_curve_points",
    "align_and_order_curves", "build_quad_wall_data", "extrude_wall_data", "build_braid_link_data",
    "next_bridge_selection", "mat4_identity", "mat4_mul", "mat3_det", "mat4_inv", "mat4_transform_point",
    "lbs_compose_matrix", "lbs_invert_matrix", "lbs_invert_point",
)


def next_bridge_selection(unbridged_names, selected_names, *, keep_last=False, max_curves=16):
    """Select guide curve names for the next F bridge and compute remaining unbridged names."""
    picked = list(unbridged_names)
    if len(picked) < 2:
        picked = list(selected_names)
    if len(picked) < 2:
        return [], list(unbridged_names)
    if len(picked) > int(max_curves):
        raise ValueError(
            f"Too many guide curves queued to bridge ({len(picked)} > {int(max_curves)}); bridge in smaller groups"
        )
    batch = picked
    remaining = [batch[-1]] if keep_last else []
    return batch, remaining


def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def v_dist(a, b):
    return v_len(v_sub(a, b))


def v_norm(a, fallback=(0.0, 0.0, 1.0)):
    length = v_len(a)
    if length <= 1e-12:
        return fallback
    inv = 1.0 / length
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def v_lerp(a, b, t):
    om = 1.0 - t
    return (a[0] * om + b[0] * t, a[1] * om + b[1] * t, a[2] * om + b[2] * t)


def clamp(val, lo, hi):
    return lo if val < lo else hi if val > hi else val


def taper_envelope(t, root_taper=0.72, tip_taper=0.09):
    """Stylized anime hair fullness envelope along root (t=0) to tip (t=1)."""
    t = clamp(float(t), 0.0, 1.0)
    rt, tt = clamp(float(root_taper), 0.10, 1.0), clamp(float(tip_taper), 0.05, 1.0)
    if t < 0.14:
        return rt + (1.0 - rt) * math.sin((t / 0.14) * 0.5 * math.pi)
    if t < 0.55:
        return 1.0 - 0.12 * ((t - 0.14) / 0.41)
    u = (t - 0.55) / 0.45
    return tt + (0.88 - tt) * (0.5 * (1.0 + math.cos(math.pi * u))) ** 0.85


def _clean_polyline(points, eps=1e-9):
    cleaned = []
    for raw in points:
        pt = (float(raw[0]), float(raw[1]), float(raw[2]))
        if not cleaned or v_dist(cleaned[-1], pt) > eps:
            cleaned.append(pt)
    return cleaned


def resample_polyline(points, samples, cyclic=False):
    """Uniform arc-length resample of a 3D polyline into ``samples`` points."""
    samples = int(samples)
    if samples < 2:
        raise ValueError("resample_polyline requires samples >= 2")
    pts = _clean_polyline(points)
    if len(pts) < 2:
        raise ValueError("resample_polyline requires at least 2 distinct points")
    seg_pts = pts + [pts[0]] if cyclic else pts
    cum = [0.0]
    for idx in range(len(seg_pts) - 1):
        cum.append(cum[-1] + v_dist(seg_pts[idx], seg_pts[idx + 1]))
    total = cum[-1]
    if total <= 1e-12:
        raise ValueError("resample_polyline requires nonzero curve length")
    out, seg_idx, n_segs = [], 0, len(seg_pts) - 1
    denom = float(samples) if cyclic else float(samples - 1)
    for i in range(samples):
        if not cyclic and i == 0:
            out.append(seg_pts[0])
            continue
        if not cyclic and i == samples - 1:
            out.append(seg_pts[-1])
            continue
        target = total * (i / denom)
        while seg_idx < n_segs - 1 and cum[seg_idx + 1] < target:
            seg_idx += 1
        seg_len = cum[seg_idx + 1] - cum[seg_idx]
        frac = 0.0 if seg_len <= 1e-12 else clamp((target - cum[seg_idx]) / seg_len, 0.0, 1.0)
        out.append(v_lerp(seg_pts[seg_idx], seg_pts[seg_idx + 1], frac))
    return out


def evaluate_nurbs_spline(points, weights=None, order_u=4, *, cyclic=False, endpoint=True, resolution_u=12):
    """Evaluate a rational B-spline (NURBS) polyline using Cox-de Boor basis functions."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    n = len(pts)
    if n < 2:
        raise ValueError("evaluate_nurbs_spline requires at least 2 control points")
    ws = [float(w) for w in weights] if weights is not None else [1.0] * n
    if len(ws) != n:
        raise ValueError("NURBS weights must match control point count")
    if any(not math.isfinite(w) or w <= 0.0 for w in ws):
        raise ValueError("NURBS control point weights must be finite and positive")

    k = min(max(2, int(order_u)), n)
    p = k - 1
    if cyclic:
        ctrl = pts + pts[:p]
        cw = ws + ws[:p]
        m = len(ctrl)
        knots = [float(j) for j in range(m + k)]
        u_lo, u_hi = float(p), float(p + n)
        seg_count = n
    elif endpoint:
        ctrl, cw, m = pts, ws, n
        span = float(max(1, n - k + 1))
        knots = [0.0] * k + [float(j) for j in range(1, n - k + 1)] + [span] * k
        u_lo, u_hi = 0.0, span
        seg_count = max(1, n - 1)
    else:
        ctrl, cw, m = pts, ws, n
        knots = [float(j) for j in range(m + k)]
        u_lo, u_hi = float(p), float(n)
        seg_count = max(1, n - k + 1)

    total_samples = max(4, seg_count * max(4, int(resolution_u)))
    step_count = total_samples if cyclic else (total_samples + 1)
    out = []
    for s in range(step_count):
        if cyclic:
            u = u_lo + (u_hi - u_lo) * (s / float(total_samples))
        elif s == total_samples:
            u = u_hi
        else:
            u = u_lo + (u_hi - u_lo) * (s / float(total_samples))
        if not cyclic and u >= u_hi:
            basis = [1.0 if i == m - 1 else 0.0 for i in range(m)]
        else:
            basis = [1.0 if (knots[i] <= u < knots[i + 1]) else 0.0 for i in range(m + p)]
            for deg in range(1, k):
                nxt = [0.0] * (m + p - deg)
                for i in range(len(nxt)):
                    d1 = knots[i + deg] - knots[i]
                    d2 = knots[i + deg + 1] - knots[i + 1]
                    t1 = ((u - knots[i]) / d1 * basis[i]) if d1 > 1e-12 else 0.0
                    t2 = ((knots[i + deg + 1] - u) / d2 * basis[i + 1]) if d2 > 1e-12 else 0.0
                    nxt[i] = t1 + t2
                basis = nxt
        rx = ry = rz = rw = 0.0
        for i in range(m):
            bw = basis[i] * cw[i]
            if bw != 0.0:
                rx += bw * ctrl[i][0]
                ry += bw * ctrl[i][1]
                rz += bw * ctrl[i][2]
                rw += bw
        if rw <= 1e-12:
            out.append(ctrl[min(s, m - 1)])
        else:
            inv_w = 1.0 / rw
            out.append((rx * inv_w, ry * inv_w, rz * inv_w))
    return out


def weld_curve_points(points, existing_curves, weld_radius=0.015, endpoints_only=False):
    """Snap/weld curve points onto nearby existing guide endpoints or control points."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    radius = float(weld_radius)
    if radius <= 0.0 or not existing_curves or not pts:
        return pts, []
    end_targets, all_targets = [], []
    for ci, curve in enumerate(existing_curves):
        if not curve:
            continue
        last_idx = len(curve) - 1
        for pi, raw in enumerate(curve):
            q = (float(raw[0]), float(raw[1]), float(raw[2]))
            is_end = (pi == 0 or pi == last_idx)
            entry = (ci, pi, q, is_end)
            all_targets.append(entry)
            if is_end:
                end_targets.append(entry)
    welded, snaps = list(pts), []
    indices = {0, len(pts) - 1} if endpoints_only else set(range(len(pts)))
    for i in sorted(indices):
        p, best = pts[i], None
        for pool in (end_targets, all_targets):
            for ci, pi, q, is_end in pool:
                d = v_dist(p, q)
                if d <= radius and (best is None or d < best[0]):
                    best = (d, ci, pi, q, is_end)
            if best is not None:
                break
        if best is not None:
            d, ci, pi, q, is_end = best
            welded[i] = q
            snaps.append({"index": i, "curve_index": ci, "point_index": pi, "distance": d, "endpoint": is_end})
    return welded, snaps


def align_and_order_curves(curves, ref_center=None, auto_order=True):
    """Align curve root->tip directions and optionally order 3+ curves across a wall."""
    if len(curves) < 2:
        raise ValueError("align_and_order_curves requires at least 2 guide curves")
    cleaned = [_clean_polyline(c) for c in curves]
    if any(len(c) < 2 for c in cleaned):
        raise ValueError("Every guide curve requires at least 2 distinct points")
    aligned = [cleaned[0]]
    ref_dir = v_norm(v_sub(cleaned[0][-1], cleaned[0][0]), (0.0, 0.0, -1.0))
    for curve in cleaned[1:]:
        cur_dir = v_norm(v_sub(curve[-1], curve[0]), ref_dir)
        same_d = v_dist(cleaned[0][0], curve[0]) + v_dist(cleaned[0][-1], curve[-1])
        flip_d = v_dist(cleaned[0][0], curve[-1]) + v_dist(cleaned[0][-1], curve[0])
        dot = v_dot(ref_dir, cur_dir)
        aligned.append(list(reversed(curve)) if (dot < -0.15 or (abs(dot) <= 0.15 and flip_d < same_d)) else curve)
    if not auto_order or len(aligned) <= 2:
        return aligned
    mids = [c[len(c) // 2] for c in aligned]
    avg_dir = v_norm((
        sum(c[-1][0] - c[0][0] for c in aligned),
        sum(c[-1][1] - c[0][1] for c in aligned),
        sum(c[-1][2] - c[0][2] for c in aligned),
    ), (0.0, 0.0, -1.0))
    if ref_center is not None:
        rc = (float(ref_center[0]), float(ref_center[1]), float(ref_center[2]))
        seed = v_sub(mids[0], rc)
        u_ax = v_norm(v_sub(seed, v_scale(avg_dir, v_dot(seed, avg_dir))), (1.0, 0.0, 0.0))
        if abs(v_dot(u_ax, avg_dir)) > 0.95:
            u_ax = v_norm(v_cross(avg_dir, (0.0, 1.0, 0.0)), (1.0, 0.0, 0.0))
        v_ax = v_norm(v_cross(avg_dir, u_ax), (0.0, 1.0, 0.0))
        ang_items = sorted((math.atan2(v_dot(v_sub(m, rc), v_ax), v_dot(v_sub(m, rc), u_ax)), idx)
                           for idx, m in enumerate(mids))
        best_gap, start_pos, n = -1.0, 0, len(ang_items)
        for i in range(n):
            gap = (ang_items[(i + 1) % n][0] + (2.0 * math.pi if i == n - 1 else 0.0)) - ang_items[i][0]
            if gap > best_gap:
                best_gap, start_pos = gap, (i + 1) % n
        return [aligned[ang_items[(start_pos + k) % n][1]] for k in range(n)]
    span = v_sub(mids[-1], mids[0])
    trans = v_sub(span, v_scale(avg_dir, v_dot(span, avg_dir)))
    if v_len(trans) <= 1e-6:
        best = max(((v_dist(mids[i], mids[j]), v_sub(mids[j], mids[i]))
                    for i in range(len(mids)) for j in range(i + 1, len(mids))), key=lambda item: item[0])
        trans = v_sub(best[1], v_scale(avg_dir, v_dot(best[1], avg_dir)))
    axis = v_norm(trans, (1.0, 0.0, 0.0))
    return [aligned[i] for i in sorted(range(len(aligned)), key=lambda i: v_dot(mids[i], axis))]


def _quad_normal(p0, p1, p2, p3):
    return v_norm(v_cross(v_sub(p2, p0), v_sub(p3, p1)), (0.0, 0.0, 1.0))


def build_quad_wall_data(curves, samples_v=12, cyclic_u=False, ref_center=None, auto_order=True, preserve_v_spacing=False):
    """Loft 2+ guide curves into an all-quad hair wall with outward normals & V-aligned UVs."""
    ordered = align_and_order_curves(curves, ref_center=ref_center, auto_order=auto_order)
    n_u, n_v = len(ordered), max(2, int(samples_v))
    if cyclic_u and n_u < 3:
        raise ValueError("Cyclic hair wall requires at least 3 guide curves")
    if preserve_v_spacing and all(len(c) == n_v for c in ordered):
        sampled = ordered
    else:
        sampled = [resample_polyline(c, n_v, cyclic=False) for c in ordered]
    n_u_segs = n_u if cyclic_u else (n_u - 1)
    for iu in range(n_u_segs):
        iun = (iu + 1) % n_u
        max_sep = max(v_dist(sampled[iu][iv], sampled[iun][iv]) for iv in range(n_v))
        if max_sep <= 1e-5:
            raise ValueError("Hair wall guide curves are coincident with zero transverse separation")
    verts = [sampled[iu][iv] for iv in range(n_v) for iu in range(n_u)]
    u_denom, v_denom = float(n_u_segs), float(n_v - 1)
    raw_faces, raw_uvs = [], []
    strip_areas = [0.0] * n_u_segs
    for iv in range(n_v - 1):
        v0, v1 = iv / v_denom, (iv + 1) / v_denom
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = iu / u_denom, (iu + 1) / u_denom
            a, b, c, d = iv * n_u + iu, iv * n_u + iun, (iv + 1) * n_u + iun, (iv + 1) * n_u + iu
            strip_areas[iu] += 0.5 * v_len(v_cross(v_sub(verts[c], verts[a]), v_sub(verts[d], verts[b])))
            raw_faces.append((a, b, c, d))
            raw_uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
    if any(area <= 1e-9 for area in strip_areas):
        raise ValueError("Hair wall guide curves produce degenerate zero-area faces")
    flipped = False
    if ref_center is not None and raw_faces:
        rc = (float(ref_center[0]), float(ref_center[1]), float(ref_center[2]))
        score = sum(
            v_dot(_quad_normal(verts[a], verts[b], verts[c], verts[d]),
                  v_sub(v_scale(v_add(v_add(verts[a], verts[b]), v_add(verts[c], verts[d])), 0.25), rc))
            for a, b, c, d in raw_faces
        )
        if score < 0.0:
            flipped = True
            raw_faces = [(a, d, c, b) for a, b, c, d in raw_faces]
            raw_uvs = [(uv0, uv3, uv2, uv1) for uv0, uv1, uv2, uv3 in raw_uvs]
    return {
        "verts": verts, "faces": raw_faces, "face_uvs": raw_uvs,
        "n_u": n_u, "n_v": n_v, "cyclic_u": bool(cyclic_u), "flipped": flipped,
    }


def _refine_grid_u(grid, target_min_u, cyclic_u=False):
    n_v, n_u = len(grid), len(grid[0])
    if cyclic_u or n_u >= target_min_u:
        return grid
    sub = max(2, int(math.ceil((target_min_u - 1) / max(1, n_u - 1))))
    return [
        [v_lerp(grid[iv][iu], grid[iv][iu + 1], s / float(sub))
         for iu in range(n_u - 1) for s in range(sub)] + [grid[iv][-1]]
        for iv in range(n_v)
    ]


def _grid_vertex_normals(grid, cyclic_u=False, ref_center=None):
    n_v, n_u = len(grid), len(grid[0])
    normals = [[(0.0, 0.0, 0.0) for _ in range(n_u)] for _ in range(n_v)]
    for iv in range(n_v - 1):
        for iu in range(n_u if cyclic_u else (n_u - 1)):
            iun = (iu + 1) % n_u
            fn = _quad_normal(grid[iv][iu], grid[iv][iun], grid[iv + 1][iun], grid[iv + 1][iu])
            for r, c in ((iv, iu), (iv, iun), (iv + 1, iun), (iv + 1, iu)):
                normals[r][c] = v_add(normals[r][c], fn)
    sign = 1.0
    if ref_center is not None:
        rc = (float(ref_center[0]), float(ref_center[1]), float(ref_center[2]))
        if sum(v_dot(normals[iv][iu], v_sub(grid[iv][iu], rc)) for iv in range(n_v) for iu in range(n_u)) < 0.0:
            sign = -1.0
    return [[v_norm(v_scale(normals[iv][iu], sign), (0.0, -1.0, 0.0)) for iu in range(n_u)] for iv in range(n_v)]


def _profile_offsets(profile, s_u, th_eff):
    """Unmistakably distinct sculpted cross-section offsets (front, back) for all 4 hair profiles."""
    s = clamp(s_u, 0.0, 1.0)
    arch = math.sin(math.pi * s)
    if profile == "FLAT_RIBBON":
        # Architectural flat ribbon tape with crisp parallel front/back planes.
        return 0.30 * th_eff, -0.30 * th_eff
    if profile == "CRESCENT":
        # Bold sculpted C-channel: convex dome front + deeply scooped concave back + curled side lips!
        front = th_eff * (0.06 + 1.04 * (arch ** 0.72))
        back = th_eff * (-0.34 + 0.74 * (arch ** 1.15))
        return front, min(back, front - max(0.16 * th_eff, 1e-4))
    if profile == "OVAL":
        # Plump cylindrical elliptical tube profile tapering smoothly to soft rounded side edges.
        ell = math.sqrt(max(0.06, 1.0 - (2.0 * s - 1.0) ** 2))
        return 0.76 * th_eff * ell, -0.66 * th_eff * ell
    # DIAMOND: sharp towering iconic anime central ridge crest tapering to crisp knife-beveled edges!
    ridge = 1.0 - abs(2.0 * s - 1.0)
    return th_eff * (0.02 + 1.32 * (ridge ** 0.92)), -th_eff * (0.02 + 0.56 * (ridge ** 1.05))


def extrude_wall_data(
    grid_verts, n_u, n_v, thickness=0.02, profile="DIAMOND",
    root_taper=0.72, tip_taper=0.09, cyclic_u=False, ref_center=None,
):
    """Extrude a structured ``(n_v, n_u)`` hair wall grid into a watertight all-quad solid."""
    th = float(thickness)
    if th <= 1e-6:
        raise ValueError("extrude_wall_data requires thickness > 0")
    if n_u < 2 or n_v < 2 or len(grid_verts) != n_u * n_v:
        raise ValueError("extrude_wall_data requires a valid (n_v, n_u) vertex grid")
    n_u_orig = int(n_u)
    grid = [[tuple(map(float, grid_verts[iv * n_u + iu])) for iu in range(n_u)] for iv in range(n_v)]
    grid = _refine_grid_u(
        grid, {"DIAMOND": 5, "CRESCENT": 7, "OVAL": 7, "FLAT_RIBBON": 4}.get(profile, 5), cyclic_u,
    )
    n_v, n_u = len(grid), len(grid[0])

    # Gently taper transverse lock width near tips on narrow 2-3 curve locks (avoids square lumber-plank bangs!).
    if not cyclic_u and n_u_orig <= 3 and float(tip_taper) < 0.35:
        tapered = []
        for iv in range(n_v):
            vf = iv / float(n_v - 1)
            if vf > 0.66:
                st = clamp((vf - 0.66) / 0.34, 0.0, 1.0)
                st = st * st * (3.0 - 2.0 * st)
                w_scale = 1.0 - 0.58 * st
                mid_pt = grid[iv][n_u // 2]
                tapered.append([v_lerp(mid_pt, p, w_scale) for p in grid[iv]])
            else:
                tapered.append(grid[iv])
        grid = tapered

    normals = _grid_vertex_normals(grid, cyclic_u=cyclic_u, ref_center=ref_center)

    front_verts, back_verts = [], []
    for iv in range(n_v):
        th_eff = max(th * taper_envelope(iv / float(n_v - 1), root_taper=root_taper, tip_taper=tip_taper), 1e-4)
        for iu in range(n_u):
            f_off, b_off = _profile_offsets(profile, 0.5 if cyclic_u else (iu / float(n_u - 1)), th_eff)
            p, n = grid[iv][iu], normals[iv][iu]
            front_verts.append(v_add(p, v_scale(n, f_off)))
            back_verts.append(v_add(p, v_scale(n, b_off)))

    n_grid, verts, faces, face_uvs = n_v * n_u, front_verts + back_verts, [], []
    n_u_segs = n_u if cyclic_u else (n_u - 1)
    u_denom, v_denom = float(n_u_segs), float(n_v - 1)
    front_flip = v_dot(_quad_normal(front_verts[0], front_verts[1], front_verts[n_u + 1], front_verts[n_u]),
                       normals[0][0]) < 0.0

    def add_quad(q, uvs):
        faces.append((q[0], q[3], q[2], q[1]) if front_flip else q)
        face_uvs.append((uvs[0], uvs[3], uvs[2], uvs[1]) if front_flip else uvs)

    for iv in range(n_v - 1):
        v0, v1 = iv / v_denom, (iv + 1) / v_denom
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            fa, fb, fc, fd = iv * n_u + iu, iv * n_u + iun, (iv + 1) * n_u + iun, (iv + 1) * n_u + iu
            add_quad((fa, fb, fc, fd), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
            add_quad((n_grid + fa, n_grid + fd, n_grid + fc, n_grid + fb),
                     ((1.0 - u0, v0), (1.0 - u0, v1), (1.0 - u1, v1), (1.0 - u1, v0)))
    if not cyclic_u:
        for iv in range(n_v - 1):
            v0, v1 = iv / v_denom, (iv + 1) / v_denom
            f0, f1 = iv * n_u, (iv + 1) * n_u
            add_quad((n_grid + f0, f0, f1, n_grid + f1), ((0.0, v0), (0.0, v0), (0.0, v1), (0.0, v1)))
            rf0, rf1 = f0 + (n_u - 1), f1 + (n_u - 1)
            add_quad((rf0, n_grid + rf0, n_grid + rf1, rf1), ((0.5, v0), (0.5, v0), (0.5, v1), (0.5, v1)))
    tip_base = (n_v - 1) * n_u
    for iu in range(n_u_segs):
        iun = (iu + 1) % n_u
        u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
        add_quad((iu, n_grid + iu, n_grid + iun, iun), ((u0, 0.0), (u0, 0.0), (u1, 0.0), (u1, 0.0)))
        t0, t1 = tip_base + iu, tip_base + iun
        add_quad((t0, t1, n_grid + t1, n_grid + t0), ((u0, 1.0), (u1, 1.0), (u1, 1.0), (u0, 1.0)))
    return {
        "verts": verts, "faces": faces, "face_uvs": face_uvs,
        "n_u": n_u, "n_v": n_v, "cyclic_u": bool(cyclic_u), "profile": profile,
    }


def build_braid_link_data(
    spine, link_count=14, strands=3, width=0.06, thickness=0.032,
    twist_deg=0.0, weave_tightness=0.85, root_taper=0.85, tip_taper=0.14,
    profile="OVAL", ref_center=None,
):
    return _build_braid_link_data(
        spine, resample_polyline, taper_envelope,
        link_count=link_count, strands=strands, width=width, thickness=thickness,
        twist_deg=twist_deg, weave_tightness=weave_tightness, root_taper=root_taper,
        tip_taper=tip_taper, profile=profile, ref_center=ref_center,
    )
