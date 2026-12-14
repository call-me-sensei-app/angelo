# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character-agnostic cusp-free splines, monotone PCHIP profiles, fairing, and whole-lock smoothness audit.

Pure Python (zero ``bpy`` import at module load) so every math primitive and silhouette curvature gate
runs deterministically in millisecond host unit tests and identically inside Blender.
"""

import math


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _dist_nd(a, b):
    return math.sqrt(sum((x - y) * (x - y) for x, y in zip(a, b)))


def _lerp_nd(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _dedupe_polyline(pts, eps=1e-7):
    out = [tuple(float(c) for c in pts[0])]
    for raw in pts[1:]:
        p = tuple(float(c) for c in raw)
        if _dist_nd(out[-1], p) > eps:
            out.append(p)
    if len(out) == 1 and len(pts) >= 2:
        out.append(tuple(float(c) for c in pts[-1]))
    return out


def arc_fractions_nd(pts):
    """Return normalized cumulative arc-length fractions ``[0.0, ..., 1.0]`` along ``pts``."""
    n = len(pts)
    if n <= 1:
        return [0.0] * n
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + _dist_nd(pts[i - 1], pts[i]))
    total = cum[-1]
    if total <= 1e-9:
        return [i / float(n - 1) for i in range(n)]
    fracs = [c / total for c in cum]
    fracs[0], fracs[-1] = 0.0, 1.0
    return fracs


def polyline_turn_angles_deg(pts):
    """Return per-interior-vertex turning angles in degrees for a 2D or 3D polyline."""
    out = []
    for i in range(1, len(pts) - 1):
        a = tuple(pts[i][k] - pts[i - 1][k] for k in range(len(pts[i])))
        b = tuple(pts[i + 1][k] - pts[i][k] for k in range(len(pts[i])))
        la = math.sqrt(sum(v * v for v in a))
        lb = math.sqrt(sum(v * v for v in b))
        if la > 1e-7 and lb > 1e-7:
            dot = _clamp(sum(x * y for x, y in zip(a, b)) / (la * lb), -1.0, 1.0)
            out.append(math.degrees(math.acos(dot)))
        else:
            out.append(0.0)
    return out


def resample_polyline_nd(pts, samples, *, tip_bias=0.0, curvature_adapt=0.0):
    """Arc-length resample a 2D/3D polyline with optional tip bias and curvature-adaptive density.

    Exact endpoints are preserved. When ``curvature_adapt > 0``, segments in tight curls/wisps
    receive proportionally higher ring density (zero extra triangles, smoother curved silhouettes).
    """
    pts = [tuple(float(c) for c in p) for p in pts]
    n_out = max(2, int(samples))
    if len(pts) < 2:
        return [pts[0]] * n_out if pts else []
    n_in = len(pts)
    seg_lens = [_dist_nd(pts[i - 1], pts[i]) for i in range(1, n_in)]
    total_len = sum(seg_lens)
    if total_len <= 1e-9:
        return [pts[0]] * n_out

    ca = _clamp(float(curvature_adapt), 0.0, 2.5)
    if ca > 1e-6 and n_in >= 3:
        turns_rad = [0.0] + [math.radians(a) for a in polyline_turn_angles_deg(pts)] + [0.0]
        seg_turns = [0.5 * (turns_rad[i] + turns_rad[i + 1]) for i in range(len(seg_lens))]
        total_turn = sum(seg_turns)
        if total_turn > 0.15:
            # Blend normalized arc-length with normalized turning angle so tight small-radius hooks always get smooth rings.
            w_turn = ca / (1.0 + ca)
            w_arc = 1.0 - w_turn
            weights = [
                w_arc * (ds / total_len) + w_turn * (dt / total_turn)
                for ds, dt in zip(seg_lens, seg_turns)
            ]
        else:
            weights = seg_lens
    else:
        weights = seg_lens

    cum = [0.0]
    for w in weights:
        cum.append(cum[-1] + w)
    total_w = cum[-1]
    if total_w <= 1e-9:
        return [pts[0]] * n_out

    bias = _clamp(float(tip_bias), 0.0, 0.85)
    out, j = [], 0
    for i in range(n_out):
        u = i / float(n_out - 1)
        target = ((1.0 - ((1.0 - u) ** (1.0 + bias))) if bias > 1e-6 else u) * total_w
        while j + 1 < len(cum) - 1 and cum[j + 1] < target:
            j += 1
        span = cum[j + 1] - cum[j]
        frac = _clamp((target - cum[j]) / span, 0.0, 1.0) if span > 1e-9 else 0.0
        out.append(_lerp_nd(pts[j], pts[j + 1], frac))
    out[0], out[-1] = pts[0], pts[-1]
    return out


def _barry_goldman_eval(p0, p1, p2, p3, t, t0, t1, t2, t3):
    def _seg(pa, pb, ta, tb):
        d = tb - ta
        if abs(d) < 1e-9:
            return pa
        w0 = (tb - t) / d
        w1 = (t - ta) / d
        return tuple(w0 * x + w1 * y for x, y in zip(pa, pb))

    a1 = _seg(p0, p1, t0, t1)
    a2 = _seg(p1, p2, t1, t2)
    a3 = _seg(p2, p3, t2, t3)
    b1 = _seg(a1, a2, t0, t2)
    b2 = _seg(a2, a3, t1, t3)
    return _seg(b1, b2, t1, t2)


def centripetal_catmull_rom_nd(pts, samples=18, *, tip_bias=0.0, alpha=0.5, curvature_adapt=0.0):
    """Cusp-free centripetal Catmull-Rom spline (alpha=0.5) for 2D or 3D control points.

    Eliminates uniform Catmull-Rom cusps and overshoot kinks on unevenly spaced hair/wisp control points.
    """
    clean = _dedupe_polyline(pts) if pts else []
    n_out = max(2, int(samples))
    if len(clean) < 2:
        raise ValueError('Spline requires at least 2 control points')
    if len(clean) == 2 or n_out <= 2:
        return resample_polyline_nd(clean, n_out, tip_bias=tip_bias, curvature_adapt=curvature_adapt)

    # Mirrored phantom endpoints preserve natural boundary curvature without zero-velocity pinching.
    p_pre = tuple(2.0 * clean[0][k] - clean[1][k] for k in range(len(clean[0])))
    p_post = tuple(2.0 * clean[-1][k] - clean[-2][k] for k in range(len(clean[0])))
    ext = [p_pre] + clean + [p_post]
    segs = len(clean) - 1
    sub = max(8, int(math.ceil(n_out * 4 / max(segs, 1))))
    a_exp = _clamp(float(alpha), 0.0, 1.0)
    dense = []
    for i in range(segs):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        t0 = 0.0
        t1 = t0 + max(_dist_nd(p0, p1), 1e-6) ** a_exp
        t2 = t1 + max(_dist_nd(p1, p2), 1e-6) ** a_exp
        t3 = t2 + max(_dist_nd(p2, p3), 1e-6) ** a_exp
        steps = sub if i < segs - 1 else sub + 1
        for s in range(steps):
            t = t1 + (t2 - t1) * (s / float(sub))
            dense.append(_barry_goldman_eval(p0, p1, p2, p3, t, t0, t1, t2, t3))
    dense[0], dense[-1] = clean[0], clean[-1]
    return resample_polyline_nd(dense, n_out, tip_bias=tip_bias, curvature_adapt=curvature_adapt)


def uniform_catmull_rom_nd(pts, samples=18, *, tip_bias=0.0):
    """Legacy uniform Catmull-Rom spline with clamped endpoints (0.00 mm backwards compatibility)."""
    pts = [tuple(float(c) for c in p) for p in pts]
    n_out = max(2, int(samples))
    if len(pts) < 2:
        raise ValueError('Spline requires at least 2 control points')
    if len(pts) == 2 or n_out <= 2:
        return resample_polyline_nd(pts, n_out, tip_bias=tip_bias)
    ext, segs, dim = [pts[0]] + pts + [pts[-1]], len(pts) - 1, len(pts[0])
    sub, dense = max(6, int(math.ceil(n_out * 3 / max(segs, 1)))), []
    for i in range(segs):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        for s in range(sub if i < segs - 1 else sub + 1):
            t = s / float(sub)
            t2, t3 = t * t, t * t * t
            dense.append(tuple(0.5 * ((2 * p1[a]) + (-p0[a] + p2[a]) * t + (2 * p0[a] - 5 * p1[a] + 4 * p2[a] - p3[a]) * t2
                                      + (-p0[a] + 3 * p1[a] - 3 * p2[a] + p3[a]) * t3) for a in range(dim)))
    dense[0], dense[-1] = pts[0], pts[-1]
    return resample_polyline_nd(dense, n_out, tip_bias=tip_bias)


def linear_scalar_profile(values, samples, *, tip_bias=0.0, tip_zero=False, default=0.0, sample_us=None):
    """Legacy piecewise-linear scalar profile sampling (exact backwards compatibility)."""
    n_out = max(2, int(samples))
    if values is None:
        src = [float(default), float(default)]
    elif isinstance(values, (int, float)):
        src = [float(values), float(values)]
    else:
        src = [float(v) for v in values] or [float(default)]
    if len(src) == 1:
        src = [src[0], src[0]]
    bias = _clamp(float(tip_bias), 0.0, 0.85)
    out = []
    for i in range(n_out):
        u = _clamp(float(sample_us[i]), 0.0, 1.0) if (sample_us is not None and len(sample_us) == n_out) else (
            (1.0 - ((1.0 - (i / float(n_out - 1))) ** (1.0 + bias))) if bias > 1e-6 else (i / float(n_out - 1))
        )
        pos = u * (len(src) - 1)
        lo = int(math.floor(pos))
        hi = min(len(src) - 1, lo + 1)
        out.append(0.0 if (tip_zero and i == n_out - 1) else (src[lo] * (1.0 - (pos - lo)) + src[hi] * (pos - lo)))
    return out


def pchip_scalar_profile(values, samples, *, tip_bias=0.0, tip_zero=False, default=0.0, sample_us=None):
    """Fritsch-Carlson monotone cubic Hermite (PCHIP) scalar profile sampling.

    C1-smooth with zero slope kinks and zero overshoot past local control-point extrema (so widths never
    go negative and radial depth / twist profiles never inject V-kinks).
    """
    n_out = max(2, int(samples))
    if values is None:
        src = [float(default), float(default)]
    elif isinstance(values, (int, float)):
        src = [float(values), float(values)]
    else:
        src = [float(v) for v in values] or [float(default)]
    if len(src) == 1:
        src = [src[0], src[0]]

    if sample_us is not None and len(sample_us) == n_out:
        us = [_clamp(float(u), 0.0, 1.0) for u in sample_us]
    else:
        bias = _clamp(float(tip_bias), 0.0, 0.85)
        us = [
            (1.0 - ((1.0 - (i / float(n_out - 1))) ** (1.0 + bias))) if bias > 1e-6 else (i / float(n_out - 1))
            for i in range(n_out)
        ]

    m = len(src)
    if m == 2:
        out = [0.0 if (tip_zero and i == n_out - 1) else (src[0] + (src[1] - src[0]) * u) for i, u in enumerate(us)]
        return out

    # Uniform knot spacing h = 1/(m-1); compute Fritsch-Carlson monotone tangents d_k.
    h = 1.0 / float(m - 1)
    deltas = [(src[k + 1] - src[k]) / h for k in range(m - 1)]
    d = [0.0] * m
    for k in range(1, m - 1):
        if deltas[k - 1] * deltas[k] > 0.0:
            d[k] = 2.0 / ((1.0 / deltas[k - 1]) + (1.0 / deltas[k]))
    # One-sided shape-preserving endpoint slopes
    d0 = 1.5 * deltas[0] - 0.5 * deltas[1]
    if d0 * deltas[0] <= 0.0:
        d0 = 0.0
    elif abs(d0) > 3.0 * abs(deltas[0]):
        d0 = 3.0 * deltas[0]
    dn = 1.5 * deltas[-1] - 0.5 * deltas[-2]
    if dn * deltas[-1] <= 0.0:
        dn = 0.0
    elif abs(dn) > 3.0 * abs(deltas[-1]):
        dn = 3.0 * deltas[-1]
    d[0], d[-1] = d0, dn

    out = []
    for i, u in enumerate(us):
        if tip_zero and i == n_out - 1:
            out.append(0.0)
            continue
        pos = _clamp(u, 0.0, 1.0) * (m - 1)
        lo = min(m - 2, int(math.floor(pos)))
        t = pos - lo
        t2, t3 = t * t, t * t * t
        h00 = 2.0 * t3 - 3.0 * t2 + 1.0
        h10 = t3 - 2.0 * t2 + t
        h01 = -2.0 * t3 + 3.0 * t2
        h11 = t3 - t2
        out.append(h00 * src[lo] + h10 * h * d[lo] + h01 * src[lo + 1] + h11 * h * d[lo + 1])
    return out


def fair_polyline_3d(pts, *, max_turn_deg=28.0, max_iters=18, weight=0.36):
    """Selectively fair interior kinks exceeding ``max_turn_deg`` while leaving smooth spans & endpoints untouched."""
    cur = [tuple(float(c) for c in p) for p in pts]
    n = len(cur)
    thr = float(max_turn_deg)
    if n < 3 or thr <= 0.0:
        return cur
    w = _clamp(float(weight), 0.05, 0.50)
    for _ in range(max(1, int(max_iters))):
        turns = polyline_turn_angles_deg(cur)
        hot = [i + 1 for i, ang in enumerate(turns) if ang > thr]
        if not hot:
            break
        snap = list(cur)
        # Relax offending vertices and gently feather immediate interior neighbors so curvature distributes smoothly.
        weights = {}
        for idx in hot:
            excess = _clamp((turns[idx - 1] - thr) / max(thr, 10.0), 0.25, 1.0)
            weights[idx] = max(weights.get(idx, 0.0), w * (0.55 + 0.45 * excess))
            if idx - 1 >= 1:
                weights[idx - 1] = max(weights.get(idx - 1, 0.0), w * 0.42)
            if idx + 1 <= n - 2:
                weights[idx + 1] = max(weights.get(idx + 1, 0.0), w * 0.42)
        for idx, wi in weights.items():
            mid = _lerp_nd(snap[idx - 1], snap[idx + 1], 0.5)
            cur[idx] = _lerp_nd(snap[idx], mid, wi)
    return cur


def smooth_polyline_taubin(pts, *, passes=4, lam=0.45, mu=-0.42):
    """Volume/arc-preserving Taubin curve fairing (removes corrugated micro-wiggles without shrinking arcs).

    Exact endpoints are preserved. Unlike threshold-only kink removal, Taubin fairing eliminates alternating
    10-20 deg micro-waves baked into dense noisy control polylines while keeping the overall C/S curl radius.
    """
    cur = [tuple(float(c) for c in p) for p in pts]
    n = len(cur)
    if n < 4 or int(passes) <= 0:
        return cur
    for _ in range(int(passes)):
        for factor in (float(lam), float(mu)):
            snap = list(cur)
            for i in range(1, n - 1):
                lap = tuple(0.5 * (snap[i - 1][k] + snap[i + 1][k]) - snap[i][k] for k in range(len(snap[i])))
                cur[i] = tuple(snap[i][k] + factor * lap[k] for k in range(len(snap[i])))
    return cur


def audit_rings_curvature_smoothness(
    named_rings, *, max_ctr_bend_deg=38.0, max_edge_bend_deg=46.0, max_jerk_deg=34.0,
):
    """Audit whole-lock centerline and left/right silhouette smoothness across all interior rings (root to tip).

    ``named_rings`` maps ``lock_id -> {'layer': str, 'center': [...], 'left': [...], 'right': [...]}``.
    Preserves intentional corners at the root (ring 0/1 edge transition) and tip (final point) while flagging
    mid-to-tip kinks, hairpin folds, and sawtooth edges along the curve.
    """
    kink_details = []
    worst_ctr, worst_edge, worst_jerk = 0.0, 0.0, 0.0
    checked = 0
    for lid, data in sorted((named_rings or {}).items()):
        ctrs = data.get('center') or []
        if len(ctrs) < 4:
            continue
        checked += 1
        c_turns = polyline_turn_angles_deg(ctrs)
        l_turns = polyline_turn_angles_deg(data.get('left') or [])
        r_turns = polyline_turn_angles_deg(data.get('right') or [])
        # Centerline checked across ALL interior rings (1..nv-2); silhouette edges checked across rings 2..nv-2
        # so intentional flat/wide root-edge attachment at ring 0->1 is preserved while all curve kinks are caught.
        c_max, c_idx = max(((a, i + 1) for i, a in enumerate(c_turns)), default=(0.0, -1))
        c_jerk = max((abs(c_turns[k + 1] - c_turns[k]) for k in range(len(c_turns) - 1)), default=0.0)
        l_body = [(a, i + 1) for i, a in enumerate(l_turns) if i >= 1]
        r_body = [(a, i + 1) for i, a in enumerate(r_turns) if i >= 1]
        e_max, e_idx = max(l_body + r_body, default=(0.0, -1))
        worst_ctr = max(worst_ctr, c_max)
        worst_edge = max(worst_edge, e_max)
        worst_jerk = max(worst_jerk, c_jerk)
        if c_max > max_ctr_bend_deg or e_max > max_edge_bend_deg or c_jerk > max_jerk_deg:
            kink_details.append({
                'id': lid,
                'layer': str(data.get('layer', '')),
                'max_ctr_bend_deg': round(c_max, 1),
                'ctr_ring': int(c_idx),
                'max_edge_bend_deg': round(e_max, 1),
                'edge_ring': int(e_idx),
                'max_jerk_deg': round(c_jerk, 1),
            })
    kink_details.sort(key=lambda d: -max(d['max_ctr_bend_deg'], d['max_edge_bend_deg'], d['max_jerk_deg']))
    return {
        'checked_locks': checked,
        'kink_lock_count': len(kink_details),
        'worst_ctr_bend_deg': round(worst_ctr, 1),
        'worst_edge_bend_deg': round(worst_edge, 1),
        'worst_jerk_deg': round(worst_jerk, 1),
        'kink_details': kink_details[:12],
    }


def audit_scene_silhouette_smoothness(result, *, max_ctr_bend_deg=38.0, max_edge_bend_deg=46.0, max_jerk_deg=34.0):
    """Blender wrapper collecting ring center/left/right polylines across all built locks and auditing smoothness."""
    from mathutils import Vector
    from . import hair_sculpt_spec_parting as spart

    named = {}
    for lname, objs in (result.get('built_by_layer') or {}).items():
        if lname == 'L1_Scalp':
            continue
        for o in objs:
            parsed = spart._read_lock_rings(o)
            if parsed is None:
                continue
            rings, _nu, _nv, _tip = parsed
            ctrs = [tuple(sum(((pf + pb) * 0.5 for pf, pb in zip(fr, bk)), Vector()) / float(len(fr))) for fr, bk in rings]
            left = [tuple((fr[0] + bk[0]) * 0.5) for fr, bk in rings]
            right = [tuple((fr[-1] + bk[-1]) * 0.5) for fr, bk in rings]
            named[o.name] = {'layer': lname, 'center': ctrs, 'left': left, 'right': right}
    return audit_rings_curvature_smoothness(
        named, max_ctr_bend_deg=max_ctr_bend_deg, max_edge_bend_deg=max_edge_bend_deg, max_jerk_deg=max_jerk_deg,
    )
