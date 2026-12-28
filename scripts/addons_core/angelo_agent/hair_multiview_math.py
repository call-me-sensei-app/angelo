# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python N-view hair lock triangulation, de-foreshortening, and turnaround geometry math.

Zero ``bpy`` and zero ``numpy`` imports so host unit tests run in milliseconds and artist scripts
or Blender operators share one deterministic cross-platform solver (macOS, Windows, Linux).
"""

import math

from . import (
    hair_sculpt_math as hmath,
    hair_sculpt_spec_smooth as ssmooth,
    hair_sculpt_spec_spline3d as s3d,
)

# Canonical turnaround angles: (id, yaw_deg_from_front, display_label, is_top)
TURNAROUND_ANGLES = (
    ("FRONT", 0.0, "FRONT 0", False),
    ("FRONT_LEFT", 45.0, "3/4 L 45", False),
    ("LEFT", 90.0, "LEFT 90", False),
    ("BACK_LEFT", 135.0, "BACK L 135", False),
    ("BACK", 180.0, "BACK 180", False),
    ("BACK_RIGHT", 225.0, "BACK R 225", False),
    ("RIGHT", 270.0, "RIGHT 270", False),
    ("FRONT_RIGHT", 315.0, "3/4 R 315", False),
    ("TOP", 0.0, "TOP", True),
)

_ANGLE_ALIASES = {
    "FRONT": "FRONT", "0": "FRONT", "000": "FRONT", "F": "FRONT",
    "FRONT_LEFT": "FRONT_LEFT", "3/4_LEFT": "FRONT_LEFT", "THREE_QUARTER_LEFT": "FRONT_LEFT",
    "3Q_LEFT": "FRONT_LEFT", "045": "FRONT_LEFT", "45": "FRONT_LEFT", "FL": "FRONT_LEFT",
    "LEFT": "LEFT", "SIDE_LEFT": "LEFT", "090": "LEFT", "90": "LEFT", "L": "LEFT", "SIDE": "LEFT",
    "BACK_LEFT": "BACK_LEFT", "135": "BACK_LEFT", "BL": "BACK_LEFT",
    "BACK": "BACK", "180": "BACK", "B": "BACK", "REAR": "BACK",
    "BACK_RIGHT": "BACK_RIGHT", "225": "BACK_RIGHT", "BR": "BACK_RIGHT",
    "RIGHT": "RIGHT", "SIDE_RIGHT": "RIGHT", "270": "RIGHT", "R": "RIGHT",
    "FRONT_RIGHT": "FRONT_RIGHT", "3/4_RIGHT": "FRONT_RIGHT", "THREE_QUARTER_RIGHT": "FRONT_RIGHT",
    "3Q_RIGHT": "FRONT_RIGHT", "315": "FRONT_RIGHT", "FR": "FRONT_RIGHT",
    "TOP": "TOP", "OVERHEAD": "TOP", "CROWN": "TOP",
}
_CANONICAL_BY_NAME = {name: (yaw, label, is_top) for name, yaw, label, is_top in TURNAROUND_ANGLES}
_YAW_TO_CANONICAL = {int(round(yaw)): name for name, yaw, _lbl, is_top in TURNAROUND_ANGLES if not is_top}
MIN_RAY_SEPARATION_SIN = math.sin(math.radians(10.0))


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _parse_numeric_yaw(raw_str):
    s = str(raw_str).strip().upper()
    if s.endswith("DEG"):
        s = s[:-3].strip()
    if s.startswith("YAW_"):
        s = s[4:].replace("P", ".").replace("_", ".")
    try:
        val = float(s)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def normalize_angle_id(raw_angle):
    """Idempotently normalize a turnaround angle token into ``(canonical_id, yaw_deg, label, is_top)``."""
    raw = str(raw_angle if raw_angle is not None else "FRONT").strip()
    if not raw:
        raw = "FRONT"
    # Parse signed numeric yaw or canonical YAW_* BEFORE replacing '-' with '_' (fixes '-45', 'YAW_030', '10.2')
    num_deg = _parse_numeric_yaw(raw)
    if num_deg is None:
        token = raw.upper().replace("-", "_").replace(" ", "_")
        if token.endswith("DEG"):
            token = token[:-3].rstrip("_")
        if token in _ANGLE_ALIASES:
            cid = _ANGLE_ALIASES[token]
            return (cid, *_CANONICAL_BY_NAME[cid])
        raise ValueError(
            f"Unsupported turnaround angle {raw_angle!r}; use FRONT, FRONT_LEFT, LEFT, BACK_LEFT, "
            "BACK, BACK_RIGHT, RIGHT, FRONT_RIGHT, TOP, or yaw degrees"
        )
    deg = round(num_deg % 360.0, 2)
    if deg >= 359.995:
        deg = 0.0
    nearest = int(round(deg)) % 360
    if abs(deg - nearest) < 1e-3 and nearest in _YAW_TO_CANONICAL:
        cid = _YAW_TO_CANONICAL[nearest]
        return (cid, *_CANONICAL_BY_NAME[cid])
    if abs(deg - nearest) < 1e-3:
        return f"YAW_{nearest:03d}", float(nearest), f"YAW {nearest}", False
    # Preserve fractional degrees in canonical ID so e.g. 10.2 and 10.4 stay distinct and idempotent
    deg_str = f"{deg:06.2f}".rstrip("0").rstrip(".")
    whole, frac = (deg_str.split(".", 1) if "." in deg_str else (deg_str, ""))
    cid = f"YAW_{int(whole):03d}P{frac}" if frac else f"YAW_{int(whole):03d}"
    return cid, float(deg), f"YAW {deg_str}", False


def angle_camera_basis(raw_angle):
    """Return right-handed ``(right, up, toward_cam, look_dir)`` matching ``ref_board_overlay._VIEW_BASES``."""
    _cid, yaw_deg, _lbl, is_top = normalize_angle_id(raw_angle)
    if is_top:
        return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    return (c, -s, 0.0), (0.0, 0.0, 1.0), (-s, -c, 0.0), (s, c, 0.0)


def ortho_ray_from_px(px_xy, img_w, img_h, raw_angle, center, ortho_scale, cam_dist=2.0):
    """Compute exact orthographic world ``(origin, look_dir)`` for top-down pixel ``(px, py)``."""
    right, up, toward_cam, look_dir = angle_camera_basis(raw_angle)
    w, h = max(float(img_w), 1.0), max(float(img_h), 1.0)
    scale_x, scale_y = float(ortho_scale), float(ortho_scale) * (h / w)
    u, v = (float(px_xy[0]) / w - 0.5) * scale_x, (0.5 - float(px_xy[1]) / h) * scale_y
    shift = hmath.v_add(hmath.v_add(hmath.v_scale(right, u), hmath.v_scale(up, v)), hmath.v_scale(toward_cam, float(cam_dist)))
    return hmath.v_add(tuple(map(float, center)), shift), look_dir


def project_ortho_px(world_pt, img_w, img_h, raw_angle, center, ortho_scale):
    """Project a 3D world point into top-down pixel coordinates matching ``ortho_ray_from_px``."""
    right, up, _tc, _ld = angle_camera_basis(raw_angle)
    w, h = max(float(img_w), 1.0), max(float(img_h), 1.0)
    scale_x = max(float(ortho_scale), 1e-8)
    scale_y = max(scale_x * (h / w), 1e-8)
    rel = hmath.v_sub(tuple(map(float, world_pt)), tuple(map(float, center)))
    return ((hmath.v_dot(rel, right) / scale_x + 0.5) * w, (0.5 - hmath.v_dot(rel, up) / scale_y) * h)


def _solve_3x3(mat, rhs):
    a = [[float(mat[r][0]), float(mat[r][1]), float(mat[r][2]), float(rhs[r])] for r in range(3)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-11:
            return None
        if piv != col:
            a[col], a[piv] = a[piv], a[col]
        diag = a[col][col]
        for k in range(col, 4):
            a[col][k] /= diag
        for r in range(3):
            if r != col and abs(a[r][col]) > 1e-15:
                fac = a[r][col]
                for k in range(col, 4):
                    a[r][k] -= fac * a[col][k]
    return (a[0][3], a[1][3], a[2][3])


def _point_to_ray_dist(pt, orig, d_unit):
    proj = hmath.v_dot(hmath.v_sub(pt, orig), d_unit)
    return hmath.v_dist(pt, hmath.v_add(orig, hmath.v_scale(d_unit, proj)))


def _max_ray_separation_sin(norm_rays):
    best = 0.0
    n = len(norm_rays)
    for i in range(n):
        di = norm_rays[i][1]
        for j in range(i + 1, n):
            s = hmath.v_len(hmath.v_cross(di, norm_rays[j][1]))
            if s > best:
                best = s
    return best


def _solve_weighted_rays(norm_rays, weights):
    a = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    b = [0.0, 0.0, 0.0]
    for (o, d), w in zip(norm_rays, weights):
        if w <= 0.0:
            continue
        dx, dy, dz = d
        ox, oy, oz = o
        p_mat = (
            (1.0 - dx * dx, -dx * dy, -dx * dz),
            (-dy * dx, 1.0 - dy * dy, -dy * dz),
            (-dz * dx, -dz * dy, 1.0 - dz * dz),
        )
        for r in range(3):
            a[r][0] += w * p_mat[r][0]
            a[r][1] += w * p_mat[r][1]
            a[r][2] += w * p_mat[r][2]
            b[r] += w * (p_mat[r][0] * ox + p_mat[r][1] * oy + p_mat[r][2] * oz)
    return _solve_3x3(a, b)


def triangulate_rays_nd(rays, weights=None, *, huber_iters=5, huber_min_delta_m=0.002, min_sep_sin=MIN_RAY_SEPARATION_SIN):
    """Weighted least-squares 3D triangulation of ``N >= 2`` angled rays with redescending IRLS outlier rejection.

    Refuses parallel or near-parallel views (such as FRONT + BACK alone) instead of placing a bogus
    depth at the ray-origin midpoint.
    """
    if len(rays) < 2:
        raise ValueError("triangulate_rays_nd requires at least 2 rays")
    norm_rays = []
    for orig, dvec in rays:
        d = hmath.v_norm(tuple(map(float, dvec)))
        if hmath.v_len(d) < 1e-8:
            raise ValueError("triangulate_rays_nd received a zero-length ray direction")
        norm_rays.append((tuple(map(float, orig)), d))
    sep = _max_ray_separation_sin(norm_rays)
    if sep < float(min_sep_sin):
        ang_deg = math.degrees(math.asin(_clamp(sep, 0.0, 1.0)))
        raise ValueError(
            f"Views are parallel or nearly parallel ({ang_deg:.1f} deg < 10 deg separation, e.g. FRONT + BACK); "
            "triangulate across angled views such as FRONT + FRONT_LEFT or FRONT + LEFT"
        )
    n = len(norm_rays)
    base_w = [max(1e-6, float(w)) for w in weights] if weights is not None else [1.0] * n
    if len(base_w) != n:
        raise ValueError("weights length must match rays length")
    pt = _solve_weighted_rays(norm_rays, base_w)
    if pt is None:
        raise ValueError("Singular ray system; check view angles and ray directions")
    dists = [_point_to_ray_dist(pt, o, d) for o, d in norm_rays]
    if n >= 3 and int(huber_iters) > 0:
        for _ in range(int(huber_iters)):
            med = sorted(dists)[(n - 1) // 2]
            delta = max(float(huber_min_delta_m), 1.35 * med)
            eff_w = [bw if r <= delta else bw * ((delta / max(r, 1e-9)) ** 2) for bw, r in zip(base_w, dists)]
            cand = _solve_weighted_rays(norm_rays, eff_w)
            if cand is None:
                break
            pt = cand
            dists = [_point_to_ray_dist(pt, o, d) for o, d in norm_rays]
    return pt, sum(dists) / float(n), max(dists), dists


def _is_y_monotonic(pts):
    if len(pts) < 2:
        return False
    total_dy = abs(pts[-1][1] - pts[0][1])
    path_dy = sum(abs(pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
    return total_dy >= 12.0 and path_dy <= total_dy * 1.45


def _resample_2d(pts, samples, *, tip_bias=0.0, curvature_adapt=0.0, smooth_curve=True):
    clean = [(float(p[0]), float(p[1])) for p in pts]
    if len(clean) < 2:
        raise ValueError("Trace curve requires at least 2 points")
    if len(clean) == 2 or samples <= 2:
        return ssmooth.resample_polyline_nd(clean, max(2, int(samples)), tip_bias=tip_bias)
    if smooth_curve or float(curvature_adapt) > 1e-6:
        return ssmooth.centripetal_catmull_rom_nd(clean, samples=int(samples), tip_bias=tip_bias, curvature_adapt=curvature_adapt)
    return ssmooth.uniform_catmull_rom_nd(clean, samples=int(samples), tip_bias=tip_bias)


def _eval_curve_at_t(pts_dense, t_val):
    t = _clamp(float(t_val), 0.0, 1.0)
    pos = t * max(0, len(pts_dense) - 1)
    lo = int(math.floor(pos))
    hi = min(len(pts_dense) - 1, lo + 1)
    f = pos - lo
    return (pts_dense[lo][0] * (1.0 - f) + pts_dense[hi][0] * f, pts_dense[lo][1] * (1.0 - f) + pts_dense[hi][1] * f)


def _edge_fade_weight(u, t0, t1, fade=0.08):
    if u < t0 - 1e-9 or u > t1 + 1e-9:
        return 0.0
    f = min(float(fade), 0.25 * max(t1 - t0, 1e-6))
    if f <= 1e-6:
        return 1.0
    w = 1.0
    if t0 > 1e-6 and u < t0 + f:
        s = _clamp((u - t0) / f, 0.0, 1.0)
        w = min(w, s * s * (3.0 - 2.0 * s))
    if t1 < 1.0 - 1e-6 and u > t1 - f:
        s = _clamp((t1 - u) / f, 0.0, 1.0)
        w = min(w, s * s * (3.0 - 2.0 * s))
    return max(0.05, w)


def _epi_keys_match(key_a, key_b):
    if key_a is None or key_b is None:
        return False
    if key_a == "COMPAT" and key_b == "COMPAT":
        return True
    if not (isinstance(key_a, tuple) and isinstance(key_b, tuple) and len(key_a) == len(key_b) == 4):
        return False
    return (
        key_a[0] == key_b[0] == "ORTHO"
        and int(key_a[3]) == int(key_b[3])
        and abs(float(key_a[1]) - float(key_b[1])) <= 1e-3
        and abs(float(key_a[2]) - float(key_b[2])) <= 1e-3
    )


def match_multiview_traces_2d(
    traces, samples_v=18, *, correspondence="AUTO", tip_bias=0.0, curvature_adapt=0.0,
    smooth_curve=True, tip_collapse=True,
):
    """Align 2..N 2D view traces into matched root-to-tip sample arrays and per-ring weights."""
    if len(traces) < 2:
        raise ValueError("Multi-view lock tracing requires at least 2 reference views")
    sv = max(4, int(samples_v))
    corr_mode = str(correspondence or "AUTO").upper()
    if corr_mode not in ("AUTO", "EPIPOLAR_Y", "ARC_LENGTH"):
        raise ValueError(f"Unsupported correspondence mode {correspondence!r}")

    prepared = []
    for idx, tr in enumerate(traces):
        t0, t1 = (float(v) for v in (tr.get("t_range") or (0.0, 1.0)))
        if not (0.0 <= t0 < t1 <= 1.0):
            raise ValueError(f"Trace[{idx}] t_range must satisfy 0 <= t0 < t1 <= 1")
        left_raw, right_raw, ctr_raw, widths_raw = tr.get("left_px"), tr.get("right_px"), tr.get("center_px"), tr.get("widths_px")
        if left_raw and right_raw:
            l_rs = _resample_2d(left_raw, max(32, sv * 2), smooth_curve=smooth_curve)
            r_rs = _resample_2d(right_raw, max(32, sv * 2), smooth_curve=smooth_curve)
            ctr_dense = [(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])) for a, b in zip(l_rs, r_rs)]
            w_dense = [math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(l_rs, r_rs)]
        elif ctr_raw:
            ctr_dense = _resample_2d(ctr_raw, max(32, sv * 2), smooth_curve=smooth_curve)
            # Only force zero width at end when trace reaches tip AND tip_collapse is enabled (P1-5)
            w_tip_zero = bool(tip_collapse) and t1 >= 1.0 - 1e-6
            w_dense = (
                s3d.sample_scalar_profile(widths_raw, len(ctr_dense), tip_zero=w_tip_zero, smooth_pchip=smooth_curve)
                if widths_raw else None
            )
        else:
            raise ValueError(f"Trace[{idx}] requires center_px or left_px + right_px")
        epi_key = tr["epi_y_key"] if "epi_y_key" in tr else ("COMPAT" if not tr.get("is_top", False) else None)
        prepared.append({
            "orig": tr, "dense": ctr_dense, "w_dense": w_dense, "epi_y_key": epi_key,
            "is_top": bool(tr.get("is_top", False)), "weight": max(1e-4, float(tr.get("weight", 1.0))), "t_range": (t0, t1),
        })

    # If a full-span [0..1] trace exists, it drives master spacing; otherwise use unified global u in [0..1] (P1-4)
    p_idx = next((i for i, p in enumerate(prepared) if p["t_range"][0] <= 1e-6 and p["t_range"][1] >= 1.0 - 1e-6), None)
    if p_idx is not None:
        prim = prepared[p_idx]
        prim_pts = _resample_2d(prim["dense"], sv, tip_bias=tip_bias, curvature_adapt=curvature_adapt, smooth_curve=smooth_curve)
        sample_us = ssmooth.arc_fractions_nd(prim_pts)
        prim_mono_y = (not prim["is_top"]) and _is_y_monotonic(prim_pts)
        prim_epi = prim["epi_y_key"]
    else:
        bias = _clamp(float(tip_bias), 0.0, 0.85)
        sample_us = [
            (1.0 - ((1.0 - (i / float(sv - 1))) ** (1.0 + bias))) if bias > 1e-6 else (i / float(sv - 1))
            for i in range(sv)
        ]
        prim_pts, prim_mono_y, prim_epi = None, False, None

    aligned = []
    for idx, p in enumerate(prepared):
        t0, t1 = p["t_range"]
        use_epi = (
            p_idx is not None and idx != p_idx and (not p["is_top"]) and prim_mono_y
            and _is_y_monotonic(p["dense"]) and corr_mode in ("AUTO", "EPIPOLAR_Y")
            and _epi_keys_match(prim_epi, p["epi_y_key"])
        )
        if p_idx is not None and idx == p_idx:
            matched_pts = list(prim_pts)
        elif use_epi:
            epi_all = s3d.match_secondary_epipolar_2d(prim_pts, p["dense"])
            y_lo = min(p["dense"][0][1], p["dense"][-1][1]) - 1.5
            y_hi = max(p["dense"][0][1], p["dense"][-1][1]) + 1.5
            full_span = t0 <= 1e-6 and t1 >= 1.0 - 1e-6
            matched_pts = [
                pt if (full_span or (t0 - 1e-9 <= u <= t1 + 1e-9 and y_lo <= p_a[1] <= y_hi)) else None
                for pt, p_a, u in zip(epi_all, prim_pts, sample_us)
            ]
        else:
            matched_pts = [
                None if (u < t0 - 1e-9 or u > t1 + 1e-9) else _eval_curve_at_t(p["dense"], (u - t0) / max(t1 - t0, 1e-8))
                for u in sample_us
            ]
        ring_weights = [0.0 if pt is None else p["weight"] * _edge_fade_weight(u, t0, t1) for pt, u in zip(matched_pts, sample_us)]
        widths_out = None
        if p["w_dense"] is not None:
            wd = p["w_dense"]
            widths_out = []
            for pt, u in zip(matched_pts, sample_us):
                if pt is None:
                    widths_out.append(None)
                else:
                    pos = _clamp((u - t0) / max(t1 - t0, 1e-8), 0.0, 1.0) * (len(wd) - 1)
                    lo = int(math.floor(pos))
                    hi = min(len(wd) - 1, lo + 1)
                    widths_out.append(wd[lo] * (1.0 - (pos - lo)) + wd[hi] * (pos - lo))
        aligned.append({"orig": p["orig"], "center_px": matched_pts, "ring_weights": ring_weights, "widths_px": widths_out, "used_epipolar": use_epi})
    return aligned, sample_us


def solve_multiview_spine_and_widths(
    ring_rays_by_sample, *, apparent_widths_m=None, explicit_widths_mm=None, default_width_m=0.022,
    tip_zero=True, smooth_passes=2, max_turn_deg=28.0, huber_iters=5, smooth_pchip=True,
):
    """Triangulate a clean root-to-tip 3D spine and de-foreshortened widths from N-view rays."""
    n = len(ring_rays_by_sample)
    if n < 2:
        raise ValueError("solve_multiview_spine_and_widths requires at least 2 rings")
    raw_spine, ring_gaps_m = [], []
    for ri, entries in enumerate(ring_rays_by_sample):
        if len(entries) < 2:
            raise ValueError(f"Ring {ri}/{n - 1} is covered by fewer than 2 views ({len(entries)}); overlap >=2 views along the lock")
        pt, mean_d, _mx, _per = triangulate_rays_nd([(e[0], e[1]) for e in entries], weights=[e[2] for e in entries], huber_iters=huber_iters)
        raw_spine.append(pt)
        ring_gaps_m.append(mean_d)

    spine = list(raw_spine)
    if int(smooth_passes) > 0 and n >= 4:
        spine = ssmooth.smooth_polyline_taubin(spine, passes=int(smooth_passes))
    if float(max_turn_deg) > 0.0 and n >= 4:
        spine = ssmooth.fair_polyline_3d(spine, max_turn_deg=float(max_turn_deg))

    arc_us = ssmooth.arc_fractions_nd(spine)
    dw = max(0.002, float(default_width_m))
    fallback_prof = [dw * 0.85, dw, dw * 0.72, 0.0 if tip_zero else dw * 0.18]
    if explicit_widths_mm is not None and len(explicit_widths_mm) >= 1:
        widths_m = [max(0.0, float(w) * 0.001) for w in s3d.sample_scalar_profile(explicit_widths_mm, n, tip_zero=tip_zero, sample_us=arc_us, smooth_pchip=smooth_pchip)]
    elif apparent_widths_m is not None and any(apparent_widths_m):
        widths_m = [max((float(w) for w in (apparent_widths_m[ri] or ()) if w is not None and float(w) >= 0.0), default=None) for ri in range(n)]
        valid = [i for i, w in enumerate(widths_m) if w is not None]
        if not valid:
            widths_m = s3d.sample_scalar_profile(fallback_prof, n, tip_zero=tip_zero, sample_us=arc_us, smooth_pchip=smooth_pchip)
        else:
            for ri in range(n):
                if widths_m[ri] is None:
                    prev_i = max((j for j in valid if j < ri), default=None)
                    next_i = min((j for j in valid if j > ri), default=None)
                    if prev_i is not None and next_i is not None:
                        f = (ri - prev_i) / float(next_i - prev_i)
                        widths_m[ri] = widths_m[prev_i] * (1.0 - f) + widths_m[next_i] * f
                    else:
                        widths_m[ri] = widths_m[prev_i if prev_i is not None else next_i]
            if n >= 4:
                for _ in range(2):
                    snap = list(widths_m)
                    for ri in range(1, n - 1):
                        widths_m[ri] = 0.25 * snap[ri - 1] + 0.50 * snap[ri] + 0.25 * snap[ri + 1]
            if tip_zero:
                widths_m[-1] = 0.0
    else:
        widths_m = s3d.sample_scalar_profile(fallback_prof, n, tip_zero=tip_zero, sample_us=arc_us, smooth_pchip=smooth_pchip)

    return {
        "spine_3d": spine, "raw_spine_3d": raw_spine, "widths_m": widths_m, "arc_us": arc_us,
        "mean_ray_gap_mm": round((sum(ring_gaps_m) / float(n)) * 1000.0, 3),
        "max_ray_gap_mm": round(max(ring_gaps_m) * 1000.0, 3),
        "per_ring_gap_mm": [round(g * 1000.0, 3) for g in ring_gaps_m],
    }


def resolve_turnaround_sheet_crops(sheet_angles, img_w, img_h, *, custom_rects=None):
    """Return pixel crop boxes ``{canonical_angle: (x0, y0, x1, y1)}`` for a multi-panel turnaround sheet."""
    w, h = max(1, int(img_w)), max(1, int(img_h))
    crops = {}
    if custom_rects:
        for raw_ang, rect in custom_rects.items():
            cid, _y, _l, _t = normalize_angle_id(raw_ang)
            if not isinstance(rect, (list, tuple)) or len(rect) != 4:
                raise ValueError(f"Crop rect for {raw_ang!r} must be [x0, y0, x1, y1]")
            rx0, ry0, rx1, ry1 = (float(v) for v in rect)
            if max(abs(rx0), abs(ry0), abs(rx1), abs(ry1)) <= 1.0001:
                x0, y0, x1, y1 = int(round(rx0 * w)), int(round(ry0 * h)), int(round(rx1 * w)), int(round(ry1 * h))
            else:
                x0, y0, x1, y1 = int(round(rx0)), int(round(ry0)), int(round(rx1)), int(round(ry1))
            x0, x1 = max(0, min(w - 1, x0)), max(1, min(w, x1))
            y0, y1 = max(0, min(h - 1, y0)), max(1, min(h, y1))
            if x1 <= x0 or y1 <= y0:
                raise ValueError(f"Invalid crop rect for {raw_ang!r}: {rect!r}")
            crops[cid] = (x0, y0, x1, y1)
        return crops
    angles = list(sheet_angles or ("FRONT", "LEFT", "BACK"))
    if not angles:
        raise ValueError("sheet_angles must contain at least one angle")
    n = len(angles)
    for idx, raw_ang in enumerate(angles):
        cid, _y, _l, _t = normalize_angle_id(raw_ang)
        x0 = int(round((idx / float(n)) * w))
        crops[cid] = (x0, 0, max(x0 + 1, int(round(((idx + 1) / float(n)) * w))), h)
    return crops
