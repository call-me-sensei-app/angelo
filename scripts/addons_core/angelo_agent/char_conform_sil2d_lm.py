# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 2D silhouette landmark extraction and vectorized fast ortho/perspective rasterization (zero bpy/SciPy/UI)."""

import math, numpy as np
from . import ref_board_overlay
_TORSO_PREFIXES = ("GROIN", "GLUTE_PEAK", "HIP_OUT", "ILIAC", "WAIST", "UNDERBUST", "BUST_PEAK", "CHEST", "UPPER_CHEST")
_HEAD_FRACS = (0.04, 0.14, 0.26, 0.42, 0.58, 0.74, 0.88)

def _px_funcs(center, half_ext, res):
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    return (w_px, lambda c: float(center[0]) + (float(c) * w_px - float(half_ext)), lambda c: float(center[1]) - (float(c) * w_px - float(half_ext)), lambda r: float(center[2]) + (float(r) * w_px - float(half_ext)))
def _project_view_coords(verts, view_id, center, half_ext, res, fov_deg=0.0):
    rx, ux, dx = ref_board_overlay._VIEW_BASES[str(view_id).lower()]
    rel = np.asarray(verts, dtype=np.float64).reshape(-1, 3) - np.asarray(center, dtype=np.float64)[None, :]
    pr, pu = rel @ np.array(rx, dtype=np.float64), rel @ np.array(ux, dtype=np.float64)
    if float(fov_deg) > 0.0:
        cd = float(half_ext) / max(math.tan(math.radians(0.5 * float(fov_deg))), 1e-4)
        ps = cd / np.maximum(cd - (rel @ np.array(dx, dtype=np.float64)), 0.15 * cd); pr, pu = pr * ps, pu * ps
    sc = float(res - 1) / (2.0 * float(half_ext)); return (pr + float(half_ext)) * sc, (pu + float(half_ext)) * sc

def rasterize_ortho_mask_fast(verts, tris, view_id, center, half_ext, resolution=160, fov_deg=0.0):
    """Vectorized exact orthographic/weak-perspective silhouette rasterizer with fast 1x1-bbox path."""
    res = max(32, min(512, int(resolution)))
    mask, t_arr, v_arr = np.zeros((res, res), dtype=bool), np.asarray(tris, dtype=np.int64).reshape(-1, 3), np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if not len(t_arr) or not len(v_arr): return mask
    px, py = _project_view_coords(v_arr, view_id, center, half_ext, res, fov_deg=fov_deg)
    x0, y0, x1, y1, x2, y2 = px[t_arr[:, 0]], py[t_arr[:, 0]], px[t_arr[:, 1]], py[t_arr[:, 1]], px[t_arr[:, 2]], py[t_arr[:, 2]]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ix0, ix1 = np.maximum(0, np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64)), np.minimum(res - 1, np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int64))
    iy0, iy1 = np.maximum(0, np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64)), np.minimum(res - 1, np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int64))
    vis = (np.abs(area) >= 1e-6) & (ix1 >= ix0) & (iy1 >= iy0)
    if not np.any(vis): return mask
    x0, y0, x1, y1, x2, y2, inv_a = x0[vis], y0[vis], x1[vis], y1[vis], x2[vis], y2[vis], 1.0 / area[vis]
    ix0, iy0, bw, bh = ix0[vis], iy0[vis], (ix1[vis] - ix0[vis] + 1), (iy1[vis] - iy0[vis] + 1)
    def _splat(tid, gx, gy):
        w0, w1 = ((x1[tid] - gx) * (y2[tid] - gy) - (x2[tid] - gx) * (y1[tid] - gy)) * inv_a[tid], ((x2[tid] - gx) * (y0[tid] - gy) - (x0[tid] - gx) * (y2[tid] - gy)) * inv_a[tid]
        if np.any(ins := (w0 >= -1e-4) & (w1 >= -1e-4) & (1.0 - w0 - w1 >= -1e-4)): mask[gy[ins].astype(np.int64), gx[ins].astype(np.int64)] = True
    if np.any(one := (bw == 1) & (bh == 1)): oi = np.flatnonzero(one); _splat(oi, ix0[oi].astype(np.float64), iy0[oi].astype(np.float64))
    if len(rem := np.flatnonzero(~one)):
        counts = bw[rem] * bh[rem]; cs, n, s0 = np.cumsum(counts), len(rem), 0
        while s0 < n:
            s1 = max(int(np.searchsorted(cs, (cs[s0 - 1] if s0 > 0 else 0) + 250000, side="right")), s0 + 1)
            cc = counts[s0:s1]; tid = np.repeat(rem[s0:s1], cc); loc = np.arange(len(tid), dtype=np.int64) - np.repeat(np.cumsum(cc) - cc, cc); bwr = bw[tid]
            _splat(tid, (ix0[tid] + (loc % bwr)).astype(np.float64), (iy0[tid] + (loc // bwr)).astype(np.float64)); s0 = s1
    return mask


def runs_1d(arr_bool):
    e = np.flatnonzero(np.concatenate([[False], arr_bool, [False]])[1:] != np.concatenate([[False], arr_bool, [False]])[:-1])
    return [(int(a), int(b) - 1) for a, b in zip(e[::2], e[1::2])]
def _smooth_runs(run_map):
    if len(run_map) < 3: return dict(run_map)
    return {ry: ((float(nb[0][0]), float(nb[0][1])) if len(nb) == 1 else (float(np.median([x[0] for x in nb])), float(np.median([x[1] for x in nb])))) for ry in run_map for nb in ([run_map[r] for r in (ry - 1, ry, ry + 1) if r in run_map],)}
def extract_side_core(side_mask):
    """Track core continuous body run across every row of a canonical side mask (ignoring detached arms)."""
    ys = np.flatnonzero(np.any(side_mask, axis=1))
    if len(ys) < 4: return {}
    y0, y1 = int(ys[0]), int(ys[-1]); h = max(y1 - y0, 1); seed_ry, best_d, seed_run = y0 + int(0.40 * h), 10 ** 9, None
    for ry in range(y0 + int(0.15 * h), y0 + int(0.55 * h) + 1):
        if len(rs := runs_1d(side_mask[ry])) == 1 and abs(ry - seed_ry) < best_d: best_d, seed_ry, seed_run = abs(ry - seed_ry), ry, rs[0]
    if seed_run is None:
        if not (rs := runs_1d(side_mask[seed_ry])): return {}
        seed_run = max(rs, key=lambda r: r[1] - r[0])
    core = {seed_ry: seed_run}
    for step in (1, -1):
        prev, ry = seed_run, seed_ry + step
        while y0 <= ry <= y1:
            if (rs := runs_1d(side_mask[ry])):
                pa, pb = prev
                core[ry] = prev = rs[0] if len(rs) == 1 else max(rs, key=lambda r: (
                    min(r[1], pb) >= max(r[0], pa), max(0, min(r[1], pb) - max(r[0], pa) + 1) + 0.5 * (r[1] - r[0] + 1), -abs(0.5 * (r[0] + r[1]) - 0.5 * (pa + pb))))
            ry += step
    return core
def extract_side_detached_arm(side_mask, side_core):
    """Track coherent detached arm + hanging hand runs behind/in front of torso (bridging brief hip touches)."""
    if side_mask is None or not side_core or (core_area := sum(float(b - a + 1) for a, b in side_core.values())) < 32.0: return {}
    y0, y1 = min(side_core), max(side_core); h = max(y1 - y0, 1); best_chain, best_area, best_side, by_side = {}, 0.0, 0, {}
    for which in (-1, 1):
        chains = []
        for ry in range(y0 + int(0.20 * h), y0 + int(0.82 * h) + 1):
            if ry not in side_core: continue
            ca, cb = side_core[ry]
            for a, b in (r for r in runs_1d(side_mask[ry]) if (r[1] < ca - 0.5 if which < 0 else r[0] > cb + 0.5)):
                if (hit := next((ch for ch in chains if 0 < ry - ch[0] <= 2 and a <= ch[2] + 2 and ch[1] <= b + 2), None)) is None:
                    chains.append([ry, a, b, float(b - a + 1), {ry: (a, b)}])
                else: hit[0], hit[1], hit[2], hit[3] = ry, a, b, hit[3] + float(b - a + 1); hit[4][ry] = (a, b)
        by_side[which] = chains
        for ch in chains:
            if ch[4] and ch[3] > best_area and (max(ch[4]) - min(ch[4]) + 1) >= max(4, int(0.08 * h)): best_area, best_chain, best_side = ch[3], dict(ch[4]), which
    if best_area < 0.015 * core_area or not best_chain: return {}
    gap_lim = max(12, int(round(0.075 * h)))
    while True:
        r_lo = min(best_chain); a0, b0 = best_chain[r_lo]; c0 = 0.5 * (a0 + b0)
        nxt = [ch[4] for ch in by_side.get(best_side, ()) if ch[4] and max(ch[4]) < r_lo and (r_lo - max(ch[4])) <= gap_lim
               and (max(ch[4]) - min(ch[4]) + 1) >= 2 and abs(0.5 * (ch[4][max(ch[4])][0] + ch[4][max(ch[4])][1]) - c0) <= 0.08 * h]
        if not nxt: break
        cm = max(nxt, key=lambda d: max(d)); r_top = max(cm); a1, b1 = cm[r_top]; best_chain.update(cm)
        for ry in range(r_top + 1, r_lo): t = float(ry - r_top) / float(r_lo - r_top); best_chain[ry] = (a1 + t * (a0 - a1), b1 + t * (b0 - b1))
    return _smooth_runs(best_chain)
def clean_side_core_merges(core, side_arm):
    """Bridge abrupt hand/shoulder merge steps where a detached side arm re-attaches to the core silhouette."""
    if not core or not side_arm: return dict(core)
    out = {ry: (float(ab[0]), float(ab[1])) for ry, ab in core.items()}
    sh_rows = [ry for ry in side_arm if ry in out]
    if not sh_rows: return out
    idx, sgn = (0, -1.0) if float(np.median([0.5 * (side_arm[r][0] + side_arm[r][1]) for r in sh_rows])) < float(np.median([0.5 * (out[r][0] + out[r][1]) for r in sh_rows])) else (1, 1.0)
    r_lo, r_hi, y_min, y_max = min(side_arm), max(side_arm), min(out), max(out); h = max(y_max - y_min, 1)
    def _ramp(ra, rb):
        if ra not in out or rb not in out or rb <= ra + 1: return
        v0, v1 = out[ra][idx], out[rb][idx]
        for r in range(ra + 1, rb):
            if r in out:
                a, b = out[r]; t = v0 + (v1 - v0) * float(r - ra) / float(rb - ra)
                out[r] = (max(a, t), b) if idx == 0 else (a, min(b, t))
    if r_lo in out and (r_lo - 1) in out and sgn * (out[r_lo - 1][idx] - out[r_lo][idx]) >= 3.0:
        r_bot = next((r for r in range(r_lo - 2, max(y_min, r_lo - max(6, int(0.12 * h))) - 1, -1)
                      if r in out and (r + 1) in out and (sgn * (out[r][idx] - out[r + 1][idx]) <= -3.0 or sgn * (out[r][idx] - out[r_lo][idx]) <= 1.5)), None)
        if r_bot is not None: _ramp(r_bot, r_lo)
    if r_hi in out and (r_hi + 1) in out and sgn * (out[r_hi + 1][idx] - out[r_hi][idx]) >= 3.0: _ramp(r_hi, min(y_max, r_hi + max(6, int(0.055 * h))))
    return out
def _ray_arm_radii(arm_cand, pt, n_hat, max_r):
    h, w, out = arm_cand.shape[0], arm_cand.shape[1], []
    for sgn in (1.0, -1.0):
        rh = 0.5
        for step in range(1, max(2, int(math.ceil(max_r * 2.0))) + 1):
            d = 0.5 * float(step); cx, cy = int(round(pt[0] + sgn * d * n_hat[0])), int(round(pt[1] + sgn * d * n_hat[1]))
            if not (0 <= cx < w and 0 <= cy < h and arm_cand[cy, cx]): break
            rh = d
        out.append(float(np.clip(rh, 0.5, max_r)))
    return out[0], out[1]

def _detect_armpit_2d(fb_mask, legs_2d, mid_x, groin_ry, neck_ry, side):
    pit, streak, mask = None, 0, fb_mask & (~legs_2d)
    for ry in range(int(groin_ry), min(int(neck_ry), fb_mask.shape[0] - 1)):
        rs = runs_1d(mask[ry]); cen = [r for r in rs if r[0] <= mid_x <= r[1]]
        if not cen: continue
        t_r, t_l = cen[0]; arm_rs = [r for r in rs if (r[0] > t_l if side > 0 else r[1] < t_r)]
        if arm_rs:
            ar = min(arm_rs, key=lambda r: r[0] - t_l) if side > 0 else max(arm_rs, key=lambda r: r[1])
            te, ai = (float(t_l), float(ar[0])) if side > 0 else (float(t_r), float(ar[1])); pit, streak = (0.5 * (te + ai), float(ry), te), 0
        elif pit is not None:
            streak += 1
            if streak >= 3: break
    return pit

def _trace_arm_2d(arm_cand, mid_x, h_px, side, pit=None):
    res, (ys_a, xs_a) = arm_cand.shape[0], np.nonzero(arm_cand)
    if len(xs_a) < 8: return None
    col_out = int(xs_a.max()) if side > 0 else int(xs_a.min())
    if abs(float(col_out) - mid_x) < 0.14 * h_px: return None
    tip_ys = ys_a[np.abs(xs_a - col_out) <= 2]; ry_p = float(np.median(tip_ys)) if len(tip_ys) else float(np.median(ys_a))
    stop = int(round(pit[0])) if (pit is not None and (col_out - pit[0]) * side >= 4.0) else int(round(mid_x))
    jump, trace, prev_r, col = max(3, int(round(0.075 * h_px))), [], None, col_out
    while (col - stop) * side > 0:
        if (rs := runs_1d(arm_cand[:, col])):
            pk = min(rs, key=lambda r: 0.0 if r[0] <= ry_p <= r[1] else min(abs(r[0] - ry_p), abs(r[1] - ry_p)))
            if prev_r is not None and abs(float(col) - mid_x) <= 0.19 * h_px and (pk[0] < prev_r[0] - jump) and len(trace) >= 4: break
            prev_r, ry_p = pk, 0.5 * (pk[0] + pk[1]); trace.append((float(col), ry_p, float(pk[0]), float(pk[1])))
        elif len(trace) >= 4: break
        col -= side
    if len(trace) < 4: return None
    arr = np.asarray(trace, dtype=np.float64); thick = arr[:, 3] - arr[:, 2] + 1.0
    m0, m1 = max(1, int(0.20 * len(arr))), max(2, int(0.65 * len(arr))); arm_t = max(float(np.median(thick[m0:m1])), 2.0)
    drop_t, wide_t, cut, best_bot, best_i = max(0.35 * arm_t, 0.016 * h_px), max(1.90 * arm_t, arm_t + 0.035 * h_px), len(arr), None, m0
    if pit is None:
        for i in range(m0, len(arr)):
            if abs(arr[i, 0] - mid_x) > 0.18 * h_px: continue
            if best_bot is None or arr[i, 2] >= best_bot: best_bot, best_i = arr[i, 2], i
            elif arr[i, 2] < best_bot - drop_t: cut = max(best_i + 1, m0 + 1); break
            if thick[i] > wide_t: cut = i; break
    clean = arr[:max(cut, 2)]; armpit_x = float(pit[0]) if pit is not None else float(clean[-1, 0]); up = clean[np.abs(clean[:, 0] - armpit_x) <= 0.16 * h_px]
    slope, icpt = np.polyfit(up[:, 0], up[:, 1], 1) if (len(up) >= 2 and np.ptp(up[:, 0]) > 1e-6) else (0.0, float(clean[-1, 1]))
    arm_r = float(np.clip(0.5 * arm_t / math.hypot(1.0, slope), 0.015 * h_px, 0.055 * h_px))
    sh_x = mid_x + side * max(abs(armpit_x - mid_x) - 0.35 * arm_r, 0.045 * h_px)
    z_ext, sh_rs = float(slope * sh_x + icpt), runs_1d(arm_cand[:, int(np.clip(round(sh_x), 0, res - 1))])
    z_top = max(float(clean[-1, 3]), float(min(sh_rs, key=lambda r: 0.0 if r[0] <= z_ext <= r[1] else min(abs(r[0] - z_ext), abs(r[1] - z_ext)))[1])) if sh_rs else float(clean[-1, 3])
    sh_pt, tip = np.array([sh_x, float(np.clip(max(z_ext, z_top - 1.15 * arm_r), z_ext - 0.5 * arm_r, z_ext + 1.0 * arm_r))]), np.array([float(col_out), float(np.median(tip_ys)) if len(tip_ys) else clean[0, 1]])
    if np.any(out_m := ((xs_a - sh_x) * side > 0.0)):
        pts_o = np.column_stack([xs_a[out_m].astype(np.float64), ys_a[out_m].astype(np.float64)])
        for _ in range(2):
            if (dn := float(np.linalg.norm(d := tip - sh_pt))) > 1e-6 and len(end := pts_o[(al_o := (pts_o - sh_pt[None, :]) @ (d / dn)) >= float(al_o.max()) - max(1.5, 0.01 * h_px)]): tip = np.median(end, axis=0)
    path, chord = np.vstack([sh_pt[None, :], clean[::-1, :2], tip[None, :]]), tip - sh_pt; tot = max(float(np.linalg.norm(chord)), 1e-6)
    al = np.maximum.accumulate(np.clip((path - sh_pt[None, :]) @ chord / (tot * tot), 0.0, 1.0)); keep = np.concatenate([[True], np.diff(al) > 1e-6]); path, al = path[keep], al[keep]
    at, f_wrist, n_cl = (lambda f: np.array([float(np.interp(f, al, path[:, 0])), float(np.interp(f, al, path[:, 1]))])), 0.78, len(clean)
    if n_cl >= 10:
        cth = clean[:, 3] - clean[:, 2] + 1.0; sm_t = np.array([float(np.median(cth[max(0, i - 1):min(n_cl, i + 2)])) for i in range(n_cl)]); dx_c = np.gradient(clean[:, 0])
        perp = sm_t / np.hypot(1.0, np.clip(np.gradient(clean[:, 1]) / np.where(np.abs(dx_c) > 1e-4, dx_c, 1.0), -2.5, 2.5))
        p0, p1 = max(1, int(round(0.06 * n_cl))), min(n_cl - 2, max(2, int(round(0.24 * n_cl)))); i_palm = (p0 + int(np.argmax(perp[p0:p1]))) if p1 > p0 else max(1, int(round(0.12 * n_cl)))
        w0, w1 = min(n_cl - 2, i_palm + 1), min(n_cl - 1, max(i_palm + 3, int(round(0.32 * n_cl))))
        if w1 > w0 and 0.72 <= (fw_c := float(((clean[w0 + (int(cands[0]) if len(cands := np.flatnonzero(perp[w0:w1] <= 1.12 * float(np.min(perp[w0:w1])))) else int(np.argmin(perp[w0:w1]))), :2] - sh_pt) @ chord) / (tot * tot))) <= 0.86: f_wrist = fw_c
    f_elbow, max_r, stations = (0.42 if abs(f_wrist - 0.76) < 1e-4 else float(np.clip(0.55 * f_wrist, 0.36, 0.48))), max(2.0, 0.065 * h_px), {}
    for st_n, f_st in (("ELBOW", f_elbow), ("FOREARM", 0.60), ("WRIST", f_wrist), ("UPPER_ARM", 0.22)):
        pt, tv = at(f_st), at(min(1.0, f_st + 0.04)) - at(max(0.0, f_st - 0.04)); tu = tv / tn if (tn := float(np.linalg.norm(tv))) > 1e-6 else chord / tot
        nh = np.array([-tu[1], tu[0]], dtype=np.float64); nh = -nh if nh[1] < 0.0 else nh; ru, rd = _ray_arm_radii(arm_cand, pt, nh, max_r)
        if st_n == "UPPER_ARM" and "ELBOW" in stations: cap = max(1.65 * 0.5 * (stations["ELBOW"][2] + stations["ELBOW"][3]), arm_r * 1.25); ru, rd = min(ru, cap), min(rd, cap)
        stations[st_n] = (pt, nh, ru, rd)
    out = {"shoulder": sh_pt, "elbow": at(f_elbow), "wrist": at(f_wrist), "tip": tip, "armpit_ry": float(pit[1]) if pit is not None else float(clean[-1, 2]), "arm_r": arm_r, "stations": stations}
    if pit is not None: out["pit_pt"], out["torso_edge"] = (float(pit[0]), float(pit[1])), float(pit[2])
    return out


def _detect_neck_groin(fb_mask, mid_x, ry_bot, ry_top, h_px, region):
    row_at, neck_ry = (lambda f: int(np.clip(round(ry_bot + f * h_px), ry_bot, ry_top))), ry_top
    if region == "FULL_BODY":
        best_w, neck_ry = 1e9, row_at(0.84)
        for ry in range(row_at(0.76), row_at(0.92) + 1):
            if (cen := [r for r in runs_1d(fb_mask[ry]) if r[0] <= mid_x <= r[1]]) and (cen[0][1] - cen[0][0] + 1) < best_w: best_w, neck_ry = cen[0][1] - cen[0][0] + 1, ry
    groin_ry, streak, seen_sp = row_at(0.47), 0, False
    for ry in range(row_at(0.18), row_at(0.60) + 1):
        rs = runs_1d(fb_mask[ry]); strad = any(r[0] <= mid_x <= r[1] for r in rs)
        lr, rr = [r for r in rs if r[0] > mid_x - 1 and r[0] - mid_x < 0.14 * h_px], [r for r in rs if r[1] < mid_x + 1 and mid_x - r[1] < 0.14 * h_px]
        if (not strad) and lr and rr: streak += 1; seen_sp = seen_sp or (streak >= 2)
        elif seen_sp and strad: groin_ry = ry; break
        else: streak = 0
    return neck_ry, groin_ry

def head_cranial_row_span(mask):
    ys = np.flatnonzero(np.any(mask, axis=1))
    if len(ys) < 4: return (int(ys[0]), int(ys[-1]), int(ys[0]), False) if len(ys) else (0, 0, 0, False)
    y0, y1 = int(ys[0]), int(ys[-1]); h, up0 = max(float(y1 - y0), 1.0), int(round(0.42 * max(float(y1 - y0), 1.0)))
    widths = np.array([int(xs[-1] - xs[0] + 1) if len(xs) else 0 for ry in range(y0, y1 + 1) for xs in (np.flatnonzero(mask[ry]),)], dtype=np.float64)
    y_head_rel, y_bust_rel = up0 + int(np.argmax(widths[up0:max(up0 + 1, int(round(0.92 * h)))])), int(np.argmax(widths[:max(2, int(round(0.35 * h)))]))
    neck_band = widths[y_bust_rel:max(y_bust_rel + 1, y_head_rel - max(2, int(round(0.08 * h))))]
    if not len(neck_band) or np.max(neck_band) <= 0: return y0, y1, y0, False
    y_neck_rel = y_bust_rel + int(np.argmin(np.where(neck_band > 0, neck_band, 1e9)))
    has_bust = (y_neck_rel >= y_bust_rel + 3) and (float(widths[y_bust_rel]) > 1.30 * max(float(widths[y_neck_rel]), 1.0))
    return (y0 + y_neck_rel if has_bust else y0), y1, y0, has_bust


def detect_head_chin_row(fb_mask, side_mask, y_neck, y_crown):
    """Detect chin row from first throat-to-chin overhang above narrow neck (fallback: front jaw widening)."""
    yn, yc = int(y_neck), int(y_crown); hh = max(yc - yn, 1); y_cap = yn + int(round(0.38 * hh))
    if side_mask is not None and np.any(side_mask) and hh >= 10:
        y_lo = max(0, yn - max(3, int(round(0.16 * hh)))); nh = yc - y_lo; xa, sw = np.full(nh + 1, np.nan), np.zeros(nh + 1)
        for r in range(nh + 1):
            if len(xs := np.flatnonzero(side_mask[y_lo + r])) >= 2: xa[r], sw[r] = float(xs[-1]), float(xs[-1] - xs[0] + 1)
        valid = np.isfinite(xa); w_max = float(np.max(sw)) if np.any(valid) else 0.0
        bw = sw[:min(nh + 1, max(3, (yn - y_lo) + max(2, int(round(0.10 * hh)))))]
        if w_max > 4.0 and np.any(bw > 0) and float(np.min(bw[bw > 0])) < 0.78 * w_max and np.count_nonzero(valid) >= 8:
            idx = np.arange(nh + 1); xa = np.interp(idx, idx[valid], xa[valid])
            sm = np.array([float(np.median(xa[max(0, i - 1):min(nh + 1, i + 2)])) for i in range(nh + 1)])
            d, r_n, hi_r = max(1, int(round(0.025 * hh))), int(np.argmin(np.where(bw > 0, bw, 1e9))), min(nh - 1, (yn - y_lo) + int(round(0.36 * hh)))
            hi_r = min(hi_r, nh - d)
            if hi_r > max(d, r_n) and (cands := [(sm[r + d] - sm[r - d], r) for r in range(max(d, r_n), hi_r + 1) if sw[r - d] < 0.84 * w_max]):
                if (max_dx := max(c[0] for c in cands)) > 0.045 * float(hh):
                    dx_sel, r_ch = next(c for c in cands if c[0] >= 0.55 * max_dx and c[0] > 0.045 * float(hh))
                    while r_ch < hi_r and (sm[r_ch + 1] - sm[r_ch]) > 0.30 * (dx_sel / float(2 * d)): r_ch += 1
                    return int(np.clip(y_lo + r_ch, max(0, yn - max(2, int(round(0.06 * hh)))), y_cap))
    if fb_mask is not None and np.any(fb_mask) and hh >= 6:
        ws = np.array([float(xs[-1] - xs[0] + 1) if len(xs) else 0.0 for ry in range(yn, yc + 1) for xs in (np.flatnonzero(fb_mask[ry]),)])
        bw, w_max = ws[:max(2, int(round(0.12 * hh)))], float(np.max(ws)); w_neck = float(np.min(bw[bw > 0])) if np.any(bw > 0) else 0.0
        if 1.0 < w_neck < 0.74 * w_max:
            streak = 0
            for r in range(1, min(len(ws), int(round(0.42 * hh)) + 1)):
                if (streak := (streak + 1) if ws[r] > 1.15 * w_neck else 0) >= 2: return int(np.clip(yn + r - 1, yn, y_cap))
    return yn

def _add_side_face_anchors(side_mask, y_chin, y_crown, px_y, px_z, x_mid_w, anc):
    if side_mask is None or not np.any(side_mask) or (hc := int(y_crown) - int(y_chin)) < 12: return
    xa = np.array([float(xs[-1]) if len(xs := np.flatnonzero(side_mask[int(y_chin) + r])) >= 2 else np.nan for r in range(hc + 1)])
    if int(np.count_nonzero(v := np.isfinite(xa))) < 8: return
    idx = np.arange(hc + 1); xa = np.interp(idx, idx[v], xa[v]); sm = np.array([float(np.median(xa[max(0, i - 1):min(hc + 1, i + 2)])) for i in range(hc + 1)])
    r_b, r0, r1 = min(hc - 1, int(round(0.65 * hc))), max(2, int(round(0.18 * hc))), min(hc - 2, int(round(0.55 * hc)))
    if r1 <= r0: return
    base = sm[0] + (sm[r_b] - sm[0]) * (idx / float(max(r_b, 1))); r_n = r0 + int(np.argmax(sm[r0:r1 + 1] - base[r0:r1 + 1]))
    if float(sm[r_n] - base[r_n]) < 0.025 * float(hc): return
    anc["HEAD_NOSE_F"], anc["HEAD_MOUTH_F"] = np.array([x_mid_w, px_y(sm[r_n]), px_z(int(y_chin) + r_n)]), np.array([x_mid_w, px_y(sm[max(1, int(round(0.48 * r_n)))]), px_z(int(y_chin) + max(1, int(round(0.48 * r_n))))])
    na0, na1 = min(hc - 1, r_n + max(1, int(round(0.06 * hc)))), min(hc - 1, r_n + max(2, int(round(0.28 * hc))))
    if na1 > na0: r_nas = na0 + int(np.argmin(sm[na0:na1 + 1])); anc["HEAD_NASION_F"] = np.array([x_mid_w, px_y(sm[r_nas]), px_z(int(y_chin) + r_nas)])

def _sample_head_front_ear_aware(fb_mask, y_chin, y_crown, mid_x, fracs=_HEAD_FRACS, *, return_env=False, jaw_cov=None):
    yc0, yc1 = int(y_chin), int(y_crown); hc = max(yc1 - yc0, 1); hw_l, hw_r, valid = np.zeros(hc + 1), np.zeros(hc + 1), np.zeros(hc + 1, dtype=bool)
    for r in range(hc + 1):
        rs = [rn for rn in runs_1d(fb_mask[yc0 + r]) if rn[0] <= mid_x <= rn[1]]
        xs = np.array([rs[0][0], rs[0][1]]) if rs else np.flatnonzero(fb_mask[yc0 + r])
        if len(xs) >= 2: hw_r[r], hw_l[r], valid[r] = max(0.5, mid_x - float(xs[0])), max(0.5, float(xs[-1]) - mid_x), True
    for arr in (hw_r, hw_l):
        if np.count_nonzero(valid) >= 3: arr[:] = [float(np.median(arr[s][valid[s]])) if np.any(valid[s]) else arr[r] for r in range(hc + 1) for s in (slice(max(0, r - 1), min(hc + 1, r + 2)),)]
    hw, t = 0.5 * (hw_l + hw_r), np.linspace(0.0, 1.0, hc + 1); hw_face, has_jc = hw.copy(), False
    if jaw_cov is not None and getattr(jaw_cov, "shape", None) == fb_mask.shape:
        for r in range(min(hc + 1, int(round(0.42 * hc)) + 1)):
            if 0.4 <= (jh := 0.5 * float(np.sum(jaw_cov[yc0 + r]))) < 0.96 * hw[r]: hw_face[r], has_jc = jh, True
    fit_m, hw_env = valid & (((t >= 0.04) & (t <= 0.16)) | ((t >= 0.62) & (t <= 0.94))), hw_face.copy()
    if int(np.count_nonzero(fit_m)) >= 6 and (poly := np.polyfit(t[fit_m], hw_face[fit_m], 2))[0] < 0.0: hw_env = np.maximum(np.polyval(poly, t), 0.5)
    up_cr, lo_cr = valid & (t >= 0.56) & (t <= 0.84), valid & (t >= 0.18) & (t <= 0.28)
    if np.any(up_cr):
        w_tmp = float(np.max(hw[up_cr])); w_jaw = min(float(np.median(hw_face[lo_cr])), w_tmp) if np.any(lo_cr) else w_tmp
        hw_env = np.where((t >= 0.20) & (t <= 0.58), np.minimum(hw_env, w_jaw + (w_tmp - w_jaw) * (1.0 - (1.0 - np.clip((t - 0.20) / 0.38, 0.0, 1.0)) ** 1.75)), hw_env)
    if has_jc: hw_env = np.where(t < 0.26, np.minimum(hw_env, hw_face), hw_env)
    hw_max, ear_b = max(float(np.max(hw_env[valid])) if np.any(valid) else 1.0, 1.0), valid & (t >= 0.20) & (t <= 0.60)
    spike = ear_b & (hw > hw_env + 0.04 * hw_max); ri = int(np.argmax(np.where(spike, hw - hw_env, -1e9)))
    ear_pk = (yc0 + ri, mid_x - float(hw_r[ri]), mid_x + float(hw_l[ri])) if np.any(spike) else None
    cr = np.where((ear_b & (hw_r > hw_env + 0.03 * hw_max)) | (has_jc & (t < 0.26)), np.minimum(hw_r, hw_env), hw_r)
    cl = np.where((ear_b & (hw_l > hw_env + 0.03 * hw_max)) | (has_jc & (t < 0.26)), np.minimum(hw_l, hw_env), hw_l)
    samps = [(yc0 + r, (mid_x - float(cr[r]), mid_x + float(cl[r])) if valid[r] else None) for f in fracs for r in (int(np.clip(round(f * hc), 0, hc)),)]
    return (samps, ear_pk, (yc0, cr, cl, spike)) if return_env else (samps, ear_pk)


def extract_body_2d_features(fb_mask, side_mask, center, half_ext, res, region="FULL_BODY", *, jaw_cov=None):
    """Extract canonical 2D->3D body joints, dense 9-station torso/leg + 4-station arm anchors, and spans."""
    w_px, px_x, px_y, px_z = _px_funcs(center, half_ext, res)
    raw_core = extract_side_core(side_mask) if side_mask is not None and np.any(side_mask) else {}
    side_arm = extract_side_detached_arm(side_mask, raw_core) if raw_core else {}
    side_core = _smooth_runs(clean_side_core_merges(raw_core, side_arm))
    feats = {"joints": {}, "anchors": {}, "trunk_hw": {}, "spans": {}, "side_arm": side_arm, "has_side_arm": bool(side_arm)}
    def _side_fb(ry):
        if not side_core: return None
        k = ry if ry in side_core else min(side_core, key=lambda r: abs(r - ry))
        return (px_y(side_core[k][1]), px_y(side_core[k][0])) if abs(k - ry) <= max(3, int(0.03 * res)) else None
    y_mid_g = float(np.median([0.5 * (px_y(a) + px_y(b)) for a, b in side_core.values()])) if side_core else float(center[1])
    if fb_mask is None or not np.any(fb_mask):
        if side_core:
            ys = sorted(side_core); y0, y1, h = ys[0], ys[-1], max(float(ys[-1] - ys[0]), 1.0)
            feats["spans"] = {"z_bot": px_z(y0), "z_top": px_z(y1), "x_mid": float(center[0]), "y_mid": y_mid_g}
            for tag, f in (("FOOT", 0.02), ("ANKLE", 0.08), ("CALF", 0.22), ("KNEE", 0.32), ("THIGH", 0.42), ("GLUTE_PEAK", 0.49),
                           ("HIP_OUT", 0.54), ("WAIST", 0.65), ("UNDERBUST", 0.71), ("BUST_PEAK", 0.76), ("NECK", 0.85), ("HEAD", 0.93)):
                ry = int(np.clip(round(y0 + f * h), y0, y1))
                if (fb := _side_fb(ry)) is not None: feats["anchors"][tag + "_F"], feats["anchors"][tag + "_B"] = np.array([float(center[0]), fb[0], px_z(ry)]), np.array([float(center[0]), fb[1], px_z(ry)])
        return feats
    ys_a, xs_a = np.nonzero(fb_mask); ry_bot, ry_top = int(ys_a.min()), int(ys_a.max())
    h_px, mid_x = max(float(ry_top - ry_bot), 1.0), float(np.median(xs_a)); x_mid_w, row_at = px_x(mid_x), (lambda f: int(np.clip(round(ry_bot + f * h_px), ry_bot, ry_top)))
    neck_ry, groin_ry = _detect_neck_groin(fb_mask, mid_x, ry_bot, ry_top, h_px, region)
    legs_2d, leg_runs = np.zeros_like(fb_mask, dtype=bool), {1: {}, -1: {}}
    for side in (1, -1):
        prev_c = None
        for ry in range(groin_ry - 1, ry_bot - 1, -1):
            if not (rs := [r for r in runs_1d(fb_mask[ry]) if (0.5 * (r[0] + r[1]) - mid_x) * side > 0.0]): continue
            pk = min(rs, key=lambda r: abs((r[0] if side > 0 else r[1]) - mid_x) if prev_c is None else abs(0.5 * (r[0] + r[1]) - prev_c))
            if prev_c is not None and abs(0.5 * (pk[0] + pk[1]) - prev_c) > 0.12 * h_px: continue
            prev_c, leg_runs[side][ry] = 0.5 * (pk[0] + pk[1]), pk; legs_2d[ry, max(0, pk[0] - 1):min(res, pk[1] + 2)] = True
        leg_runs[side] = _smooth_runs(leg_runs[side])
    ym_at = lambda ry: (0.5 * (_side_fb(ry)[0] + _side_fb(ry)[1]) if _side_fb(ry) is not None else y_mid_g)
    arms, armpit_rys = {}, []
    for side, tag in ((1, "L"), (-1, "R")):
        cand = fb_mask & (~legs_2d); cand[:row_at(0.20), :] = False
        if region == "FULL_BODY": cand[min(res, neck_ry + 1):, :] = False
        if side > 0: cand[:, :min(res, int(round(mid_x)) + 2)] = False
        else: cand[:, max(0, int(round(mid_x)) - 1):] = False
        pit = _detect_armpit_2d(fb_mask, legs_2d, mid_x, groin_ry, neck_ry, side)
        if (tr := _trace_arm_2d(cand, mid_x, h_px, side, pit=pit)) is not None:
            arms[tag] = tr; armpit_rys.append(tr["armpit_ry"])
    arm_y_fn = hand_y_fn = ym_at
    if side_arm and arms:
        sh_ry = int(round(float(np.mean([arms[t]["shoulder"][1] for t in arms]))))
        sa_rs = np.array(sorted(side_arm), dtype=np.float64)
        sa_ys = np.array([px_y(0.5 * (side_arm[int(r)][0] + side_arm[int(r)][1])) for r in sa_rs], dtype=np.float64)
        if sh_ry > int(sa_rs[-1]) + 1: sa_rs, sa_ys = np.append(sa_rs, float(sh_ry)), np.append(sa_ys, ym_at(sh_ry))
        arm_y_fn = hand_y_fn = lambda ry, _sr=sa_rs, _sy=sa_ys: float(np.interp(float(ry), _sr, _sy))
    for tag, tr in arms.items():
        for jn, ky in (("SHOULDER_", "shoulder"), ("ELBOW_", "elbow"), ("WRIST_", "wrist"), ("HAND_TIP_", "tip")):
            ry_j = int(round(tr[ky][1]))
            feats["joints"][jn + tag] = np.array([px_x(tr[ky][0]), ym_at(ry_j) if ky == "shoulder" else arm_y_fn(ry_j), px_z(tr[ky][1])])
    armpit_ry = int(round(float(np.median(armpit_rys)))) if armpit_rys else row_at(0.76)
    torso_span = ((arms["R"]["torso_edge"], arms["L"]["torso_edge"]) if ("L" in arms and "R" in arms and "torso_edge" in arms["L"] and "torso_edge" in arms["R"])
                  else ((float(arms["R"]["shoulder"][0]), float(arms["L"]["shoulder"][0])) if ("L" in arms and "R" in arms) else None))
    trunk_raw = {}
    for ry in range(groin_ry, min(neck_ry, ry_top) + 1):
        rs = runs_1d(fb_mask[ry]); cen = [r for r in rs if r[0] <= mid_x <= r[1]]
        if not cen: continue
        r = cen[0]
        if len(rs) < 3 and ry >= armpit_ry - 1 and torso_span is not None: r = (max(r[0], int(round(torso_span[0]))), min(r[1], int(round(torso_span[1]))))
        trunk_raw[ry] = r
    trunk = _smooth_runs(trunk_raw); feats["trunk_hw"] = {ry: 0.5 * float(b - a) * w_px for ry, (a, b) in trunk.items()}
    def _add_lr_fb(prefix, ry, run):
        z, ym, fb = px_z(ry), ym_at(ry), _side_fb(ry)
        if run is not None: feats["anchors"][prefix + "_R"], feats["anchors"][prefix + "_L"] = np.array([px_x(run[0]), ym, z]), np.array([px_x(run[1]), ym, z])
        if fb is not None: feats["anchors"][prefix + "_F"], feats["anchors"][prefix + "_B"] = np.array([x_mid_w, fb[0], z]), np.array([x_mid_w, fb[1], z])
    throat_ry = neck_ry
    if region == "FULL_BODY" and side_core and ry_top > neck_ry + 4:
        th_c = [r for r in side_core if max(armpit_ry + 2, neck_ry - max(4, int(round(0.045 * h_px)))) <= r <= min(ry_top - 4, neck_ry + max(2, int(round(0.02 * h_px))))]
        if th_c:
            md_th = min(side_core[r][1] - side_core[r][0] for r in th_c)
            throat_ry = int(round(float(np.median([r for r in th_c if (side_core[r][1] - side_core[r][0]) <= md_th + 1.0]))))
    chin_ry = detect_head_chin_row(fb_mask, side_mask, throat_ry, ry_top) if (region == "FULL_BODY" and ry_top > throat_ry + 4) else neck_ry
    for k, ry in (("HEAD_TOP", ry_top), ("NECK", throat_ry), ("GROIN", groin_ry)): feats["joints"][k] = np.array([x_mid_w, ym_at(ry), px_z(ry)])
    feats["anchors"]["HEAD_TOP"], feats["anchors"]["GROIN"] = feats["joints"]["HEAD_TOP"], feats["joints"]["GROIN"]
    n_ry = min(neck_ry, throat_ry)
    n_cen = [r for r in runs_1d(fb_mask[n_ry]) if r[0] <= mid_x <= r[1]] or [r for r in runs_1d(fb_mask[neck_ry]) if r[0] <= mid_x <= r[1]]
    if n_cen:
        feats["anchors"]["NECK_R"], feats["anchors"]["NECK_L"] = np.array([px_x(n_cen[0][0]), ym_at(throat_ry), px_z(throat_ry)]), np.array([px_x(n_cen[0][1]), ym_at(throat_ry), px_z(throat_ry)])
        if region == "FULL_BODY" and throat_ry > armpit_ry + 4:
            nw0, nb_ry = float(n_cen[0][1] - n_cen[0][0] + 1), throat_ry
            for ry in range(throat_ry - 1, armpit_ry + 1, -1):
                if (rc := [r for r in runs_1d(fb_mask[ry]) if r[0] <= mid_x <= r[1]]) and float(rc[0][1] - rc[0][0] + 1) <= 1.38 * nw0: nb_ry = ry
                else: break
            if throat_ry - nb_ry >= 2: _add_lr_fb("NECK_BASE", nb_ry, next((r for r in runs_1d(fb_mask[nb_ry]) if r[0] <= mid_x <= r[1]), None))
    if (n_fb := _side_fb(throat_ry)) is not None: feats["anchors"]["NECK_F"], feats["anchors"]["NECK_B"] = np.array([x_mid_w, n_fb[0], px_z(throat_ry)]), np.array([x_mid_w, n_fb[1], px_z(throat_ry)])
    if region == "FULL_BODY" and ry_top > chin_ry + 4:
        hh_c = max(ry_top - chin_ry, 1)
        if side_mask is not None and np.any(side_mask):
            p_xs = [float(xs[-1]) for r in range(chin_ry, min(ry_top + 1, chin_ry + max(2, int(round(0.12 * hh_c))) + 1)) for xs in (np.flatnonzero(side_mask[r]),) if len(xs) >= 2]
            if p_xs: feats["anchors"]["CHIN_F"] = np.array([x_mid_w, px_y(max(p_xs)), px_z(chin_ry)])
        elif (c_fb := _side_fb(chin_ry)) is not None: feats["anchors"]["CHIN_F"] = np.array([x_mid_w, c_fb[0], px_z(chin_ry)])
        h_samps, ear_pk = _sample_head_front_ear_aware(fb_mask, chin_ry, ry_top, mid_x, fracs=(0.12, 0.28, 0.45, 0.62, 0.78, 0.90), jaw_cov=jaw_cov)
        if hh_c >= 48: _add_side_face_anchors(side_mask, chin_ry, ry_top, px_y, px_z, x_mid_w, feats["anchors"])
        for i, (ry, run) in enumerate(h_samps): _add_lr_fb(f"HEAD_{i}", ry, run)
        if ear_pk is not None and hh_c >= 48:
            ery, exr, exl = ear_pk; fb_e = _side_fb(ery); ym_e = (fb_e[1] + 0.30 * (fb_e[0] - fb_e[1])) if fb_e is not None else ym_at(ery)
            feats["anchors"]["HEAD_EAR_PEAK_R"], feats["anchors"]["HEAD_EAR_PEAK_L"] = np.array([px_x(exr), ym_e, px_z(ery)]), np.array([px_x(exl), ym_e, px_z(ery)])
    th = max(float(neck_ry - groin_ry), 4.0); t_row = lambda f: int(np.clip(round(groin_ry + f * th), groin_ry, neck_ry))
    w_band = [ry for ry in trunk if groin_ry + 0.34 * th <= ry <= groin_ry + 0.60 * th]; waist_ry = min(w_band, key=lambda r: trunk[r][1] - trunk[r][0]) if w_band else t_row(0.45)
    gl_band = [ry for ry in side_core if groin_ry + 0.02 * th <= ry <= groin_ry + 0.12 * th]; glute_ry = min(gl_band, key=lambda r: side_core[r][0]) if gl_band else t_row(0.07)
    hip_ry, iliac_ry = max(glute_ry + max(2, int(0.04 * th)), t_row(0.16)), t_row(0.28)
    bs_band = [ry for ry in side_core if max(waist_ry + max(4, int(0.16 * th)), int(groin_ry + 0.58 * th)) <= ry <= groin_ry + 0.80 * th]
    bust_ry = max(bs_band, key=lambda r: side_core[r][1]) if bs_band else min(t_row(0.70), max(armpit_ry - 1, t_row(0.60)))
    ub_band = [ry for ry in side_core if waist_ry + max(2, int(0.06 * th)) <= ry <= bust_ry - max(2, int(0.05 * th))]
    ub_ry, t_get = (min(ub_band, key=lambda r: side_core[r][1]) if ub_band else int(round(0.5 * (waist_ry + bust_ry)))), (lambda ry: trunk.get(ry) if ry in trunk else (trunk[min(trunk, key=lambda k: abs(k - ry))] if trunk else None))
    for tag, ry in (("GROIN", groin_ry), ("GLUTE_PEAK", glute_ry), ("HIP_OUT", hip_ry), ("ILIAC", iliac_ry), ("WAIST", waist_ry), ("UNDERBUST", ub_ry), ("UPPER_CHEST", min(neck_ry - 1, max(armpit_ry + 2, bust_ry + max(2, int(0.06 * th)), t_row(0.86))))): _add_lr_fb(tag, ry, t_get(ry))
    clat_ry = min(bust_ry, max(ub_ry + 1, armpit_ry - max(2, int(0.03 * th))))
    _add_lr_fb("BUST_PEAK", clat_ry, t_get(clat_ry))
    if (bf := _side_fb(bust_ry)) is not None: feats["anchors"]["BUST_PEAK_F"], feats["anchors"]["BUST_PEAK_B"] = np.array([x_mid_w, bf[0], px_z(bust_ry)]), np.array([x_mid_w, bf[1], px_z(bust_ry)])
    wrist_xs = []
    for tag in ("L", "R"):
        if tag not in arms: continue
        sh = arms[tag]["shoulder"]; feats["anchors"]["SHOULDER_" + tag] = np.array([px_x(sh[0]), ym_at(int(round(sh[1]))), px_z(sh[1])]); wrist_xs.append(abs(px_x(arms[tag]["wrist"][0]) - x_mid_w))
        if "pit_pt" in arms[tag]: ppx, pry = arms[tag]["pit_pt"]; feats["anchors"]["ARMPIT_" + tag] = np.array([px_x(ppx), 0.5 * (ym_at(int(round(pry))) + arm_y_fn(int(round(pry)))), px_z(pry)])
        for pf in ("ELBOW_", "WRIST_", "HAND_TIP_"): feats["anchors"][pf + tag] = feats["joints"][pf + tag]
        for st_n, (pt, nh, ru, rd) in arms[tag]["stations"].items():
            cy = feats["joints"]["WRIST_" + tag][1] if st_n == "WRIST" else arm_y_fn(int(round(pt[1])))
            c3, n3, ry_m = np.array([px_x(pt[0]), cy, px_z(pt[1])]), np.array([nh[0], 0.0, nh[1]]), 0.5 * (ru + rd) * w_px
            feats["anchors"][f"ARM_{st_n}_UP_{tag}"], feats["anchors"][f"ARM_{st_n}_DN_{tag}"] = c3 + (ru * w_px) * n3, c3 - (rd * w_px) * n3
            feats["anchors"][f"ARM_{st_n}_F_{tag}"], feats["anchors"][f"ARM_{st_n}_B_{tag}"] = c3 + np.array([0.0, -ry_m, 0.0]), c3 + np.array([0.0, ry_m, 0.0])
    lh = max(float(groin_ry - ry_bot), 4.0)
    for side, tag in ((1, "L"), (-1, "R")):
        if len(lmap := leg_runs[side]) < 4: continue
        ank_c = [r for r in lmap if ry_bot + 0.04 * h_px <= r <= ry_bot + 0.15 * h_px]
        ank_ry = int(round(float(np.median([r for r in ank_c if (lmap[r][1] - lmap[r][0]) <= min(lmap[k][1] - lmap[k][0] for k in ank_c) + 1.0])))) if ank_c else int(round(ry_bot + 0.07 * h_px))
        cp_c = [r for r in lmap if ry_bot + 0.36 * lh <= r <= ry_bot + 0.48 * lh]; calf_pk = max(cp_c, key=lambda r: lmap[r][1] - lmap[r][0]) if cp_c else int(round(ry_bot + 0.41 * lh))
        hip_ry_l, knee_ry = min(lmap, key=lambda r: abs(r - (groin_ry - 2))), max(calf_pk + 2, int(round(0.5 * (groin_ry + ank_ry))))
        for st_n, ry_t in (("FOOT", int(round(ry_bot + 0.03 * lh))), ("ANKLE", ank_ry), ("LOWER_SHIN", int(round(ry_bot + 0.19 * lh))), ("CALF_MID", int(round(ry_bot + 0.31 * lh))), ("CALF_PEAK", calf_pk),
                           ("KNEE", knee_ry), ("LOWER_THIGH", int(round(ry_bot + 0.63 * lh))), ("MID_THIGH", int(round(ry_bot + 0.76 * lh))), ("UPPER_THIGH", int(round(ry_bot + 0.89 * lh)))):
            rk = min(lmap, key=lambda r: abs(r - ry_t)); a, b = lmap[rk]; ym, z, fb = ym_at(rk), px_z(rk), _side_fb(rk); ox, ix = (px_x(b), px_x(a)) if side > 0 else (px_x(a), px_x(b))
            feats["anchors"][f"{st_n}_OUT_{tag}"], feats["anchors"][f"{st_n}_IN_{tag}"] = np.array([ox, ym, z]), np.array([ix, ym, z])
            if fb is not None: feats["anchors"][f"{st_n}_F_{tag}"], feats["anchors"][f"{st_n}_B_{tag}"] = np.array([0.5 * (ox + ix), fb[0], z]), np.array([0.5 * (ox + ix), fb[1], z])
        for jn, rk, dzo in (("HIP_", hip_ry_l, 0.05 * h_px * w_px), ("KNEE_", knee_ry, 0.0), ("ANKLE_", ank_ry, 0.0), ("TOE_", int(round(ry_bot + 0.02 * lh)), 0.0)):
            ru = min(lmap, key=lambda r: abs(r - rk)); a, b = lmap[ru]; fb = _side_fb(ru); feats["joints"][jn + tag] = np.array([px_x(0.5 * (a + b)), fb[0] if (jn == "TOE_" and fb) else ym_at(ru), px_z(ru) + dzo])
    feats["spans"] = {"z_bot": px_z(ry_bot), "z_top": px_z(ry_top), "x_mid": x_mid_w, "y_mid": y_mid_g, "groin_z": px_z(groin_ry),
                      "neck_z": px_z(min(neck_ry, throat_ry)), "chin_z": px_z(chin_ry), "armpit_z": px_z(armpit_ry),
                      "neck_y_f": float(0.75 * n_fb[0] + 0.25 * n_fb[1]) if n_fb is not None else (y_mid_g - 0.02 * max(px_z(ry_top) - px_z(ry_bot), 1e-4)),
                      "wrist_dx": float(np.median(wrist_xs)) if wrist_xs else 0.0, "h_m": max(px_z(ry_top) - px_z(ry_bot), 1e-4)}
    return feats


def extract_head_2d_anchors(fb_mask, side_mask, top_mask, center, half_ext, res, *, jaw_cov=None):
    """Extract chin-anchored 2-band ear-aware 3D head envelope anchors from multi-view masks."""
    w_px, px_x, px_y, px_z = _px_funcs(center, half_ext, res)
    anc, has_fb, has_sd = {}, (fb_mask is not None and np.any(fb_mask)), (side_mask is not None and np.any(side_mask))
    ym, xm_px = (px_y(float(np.mean(np.nonzero(side_mask)[1]))) if has_sd else float(center[1])), (float(np.median(np.nonzero(fb_mask)[1])) if has_fb else 0.5 * float(res - 1))
    xm, fb_span, sd_span = (px_x(xm_px) if has_fb else float(center[0])), (head_cranial_row_span(fb_mask) if has_fb else None), (head_cranial_row_span(side_mask) if has_sd else None)
    y_bsh = fb_span[0] if (fb_span and fb_span[3]) else (sd_span[0] if (sd_span and sd_span[3]) else None)
    if (sp_ref := fb_span or sd_span) is not None:
        y_nb, y_cr = (max(sp_ref[2], y_bsh) if y_bsh is not None else sp_ref[0]), sp_ref[1]
        y_ch = detect_head_chin_row(fb_mask if has_fb else None, side_mask if has_sd else None, y_nb, y_cr); h_c = max(float(y_cr - y_ch), 1.0)
        anc["CROWN"], anc["BOT"] = np.array([xm, ym, px_z(y_cr)]), np.array([xm, ym, px_z(y_ch)])
        sd_runs = _smooth_runs({ry: (float(xs[0]), float(xs[-1])) for ry in range(y_nb, y_cr + 1) for xs in (np.flatnonzero(side_mask[ry]),) if len(xs) >= 2}) if has_sd else {}
        for i, f in enumerate(_HEAD_FRACS):
            if (ry := int(np.clip(round(y_ch + f * h_c), y_ch, y_cr))) in sd_runs: anc[f"SD_{i}_F"], anc[f"SD_{i}_B"] = np.array([xm, px_y(sd_runs[ry][1]), px_z(ry)]), np.array([xm, px_y(sd_runs[ry][0]), px_z(ry)])
        if has_sd: _add_side_face_anchors(side_mask, y_ch, y_cr, px_y, px_z, xm, anc)
        if has_fb:
            samps, ear_pk = _sample_head_front_ear_aware(fb_mask, y_ch, y_cr, xm_px, fracs=_HEAD_FRACS, jaw_cov=jaw_cov)
            for i, (ry, run) in enumerate(samps):
                if run is not None:
                    wf = 0.60 if _HEAD_FRACS[i] <= 0.58 else 0.50; ym_r = (wf * px_y(sd_runs[ry][1]) + (1.0 - wf) * px_y(sd_runs[ry][0])) if ry in sd_runs else ym
                    anc[f"FB_{i}_R"], anc[f"FB_{i}_L"] = np.array([px_x(run[0]), ym_r, px_z(ry)]), np.array([px_x(run[1]), ym_r, px_z(ry)])
            if ear_pk is not None:
                ery, exr, exl = ear_pk; ym_e = (px_y(sd_runs[ery][0]) + 0.30 * (px_y(sd_runs[ery][1]) - px_y(sd_runs[ery][0]))) if ery in sd_runs else ym
                anc["EAR_PEAK_R"], anc["EAR_PEAK_L"] = np.array([px_x(exr), ym_e, px_z(ery)]), np.array([px_x(exl), ym_e, px_z(ery)])
        if y_ch - y_nb >= max(3, int(round(0.06 * h_c))):
            for i, fn in enumerate((0.25, 0.70)):
                ry = int(np.clip(round(y_nb + fn * float(y_ch - y_nb)), y_nb, y_ch)); ym_r = px_y(0.5 * (sd_runs[ry][0] + sd_runs[ry][1])) if ry in sd_runs else ym
                if has_fb and len(xs := np.flatnonzero(fb_mask[ry])) >= 2: anc[f"NECK_{i}_R"], anc[f"NECK_{i}_L"] = np.array([px_x(xs[0]), ym_r, px_z(ry)]), np.array([px_x(xs[-1]), ym_r, px_z(ry)])
                if ry in sd_runs: anc[f"NECK_{i}_F"], anc[f"NECK_{i}_B"] = np.array([xm, px_y(sd_runs[ry][1]), px_z(ry)]), np.array([xm, px_y(sd_runs[ry][0]), px_z(ry)])
    if top_mask is not None and np.any(top_mask) and not anc:
        ys, xs = np.nonzero(top_mask); y0, y1, x0, x1, zm, py_t = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max()), float(center[2]), (lambda r: float(center[1]) + (float(r) * w_px - float(half_ext)))
        for i, f in enumerate((0.15, 0.35, 0.50, 0.65, 0.85)):
            ry, cx = int(np.clip(round(y0 + f * max(y1 - y0, 1)), y0, y1)), int(np.clip(round(x0 + f * max(x1 - x0, 1)), x0, x1))
            rxa, rya = np.flatnonzero(top_mask[ry]), np.flatnonzero(top_mask[:, cx])
            if len(rxa) >= 2: anc[f"TX_{i}_R"], anc[f"TX_{i}_L"] = np.array([px_x(rxa[0]), py_t(ry), zm]), np.array([px_x(rxa[-1]), py_t(ry), zm])
            if len(rya) >= 2: anc[f"TY_{i}_0"], anc[f"TY_{i}_1"] = np.array([px_x(cx), py_t(rya[0]), zm]), np.array([px_x(cx), py_t(rya[-1]), zm])
    return anc
def synthesize_orthogonal_anchors(s_anc, t_anc, s_full_anc, missing_axis):
    """Synthesize proportional orthogonal depth/width anchors on single-view inputs to prevent flattening."""
    s_out, t_out = dict(s_anc), dict(t_anc)
    if missing_axis not in ("x", "y") or not s_full_anc: return s_out, t_out
    shared = set(s_anc) & set(t_anc)
    pairs, ax_m, ax_s = (([(k[:-2], k, k[:-2] + "_R", k[:-2] + "_F", k[:-2] + "_B") for k in sorted(shared) if k.endswith("_L") and (k[:-2] + "_R") in shared] + [(k[:-6], k, k[:-6] + "_IN_" + k[-1], k[:-6] + "_F_" + k[-1], k[:-6] + "_B_" + k[-1]) for k in sorted(shared) if "_OUT_" in k and (k[:-6] + "_IN_" + k[-1]) in shared], 0, 1) if missing_axis == "y" else ([(k[:-2], k, k[:-2] + "_B", k[:-2] + "_L", k[:-2] + "_R") for k in sorted(shared) if k.endswith("_F") and (k[:-2] + "_B") in shared], 1, 0))
    for pref, ka, kb, oa, ob in pairs:
        if oa in t_out or ob in t_out: continue
        if oa not in s_full_anc or ob not in s_full_anc:
            oa, ob = (pref.replace("FB_", "SD_") + "_F", pref.replace("FB_", "SD_") + "_B") if missing_axis == "y" else (pref.replace("SD_", "FB_") + "_L", pref.replace("SD_", "FB_") + "_R")
            if oa not in s_full_anc or ob not in s_full_anc: continue
        ws, wt = abs(float(s_anc[ka][ax_m] - s_anc[kb][ax_m])), abs(float(t_anc[ka][ax_m] - t_anc[kb][ax_m]))
        if ws < 1e-5 or wt < 1e-5: continue
        scale = float(np.clip(wt / ws, 0.5, 2.0)) ** (0.55 if pref.startswith(_TORSO_PREFIXES) else 0.80)
        sa, sb = s_full_anc[oa].copy(), s_full_anc[ob].copy(); mid_t, mid_s, half_s = 0.5 * (t_anc[ka] + t_anc[kb]), 0.5 * (sa + sb), 0.5 * (sa[ax_s] - sb[ax_s]) * scale
        ta, tb = mid_t.copy(), mid_t.copy(); ta[ax_s], tb[ax_s] = mid_s[ax_s] + half_s, mid_s[ax_s] - half_s; s_out[oa], s_out[ob], t_out[oa], t_out[ob] = sa, sb, ta, tb
    return s_out, t_out
