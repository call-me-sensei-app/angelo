# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""High-resolution 2D Head ROI feature extraction: profile landmarks, ear-notch Hermite bridge, and DP mandible curves."""

import math
import numpy as np

from . import char_conform_head2d_eyes as eyes, char_conform_head2d_metrics as hmet, char_conform_sil2d_sdf as sdf_mod
from . import char_conform_head2d_jaw as jaw, char_conform_head2d_mouth as mouth


def _smooth_1d(arr, k=3):
    a = np.asarray(arr, dtype=np.float64)
    if len(a) < 3 or k <= 1:
        return a.copy()
    r = k // 2
    out = a.copy()
    for i in range(len(a)):
        sl = a[max(0, i - r):min(len(a), i + r + 1)]
        ok = np.isfinite(sl)
        if np.any(ok):
            out[i] = float(np.median(sl[ok]))
    return out


def _subpixel_row_bounds(mask, cov=None):
    """Return sub-pixel ``(left, right)`` per row across ALL runs (handles split chin/throat runs cleanly)."""
    h, w = mask.shape
    lo = np.full(h, np.nan, dtype=np.float64)
    hi = np.full(h, np.nan, dtype=np.float64)
    use_c = cov is not None and cov.shape == mask.shape
    for ry in range(h):
        xs = np.flatnonzero(mask[ry])
        if len(xs) < 2:
            continue
        x0, x1 = int(xs[0]), int(xs[-1])
        l_val, r_val = float(x0), float(x1)
        if use_c:
            # Sub-pixel refine at outer edges using continuous coverage
            if x0 > 0:
                c0, c1 = float(cov[ry, x0 - 1]), float(cov[ry, x0])
                if c1 > c0 + 1e-4:
                    l_val = float(x0 - 1) + float(np.clip((0.5 - c0) / (c1 - c0), 0.0, 1.0))
            if x1 < w - 1:
                c0, c1 = float(cov[ry, x1]), float(cov[ry, x1 + 1])
                if c0 > c1 + 1e-4:
                    r_val = float(x1) + float(np.clip((c0 - 0.5) / (c0 - c1), 0.0, 1.0))
        lo[ry], hi[ry] = l_val, r_val
    return lo, hi


def _edge_evidence_map(luma, mask):
    """Interior edge/ink strength map normalized by background skin MAD (catches anime ink AND 3D shading)."""
    if luma is None or luma.shape != mask.shape or not np.any(mask):
        return None
    lu = np.asarray(luma, dtype=np.float64)
    # 1. Gradient magnitude
    gy, gx = np.gradient(lu)
    grad = np.hypot(gx, gy)
    # 2. Local dark ridge response (blur - luma, clipped >= 0) catches crisp 1-2px ink lines
    b1 = sdf_mod._smooth_3x3(lu)
    b2 = sdf_mod._smooth_3x3(b1)
    dark_ridge = np.maximum(0.0, b2 - lu)
    raw = grad + 2.2 * dark_ridge
    # Erode mask by 2px to exclude silhouette outer boundary edge
    p = np.pad(mask, 2, mode="constant", constant_values=False)
    er = (p[2:-2, 2:-2] & p[1:-3, 2:-2] & p[3:-1, 2:-2] & p[2:-2, 1:-3] & p[2:-2, 3:-1]
          & p[0:-4, 2:-2] & p[4:, 2:-2] & p[2:-2, 0:-4] & p[2:-2, 4:])
    if int(np.count_nonzero(er)) < 32:
        return None
    vals = raw[er]
    med = float(np.median(vals))
    mad = max(float(np.median(np.abs(vals - med))), 1e-4)
    ev = np.where(er, np.maximum(0.0, (raw - med) / (1.4826 * mad)), 0.0)
    return ev


def _dp_monotone_curve(score_grid, r_start, r_end, c_start, c_lo, c_hi, *, dir_sign=-1, max_step=3, smooth_w=0.35):
    """Trace monotone DP curve ``c[r]`` from ``r_start`` to ``r_end`` (step -1 or +1) maximizing edge score.

    ``dir_sign = -1`` enforces ``c`` non-increasing along traversal; ``+1`` non-decreasing; ``0`` free within ``+-max_step``.
    Returns ``(rows, cols, mean_score)``.
    """
    h, w = score_grid.shape
    step_r = -1 if r_end < r_start else 1
    rows = list(range(int(r_start), int(r_end) + step_r, step_r))
    if len(rows) < 4:
        return np.array(rows, dtype=np.int64), np.full(len(rows), float(c_start)), 0.0
    clo, chi = max(0, int(c_lo)), min(w - 1, int(c_hi))
    nc = chi - clo + 1
    if nc < 2:
        return np.array(rows, dtype=np.int64), np.full(len(rows), float(np.clip(c_start, clo, chi))), 0.0

    dp = np.full((len(rows), nc), -1e9, dtype=np.float64)
    prev = np.full((len(rows), nc), -1, dtype=np.int32)
    c0_i = int(np.clip(round(float(c_start)) - clo, 0, nc - 1))
    # Soft band around start column (+-2 px)
    for k in range(max(0, c0_i - 2), min(nc, c0_i + 3)):
        dp[0, k] = float(score_grid[rows[0], clo + k]) - 0.5 * abs(k - c0_i)

    d_range = range(-max_step, 1) if dir_sign < 0 else (range(0, max_step + 1) if dir_sign > 0 else range(-max_step, max_step + 1))
    for i in range(1, len(rows)):
        r = rows[i]
        sc_row = score_grid[r, clo:chi + 1]
        for dc in d_range:
            # Transition from prev_k = k - dc to k
            k_lo = max(0, dc)
            k_hi = min(nc, nc + dc)
            if k_hi <= k_lo:
                continue
            cand = dp[i - 1, k_lo - dc:k_hi - dc] + sc_row[k_lo:k_hi] - smooth_w * (float(dc * dc) / max(float(max_step), 1.0))
            better = cand > dp[i, k_lo:k_hi]
            if np.any(better):
                idx = np.flatnonzero(better)
                dp[i, k_lo + idx] = cand[idx]
                prev[i, k_lo + idx] = (k_lo - dc + idx).astype(np.int32)

    end_k = int(np.argmax(dp[-1]))
    if dp[-1, end_k] < -1e8:
        return np.array(rows, dtype=np.int64), np.full(len(rows), float(c_start)), 0.0
    cols = np.empty(len(rows), dtype=np.float64)
    k = end_k
    raw_sum = 0.0
    for i in range(len(rows) - 1, -1, -1):
        cols[i] = float(clo + k)
        raw_sum += float(score_grid[rows[i], clo + k])
        k = int(prev[i, k]) if i > 0 and prev[i, k] >= 0 else k
    return np.array(rows, dtype=np.int64), cols, raw_sum / float(len(rows))


def _nose_bridge(profile, nose, lo, hi):
    """Prefer a local notch above the nose over the far end of a sloping forehead."""
    section = profile[lo:hi + 1]
    deepest = lo + int(np.argmin(section))
    if deepest < hi - 1:
        return deepest
    # The forehead can recede beyond the bridge. Remove the overall tilt
    # and require a real dip followed by a rise towards the brow.
    rows = np.arange(lo, hi + 1)
    chord = np.interp(rows, (nose, hi), (profile[nose], profile[hi]))
    rise = np.maximum.accumulate(section[::-1])[::-1] - section
    recess = np.minimum(chord - section, rise)
    if recess.max() < 0.5:
        return lo + int(np.argmax(chord - section))
    return lo + int(np.argmax(recess))


def extract_side_head_features(side_mask, side_cov, side_luma, center, half_ext):
    """Extract canonical side-view head landmarks, throat/nape notches, side jawline DP, ear bbox & profile relief."""
    m = hmet.fill_interior_holes(side_mask)
    res = m.shape[0]
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    px_y = lambda c: float(center[1]) - (float(c) * w_px - float(half_ext))
    px_z = lambda r: float(center[2]) + (float(r) * w_px - float(half_ext))

    post, ant = _subpixel_row_bounds(m, side_cov)
    ys = np.flatnonzero(np.isfinite(ant))
    if len(ys) < 20:
        return None
    y0, y1 = int(ys[0]), int(ys[-1])
    # Interpolate any 1-px gap cleanly
    idx = np.arange(res)
    ok = np.isfinite(ant)
    ant_i = np.interp(idx, idx[ok], ant[ok])
    post_i = np.interp(idx, idx[ok], post[ok])
    widths = ant_i - post_i + 1.0

    # 1. Detect narrow neck band, throat notch T, chin menton & pogonion
    det = hmet._detect_side_chin_throat(m)
    if det is None:
        return None
    ry_crown, ry_men, ry_pog, x_pog, ry_cerv, x_cerv = det
    hh = max(ry_crown - ry_men, 16)
    hd = max(float(np.percentile(widths[ry_men:ry_crown + 1], 95)), 12.0)

    # Refine menton & pogonion with sub-pixel ant_i
    x_pog = float(ant_i[ry_pog])
    x_cerv = float(ant_i[ry_cerv])

    # 2. Detect nape notch N (deepest posterior concavity below occiput bulge)
    occ_band = np.arange(min(y1, ry_men + int(0.35 * hh)), min(y1, ry_men + int(0.80 * hh)) + 1)
    ry_occ = int(occ_band[int(np.argmin(post_i[occ_band]))]) if len(occ_band) else int(ry_men + 0.55 * hh)
    nape_lo = max(y0 + 2, ry_cerv - int(0.28 * hh))
    nape_hi = max(nape_lo + 4, ry_occ - int(0.10 * hh))
    nape_rows = np.arange(nape_lo, min(y1, nape_hi) + 1)
    if len(nape_rows) >= 4:
        # Chord from bottom of nape search to occiput rear peak
        p_lo, p_hi = float(post_i[nape_rows[0]]), float(post_i[ry_occ])
        chord = p_lo + (p_hi - p_lo) * ((nape_rows - nape_rows[0]) / float(max(ry_occ - nape_rows[0], 1)))
        ry_nape = int(nape_rows[int(np.argmax(post_i[nape_rows] - chord))])
    else:
        ry_nape = max(y0, ry_cerv)
    x_nape = float(post_i[ry_nape])

    # 3. Profile facial landmarks by prominence (nose tip, nasion, subnasale, stomion, brow)
    sm_ant = _smooth_1d(ant_i, 3)
    r_brow_ref = min(ry_crown - 2, ry_men + int(round(0.68 * hh)))
    # Baseline chord from pogonion to forehead
    rr = np.arange(ry_men, ry_crown + 1)
    base_ant = sm_ant[ry_pog] + (sm_ant[r_brow_ref] - sm_ant[ry_pog]) * ((rr - ry_pog) / float(max(r_brow_ref - ry_pog, 1)))
    n0 = max(2, int(round(0.18 * hh)))
    n1 = min(len(rr) - 3, int(round(0.56 * hh)))
    if n1 > n0:
        r_nose = ry_men + n0 + int(np.argmax(sm_ant[ry_men + n0:ry_men + n1 + 1] - base_ant[n0:n1 + 1]))
    else:
        r_nose = ry_men + int(round(0.34 * hh))
    # Nasion: deepest anterior recess above nose tip
    na0, na1 = min(ry_crown - 2, r_nose + max(2, int(round(0.06 * hh)))), min(ry_crown - 2, r_nose + max(4, int(round(0.28 * hh))))
    r_nasion = _nose_bridge(sm_ant, r_nose, na0, na1) if na1 > na0 else min(ry_crown - 2, r_nose + int(round(0.16 * hh)))
    # Subnasale: deepest concave notch right below nose tip
    sn0, sn1 = min(r_nose - 1, ry_men + max(2, int(round(0.10 * hh)))), max(ry_men + 2, r_nose - 2)
    if sn1 > sn0:
        # Chord from pogonion to nose tip
        sn_r = np.arange(sn0, sn1 + 1)
        ch_sn = sm_ant[ry_pog] + (sm_ant[r_nose] - sm_ant[ry_pog]) * ((sn_r - ry_pog) / float(max(r_nose - ry_pog, 1)))
        r_subnas = int(sn_r[int(np.argmin(sm_ant[sn_r] - ch_sn))])
    else:
        r_subnas = max(ry_men + 2, r_nose - max(2, int(round(0.07 * hh))))
    # Stomion: lip midpoint / subtle cleft between pogonion and subnasale
    st0, st1 = min(r_subnas - 1, ry_pog + max(1, int(round(0.25 * (r_subnas - ry_pog))))), max(ry_pog + 1, r_subnas - max(1, int(round(0.20 * (r_subnas - ry_pog)))))
    if st1 > st0 + 2:
        st_r = np.arange(st0, st1 + 1)
        r_stomion = int(st_r[int(np.argmin(sm_ant[st_r]))])
    else:
        r_stomion = int(round(0.5 * (ry_pog + r_subnas)))

    # Midline profile prominence measurements (in meters!)
    nose_base_x = sm_ant[r_subnas] + (sm_ant[r_nasion] - sm_ant[r_subnas]) * ((r_nose - r_subnas) / float(max(r_nasion - r_subnas, 1)))
    nose_prom_m = max(0.0, float(sm_ant[r_nose] - nose_base_x)) * w_px
    lip_rows = np.arange(min(ry_pog, r_subnas), max(ry_pog, r_subnas) + 1)
    if len(lip_rows) >= 3:
        lip_ch = sm_ant[ry_pog] + (sm_ant[r_subnas] - sm_ant[ry_pog]) * ((lip_rows - ry_pog) / float(max(r_subnas - ry_pog, 1)))
        lip_prom_m = max(0.0, float(np.max(sm_ant[lip_rows] - lip_ch))) * w_px
    else:
        lip_prom_m = 0.0
    br_hi = min(ry_crown - 2, r_nasion + max(3, int(round(0.14 * hh))))
    brow_prom_m = max(0.0, float(np.max(sm_ant[r_nasion:br_hi + 1]) - sm_ant[r_nasion])) * w_px

    # 4. Side jawline DP curve (menton -> gonion -> sub-ear) + side ear outline
    ev = _edge_evidence_map(side_luma, m)
    side_jaw_y = {}
    side_jaw_conf = 0.0
    r_gon_est = int(np.clip(round(ry_men + 0.24 * hh), ry_men + 3, ry_crown - 4))
    x_gon_est = float(np.clip(x_cerv - 0.04 * hd, post_i[r_gon_est] + 0.25 * hd, x_pog - 0.15 * hd))
    side_ear_box = None
    if ev is not None:
        # Search ear region first so gonion target anchors naturally under the ear
        eb_r0, eb_r1 = int(np.clip(round(ry_men + 0.24 * hh), y0, ry_crown)), int(np.clip(round(ry_men + 0.64 * hh), y0 + 4, ry_crown))
        eb_c0 = int(np.clip(round(float(np.median(post_i[eb_r0:eb_r1 + 1])) + 0.24 * hd), 0, res - 1))
        eb_c1 = int(np.clip(round(float(np.median(ant_i[eb_r0:eb_r1 + 1])) - 0.34 * hd), eb_c0 + 4, res - 1))
        if eb_r1 > eb_r0 + 6 and eb_c1 > eb_c0 + 4:
            sub_ev = ev[eb_r0:eb_r1, eb_c0:eb_c1]
            # Strong interior ear edges
            strong = sub_ev >= max(2.2, float(np.percentile(sub_ev, 88)))
            if int(np.count_nonzero(strong)) >= 12:
                ey, ex = np.nonzero(strong)
                side_ear_box = {
                    "z_bot": px_z(eb_r0 + float(np.percentile(ey, 5))),
                    "z_top": px_z(eb_r0 + float(np.percentile(ey, 95))),
                    "y_back": px_y(eb_c0 + float(np.percentile(ex, 8))),
                    "y_front": px_y(eb_c0 + float(np.percentile(ex, 92))),
                    "conf": round(float(np.mean(sub_ev[strong])), 2),
                }
                r_gon_est = int(np.clip(round(eb_r0 + float(np.percentile(ey, 5)) - 0.05 * hh), ry_men + 3, ry_crown - 6))
                x_gon_est = float(eb_c0 + float(np.percentile(ex, 82)))

        # Trace monotone side jawline from menton up-and-back toward (r_gon_est, x_gon_est)
        r_end_j = min(ry_crown - 4, max(ry_men + 4, r_gon_est + int(round(0.08 * hh))))
        c_lo_j = max(0, int(round(min(x_cerv, x_gon_est) - 0.14 * hd)))
        c_hi_j = min(res - 1, int(round(x_pog + 1.0)))
        j_rows, j_cols, j_sc = _dp_monotone_curve(
            ev, ry_men, r_end_j, min(x_pog, float(c_hi_j)), c_lo_j, c_hi_j,
            dir_sign=-1, max_step=max(2, int(round(0.045 * hd))), smooth_w=0.45,
        )
        j_ev_vals = np.array([float(ev[int(rr_j), int(round(cc_j))]) for rr_j, cc_j in zip(j_rows, j_cols)], dtype=np.float64)
        j_med = float(np.median(j_ev_vals)) if len(j_ev_vals) else 0.0
        if j_sc >= 10.0 and j_med >= 4.0 and (float(j_cols[0] - j_cols[-1]) >= 0.14 * hd):
            side_jaw_conf = float(j_sc)
            j_cols_sm = _smooth_1d(j_cols, 3)
            for rr_j, cc_j in zip(j_rows, j_cols_sm):
                side_jaw_y[int(rr_j)] = px_y(float(cc_j))

    # Fallback anatomical chin -> sub-ear gonion ramp when side jawline ink isn't strongly present
    if not side_jaw_y:
        for rr_j in range(ry_men, r_gon_est + 1):
            t = float(rr_j - ry_men) / float(max(r_gon_est - ry_men, 1))
            cc_j = x_pog + (x_gon_est - x_pog) * (t ** 0.85)
            side_jaw_y[int(rr_j)] = px_y(cc_j)

    return {
        "res": res, "w_px": w_px, "ant": ant_i, "post": post_i, "valid": ok,
        "ry_crown": ry_crown, "ry_men": ry_men, "ry_pog": ry_pog, "ry_cerv": ry_cerv, "ry_nape": ry_nape,
        "ry_nose": r_nose, "ry_nasion": r_nasion, "ry_subnas": r_subnas, "ry_stomion": r_stomion,
        "z_crown": px_z(ry_crown), "z_men": px_z(ry_men), "z_pog": px_z(ry_pog),
        "z_cerv": px_z(ry_cerv), "z_nape": px_z(ry_nape),
        "z_nose": px_z(r_nose), "z_nasion": px_z(r_nasion), "z_subnas": px_z(r_subnas), "z_stomion": px_z(r_stomion),
        "y_pog": px_y(x_pog), "y_cerv": px_y(x_cerv), "y_nape": px_y(x_nape), "y_nose": px_y(float(sm_ant[r_nose])),
        "hh_px": hh, "hd_px": hd, "hh_m": float(hh) * w_px,
        "nose_prom_m": nose_prom_m, "lip_prom_m": lip_prom_m, "brow_prom_m": brow_prom_m,
        "side_jaw_y": side_jaw_y, "side_jaw_conf": round(side_jaw_conf, 2),
        "z_gonion": px_z(r_gon_est), "y_gonion": px_y(x_gon_est), "side_ear_box": side_ear_box,
    }


def _hermite_bridge(hw, r0, r1):
    """Replace ``hw[r0:r1+1]`` with a C1 tangent-matched cubic Hermite bridge (no artificial narrowing)."""
    out = hw.copy()
    span = r1 - r0
    if span < 3:
        return out
    # Estimate smooth tangents just below r0 and just above r1 (over 3-5 rows)
    k = max(2, min(5, span // 4))
    y0, y1 = float(hw[r0]), float(hw[r1])
    m0 = float(hw[r0] - hw[max(0, r0 - k)]) / float(max(1, r0 - max(0, r0 - k)))
    m1 = float(hw[min(len(hw) - 1, r1 + k)] - hw[r1]) / float(max(1, min(len(hw) - 1, r1 + k) - r1))
    # Clamp slopes to prevent overshoot/pinching
    chord = (y1 - y0) / float(span)
    m0 = float(np.clip(m0, min(0.0, chord * 2.0), max(0.6, chord * 2.2))) * float(span)
    m1 = float(np.clip(m1, min(-0.6, chord * 2.0), max(0.6, chord * 2.0))) * float(span)
    t = np.linspace(0.0, 1.0, span + 1)
    h00 = 2.0 * t ** 3 - 3.0 * t ** 2 + 1.0
    h10 = t ** 3 - 2.0 * t ** 2 + t
    h01 = -2.0 * t ** 3 + 3.0 * t ** 2
    h11 = t ** 3 - t ** 2
    curve = h00 * y0 + h10 * m0 + h01 * y1 + h11 * m1
    # Never bow inward below the straight chord by more than 2% or exceed measured outer width
    lin = y0 + (y1 - y0) * t
    out[r0:r1 + 1] = np.minimum(hw[r0:r1 + 1], np.maximum(curve, 0.98 * lin))
    return out


def neck_half_widths(front):
    """Constrain a wide collar to the visible outline as it passes behind the jaw."""
    width = front["hw_sm"].copy()
    chin = int(front["ry_chin"])
    jaw = min(len(width) - 1, max(chin, int(front["r_jaw_top"])))
    span = width[chin:jaw + 1]
    # A visible neck can widen gently into the skull. Reduce the existing
    # 3% allowance by the measured taper. If a collar narrows into the
    # jaw, hold the narrowest width so it cannot follow the cheeks.
    narrow = float(span.min())
    allowance = max(0.0, 0.03 * narrow - (span[0] - narrow))
    span[:] = np.minimum(span, np.minimum.accumulate(span) + allowance)
    width[jaw + 1:] = width[jaw]
    return width


def extract_front_head_features(front_mask, front_cov, front_luma, center, half_ext, side_feat=None):
    """Extract ear-notch Hermite cranium contour, front ear protrusion profile, DP front V-jaw, and eye/mouth cues."""
    m = hmet.fill_interior_holes(front_mask)
    res = m.shape[0]
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    px_x = lambda c: float(center[0]) + (float(c) * w_px - float(half_ext))
    px_z = lambda r: float(center[2]) + (float(r) * w_px - float(half_ext))

    x_l_px, x_r_px = _subpixel_row_bounds(m, front_cov)
    ys = np.flatnonzero(np.isfinite(x_l_px))
    if len(ys) < 20:
        return None
    y0, y1 = int(ys[0]), int(ys[-1])
    mid_x = float(np.median(0.5 * (x_l_px[ys] + x_r_px[ys])))
    hw_l = np.where(np.isfinite(x_r_px), np.maximum(0.5, x_r_px - mid_x), 0.0)
    hw_r = np.where(np.isfinite(x_l_px), np.maximum(0.5, mid_x - x_l_px), 0.0)
    hw_raw = 0.5 * (hw_l + hw_r)
    hw_sm = _smooth_1d(hw_raw, 3)

    ry_crown = y1
    if side_feat is not None:
        ry_chin = int(np.clip(side_feat["ry_men"], y0 + 2, ry_crown - 12))
    else:
        # Fallback: narrowest neck in bottom 45% + slight rise
        lo_n = np.arange(y0, y0 + max(4, int(0.45 * (y1 - y0))))
        ry_chin = int(lo_n[int(np.argmin(np.where(hw_sm[lo_n] > 1.0, hw_sm[lo_n], 1e9)))])
    hh = max(ry_crown - ry_chin, 16)

    # 1. Ear-notch detection & tangent-matched Hermite cranium bridge (ONLY over actual ear span!)
    e_lo = int(np.clip(round(ry_chin + 0.18 * hh), y0 + 2, ry_crown - 8))
    e_hi = int(np.clip(round(ry_chin + 0.68 * hh), e_lo + 6, ry_crown - 4))
    hw_cran = hw_sm.copy()
    ear_span, ear_info = None, None
    # Detect outward ear bump by finding best (r_bot, r_top) chord with significant positive excess & steep shoulders
    dhw = np.gradient(hw_sm)
    best_score, best_pair = 0.0, None
    step_s = max(1, hh // 80)
    for rb in range(e_lo, e_hi - 5, step_s):
        for rt in range(rb + max(6, int(0.12 * hh)), min(e_hi, rb + int(0.46 * hh)) + 1, step_s):
            # Chord from rb to rt
            span = rt - rb
            t_u = np.linspace(0.0, 1.0, span + 1)
            ch = hw_sm[rb] + (hw_sm[rt] - hw_sm[rb]) * t_u
            exc = hw_sm[rb:rt + 1] - ch
            pk = float(np.max(exc))
            if pk < max(1.8, 0.045 * float(np.max(hw_sm[ry_chin:ry_crown + 1]))):
                continue
            # Require positive overhang (no deep negative dip inside span) & shoulder inflection
            if float(np.min(exc)) < -0.35 * pk:
                continue
            frac_pos = float(np.mean(exc > 0.15 * pk))
            if frac_pos < 0.45:
                continue
            # Prefer tight notches around the bump (sharp outward jump at rb, sharp inward drop at rt)
            sh_b = max(0.0, float(np.max(dhw[rb:min(rt, rb + 4)])))
            sh_t = max(0.0, float(-np.min(dhw[max(rb, rt - 3):rt + 1])))
            sc = pk * (0.4 + frac_pos) + 0.45 * (sh_b + sh_t) - 0.04 * float(span)
            if sc > best_score:
                best_score, best_pair = sc, (rb, rt)

    if best_pair is not None:
        # Any convex skull clears a chord. An exposed ear also has a
        # junction where the outline bends out from the temple or jaw.
        reach = max(2, round(0.025 * hh))
        bends = [hw_sm[r - reach] + hw_sm[r + reach] - 2.0 * hw_sm[r] for r in best_pair
                 if y0 + reach <= r <= y1 - reach]
        if max(bends, default=0.0) < max(1.5, 0.4 * reach):
            best_pair = None
    if best_pair is not None:
        rb, rt = best_pair
        hw_cran = _hermite_bridge(hw_sm, rb, rt)
        p_ear = np.maximum(0.0, hw_sm[rb:rt + 1] - hw_cran[rb:rt + 1])
        pk_i = int(np.argmax(p_ear))
        if float(p_ear[pk_i]) >= 1.5:
            ear_span = (rb, rt)
            ear_info = {
                "r_bot": rb, "r_top": rt, "r_peak": rb + pk_i,
                "z_bot": px_z(rb), "z_top": px_z(rt), "z_peak": px_z(rb + pk_i),
                "protrusion_m": float(p_ear[pk_i]) * w_px,
                "cran_hw_m": float(hw_cran[rb + pk_i]) * w_px,
                "ear_hw_m": float(hw_sm[rb + pk_i]) * w_px,
                "profile_m": (p_ear * w_px).tolist(),
            }

    # 2. Symmetric front jaw V-curve via monotone DP on interior edge + face-vs-neck luminance contrast
    ev = _edge_evidence_map(front_luma, m)
    jaw_hw_px = {}
    front_jaw_conf = 0.0
    r_jaw_top = (ear_span[0] if ear_span is not None else int(np.clip(round(ry_chin + 0.34 * hh), ry_chin + 8, ry_crown - 8)))
    if ev is not None and r_jaw_top > ry_chin + 5:
        lu = np.asarray(front_luma, dtype=np.float64)
        # Build symmetric radial score grid S[r, dx] for dx in [0..max_dx]
        max_dx = int(min(res // 2 - 2, math.ceil(float(hw_cran[r_jaw_top]) + 4.0)))
        if max_dx >= 6:
            S = np.zeros((res, max_dx + 1), dtype=np.float64)
            mc = int(round(mid_x))
            for ry in range(max(y0, ry_chin - 3), min(res - 1, r_jaw_top + 2)):
                for dx in range(0, max_dx + 1):
                    c_r, c_l = mc + dx, mc - dx
                    if 0 <= c_l and c_r < res:
                        # Combine dark ink / gradient edge + face-bright-inside vs neck-dark-outside contrast
                        e_sym = 0.5 * (ev[ry, c_r] + ev[ry, c_l])
                        if dx >= 2 and c_l >= 2 and c_r < res - 2:
                            # Positive step if inner skin is brighter than outer neck shadow
                            c_in = 0.5 * (lu[ry, c_r - 2] + lu[ry, c_l + 2])
                            c_out = 0.5 * (lu[ry, c_r + 1] + lu[ry, c_l - 1])
                            e_sym += max(0.0, (c_in - c_out) * 18.0)
                        S[ry, dx] = e_sym
                # Zero outside the outer silhouette
                w_lim = int(min(max_dx, math.ceil(hw_sm[ry]) + 1))
                if w_lim < max_dx:
                    S[ry, w_lim + 1:] = -5.0
            # Trace downward from (r_jaw_top, hw_cran[r_jaw_top]) to ry_chin with non-increasing dx
            c_start_dx = min(max_dx, float(hw_cran[r_jaw_top]))
            j_rows, j_dxs, j_sc = _dp_monotone_curve(
                S, r_jaw_top, ry_chin, c_start_dx, 0, max_dx,
                dir_sign=-1, max_step=max(2, int(round(0.06 * max_dx)) + 1), smooth_w=0.35,
            )
            # Require continuous interior jaw evidence (reject weak clay nose/lip shadows that collapse mid-cheek!)
            d_end = float(j_dxs[-1])
            d_mid = float(j_dxs[len(j_dxs) // 2]) if len(j_dxs) >= 3 else d_end
            w_chin_sil = float(hw_sm[ry_chin])
            j_path_sc = np.array([float(S[int(rr_j), int(round(dj))]) for rr_j, dj in zip(j_rows, j_dxs)], dtype=np.float64)
            j_med = float(np.median(j_path_sc)) if len(j_path_sc) else 0.0
            if (j_sc >= 11.0 and j_med >= 4.0 and d_end < 0.72 * max(w_chin_sil, 1.0)
                    and d_mid >= 0.34 * c_start_dx and float(j_dxs[0] - d_end) >= 0.25 * c_start_dx):
                front_jaw_conf = float(j_sc)
                j_sm = _smooth_1d(j_dxs, 3)
                # Ensure strictly non-increasing downward & starts cleanly at outer cheek width
                j_sm[0] = float(hw_cran[r_jaw_top])
                for k in range(1, len(j_sm)):
                    j_sm[k] = min(j_sm[k], j_sm[k - 1])
                for rr_j, d_j in zip(j_rows, j_sm):
                    jaw_hw_px[int(rr_j)] = float(max(0.5, d_j))

        if not jaw_hw_px:
            jaw_hw_px, front_jaw_conf = jaw.shaded_chin(lu, m, round(mid_x), ry_chin, hh, hw_cran, r_jaw_top)

    eye_hw = float(hw_cran[min(res - 1, int(ry_chin + 0.46 * hh))])
    eye_info = eyes.measure_eye_band(ev, mid_x, ry_chin, hh, eye_hw, w_px, px_z(ry_chin), luma=front_luma)
    mouth_info = mouth.measure_mouth(front_luma, mid_x, ry_chin, hh, side_feat) if ev is not None else {}

    return {
        "res": res, "w_px": w_px, "mid_x": mid_x, "x_mid_w": px_x(mid_x),
        "ry_crown": ry_crown, "ry_chin": ry_chin, "hh_px": hh, "hh_m": float(hh) * w_px,
        "hw_raw": hw_raw, "hw_sm": hw_sm, "hw_cran": hw_cran,
        "ear_span": ear_span, "ear_info": ear_info,
        "r_jaw_top": r_jaw_top, "jaw_hw_px": jaw_hw_px, "front_jaw_conf": round(front_jaw_conf, 2),
        "eye_z_m": None, "eye_spacing_m": None, "eye_width_m": None, "eye_h_m": None, "eye_conf": 0.0,
        **eye_info, **mouth_info,
    }
