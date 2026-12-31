# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Curve-Level Overlap-Order Solver, Outward Frames & Surface Audit (zero bpy)."""

import math

import numpy as np

# Acyclic DAG: (outer_group, inner_groups, az_window_deg, base_gap_mm)
OVERLAP_RULES = (
    ("SIDE_L1", ("SIDEBURNS",), 30.0, 5.0), ("SIDE_L1", ("BACK_L1",), 18.0, 5.0),
    ("BACK_L2", ("BACK_L1",), 32.0, 7.5), ("BACK_L2", ("SIDE_L1",), 18.0, 7.0),
    ("SIDE_L2", ("SIDEBURNS", "SIDE_L1"), 32.0, 7.5), ("SIDE_L2", ("BACK_L1", "BACK_L2"), 18.0, 6.5),
    ("BANGS", ("SIDEBURNS", "SIDE_L1", "SIDE_L2"), 18.0, 5.5),
)


def world_to_local(head, pts):
    rel = np.asarray(pts, dtype=np.float64) - head.center[None, :]
    return np.column_stack([rel @ head.right, rel @ head.forward, rel @ head.up])


def local_to_world(head, loc):
    loc = np.asarray(loc, dtype=np.float64)
    return head.center[None, :] + loc[:, 0:1] * head.right[None, :] + loc[:, 1:2] * head.forward[None, :] + loc[:, 2:3] * head.up[None, :]


def medial_frame(head, loc):
    """Unified C1 dome+neck medial-axis radial metric."""
    axis = np.zeros_like(loc)
    axis[:, 2] = np.minimum(loc[:, 2], 0.0)
    vec = loc - axis
    rad = np.linalg.norm(vec, axis=1)
    return np.degrees(np.arctan2(loc[:, 0], loc[:, 1])) % 360.0, loc[:, 2], rad, vec / np.maximum(rad, 1e-7)[:, None]


def outward_ribbon_frames(head, points):
    """Vectorized smooth outward-facing Bishop-like frames (T, N, B) anchored to ``head`` radial normals."""
    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    d = np.empty_like(pts)
    d[0], d[-1] = pts[1] - pts[0], pts[-1] - pts[-2]
    if n > 2:
        d[1:-1] = pts[2:] - pts[:-2]
    dn = np.linalg.norm(d, axis=1, keepdims=True)
    T = np.where(dn > 1e-10, d / np.maximum(dn, 1e-10), head.up[None, :])
    _az, _z, _r, out_loc = medial_frame(head, world_to_local(head, pts))
    out_w = out_loc[:, 0:1] * head.right[None, :] + out_loc[:, 1:2] * head.forward[None, :] + out_loc[:, 2:3] * head.up[None, :]
    out_w /= np.maximum(np.linalg.norm(out_w, axis=1, keepdims=True), 1e-8)
    proj = out_w - np.sum(out_w * T, axis=1, keepdims=True) * T
    pn = np.linalg.norm(proj, axis=1)
    good = pn >= 1e-5
    if np.all(good):
        N = proj / pn[:, None]
    else:
        N = np.empty_like(pts)
        for i in range(n):
            if good[i]:
                N[i] = proj[i] / pn[i]
            else:
                prev = N[i - 1] if i > 0 else head.up
                p_alt = prev - float(np.dot(prev, T[i])) * T[i]
                pa = float(np.linalg.norm(p_alt))
                if pa < 1e-5:
                    alt = head.right if abs(float(np.dot(T[i], head.right))) < 0.8 else head.forward
                    p_alt = alt - float(np.dot(alt, T[i])) * T[i]
                    pa = float(np.linalg.norm(p_alt))
                N[i] = p_alt / max(pa, 1e-8)
    B = np.cross(T, N)
    return T, N, B / np.maximum(np.linalg.norm(B, axis=1, keepdims=True), 1e-8)


def profile_ring_coords(profile):
    """Canonical cross-section ring coords matching ``ops._build_strand_quad_mesh`` (clockwise outward winding)."""
    prof = str(profile or "CRESCENT").upper()
    if prof == "FLAT_RIBBON":
        return [(-0.5, 0.0), (0.0, 0.05), (0.5, 0.0)], False
    if prof == "DIAMOND":
        return [(-0.5, 0.0), (0.0, 0.65), (0.5, 0.0), (0.0, -0.45)], True
    if prof == "OVAL":
        return [(-0.5 * math.cos(a), 0.52 * math.sin(a)) for a in np.linspace(0.0, 2.0 * math.pi, 8, endpoint=False)], True
    return [(-0.5, -0.15), (-0.25, 0.45), (0.0, 0.65), (0.25, 0.45), (0.5, -0.15), (0.0, -0.35)], True


def _profile_extents(profile):
    ys = [sy for _sx, sy in profile_ring_coords(profile)[0]]
    return max(0.0, max(ys)), max(0.0, -min(ys))


def push_outside_head_and_neck(head, pts, clearance_m, *, width_m=0.0):
    """Smoothly clear cranial ellipsoid + lower jaw/neck proxy, including ribbon chord sag."""
    loc = world_to_local(head, np.asarray(pts, dtype=np.float64).copy())
    rx, ry, rz = float(head.radii[0]), float(head.radii[1]), float(head.radii[2])
    chord_sag = (0.5 * float(width_m)) ** 2 / max(2.0 * max(min(rx, ry, rz), 1e-4), 1e-4) if width_m > 0.0 else 0.0
    clr = max(0.0025, float(clearance_m) + chord_sag)
    sc = loc / np.maximum(np.array([rx + clr, ry + clr, rz + clr], dtype=np.float64)[None, :], 1e-6)
    d2 = np.sum(sc * sc, axis=1)
    hit = (d2 < 1.0) & (d2 > 1e-10)
    if np.any(hit):
        loc[hit] *= (1.0 / np.sqrt(d2[hit]))[:, None]
    neck_r_x, neck_r_y, neck_cy = 0.56 * rx + clr, 0.58 * ry + clr, -0.14 * ry
    lower = (loc[:, 2] < -0.18 * rz) & (loc[:, 2] > -2.35 * rz)
    if np.any(lower):
        sub = loc[lower]
        r2 = (sub[:, 0] / max(neck_r_x, 1e-5)) ** 2 + ((sub[:, 1] - neck_cy) / max(neck_r_y, 1e-5)) ** 2
        nhit = (r2 < 1.0) & (r2 > 1e-10)
        if np.any(nhit):
            scale, idx = 1.0 / np.sqrt(r2[nhit]), np.where(lower)[0][nhit]
            loc[idx, 0] = sub[nhit, 0] * scale
            loc[idx, 1] = neck_cy + (sub[nhit, 1] - neck_cy) * scale
    return local_to_world(head, loc)


def preserve_arc_lengths(pts, rest_lens):
    out = pts.copy()
    for k in range(1, len(out)):
        dv = out[k] - out[k - 1]
        dl = float(np.linalg.norm(dv))
        if dl > 1e-9:
            out[k] = out[k - 1] + dv * (float(rest_lens[k - 1]) / dl)
    return out


def _envelope_radii_vec(in_az, in_z, in_r, in_u, o_az, o_z, o_u, az_win, z_win):
    """Vectorized 3D-accurate local inner-layer radial envelope (spherical geodesic on dome, cylindrical on neck)."""
    ia, iz, ir, iu = np.asarray(in_az, np.float32), np.asarray(in_z, np.float32), np.asarray(in_r, np.float32), np.asarray(in_u, np.float32)
    oa, oz, ou = np.asarray(o_az, np.float32), np.asarray(o_z, np.float32), np.asarray(o_u, np.float32)
    da = np.abs(oa[:, None] - ia[None, :])
    da = np.minimum(da, 360.0 - da)
    dz = np.abs(oz[:, None] - iz[None, :])
    dome = (oz[:, None] > 0.0) | (iz[None, :] > 0.0)
    near = np.where(dome, ((ou @ iu.T) >= float(math.cos(math.radians(min(float(az_win), 11.5))))) & (dz < float(z_win)), (da < float(az_win)) & (dz < float(z_win)))
    has_near = np.any(near, axis=1)
    r_env = np.full(len(oa), -1.0, dtype=np.float64)
    if np.any(has_near):
        r_env[has_near] = np.max(np.where(near[has_near], ir[None, :], -1.0), axis=1).astype(np.float64)
    return r_env


def _required_gap_profile_m(head, out_g, in_list, base_gap_mm, layer_spacing_m, n_pts):
    """Per-sample required radial gap: full physical non-intersection floor at root, smooth loft to full spacing."""
    hu_s = float(head.hu) / 0.23
    in_out_ext = max(_profile_extents(g.profile)[0] * float(g.thickness_m) for g in in_list)
    _oo, out_in_ext = _profile_extents(out_g.profile)
    avg_r = max(float(np.mean(head.radii)), 1e-4)
    out_w = float(np.max(out_g.widths_m)) if len(out_g.widths_m) else 0.0
    edge_sag = (0.5 * out_w) ** 2 / (2.0 * avg_r)
    surf_floor = in_out_ext + out_in_ext * float(out_g.thickness_m) + edge_sag + 0.0018 * hu_s
    desired = max(surf_floor, (float(base_gap_mm) * hu_s + float(layer_spacing_m) * 1000.0) * 0.001)
    u = np.linspace(0.0, 1.0, int(n_pts))[1:]
    s = np.minimum(1.0, u / 0.24)
    env = s * s * (3.0 - 2.0 * s)
    return surf_floor + (desired - surf_floor) * env


def _group_map(guides):
    by_group = {}
    for g in guides:
        by_group.setdefault(g.group_id, []).append(g)
    return by_group


def measure_overlap_violations(head, guides, layer_spacing_m, *, respect_visibility=False, scalp_eval_fn=None):
    """Measure exact inter-group overlap violations, min radial gap (mm), scalp gap (mm), and unresolved list."""
    active = [g for g in guides if (g.visible if respect_visibility else True)]
    by_group = _group_map(active)
    violations, min_gap_mm, min_scalp_mm, unresolved = 0, 999.0, 999.0, []
    avg_r = float(np.mean(head.radii))
    hu_s = float(head.hu) / 0.23

    if scalp_eval_fn is not None and active:
        all_pts = np.vstack([g.points for g in active])
        min_scalp_mm = float(np.min(scalp_eval_fn(all_pts))) * 1000.0
    else:
        for g in active:
            loc = world_to_local(head, g.points)
            d = np.sqrt(np.sum((loc / np.maximum(head.radii[None, :], 1e-6)) ** 2, axis=1))
            min_scalp_mm = min(min_scalp_mm, float((d.min() - 1.0) * avg_r * 1000.0))

    z_win = 0.028 * hu_s
    for out_gid, in_gids, az_win, base_gap_mm in OVERLAP_RULES:
        out_list = by_group.get(out_gid) or []
        in_list = [g for ig in in_gids for g in (by_group.get(ig) or [])]
        if not out_list or not in_list:
            continue
        in_pts = np.vstack([g.points[1:] for g in in_list])
        in_az, in_z, in_r, in_u = medial_frame(head, world_to_local(head, in_pts))

        for g in out_list:
            req_gap = _required_gap_profile_m(head, g, in_list, base_gap_mm, layer_spacing_m, len(g.points))
            o_loc = world_to_local(head, g.points[1:])
            o_az, o_z, o_r, o_u = medial_frame(head, o_loc)
            r_env = _envelope_radii_vec(in_az, in_z, in_r, in_u, o_az, o_z, o_u, az_win, z_win)
            valid = r_env >= 0.0
            if not np.any(valid):
                continue
            gaps_mm = (o_r[valid] - r_env[valid]) * 1000.0
            min_gap_mm = min(min_gap_mm, float(np.min(gaps_mm)))
            bad = valid & (o_r < r_env + req_gap - 0.0005)
            if np.any(bad):
                idxs = np.where(bad)[0]
                violations += int(len(idxs))
                for k in idxs:
                    if len(unresolved) < 12:
                        unresolved.append({
                            "lock_id": g.lock_id, "group": out_gid, "sample": int(k) + 1,
                            "gap_mm": round(float((o_r[k] - r_env[k]) * 1000.0), 3),
                            "required_mm": round(float(req_gap[k]) * 1000.0, 3),
                        })

    if min_gap_mm >= 998.0:
        min_gap_mm = 0.0
    return violations, round(min_gap_mm, 3), round(0.0 if min_scalp_mm >= 998.0 else min_scalp_mm, 3), unresolved


def twisted_axes(frames, twist):
    """Rotate normal and binormal together for the mesh, swept surface and outward-dot measurement."""
    _, normal, binormal = frames
    if twist is None:
        return normal, binormal
    angle = np.asarray(twist, dtype=np.float64)[:, None]
    c, s = np.cos(angle), np.sin(angle)
    return normal * c - binormal * s, binormal * c + normal * s


def _sweep_ring_points(head, guide, axes=None):
    """Swept cross-section vertex grid [N, K, 3] in world space."""
    pts = guide.points
    nf, bf = axes or twisted_axes(outward_ribbon_frames(head, pts), getattr(guide, "twist_rad", None))
    ring, _closed = profile_ring_coords(guide.profile)
    r_arr = np.asarray(ring, dtype=np.float64)
    w = np.asarray(guide.widths_m, dtype=np.float64)
    th = float(guide.thickness_m) * np.maximum(0.18, w / max(float(np.max(w)), 1e-5))
    return pts[:, None, :] + (w[:, None] * r_arr[None, :, 0])[:, :, None] * bf[:, None, :] + (th[:, None] * r_arr[None, :, 1])[:, :, None] * nf[:, None, :]


def _mt_hits_vec(sa, sb, v0, v1, v2):
    d = sb - sa
    e1, e2 = v1 - v0, v2 - v0
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-10
    if not np.any(ok):
        return np.zeros(len(sa), dtype=bool)
    f = np.zeros_like(a)
    f[ok] = 1.0 / a[ok]
    s = sa - v0
    u = f * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = f * np.einsum("ij,ij->i", d, q)
    t = f * np.einsum("ij,ij->i", e2, q)
    return ok & (u > 1e-4) & (v > 1e-4) & (u + v < 0.9999) & (t > 1e-4) & (t < 0.9999)


def _edges_hit_quads_3d(grid_e, grid_q, closed_q):
    """Vectorized span-AABB-pruned 3D check of longitudinal edges of ``grid_e`` vs both diagonals of ``grid_q``."""
    se_lo = np.minimum(grid_e[:-1], grid_e[1:]).min(axis=1)
    se_hi = np.maximum(grid_e[:-1], grid_e[1:]).max(axis=1)
    sq_lo = np.minimum(grid_q[:-1], grid_q[1:]).min(axis=1)
    sq_hi = np.maximum(grid_q[:-1], grid_q[1:]).max(axis=1)
    si_e, si_q = np.where(np.all((se_hi[:, None, :] >= sq_lo[None, :, :]) & (sq_hi[None, :, :] >= se_lo[:, None, :]), axis=2))
    if len(si_e) == 0:
        return set()
    ke, kq = grid_e.shape[1], grid_q.shape[1]
    ec = kq if closed_q else (kq - 1)
    idx_j, idx_jn = np.arange(ec), (np.arange(ec) + 1) % kq
    ea, eb = np.repeat(grid_e[si_e], ec, axis=1).reshape(-1, 3), np.repeat(grid_e[si_e + 1], ec, axis=1).reshape(-1, 3)
    q0, q1 = np.tile(grid_q[si_q][:, idx_j], (1, ke, 1)).reshape(-1, 3), np.tile(grid_q[si_q][:, idx_jn], (1, ke, 1)).reshape(-1, 3)
    q2, q3 = np.tile(grid_q[si_q + 1][:, idx_jn], (1, ke, 1)).reshape(-1, 3), np.tile(grid_q[si_q + 1][:, idx_j], (1, ke, 1)).reshape(-1, 3)
    d1 = _mt_hits_vec(ea, eb, q0, q1, q2) | _mt_hits_vec(ea, eb, q0, q2, q3)
    if not np.any(d1):
        return set()
    hit_m = d1 & (_mt_hits_vec(ea, eb, q0, q1, q3) | _mt_hits_vec(ea, eb, q1, q2, q3))
    if not np.any(hit_m):
        return set()
    return {int(si_e[m // (ke * ec)]) for m in np.where(hit_m)[0]}


def _find_3d_swept_hits(guides, grids):
    """Exact cross-group 3D swept-ribbon intersection audit returning ``(hit_count, outer_hits_by_lock)``."""
    aabbs = [(g.min(axis=(0, 1)), g.max(axis=(0, 1))) for g in grids]
    closed_flags = [profile_ring_coords(gd.profile)[1] for gd in guides]
    hit_pairs, outer_spans = 0, {}
    for i in range(len(guides)):
        lo_i, hi_i = aabbs[i]
        gi = guides[i]
        for j in range(i + 1, len(guides)):
            gj = guides[j]
            if gi.group_id == gj.group_id:
                continue
            lo_j, hi_j = aabbs[j]
            if np.any(hi_i < lo_j) or np.any(hi_j < lo_i):
                continue
            s_ij = _edges_hit_quads_3d(grids[i], grids[j], closed_flags[j])
            s_ji = _edges_hit_quads_3d(grids[j], grids[i], closed_flags[i])
            if not s_ij and not s_ji:
                continue
            hit_pairs += max(len(s_ij), len(s_ji))
            if gi.overlap_rank >= gj.overlap_rank:
                outer_spans.setdefault(gi.lock_id, set()).update(s_ij or s_ji)
            else:
                outer_spans.setdefault(gj.lock_id, set()).update(s_ji or s_ij)
    return hit_pairs, outer_spans


def audit_swept_geometry(head, guides, *, scalp_eval_fn=None):
    """Exact swept-surface audit: root kink angles, outward frames, evaluated-BVH scalp & 3D ribbon crossings."""
    max_kink_deg, min_n_dot_out, scalp_penetrations, min_surface_gap_mm = 0.0, 1.0, 0, 999.0
    by_group = _group_map(guides)
    z_win = 0.022 * (float(head.hu) / 0.23)
    grids, swept_local = [], {}
    for g in guides:
        pts = g.points
        if len(pts) >= 3:
            segs = np.diff(pts, axis=0)
            norms = np.linalg.norm(segs, axis=1)
            for k in range(len(segs) - 1):
                if norms[k] > 1e-8 and norms[k + 1] > 1e-8:
                    c = float(np.clip(np.dot(segs[k], segs[k + 1]) / (norms[k] * norms[k + 1]), -1.0, 1.0))
                    max_kink_deg = max(max_kink_deg, math.degrees(math.acos(c)))
        nf, bf = twisted_axes(outward_ribbon_frames(head, pts), getattr(g, "twist_rad", None))
        _az, _z, _r, out_l = medial_frame(head, world_to_local(head, pts))
        out_w = out_l[:, 0:1] * head.right[None, :] + out_l[:, 1:2] * head.forward[None, :] + out_l[:, 2:3] * head.up[None, :]
        out_w /= np.maximum(np.linalg.norm(out_w, axis=1, keepdims=True), 1e-8)
        min_n_dot_out = min(min_n_dot_out, float(np.min(np.sum(nf * out_w, axis=1))))
        grid = _sweep_ring_points(head, g, (nf, bf))
        grids.append(grid)
        pts_flat = grid.reshape(-1, 3)
        gloc = world_to_local(head, pts_flat)
        swept_local[g.lock_id] = gloc
        if scalp_eval_fn is not None:
            scalp_penetrations += int(np.sum(scalp_eval_fn(pts_flat) < -0.0002))
        else:
            d = np.sqrt(np.sum((gloc / np.maximum(head.radii[None, :], 1e-6)) ** 2, axis=1))
            scalp_penetrations += int(np.sum(d < 0.999))

    surface_clips_3d, _ = _find_3d_swept_hits(guides, grids)
    for out_gid, in_gids, _az_win, _base_gap_mm in OVERLAP_RULES:
        out_list = by_group.get(out_gid) or []
        in_list = [g for ig in in_gids for g in (by_group.get(ig) or [])]
        if not out_list or not in_list:
            continue
        in_az, in_z, in_r, in_u = medial_frame(head, np.vstack([swept_local[g.lock_id] for g in in_list]))
        for g in out_list:
            k_ring = len(profile_ring_coords(g.profile)[0])
            o_az, o_z, o_r, o_u = medial_frame(head, swept_local[g.lock_id][k_ring:])
            r_env = _envelope_radii_vec(in_az, in_z, in_r, in_u, o_az, o_z, o_u, 7.5, z_win)
            valid = r_env >= 0.0
            if np.any(valid):
                min_surface_gap_mm = min(min_surface_gap_mm, float(np.min((o_r[valid] - r_env[valid]) * 1000.0)))
    return {
        "max_root_kink_deg": round(max_kink_deg, 2), "min_frame_outward_dot": round(min_n_dot_out, 3),
        "scalp_profile_penetrations": int(scalp_penetrations), "surface_intersections": int(surface_clips_3d),
        "min_surface_gap_mm": round(0.0 if min_surface_gap_mm >= 998.0 else min_surface_gap_mm, 3),
    }


def _apply_rooted_radial_push(head, g, pushes, *, hu_s=1.0, max_root_gap_m=0.0148, lift_root_on_zero=False):
    """Apply smooth C2 radial push keeping k=0 anchored on scalp with zero root sawtooth kinks."""
    loc = world_to_local(head, g.points)
    n = len(loc)
    _az, _z, _r, o_u = medial_frame(head, loc)
    idx_arr = np.arange(n, dtype=np.float64)
    root_taper = np.power(np.minimum(1.0, idx_arr / max(3.5, 0.24 * (n - 1))), 0.85)
    sigma_k = max(2.2, 0.20 * n)
    smooth_push = pushes.copy()
    for k in range(1, n):
        if pushes[k] > 1e-5:
            smooth_push = np.maximum(smooth_push, np.exp(-0.5 * ((idx_arr - k) / sigma_k) ** 2) * root_taper * pushes[k])
    if n >= 4 and smooth_push[1] > smooth_push[2]:
        smooth_push[2] = max(smooth_push[2], smooth_push[1] * 0.94)
        smooth_push[3] = max(smooth_push[3], smooth_push[1] * 0.82)
    d0 = float(np.sqrt(np.sum((loc[0] / np.maximum(head.radii, 1e-6)) ** 2)))
    cur_root_gap = (d0 - 1.0) * float(np.mean(head.radii))
    headroom = max(0.0, float(max_root_gap_m) * hu_s - cur_root_gap)
    base_r0 = max(float(pushes[0]) if lift_root_on_zero else 0.0, float(smooth_push[1]) * 0.68)
    smooth_push[0] = min(headroom, base_r0)
    loc += o_u * smooth_push[:, None]
    if n >= 4:
        _a1, _z1, r1, u1 = medial_frame(head, loc)
        v01 = loc[1] - loc[0]
        n01 = float(np.linalg.norm(v01))
        rad0 = abs(float(np.dot(v01 / n01, u1[0]))) if n01 > 1e-6 else 0.0
        if rad0 > 0.68:
            cand = 0.62 * loc[1] + 0.38 * loc[2]
            _ac, _zc, rc, uc = medial_frame(head, cand[None, :])
            cand = cand + uc[0] * (float(r1[1]) - float(rc[0]))
            cv01, cv12, ov12, v23 = cand - loc[0], loc[2] - cand, loc[2] - loc[1], loc[3] - loc[2]
            ns = [float(np.linalg.norm(v)) for v in (cv01, cv12, ov12, v23)]
            if min(ns) > 1e-6:
                k_old = max(math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v01, ov12) / (n01 * ns[2])))))), math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(ov12, v23) / (ns[2] * ns[3])))))))
                k_new = max(math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(cv01, cv12) / (ns[0] * ns[1])))))), math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(cv12, v23) / (ns[1] * ns[3])))))))
                if k_new < k_old and abs(float(np.dot(cv01 / ns[0], u1[0]))) < rad0:
                    loc[1] = cand
    _oo, in_ext = _profile_extents(g.profile)
    w_max = float(np.max(g.widths_m)) if len(g.widths_m) else 0.0
    g.points = push_outside_head_and_neck(head, local_to_world(head, loc), 0.0028 * hu_s + in_ext * float(g.thickness_m), width_m=w_max)
    g.root_xyz = g.points[0].copy()


def solve_overlap_order(head, guides, *, layer_spacing_m=0.0, max_passes=10, scalp_clearance_fn=None):
    """Enforce strict visibility-invariant overlap order, scalp anchoring & exact 3D swept clearance."""
    by_group = _group_map(guides)
    by_id = {g.lock_id: g for g in guides}
    hu_s = float(head.hu) / 0.23
    z_win, z_surf_win = 0.028 * hu_s, 0.022 * hu_s

    for g in guides:
        _oo, in_ext = _profile_extents(g.profile)
        w_max = float(np.max(g.widths_m)) if len(g.widths_m) else 0.0
        g.points = push_outside_head_and_neck(head, g.points, 0.0028 * hu_s + in_ext * float(g.thickness_m), width_m=w_max)
        g.root_xyz = g.points[0].copy()
    if scalp_clearance_fn is not None:
        scalp_clearance_fn(guides)

    for pass_idx in range(max(2, int(max_passes))):
        moved_any = False
        sw_cache = {}
        for out_gid, in_gids, az_win, base_gap_mm in OVERLAP_RULES:
            out_list, in_list = by_group.get(out_gid) or [], [g for ig in in_gids for g in (by_group.get(ig) or [])]
            if not out_list or not in_list:
                continue
            in_az, in_z, in_r, in_u = medial_frame(head, world_to_local(head, np.vstack([g.points[1:] for g in in_list])))
            in_s_az = in_s_z = in_s_r = in_s_u = None
            if pass_idx >= 1:
                parts = []
                for ig in in_list:
                    if ig.lock_id not in sw_cache:
                        sw_cache[ig.lock_id] = world_to_local(head, _sweep_ring_points(head, ig).reshape(-1, 3))
                    parts.append(sw_cache[ig.lock_id])
                in_s_az, in_s_z, in_s_r, in_s_u = medial_frame(head, np.vstack(parts))

            for g in out_list:
                n = len(g.points)
                req_gap = _required_gap_profile_m(head, g, in_list, base_gap_mm, layer_spacing_m, n)
                o_az, o_z, o_r, o_u = medial_frame(head, world_to_local(head, g.points))
                r_env = _envelope_radii_vec(in_az, in_z, in_r, in_u, o_az[1:], o_z[1:], o_u[1:], az_win, z_win)
                pushes = np.zeros(n, dtype=np.float64)
                valid = r_env >= 0.0
                if np.any(valid):
                    pushes[1:] = np.maximum(0.0, np.where(valid, (r_env + req_gap + 0.0006) - o_r[1:], 0.0))

                if in_s_az is not None:
                    s_grid = _sweep_ring_points(head, g)
                    k_ring = s_grid.shape[1]
                    so_az, so_z, so_r, so_u = medial_frame(head, world_to_local(head, s_grid[1:].reshape(-1, 3)))
                    s_env = _envelope_radii_vec(in_s_az, in_s_z, in_s_r, in_s_u, so_az, so_z, so_u, 4.8, z_surf_win)
                    s_def = np.where(s_env >= 0.0, (s_env + 0.0014 * hu_s) - so_r, 0.0).reshape(n - 1, k_ring)
                    pushes[1:] = np.maximum(pushes[1:], np.max(np.maximum(0.0, s_def), axis=1))

                if float(pushes.max()) < 1e-5:
                    continue
                moved_any = True
                _apply_rooted_radial_push(head, g, pushes, hu_s=hu_s)
                sw_cache.pop(g.lock_id, None)

        if scalp_clearance_fn is not None and pass_idx == 1:
            scalp_clearance_fn(guides)
        viol, _mg, _ms, _un = measure_overlap_violations(head, guides, layer_spacing_m)
        if viol == 0 and pass_idx >= 2 and (not moved_any or pass_idx >= 4):
            break

    # Final exact 3D swept-ribbon surgical pass + DAG radial re-enforcement (0 3D hits AND 0 order violations!)
    for _ in range(12):
        hits, outer_spans = _find_3d_swept_hits(guides, [_sweep_ring_points(head, g) for g in guides])
        viol, _mg, _ms, _un = measure_overlap_violations(head, guides, layer_spacing_m)
        if hits == 0 and viol == 0:
            break
        for lid, spans in outer_spans.items():
            g = by_id[lid]
            n, step_m = len(g.points), 0.0024 * hu_s
            pushes = np.zeros(n, dtype=np.float64)
            hit_zero = any(int(sp) == 0 for sp in spans)
            if hit_zero:
                pushes[0] = step_m
            for sp in spans:
                k0, k1 = max(1, int(sp)), min(n - 1, int(sp) + 1)
                pushes[k0], pushes[k1] = max(pushes[k0], step_m), max(pushes[k1], step_m)
            _apply_rooted_radial_push(head, g, pushes, hu_s=hu_s, max_root_gap_m=0.0150 if hit_zero else 0.0148, lift_root_on_zero=hit_zero)
        for out_gid, in_gids, az_win, base_gap_mm in OVERLAP_RULES:
            out_list, in_list = by_group.get(out_gid) or [], [g for ig in in_gids for g in (by_group.get(ig) or [])]
            if not out_list or not in_list:
                continue
            in_az, in_z, in_r, in_u = medial_frame(head, world_to_local(head, np.vstack([g.points[1:] for g in in_list])))
            for g in out_list:
                req_gap = _required_gap_profile_m(head, g, in_list, base_gap_mm, layer_spacing_m, len(g.points))
                o_az, o_z, o_r, o_u = medial_frame(head, world_to_local(head, g.points))
                r_env = _envelope_radii_vec(in_az, in_z, in_r, in_u, o_az[1:], o_z[1:], o_u[1:], az_win, z_win)
                pushes = np.zeros(len(g.points), dtype=np.float64)
                pushes[1:] = np.maximum(0.0, np.where(r_env >= 0.0, (r_env + req_gap + 0.0006) - o_r[1:], 0.0))
                if float(pushes.max()) >= 1e-5:
                    _apply_rooted_radial_push(head, g, pushes, hu_s=hu_s)
        if scalp_clearance_fn is not None:
            scalp_clearance_fn(guides)


def compute_baseline_delta_rms_mm(guides, baseline_guides):
    bmap = {g.lock_id: g.points for g in baseline_guides}
    sq = [float(np.mean(np.sum((g.points - bmap[g.lock_id]) ** 2, axis=1))) for g in guides if g.lock_id in bmap and bmap[g.lock_id].shape == g.points.shape]
    return round(math.sqrt(float(np.mean(sq))) * 1000.0, 3) if sq else 0.0
