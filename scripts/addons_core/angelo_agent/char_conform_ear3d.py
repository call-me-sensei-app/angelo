# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy character-agnostic 3D ear envelope detection and local root-collar pre-warp.

Zero ``bpy`` dependencies. Operates uniformly on heads, busts with clavicles, full-body meshes,
detached auricles, stylized/realistic ear proportions, and earless or hair-covered fallbacks.
"""

import math
import numpy as np

from . import char_conform_body3d as body3d, char_conform_face3d as face3d

_GRID, _PAD, _N_THETA, _N_HARM = 96, 4, 64, 6


def _slide_1d(arr, r, axis, mode="min", bias=None):
    pw = [(0, 0), (0, 0)]
    pw[axis] = (r, r)
    win = np.lib.stride_tricks.sliding_window_view(np.pad(arr, pw, mode="edge"), 2 * r + 1, axis=axis)
    if bias is not None:
        win = (win + bias) if mode == "min" else (win - bias)
    return win.min(axis=-1) if mode == "min" else win.max(axis=-1)


def _morph_open_cranium(d_map, r_px, r_ball_m, px):
    """Separable 1D grayscale rolling-ball opening estimating the smooth cranium wall beneath ears."""
    dx = np.arange(-r_px, r_px + 1, dtype=np.float64) * px
    bias = (dx * dx) / max(2.0 * r_ball_m, 1e-6)
    e = _slide_1d(_slide_1d(d_map, r_px, 0, "min", bias), r_px, 1, "min", bias)
    return np.maximum(0.0, _slide_1d(_slide_1d(e, r_px, 0, "max", bias), r_px, 1, "max", bias))


def _dilate_2d(mask, r=1):
    m = mask.astype(np.int8)
    return _slide_1d(_slide_1d(m, r, 0, "max"), r, 1, "max") > 0


def _rasterize_side_height(pa, pb, pc, tris, b0, c0, px, g=_GRID, *, dense=False):
    """Rasterize lateral height ``D(row_b, col_c) = max(side_lat)`` on a ``g x g`` side-view grid."""
    d_map, pos_v = np.zeros((g, g), dtype=np.float64), pa > 0.0
    if np.any(pos_v):
        np.maximum.at(d_map, (np.clip(np.rint((pb[pos_v] - b0) / px).astype(np.int32), 0, g - 1),
                              np.clip(np.rint((pc[pos_v] - c0) / px).astype(np.int32), 0, g - 1)), pa[pos_v])
    if dense or len(tris) == 0:
        if dense:
            c_hi = _slide_1d(_slide_1d(d_map, 2, 0, "max"), 2, 1, "max")
            d_map = np.maximum(d_map, _slide_1d(_slide_1d(c_hi, 2, 0, "min"), 2, 1, "min"))
        return d_map

    ta = pa[tris]
    keep = np.max(ta, axis=1) > 0.0
    if not np.any(keep):
        return d_map
    kt = tris[keep]
    ta, tb, tc = ta[keep], pb[kt], pc[kt]
    fb, fc = (tb - b0) / px, (tc - c0) / px
    ma = np.concatenate([ta.mean(1), 0.5 * (ta[:, 0] + ta[:, 1]), 0.5 * (ta[:, 1] + ta[:, 2]), 0.5 * (ta[:, 2] + ta[:, 0])])
    mb = np.concatenate([fb.mean(1), 0.5 * (fb[:, 0] + fb[:, 1]), 0.5 * (fb[:, 1] + fb[:, 2]), 0.5 * (fb[:, 2] + fb[:, 0])])
    mc = np.concatenate([fc.mean(1), 0.5 * (fc[:, 0] + fc[:, 1]), 0.5 * (fc[:, 1] + fc[:, 2]), 0.5 * (fc[:, 2] + fc[:, 0])])
    mp = ma > 0.0
    if np.any(mp):
        np.maximum.at(d_map, (np.clip(np.rint(mb[mp]).astype(np.int32), 0, g - 1),
                              np.clip(np.rint(mc[mp]).astype(np.int32), 0, g - 1)), ma[mp])
    r0, r1 = np.clip(np.floor(fb.min(1)).astype(np.int32), 0, g - 1), np.clip(np.ceil(fb.max(1)).astype(np.int32), 0, g - 1)
    k0, k1 = np.clip(np.floor(fc.min(1)).astype(np.int32), 0, g - 1), np.clip(np.ceil(fc.max(1)).astype(np.int32), 0, g - 1)
    hb_all, wb_all = r1 - r0 + 1, k1 - k0 + 1
    big = (hb_all > 2) | (wb_all > 2)
    if np.any(big):
        idx = np.flatnonzero(big)
        hb, wb = hb_all[idx], wb_all[idx]
        areas = hb * wb
        tot = int(areas.sum())
        if 0 < tot <= 500000:
            ti = np.repeat(idx, areas)
            loc = np.arange(tot, dtype=np.int32) - np.repeat(np.cumsum(areas) - areas, areas)
            w_rep = np.repeat(wb, areas)
            rr, cc = np.repeat(r0[idx], areas) + (loc // w_rep), np.repeat(k0[idx], areas) + (loc % w_rep)
            b0v, b1v, b2v, c0v, c1v, c2v = fb[ti, 0], fb[ti, 1], fb[ti, 2], fc[ti, 0], fc[ti, 1], fc[ti, 2]
            den = (b1v - b0v) * (c2v - c0v) - (b2v - b0v) * (c1v - c0v)
            ok = np.abs(den) > 1e-9
            inv = np.where(ok, 1.0 / np.where(ok, den, 1.0), 0.0)
            u1 = ((rr - b0v) * (c2v - c0v) - (b2v - b0v) * (cc - c0v)) * inv
            u2 = ((b1v - b0v) * (cc - c0v) - (rr - b0v) * (c1v - c0v)) * inv
            ins = ok & ((1.0 - u1 - u2) >= -1e-4) & (u1 >= -1e-4) & (u2 >= -1e-4)
            if np.any(ins):
                t_in = ti[ins]
                aa = (1.0 - u1[ins] - u2[ins]) * ta[t_in, 0] + u1[ins] * ta[t_in, 1] + u2[ins] * ta[t_in, 2]
                pa_m = aa > 0.0
                if np.any(pa_m):
                    np.maximum.at(d_map, (rr[ins][pa_m], cc[ins][pa_m]), aa[pa_m])
    return d_map


def _connected_components_2d(mask):
    """4-connected component extraction on a 2D boolean mask, sorted by descending pixel area."""
    h, w = mask.shape
    vis, comps = np.zeros_like(mask), []
    for r0, c0 in zip(*np.nonzero(mask)):
        r0, c0 = int(r0), int(c0)
        if vis[r0, c0]:
            continue
        stack, pts = [(r0, c0)], []
        vis[r0, c0] = True
        while stack:
            cr, cc = stack.pop()
            pts.append((cr, cc))
            for nr, nc in ((cr - 1, cc), (cr + 1, cc), (cr, cc - 1), (cr, cc + 1)):
                if 0 <= nr < h and 0 <= nc < w and mask[nr, nc] and not vis[nr, nc]:
                    vis[nr, nc] = True; stack.append((nr, nc))
        comps.append(pts)
    comps.sort(key=len, reverse=True)
    return comps


def _bilinear_sample(grid, bv, cv, b0, c0, px):
    g = grid.shape[0]
    fb = np.clip((bv - b0) / px, 0.0, float(g - 1) - 1e-6)
    fc = np.clip((cv - c0) / px, 0.0, float(g - 1) - 1e-6)
    r0, k0 = np.floor(fb).astype(np.int32), np.floor(fc).astype(np.int32)
    r1, k1, wb, wc = np.minimum(r0 + 1, g - 1), np.minimum(k0 + 1, g - 1), fb - r0, fc - k0
    return (1.0 - wb) * ((1.0 - wc) * grid[r0, k0] + wc * grid[r0, k1]) + wb * ((1.0 - wc) * grid[r1, k0] + wc * grid[r1, k1])


def _interp_polar(r_theta, theta):
    n = len(r_theta)
    u = np.mod(theta, 2.0 * math.pi) * (float(n) / (2.0 * math.pi))
    i0 = np.floor(u).astype(np.int32) % n
    f = u - np.floor(u)
    return (1.0 - f) * r_theta[i0] + f * r_theta[(i0 + 1) % n]


def _extract_polar_contour(comp_m, cb, cc, b0, c0, px, n_th=_N_THETA, n_harm=_N_HARM):
    """Extract 64-angle smooth polar contour ``R(theta)`` of ``comp_m`` around ``(cb, cc)``."""
    g, (rs, cs) = comp_m.shape[0], np.nonzero(comp_m)
    gb, gc = b0 + rs * px, c0 + cs * px
    r_max = max(float(np.max(np.hypot(gb - cb, gc - cc))) + 1.5 * px, 2.0 * px)
    thetas, radii = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False), np.linspace(0.0, r_max, 48)
    ib = np.clip(np.rint((cb + radii[None, :] * np.cos(thetas)[:, None] - b0) / px).astype(np.int32), 0, g - 1)
    ic = np.clip(np.rint((cc + radii[None, :] * np.sin(thetas)[:, None] - c0) / px).astype(np.int32), 0, g - 1)
    hits = comp_m[ib, ic]
    has_hit = np.any(hits, axis=1)
    r_raw = np.where(has_hit, radii[(hits.shape[1] - 1) - np.argmax(hits[:, ::-1], axis=1)] + 0.5 * px, np.nan)
    if np.any(~has_hit):
        good = np.flatnonzero(has_hit)
        r_raw = (np.interp(np.arange(n_th), np.concatenate([good - n_th, good, good + n_th]), np.tile(r_raw[good], 3))
                 if len(good) else np.full(n_th, max(float(np.mean(np.hypot(gb - cb, gc - cc))), px)))
    fft = np.fft.rfft(r_raw)
    fft[int(n_harm) + 1:] = 0.0
    return np.maximum(np.fft.irfft(fft, n=n_th), 0.5 * px)


def _component_prominence(comp_m, d_map):
    ring = _dilate_2d(comp_m, 2) & (~comp_m) & (d_map > 0.0)
    return float(d_map[comp_m].max()) - (float(np.percentile(d_map[ring], 95)) if np.any(ring) else 0.0)


def detect_ear_envelopes(verts, tris, lm_pts, *, head_frame=None, neck_cut=None):
    """Detect left and right 3D ear envelopes, smooth polar contours, and normalized flap coords."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3) if tris is not None and len(tris) else np.zeros((0, 3), dtype=np.int64)
    n, pts = len(v), face3d._lm_dict(lm_pts)
    fr0 = head_frame if isinstance(head_frame, dict) else face3d.build_head_frame(v[::max(1, n // 4096)], pts)
    empty = {"L": None, "R": None, "ear_mask_l": np.zeros(n, dtype=bool), "ear_mask_r": np.zeros(n, dtype=bool), "head_frame": fr0}
    if n < 24:
        return empty

    valid_v = np.ones(n, dtype=bool)
    if neck_cut is not None and len(neck_cut) == 2:
        cut_c, cut_n = np.asarray(neck_cut[0], dtype=np.float64).reshape(3), np.asarray(neck_cut[1], dtype=np.float64).reshape(3)
        cn = float(np.linalg.norm(cut_n))
        if cn > 1e-12:
            valid_v &= ((v - cut_c[None, :]) @ (cut_n / cn)) >= -1e-6
    if int(np.count_nonzero(valid_v)) < 24:
        return empty

    lat, up, fwd, mid_a = fr0["lat"], fr0["up"], fr0["fwd"], float(fr0["mid_lat"])
    a, b, c = v @ lat, v @ up, v @ fwd
    b_top = float(pts["crown"] @ up) if "crown" in pts else (float(pts["HEAD_TOP"] @ up) if "HEAD_TOP" in pts else float(b[valid_v].max()))
    if "EYE_L" in pts and "EYE_R" in pts:
        eye_b, eye_c = 0.5 * float((pts["EYE_L"] + pts["EYE_R"]) @ up), min(float(pts["EYE_L"] @ fwd), float(pts["EYE_R"] @ fwd))
        eye_sp = max(float(np.linalg.norm(pts["EYE_L"] - pts["EYE_R"])), 1e-4)
        chin_b = float(pts["CHIN"] @ up) if "CHIN" in pts else ((float(pts["NOSE_TIP"] @ up) if "NOSE_TIP" in pts else eye_b - 0.35 * eye_sp) - 1.05 * eye_sp)
    else:
        b_lo_v = float(pts["NECK"] @ up) if "NECK" in pts else float(b[valid_v].min())
        # A cropped bust can include both shoulders. Use the measured chin even
        # without eye landmarks so the shoulder flare cannot win the ear search.
        chin_b = b_lo_v + 0.16 * (b_top - b_lo_v)
        if "CHIN" in pts and b_lo_v <= float(pts["CHIN"] @ up) < b_top:
            chin_b = float(pts["CHIN"] @ up)
        hh0 = max(b_top - chin_b, 1e-4)
        eye_b, eye_sp = chin_b + 0.5 * hh0, hh0 / 3.0
        c_v = c[valid_v & (b >= chin_b)]
        eye_c = float(c_v.min() + 0.78 * max(float(c_v.max() - c_v.min()), 1e-4)) if len(c_v) else float(c[valid_v].max())

    face_h, cran_h = max(eye_b - chin_b, 0.35 * eye_sp), max(b_top - chin_b, 1.5 * max(eye_b - chin_b, 0.35 * eye_sp), 1e-4)
    b_crop_lo = max(chin_b - 0.22 * cran_h, float(pts["NECK"] @ up) - 0.05 * cran_h) if "NECK" in pts else (chin_b - 0.22 * cran_h)
    head_m = valid_v & (b >= b_crop_lo) & (np.abs(a - mid_a) <= 1.25 * cran_h)
    head_m = head_m if int(np.count_nonzero(head_m)) >= 24 else valid_v
    if head_frame is None:
        fr = face3d.build_head_frame(v[head_m], pts)
        lat, up, fwd, mid_a = fr["lat"], fr["up"], fr["fwd"], float(fr["mid_lat"])
        a, b, c = v @ lat, v @ up, v @ fwd
    else:
        fr = head_frame

    a_cran = a[head_m & (b >= chin_b)]
    head_w = max(float(np.ptp(a_cran)) if len(a_cran) >= 8 else float(np.ptp(a[head_m])), 1e-4)
    head_diag = max(float(np.linalg.norm(v[head_m].max(axis=0) - v[head_m].min(axis=0))), 1e-4)
    b_h, c_h = b[head_m], c[head_m]
    b_min_h, b_max_h, c_min_h, c_max_h = float(b_h.min()), float(b_h.max()), float(c_h.min()), float(c_h.max())
    px = max(b_max_h - b_min_h, c_max_h - c_min_h, 1e-4) / float(_GRID - 1 - 2 * _PAD)
    b0, c0 = 0.5 * (b_min_h + b_max_h) - 0.5 * (_GRID - 1) * px, 0.5 * (c_min_h + c_max_h) - 0.5 * (_GRID - 1) * px
    r_px = max(3, int(round(0.085 * ((b_max_h - b_min_h) / px))))
    dense = len(t) > 40000
    ht = np.zeros((0, 3), dtype=np.int64) if (dense or not len(t)) else t[head_m[t].any(axis=1)]
    gb, gc = b0 + np.arange(_GRID, dtype=np.float64) * px, c0 + np.arange(_GRID, dtype=np.float64) * px
    band_bc = (gb[:, None] >= chin_b + 0.05 * face_h) & (gb[:, None] <= eye_b + 0.65 * face_h) & (gc[None, :] <= eye_c - 0.04 * eye_sp)
    ib_all, ic_all = np.clip(np.rint((b - b0) / px).astype(np.int32), 0, _GRID - 1), np.clip(np.rint((c - c0) / px).astype(np.int32), 0, _GRID - 1)

    out = {"L": None, "R": None, "ear_mask_l": np.zeros(n, dtype=bool), "ear_mask_r": np.zeros(n, dtype=bool), "head_frame": fr}
    for key, side in (("L", 1.0), ("R", -1.0)):
        s_lat = side * (a - mid_a)
        d_map = _rasterize_side_height(s_lat[head_m] if dense else s_lat, b_h if dense else b, c_h if dense else c, ht, b0, c0, px, _GRID, dense=dense)
        d_cr = _morph_open_cranium(d_map, r_px, 0.45 * cran_h, px)
        p_map, in_band = np.maximum(0.0, d_map - d_cr), band_bc & (d_cr > 0.25 * head_w * 0.5)
        p_max_band = float((p_map * in_band).max()) if np.any(in_band) else 0.0
        if p_max_band < 0.012 * head_w:
            continue
        best = None
        for comp in _connected_components_2d((p_map > max(0.012 * head_w, 0.16 * p_max_band)) & in_band):
            if len(comp) < 10:
                continue
            cm = np.zeros((_GRID, _GRID), dtype=bool); rr, cc_i = zip(*comp); cm[rr, cc_i] = True
            p_c = float(p_map[cm].max())
            if p_c >= 0.012 * head_w and _component_prominence(cm, d_map) >= 0.012 * head_w:
                best = (cm, p_c); break
        if best is None:
            continue
        comp_m, p_c = best
        if p_c < 0.85 * p_max_band:
            pk = int(np.argmax(np.where(comp_m, p_map, -1.0)))
            pr, pc_i = pk // _GRID, pk % _GRID
            for comp in _connected_components_2d((p_map > max(0.012 * head_w, 0.16 * p_c)) & in_band):
                if (pr, pc_i) in comp:
                    cm2 = np.zeros((_GRID, _GRID), dtype=bool); rr, cc_i = zip(*comp); cm2[rr, cc_i] = True
                    if _component_prominence(cm2, d_map) >= 0.012 * head_w and len(comp) <= int(2.2 * np.count_nonzero(comp_m)):
                        comp_m = cm2
                    break

        cand = head_m & _dilate_2d(comp_m, 1)[ib_all, ic_all]
        c_idx = np.flatnonzero(cand)
        if len(c_idx) < 4:
            continue
        d_cr_c = _bilinear_sample(d_cr, b[c_idx], c[c_idx], b0, c0, px)
        keep_f = s_lat[c_idx] > d_cr_c - 0.010 * head_diag
        f_idx = c_idx[keep_f]
        if len(f_idx) < 4:
            continue
        vm = np.zeros(n, dtype=bool); vm[f_idx] = True
        h_raw = s_lat[f_idx] - d_cr_c[keep_f]
        p_max = max(float(p_map[comp_m].max()), float(np.percentile(h_raw, 98)), 1e-4)
        root_sel = np.abs(h_raw) <= float(np.percentile(np.abs(h_raw), 25)) + 1e-6
        c_3d = np.mean(v[f_idx[root_sel]], axis=0) if np.any(root_sel) else np.mean(v[f_idx], axis=0)
        cb, cc_w = float(c_3d @ up), float(c_3d @ fwd)
        if not comp_m[int(np.clip(round((cb - b0) / px), 0, _GRID - 1)), int(np.clip(round((cc_w - c0) / px), 0, _GRID - 1))]:
            rs, cs = np.nonzero(comp_m)
            cb, cc_w = float(b0 + rs.mean() * px), float(c0 + cs.mean() * px)
            c_3d = (mid_a + side * float(_bilinear_sample(d_cr, np.array([cb]), np.array([cc_w]), b0, c0, px)[0])) * lat + cb * up + cc_w * fwd
        r_theta = _extract_polar_contour(comp_m, cb, cc_w, b0, c0, px)
        db_v, dc_v = b[f_idx] - cb, c[f_idx] - cc_w
        theta = np.mod(np.arctan2(dc_v, db_v), 2.0 * math.pi)
        rho_hat = np.clip(np.hypot(db_v, dc_v) / np.maximum(_interp_polar(r_theta, theta), 1e-5), 0.0, 1.35)
        d_cr_root = float(_bilinear_sample(d_cr, np.array([cb]), np.array([cc_w]), b0, c0, px)[0])
        out[key] = {
            "side": side, "C_3d": c_3d, "C_b": cb, "C_c": cc_w, "R_theta": r_theta,
            "area_2d": float(np.count_nonzero(comp_m)) * (px * px), "P_max": p_max,
            "vert_mask": vm, "vert_idx": f_idx, "theta": theta, "rho_hat": rho_hat,
            "h_hat": np.clip(h_raw / p_max, -0.35, 1.25), "D_cr": d_cr, "D_cr_root": d_cr_root,
            "b0": b0, "c0": c0, "px": px, "lat": lat, "up": up, "fwd": fwd, "mid_lat": mid_a, "mask_2d": comp_m,
        }
        out["ear_mask_l" if key == "L" else "ear_mask_r"] = vm
    return out


def _root_collar_weights(flap_mask, edges, n_verts):
    """0.0 outside flap and on connected root boundary ring; smoothly diffused 4 rings inward."""
    w = flap_mask.astype(np.float64)
    if edges is None or len(edges) == 0:
        return w
    e = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    u, v = e[:, 0], e[:, 1]
    deg = np.bincount(u, minlength=n_verts).astype(np.float64) + np.bincount(v, minlength=n_verts).astype(np.float64)
    cross, root_ring = flap_mask[u] != flap_mask[v], np.zeros(n_verts, dtype=bool)
    if np.any(cross):
        root_ring[u[cross]] = True; root_ring[v[cross]] = True; root_ring &= flap_mask
    pin_zero = (~flap_mask) | root_ring
    w[pin_zero] = 0.0
    active = (deg > 0.0) & (~pin_zero)
    if not np.any(active):
        return w
    for _ in range(4):
        nb = np.bincount(u, weights=w[v], minlength=n_verts) + np.bincount(v, weights=w[u], minlength=n_verts)
        w[active] = 0.5 * w[active] + 0.5 * (nb[active] / deg[active])
        w[pin_zero] = 0.0
    return np.clip(w, 0.0, 1.0)


def _best_polar_rotation(r_src, r_tgt):
    thetas, rs = np.linspace(0.0, 2.0 * math.pi, len(r_src), endpoint=False), r_src / max(float(np.mean(r_src)), 1e-6)
    best_th, best_sc = 0.0, -1.0
    for deg in np.linspace(-25.0, 25.0, 21):
        dth = math.radians(float(deg))
        rt = _interp_polar(r_tgt, thetas + dth); rt /= max(float(np.mean(rt)), 1e-6)
        sc = float(np.sum(np.minimum(rs, rt) ** 2)) / max(float(np.sum(np.maximum(rs, rt) ** 2)), 1e-9) + 1e-3 * math.cos(dth)
        if sc > best_sc:
            best_sc, best_th = sc, dth
    return best_th


def prewarp_ears(verts, edges, src_ears, tgt_ears, *, lock_weights=None):
    """Locally pre-warp source ears onto target ear envelopes with zero temple displacement."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n, verts_out, ear_rest_mask = len(v), v.copy(), np.zeros(len(v), dtype=bool)
    lock_w = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(n), 0.0, 1.0) if (lock_weights is not None and n) else np.zeros(n, dtype=np.float64)
    lp_vi_all, lp_tgts_all, lp_w_all, ear_scale_ratios = [], [], [], {}

    for key, side in (("L", 1.0), ("R", -1.0)):
        se = src_ears.get(key) if isinstance(src_ears, dict) else None
        te = tgt_ears.get(key) if isinstance(tgt_ears, dict) else None
        if se is None or te is None or not len(se["vert_idx"]):
            continue
        ear_scale_ratios[key] = float(np.clip(math.sqrt(te["area_2d"] / max(se["area_2d"], 1e-8)), 0.45, 2.2))
        dth, f_idx = _best_polar_rotation(se["R_theta"], te["R_theta"]), se["vert_idx"]
        th_new = np.mod(se["theta"] + dth, 2.0 * math.pi)
        rho_star = se["rho_hat"] * _interp_polar(te["R_theta"], th_new)
        b_star, c_star = te["C_b"] + rho_star * np.cos(th_new), te["C_c"] + rho_star * np.sin(th_new)
        d_cr_t = np.maximum(_bilinear_sample(te["D_cr"], b_star, c_star, te["b0"], te["c0"], te["px"]), 0.75 * te["D_cr_root"])
        p_eff = se["P_max"] * float(np.clip(te["P_max"] / max(se["P_max"], 1e-4), 0.4, 2.8))
        a_star = te["mid_lat"] + side * (d_cr_t + se["h_hat"] * p_eff)
        x_star = a_star[:, None] * te["lat"][None, :] + b_star[:, None] * te["up"][None, :] + c_star[:, None] * te["fwd"][None, :]

        w_col = _root_collar_weights(se["vert_mask"], edges, n)[f_idx]
        eff_w = w_col * (1.0 - lock_w[f_idx])
        verts_out[f_idx] = v[f_idx] + eff_w[:, None] * (x_star - v[f_idx])
        ear_rest_mask[f_idx] |= (eff_w > 0.05)

        w_lp = 1.6 * body3d.smoothstep(se["rho_hat"], 0.20, 0.60) * w_col * (1.0 - lock_w[f_idx])
        keep = w_lp > 0.05
        if np.any(keep):
            lp_vi_all.append(f_idx[keep]); lp_tgts_all.append(x_star[keep]); lp_w_all.append(w_lp[keep])

    if lp_vi_all:
        return verts_out, ear_rest_mask, np.concatenate(lp_vi_all).astype(np.int64), np.vstack(lp_tgts_all), np.concatenate(lp_w_all), ear_scale_ratios
    return verts_out, ear_rest_mask, np.zeros(0, dtype=np.int64), np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64), ear_scale_ratios


def preserve_ears_2d(v_cur, v_ref, src_ears, edges, *, target_ear_ext=None, lock_weights=None):
    """Restore clean upright 3D ear anatomy after 2D Stage 1 RBF with root-collar scaling to target protrusion."""
    vc, vr = np.asarray(v_cur, dtype=np.float64).reshape(-1, 3), np.asarray(v_ref, dtype=np.float64).reshape(-1, 3)
    n, out, ear_mask, ear_groups = len(vc), vc.copy(), np.zeros(len(vc), dtype=bool), []
    if n == 0 or not isinstance(src_ears, dict):
        return out, ear_mask, ear_groups
    lock_w = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(n), 0.0, 1.0) if lock_weights is not None else np.zeros(n, dtype=np.float64)
    t_ext = target_ear_ext if isinstance(target_ear_ext, dict) else {}

    for key, side in (("L", 1.0), ("R", -1.0)):
        se = src_ears.get(key)
        if not isinstance(se, dict) or len(se.get("vert_idx", ())) < 8:
            continue
        f_idx = np.asarray(se["vert_idx"], dtype=np.int64)
        w_all = _root_collar_weights(se["vert_mask"], edges, n)
        w_f = w_all[f_idx]
        if float(w_f.max()) <= 1e-4:
            w_f = np.clip(np.asarray(se.get("h_hat", np.zeros(len(f_idx))), dtype=np.float64), 0.0, 1.0)
        elif float(w_f.max()) < 0.85:
            w_f = np.clip(w_f / float(w_f.max()), 0.0, 1.0)
        if float(w_f.max()) <= 1e-4:
            continue
        root_loc = w_f <= 0.15
        r_idx = f_idx[root_loc] if int(np.count_nonzero(root_loc)) >= 4 else f_idx
        c_ref, c_cur = np.mean(vr[r_idx], axis=0), np.mean(vc[r_idx], axis=0)
        rad_ref = max(float(np.sqrt(np.mean(np.sum((vr[r_idx] - c_ref[None, :]) ** 2, axis=1)))), 1e-5)
        rad_cur = max(float(np.sqrt(np.mean(np.sum((vc[r_idx] - c_cur[None, :]) ** 2, axis=1)))), 1e-5)
        s_cran = float(np.clip(rad_cur / rad_ref, 0.35, 2.2))

        lat, up, fwd = se["lat"], se["up"], se["fwd"]
        rel = vr[f_idx] - c_ref[None, :]
        d_lat, d_up, d_fwd = (rel @ lat) * side, rel @ up, rel @ fwd
        s_yz, s_lat, dz_shift = s_cran, s_cran, 0.0
        if key in t_ext and t_ext[key] is not None:
            x_cran_t, x_ear_t, z_ear_t = t_ext[key]
            p_base = max(float(se["P_max"]) * s_cran, 1e-4)
            p_tgt = max(abs(float(x_ear_t) - float(x_cran_t)), 0.002)
            r_p = p_tgt / p_base
            d_lat_base = max(float(np.percentile(d_lat, 98)), float(se["P_max"]), 1e-4) * s_cran
            r_lat = max(p_tgt, side * (float(x_ear_t) - float(c_cur[0]))) / max(d_lat_base, 1e-4)
            s_yz = s_cran * float(np.clip(r_p ** 0.38, 0.68, 1.55))
            s_lat = s_cran * float(np.clip(r_lat, 0.62, 1.95))
            ear_h = max(float(np.ptp(d_up)) * s_yz, 1e-4)
            cur_mid_z = float(c_cur @ up) + float(np.mean(d_up)) * s_yz
            dz_shift = float(np.clip(float(z_ear_t) - cur_mid_z, -0.45 * ear_h, 0.45 * ear_h))

        x_clean = (c_cur[None, :] + (side * s_lat * d_lat)[:, None] * lat[None, :]
                   + (s_yz * d_up + dz_shift)[:, None] * up[None, :] + (s_yz * d_fwd)[:, None] * fwd[None, :])
        eff_w = w_f * (1.0 - lock_w[f_idx])
        out[f_idx] = (1.0 - eff_w)[:, None] * vc[f_idx] + eff_w[:, None] * x_clean
        ear_mask[f_idx] = True
        ear_groups.append((f_idx, w_f, x_clean))
    return out, ear_mask, ear_groups


def extract_target_ear_ext(t_anc):
    """Extract target 2D front-view ``{side: (x_cran, x_ear, z_ear)}`` from ``extract_*_2d_*`` anchors."""
    out = {}
    if not isinstance(t_anc, dict):
        return out
    for s in ("L", "R"):
        pk = t_anc.get("HEAD_EAR_PEAK_" + s)
        if pk is None:
            pk = t_anc.get("EAR_PEAK_" + s)
        if pk is None:
            continue
        pe = np.asarray(pk, dtype=np.float64).reshape(3)
        cr = [np.asarray(v, dtype=np.float64).reshape(3) for k, v in t_anc.items()
              if k.endswith("_" + s) and "EAR_PEAK" not in k and (k.startswith("HEAD_") or k.startswith("FB_"))]
        if cr:
            xc = float(min(cr, key=lambda p: abs(float(p[2]) - float(pe[2])))[0])
            out[s] = (xc, float(pe[0]), float(pe[2]))
    return out


def _clamp_rotation_angle(R, max_deg):
    """Clamp a 3x3 proper rotation matrix to at most ``max_deg`` around its axis (Rodrigues)."""
    tr = float(np.clip(0.5 * (np.trace(R) - 1.0), -1.0, 1.0))
    ang, lim = math.acos(tr), math.radians(max(float(max_deg), 0.1))
    if ang <= lim or ang < 1e-7:
        return R
    ax = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64) / max(2.0 * math.sin(ang), 1e-12)
    ax_n = float(np.linalg.norm(ax))
    if ax_n < 1e-8:
        return np.eye(3, dtype=np.float64)
    ax /= ax_n
    K = np.array([[0.0, -ax[2], ax[1]], [ax[2], 0.0, -ax[0]], [-ax[1], ax[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(lim) * K + (1.0 - math.cos(lim)) * (K @ K)


def add_ear_similarity_terms(H, rhs, verts, ear_groups, lam, umeyama_fn, apply_sim_fn, *, strength=1.25, lock_w=None, max_rot_deg=None):
    """Add per-ear 3D similarity anchor terms to block-SPD ``(H, rhs)`` (optionally clamping rotation angle)."""
    for idx, ew, ref_pts in ear_groups:
        if len(idx) < 8:
            continue
        w_eff = ew if lock_w is None else ew * (1.0 - lock_w[idx])
        w_sum = float(w_eff.sum())
        if w_sum <= 1e-8:
            continue
        wn = w_eff / w_sum
        s_e, r_e, _t = umeyama_fn(ref_pts, verts[idx], weights=wn)
        s_e = float(np.clip(s_e, 0.88 if max_rot_deg else 0.82, 1.15 if max_rot_deg else 1.22))
        if float(np.linalg.det(r_e)) < 0.0:
            r_e = np.eye(3, dtype=np.float64)
        elif max_rot_deg is not None:
            r_e = _clamp_rotation_angle(r_e, float(max_rot_deg))
        mu_r, mu_c = np.sum(wn[:, None] * ref_pts, axis=0), np.sum(wn[:, None] * verts[idx], axis=0)
        v_sim = apply_sim_fn(ref_pts, s_e, r_e, mu_c - s_e * (r_e @ mu_r))
        w_a = (float(strength) * float(lam)) * w_eff
        H[idx, 0, 0] += w_a; H[idx, 1, 1] += w_a; H[idx, 2, 2] += w_a
        rhs[idx] += w_a[:, None] * (v_sim - verts[idx])
