# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy unified closed-socket & open-hole eyelid aperture detector and non-flipping rest pre-warp.

Zero ``bpy`` and zero SciPy dependencies. Works across closed realistic eyelid slits, wide closed
stylized sockets, open-boundary eye holes, and synthetic sphere fixtures in both opening and closing
directions.
"""

import math
import numpy as np

from . import char_conform_face3d as face3d

_N_THETA = 64
_THETA = np.linspace(0.0, 2.0 * math.pi, _N_THETA, endpoint=False, dtype=np.float64)
_COS_TH, _SIN_TH = np.cos(_THETA), np.sin(_THETA)
_S24 = np.linspace(0.0, 1.0, 24, dtype=np.float64)


def _smoothstep(x, e0, e1):
    t = np.clip((x - e0) / np.maximum(e1 - e0, 1e-9), 0.0, 1.0); return t * t * (3.0 - 2.0 * t)


def _unpack_sphere(entry):
    c, r = ((entry.get("center"), entry.get("radius")) if isinstance(entry, dict)
            else ((entry[0], entry[1]) if isinstance(entry, (tuple, list)) and len(entry) >= 2 else (None, None)))
    if c is None or r is None: return None
    ca, rf = np.asarray(c, dtype=np.float64).reshape(-1), float(r)
    return (ca, rf) if (len(ca) == 3 and np.all(np.isfinite(ca)) and math.isfinite(rf) and rf > 1e-6) else None


def _is_valid_ap(ap):
    return isinstance(ap, dict) and ap.get("status") in ("boundary", "geometric_margin") and isinstance(ap.get("r_theta"), np.ndarray) and len(ap["r_theta"]) == _N_THETA


def _circ_median_fft(arr, *, harmonics=6, floor_frac=0.0):
    n = len(arr); med = np.median(arr[(np.arange(n)[:, None] + np.arange(-2, 3)[None, :]) % n], axis=1); spec = np.fft.rfft(med)
    if harmonics + 1 < len(spec): spec[harmonics + 1:] = 0.0
    out = np.fft.irfft(spec, n=n)
    return np.maximum(out, float(floor_frac) * max(float(np.median(med)), 1e-6)) if floor_frac > 0.0 else out


def _interp_circular(vec, good):
    if np.all(good): return vec
    gi = np.flatnonzero(good); return np.interp(np.arange(len(vec)), np.concatenate([gi - len(vec), gi, gi + len(vec)]), np.tile(vec[gi], 3))


def _eval_polar(arr, theta):
    pos = (np.mod(theta, 2.0 * math.pi) / (2.0 * math.pi)) * float(len(arr))
    i0, f = np.floor(pos).astype(np.int64) % len(arr), pos - np.floor(pos); return (1.0 - f) * arr[i0] + f * arr[(i0 + 1) % len(arr)]


def _bilinear_grid(grid, u, v, u0, v0, inv_s):
    res = grid.shape[0]; fx, fy = np.clip((u - u0) * inv_s, 0.0, float(res - 1)), np.clip((v - v0) * inv_s, 0.0, float(res - 1))
    x0, y0 = np.minimum(np.floor(fx).astype(np.int32), res - 2), np.minimum(np.floor(fy).astype(np.int32), res - 2); dx, dy = fx - x0, fy - y0
    return (1.0 - dy) * ((1.0 - dx) * grid[y0, x0] + dx * grid[y0, x0 + 1]) + dy * ((1.0 - dx) * grid[y0 + 1, x0] + dx * grid[y0 + 1, x0 + 1])


def _dilate4(mask, pad_val=False):
    p = np.pad(mask, 1, constant_values=pad_val); return mask | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]


def _jacobi4(arr, w_ok, free, iters):
    w_sum, f_in = np.maximum(w_ok[:-2, 1:-1] + w_ok[2:, 1:-1] + w_ok[1:-1, :-2] + w_ok[1:-1, 2:], 1.0), free[1:-1, 1:-1]
    for _ in range(iters):
        av = (w_ok[:-2, 1:-1] * arr[:-2, 1:-1] + w_ok[2:, 1:-1] * arr[2:, 1:-1] + w_ok[1:-1, :-2] * arr[1:-1, :-2] + w_ok[1:-1, 2:] * arr[1:-1, 2:]) / w_sum
        arr[1:-1, 1:-1] = np.where(f_in, av, arr[1:-1, 1:-1])
    return arr


def fit_eyeball_sphere(verts):
    """Algebraic least-squares sphere fit returning ``(center_3, radius, rms_residual)`` or ``None``."""
    p = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if len(p) < 12 or not np.all(np.isfinite(p)): return None
    mu = p.mean(axis=0); q = p - mu[None, :]; scale = float(np.linalg.norm(q, axis=1).max())
    if not math.isfinite(scale) or scale < 1e-6: return None
    qs = q / scale; sol, _r, rank, sv = np.linalg.lstsq(np.hstack([2.0 * qs, np.ones((len(qs), 1))]), np.sum(qs * qs, axis=1), rcond=None)
    if rank < 4 or len(sv) < 4 or sv[0] <= 1e-12 or (sv[-1] / sv[0]) < 1e-3 or not np.all(np.isfinite(sol)): return None
    r2 = float(np.dot(sol[:3], sol[:3]) + float(sol[3]))
    if r2 <= 1e-12: return None
    center, radius = mu + sol[:3] * scale, math.sqrt(r2) * scale; rms = float(np.sqrt(np.mean((np.linalg.norm(p - center[None, :], axis=1) - radius) ** 2)))
    return (center, float(radius), rms) if (math.isfinite(radius) and radius > 1e-6 and math.isfinite(rms) and rms <= 0.12 * radius) else None


def _rasterize_roi_height(va, vb, vc, t, su, sv, half, res=64):
    u0, v0, inv_s = su - half, sv - half, float(res - 1) / max(2.0 * half, 1e-6)
    ta, tb, tc = va[t], vb[t], vc[t]
    ti = np.flatnonzero((ta.max(1) >= u0) & (ta.min(1) <= su + half) & (tb.max(1) >= v0) & (tb.min(1) <= sv + half))
    h = np.full((res, res), -np.inf, dtype=np.float64)
    if not len(ti): return h, u0, v0, inv_s
    a, b, z = (ta[ti] - u0) * inv_s, (tb[ti] - v0) * inv_s, tc[ti]
    pa = np.concatenate([a[:, 0], a[:, 1], a[:, 2], a.mean(1), 0.5 * (a[:, 0] + a[:, 1]), 0.5 * (a[:, 1] + a[:, 2]), 0.5 * (a[:, 2] + a[:, 0])])
    pb = np.concatenate([b[:, 0], b[:, 1], b[:, 2], b.mean(1), 0.5 * (b[:, 0] + b[:, 1]), 0.5 * (b[:, 1] + b[:, 2]), 0.5 * (b[:, 2] + b[:, 0])])
    pz = np.concatenate([z[:, 0], z[:, 1], z[:, 2], z.mean(1), 0.5 * (z[:, 0] + z[:, 1]), 0.5 * (z[:, 1] + z[:, 2]), 0.5 * (z[:, 2] + z[:, 0])])
    ok = (pa >= -0.5) & (pa <= res - 0.5) & (pb >= -0.5) & (pb <= res - 0.5)
    if np.any(ok): np.maximum.at(h, (np.clip(np.round(pb[ok]).astype(np.int32), 0, res - 1), np.clip(np.round(pa[ok]).astype(np.int32), 0, res - 1)), pz[ok])
    xlo, xhi = np.clip(np.floor(a.min(1)).astype(np.int32), 0, res - 1), np.clip(np.ceil(a.max(1)).astype(np.int32), 0, res - 1)
    ylo, yhi = np.clip(np.floor(b.min(1)).astype(np.int32), 0, res - 1), np.clip(np.ceil(b.max(1)).astype(np.int32), 0, res - 1)
    w, hh, det = xhi - xlo + 1, yhi - ylo + 1, (a[:, 1] - a[:, 0]) * (b[:, 2] - b[:, 0]) - (a[:, 2] - a[:, 0]) * (b[:, 1] - b[:, 0])
    big = np.flatnonzero((np.abs(det) > 1e-9) & ((w >= 2) | (hh >= 2)))
    if len(big):
        bw, bh, bx0, by0 = w[big], hh[big], xlo[big], ylo[big]; bcnt = bw * bh; tot = int(bcnt.sum())
        if 0 < tot <= 500000:
            tid = np.repeat(big, bcnt); off = np.arange(tot, dtype=np.int32) - np.repeat(np.cumsum(bcnt) - bcnt, bcnt)
            tw = np.repeat(bw, bcnt); px, py = np.repeat(bx0, bcnt) + (off % tw), np.repeat(by0, bcnt) + (off // tw)
            a0, a1, a2, b0, b1, b2, inv_d = a[tid, 0], a[tid, 1], a[tid, 2], b[tid, 0], b[tid, 1], b[tid, 2], 1.0 / det[tid]
            w1, w2 = ((px - a0) * (b2 - b0) - (py - b0) * (a2 - a0)) * inv_d, ((a1 - a0) * (py - b0) - (b1 - b0) * (px - a0)) * inv_d
            w0 = 1.0 - w1 - w2; ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if np.any(ins): np.maximum.at(h, (py[ins], px[ins]), w0[ins] * z[tid[ins], 0] + w1[ins] * z[tid[ins], 1] + w2[ins] * z[tid[ins], 2])
    return h, u0, v0, inv_s


def _components_4(mask):
    hh, ww = mask.shape; vis, comps = np.zeros_like(mask), []
    for y0, x0 in zip(*map(lambda a: a.tolist(), np.where(mask))):
        if vis[y0, x0]: continue
        stack, vis[y0, x0], pts = [(y0, x0)], True, []
        while stack:
            y, x = stack.pop(); pts.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < hh and 0 <= nx < ww and mask[ny, nx] and not vis[ny, nx]: vis[ny, nx] = True; stack.append((ny, nx))
        comps.append(np.array(pts, dtype=np.int32))
    return comps


def _fill_specks_and_exterior(h):
    res, valid = h.shape[0], np.isfinite(h); off, ext = ~valid, np.zeros_like(valid)
    ext[0, :], ext[-1, :], ext[:, 0], ext[:, -1] = off[0, :], off[-1, :], off[:, 0], off[:, -1]
    for _ in range(res):
        nxt = _dilate4(ext) & off
        if np.array_equal(nxt, ext): break
        ext = nxt
    for comp in (_components_4(off & (~ext)) if np.any(off & (~ext)) else ()):
        if len(comp) < 4:
            for y, x in comp.tolist():
                nv = h[max(0, y - 1):min(res, y + 2), max(0, x - 1):min(res, x + 2)]; nv = nv[np.isfinite(nv)]
                if len(nv): h[y, x] = float(np.mean(nv))
    return h, np.isfinite(h), ext


def _solve_skin_cap(h, valid, ext, u0, v0, inv_s):
    res = h.shape[0]; ring = np.zeros((res, res), dtype=bool); ring[:3, :] = ring[-3:, :] = ring[:, :3] = ring[:, -3:] = True
    bnd = (ring & valid) | (valid & _dilate4(ext)); free = (~bnd) & (~ext)
    uu, vv = np.meshgrid(u0 + np.arange(res) / inv_s, v0 + np.arange(res) / inv_s); dome = np.zeros((res, res), dtype=np.float64)
    if int(np.count_nonzero(bnd)) >= 12:
        sp, half_w, used_sp = fit_eyeball_sphere(np.column_stack([uu[bnd], vv[bnd], h[bnd]])), 0.5 * (res - 1) / inv_s, False
        if sp is not None and sp[0][2] < float(np.median(h[bnd])) - 0.1 * half_w and 0.8 * half_w <= sp[1] <= 12.0 * half_w:
            rad2 = sp[1] * sp[1] - (uu - sp[0][0]) ** 2 - (vv - sp[0][1]) ** 2
            if np.all(rad2[~ext] > 0.0): dome, used_sp = sp[0][2] + np.sqrt(np.maximum(rad2, 0.0)), True
        if not used_sp:
            gx = np.linspace(-1.0, 1.0, res); xx, yy = np.meshgrid(gx, gx); bx, by, bz = xx[bnd], yy[bnd], h[bnd]
            coef, *_ = np.linalg.lstsq(np.column_stack([np.ones_like(bx), bx, by, bx * bx, bx * by, by * by]), bz, rcond=None)
            if np.all(np.isfinite(coef)):
                coef[3], coef[5] = min(float(coef[3]), 0.0), min(float(coef[5]), 0.0)
                dome = coef[0] + coef[1] * xx + coef[2] * yy + coef[3] * xx * xx + coef[4] * xx * yy + coef[5] * yy * yy
    r_b = np.where(bnd, h - dome, 0.0)
    b_lo, e_lo = bnd.reshape(16, 4, 16, 4).any(axis=(1, 3)), ext.reshape(16, 4, 16, 4).all(axis=(1, 3))
    r_lo = np.zeros((16, 16), dtype=np.float64)
    r_lo[b_lo] = ((r_b * bnd).reshape(16, 4, 16, 4).sum(axis=(1, 3)) / np.maximum(bnd.reshape(16, 4, 16, 4).sum(axis=(1, 3)), 1))[b_lo]
    _jacobi4(r_lo, (~e_lo).astype(np.float64), (~b_lo) & (~e_lo), 60)
    ci = np.linspace(0.0, 15.0, res); ci0 = np.clip(np.floor(ci).astype(np.int32), 0, 14); cf = ci - ci0
    ry0 = r_lo[ci0[:, None], ci0[None, :]] * (1.0 - cf[None, :]) + r_lo[ci0[:, None], ci0[None, :] + 1] * cf[None, :]
    ry1 = r_lo[ci0[:, None] + 1, ci0[None, :]] * (1.0 - cf[None, :]) + r_lo[ci0[:, None] + 1, ci0[None, :] + 1] * cf[None, :]
    return dome + _jacobi4(np.where(bnd, r_b, np.where(ext, 0.0, ry0 * (1.0 - cf[:, None]) + ry1 * cf[:, None])), (~ext).astype(np.float64), free, 120)


def _morph_close(mask, passes=2):
    m = mask.copy()
    for op in (np.bitwise_or, np.bitwise_and):
        for _ in range(passes):
            p = np.pad(m, 1, constant_values=False); acc = p[:-2, :-2]
            for s in (p[:-2, 1:-1], p[:-2, 2:], p[1:-1, :-2], p[1:-1, 1:-1], p[1:-1, 2:], p[2:, :-2], p[2:, 1:-1], p[2:, 2:]): acc = op(acc, s)
            m = acc
    return m


def _otsu_clamped(vals, lo, hi):
    if len(vals) < 8 or hi <= lo + 1e-9: return lo
    hist, edges = np.histogram(vals, bins=32, range=(0.0, float(vals.max()) + 1e-9))
    w, c = hist.astype(np.float64), 0.5 * (edges[:-1] + edges[1:]); w0 = np.cumsum(w); w1, m0 = w0[-1] - w0, np.cumsum(w * c); ok = (w0 > 0.0) & (w1 > 0.0)
    return float(np.clip(float(c[int(np.argmax(np.where(ok, ((m0[-1] * w0 - m0) ** 2) / np.maximum(w0 * w1, 1e-12), -1.0)))]), lo, hi)) if np.any(ok) else lo


def _pack_aperture(side, status, is_open, loop_idx, cu, cv, fwd_ref, r_th, z_th, fr, *, upper=None, lower=None,
                   p_in=None, p_out=None, width=None, height=None, depth_max=None, skin_cap=None):
    lat, up, fwd = fr["lat"], fr["up"], fr["fwd"]; u_k, v_k = cu + r_th * _COS_TH, cv + r_th * _SIN_TH
    c3d = u_k[:, None] * lat[None, :] + v_k[:, None] * up[None, :] + z_th[:, None] * fwd[None, :]
    if upper is None or lower is None:
        ui, li = face3d._split_upper_lower_arcs(c3d, lat, up)
        upper, lower = face3d._arc_sample_3d(c3d[ui], _S24), face3d._arc_sample_3d(c3d[li], _S24)
        p_in, p_out = (c3d[ui[0]].copy(), c3d[ui[-1]].copy()) if side == "L" else (c3d[ui[-1]].copy(), c3d[ui[0]].copy())
    w_v, h_v = (float(u_k.max() - u_k.min()) if width is None else float(width)), (float(v_k.max() - v_k.min()) if height is None else float(height))
    return {"side": side, "status": status, "is_open": bool(is_open), "loop_indices": loop_idx,
            "center": cu * lat + cv * up + fwd_ref * fwd, "center_2d": np.array([cu, cv], dtype=np.float64),
            "fwd_ref": float(fwd_ref), "p_in": p_in, "p_out": p_out, "upper_arc": upper, "lower_arc": lower,
            "contour_3d": c3d, "theta": _THETA.copy(), "r_theta": r_th, "fwd_theta": z_th,
            "width": max(w_v, 1e-6), "height": max(h_v, 1e-6), "depth_max": max(float(depth_max or 0.0), 0.15 * w_v, 1e-4), "skin_cap": skin_cap}


def _aperture_from_boundary_loop(v, lp, side, fr):
    lat, up, fwd = fr["lat"], fr["up"], fr["fwd"]; lp_a = np.asarray(lp, dtype=np.int64); pts = v[lp_a]
    ui, li = face3d._split_upper_lower_arcs(pts, lat, up)
    upper, lower = face3d._arc_sample_3d(pts[ui], _S24), face3d._arc_sample_3d(pts[li], _S24)
    p_in, p_out = (pts[ui[0]].copy(), pts[ui[-1]].copy()) if side == "L" else (pts[ui[-1]].copy(), pts[ui[0]].copy())
    center = 0.5 * (upper.mean(axis=0) + lower.mean(axis=0)); cu, cv, cf = float(center @ lat), float(center @ up), float(center @ fwd)
    poly = np.vstack([upper, lower[-2:0:-1]]); pu, pv, pz = poly @ lat - cu, poly @ up - cv, poly @ fwd
    p1u, p1v, z1 = np.roll(pu, -1), np.roll(pv, -1), np.roll(pz, -1)
    dp, dq = -_SIN_TH[:, None] * pu[None, :] + _COS_TH[:, None] * pv[None, :], -_SIN_TH[:, None] * p1u[None, :] + _COS_TH[:, None] * p1v[None, :]
    denom = dp - dq; strad = (((dp <= 0.0) & (dq >= 0.0)) | ((dq <= 0.0) & (dp >= 0.0))) & (np.abs(denom) > 1e-12)
    t_seg = np.where(strad, dp / np.where(strad, denom, 1.0), 0.0)
    r_hit = _COS_TH[:, None] * (pu[None, :] + t_seg * (p1u - pu)[None, :]) + _SIN_TH[:, None] * (pv[None, :] + t_seg * (p1v - pv)[None, :])
    r_raw = np.where(strad & (r_hit > 1e-6), r_hit, -1.0); best_j, rows = np.argmax(r_raw, axis=1), np.arange(_N_THETA)
    r_vec, z_vec = r_raw[rows, best_j], pz[best_j] + t_seg[rows, best_j] * (z1[best_j] - pz[best_j]); good = r_vec > 0.0
    if not np.any(good): return None
    r_th, z_th = _circ_median_fft(_interp_circular(r_vec, good), harmonics=6, floor_frac=0.12), _circ_median_fft(_interp_circular(z_vec, good), harmonics=6)
    w_v, h_v = float((pts @ lat).max() - (pts @ lat).min()), float((pts @ up).max() - (pts @ up).min())
    return _pack_aperture(side, "boundary", True, lp_a, cu, cv, cf, r_th, z_th, fr, upper=upper, lower=lower, p_in=p_in, p_out=p_out, width=w_v, height=h_v, depth_max=0.35 * w_v)


def _detect_closed_socket_eye(va, vb, vc, t, side, fr, seed, eye_sp):
    lat, up, side_sign = fr["lat"], fr["up"], (1.0 if side == "L" else -1.0)
    su, sv, res, half = float(seed @ lat), float(seed @ up), 64, 0.52 * eye_sp
    for attempt in range(2):
        h, u0, v0, inv_s = _rasterize_roi_height(va, vb, vc, t, su, sv, half, res)
        h, valid, ext = _fill_specks_and_exterior(h)
        if int(np.count_nonzero(valid)) < 64: return None
        h_c = _solve_skin_cap(h, valid, ext, u0, v0, inv_s); p = np.where(ext, 0.0, np.where(valid, h_c - h, np.inf))
        gc, gr = u0 + np.arange(res) / inv_s, v0 + np.arange(res) / inv_s; uu, vv = np.meshgrid(gc, gr)
        rdist, ext1 = np.hypot(uu - su, vv - sv), _dilate4(ext, pad_val=True)
        inner_pos = valid & (~ext1) & (rdist <= 0.38 * eye_sp) & (p > 0.0)
        if int(np.count_nonzero(inner_pos)) < 8: return None
        vals = p[inner_pos]; p95 = float(np.percentile(vals, 95))
        tau = max(0.0018 * fr["diag"], _otsu_clamped(vals, 0.22 * p95, 0.50 * p95))
        best = None
        for comp in _components_4(_morph_close((p > tau) & (rdist <= 0.44 * eye_sp) & (~ext1), passes=2)):
            if len(comp) < 12 or np.any(ext1[comp[:, 0], comp[:, 1]]): continue
            cu_c, cv_c = float(gc[comp[:, 1]].mean()), float(gr[comp[:, 0]].mean())
            if (cu_c - fr["mid_lat"]) * side_sign <= 0.0: continue
            d_c = math.hypot(cu_c - su, cv_c - sv)
            if d_c <= 0.22 * eye_sp and (best is None or d_c < best[0]): best = (d_c, cu_c, cv_c, comp)
        if best is None: return None
        d_c, cu, cv, comp = best
        if attempt == 0 and d_c > 0.07 * eye_sp: su, sv = cu, cv; continue
        if float(gc[comp[:, 1]].max() - gc[comp[:, 1]].min()) < 0.08 * eye_sp: return None
        comp_m = np.zeros((res, res), dtype=bool); comp_m[comp[:, 0], comp[:, 1]] = True
        max_r = float(np.max(np.hypot(gc[comp[:, 1]] - cu, gr[comp[:, 0]] - cv))) + 2.0 / inv_s; ts = np.linspace(0.0, max_r, 48)
        rc = np.clip(np.round((cu + _COS_TH[:, None] * ts[None, :] - u0) * inv_s).astype(np.int32), 0, res - 1)
        rr = np.clip(np.round((cv + _SIN_TH[:, None] * ts[None, :] - v0) * inv_s).astype(np.int32), 0, res - 1)
        ins = comp_m[rr, rc]; has_h = ins.any(axis=1)
        if not np.any(has_h): return None
        r_th = _circ_median_fft(_interp_circular(np.where(has_h, ts[47 - np.argmax(ins[:, ::-1], axis=1)] + 0.5 * (max_r / 47.0), 0.0), has_h), harmonics=6, floor_frac=0.12)
        if float((r_th * _COS_TH).max() - (r_th * _COS_TH).min()) < 0.08 * eye_sp: return None
        r_out_s, h_safe = np.maximum(1.12 * r_th, r_th + 2.0 / inv_s), np.where(valid & (~comp_m) & (p <= tau), h, h_c)
        z_th = _circ_median_fft(_bilinear_grid(h_safe, cu + r_out_s * _COS_TH, cv + r_out_s * _SIN_TH, u0, v0, inv_s), harmonics=6)
        fin_in = p[comp_m & valid]
        return _pack_aperture(side, "geometric_margin", False, np.zeros(0, dtype=np.int64), cu, cv, float(np.median(z_th)), r_th, z_th, fr,
                              depth_max=(float(np.percentile(fin_in, 90)) if len(fin_in) else 0.0),
                              skin_cap={"h_c": h_c, "u0": u0, "v0": v0, "inv_s": inv_s, "res": res})
    return None


def _retry_socket_pair(va, vb, vc, tris, fr, seeds, spacing):
    """Retry an ambiguous pair using the width at eye level, excluding shoulders."""
    mid = 0.5 * (seeds["L"] + seeds["R"])
    band = np.abs(vb - mid @ fr["up"]) <= 0.5 * spacing
    if np.count_nonzero(band) < 16:
        return None
    # Reuse the default spacing estimate in the local section. Avoid a
    # second search at essentially the same locations.
    local = 0.34 * float(np.ptp(va[band]))
    if local <= 0.0 or abs(local - spacing) < local / 64:
        return None
    pair = {}
    for side, sign in (("L", 1), ("R", -1)):
        lateral = (seeds[side] - mid) @ fr["lat"]
        seed = seeds[side] + (sign * 0.5 * local - lateral) * fr["lat"]
        info = _detect_closed_socket_eye(va, vb, vc, tris, side, fr, seed, local)
        # A retry has weaker positional evidence. Require an actual deep
        # pocket on both sides, not just the relief of the brow.
        if info is None or info["depth_max"] < 0.5 * info["width"]:
            return None
        pair[side] = info
    left, right = pair["L"], pair["R"]
    if abs((left["center"] - right["center"]) @ fr["up"]) > 0.5 * min(left["height"], right["height"]):
        return None
    if min(left["width"], right["width"]) < 0.5 * max(left["width"], right["width"]):
        return None
    return pair


def detect_eye_apertures(verts, tris, lm_pts, *, head_frame=None, existing_loops=None, eyeball_spheres=None):
    """Detect unified L/R eye apertures (open boundary loops or closed-socket skin-cap recess)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3) if tris is not None and len(tris) else np.zeros((0, 3), dtype=np.int64)
    pts = face3d._lm_dict(lm_pts); fr = head_frame if isinstance(head_frame, dict) else face3d.build_head_frame(v, pts)
    out = {"L": None, "R": None, "head_frame": fr, "status": {"L": "ambiguous", "R": "ambiguous"}}
    if len(v) < 16 or len(t) < 8: return out
    lps = existing_loops if isinstance(existing_loops, dict) else face3d.detect_face_loops(v, t, pts, head_frame=fr)
    eb, seeds = (eyeball_spheres if isinstance(eyeball_spheres, dict) else {}), {}
    for side in ("L", "R"):
        sp, lm_p = _unpack_sphere(eb.get(side)), pts.get("EYE_" + side)
        if sp is not None and (lm_p is None or float(np.linalg.norm(sp[0] - lm_p)) <= 0.35 * fr["head_w"]): seeds[side] = sp[0]
        elif lm_p is not None: seeds[side] = lm_p
    eye_sp = max((float(np.linalg.norm(seeds["L"] - seeds["R"])) if ("L" in seeds and "R" in seeds)
                  else (float(np.linalg.norm(pts["EYE_L"] - pts["EYE_R"])) if ("EYE_L" in pts and "EYE_R" in pts) else 0.34 * fr["head_w"])), 0.12 * fr["head_w"], 1e-4)
    va = vb = vc = None
    for side in ("L", "R"):
        lp = lps.get("EYE_LOOP_" + side)
        if lp is not None and len(lp) >= 6:
            info = _aperture_from_boundary_loop(v, lp, side, fr)
            if info is not None: out[side], out["status"][side] = info, "boundary"; continue
        if side not in seeds: continue
        if va is None: va, vb, vc = v @ fr["lat"], v @ fr["up"], v @ fr["fwd"]
        info = _detect_closed_socket_eye(va, vb, vc, t, side, fr, seeds[side], eye_sp)
        if info is not None: out[side], out["status"][side] = info, "geometric_margin"
    if len(seeds) == 2 and out["L"] is None and out["R"] is None and not eb:
        pair = _retry_socket_pair(va, vb, vc, t, fr, seeds, eye_sp)
        if pair:
            out.update(pair)
            out["status"] = {"L": "geometric_margin", "R": "geometric_margin"}
    return out


def prewarp_eye_apertures(verts, tris, src_ap, tgt_ap, cav_mask, *, lock_weights=None, keep_socket_depth=False):
    """Apply two-stage non-flipping diffeomorphism (smooth eye translation + radial aperture reshape)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3); n = len(v)
    cav = np.asarray(cav_mask, dtype=bool).reshape(n) if (cav_mask is not None and len(cav_mask) == n) else np.zeros(n, dtype=bool)
    lock_w = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(n), 0.0, 1.0) if (lock_weights is not None and len(lock_weights) == n) else np.zeros(n)
    rest_mask, bag_mask, rim_acc, rim_cnt, applied = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool), {}, {}, []
    empty = {"applied_sides": applied, "rest_override_mask": rest_mask, "bag_mask": bag_mask,
             "lp_vi": np.zeros(0, dtype=np.int64), "lp_tgts": np.zeros((0, 3)), "lp_w": np.zeros(0),
             "bag_vi": np.zeros(0, dtype=np.int64), "bag_tgts": np.zeros((0, 3)), "bag_w": np.zeros(0)}
    if n == 0 or not isinstance(src_ap, dict) or not isinstance(tgt_ap, dict): return v.copy(), empty
    fr_s = src_ap.get("head_frame") if isinstance(src_ap.get("head_frame"), dict) else face3d.build_head_frame(v)
    lat, up, fwd = fr_s["lat"], fr_s["up"], fr_s["fwd"]
    eye_sp = float(np.linalg.norm(src_ap["L"]["center"] - src_ap["R"]["center"])) if (_is_valid_ap(src_ap.get("L")) and _is_valid_ap(src_ap.get("R"))) else 0.34 * fr_s["head_w"]
    va0, vb0, vc0 = v @ lat, v @ up, v @ fwd
    pairs = [(s, src_ap.get(s), tgt_ap.get(s)) for s in ("L", "R") if _is_valid_ap(src_ap.get(s)) and _is_valid_ap(tgt_ap.get(s))]
    if not pairs: return v.copy(), empty

    # Stage 1: Partition-normalized smooth C1 translation (bounded shift + strict midline barrier).
    uv_disp, wuv_den, wf_num, wf_den = np.zeros_like(v), np.zeros(n), np.zeros(n), np.zeros(n)
    max_shift = 0.22 * eye_sp
    for side, sa, ta in pairs:
        dc = ta["center"] - sa["center"]
        dc_lat = float(np.clip(float(dc @ lat), -max_shift, max_shift))
        dc_up = float(np.clip(float(dc @ up), -max_shift, max_shift))
        dc_fwd = float(np.clip(float(dc @ fwd), -max_shift, max_shift))
        dc_uv, dc_f = math.hypot(dc_lat, dc_up), abs(dc_fwd)
        if max(dc_uv, dc_f) < 1e-6: continue
        side_sign, r_s_max, d_s = (1.0 if side == "L" else -1.0), float(sa["r_theta"].max()), max(float(sa["depth_max"]), 1e-4)
        r3 = np.hypot(va0 - float(sa["center_2d"][0]), vb0 - float(sa["center_2d"][1]))
        f_cut = max(float(sa["fwd_ref"]) - max(2.4 * d_s, 0.34 * fr_s["head_d"]), fr_s["c_lo"] + 0.32 * fr_s["head_d"])
        f_fade = _smoothstep(vc0, f_cut, f_cut + max(0.18 * fr_s["head_d"], 1.2 * d_s))
        mid_f = _smoothstep((va0 - fr_s["mid_lat"]) * side_sign, 0.04 * eye_sp, 0.16 * eye_sp)
        r_in_uv, r_in_f = max(1.15 * r_s_max, 0.10 * eye_sp), max(1.15 * r_s_max, 0.12 * eye_sp)
        w_uv = (1.0 - _smoothstep(r3, r_in_uv, r_in_uv + max(1.4 * r_s_max, 2.8 * dc_uv))) * f_fade * mid_f * (1.0 - lock_w)
        w_f = (1.0 - _smoothstep(r3, r_in_f, r_in_f + max(1.8 * r_s_max, 4.2 * dc_f))) * f_fade * mid_f * (1.0 - lock_w)
        uv_disp += (w_uv * dc_lat)[:, None] * lat[None, :] + (w_uv * dc_up)[:, None] * up[None, :]
        wuv_den += w_uv; wf_num += w_f * dc_fwd; wf_den += w_f; rest_mask |= (w_uv > 0.05) | (w_f > 0.05)
    v1 = v + uv_disp / np.maximum(wuv_den, 1.0)[:, None] + (wf_num / np.maximum(wf_den, 1.0))[:, None] * fwd[None, :]
    mid_t = 0.5 * float((tgt_ap["L"]["center"] + tgt_ap["R"]["center"]) @ lat) if len(pairs) == 2 else fr_s["mid_lat"]
    # Enforce hard non-crossing midline barrier after Stage 1.
    va1 = v1 @ lat; s_off0 = va0 - fr_s["mid_lat"]; s_off1 = va1 - mid_t
    for side_sign in (1.0, -1.0):
        m_side = (s_off0 * side_sign) > 1e-6
        min_off = 0.40 * (s_off0[m_side] * side_sign)
        cur_off = s_off1[m_side] * side_sign
        viol = cur_off < min_off
        if np.any(viol):
            idx_v = np.flatnonzero(m_side)[viol]
            v1[idx_v] += ((min_off[viol] - cur_off[viol]) * side_sign)[:, None] * lat[None, :]

    # Stage 2: Smooth non-flipping polar diffeomorphism around shifted centers + curved orbital rim + bag depth.
    va, vb, vc = v1 @ lat, v1 @ up, v1 @ fwd; rad_disp = np.zeros_like(v1)
    for side, sa, ta in pairs:
        applied.append(side); side_sign = 1.0 if side == "L" else -1.0
        dc_raw = ta["center"] - sa["center"]
        ct_u = float(sa["center_2d"][0]) + float(np.clip(float(dc_raw @ lat), -max_shift, max_shift))
        ct_v = float(sa["center_2d"][1]) + float(np.clip(float(dc_raw @ up), -max_shift, max_shift))
        dc_u, dc_v, dc_f = ct_u - float(sa["center_2d"][0]), ct_v - float(sa["center_2d"][1]), float(np.clip(float(dc_raw @ fwd), -max_shift, max_shift))
        r_s_arr, r_t_arr = sa["r_theta"], ta["r_theta"]
        r_t_eff = np.maximum(r_t_arr, 0.18 * r_s_arr * (float(ta["width"]) / max(float(sa["width"]), 1e-5)))
        rho_out_arr = np.maximum(_circ_median_fft(np.maximum(2.2, 1.0 + 1.85 * np.maximum(r_t_eff - r_s_arr, 0.0) / np.maximum(r_s_arr, 1e-5)), harmonics=4), 2.2)
        d_s, d_ratio = max(float(sa["depth_max"]), 1e-4), float(np.clip(max(float(ta["depth_max"]), 1e-4) / max(float(sa["depth_max"]), 1e-4), 0.45, 2.2))
        # A boundary describes a rim. Its estimated depth has no measured
        # back wall. A second fit can keep the closed source pocket intact.
        if keep_socket_depth and ta["is_open"] and not sa["is_open"]:
            d_ratio = 1.0
        du, dv = va - ct_u, vb - ct_v; r_cur, theta = np.hypot(du, dv), np.arctan2(dv, du)
        r_s, r_t, rho_out = np.maximum(_eval_polar(r_s_arr, theta), 1e-5), _eval_polar(r_t_eff, theta), _eval_polar(rho_out_arr, theta)
        rho, r_max_e = r_cur / r_s, max(float(r_s_arr.max()), float(r_t_eff.max()))
        f_cut = max(float(ta["center"] @ fwd) - max(2.4 * d_s, 0.34 * fr_s["head_d"]), fr_s["c_lo"] + 0.32 * fr_s["head_d"])
        f_fade = _smoothstep(vc, f_cut, f_cut + max(0.18 * fr_s["head_d"], 1.2 * d_s))
        in_z = ((rho < rho_out) | ((not sa["is_open"]) and (r_cur < 2.8 * r_max_e))) & (f_fade > 1e-4) & ((va - mid_t) * side_sign >= 0.02 * eye_sp)
        if not np.any(in_z): continue
        zi = np.flatnonzero(in_z); rz, thz, rsz, rtz, rhoz, routz = r_cur[zi], theta[zi], r_s[zi], r_t[zi], rho[zi], rho_out[zi]
        s_ext = _smoothstep(rhoz, 1.0, routz)
        # Equal polar angles crowd the corners when a round socket becomes
        # a slit. Match directions in units of each opening's width and
        # height, then fade the angular change to zero outside the rim.
        # Require actual samples across the aperture and a pocket in the
        # support region. The recessed walls can flare outside the rim.
        reshape = (not sa["is_open"] and not ta["is_open"]
                   and np.count_nonzero(rhoz <= 1.15) >= 8
                   and np.count_nonzero(cav[zi] & (rhoz < routz)) >= 4)
        if reshape:
            aspect = (ta["height"] / ta["width"]) / (sa["height"] / sa["width"])
            target_angle = np.arctan2(np.sin(thz) * aspect, np.cos(thz))
            thz = thz + (target_angle - thz) * (1.0 - s_ext)
            rtz = _eval_polar(r_t_eff, thz)
        r_ext = np.maximum((1.0 - s_ext) * (rtz + (rhoz - 1.0) * rsz) + s_ext * (rhoz * rsz), rtz + 0.18 * (rhoz - 1.0) * rsz)
        r_new = np.where(rhoz <= 1.0, rhoz * rtz, np.where(rhoz < routz, r_ext, rz))
        scale_m = f_fade[zi] * _smoothstep((va[zi] - mid_t) * side_sign, 0.04 * eye_sp, 0.14 * eye_sp) * (1.0 - lock_w[zi])
        cap = sa.get("skin_cap")
        if (not sa["is_open"]) and isinstance(cap, dict):
            h_c_v = _bilinear_grid(cap["h_c"], va[zi] - dc_u, vb[zi] - dc_v, cap["u0"], cap["v0"], cap["inv_s"]) + dc_f
            d_below = np.maximum(0.0, h_c_v - vc[zi]); w_dep = 1.0 - _smoothstep(rz, 1.45 * r_max_e, 2.75 * r_max_e); dfwd = -w_dep * d_below * (d_ratio - 1.0)
        else:
            d_below = w_dep = dfwd = np.zeros_like(rz)
        rim_z_w = 0.65 * np.exp(-((rhoz - 1.0) / 0.35) ** 2) * (~cav[zi])
        dfwd = dfwd + rim_z_w * np.clip(_eval_polar(ta["fwd_theta"], thz) - vc[zi], -0.25 * r_max_e, 0.25 * r_max_e)
        if reshape:
            du_step = (r_new * np.cos(thz) - du[zi]) * scale_m
            dv_step = (r_new * np.sin(thz) - dv[zi]) * scale_m
        else:
            dr = (r_new - rz) * scale_m
            du_step, dv_step = dr * np.cos(thz), dr * np.sin(thz)
        # Hard non-crossing midline clamp in Stage 2.
        cur_s = (va[zi] - mid_t) * side_sign
        new_s = (va[zi] + du_step - mid_t) * side_sign
        min_s = 0.40 * np.maximum(cur_s, 0.0)
        du_step = np.where(new_s < min_s, (min_s - cur_s) * side_sign, du_step)
        disp = du_step[:, None] * lat[None, :] + dv_step[:, None] * up[None, :] + (dfwd * scale_m)[:, None] * fwd[None, :]
        rad_disp[zi] += disp; rest_mask[zi[(rhoz <= np.maximum(2.1, routz - 0.05)) | (w_dep > 0.05)]] = True
        deep_bag = cav[zi] & (d_below > 0.35 * d_s); bag_mask[zi[(rhoz < 0.92) & cav[zi]]] = True
        for k_v in zi[(rhoz >= 0.88) & (rhoz <= 1.15) & (~deep_bag)].tolist():
            pt_t = v1[k_v] + disp[int(np.searchsorted(zi, k_v))]
            rim_acc[k_v] = (rim_acc[k_v] + pt_t) if k_v in rim_acc else pt_t.copy(); rim_cnt[k_v] = rim_cnt.get(k_v, 0) + 1
        if sa["is_open"] and len(sa["loop_indices"]):
            for k_v in sa["loop_indices"].tolist():
                if 0 <= k_v < n and k_v not in rim_acc: rim_acc[k_v], rim_cnt[k_v] = (v1[k_v] + rad_disp[k_v]).copy(), 1

    out_v = v1 + rad_disp; lp_vi = np.array(sorted(rim_acc.keys()), dtype=np.int64) if rim_acc else np.zeros(0, dtype=np.int64)
    lp_tgts = np.stack([rim_acc[int(i)] / float(rim_cnt[int(i)]) for i in lp_vi], axis=0) if len(lp_vi) else np.zeros((0, 3))
    bag_vi = np.flatnonzero(bag_mask).astype(np.int64)
    return out_v, {"applied_sides": applied, "rest_override_mask": rest_mask, "bag_mask": bag_mask,
                   "lp_vi": lp_vi, "lp_tgts": lp_tgts, "lp_w": np.full(len(lp_vi), 2.8, dtype=np.float64),
                   "bag_vi": bag_vi, "bag_tgts": out_v[bag_vi].copy() if len(bag_vi) else np.zeros((0, 3)), "bag_w": np.full(len(bag_vi), 0.6, dtype=np.float64)}


def enforce_eyeball_clearance(verts, eye_spheres, head_frame, *, clearance_mm=0.4):
    """Post-solve safeguard: push front-hemisphere vertices penetrating inside ``r_e + clearance`` radially out."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3).copy()
    if not len(v) or not eye_spheres: return v
    fr = head_frame if isinstance(head_frame, dict) else face3d.build_head_frame(v); fwd, clr = fr["fwd"], max(float(clearance_mm), 0.0) * 1e-3
    for raw in (eye_spheres.values() if isinstance(eye_spheres, dict) else eye_spheres):
        sp = _unpack_sphere(raw)
        if sp is None: continue
        c_e, r_e = sp; target_r, rel = r_e + clr, v - c_e[None, :]; dist, f_proj = np.linalg.norm(rel, axis=1), rel @ fwd
        pen = (dist < min(target_r, 1.25 * r_e)) & (f_proj > -0.25 * r_e)
        if not np.any(pen): continue
        pi = np.flatnonzero(pen); d_p, w_hemi = dist[pi], _smoothstep(f_proj[pi], -0.25 * r_e, 0.0)
        v[pi] += ((target_r - d_p) * w_hemi)[:, None] * np.where(d_p[:, None] > 1e-8, rel[pi] / np.maximum(d_p[:, None], 1e-8), fwd[None, :])
    return v


def measure_eye_aperture_error(verts, tris, tgt_ap, lm_pts, *, head_frame=None):
    """Measure truthful post-conform per-eye aperture width/height ratios and rim error (mm), or ``None``."""
    if not isinstance(tgt_ap, dict) or not any(_is_valid_ap(tgt_ap.get(s)) for s in ("L", "R")): return None
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    fr = head_frame if isinstance(head_frame, dict) else (tgt_ap.get("head_frame") if isinstance(tgt_ap.get("head_frame"), dict) else face3d.build_head_frame(v, lm_pts))
    cur_ap, per_eye = detect_eye_apertures(v, tris, lm_pts, head_frame=fr), {}
    for side in ("L", "R"):
        ca, ta = cur_ap.get(side), tgt_ap.get(side)
        if not (_is_valid_ap(ca) and _is_valid_ap(ta)): continue
        ae = np.concatenate([np.linalg.norm(ca["upper_arc"] - ta["upper_arc"], axis=1), np.linalg.norm(ca["lower_arc"] - ta["lower_arc"], axis=1)]) * 1000.0
        per_eye[side] = {"status": ca["status"], "width_mm": round(float(ca["width"]) * 1000.0, 3), "tgt_width_mm": round(float(ta["width"]) * 1000.0, 3),
                         "height_mm": round(float(ca["height"]) * 1000.0, 3), "tgt_height_mm": round(float(ta["height"]) * 1000.0, 3),
                         "width_ratio": round(float(ca["width"]) / max(float(ta["width"]), 1e-6), 4), "height_ratio": round(float(ca["height"]) / max(float(ta["height"]), 1e-6), 4),
                         "rim_mean_mm": round(float(np.mean(ae)), 3), "rim_p95_mm": round(float(np.percentile(ae, 95)), 3),
                         "center_err_mm": round(float(np.linalg.norm(ca["center"] - ta["center"]) * 1000.0), 3)}
    if not per_eye: return None
    vals = list(per_eye.values())
    return {"matched_sides": list(per_eye.keys()), "per_eye": per_eye, "width_ratio": round(float(np.mean([x["width_ratio"] for x in vals])), 4),
            "height_ratio": round(float(np.mean([x["height_ratio"] for x in vals])), 4), "rim_mean_mm": round(float(np.mean([x["rim_mean_mm"] for x in vals])), 3),
            "rim_p95_mm": round(float(max(x["rim_p95_mm"] for x in vals)), 3)}
