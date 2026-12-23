# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Analytical Multi-Strip Hair-Card Strand Rasterizer (zero bpy).

Generates 12 semantic hair-card texture slots packed into a 32-column layout with per-entry
island gutters (zero cross-entry mip bleed) by rasterizing miniature procedural grooms of
clump-correlated individual fibers (never stretched Perlin noise):
- DENSE_A/B, MID_A/B, SPARSE_A/B, WISPY (full-height V in [0, 1])
- CURL_A/B (V in [0.50, 1.0]), BABY_A/B (V in [0.25, 0.50]), STUBBLE fade ramp (V in [0.0, 0.25]).
"""

import hashlib
import json
import math

import numpy as np

# Normalized UV layout in 32-column grid. Root is at v=1 (top), tip at v=0 (bottom)
# except STUBBLE where v=0 is bare skin fade and v=1 (top of slot) is dense buzz.
# Each entry: (col0, col1, v0, v1, cfg_dict)
ATLAS_ENTRIES = {
    "DENSE_A":  (0,  5,  0.00, 1.00, {"front": 68, "back": 46, "w_front": 2.6, "w_back": 10.5, "clumps": 4, "wave": 0.045, "freq": 1.3, "taper_start": 0.68, "root_fade": 0.06}),
    "DENSE_B":  (5,  10, 0.00, 1.00, {"front": 64, "back": 44, "w_front": 2.6, "w_back": 10.2, "clumps": 5, "wave": 0.060, "freq": 1.7, "taper_start": 0.66, "root_fade": 0.06}),
    "MID_A":    (10, 14, 0.00, 1.00, {"front": 46, "back": 22, "w_front": 2.5, "w_back": 6.6,  "clumps": 3, "wave": 0.065, "freq": 1.6, "taper_start": 0.60, "root_fade": 0.08}),
    "MID_B":    (14, 18, 0.00, 1.00, {"front": 44, "back": 20, "w_front": 2.5, "w_back": 6.4,  "clumps": 4, "wave": 0.085, "freq": 2.1, "taper_start": 0.58, "root_fade": 0.08}),
    "SPARSE_A": (18, 21, 0.00, 1.00, {"front": 24, "back": 8,  "w_front": 2.3, "w_back": 4.8,  "clumps": 3, "wave": 0.075, "freq": 1.8, "taper_start": 0.52, "root_fade": 0.10}),
    "SPARSE_B": (21, 24, 0.00, 1.00, {"front": 22, "back": 6,  "w_front": 2.3, "w_back": 4.6,  "clumps": 2, "wave": 0.095, "freq": 2.2, "taper_start": 0.50, "root_fade": 0.10}),
    "WISPY":    (24, 26, 0.00, 1.00, {"front": 10, "back": 0,  "w_front": 2.1, "w_back": 0.0,  "clumps": 2, "wave": 0.140, "freq": 2.4, "taper_start": 0.44, "root_fade": 0.12}),
    "CURL_A":   (26, 29, 0.50, 1.00, {"front": 40, "back": 22, "w_front": 2.6, "w_back": 7.4,  "clumps": 3, "wave": 0.210, "freq": 3.4, "taper_start": 0.64, "root_fade": 0.07, "curly": True}),
    "CURL_B":   (29, 32, 0.50, 1.00, {"front": 38, "back": 20, "w_front": 2.6, "w_back": 7.2,  "clumps": 4, "wave": 0.240, "freq": 3.9, "taper_start": 0.62, "root_fade": 0.07, "curly": True}),
    "BABY_A":   (26, 29, 0.25, 0.50, {"front": 24, "back": 4,  "w_front": 2.0, "w_back": 3.8,  "clumps": 3, "wave": 0.110, "freq": 1.4, "taper_start": 0.42, "root_fade": 0.14}),
    "BABY_B":   (29, 32, 0.25, 0.50, {"front": 28, "back": 6,  "w_front": 2.1, "w_back": 4.2,  "clumps": 4, "wave": 0.140, "freq": 1.9, "taper_start": 0.45, "root_fade": 0.12}),
    "STUBBLE":  (26, 32, 0.00, 0.25, {"stubble": True}),
}


def atlas_gutter_px(resolution):
    """Per-entry gutter in pixels (scales proportionally so mips 0..3 never bleed across slots)."""
    return max(3, int(round(8.0 * float(resolution) / 2048.0)))


def slot_pixel_box(slot_name, resolution):
    """Return ``(x0, y0, x1, y1, gutter)`` pixel bounds (y=0 bottom, y=H top) for ``slot_name``."""
    key = str(slot_name or "MID_A").upper()
    if key == "MIX":
        key = "MID_A"
    c0, c1, v0, v1, _cfg = ATLAS_ENTRIES[key]
    res = int(resolution)
    x0 = int(round(res * c0 / 32.0))
    x1 = int(round(res * c1 / 32.0))
    y0 = int(round(res * v0))
    y1 = int(round(res * v1))
    g = min(atlas_gutter_px(res), max(2, (x1 - x0) // 8), max(2, (y1 - y0) // 8))
    return x0, y0, x1, y1, g


def slot_uv_rect(slot_name, resolution=1024):
    """Return safe inner UV rect ``(u0, v0, u1, v1)`` strictly inside the entry's gutter."""
    x0, y0, x1, y1, g = slot_pixel_box(slot_name, resolution)
    inv = 1.0 / float(resolution)
    return (x0 + g) * inv, (y0 + g) * inv, (x1 - g) * inv, (y1 - g) * inv


def atlas_geometry_hash(resolution=1024, seed=19):
    """Deterministic cache key for raw rasterized strand buffers (independent of hair color!)."""
    payload = json.dumps({"v": 1, "res": int(resolution), "seed": int(seed)}, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _splat_strand(acc, ident, sid, rows, xc, hw, slope, depth_val, shade_tint, root_s, width):
    """Vectorized analytic anti-aliased single-strand painter's splat into strip buffer ``acc``.

    ``acc`` has shape ``(H_strip * W_strip, 6)`` storing premultiplied:
    ``[alpha, shade_tint*a, normal_x*a, tangent_sin*a, depth*a, root_s*a]``.
    Every pixel within a single strand row is unique, so vectorized scatter-update is exact.
    """
    if len(rows) == 0:
        return
    inv_cos = np.sqrt(1.0 + slope * slope)
    cos_a = 1.0 / inv_cos
    sin_a = slope * cos_a
    # Footprints stay tightly bounded inside the guttered usable band.
    max_half = float(np.max(hw * inv_cos))
    f_w = max(3, min(width - 1, int(math.ceil(2.0 * max_half)) + 3))
    offsets = np.arange(f_w, dtype=np.int32)[None, :]
    px_base = np.floor(xc - 0.5 * f_w).astype(np.int32)[:, None]
    px = px_base + offsets
    valid = (px >= 0) & (px < width)
    px_safe = np.clip(px, 0, width - 1)

    d_perp = (px.astype(np.float32) + 0.5 - xc[:, None]) * cos_a[:, None]
    hw_col = np.maximum(hw[:, None], 0.55)
    cov = np.clip(hw_col - np.abs(d_perp) + 0.5, 0.0, 1.0) * valid.astype(np.float32)
    # Soft cylindrical normal coordinate across strand width o in [-1, 1]
    o_cyl = np.clip(d_perp / np.maximum(hw_col, 0.65), -1.0, 1.0)
    # Subtle cylindrical ridge darkening toward each fiber's side edge
    cyl_shade = shade_tint[:, None] * (0.82 + 0.24 * np.sqrt(np.maximum(0.0, 1.0 - 0.75 * o_cyl * o_cyl)))

    # Compose front-over-back into premultiplied strip accumulator in a single vectorized write.
    idx = (rows[:, None] * width + px_safe).ravel()
    cov_f = cov.ravel()
    nz = cov_f > 1e-4
    if not np.any(nz):
        return
    idx_nz = idx[nz]
    c_nz = cov_f[nz]
    r_idx = np.repeat(np.arange(len(rows), dtype=np.int32), f_w)[nz]

    src = np.empty((len(idx_nz), 6), dtype=np.float32)
    src[:, 0] = c_nz
    src[:, 1] = cyl_shade.ravel()[nz] * c_nz
    src[:, 2] = o_cyl.ravel()[nz] * c_nz
    src[:, 3] = sin_a[r_idx] * c_nz
    src[:, 4] = depth_val[r_idx] * c_nz
    src[:, 5] = root_s[r_idx] * c_nz
    acc[idx_nz] = src + acc[idx_nz] * (1.0 - c_nz)[:, None]

    # Non-blended discrete strand ID for sharp per-fiber melanin/highlight jitter.
    dom = c_nz > 0.45
    if np.any(dom):
        ident[idx_nz[dom]] = sid


def _rasterize_strand_slot(w_strip, h_strip, gutter, cfg, rng, sid_start):
    """Rasterize one clump-correlated miniature procedural groom into a strip buffer."""
    acc = np.zeros((h_strip * w_strip, 6), dtype=np.float32)
    ident = np.zeros(h_strip * w_strip, dtype=np.int32)
    scale = float(h_strip) / 2048.0 if h_strip > 256 else float(h_strip) / 1024.0
    # Use full-atlas scale based on vertical span so fiber thickness stays consistent across half-height slots.
    res_scale = max(0.25, float(w_strip) / 160.0)
    usable_x0 = float(gutter) + 1.5
    usable_x1 = float(w_strip - gutter) - 1.5
    usable_w = max(4.0, usable_x1 - usable_x0)
    usable_y0 = int(gutter)
    usable_y1 = max(usable_y0 + 2, h_strip - int(gutter))
    h_use = usable_y1 - usable_y0

    # s=0 at top (root, y = usable_y1 - 1) -> s=1 at bottom (tip, y = usable_y0)
    rows_all = np.arange(usable_y1 - 1, usable_y0 - 1, -1, dtype=np.int32)
    s_all = np.linspace(0.0, 1.0, h_use, dtype=np.float32)

    n_clumps = max(1, int(cfg.get("clumps", 3)))
    wave_base = float(cfg.get("wave", 0.06)) * usable_w
    freq_base = float(cfg.get("freq", 1.6)) * 2.0 * math.pi
    taper_start = float(cfg.get("taper_start", 0.60))
    root_fade = float(cfg.get("root_fade", 0.08))
    is_curly = bool(cfg.get("curly", False))

    # Build correlated parent clump centerlines so fibers flow in natural locks with negative spaces.
    clump_centers = np.linspace(0.16, 0.84, n_clumps, dtype=np.float32)
    clump_centers += rng.uniform(-0.06, 0.06, size=n_clumps).astype(np.float32)
    clump_phases = rng.uniform(0.0, 2.0 * math.pi, size=n_clumps).astype(np.float32)
    clump_amps = wave_base * rng.uniform(0.65, 1.35, size=n_clumps).astype(np.float32)
    clump_freqs = freq_base * rng.uniform(0.82, 1.18, size=n_clumps).astype(np.float32)
    clump_spreads = (usable_w / max(1.6, float(n_clumps) * 0.95)) * rng.uniform(0.42, 0.72, size=n_clumps).astype(np.float32)

    n_back = int(cfg.get("back", 0))
    n_front = int(cfg.get("front", 24))
    w_back_px = float(cfg.get("w_back", 5.0)) * res_scale
    w_front_px = float(cfg.get("w_front", 2.2)) * res_scale
    total = n_back + n_front
    sid = int(sid_start)

    for k in range(total):
        is_back = k < n_back
        layer_t = (k / float(max(1, total - 1)))
        ci = int(rng.integers(0, n_clumps))
        # Staggered root emergence and tip termination (critical for natural feathered ends!).
        s0 = float(rng.uniform(0.0, root_fade * (1.5 if not is_back else 0.9)))
        s1 = float(rng.uniform(taper_start, 1.0)) if not is_back else float(rng.uniform(taper_start + 0.06, 0.98))
        mask = (s_all >= s0) & (s_all <= s1)
        if np.count_nonzero(mask) < 3:
            continue
        rows = rows_all[mask]
        s = s_all[mask]
        u_local = (s - s0) / max(1e-4, s1 - s0)

        # Clump envelope widens slightly mid-lock and tapers smoothly toward lock tip.
        env = (0.72 + 0.36 * np.sin(math.pi * s)) * (1.0 - 0.62 * (s ** 1.75))
        r_i = float(rng.normal(0.0, 0.48))
        r_i = max(-1.25, min(1.25, r_i))
        # 15-25% phase/amplitude decorrelation inside each clump.
        ph = float(clump_phases[ci]) + float(rng.uniform(-0.45, 0.45))
        amp = float(clump_amps[ci]) * float(rng.uniform(0.78, 1.25))
        frq = float(clump_freqs[ci]) * float(rng.uniform(0.90, 1.12))
        c_x = usable_x0 + float(clump_centers[ci]) * usable_w
        # Correlated clump centerline + strand offset + local wave + band-limited irregularity
        wave_env = (0.25 + 0.75 * (s ** 0.85)) if is_curly else (s ** 1.15)
        irr_ph = float(rng.uniform(0.0, 2.0 * math.pi))
        irr_amp = (0.04 if not is_curly else 0.07) * usable_w * float(rng.uniform(0.4, 1.2))
        xc = (
            c_x
            + r_i * float(clump_spreads[ci]) * env
            + amp * wave_env * np.sin(frq * s + ph)
            + irr_amp * np.sin(frq * 0.55 * s + irr_ph) * s
        )
        # Keep strand centers cleanly inside usable band without hard wall clipping artifacts.
        margin = max(2.0, 0.55 * (w_back_px if is_back else w_front_px))
        xc = np.clip(xc, usable_x0 + margin, usable_x1 - margin)

        # Analytic-style finite-difference slope dx/dy along the rasterized curve.
        dx = np.empty_like(xc)
        dx[1:-1] = 0.5 * (xc[2:] - xc[:-2])
        dx[0] = xc[1] - xc[0]
        dx[-1] = xc[-1] - xc[-2]
        slope = np.clip(dx, -2.5, 2.5)

        # Physical fiber radius taper (≥1.5 texels wide mid-shaft at 2K so mips don't dissolve).
        base_hw = (w_back_px if is_back else w_front_px) * 0.5 * float(rng.uniform(0.76, 1.28))
        min_hw = 0.72 if not is_back else 1.10
        tip_taper = np.clip(1.0 - np.maximum(0.0, (u_local - 0.58) / 0.42) ** 1.4, 0.18, 1.0)
        root_taper = np.clip(u_local / 0.08, 0.45, 1.0)
        hw = np.maximum(min_hw, base_hw * tip_taper * root_taper)

        # Back strands are darker (interior occlusion); front strands carry richer depth & value jitter.
        depth_v = np.full_like(s, 0.22 + 0.30 * layer_t if is_back else 0.52 + 0.48 * layer_t)
        if is_curly:
            # Bake subtle loop self-shadowing along curl wave troughs.
            loop_ao = 0.74 + 0.26 * np.cos(frq * s + ph)
            depth_v = np.clip(depth_v * loop_ao, 0.12, 1.0)
        jitter = float(rng.uniform(0.84, 1.16)) if not is_back else float(rng.uniform(0.58, 0.78))
        shade = np.clip((0.76 + 0.24 * depth_v) * jitter, 0.25, 1.25)

        sid += 1
        _splat_strand(acc, ident, sid, rows, xc, hw, slope, depth_v, shade, s, w_strip)

    return acc.reshape(h_strip, w_strip, 6), ident.reshape(h_strip, w_strip), sid


def _rasterize_stubble_slot(w_strip, h_strip, gutter, rng, sid_start):
    """Rasterize the STUBBLE fade-ramp tile: v=0 (bottom) bare skin -> v=1 (top) dense dark buzz."""
    acc = np.zeros((h_strip * w_strip, 6), dtype=np.float32)
    ident = np.zeros(h_strip * w_strip, dtype=np.int32)
    usable_x0, usable_x1 = float(gutter), float(w_strip - gutter)
    usable_y0, usable_y1 = int(gutter), max(int(gutter) + 2, h_strip - int(gutter))
    h_use = usable_y1 - usable_y0
    w_use = max(4.0, usable_x1 - usable_x0)
    res_scale = max(0.25, float(w_strip) / 240.0)

    # Smooth continuous buzz underlay ramping in the upper 70% so high-density zone is solid opaque.
    yy = np.arange(h_strip, dtype=np.float32)[:, None]
    v_norm = np.clip((yy - usable_y0) / max(1.0, float(h_use - 1)), 0.0, 1.0)
    # Soft organic noise along the fade ramp so transition never looks like a ruler line.
    xx = np.linspace(0.0, 1.0, w_strip, dtype=np.float32)[None, :]
    noise_edge = 0.05 * np.sin(xx * 6.0 * math.pi + 0.7) + 0.03 * np.sin(xx * 14.0 * math.pi + 2.1)
    ramp = np.clip((v_norm + noise_edge - 0.14) / 0.68, 0.0, 1.0)
    base_a = (ramp * ramp * (3.0 - 2.0 * ramp)) * 0.96
    # Mask strictly inside gutter box.
    in_box = (yy >= usable_y0) & (yy < usable_y1) & (np.arange(w_strip)[None, :] >= gutter) & (np.arange(w_strip)[None, :] < w_strip - gutter)
    base_a = np.where(in_box, base_a, 0.0).astype(np.float32)

    acc_2d = acc.reshape(h_strip, w_strip, 6)
    acc_2d[:, :, 0] = base_a
    acc_2d[:, :, 1] = base_a * (0.58 + 0.24 * v_norm)
    acc_2d[:, :, 4] = base_a * (0.28 + 0.30 * v_norm)
    acc_2d[:, :, 5] = base_a * (1.0 - v_norm)

    # Overlay hundreds of crisp micro-hairs whose density & length grow monotonically from v=0 -> v=1!
    n_micro = int(round(320 * max(0.5, res_scale)))
    sid = int(sid_start)
    for _ in range(n_micro):
        # Concentrate micro-hairs smoothly from sparse dots near bottom to dense short hairs near top.
        u_v = float(rng.random() ** 0.62)
        yc0 = usable_y0 + int(u_v * max(1, h_use - 4))
        hlen = max(2, int(round((2.5 + 14.0 * u_v) * res_scale)))
        yc1 = min(usable_y1 - 1, yc0 + hlen)
        if yc1 <= yc0:
            continue
        rows = np.arange(yc0, yc1 + 1, dtype=np.int32)
        t_loc = np.linspace(0.0, 1.0, len(rows), dtype=np.float32)
        x0 = usable_x0 + 2.0 + float(rng.random()) * max(1.0, w_use - 4.0)
        tilt = float(rng.uniform(-0.35, 0.35)) * hlen
        xc = np.clip(x0 + tilt * t_loc, usable_x0 + 1.5, usable_x1 - 1.5)
        slope = np.full_like(t_loc, tilt / max(1.0, float(hlen)))
        hw = np.maximum(0.65, (1.1 + 0.7 * u_v) * res_scale * (1.0 - 0.55 * t_loc))
        depth_v = np.full_like(t_loc, 0.45 + 0.45 * u_v)
        shade = np.full_like(t_loc, float(rng.uniform(0.68, 1.05)))
        sid += 1
        _splat_strand(acc, ident, sid, rows, xc, hw, slope, depth_v, shade, 1.0 - u_v * (1.0 - 0.4 * t_loc), w_strip)

    return acc.reshape(h_strip, w_strip, 6), ident.reshape(h_strip, w_strip), sid


def rasterize_atlas_raw(resolution=1024, seed=19):
    """Rasterize all 12 hair-card atlas slots into raw premultiplied channel buffers.

    Returns a dict holding compact full-atlas arrays:
    - ``alpha`` (H, W) float32 in [0, 1]
    - ``shade`` (H, W) float32 straight fiber luminance/depth modulation
    - ``nx`` (H, W) float32 straight cylindrical cross-strand normal X in [-1, 1]
    - ``tan_sin`` (H, W) float32 straight strand slope sin(phi) in [-1, 1]
    - ``depth`` (H, W) float32 straight layer depth [0, 1]
    - ``root_s`` (H, W) float32 straight root-to-tip coord [0, 1] (0=root, 1=tip)
    - ``strand_id`` (H, W) int32 non-blended discrete fiber ID
    - ``boxes`` dict mapping ``slot -> (x0, y0, x1, y1, gutter)``
    """
    res = int(resolution)
    rng = np.random.default_rng(int(seed) + 7919)
    alpha = np.zeros((res, res), dtype=np.float32)
    shade = np.zeros((res, res), dtype=np.float32)
    nx = np.zeros((res, res), dtype=np.float32)
    tan_sin = np.zeros((res, res), dtype=np.float32)
    depth = np.zeros((res, res), dtype=np.float32)
    root_s = np.zeros((res, res), dtype=np.float32)
    strand_id = np.zeros((res, res), dtype=np.int32)
    boxes = {}
    sid = 1

    for slot_name, (_c0, _c1, _v0, _v1, cfg) in ATLAS_ENTRIES.items():
        x0, y0, x1, y1, g = slot_pixel_box(slot_name, res)
        boxes[slot_name] = (x0, y0, x1, y1, g)
        w_s, h_s = x1 - x0, y1 - y0
        if cfg.get("stubble"):
            buf, ids, sid = _rasterize_stubble_slot(w_s, h_s, g, rng, sid)
        else:
            buf, ids, sid = _rasterize_strand_slot(w_s, h_s, g, cfg, rng, sid)

        a = np.clip(buf[:, :, 0], 0.0, 1.0)
        inv_a = np.where(a > 1e-4, 1.0 / np.maximum(a, 1e-4), 0.0)
        alpha[y0:y1, x0:x1] = a
        shade[y0:y1, x0:x1] = buf[:, :, 1] * inv_a
        nx[y0:y1, x0:x1] = np.clip(buf[:, :, 2] * inv_a, -1.0, 1.0)
        tan_sin[y0:y1, x0:x1] = np.clip(buf[:, :, 3] * inv_a, -0.98, 0.98)
        depth[y0:y1, x0:x1] = np.clip(buf[:, :, 4] * inv_a, 0.0, 1.0)
        root_s[y0:y1, x0:x1] = np.clip(buf[:, :, 5] * inv_a, 0.0, 1.0)
        strand_id[y0:y1, x0:x1] = ids

    return {
        "resolution": res,
        "seed": int(seed),
        "geo_hash": atlas_geometry_hash(res, seed),
        "alpha": alpha,
        "shade": shade,
        "nx": nx,
        "tan_sin": tan_sin,
        "depth": depth,
        "root_s": root_s,
        "strand_id": strand_id,
        "boxes": boxes,
    }
