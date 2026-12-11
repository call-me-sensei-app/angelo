# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Enhanced pure-Python hair lock geometry: single-spine locks, welded razor tips, compact profiles & closed crown poles.

Pure Python (no bpy, no numpy) so every geometry invariant is host-unit-testable in milliseconds.
"""

import math

from . import (
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_math as hmath,
    hair_sculpt_profiles as hprof,
)


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _smoothstep(t):
    s = _clamp(t, 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def build_single_spine_rails(
    spine_pts,
    width,
    *,
    n_u=3,
    root_scale=0.65,
    peak_t=0.38,
    tip_scale=0.04,
    arch_ratio=0.10,
    roll_deg=0.0,
    ref_center=None,
):
    """Generate ``n_u`` head-oriented curved ribbon rails along a single 3D hair lock spine.

    Unlike parallel-transport tube sweeps that can twist unexpectedly along tight 3D bends, each
    cross-section stays aligned tangent to ``ref_center`` (with optional explicit ``roll_deg``),
    keeping bangs, side waves, and rear drapes cleanly face-outward.
    """
    pts = [tuple(map(float, p)) for p in spine_pts]
    if len(pts) < 2:
        raise ValueError("Single-spine hair lock requires at least 2 points")
    w_base = float(width)
    if w_base <= 1e-6:
        raise ValueError("Single-spine hair lock requires positive single_spine_width")
    n_u = max(2, int(n_u))
    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)
    pt = _clamp(float(peak_t), 0.05, 0.92)
    rs = _clamp(float(root_scale), 0.05, 1.5)
    ts = _clamp(float(tip_scale), 0.0, 1.0)

    n = len(pts)
    rails = [[] for _ in range(n_u)]
    prev_side = None
    for i, p in enumerate(pts):
        t = i / float(n - 1)
        p_prev = pts[max(0, i - 1)]
        p_next = pts[min(n - 1, i + 1)]
        tang = hmath.v_norm(hmath.v_sub(p_next, p_prev))
        if hmath.v_len(tang) < 1e-6:
            tang = (0.0, 0.0, -1.0)

        out = hmath.v_sub(p, rc)
        if hmath.v_len(out) < 1e-5:
            out = (0.0, -1.0, 0.0)
        else:
            out = hmath.v_norm(out)
        # Project outward normal orthogonal to spine tangent.
        out_orth = hmath.v_sub(out, hmath.v_scale(tang, hmath.v_dot(out, tang)))
        if hmath.v_len(out_orth) < 1e-4:
            fb = (0.0, -1.0, 0.0) if abs(tang[1]) < 0.85 else (1.0, 0.0, 0.0)
            out_orth = hmath.v_sub(fb, hmath.v_scale(tang, hmath.v_dot(fb, tang)))
        out_orth = hmath.v_norm(out_orth)
        side = hmath.v_norm(hmath.v_cross(tang, out_orth))
        if prev_side is not None and hmath.v_dot(side, prev_side) < 0.0:
            side = hmath.v_scale(side, -1.0)
            out_orth = hmath.v_scale(out_orth, -1.0)
        prev_side = side

        if abs(float(roll_deg)) > 1e-4:
            ang = math.radians(float(roll_deg) * t)
            c, s = math.cos(ang), math.sin(ang)
            new_side = hmath.v_norm(hmath.v_add(hmath.v_scale(side, c), hmath.v_scale(out_orth, s)))
            new_out = hmath.v_norm(hmath.v_add(hmath.v_scale(side, -s), hmath.v_scale(out_orth, c)))
            side, out_orth = new_side, new_out

        if t < pt:
            s_w = rs + (1.0 - rs) * math.sin((t / pt) * 0.5 * math.pi)
        else:
            u = (t - pt) / max(1.0 - pt, 1e-6)
            s_w = ts + (1.0 - ts) * ((1.0 - (u ** 1.6)) ** 0.95)
        w_i = max(w_base * s_w, 0.0004)
        arch_h = w_i * float(arch_ratio) * (1.0 - 0.80 * (t ** 1.4))

        for k in range(n_u):
            u_s = (k / float(n_u - 1)) - 0.5
            dome = arch_h * (1.0 - (2.0 * u_s) ** 2)
            q = hmath.v_add(
                p,
                hmath.v_add(hmath.v_scale(side, u_s * w_i), hmath.v_scale(out_orth, dome)),
            )
            rails[k].append(q)
    return rails


def _target_u_count(profile, compact_profile):
    if compact_profile:
        return {"DIAMOND": 3, "CRESCENT": 5, "OVAL": 5, "FLAT_RIBBON": 3}.get(profile, 3)
    return {"DIAMOND": 5, "CRESCENT": 7, "OVAL": 7, "FLAT_RIBBON": 4}.get(profile, 5)


def extrude_wall_enhanced(
    grid_verts,
    n_u,
    n_v,
    *,
    thickness=0.018,
    profile="DIAMOND",
    root_taper=0.72,
    tip_taper=0.09,
    cyclic_u=False,
    ref_center=None,
    tip_collapse=False,
    tip_collapse_start=0.65,
    preserve_drawn_width=False,
    compact_profile=False,
    close_top_pole=False,
    flush_root_taper=False,
    root_bevel_v=0.14,
):
    """Extrude a ``(n_v, n_u)`` hair wall grid with optional razor tip collapse, compact profile,
    exact artist-width preservation, closed crown apex pole, and per-V ring groups for rigid clearance.
    """
    th = float(thickness)
    if th <= 1e-6:
        raise ValueError("extrude_wall_enhanced requires thickness > 0")
    if n_u < 2 or n_v < 2 or len(grid_verts) != n_u * n_v:
        raise ValueError("extrude_wall_enhanced requires a valid (n_v, n_u) vertex grid")

    n_u_orig = int(n_u)
    grid = [[tuple(map(float, grid_verts[iv * n_u + iu])) for iu in range(n_u)] for iv in range(n_v)]
    grid = hmath._refine_grid_u(grid, _target_u_count(profile, compact_profile), cyclic_u)
    n_v, n_u = len(grid), len(grid[0])

    collapse = bool(tip_collapse) and (not bool(cyclic_u)) and (n_v >= 3)
    c_start = _clamp(float(tip_collapse_start), 0.05, 0.95)

    # Width taper: smooth collapse to a sharp tip point (unless exact drawn edges are preserved) or legacy taper.
    if collapse and not preserve_drawn_width:
        tapered = []
        for iv in range(n_v):
            vf = iv / float(n_v - 1)
            if vf >= c_start:
                u = _clamp((vf - c_start) / max(1.0 - c_start, 1e-6), 0.0, 1.0)
                # Quadratic smooth convergence reaching exact 0 at iv == n_v - 1 (matches HairMesh collapse).
                rem = 1.0 - u
                w_scale = rem * (2.0 - rem)
                mid_pt = grid[iv][n_u // 2]
                tapered.append([hmath.v_lerp(mid_pt, p, w_scale) for p in grid[iv]])
            else:
                tapered.append(grid[iv])
        grid = tapered
    elif (not collapse) and (not cyclic_u) and (not preserve_drawn_width) and n_u_orig <= 3 and float(tip_taper) < 0.35:
        tapered = []
        for iv in range(n_v):
            vf = iv / float(n_v - 1)
            if vf > 0.66:
                st = _smoothstep((vf - 0.66) / 0.34)
                w_scale = 1.0 - 0.58 * st
                mid_pt = grid[iv][n_u // 2]
                tapered.append([hmath.v_lerp(mid_pt, p, w_scale) for p in grid[iv]])
            else:
                tapered.append(grid[iv])
        grid = tapered

    normals = hmath._grid_vertex_normals(grid, cyclic_u=cyclic_u, ref_center=ref_center)

    # Active body rows: when tip_collapse=True, final row (n_v - 1) becomes ONE welded razor tip vertex!
    body_v = (n_v - 1) if collapse else n_v
    front_verts, back_verts = [], []
    for iv in range(body_v):
        vf = iv / float(n_v - 1)
        th_eff = max(th * hmath.taper_envelope(vf, root_taper=root_taper, tip_taper=tip_taper), 1e-4)
        if flush_root_taper and (not cyclic_u) and float(root_bevel_v) > 1e-4 and vf < float(root_bevel_v):
            th_eff = max(th_eff * (0.18 + 0.82 * _smoothstep(vf / float(root_bevel_v))), 1e-4)
        if collapse and vf >= c_start:
            u = _clamp((vf - c_start) / max(1.0 - c_start, 1e-6), 0.0, 1.0)
            th_eff = max(th_eff * max(1.0 - u, 0.08), 1e-4)
        for iu in range(n_u):
            uf = 0.5 if cyclic_u else (iu / float(n_u - 1))
            f_off, b_off = hmath._profile_offsets(profile, uf, th_eff)
            p, n = grid[iv][iu], normals[iv][iu]
            front_verts.append(hmath.v_add(p, hmath.v_scale(n, f_off)))
            back_verts.append(hmath.v_add(p, hmath.v_scale(n, b_off)))

    n_grid = body_v * n_u
    verts = front_verts + back_verts

    tip_idx = None
    if collapse:
        tip_idx = len(verts)
        verts.append(grid[n_v - 1][n_u // 2])

    pole_f_idx = None
    pole_b_idx = None
    if cyclic_u and close_top_pole:
        pf = hmath.v_scale(
            tuple(sum(front_verts[iu][a] for iu in range(n_u)) for a in range(3)),
            1.0 / float(n_u),
        )
        pb = hmath.v_scale(
            tuple(sum(back_verts[iu][a] for iu in range(n_u)) for a in range(3)),
            1.0 / float(n_u),
        )
        pole_f_idx = len(verts)
        verts.append(pf)
        pole_b_idx = len(verts)
        verts.append(pb)

    faces, face_uvs = [], []
    n_u_segs = n_u if cyclic_u else (n_u - 1)
    u_denom, v_denom = float(n_u_segs), float(n_v - 1)
    front_flip = (
        hmath.v_dot(
            hmath._quad_normal(front_verts[0], front_verts[1], front_verts[n_u + 1], front_verts[n_u]),
            normals[0][0],
        ) < 0.0
    )

    def add_poly(poly, uvs):
        if front_flip:
            faces.append(tuple(reversed(poly)))
            face_uvs.append(tuple(reversed(uvs)))
        else:
            faces.append(poly)
            face_uvs.append(uvs)

    # Main body quads
    for iv in range(body_v - 1):
        v0, v1 = iv / v_denom, (iv + 1) / v_denom
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            fa, fb, fc, fd = iv * n_u + iu, iv * n_u + iun, (iv + 1) * n_u + iun, (iv + 1) * n_u + iu
            add_poly((fa, fb, fc, fd), ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
            add_poly(
                (n_grid + fa, n_grid + fd, n_grid + fc, n_grid + fb),
                ((1.0 - u0, v0), (1.0 - u0, v1), (1.0 - u1, v1), (1.0 - u1, v0)),
            )

    # Left and right side walls (for open U) — non-degenerate UV margin strips!
    if not cyclic_u:
        for iv in range(body_v - 1):
            v0, v1 = iv / v_denom, (iv + 1) / v_denom
            f0, f1 = iv * n_u, (iv + 1) * n_u
            add_poly((n_grid + f0, f0, f1, n_grid + f1), ((0.004, v0), (0.0, v0), (0.0, v1), (0.004, v1)))
            rf0, rf1 = f0 + (n_u - 1), f1 + (n_u - 1)
            add_poly((rf0, n_grid + rf0, n_grid + rf1, rf1), ((0.496, v0), (0.5, v0), (0.5, v1), (0.496, v1)))

    # Root cap (or closed top pole fan for cyclic_u crown domes!) — strictly positive UV area!
    if cyclic_u and close_top_pole:
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            add_poly((pole_f_idx, iun, iu), ((0.25, 0.0), (u1, 0.004), (u0, 0.004)))
            add_poly((pole_b_idx, n_grid + iu, n_grid + iun), ((0.75, 0.0), (1.0 - u0, 0.004), (1.0 - u1, 0.004)))
    else:
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            add_poly((iu, n_grid + iu, n_grid + iun, iun), ((u0, 0.0), (u0, 0.004), (u1, 0.004), (u1, 0.0)))

    # Tip: either welded single-vertex razor fan OR blunt tip cap
    tip_base = (body_v - 1) * n_u
    if collapse:
        v_pen = (body_v - 1) / v_denom
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            fa, fb = tip_base + iu, tip_base + iun
            add_poly((fa, fb, tip_idx), ((u0, v_pen), (u1, v_pen), (0.5 * (u0 + u1), 1.0)))
            add_poly(
                (n_grid + fb, n_grid + fa, tip_idx),
                ((1.0 - u1, v_pen), (1.0 - u0, v_pen), (1.0 - 0.5 * (u0 + u1), 1.0)),
            )
        # Side edge triangles closing the left & right seams right into the razor tip vertex!
        l0 = tip_base
        r0 = tip_base + (n_u - 1)
        add_poly((n_grid + l0, l0, tip_idx), ((0.004, v_pen), (0.0, v_pen), (0.002, 1.0)))
        add_poly((r0, n_grid + r0, tip_idx), ((0.496, v_pen), (0.5, v_pen), (0.498, 1.0)))
    else:
        for iu in range(n_u_segs):
            iun = (iu + 1) % n_u
            u0, u1 = 0.5 * (iu / u_denom), 0.5 * ((iu + 1) / u_denom)
            t0, t1 = tip_base + iu, tip_base + iun
            add_poly((t0, t1, n_grid + t1, n_grid + t0), ((u0, 1.0), (u1, 1.0), (u1, 0.996), (u0, 0.996)))

    # Build per-V ring groups for optional rigid-ring BVH clearance
    ring_groups = []
    for iv in range(body_v):
        vf = iv / v_denom
        idxs = [iv * n_u + iu for iu in range(n_u)] + [n_grid + iv * n_u + iu for iu in range(n_u)]
        if iv == 0 and pole_f_idx is not None:
            idxs.extend([pole_f_idx, pole_b_idx])
        ring_groups.append((vf, idxs))
    if tip_idx is not None:
        ring_groups.append((1.0, [tip_idx]))

    return {
        "verts": verts,
        "faces": faces,
        "face_uvs": face_uvs,
        "n_u": n_u,
        "n_v": n_v,
        "cyclic_u": bool(cyclic_u),
        "profile": profile,
        "tip_collapsed": collapse,
        "ring_groups": ring_groups,
    }


def build_artist_lock_data(
    curves_world,
    *,
    samples_v=14,
    extrude_thickness=0.018,
    profile="DIAMOND",
    root_taper=0.72,
    tip_taper=0.09,
    tip_collapse=False,
    tip_collapse_start=0.65,
    compact_profile=False,
    single_spine_width=0.0,
    roll_deg=0.0,
    custom_profile=None,
    profile_mid=None,
    profile_tip=None,
    extras=(),
    split_end_v=0.0,
    split_spread=0.028,
    loop_guide_zs=(),
    ref_center=None,
):
    """Build specialized artist locks: Y-branch split ends, custom 2D / 3-stage morphed profiles, or Extras stack.

    Returns ``data`` dict (matching ``extrude_wall_enhanced``) when a specialized artist mode is active,
    or ``None`` to fall through to standard multi-curve quad wall lofting.
    """
    has_split = float(split_end_v) > 1e-4
    has_custom = (custom_profile is not None) or (profile_mid is not None) or (profile_tip is not None)
    has_extras = bool(extras)
    if not (has_split or has_custom or has_extras):
        return None

    # Compute center spine from 1 curve or average of 2+ curves; estimate natural width from outer rails.
    resampled = [
        hbranch.resample_with_loop_guides(c, loop_guide_zs, samples_v=samples_v) if loop_guide_zs
        else hmath.resample_polyline(c, max(4, int(samples_v)), cyclic=False)
        for c in curves_world
    ]
    if len(resampled) == 1:
        spine = resampled[0]
        est_width = float(single_spine_width) if float(single_spine_width) > 1e-5 else max(0.036, float(extrude_thickness) * 2.4)
    else:
        spine = hbranch.average_polylines(resampled, samples_v=len(resampled[0]))
        mid_i = len(spine) // 2
        est_width = max(hmath.v_dist(resampled[0][mid_i], resampled[-1][mid_i]), 0.006)
        if float(single_spine_width) > 1e-5:
            est_width = float(single_spine_width)

    th = max(float(extrude_thickness), 0.008)
    if has_split:
        if has_extras:
            spine, _sc, _tw = hprof.apply_extras_to_spine(spine, extras, ref_center=ref_center)
        return hbranch.build_y_branch_lock(
            spine, width=est_width, thickness=th,
            split_v=float(split_end_v), spread=float(split_spread),
            root_taper=root_taper, tip_taper=tip_taper, compact=bool(compact_profile),
            ref_center=ref_center,
        )

    prof_root = custom_profile if custom_profile is not None else profile
    return hprof.sweep_custom_profile_lock(
        spine, width=est_width, thickness=th,
        profile_root=prof_root, profile_mid=profile_mid, profile_tip=profile_tip,
        root_taper=root_taper, tip_taper=tip_taper,
        tip_collapse=bool(tip_collapse), tip_collapse_start=tip_collapse_start,
        roll_deg=roll_deg, extras=extras, ref_center=ref_center,
    )


def _rot_axis(v, axis, angle_rad):
    if abs(angle_rad) < 1e-8:
        return v
    k = hmath.v_norm(axis)
    if hmath.v_len(k) < 1e-8:
        return v
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    kv = hmath.v_cross(k, v)
    kd = hmath.v_dot(k, v) * (1.0 - c)
    return (v[0] * c + kv[0] * s + k[0] * kd, v[1] * c + kv[1] * s + k[1] * kd, v[2] * c + kv[2] * s + k[2] * kd)


def apply_tip_curl_to_ring_points(
    ring_pts, ref_center, *, curl_out_m=0.0, curl_up_m=0.0, curl_side_m=0.0,
    arch_out_m=0.0, root_tuck_m=0.0, start_v=0.68, tuck_v=0.14,
    curl_roll_deg=0.0, curl_twist_deg=0.0, curl_belly_scale=1.0,
):
    """Apply smooth C2 crown tuck, mid-arch, and tangent-aligned 3D spiral/belly curl to world-space lock rings."""
    n = len(ring_pts)
    if n < 2:
        return [list(r) for r in ring_pts]
    rc = tuple(map(float, ref_center))
    sv, tv = _clamp(float(start_v), 0.25, 0.92), _clamp(float(tuck_v), 0.06, 0.35)
    roll_rad = math.radians(_clamp(float(curl_roll_deg), -270.0, 270.0))
    twist_rad = math.radians(_clamp(float(curl_twist_deg), -360.0, 360.0))
    belly = _clamp(float(curl_belly_scale), 0.6, 2.0)

    def _center_and_arc(rings):
        ctrs = [tuple(sum(p[a] for p in r) / float(max(len(r), 1)) for a in range(3)) for r in rings]
        cum = [0.0]
        for i in range(1, len(ctrs)):
            cum.append(cum[-1] + hmath.v_dist(ctrs[i - 1], ctrs[i]))
        tot = cum[-1]
        return ctrs, ([c / tot for c in cum] if tot > 1e-6 else [i / float(len(ctrs) - 1) for i in range(len(ctrs))])

    ctrs, s_frac = _center_and_arc(ring_pts)
    staged = []
    for gi, r in enumerate(ring_pts):
        vf, c = s_frac[gi], ctrs[gi]
        rad3 = hmath.v_norm(hmath.v_sub(c, rc), (0.0, 0.0, 1.0))
        rad = hmath.v_norm((c[0] - rc[0], c[1] - rc[1], 0.0), (0.0, 1.0, 0.0))
        sh = (0.0, 0.0, 0.0)
        if abs(root_tuck_m) >= 1e-6 and vf < tv:
            tr = _clamp(vf / tv, 0.0, 1.0)
            sh = hmath.v_sub(sh, hmath.v_scale(rad3, root_tuck_m * ((1.0 - tr) ** 3) * (1.0 + 3.0 * tr + 6.0 * tr * tr)))
        if abs(arch_out_m) >= 1e-6:
            sh = hmath.v_add(sh, hmath.v_scale(rad, arch_out_m * math.sin(math.pi * _clamp(vf, 0.0, 1.0))))
        staged.append([hmath.v_add(p, sh) for p in r] if hmath.v_len(sh) > 1e-8 else list(r))

    if max(abs(curl_out_m), abs(curl_up_m), abs(curl_side_m), abs(roll_rad), abs(twist_rad), abs(belly - 1.0)) < 1e-6:
        return staged
    ctrs, s_frac = _center_and_arc(staged)
    s0 = max(0, min(n - 2, max((i for i, sf in enumerate(s_frac) if sf <= sv), default=0)))
    rad0 = hmath.v_norm((ctrs[s0][0] - rc[0], ctrs[s0][1] - rc[1], 0.0), (0.0, 1.0, 0.0))
    flow0 = hmath.v_norm(hmath.v_sub(ctrs[min(n - 1, s0 + 1)], ctrs[max(0, s0 - 1)]), (0.0, 0.0, -1.0))
    binorm = hmath.v_norm(hmath.v_cross(flow0, rad0), (-rad0[1], rad0[0], 0.0))

    ts = [_clamp((sf - sv) / max(1.0 - sv, 1e-4), 0.0, 1.0) if sf > sv else 0.0 for sf in s_frac]
    thetas = [roll_rad * (t * t * (2.0 - t)) for t in ts]
    c_new = list(ctrs)
    if abs(roll_rad) >= 1e-6:
        for gi in range(s0 + 1, n):
            c_new[gi] = hmath.v_add(c_new[gi - 1], _rot_axis(hmath.v_sub(ctrs[gi], ctrs[gi - 1]), binorm, 0.5 * (thetas[gi - 1] + thetas[gi])))

    out = []
    for gi, r in enumerate(staged):
        t = ts[gi]
        if t <= 1e-7:
            out.append(r)
            continue
        c_old = ctrs[gi]
        rad = hmath.v_norm((c_old[0] - rc[0], c_old[1] - rc[1], 0.0), rad0)
        tan, w = (-rad[1], rad[0], 0.0), _smoothstep(t)
        dst_c = hmath.v_add(c_new[gi], hmath.v_add(
            hmath.v_scale(rad, curl_out_m * w), hmath.v_add((0.0, 0.0, curl_up_m * (t ** 3)), hmath.v_scale(tan, curl_side_m * w)),
        ))
        b_scale = 1.0 + (belly - 1.0) * (math.sin(math.pi * t) ** 1.15) if abs(belly - 1.0) >= 1e-6 else 1.0
        tang_i = hmath.v_norm(hmath.v_sub(c_new[min(n - 1, gi + 1)], c_new[max(0, gi - 1)]), flow0)
        tw_ang, th_i = twist_rad * w, thetas[gi]
        new_r = []
        for p in r:
            rel = _rot_axis(hmath.v_sub(p, c_old), binorm, th_i) if abs(th_i) >= 1e-6 else hmath.v_sub(p, c_old)
            if abs(tw_ang) >= 1e-6:
                rel = _rot_axis(rel, tang_i, tw_ang)
            if abs(b_scale - 1.0) >= 1e-6:
                rel = hmath.v_scale(rel, b_scale)
            new_r.append(hmath.v_add(dst_c, rel))
        out.append(new_r)
    return out
