# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy hair-card atlas color resolver, island-local dilation, dual-lobe normals & mip cutoff calibration (zero bpy)."""

import math

import numpy as np

from .hair_card_atlas_math import ATLAS_ENTRIES, rasterize_atlas_raw


def melanin_to_linear_rgb(melanin=0.72, redness=0.25):
    """Physically calibrated eumelanin + pheomelanin (redness) -> linear hair albedo RGB in [0, 1]."""
    m = float(np.clip(melanin, 0.0, 1.0))
    red = float(np.clip(redness, 0.0, 1.0))
    # Calibrated to Principled Hair Melanin curve: m=0.92 -> jet raven (~0.018), m=0.60 -> chestnut, m=0.22 -> blonde.
    eu = m * (1.0 - 0.45 * red)
    ph = m * (0.18 + 0.88 * red)
    r = math.exp(-(4.1 * eu + 1.05 * ph))
    g = math.exp(-(5.2 * eu + 2.85 * ph))
    b = math.exp(-(6.8 * eu + 5.10 * ph))
    return np.array([max(0.010, min(0.95, r)), max(0.008, min(0.92, g)), max(0.007, min(0.88, b))], dtype=np.float32)


def linear_to_srgb(arr):
    """Exact IEC 61966-2-1 linear -> sRGB transfer for uint8/float32 texture encoding."""
    x = np.clip(np.asarray(arr, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.maximum(x, 1e-7), 1.0 / 2.4) - 0.055).astype(np.float32)


def _srgb_to_linear_vec(rgb):
    a = np.clip(np.asarray(rgb[:3], dtype=np.float32), 0.0, 1.0)
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4)).astype(np.float32)


def resolve_hair_palette_linear(color_cfg):
    """Resolve natural melanin/redness/root/tip/grey parameters into linear ``(root_rgb, mid_rgb, tip_rgb)``."""
    from .hair_card_studio_presets import COLOR_PALETTES

    raw = dict(color_cfg or {})
    preset_key = str(raw.get("preset") or "").upper()
    cfg = dict(COLOR_PALETTES[preset_key]) if preset_key in COLOR_PALETTES else {}
    for k, v in raw.items():
        if v is not None:
            cfg[k] = v
    if cfg.get("root_rgb") and cfg.get("tip_rgb"):
        root_rgb = _srgb_to_linear_vec(cfg["root_rgb"])
        tip_rgb = _srgb_to_linear_vec(cfg["tip_rgb"])
        mid_rgb = 0.45 * root_rgb + 0.55 * tip_rgb
        return root_rgb, mid_rgb, tip_rgb

    base = melanin_to_linear_rgb(cfg.get("melanin", 0.72), cfg.get("redness", 0.25))
    grey_pct = float(np.clip(cfg.get("grey_pct", 0.0), 0.0, 1.0))
    if grey_pct > 1e-4:
        silver = np.array([0.48, 0.50, 0.54], dtype=np.float32)
        base = base * (1.0 - 0.88 * grey_pct) + silver * (0.88 * grey_pct)
    root_dark = float(np.clip(cfg.get("root_darkness", 0.32), 0.0, 0.85))
    tip_light = float(np.clip(cfg.get("tip_lightening", 0.14), 0.0, 0.65))
    root_rgb = np.clip(base * (1.0 - root_dark), 0.006, 0.96)
    # Warm sun-lightened tips lift luminance slightly while preserving natural chroma.
    tip_rgb = np.clip(base * (1.0 + tip_light * 1.45) + np.array([0.025, 0.016, 0.008], dtype=np.float32) * tip_light, 0.01, 0.96)
    return root_rgb.astype(np.float32), base.astype(np.float32), tip_rgb.astype(np.float32)


def _dilate_island_pull_push(rgb, mask, *, passes=2):
    """Fast vectorized island-local 4-neighbor + pyramid pull-push RGB dilation (zero cross-entry bleed!)."""
    out = rgb.copy()
    valid = (mask > 0.05).astype(np.float32)
    h, w = valid.shape
    if not np.any(valid > 0.5) or np.all(valid > 0.5):
        return out

    # Step 1: 2 fast cardinal passes handle crisp immediate silhouette edges without 8-way copies.
    cur_rgb = out * valid[:, :, None]
    cur_w = valid.copy()
    for _ in range(int(passes)):
        acc_rgb = cur_rgb.copy()
        acc_w = cur_w.copy()
        acc_rgb[1:, :] += cur_rgb[:-1, :]; acc_w[1:, :] += cur_w[:-1, :]
        acc_rgb[:-1, :] += cur_rgb[1:, :]; acc_w[:-1, :] += cur_w[1:, :]
        acc_rgb[:, 1:] += cur_rgb[:, :-1]; acc_w[:, 1:] += cur_w[:, :-1]
        acc_rgb[:, :-1] += cur_rgb[:, 1:]; acc_w[:, :-1] += cur_w[:, 1:]
        fill = (cur_w < 0.5) & (acc_w > 1e-4)
        if np.any(fill):
            out[fill] = acc_rgb[fill] / acc_w[fill, None]
            cur_rgb[fill] = out[fill]
            cur_w[fill] = 1.0

    # Step 2: coarse pyramid pull-push fills remaining distant transparent pixels inside the same slot
    # so even deep mips (mip 3..5) NEVER average against black!
    rem = cur_w < 0.5
    if np.any(rem):
        pyr_c = [cur_rgb]
        pyr_w = [cur_w]
        while pyr_w[-1].shape[0] > 2 and pyr_w[-1].shape[1] > 2:
            pc, pw = pyr_c[-1], pyr_w[-1]
            nh, nw = (pc.shape[0] + 1) // 2, (pc.shape[1] + 1) // 2
            pad_h, pad_w = nh * 2 - pc.shape[0], nw * 2 - pc.shape[1]
            if pad_h or pad_w:
                pc = np.pad(pc, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
                pw = np.pad(pw, ((0, pad_h), (0, pad_w)), mode="edge")
            pc_d = pc.reshape(nh, 2, nw, 2, 3).sum(axis=(1, 3))
            pw_d = pw.reshape(nh, 2, nw, 2).sum(axis=(1, 3))
            pyr_c.append(pc_d)
            pyr_w.append(pw_d)
        # Coarse fallback mean color
        tot_w = float(pyr_w[-1].sum())
        mean_c = (pyr_c[-1].sum(axis=(0, 1)) / max(tot_w, 1e-5)).astype(np.float32)
        up = np.where(pyr_w[-1][:, :, None] > 1e-4, pyr_c[-1] / np.maximum(pyr_w[-1][:, :, None], 1e-4), mean_c)
        for lvl in range(len(pyr_c) - 2, -1, -1):
            th, tw = pyr_w[lvl].shape
            up_2 = np.repeat(np.repeat(up, 2, axis=0), 2, axis=1)[:th, :tw]
            has = pyr_w[lvl] > 1e-4
            up = np.where(has[:, :, None], pyr_c[lvl] / np.maximum(pyr_w[lvl][:, :, None], 1e-4), up_2)
        out[rem] = up[rem]
    return out


def calibrate_mip_alpha_cutoff(alpha, boxes, *, target_slots=("DENSE_A", "MID_A", "SPARSE_A")):
    """Choose optimal glTF ``alphaCutoff`` in ``[0.25, 0.46]`` minimizing coverage drift across mips 0..3."""
    a0 = np.asarray(alpha, dtype=np.float32)
    # Build mip pyramid 0..3 on the target slots combined
    mips = [a0]
    for _ in range(3):
        prev = mips[-1]
        nh, nw = prev.shape[0] // 2, prev.shape[1] // 2
        if nh < 16 or nw < 16:
            break
        mips.append(prev[:nh * 2, :nw * 2].reshape(nh, 2, nw, 2).mean(axis=(1, 3)))

    def _slot_cov(mip_arr, scale, cutoff):
        covs = []
        for sn in target_slots:
            if sn not in boxes:
                continue
            x0, y0, x1, y1, g = boxes[sn]
            sx0, sy0 = (x0 + g) // scale, (y0 + g) // scale
            sx1, sy1 = max(sx0 + 1, (x1 - g) // scale), max(sy0 + 1, (y1 - g) // scale)
            patch = mip_arr[sy0:sy1, sx0:sx1]
            if patch.size > 0:
                covs.append(float(np.mean(patch >= cutoff)))
        return float(np.mean(covs)) if covs else 0.5

    best_cut = 0.36
    best_err = 1e9
    best_drifts = []
    for cut in np.linspace(0.25, 0.46, 22):
        c0 = _slot_cov(mips[0], 1, float(cut))
        drifts = [abs(_slot_cov(mips[k], 1 << k, float(cut)) - c0) for k in range(1, len(mips))]
        # Penalize drift while also preferring reasonable mid-range cutoffs around 0.34..0.40
        err = (float(np.mean(drifts)) if drifts else 0.0) + 0.08 * abs(float(cut) - 0.35)
        if err < best_err:
            best_err = err
            best_cut = float(cut)
            best_drifts = drifts
    return round(best_cut, 3), {
        "max_mip_drift_pct": round(100.0 * (max(best_drifts) if best_drifts else 0.0), 2),
        "mip_drifts_pct": [round(100.0 * d, 2) for d in best_drifts],
    }


def _encode_shifted_normal(nx_cyl, tan_sin, id_hash, shift_deg, *, k_cyl=0.68, jitter_deg=2.2):
    """Build OpenGL +Y tangent-space normal map with longitudinal Marschner lobe tilt + per-strand breakup."""
    # Strand direction along V (root top -> tip bottom = -Y in texture coords), perpendicular along +X.
    sin_p = np.clip(tan_sin, -0.95, 0.95)
    cos_p = np.sqrt(np.maximum(0.05, 1.0 - sin_p * sin_p))
    # Perpendicular vector p = (cos_p, -sin_p), tangent direction d = (sin_p, cos_p)
    ko = np.clip(k_cyl * nx_cyl, -0.88, 0.88)
    nz = np.sqrt(np.maximum(0.08, 1.0 - ko * ko))
    nx = ko * cos_p
    ny = -ko * sin_p

    # Longitudinal cuticle shift + discrete per-strand jitter breaks continuous specular rings!
    ang = np.deg2rad(float(shift_deg) + (id_hash - 0.5) * 2.0 * float(jitter_deg))
    t_shift = np.tan(ang)
    nx = nx + t_shift * sin_p
    ny = ny + t_shift * cos_p
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-12)
    out = np.empty((*nx.shape, 3), dtype=np.float32)
    out[:, :, 0] = np.clip(nx * inv_len * 0.5 + 0.5, 0.0, 1.0)
    out[:, :, 1] = np.clip(ny * inv_len * 0.5 + 0.5, 0.0, 1.0)
    out[:, :, 2] = np.clip(nz * inv_len * 0.5 + 0.5, 0.0, 1.0)
    return out


def encode_hair_card_atlas(raw_atlas, color_cfg=None, *, dilate_passes=2):
    """Resolve raw strand buffers + color recipe into export-ready packed maps & calibrated ``alphaCutoff``.

    Caches color-independent maps (normals, ORM, flow, cutoff) on ``raw_atlas`` so interactive color
    re-encoding runs in milliseconds without rebuilding normals or calibrating mips again!
    """
    from .hair_card_studio_presets import COLOR_PALETTES

    raw_cfg = dict(color_cfg or {})
    pkey = str(raw_cfg.get("preset") or "").upper()
    cfg = dict(COLOR_PALETTES[pkey]) if pkey in COLOR_PALETTES else {}
    for k, v in raw_cfg.items():
        if v is not None:
            cfg[k] = v
    root_rgb, mid_rgb, tip_rgb = resolve_hair_palette_linear(cfg)
    variation = float(np.clip(cfg.get("variation", 0.12), 0.0, 0.35))
    streaks_pct = float(np.clip(cfg.get("streaks_pct", 0.08), 0.0, 0.60))
    streaks_shift = float(np.clip(cfg.get("streaks_shift", 0.18), -0.5, 0.5))
    grey_pct = float(np.clip(cfg.get("grey_pct", 0.0), 0.0, 1.0))

    alpha = raw_atlas["alpha"]
    shade = raw_atlas["shade"]
    nx = raw_atlas["nx"]
    tan_sin = raw_atlas["tan_sin"]
    depth = raw_atlas["depth"]
    root_s = raw_atlas["root_s"]
    sid = raw_atlas["strand_id"]
    boxes = raw_atlas["boxes"]
    h, w = alpha.shape

    # Cache color-independent hashes, dual-lobe normals, ORM, flow & mip cutoff inside raw_atlas!
    cached_static = raw_atlas.get("_static_maps")
    if cached_static is None:
        h1 = ((sid.astype(np.int64) * 374761393) ^ (sid.astype(np.int64) >> 13)) * 1274126177
        id_hash = (((h1 ^ (h1 >> 16)) & 0xFFFF).astype(np.float32) / 65535.0)
        h2 = ((sid.astype(np.int64) * 668265263 + 17) ^ (sid.astype(np.int64) >> 11)) * 1274126177
        id_hash2 = (((h2 ^ (h2 >> 16)) & 0xFFFF).astype(np.float32) / 65535.0)

        n_sec = _encode_shifted_normal(nx, tan_sin, id_hash, shift_deg=-6.0, k_cyl=0.66, jitter_deg=2.4)
        n_coat = _encode_shifted_normal(nx, tan_sin, id_hash, shift_deg=4.0, k_cyl=0.58, jitter_deg=1.8)
        dil_n1 = np.tile(np.array([0.5, 0.5, 1.0], dtype=np.float32), (h, w, 1))
        dil_n2 = dil_n1.copy()
        slot_cov = {}
        for sn, (x0, y0, x1, y1, g) in boxes.items():
            a_sub = alpha[y0:y1, x0:x1]
            for dst, src in ((dil_n1, n_sec), (dil_n2, n_coat)):
                ns = _dilate_island_pull_push(src[y0:y1, x0:x1], a_sub, passes=1)
                nv = ns * 2.0 - 1.0
                nlen = np.sqrt(np.sum(nv * nv, axis=2, keepdims=True) + 1e-12)
                dst[y0:y1, x0:x1] = np.clip((nv / nlen) * 0.5 + 0.5, 0.0, 1.0)
            inner = a_sub[g:max(g + 1, a_sub.shape[0] - g), g:max(g + 1, a_sub.shape[1] - g)]
            slot_cov[sn] = round(float(np.mean(inner >= 0.35)), 3) if inner.size else 0.0

        orm = np.zeros((h, w, 3), dtype=np.float32)
        orm[:, :, 0] = np.clip(np.where(alpha > 0.05, 0.72 + 0.28 * depth, 0.85), 0.45, 1.0)
        orm[:, :, 1] = np.clip(0.44 + 0.14 * root_s + (id_hash - 0.5) * 0.12, 0.28, 0.78)
        cos_p = np.sqrt(np.maximum(0.05, 1.0 - tan_sin * tan_sin))
        flow = np.zeros((h, w, 3), dtype=np.float32)
        flow[:, :, 0] = np.clip(tan_sin * 0.5 + 0.5, 0.0, 1.0)
        flow[:, :, 1] = np.clip((-cos_p) * 0.5 + 0.5, 0.0, 1.0)
        flow[:, :, 2] = id_hash
        cutoff, mip_stats = calibrate_mip_alpha_cutoff(alpha, boxes)
        cached_static = {
            "id_hash": id_hash, "id_hash2": id_hash2,
            "normal_rgb": dil_n1, "normal_coat_rgb": dil_n2,
            "orm_rgb": orm, "flow_rgb": flow,
            "alpha_cutoff": cutoff, "mip_stats": mip_stats, "slot_coverage": slot_cov,
        }
        raw_atlas["_static_maps"] = cached_static

    id_hash = cached_static["id_hash"]
    id_hash2 = cached_static["id_hash2"]

    # Root -> mid -> tip pigment gradient + per-strand melanin variation, streaks & grey hairs.
    t_lo = np.clip(root_s / 0.45, 0.0, 1.0)[:, :, None]
    t_hi = np.clip((root_s - 0.45) / 0.55, 0.0, 1.0)[:, :, None]
    col_lin = root_rgb[None, None, :] * (1.0 - t_lo) + mid_rgb[None, None, :] * t_lo
    col_lin = col_lin * (1.0 - t_hi) + tip_rgb[None, None, :] * t_hi
    val_jit = 1.0 + (id_hash - 0.5) * (2.0 * variation)
    col_lin = col_lin * (val_jit * np.clip(shade, 0.35, 1.25))[:, :, None]
    if streaks_pct > 1e-3:
        is_streak = (sid > 0) & (id_hash2 < streaks_pct)
        col_lin = np.where(is_streak[:, :, None], col_lin * (1.0 + streaks_shift * 1.4), col_lin)
    if 0.02 < grey_pct < 0.80:
        is_grey = (sid > 0) & (id_hash2 > (1.0 - grey_pct * 0.65))
        silver = np.array([0.56, 0.58, 0.62], dtype=np.float32)
        col_lin = np.where(is_grey[:, :, None], 0.25 * col_lin + 0.75 * silver[None, None, :], col_lin)
    col_lin = np.clip(col_lin, 0.004, 1.0)

    dil_rgb = np.zeros_like(col_lin)
    for _sn, (x0, y0, x1, y1, _g) in boxes.items():
        dil_rgb[y0:y1, x0:x1] = _dilate_island_pull_push(col_lin[y0:y1, x0:x1], alpha[y0:y1, x0:x1], passes=dilate_passes)

    bc_srgb = np.empty((h, w, 4), dtype=np.float32)
    bc_srgb[:, :, :3] = linear_to_srgb(dil_rgb)
    bc_srgb[:, :, 3] = np.clip(alpha, 0.0, 1.0)

    return {
        "resolution": int(raw_atlas["resolution"]),
        "geo_hash": raw_atlas["geo_hash"],
        "basecolor_srgb_rgba": bc_srgb,
        "normal_rgb": cached_static["normal_rgb"],
        "normal_coat_rgb": cached_static["normal_coat_rgb"],
        "orm_rgb": cached_static["orm_rgb"],
        "flow_rgb": cached_static["flow_rgb"],
        "alpha_cutoff": cached_static["alpha_cutoff"],
        "mip_stats": cached_static["mip_stats"],
        "slot_coverage": cached_static["slot_coverage"],
        "boxes": boxes,
    }


def bake_hair_card_atlas(resolution=1024, seed=19, color_cfg=None, *, cached_raw=None):
    """One-call convenience baker (reuses ``cached_raw`` when resolution & seed match!)."""
    if (
        cached_raw is not None
        and int(cached_raw.get("resolution", 0)) == int(resolution)
        and int(cached_raw.get("seed", -1)) == int(seed)
    ):
        raw = cached_raw
    else:
        raw = rasterize_atlas_raw(resolution=resolution, seed=seed)
    encoded = encode_hair_card_atlas(raw, color_cfg=color_cfg)
    return encoded, raw
