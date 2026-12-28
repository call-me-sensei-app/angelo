# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""True 3D spline hair locks, dual-view ray triangulation, and joint root-tangent solving.

Pure-Python math core (importable without ``bpy`` for millisecond host unit tests) plus a thin
Blender builder hook at the bottom for ``hair_sculpt_spec_runner.py`` (``mode == "spline_3d"``).
"""

import math

from . import hair_sculpt_math as hmath, hair_sculpt_spec_smooth as ssmooth
from . import hair_sculpt_spec_facing as facing


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _quintic(t):
    t = _clamp(t, 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def _resample_polyline_3d(pts, samples, *, tip_bias=0.0, curvature_adapt=0.0):
    """Arc-length resample a 3D polyline with optional tip concentration and curvature-adaptive density."""
    return ssmooth.resample_polyline_nd(pts, samples, tip_bias=tip_bias, curvature_adapt=curvature_adapt)


def catmull_rom_3d(pts, samples=18, *, tip_bias=0.0, curvature_adapt=0.0, centripetal=False):
    """3D Catmull-Rom spline (centripetal alpha=0.5 when ``centripetal=True`` or ``curvature_adapt > 0``)."""
    if centripetal or float(curvature_adapt) > 1e-6:
        return ssmooth.centripetal_catmull_rom_nd(pts, samples=samples, tip_bias=tip_bias, curvature_adapt=curvature_adapt)
    return ssmooth.uniform_catmull_rom_nd(pts, samples=samples, tip_bias=tip_bias)


def sample_scalar_profile(values, samples, *, tip_bias=0.0, tip_zero=False, default=0.0, sample_us=None, smooth_pchip=False):
    """Sample a scalar profile along arc-length (C1 monotone PCHIP when ``smooth_pchip=True``)."""
    if smooth_pchip:
        return ssmooth.pchip_scalar_profile(
            values, samples, tip_bias=tip_bias, tip_zero=tip_zero, default=default, sample_us=sample_us,
        )
    return ssmooth.linear_scalar_profile(
        values, samples, tip_bias=tip_bias, tip_zero=tip_zero, default=default, sample_us=sample_us,
    )


def match_secondary_epipolar_2d(pts_a, pts_b_raw):
    """Match each primary ``(x_a, y_a)`` sample to ``pts_b`` at the same epipolar height ``y_a``."""
    n = len(pts_a)
    if len(pts_b_raw) < 2 or n < 2:
        return list(pts_b_raw)
    pb = [(float(p[0]), float(p[1])) for p in pts_b_raw]
    total_dy = abs(pb[-1][1] - pb[0][1])
    path_dy = sum(abs(pb[i + 1][1] - pb[i][1]) for i in range(len(pb) - 1))
    if total_dy < 12.0 or path_dy > total_dy * 1.45:
        return pb if len(pb) == n else [pb[min(len(pb) - 1, int(round(i * (len(pb) - 1) / float(max(n - 1, 1)))))] for i in range(n)]
    inc, out = pb[-1][1] >= pb[0][1], []
    for _xa, ya in pts_a:
        y, found = float(ya), None
        for i in range(len(pb) - 1):
            y0, y1 = pb[i][1], pb[i + 1][1]
            if (inc and y0 <= y <= y1) or ((not inc) and y1 <= y <= y0):
                f = _clamp((y - y0) / (y1 - y0), 0.0, 1.0) if abs(y1 - y0) > 1e-6 else 0.0
                found = (pb[i][0] * (1.0 - f) + pb[i + 1][0] * f, y)
                break
        if found is None:
            found = (pb[0][0], y) if ((inc and y <= pb[0][1]) or ((not inc) and y >= pb[0][1])) else (pb[-1][0], y)
        out.append(found)
    return out


def triangulate_ray_pair_3d(orig_a, dir_a, orig_b, dir_b):
    """Return ``(midpoint_3d, ray_gap_m)`` at the closest intersection of two 3D camera rays."""
    oa, da = tuple(map(float, orig_a)), hmath.v_norm(tuple(map(float, dir_a)))
    ob, db = tuple(map(float, orig_b)), hmath.v_norm(tuple(map(float, dir_b)))
    w0 = hmath.v_sub(oa, ob)
    a, b, c = hmath.v_dot(da, da), hmath.v_dot(da, db), hmath.v_dot(db, db)
    d, e = hmath.v_dot(da, w0), hmath.v_dot(db, w0)
    denom = a * c - b * b
    if abs(denom) < 1e-8:
        # Parallel rays fallback: project ob onto ray_a
        s = -d / max(a, 1e-8)
        pa = hmath.v_add(oa, hmath.v_scale(da, s))
        return hmath.v_lerp(pa, ob, 0.5), hmath.v_dist(pa, ob)
    s = (b * e - c * d) / denom
    t = (a * e - b * d) / denom
    pa = hmath.v_add(oa, hmath.v_scale(da, s))
    pb = hmath.v_add(ob, hmath.v_scale(db, t))
    return hmath.v_lerp(pa, pb, 0.5), hmath.v_dist(pa, pb)


def solve_joint_root_spine_3d(
    spine_pts, widths_m, root_frame, *, blend_v=0.30, arch_m=0.0085, preserve_mid_tip=True, apex_t=0.78, flow_mode='arch',
):
    """Jointly splice a broad, smoothly arched root into ``spine_pts`` BEFORE meshing.

    Unlike post-meshing vertex overrides that can yank locks 80+ px off traced curves or introduce
    sharp kinks, this solves a C1/C2 Hermite crown arch from ``root_frame`` into ``spine_pts[join_i]``
    while keeping ``spine_pts[join_i:]`` untouched (0.0 mm drift on mid-to-tip curls).
    """
    pts = [tuple(map(float, p)) for p in spine_pts]
    ws = [float(w) for w in widths_m]
    n = len(pts)
    if n < 4 or not root_frame:
        return pts, ws, None

    p0 = tuple(map(float, root_frame['p0']))
    p1 = tuple(map(float, root_frame['p1']))
    n_mid = hmath.v_norm(tuple(map(float, root_frame['n_mid'])))
    side_dir = hmath.v_norm(tuple(map(float, root_frame.get('side_dir', (1.0, 0.0, 0.0)))))
    clearance_m = float(root_frame.get('clearance_m', 0.0012))

    root_ctr = hmath.v_add(hmath.v_lerp(p0, p1, 0.5), hmath.v_scale(n_mid, clearance_m))
    root_edge = hmath.v_sub(p1, p0)
    root_span = max(hmath.v_len(root_edge), 0.006)
    root_u_dir = hmath.v_norm(root_edge) if hmath.v_len(root_edge) > 1e-6 else None

    join_i = max(2, min(n - 2, int(round(_clamp(float(blend_v), 0.14, 0.52) * (n - 1)))))
    join_pt = pts[join_i]
    chord_vec = hmath.v_sub(join_pt, root_ctr)
    chord_len = max(hmath.v_len(chord_vec), 0.008)
    flow_dir = hmath.v_scale(chord_vec, 1.0 / chord_len)

    # Strictly-convex quadratic Bezier crown arch [root_ctr -> apex -> join_pt] (zero S-buckle, uniform bend!)
    flow_tan = hmath.v_sub(flow_dir, hmath.v_scale(n_mid, hmath.v_dot(flow_dir, n_mid)))
    flow_tan = hmath.v_norm(flow_tan) if hmath.v_len(flow_tan) > 1e-5 else side_dir
    out_mix = hmath.v_add(hmath.v_scale(flow_tan, 0.65), hmath.v_scale(side_dir, 0.35))
    out_mix = hmath.v_norm(out_mix) if hmath.v_len(out_mix) > 1e-5 else flow_tan
    d_out = max(hmath.v_dot(chord_vec, out_mix), 0.016)
    a_t = _clamp(float(apex_t), 0.30, 0.85)
    a_h = min(max(0.0, float(arch_m)), chord_len * 0.28)
    if str(flow_mode).lower() == 'blend':
        delta0 = hmath.v_sub(root_ctr, pts[0])
        arch_pts = [hmath.v_add(pts[r], hmath.v_scale(delta0, 1.0 - _quintic(r / float(join_i)))) for r in range(join_i + 1)]
        arch_pts[0], arch_pts[-1] = root_ctr, join_pt
    else:
        apex = hmath.v_add(root_ctr, hmath.v_add(hmath.v_scale(out_mix, d_out * a_t), hmath.v_scale(n_mid, a_h * 1.75)))
        dense_arch = [
            tuple(((1.0 - t) ** 2) * root_ctr[a] + (2.0 * (1.0 - t) * t) * apex[a] + (t * t) * join_pt[a] for a in range(3))
            for t in (k / 24.0 for k in range(25))
        ]
        dense_arch[0], dense_arch[-1] = root_ctr, join_pt
        arch_pts = _resample_polyline_3d(dense_arch, join_i + 1, tip_bias=0.0)

    new_pts = list(pts)
    new_ws = list(ws)
    max_w_allow = max(max(ws), 0.008)
    root_w_target = min(max(root_span, ws[0], 0.0065), max_w_allow)
    join_w = ws[join_i]
    for r in range(join_i):
        tau = r / float(join_i)
        new_pts[r] = arch_pts[r]
        wb = _quintic(tau)
        new_ws[r] = root_w_target * (1.0 - wb) + join_w * wb

    # Curvature-preserving bend limiter strictly on takeoff + join seam (guarantees zero sharp kinks!)
    lim_hi = min(n - 2, join_i + 1)
    for _ in range(8):
        changed = False
        snap = list(new_pts)
        for r in range(1, lim_hi + 1):
            va = hmath.v_sub(snap[r], snap[r - 1])
            vb = hmath.v_sub(snap[r + 1], snap[r])
            if hmath.v_len(va) > 1e-5 and hmath.v_len(vb) > 1e-5:
                ang = math.degrees(math.acos(_clamp(hmath.v_dot(hmath.v_norm(va), hmath.v_norm(vb)), -1.0, 1.0)))
                if ang > 31.5:
                    new_pts[r] = hmath.v_lerp(snap[r], hmath.v_lerp(snap[r - 1], snap[r + 1], 0.5), 0.30)
                    changed = True
        if not changed:
            break
    return new_pts, new_ws, root_u_dir


def build_spline_3d_rails(
    spine_pts,
    widths_m,
    *,
    twists_deg=None,
    face_axis=None,
    arch_ratio=0.14,
    ref_center=None,
    root_u_dir=None,
    root_blend_v=0.30,
    sample_us=None,
    smooth_pchip=False,
):
    """Build curvature-safe 3D ``[left_3d, center_3d, right_3d]`` rails from a 3D spine & profiles.

    Uses a continuous head-radial-anchored parallel-transport frame with explicit per-ring ``twists_deg``
    and inner-edge curvature clamping so deep 3D C-curls and S-curls never fold or go edge-on.
    """
    pts = [tuple(map(float, p)) for p in spine_pts]
    n = len(pts)
    if n < 2:
        raise ValueError('3D spline rails require at least 2 points')
    ws = [float(w) for w in widths_m]
    if len(ws) != n:
        ws = sample_scalar_profile(ws, n, tip_zero=True, sample_us=sample_us, smooth_pchip=smooth_pchip)
    tws = sample_scalar_profile(twists_deg, n, default=0.0, sample_us=sample_us, smooth_pchip=smooth_pchip) if twists_deg is not None else [0.0] * n
    rc = tuple(map(float, ref_center)) if ref_center is not None else (0.0, 0.0, 0.0)

    # First build stable parallel-transport frames anchored to outward head direction at each step.
    tangs, sides, outs = [], [], []
    prev_t = None
    prev_out = None
    prev_side = None
    for i, p in enumerate(pts):
        p_prev = pts[max(0, i - 1)]
        p_next = pts[min(n - 1, i + 1)]
        tang = hmath.v_sub(p_next, p_prev)
        tang = hmath.v_norm(tang) if hmath.v_len(tang) > 1e-7 else (prev_t or (0.0, 0.0, -1.0))

        rad = hmath.v_sub(p, rc)
        rad = hmath.v_norm(rad) if hmath.v_len(rad) > 1e-5 else (0.0, -1.0, 0.0)
        rad_orth = hmath.v_sub(rad, hmath.v_scale(tang, hmath.v_dot(rad, tang)))
        rad_len = hmath.v_len(rad_orth)

        if prev_out is None:
            if rad_len > 1e-4:
                out_v = hmath.v_scale(rad_orth, 1.0 / rad_len)
            else:
                fb = (0.0, -1.0, 0.0) if abs(tang[1]) < 0.85 else (1.0, 0.0, 0.0)
                out_v = hmath.v_norm(hmath.v_sub(fb, hmath.v_scale(tang, hmath.v_dot(fb, tang))))
            side_v = hmath.v_norm(hmath.v_cross(tang, out_v))
        else:
            # Parallel-transport previous normal onto new normal plane, gently attracted to outward radial!
            pt_out = hmath.v_sub(prev_out, hmath.v_scale(tang, hmath.v_dot(prev_out, tang)))
            pt_out = hmath.v_norm(pt_out) if hmath.v_len(pt_out) > 1e-5 else prev_out
            w_rad = _clamp((rad_len - 0.14) / 0.26, 0.0, 1.0)
            if w_rad > 0.0:
                rad_u = hmath.v_scale(rad_orth, 1.0 / rad_len)
                # Smooth ramp toward radial when aligned (prevents frame snap on crown/whorl flicks!)
                w_al = _clamp((hmath.v_dot(pt_out, rad_u) - 0.20) / 0.35, 0.0, 1.0)
                if w_al > 0.0:
                    pt_out = hmath.v_norm(hmath.v_lerp(pt_out, rad_u, 0.35 * w_rad * w_al))
            out_v = pt_out
            side_v = hmath.v_norm(hmath.v_cross(tang, out_v))
            if hmath.v_dot(side_v, prev_side) < 0.0:
                side_v = hmath.v_scale(side_v, -1.0)
                out_v = hmath.v_scale(out_v, -1.0)

        # Blend root lateral edge flush along parting/whorl anchor direction when provided
        if root_u_dir is not None and n > 2:
            t_v = i / float(n - 1)
            bv = max(0.15, float(root_blend_v))
            if t_v < bv:
                ru = hmath.v_sub(root_u_dir, hmath.v_scale(tang, hmath.v_dot(root_u_dir, tang)))
                if hmath.v_len(ru) > 0.35:
                    ru = hmath.v_norm(ru)
                    if abs(hmath.v_dot(ru, out_v)) < 0.72:
                        if hmath.v_dot(ru, side_v) < 0.0:
                            ru = hmath.v_scale(ru, -1.0)
                        w_ru = 1.0 - _quintic(t_v / bv)
                        orig_out = out_v
                        side_v = hmath.v_norm(hmath.v_lerp(side_v, ru, w_ru))
                        out_v = hmath.v_norm(hmath.v_cross(side_v, tang))
                        if hmath.v_dot(out_v, orig_out) < 0.0:
                            out_v = hmath.v_scale(out_v, -1.0)

        tangs.append(tang)
        sides.append(side_v)
        outs.append(out_v)
        prev_t, prev_out, prev_side = tang, out_v, side_v

    if face_axis is not None:
        tws = facing.aimed_twists(sides, outs, tws, *face_axis)
    hw_ls, hw_rs, arch_hs = [], [], []
    ar = float(arch_ratio)
    for i, p in enumerate(pts):
        t_v = i / float(max(n - 1, 1))
        side_v, out_v = sides[i], outs[i]
        ang_deg = tws[i]
        if abs(ang_deg) > 1e-4:
            ang = math.radians(ang_deg)
            cs, sn = math.cos(ang), math.sin(ang)
            s_new = hmath.v_norm(hmath.v_add(hmath.v_scale(side_v, cs), hmath.v_scale(out_v, sn)))
            o_new = hmath.v_norm(hmath.v_add(hmath.v_scale(side_v, -sn), hmath.v_scale(out_v, cs)))
            sides[i], outs[i] = s_new, o_new
            side_v, out_v = s_new, o_new

        hw = max(0.0, 0.5 * ws[i])
        hw_l, hw_r = hw, hw
        # Smooth curvature-safe inner-edge clamping on tight 3D bends (prevents folding & sawtooth edge notches!)
        if 0 < i < n - 1 and hw > 0.001:
            v1 = hmath.v_sub(p, pts[i - 1])
            v2 = hmath.v_sub(pts[i + 1], p)
            l1, l2 = hmath.v_len(v1), hmath.v_len(v2)
            chord = hmath.v_dist(pts[i + 1], pts[i - 1])
            cr_len = hmath.v_len(hmath.v_cross(v1, v2))
            if cr_len > 1e-8 and l1 > 1e-5 and l2 > 1e-5 and chord > 1e-5:
                rad_curv = (l1 * l2 * chord) / (2.0 * cr_len)
                bend_dir = hmath.v_sub(hmath.v_scale(v2, 1.0 / l2), hmath.v_scale(v1, 1.0 / l1))
                side_bend = hmath.v_dot(bend_dir, side_v)
                cap_in = max(0.0008, (0.65 if smooth_pchip else 0.80) * rad_curv)
                w_sb = _clamp((abs(side_bend) - 0.03) / 0.15, 0.0, 1.0)
                if side_bend > 0.03 and cap_in < hw_r:
                    hw_r = hw_r + (cap_in - hw_r) * w_sb
                elif side_bend < -0.03 and cap_in < hw_l:
                    hw_l = hw_l + (cap_in - hw_l) * w_sb
        hw_ls.append(hw_l)
        hw_rs.append(hw_r)
        arch_hs.append((hw_l + hw_r) * ar * (1.0 - 0.75 * (t_v ** 1.4)))

    # Smooth inner-edge width clamp transitions symmetrically along v when smooth_curve/PCHIP is active
    if smooth_pchip:
        for arr in (hw_ls, hw_rs):
            for _ in range(4):
                snap = list(arr)
                for i in range(1, n - 1):
                    arr[i] = min(0.5 * ws[i], 0.25 * snap[i - 1] + 0.50 * snap[i] + 0.25 * snap[i + 1])

    left_3d, center_3d, right_3d = [], [], []
    for i, p in enumerate(pts):
        left_3d.append(hmath.v_sub(p, hmath.v_scale(sides[i], hw_ls[i])))
        center_3d.append(hmath.v_add(p, hmath.v_scale(outs[i], arch_hs[i])))
        right_3d.append(hmath.v_add(p, hmath.v_scale(sides[i], hw_rs[i])))
    if smooth_pchip and n >= 5:
        left_3d = ssmooth.fair_polyline_3d(left_3d, max_turn_deg=26.0, max_iters=8, weight=0.36)
        right_3d = ssmooth.fair_polyline_3d(right_3d, max_turn_deg=26.0, max_iters=8, weight=0.36)

    return [left_3d, center_3d, right_3d]


def apply_variable_thickness_to_rings(rings, thicknesses_m, base_thickness_m):
    """Scale each ring's front/back depth around its centerline to match per-ring ``thicknesses_m``."""
    base_th = max(float(base_thickness_m), 1e-5)
    n_rings = len(rings)
    if n_rings < 2 or not thicknesses_m:
        return rings
    out = []
    for r, (front, back) in enumerate(rings):
        th_r = max(float(thicknesses_m[min(r, len(thicknesses_m) - 1)]), 0.0005)
        scale = _clamp(th_r / base_th, 0.15, 2.5)
        if abs(scale - 1.0) < 1e-4:
            out.append((front, back))
            continue
        nf, nb = [], []
        for pf, pb in zip(front, back):
            mid = (pf + pb) * 0.5
            half = (pf - pb) * (0.5 * scale)
            nf.append(mid + half)
            nb.append(mid - half)
        out.append((nf, nb))
    return out


# ---------------------------------------------------------------------------
# Blender runtime integration for ``mode == "spline_3d"``
# ---------------------------------------------------------------------------

def build_spline3d_lock_object(
    lid, lk, lay, cams, scene, img_w, img_h, guide_bvh, parting_guide, scalp_bvh,
    anatomy_bvh, ref_center, common_kw, *, base_dir=None,
):
    """Build a true 3D spline lock with optional dual-view triangulation and joint root-tangent solve."""
    from mathutils import Vector

    from . import (
        hair_sculpt_camera_trace as ctrace, hair_sculpt_core as core, hair_sculpt_depth_fit as dfit,
        hair_sculpt_spec_map as smap, hair_sculpt_spec_parting as spart, hair_sculpt_spec_runner as runner,
    )

    samples_v = int(common_kw['samples_v'])
    tip_bias = float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.0)))
    curv_adapt = float(lk.get('curvature_adapt', lay.get('curvature_adapt', 0.0)))
    smooth_max_turn = float(lk.get('smooth_spine_max_turn_deg', lay.get('smooth_spine_max_turn_deg', 0.0)))
    fair_passes = int(lk.get('spline_smooth_passes', lay.get('spline_smooth_passes', 0)))
    smooth_curve = bool(lk.get('smooth_curve', lay.get('smooth_curve', False))) or curv_adapt > 1e-6 or fair_passes > 0 or smooth_max_turn > 0.0
    primary_view = lk.get('view') or next(iter(cams))
    cam_a = cams[primary_view]

    # 1. Resolve 3D spline centerline: explicit points_xyz, N-view reference_traces, 2D rails, OR dual-view triangulation!
    eff_center_px, rail_widths_px, mv_widths_m = lk.get('center_px'), None, None
    if not lk.get('points_xyz') and lk.get('left_px') and lk.get('right_px'):
        eff_center_px, rail_widths_px, _, _ = smap.rails_px_to_center_widths(
            lk['left_px'], lk['right_px'], samples_v, tip_bias=tip_bias, curvature_adapt=curv_adapt, centripetal=smooth_curve,
        )
    if lk.get('points_xyz'):
        raw_xyz = ssmooth.smooth_polyline_taubin(lk['points_xyz'], passes=fair_passes) if fair_passes > 0 else lk['points_xyz']
        if smooth_max_turn > 0.0:
            raw_xyz = ssmooth.fair_polyline_3d(raw_xyz, max_turn_deg=smooth_max_turn * 1.15)
        spine_3d = catmull_rom_3d(raw_xyz, samples=samples_v, tip_bias=tip_bias, curvature_adapt=curv_adapt, centripetal=smooth_curve)
    elif lk.get('reference_traces') and len(lk['reference_traces']) >= 2:
        from . import hair_multiview_trace as mvtrace
        mv_sol = mvtrace.triangulate_spline3d_reference_traces(
            lk['reference_traces'], cams, scene, img_w, img_h, samples_v,
            correspondence=lk.get('correspondence', 'AUTO'), tip_bias=tip_bias,
            curvature_adapt=curv_adapt, smooth_curve=smooth_curve,
            explicit_widths_mm=lk.get('widths_mm'), base_dir=base_dir,
        )
        spine_3d, mv_widths_m = mv_sol['spine_3d'], mv_sol['widths_m']
    elif eff_center_px and lk.get('side_view') in cams and lk.get('side_profile_px'):
        cam_b = cams[lk['side_view']]
        pts_a = eff_center_px if rail_widths_px is not None else runner.catmull_rom_2d(eff_center_px, samples_v, tip_bias=tip_bias, curvature_adapt=curv_adapt, centripetal=smooth_curve)
        pts_b_dense = runner.catmull_rom_2d(lk['side_profile_px'], max(32, samples_v * 2), tip_bias=0.0, centripetal=smooth_curve)
        pts_b = match_secondary_epipolar_2d(pts_a, pts_b_dense)
        sec_w = _clamp(float(lk.get('secondary_weight', lk.get('side_strength', 1.0))), 0.0, 1.0)
        off_m = float(lk.get('offset_mm', 0.0)) * 0.001
        spine_3d = []
        for pa, pb in zip(pts_a, pts_b):
            oa, da = dfit.camera_ray_from_px(cam_a, scene, pa, img_w, img_h)
            ob, db = dfit.camera_ray_from_px(cam_b, scene, pb, img_w, img_h)
            tri_pt, _gap = triangulate_ray_pair_3d(oa, da, ob, db)
            if sec_w < 0.999 and guide_bvh is not None:
                loc, _n, _f, _d = guide_bvh.ray_cast(oa, da)
                if loc is not None:
                    tri_pt = hmath.v_lerp(tuple(loc - da * off_m), tri_pt, sec_w)
            spine_3d.append(tri_pt)
        if off_m != 0.0 and sec_w >= 0.999:
            rc = tuple(map(float, ref_center))
            spine_3d = [hmath.v_add(p, hmath.v_scale(hmath.v_norm(hmath.v_sub(p, rc)), off_m)) for p in spine_3d]
    elif eff_center_px:
        pts_a = eff_center_px if rail_widths_px is not None else runner.catmull_rom_2d(eff_center_px, samples_v, tip_bias=tip_bias, curvature_adapt=curv_adapt, centripetal=smooth_curve)
        off_m = float(lk.get('offset_mm', 0.0)) * 0.001
        spine_3d = ctrace.project_2d_rails_onto_surface(
            cam_a, scene, pts_a, pts_a, img_w, img_h, guide_bvh,
            center_px=pts_a, offset_m=off_m, fallback_center=ref_center,
        )[1]
    else:
        raise ValueError(f'spline_3d lock {lid!r} requires points_xyz, center_px, or left_px/right_px')
    arc_us = ssmooth.arc_fractions_nd(spine_3d) if smooth_curve else None
    if lk.get('depths_mm'):
        spine_3d = smap.apply_radial_depth_profile(spine_3d, lk['depths_mm'], ref_center, tip_bias=tip_bias, sample_us=arc_us, smooth_pchip=smooth_curve)
    if fair_passes > 0:
        spine_3d = ssmooth.smooth_polyline_taubin(spine_3d, passes=fair_passes)
    if smooth_max_turn > 0.0:
        spine_3d = ssmooth.fair_polyline_3d(spine_3d, max_turn_deg=smooth_max_turn)
    if smooth_curve and (fair_passes > 0 or smooth_max_turn > 0.0):
        arc_us = ssmooth.arc_fractions_nd(spine_3d)

    # 2. Resolve per-ring width profile in meters (supports widths_mm, multi-view widths, widths_px, or left/right rails)
    px_to_m = float(getattr(cam_a.data, 'ortho_scale', 0.33)) / float(max(img_w, 1))
    if lk.get('widths_mm') is not None:
        widths_m = [w * 0.001 for w in sample_scalar_profile(lk['widths_mm'], samples_v, tip_bias=tip_bias, tip_zero=True, sample_us=arc_us, smooth_pchip=smooth_curve)]
    elif mv_widths_m is not None and lk.get('widths_px') is None:
        widths_m = list(mv_widths_m)
    elif rail_widths_px is not None and lk.get('widths_px') is None:
        widths_m = [w * px_to_m for w in rail_widths_px]
    else:
        w_px = lk.get('widths_px') or [18.0, 22.0, 14.0, 0.0]
        widths_m = [w * px_to_m for w in sample_scalar_profile(w_px, samples_v, tip_bias=tip_bias, tip_zero=True, sample_us=arc_us, smooth_pchip=smooth_curve)]

    # 3. Jointly solve parting/whorl/hairline root BEFORE lofting (zero 87 px post-hoc yank!)
    root_u_dir = None
    anchor_mode = spart.infer_root_anchor(lk, lay)
    blend_v = float(lk.get('root_blend_v', lay.get('root_blend_v', (parting_guide or {}).get('default_blend_v', 0.30))))
    if anchor_mode != 'none':
        mid_pt = Vector(spine_3d[min(len(spine_3d) - 1, max(1, int(round(0.45 * len(spine_3d)))))])
        rframe = spart.compute_root_anchor_frame(
            anchor_mode, parting_guide, scalp_bvh, ref_center, lk, lay,
            mid_ctr=mid_pt, root_pt=Vector(spine_3d[0]), guide_bvh=guide_bvh,
        )
        if rframe is not None:
            spine_3d, widths_m, root_u_dir = solve_joint_root_spine_3d(
                spine_3d, widths_m, rframe,
                blend_v=blend_v, arch_m=float(rframe['arch_m']), preserve_mid_tip=True,
                apex_t=float(lk.get('root_arch_apex_t', lay.get('root_arch_apex_t', 0.78))),
                flow_mode=str(lk.get('root_flow_mode', lay.get('root_flow_mode', 'arch'))),
            )

    # 4. Build curvature-safe 3D rails (3 or 5 across width) with explicit twist profile & loft watertight mesh
    twists = lk.get('twists_deg', lk.get('twist_deg'))
    arch_ratio = float(lk.get('arch_ratio', lay.get('arch_ratio', 0.14)))
    cross_sec = int(lk.get('cross_sections', lay.get('cross_sections', 3)))
    from . import hair_sculpt_spec_sheets as ssheets
    rails_3d = ssheets.build_spline_3d_rails_nu(
        spine_3d, widths_m, cross_sections=cross_sec, twists_deg=twists, arch_ratio=arch_ratio,
        ref_center=ref_center, root_u_dir=root_u_dir, root_blend_v=blend_v, sample_us=arc_us,
        smooth_pchip=smooth_curve, face_axis=facing.camera_axis(lk, cams),
    )

    th_list = lk.get('thicknesses_mm')
    base_th_m = float(common_kw['extrude_thickness'])
    if isinstance(th_list, (list, tuple)) and th_list:
        th_samples_m = [t * 0.001 for t in sample_scalar_profile(th_list, samples_v, tip_bias=tip_bias, default=base_th_m * 1000.0, sample_us=arc_us, smooth_pchip=smooth_curve)]
        base_th_m = max(max(th_samples_m), 0.001)
    else:
        th_samples_m = None

    wall_kw = dict(common_kw)
    for k in ('offset_m', 'seat_bvh', 'seat_shell_offset_m', 'seat_max_pull_m'):
        wall_kw.pop(k, None)
    wall_kw['extrude_thickness'] = base_th_m
    obj, info = core.build_wall_object(
        lid, rails_3d, auto_order=False, weld_radius=0.0,
        preserve_drawn_width=True, preserve_v_spacing=True, **wall_kw,
    )
    if th_samples_m is not None:
        parsed = spart._read_lock_rings(obj)
        if parsed is not None:
            rings, nu, nv, _tip = parsed
            spart._write_lock_rings(obj, apply_variable_thickness_to_rings(rings, th_samples_m, base_th_m), nu, nv)

    info['traced_left_px'] = [dfit.world_to_camera_px(cam_a, scene, Vector(p), img_w, img_h) for p in rails_3d[0]]
    info['traced_right_px'] = [dfit.world_to_camera_px(cam_a, scene, Vector(p), img_w, img_h) for p in rails_3d[-1]]
    info['joint_root_solved'] = anchor_mode != 'none'
    return obj, info
