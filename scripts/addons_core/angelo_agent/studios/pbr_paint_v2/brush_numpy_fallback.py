# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bit-matched float32 pure-NumPy fallback for Angelo v4.0.0 Painterly Brush C++17 kernels."""

import math
import numpy as np

DUAL_MODE_CODES = {
    "MULTIPLY": 0,
    "DARKEN": 1,
    "OVERLAY": 2,
    "COLOR_BURN": 3,
    "LINEAR_BURN": 4,
    "HARD_MIX": 5,
}
TARGET_CODES = {"CHANNELS": 0, "MASK": 1, "ERASE": 2}


def _hash01_np(gx, gy, udim, seed):
    c_u = np.uint32((int(udim) * 2147483647) & 0xFFFFFFFF)
    c_s = np.uint32((int(seed) * 1442695041) & 0xFFFFFFFF)
    with np.errstate(over="ignore"):
        h = (
            gx.astype(np.uint32) * np.uint32(374761393)
            + gy.astype(np.uint32) * np.uint32(668265263)
            + c_u
            + c_s
        )
        h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
        h = h ^ (h >> np.uint32(16))
    return (h & np.uint32(0x00FFFFFF)).astype(np.float32) * np.float32(1.0 / 16777216.0)


def _smoothstep01_np(e0, e1, x):
    t = np.clip((x - np.float32(e0)) / np.float32(max(1e-7, e1 - e0)), np.float32(0.0), np.float32(1.0))
    return t * t * (np.float32(3.0) - np.float32(2.0) * t)


def _sample_tip_np(tip_set, mip, qx, qy, hardness):
    if tip_set.analytic:
        r2 = qx * qx + qy * qy
        dist = np.sqrt(np.minimum(r2, np.float32(1.0)))
        inner = np.float32(min(0.99, max(0.0, float(hardness))))
        fall = np.clip((np.float32(1.0) - dist) / np.float32(max(1e-4, 1.0 - float(inner))), np.float32(0.0), np.float32(1.0))
        return np.where(r2 < np.float32(1.0), fall * fall * (np.float32(3.0) - np.float32(2.0) * fall), np.float32(0.0))
    m_arr = tip_set.mips[max(0, min(len(tip_set.mips) - 1, int(mip)))]
    h, w = m_arr.shape
    fx = (qx + np.float32(1.0)) * np.float32(0.5 * w) - np.float32(0.5)
    fy = (np.float32(1.0) - qy) * np.float32(0.5 * h) - np.float32(0.5)
    x0 = np.floor(fx).astype(np.int32)
    y0 = np.floor(fy).astype(np.int32)
    tx = (fx - x0.astype(np.float32)).astype(np.float32)
    ty = (fy - y0.astype(np.float32)).astype(np.float32)

    def _f(ix, iy):
        ok = (ix >= 0) & (iy >= 0) & (ix < w) & (iy < h)
        sx = np.clip(ix, 0, w - 1)
        sy = np.clip(iy, 0, h - 1)
        vals = m_arr[sy, sx].astype(np.float32) * np.float32(1.0 / 65535.0)
        return np.where(ok, vals, np.float32(0.0))

    v00, v10 = _f(x0, y0), _f(x0 + 1, y0)
    v01, v11 = _f(x0, y0 + 1), _f(x0 + 1, y0 + 1)
    vx0 = v00 + (v10 - v00) * tx
    vx1 = v01 + (v11 - v01) * tx
    return (vx0 + (vx1 - vx0) * ty).astype(np.float32)


def _combine_dual_np(p, s, mode_code):
    zero = np.float32(0.0)
    active = (p > np.float32(1e-6)) & (s > np.float32(1e-6))
    if mode_code == 0:
        out = p * s
    elif mode_code == 1:
        out = np.minimum(p, s)
    elif mode_code == 2:
        ov = np.where(p < np.float32(0.5), np.float32(2.0) * p * s,
                      np.float32(1.0) - np.float32(2.0) * (np.float32(1.0) - p) * (np.float32(1.0) - s))
        out = np.clip(ov * _smoothstep01_np(0.0, 0.05, s), zero, np.float32(1.0))
    elif mode_code == 3:
        safe_s = np.where(s > np.float32(1e-6), s, np.float32(1.0))
        out = np.clip(np.float32(1.0) - (np.float32(1.0) - p) / safe_s, zero, np.float32(1.0))
    elif mode_code == 4:
        out = np.maximum(zero, p + s - np.float32(1.0))
    elif mode_code == 5:
        w = np.float32(0.03)
        gate = np.minimum(p / w, np.float32(1.0)) * np.minimum(s / w, np.float32(1.0))
        out = _smoothstep01_np(-0.03, 0.03, p + s - np.float32(1.0)) * gate
    else:
        out = p * s
    return np.where(active, out, zero)


def _box_blur_3pass_np(arr, radius):
    r_pass = max(1, int(radius) // 3)
    inv = np.float32(1.0 / (2 * r_pass + 1))
    out = arr.astype(np.float32, copy=True)
    for _ in range(3):
        p = np.pad(out, ((0, 0), (r_pass, r_pass)), mode="edge")
        cs = np.concatenate([np.zeros((p.shape[0], 1), dtype=np.float32), np.cumsum(p, axis=1, dtype=np.float32)], axis=1)
        out = (cs[:, 2 * r_pass + 1:] - cs[:, :out.shape[1]]) * inv
        p = np.pad(out, ((r_pass, r_pass), (0, 0)), mode="edge")
        cs = np.concatenate([np.zeros((1, p.shape[1]), dtype=np.float32), np.cumsum(p, axis=0, dtype=np.float32)], axis=0)
        out = (cs[2 * r_pass + 1:, :] - cs[:out.shape[0], :]) * inv
    return out


def _dither_np(arr, gx, gy, udim, seed):
    c = np.clip(arr, np.float32(0.0), np.float32(1.0))
    h = _hash01_np(gx, gy, udim, seed)
    return np.clip(np.floor(c * np.float32(255.0) + h), np.float32(0.0), np.float32(255.0)) * np.float32(1.0 / 255.0)


def run_pbr_brush_dabs_numpy(tips, dabs, tiles, *, footprint="SURFACE", resolution=512, tile_size=128,
                             plane_flags=0, channels=3, noise_amount=0.0, noise_cell=1.0,
                             noise_seed=7, cos_min=0.05):
    ts = int(tile_size)
    res = int(resolution)
    op_idx = 7 if (plane_flags & 1) else -1
    s_idx = (8 if (plane_flags & 1) else 7) if (plane_flags & 2) else -1
    has_col = bool(channels & 1)
    has_rmh = bool(channels & 2)
    ordered = sorted(dabs, key=lambda x: int(x["seq"]))
    changed = np.zeros(len(tiles), dtype=np.uint8)
    n_amt = np.float32(max(0.0, min(1.0, float(noise_amount))))
    inv_cell = np.float32(1.0 / noise_cell if noise_cell > 1e-4 else 1.0)
    is_surface = str(footprint).upper() == "SURFACE"

    for ti, tile in enumerate(tiles):
        planes = tile["planes"]
        gx0, gy0 = int(tile["tx"]) * ts, int(tile["ty"]) * ts
        if gx0 < 0 or gy0 < 0 or gx0 >= res or gy0 >= res:
            continue
        w_lim, h_lim = min(ts, res - gx0), min(ts, res - gy0)
        cov = tile.get("coverage")
        for dab in ordered:
            is_dual = bool(int(dab["flags"]) & 1)
            if is_dual and s_idx < 0:
                continue
            if not is_surface:
                if int(dab["udim"]) != int(tile["udim"]):
                    continue
                x0 = max(0, min(w_lim, int(math.floor(dab["lo"][0] - gx0))))
                x1 = max(0, min(w_lim, int(math.ceil(dab["hi"][0] - gx0))))
                y0 = max(0, min(h_lim, int(math.floor(dab["lo"][1] - gy0))))
                y1 = max(0, min(h_lim, int(math.ceil(dab["hi"][1] - gy0))))
                if x0 >= x1 or y0 >= y1:
                    continue
                lx = np.arange(x0, x1, dtype=np.float32) + np.float32(gx0 + 0.5)
                ly = np.arange(y0, y1, dtype=np.float32) + np.float32(gy0 + 0.5)
                gx_m, gy_m = np.meshgrid(lx, ly)
                dx = gx_m - np.float32(dab["center"][0])
                dy = gy_m - np.float32(dab["center"][1])
                qx = dx * np.float32(dab["inv_u"][0]) + dy * np.float32(dab["inv_u"][1])
                qy = dx * np.float32(dab["inv_v"][0]) + dy * np.float32(dab["inv_v"][1])
                valid = (qx >= -1.0) & (qx <= 1.0) & (qy >= -1.0) & (qy <= 1.0)
                if cov is not None:
                    valid &= cov[y0:y1, x0:x1] != 0
            else:
                alo, ahi = tile["aabb_lo"], tile["aabb_hi"]
                dlo, dhi = dab["lo"], dab["hi"]
                if (dhi[0] < alo[0] or dlo[0] > ahi[0] or dhi[1] < alo[1] or dlo[1] > ahi[1]
                        or dhi[2] < alo[2] or dlo[2] > ahi[2]):
                    continue
                x0, x1, y0, y1 = 0, w_lim, 0, h_lim
                pos = tile["position"][y0:y1, x0:x1]
                nrm = tile["normal"][y0:y1, x0:x1].astype(np.float32) * np.float32(1.0 / 127.0)
                valid = (
                    (pos[..., 0] >= dlo[0]) & (pos[..., 0] <= dhi[0])
                    & (pos[..., 1] >= dlo[1]) & (pos[..., 1] <= dhi[1])
                    & (pos[..., 2] >= dlo[2]) & (pos[..., 2] <= dhi[2])
                )
                if cov is not None:
                    valid &= cov[y0:y1, x0:x1] != 0
                if not np.any(valid):
                    continue
                dn = np.array(dab["normal"], dtype=np.float32)
                ndot = nrm[..., 0] * dn[0] + nrm[..., 1] * dn[1] + nrm[..., 2] * dn[2]
                valid &= ndot >= np.float32(cos_min)
                dp = pos - np.array(dab["center"], dtype=np.float32)
                depth = dp[..., 0] * dn[0] + dp[..., 1] * dn[1] + dp[..., 2] * dn[2]
                valid &= (np.abs(depth) * np.float32(dab["inv_depth"])) <= np.float32(1.0)
                iu = np.array(dab["inv_u"], dtype=np.float32)
                iv = np.array(dab["inv_v"], dtype=np.float32)
                qx = dp[..., 0] * iu[0] + dp[..., 1] * iu[1] + dp[..., 2] * iu[2]
                qy = dp[..., 0] * iv[0] + dp[..., 1] * iv[1] + dp[..., 2] * iv[2]
                valid &= (qx >= -1.0) & (qx <= 1.0) & (qy >= -1.0) & (qy <= 1.0)
            if not np.any(valid):
                continue
            cov_v = _sample_tip_np(tips[int(dab["tip"])], int(dab["mip"]), qx, qy, dab["hardness"])
            cov_v = np.where(valid, cov_v, np.float32(0.0))
            if not is_dual and float(n_amt) > 0.0:
                nx_g = np.floor((np.arange(x0, x1, dtype=np.float32) + gx0) * inv_cell)
                ny_g = np.floor((np.arange(y0, y1, dtype=np.float32) + gy0) * inv_cell)
                nxx, nyy = np.meshgrid(np.maximum(0.0, nx_g), np.maximum(0.0, ny_g))
                n01 = _hash01_np(nxx, nyy, int(tile["udim"]), int(noise_seed))
                cov_v = cov_v * np.clip(np.float32(1.0) - n_amt * (np.float32(1.0) - n01), np.float32(0.0), np.float32(1.0))
            a = np.clip(cov_v * np.float32(max(0.0, min(1.0, float(dab["flow"])))), np.float32(0.0), np.float32(1.0))
            hit = a > np.float32(1e-6)
            if not np.any(hit):
                continue
            changed[ti] = 1
            if is_dual:
                s_sl = planes[s_idx, y0:y1, x0:x1]
                s_new = np.clip(s_sl + a * (np.float32(1.0) - s_sl), np.float32(0.0), np.float32(1.0))
                planes[s_idx, y0:y1, x0:x1] = np.where(hit, s_new, s_sl)
            else:
                keep_w = np.where(hit, np.float32(1.0) - a, np.float32(1.0))
                a_w = np.where(hit, a, np.float32(0.0))
                planes[0, y0:y1, x0:x1] = np.clip(planes[0, y0:y1, x0:x1] * keep_w + a_w, np.float32(0.0), np.float32(1.0))
                if has_col:
                    for c in range(3):
                        planes[1 + c, y0:y1, x0:x1] = planes[1 + c, y0:y1, x0:x1] * keep_w + np.float32(dab["color"][c]) * a_w
                if has_rmh:
                    for c in range(3):
                        planes[4 + c, y0:y1, x0:x1] = planes[4 + c, y0:y1, x0:x1] * keep_w + np.float32(dab["rmh"][c]) * a_w
                if op_idx >= 0:
                    op_v = np.float32(max(0.0, min(1.0, float(dab["opacity"]))))
                    planes[op_idx, y0:y1, x0:x1] = planes[op_idx, y0:y1, x0:x1] * keep_w + op_v * a_w
    return changed, "NUMPY"


def run_pbr_stroke_resolve_numpy(tiles, neighbors, layer_rgba_in, layer_rmh_in, layer_rgba_out, layer_rmh_out, *,
                                 resolution=512, tile_size=128, plane_flags=0, target="CHANNELS",
                                 channels=3, dual_enabled=False, dual_mode="MULTIPLY", wet_enabled=False,
                                 wet_radius=8, wet_strength=0.5, wet_darken=0.2, wet_ridge=0.0,
                                 constant_opacity=1.0, mask_value=1.0, dither_8bit=False, dither_seed=7):
    ts = int(tile_size)
    res = int(resolution)
    nt = len(tiles)
    d_code = DUAL_MODE_CODES.get(str(dual_mode or "MULTIPLY").upper(), 0)
    t_code = TARGET_CODES.get(str(target or "CHANNELS").upper(), 0)
    op_idx = 7 if (plane_flags & 1) else -1
    s_idx = (8 if (plane_flags & 1) else 7) if (plane_flags & 2) else -1
    use_dual = bool(dual_enabled and s_idx >= 0)
    use_wet = bool(wet_enabled and float(wet_strength) > 1e-6 and t_code != 2)
    halo = max(3, min(min(32, ts), int(wet_radius)))
    ws = np.float32(max(0.0, min(1.0, float(wet_strength))))
    wd = np.float32(max(0.0, min(1.0, float(wet_darken))))
    wr = np.float32(max(0.0, min(1.0, float(wet_ridge))))
    const_op = np.float32(max(0.0, min(1.0, float(constant_opacity))))
    mval = np.float32(max(0.0, min(1.0, float(mask_value))))
    eps = np.float32(1e-6)
    nb_mat = np.asarray(neighbors, dtype=np.int32).reshape((nt, 8)) if neighbors is not None else np.full((nt, 8), -1, dtype=np.int32)
    ch_mask = int(channels) if int(channels) != 0 else 3
    write_col = bool(ch_mask & 1)
    write_rmh = bool(ch_mask & 2)

    def _tile_M_arr(idx):
        tl = tiles[idx]
        m = np.clip(tl["planes"][0], np.float32(0.0), np.float32(1.0))
        if use_dual:
            s = np.clip(tl["planes"][s_idx], np.float32(0.0), np.float32(1.0))
            m = _combine_dual_np(m, s, d_code)
        w_l = max(0, min(ts, res - int(tl["tx"]) * ts))
        h_l = max(0, min(ts, res - int(tl["ty"]) * ts))
        if w_l < ts or h_l < ts:
            out = np.zeros((ts, ts), dtype=np.float32)
            out[:h_l, :w_l] = m[:h_l, :w_l]
            return out
        return m

    def _tile_K_arr(idx):
        tl = tiles[idx]
        cov = tl.get("coverage")
        k = (cov != 0).astype(np.float32) if cov is not None else np.ones((ts, ts), dtype=np.float32)
        w_l = max(0, min(ts, res - int(tl["tx"]) * ts))
        h_l = max(0, min(ts, res - int(tl["ty"]) * ts))
        if w_l < ts or h_l < ts:
            out = np.zeros((ts, ts), dtype=np.float32)
            out[:h_l, :w_l] = k[:h_l, :w_l]
            return out
        return k

    M_all = [_tile_M_arr(i) for i in range(nt)]
    K_all = [_tile_K_arr(i) for i in range(nt)]

    for ti, tile in enumerate(tiles):
        pl = tile["planes"]
        in_rgba = layer_rgba_in[ti]
        out_rgba = in_rgba.copy()
        has_rmh_pair = (
            layer_rmh_in is not None and layer_rmh_out is not None
            and ti < len(layer_rmh_in) and ti < len(layer_rmh_out)
            and layer_rmh_in[ti] is not None and layer_rmh_out[ti] is not None
        )
        if has_rmh_pair:
            layer_rmh_out[ti][...] = layer_rmh_in[ti]

        gx0, gy0 = int(tile["tx"]) * ts, int(tile["ty"]) * ts
        w_lim, h_lim = max(0, min(ts, res - gx0)), max(0, min(ts, res - gy0))
        in_canvas = np.zeros((ts, ts), dtype=bool)
        in_canvas[:h_lim, :w_lim] = True

        m_raw = pl[0]
        M = M_all[ti]
        active = in_canvas & (m_raw > eps) & (M > eps)
        if not np.any(active):
            layer_rgba_out[ti][...] = out_rgba
            continue

        safe_m = np.where(m_raw > eps, m_raw, np.float32(1.0))
        op_s = np.clip(pl[op_idx] / safe_m, np.float32(0.0), np.float32(1.0)) if op_idx >= 0 else const_op

        if use_wet:
            pw = ts + 2 * halo
            mk_pad = np.zeros((pw, pw), dtype=np.float32)
            k_pad = np.zeros((pw, pw), dtype=np.float32)
            coords = [
                (-1, -1, 0), (-1, 0, 1), (-1, 1, 2),
                (0, -1, 3), (0, 0, -2), (0, 1, 4),
                (1, -1, 5), (1, 0, 6), (1, 1, 7),
            ]
            for sy, sx, ni in coords:
                src_t = ti if ni == -2 else int(nb_mat[ti, ni])
                if src_t < 0 or src_t >= nt:
                    continue
                dst_y0 = 0 if sy == -1 else (halo if sy == 0 else halo + ts)
                dst_y1 = halo if sy == -1 else (halo + ts if sy == 0 else pw)
                dst_x0 = 0 if sx == -1 else (halo if sx == 0 else halo + ts)
                dst_x1 = halo if sx == -1 else (halo + ts if sx == 0 else pw)
                src_y0 = (ts - halo) if sy == -1 else 0
                src_y1 = ts if sy == -1 else (ts if sy == 0 else halo)
                src_x0 = (ts - halo) if sx == -1 else 0
                src_x1 = ts if sx == -1 else (ts if sx == 0 else halo)
                kk = K_all[src_t][src_y0:src_y1, src_x0:src_x1]
                mm = M_all[src_t][src_y0:src_y1, src_x0:src_x1]
                mk_pad[dst_y0:dst_y1, dst_x0:dst_x1] = mm * kk
                k_pad[dst_y0:dst_y1, dst_x0:dst_x1] = kk
            mk_b = _box_blur_3pass_np(mk_pad, halo)[halo:halo + ts, halo:halo + ts]
            k_b = _box_blur_3pass_np(k_pad, halo)[halo:halo + ts, halo:halo + ts]
            interior = np.clip(np.where(k_b > eps, mk_b / np.where(k_b > eps, k_b, np.float32(1.0)), M), np.float32(0.0), np.float32(1.0))
            E = np.clip(np.clip(M - interior, np.float32(0.0), np.float32(1.0)) * np.float32(2.0), np.float32(0.0), np.float32(1.0))
            M_wet = np.clip(M * (np.float32(1.0) - ws * interior * np.float32(0.72)) + ws * E * np.float32(0.45), np.float32(0.0), np.float32(1.0))
        else:
            E = np.zeros_like(M)
            M_wet = M

        a_s = np.clip(M_wet * op_s, np.float32(0.0), np.float32(1.0))
        gx, gy = np.meshgrid(np.arange(ts, dtype=np.uint32) + np.uint32(gx0),
                             np.arange(ts, dtype=np.uint32) + np.uint32(gy0))

        if t_code == 1:  # MASK
            mv = np.clip(in_rgba[..., 0] * (np.float32(1.0) - a_s) + mval * a_s, np.float32(0.0), np.float32(1.0))
            for ch in range(3):
                ch_v = _dither_np(mv, gx, gy, int(tile["udim"]), int(dither_seed) + 1 + ch) if dither_8bit else mv
                out_rgba[..., ch] = np.where(active, ch_v, in_rgba[..., ch])
            out_rgba[..., 3] = np.where(active, np.float32(1.0), in_rgba[..., 3])
        elif t_code == 2:  # ERASE
            a_er = np.clip(in_rgba[..., 3] * (np.float32(1.0) - a_s), np.float32(0.0), np.float32(1.0))
            if dither_8bit:
                a_er = _dither_np(a_er, gx, gy, int(tile["udim"]), int(dither_seed) + 4)
            out_rgba[..., 3] = np.where(active, a_er, in_rgba[..., 3])
        else:
            if write_col:
                dark = (np.float32(1.0) - wd * E * M) if use_wet else np.float32(1.0)
                cs = np.stack([np.clip((pl[1 + c] / safe_m) * dark, np.float32(0.0), np.float32(1.0)) for c in range(3)], axis=-1)
                a_l = np.clip(in_rgba[..., 3], np.float32(0.0), np.float32(1.0))
                a_out = np.clip(a_s + a_l * (np.float32(1.0) - a_s), np.float32(0.0), np.float32(1.0))
                w_l = a_l * (np.float32(1.0) - a_s)
                safe_ao = np.where(a_out > eps, a_out, np.float32(1.0))
                blended = np.clip((cs * a_s[..., None] + in_rgba[..., :3] * w_l[..., None]) / safe_ao[..., None], np.float32(0.0), np.float32(1.0))
                out_rgba[..., :3] = np.where((active & (a_out > eps))[..., None], blended, in_rgba[..., :3])
                out_rgba[..., 3] = np.where(active, a_out, in_rgba[..., 3])
                if dither_8bit:
                    for ch in range(4):
                        out_rgba[..., ch] = np.where(active, _dither_np(out_rgba[..., ch], gx, gy, int(tile["udim"]), int(dither_seed) + 1 + ch), out_rgba[..., ch])

            if write_rmh and has_rmh_pair:
                in_r = layer_rmh_in[ti]
                out_r = in_r.copy()
                q0 = np.clip(pl[4] / safe_m, np.float32(0.0), np.float32(1.0))
                q1 = np.clip(pl[5] / safe_m, np.float32(0.0), np.float32(1.0))
                q2 = np.clip(pl[6] / safe_m, np.float32(0.0), np.float32(1.0))
                if use_wet:
                    q0 = np.clip(q0 * (np.float32(1.0) - np.float32(0.5) * wd * E), np.float32(0.0), np.float32(1.0))
                    q2 = np.clip(q2 + wr * E, np.float32(0.0), np.float32(1.0))
                qs = np.stack([q0, q1, q2], axis=-1)
                rmh_mix = np.clip(in_r[..., :3] * (np.float32(1.0) - a_s[..., None]) + qs * a_s[..., None], np.float32(0.0), np.float32(1.0))
                out_r[..., :3] = np.where(active[..., None], rmh_mix, in_r[..., :3])
                out_r[..., 3] = np.where(active, np.float32(1.0), in_r[..., 3])
                if dither_8bit:
                    for ch in range(3):
                        out_r[..., ch] = np.where(active, _dither_np(out_r[..., ch], gx, gy, int(tile["udim"]), int(dither_seed) + 101 + ch), out_r[..., ch])
                layer_rmh_out[ti][...] = out_r

        layer_rgba_out[ti][...] = out_rgba
    return "NUMPY"
