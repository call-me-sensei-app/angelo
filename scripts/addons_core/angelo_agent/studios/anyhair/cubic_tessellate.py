# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy endpoint-clamped cubic B-spline exact 5 um de Casteljau tessellator (zero bpy)."""

import numpy as np


def _cubic_bezier_basis(n):
    """Exact (n-3, 4, 4) conversion from endpoint-clamped uniform cubic B-spline controls to cubic Bezier."""
    m = n - 3
    knots = np.concatenate([np.zeros(4), np.arange(1, m, dtype=np.float64), np.full(4, float(m))])
    basis = np.zeros((m, 4, 4), dtype=np.float64)
    for span in range(m):
        for handle in range(4):
            ctrls = np.eye(4, dtype=np.float64)
            for level in range(1, 4):
                t = span + (1 if level > 3 - handle else 0)
                for j in range(3, level - 1, -1):
                    i = span + j
                    denom = float(knots[i + 4 - level] - knots[i])
                    alpha = (t - knots[i]) / denom if denom > 0.0 else 0.0
                    ctrls[j] = (1.0 - alpha) * ctrls[j - 1] + alpha * ctrls[j]
            basis[span, handle] = ctrls[-1]
    return basis


def _cubic_chord_bound2(cp):
    """Guaranteed squared upper bound (3/4)^2 * max(dist(cp1, chord)^2, dist(cp2, chord)^2)."""
    d0 = cp[3] - cp[0]
    l2 = float(np.dot(d0, d0))
    err2 = 0.0
    for q in (cp[1], cp[2]):
        v = q - cp[0]
        tp = max(0.0, min(1.0, float(np.dot(v, d0)) / l2)) if l2 > 1e-18 else 0.0
        diff = v - tp * d0
        err2 = max(err2, float(np.dot(diff, diff)))
    return 0.5625 * err2


def _subdivide_cubic_span(cp, cw, cc, tol2, max_depth, out_p, out_w, out_c, max_dev, budget):
    stack = [(cp, cw, cc, 0)]
    while stack:
        p, w, c, depth = stack.pop()
        err2 = _cubic_chord_bound2(p)
        if err2 <= tol2 or depth >= max_depth:
            if err2 > max_dev[0]:
                max_dev[0] = err2
            budget[0] += 1
            if budget[0] > budget[1]:
                raise ValueError(f"Cubic tessellation exceeded max_total_points budget ({budget[1]})")
            out_p.append(p[3])
            out_w.append(float(w[3]))
            out_c.append(c[3])
            continue
        p01, p12, p23 = 0.5 * (p[0] + p[1]), 0.5 * (p[1] + p[2]), 0.5 * (p[2] + p[3])
        p012, p123 = 0.5 * (p01 + p12), 0.5 * (p12 + p23)
        pmid = 0.5 * (p012 + p123)
        w01, w12, w23 = 0.5 * (w[0] + w[1]), 0.5 * (w[1] + w[2]), 0.5 * (w[2] + w[3])
        w012, w123 = 0.5 * (w01 + w12), 0.5 * (w12 + w23)
        wmid = 0.5 * (w012 + w123)
        c01, c12, c23 = 0.5 * (c[0] + c[1]), 0.5 * (c[1] + c[2]), 0.5 * (c[2] + c[3])
        c012, c123 = 0.5 * (c01 + c12), 0.5 * (c12 + c23)
        cmid = 0.5 * (c012 + c123)
        stack.append((np.stack([pmid, p123, p23, p[3]]), np.array([wmid, w123, w23, w[3]]), np.stack([cmid, c123, c23, c[3]]), depth + 1))
        stack.append((np.stack([p[0], p01, p012, pmid]), np.array([w[0], w01, w012, wmid]), np.stack([c[0], c01, c012, cmid]), depth + 1))


def tessellate_cubic_strands_5um(points, counts, widths, colors, *, chord_error_m=5e-6, max_subdiv=12,
                                 max_total_points=5_000_000, output_scale=1.0, output_offset=(0.0, 0.0, 0.0)):
    """Adaptively tessellate clamped cubic B-splines via de Casteljau bisection to strictly <= ``chord_error_m`` (5 um)."""
    pts_a = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    cnt_a = np.asarray(counts, dtype=np.int32).reshape(-1)
    w_a = np.asarray(widths, dtype=np.float64).reshape(-1)
    c_a = np.asarray(colors, dtype=np.float32).reshape(-1, 3)
    req_err = float(chord_error_m)
    out_sc = max(abs(float(output_scale)), 1e-8)
    out_off = np.abs(np.asarray(output_offset, dtype=np.float64).reshape(3))
    max_abs_in = float(np.max(np.abs(pts_a))) if len(pts_a) else 0.0
    # Account for both coordinate scaling AND post-tessellation output translation (e.g. ue5_offset_cm).
    max_abs_out = max_abs_in * out_sc + float(np.max(out_off))
    ulp_out = max(max_abs_out * 1.1920928955078125e-7, float(np.spacing(np.float32(max_abs_out))) if max_abs_out > 0.0 else 0.0)
    # Worst-case 3D Euclidean float32 rounding contribution converted back into input meters: (sqrt(3)/2) * ULP / out_sc.
    f32_margin = (0.8660254037844386 * ulp_out) / out_sc
    eff_err = req_err - f32_margin
    if eff_err <= 0.0:
        raise ValueError(
            f"Cubic tessellation cannot guarantee {req_err * 1e6:.2f} um in float32 at serialized coordinate magnitude "
            f"{max_abs_out:.2f} (float32 quantization error alone is {f32_margin * 1e6:.2f} um)"
        )
    tol2 = eff_err * eff_err
    basis_cache, max_dev, budget = {}, [0.0], [0, int(max_total_points)]
    out_p, out_w, out_c, out_cnt = [], [], [], []
    off = 0
    for n in cnt_a.tolist():
        p_s, w_s, c_s = pts_a[off:off + n], w_a[off:off + n], c_a[off:off + n]
        off += n
        if n < 4:
            budget[0] += n
            if budget[0] > budget[1]:
                raise ValueError(f"Cubic tessellation exceeded max_total_points budget ({budget[1]})")
            out_p.append(p_s); out_w.append(w_s); out_c.append(c_s); out_cnt.append(n)
            continue
        basis = basis_cache.get(n)
        if basis is None:
            basis = _cubic_bezier_basis(n)
            basis_cache[n] = basis
        sp_p, sp_w, sp_c = [p_s[0]], [float(w_s[0])], [c_s[0].astype(np.float64)]
        budget[0] += 1
        for s in range(n - 3):
            b = basis[s]
            _subdivide_cubic_span(
                b @ p_s[s:s + 4], b @ w_s[s:s + 4], b @ c_s[s:s + 4].astype(np.float64),
                tol2, int(max_subdiv), sp_p, sp_w, sp_c, max_dev, budget,
            )
        ep = np.asarray(sp_p, dtype=np.float64)
        ew = np.asarray(sp_w, dtype=np.float64)
        ec = np.clip(np.asarray(sp_c, dtype=np.float64), 0.0, 1.0).astype(np.float32)
        out_p.append(ep); out_w.append(ew); out_c.append(ec); out_cnt.append(len(ep))
    if max_dev[0] > tol2:
        raise ValueError(
            f"Cubic tessellation exceeded strict {req_err * 1e6:.2f} um tolerance "
            f"(got {((max_dev[0] ** 0.5) + f32_margin) * 1e6:.2f} um at max_subdiv={max_subdiv})"
        )
    return np.vstack(out_p), np.asarray(out_cnt, dtype=np.int32), np.concatenate(out_w), np.vstack(out_c)
