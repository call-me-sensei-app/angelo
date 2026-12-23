# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python & lazy-NumPy UV grid and Live Ring math helpers for Hair HM Studio (NO_NUMPY_OK at import)."""

import math

from .hair_hm_spec import normalize_ring_layer
from .hair_texture_v2_math import _value_noise_1d


def _np():
    import numpy as np
    return np


def _build_local_uv_grids(np, w, h, strand_boxes):
    u_grid = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    v_grid = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    local_u = np.broadcast_to(u_grid, (h, w)).copy()
    local_v = np.broadcast_to(v_grid, (h, w)).copy()
    strand_seed = np.zeros((h, w), dtype=np.float32)
    chart_mask = np.ones((h, w), dtype=np.float32)
    if strand_boxes:
        chart_mask.fill(0.0)
        for idx, (_sid, (u0, v0, u1, v1)) in enumerate(strand_boxes.items()):
            x0 = max(0, min(w - 1, int(math.floor(u0 * w))))
            x1 = max(x0 + 1, min(w, int(math.ceil(u1 * w))))
            y0 = max(0, min(h - 1, int(math.floor(v0 * h))))
            y1 = max(y0 + 1, min(h, int(math.ceil(v1 * h))))
            local_u[y0:y1, x0:x1] = np.linspace(0.0, 1.0, x1 - x0, dtype=np.float32)[None, :]
            local_v[y0:y1, x0:x1] = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)[:, None]
            strand_seed[y0:y1, x0:x1] = float(idx * 17.13)
            chart_mask[y0:y1, x0:x1] = 1.0
    return local_u, local_v, strand_seed, chart_mask


def _resample_rgba(np, src_rgba, target_h, target_w):
    """Bilinearly resample ``(sh, sw, 4)`` float32 RGBA to ``(target_h, target_w, 4)``."""
    sh, sw = src_rgba.shape[0], src_rgba.shape[1]
    if sh == target_h and sw == target_w:
        return np.asarray(src_rgba, dtype=np.float32)
    ys = np.linspace(0.0, sh - 1, target_h, dtype=np.float32)[:, None]
    xs = np.linspace(0.0, sw - 1, target_w, dtype=np.float32)[None, :]
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, sh - 1)
    x1 = np.minimum(x0 + 1, sw - 1)
    fy = (ys - y0)[..., None]
    fx = (xs - x0)[..., None]
    c00 = src_rgba[y0, x0]
    c10 = src_rgba[y0, x1]
    c01 = src_rgba[y1, x0]
    c11 = src_rgba[y1, x1]
    return np.clip(
        (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy,
        0.0,
        1.0,
    ).astype(np.float32)


def _triangle_wave(np, phase):
    """Unit triangle wave in [-1, 1] with period 1.0."""
    frac = phase - np.floor(phase)
    return 1.0 - 4.0 * np.abs(frac - 0.5)


def evaluate_ring_layer(width, height, layer_cfg, *, strand_boxes=None, seed=7):
    """Evaluate one Live Ring layer into a float32 ``(H, W)`` intensity mask in ``[0, 2]``."""
    np = _np()
    cfg = normalize_ring_layer(layer_cfg)
    w, h = int(width), int(height)
    if not cfg["visible"] or cfg["intensity"] <= 1e-5:
        return np.zeros((h, w), dtype=np.float32)

    local_u, local_v, strand_seed, _chart_mask = _build_local_uv_grids(np, w, h, strand_boxes)
    # Global U keeps a cohesive horizontal wrap across strands while local_u adds per-strand teeth
    global_u = np.broadcast_to(np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :], (h, w))

    shape = cfg["shape"]
    band_v = float(cfg["band_v"])
    thick = max(0.02, float(cfg["thickness"]))
    wave_amp = float(cfg["wave"])
    rnd = float(cfg["round_angle"])
    jagged = float(cfg["jagged"])
    sections = float(cfg["sections"])
    top_len = float(cfg["top_length"])
    bot_len = float(cfg["bottom_length"])
    sharp = float(cfg["sharpness"])
    fade_top = float(cfg["fade_top"])
    fade_bot = float(cfg["fade_bottom"])
    tip_taper = float(cfg["tip_taper"])
    intensity = float(cfg["intensity"])

    # Macro horizontal wave undulation across head
    macro_wave = np.sin(global_u * (2.0 * math.pi * 2.0) + float(seed) * 0.7) * (wave_amp * 0.085)

    # Shape-specific tooth displacement & asymmetric top/bottom profile
    u_sec = global_u * sections + strand_seed * 0.07
    tri = _triangle_wave(np, u_sec)
    sine = np.sin(u_sec * (2.0 * math.pi))
    tooth = tri * (1.0 - rnd) + sine * rnd

    # Fine anime comb-tooth serration along U
    comb_n = (_value_noise_1d(np, (local_u + strand_seed * 0.11) * max(8.0, sections * 2.6), int(seed) + 83) - 0.5) * 2.0
    fine_jagged = comb_n * (jagged * thick * 0.55)

    if shape == "ZIGZAG":
        center_v = band_v + macro_wave + tooth * (thick * 0.52 * (0.45 + 0.55 * jagged)) + fine_jagged
        half_top = np.maximum(0.008, thick * (0.28 + 0.68 * top_len) * (0.72 + 0.28 * np.maximum(0.0, tooth)))
        half_bot = np.maximum(0.008, thick * (0.28 + 0.68 * bot_len) * (0.72 + 0.28 * np.maximum(0.0, -tooth)))
        dv = local_v - center_v
        norm_d = np.where(dv < 0.0, (-dv) / half_top, dv / half_bot)
    elif shape == "WAVE":
        w_off = (0.65 * sine + 0.35 * np.sin(u_sec * 4.0 * math.pi + 0.9)) * (thick * (0.35 + 0.55 * wave_amp))
        center_v = band_v + macro_wave + w_off + fine_jagged * 0.65
        half_top = max(0.008, thick * (0.32 + 0.60 * top_len))
        half_bot = max(0.008, thick * (0.32 + 0.60 * bot_len))
        dv = local_v - center_v
        norm_d = np.where(dv < 0.0, (-dv) / half_top, dv / half_bot)
    elif shape == "SOFT_ARC":
        arch = -0.06 * (1.0 - 4.0 * ((global_u - 0.5) ** 2))
        center_v = band_v + arch + macro_wave * 0.5 + fine_jagged * 0.4
        half_top = max(0.012, thick * (0.40 + 0.55 * top_len))
        half_bot = max(0.012, thick * (0.40 + 0.55 * bot_len))
        dv = local_v - center_v
        norm_d = np.where(dv < 0.0, (-dv) / half_top, dv / half_bot)
    elif shape == "DOUBLE_BAND":
        center_1 = band_v + macro_wave + tooth * (thick * 0.40) + fine_jagged * 0.8
        center_2 = center_1 + thick * (0.72 + 0.45 * bot_len)
        dv1 = np.abs(local_v - center_1) / max(0.008, thick * (0.30 + 0.45 * top_len))
        dv2 = np.abs(local_v - center_2) / max(0.006, thick * (0.16 + 0.22 * bot_len))
        norm_d = np.minimum(dv1, dv2 * 1.15)
    else:  # CRYSTAL: angular diamond/rhombus petals along sections
        center_v = band_v + macro_wave + fine_jagged * 0.35
        frac_s = np.abs(((u_sec % 1.0) - 0.5) * 2.0)  # 0 at petal center, 1 at edge
        petal_h = np.maximum(0.10, 1.0 - frac_s * (1.0 - 0.35 * rnd))
        half_top = np.maximum(0.008, thick * (0.30 + 0.70 * top_len) * petal_h)
        half_bot = np.maximum(0.008, thick * (0.30 + 0.70 * bot_len) * petal_h)
        dv = local_v - center_v
        norm_d = np.where(dv < 0.0, (-dv) / half_top, dv / half_bot)

    # Sharpness controls hard cel transition vs soft feather
    edge_soft = max(0.02, 0.75 * (1.0 - sharp) + 0.03)
    core = np.clip((1.0 - norm_d) / edge_soft, 0.0, 1.0)
    core = core * core * (3.0 - 2.0 * core)

    # Comb-gap teeth cutout when jagged is high (gives crisp separated anime petals!)
    if jagged > 0.05:
        gap_n = _value_noise_1d(np, (local_u + strand_seed * 0.17) * max(6.0, sections * 1.7), int(seed) + 131)
        gap_thr = 0.12 + 0.26 * jagged
        teeth_gate = np.clip((gap_n - gap_thr * 0.45) / max(0.05, 0.55 - 0.35 * sharp), 0.0, 1.0)
        core *= (1.0 - 0.75 * jagged) + (0.75 * jagged) * teeth_gate

    # Top/bottom fades & strand-edge tip taper
    if fade_top > 1e-4:
        core *= np.clip(local_v / max(0.02, fade_top * 0.65), 0.0, 1.0)
    if fade_bot > 1e-4:
        core *= np.clip((1.0 - local_v) / max(0.02, fade_bot * 0.65), 0.0, 1.0)
    if tip_taper > 1e-4:
        edge_env = np.maximum(0.0, np.sin(np.clip(local_u, 0.0, 1.0) * math.pi)) ** (0.25 + 0.75 * tip_taper)
        core *= (1.0 - 0.65 * tip_taper) + (0.65 * tip_taper) * edge_env

    return np.clip(core * intensity, 0.0, 2.0).astype(np.float32)


def composite_ring_layers(width, height, ring_layers, *, strand_boxes=None, seed=7):
    """Composite multiple Live Ring layers into ``ring_rgba`` (tinted RGB + mask Alpha) and ``ring_mask``."""
    np = _np()
    w, h = int(width), int(height)
    acc_rgb = np.zeros((h, w, 3), dtype=np.float32)
    acc_mask = np.zeros((h, w), dtype=np.float32)
    visible_count = 0

    for idx, raw in enumerate(ring_layers or ()):
        cfg = normalize_ring_layer(raw, fallback_name=f"Ring {idx + 1}")
        if not cfg["visible"] or cfg["intensity"] <= 1e-5:
            continue
        visible_count += 1
        layer_m = evaluate_ring_layer(w, h, cfg, strand_boxes=strand_boxes, seed=int(seed) + idx * 31)
        col = np.array(cfg["color"][:3], dtype=np.float32)
        layer_rgb = np.clip(layer_m[..., None] * col[None, None, :], 0.0, 2.0)
        blend = cfg["blend"]
        if blend == "ADD":
            acc_rgb = np.clip(acc_rgb + layer_rgb, 0.0, 2.0)
            acc_mask = np.clip(acc_mask + layer_m, 0.0, 2.0)
        elif blend == "MIX":
            w_m = np.clip(layer_m, 0.0, 1.0)
            acc_rgb = acc_rgb * (1.0 - w_m[..., None]) + layer_rgb
            acc_mask = acc_mask * (1.0 - w_m) + layer_m
        else:  # MAX
            acc_rgb = np.maximum(acc_rgb, layer_rgb)
            acc_mask = np.maximum(acc_mask, layer_m)

    ring_mask = np.clip(acc_mask, 0.0, 1.0).astype(np.float32)
    ring_rgba = np.empty((h, w, 4), dtype=np.float32)
    ring_rgba[..., :3] = np.clip(acc_rgb, 0.0, 1.0)
    ring_rgba[..., 3] = ring_mask
    return {
        "ring_rgba": ring_rgba,
        "ring_mask": ring_mask,
        "metrics": {
            "width": w,
            "height": h,
            "visible_layers": visible_count,
            "nan_count": int(np.isnan(ring_rgba).sum()),
            "coverage_pct": round(float((ring_mask > 0.1).mean() * 100.0), 2),
        },
    }
