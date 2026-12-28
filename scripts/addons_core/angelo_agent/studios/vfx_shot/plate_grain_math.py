# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy CG-to-Plate Integration: Sampled Grain Matching, Black/White Levels, Shadow Catcher Pro & Clean Plates.

Zero ``bpy`` imports — directly host-testable and mathematically verifiable.
"""

import numpy as np


def analyze_plate_grain(plate_rgb, patch_uv=(0.4, 0.4, 0.6, 0.6)):
    """Estimate per-channel R/G/B film/sensor grain σ and spatial correlation from a plate patch.

    Uses Immerkaer's fast 3x3 high-pass noise operator (``[[1,-2,1],[-2,4,-2],[1,-2,1]] / 6``)
    paired with robust MAD estimation so smooth gradients and gentle lighting changes do not bias σ.
    """
    img = np.asarray(plate_rgb, dtype=np.float64)
    if img.ndim != 3 or img.shape[2] < 3:
        raise ValueError("analyze_plate_grain expects an (H, W, 3+) image array")
    h, w = img.shape[:2]
    if h < 4 or w < 4:
        raise ValueError(f"analyze_plate_grain requires an image at least 4x4 pixels (got {w}x{h})")
    u0, v0, u1, v1 = [float(x) for x in patch_uv]
    x0 = max(0, min(w - 4, int(round(min(u0, u1) * w))))
    x1 = max(x0 + 4, min(w, int(round(max(u0, u1) * w))))
    y0 = max(0, min(h - 4, int(round(min(v0, v1) * h))))
    y1 = max(y0 + 4, min(h, int(round(max(v0, v1) * h))))
    patch = img[y0:y1, x0:x1, :3]

    sigmas = []
    ratios = []
    for c in range(3):
        ch = patch[:, :, c]
        hp = (
            ch[:-2, :-2] - 2.0 * ch[:-2, 1:-1] + ch[:-2, 2:]
            - 2.0 * ch[1:-1, :-2] + 4.0 * ch[1:-1, 1:-1] - 2.0 * ch[1:-1, 2:]
            + ch[2:, :-2] - 2.0 * ch[2:, 1:-1] + ch[2:, 2:]
        ) / 6.0
        med = float(np.median(hp))
        mad = float(np.median(np.abs(hp - med)))
        sigma = max(0.0, 1.4826 * mad) if np.isfinite(mad) else 0.0
        sigmas.append(sigma)

        if ch.shape[0] >= 8 and ch.shape[1] >= 8:
            ds = 0.25 * (ch[0::2, 0::2][:ch.shape[0] // 2, :ch.shape[1] // 2]
                         + ch[1::2, 0::2][:ch.shape[0] // 2, :ch.shape[1] // 2]
                         + ch[0::2, 1::2][:ch.shape[0] // 2, :ch.shape[1] // 2]
                         + ch[1::2, 1::2][:ch.shape[0] // 2, :ch.shape[1] // 2])
            hp2 = (
                ds[:-2, :-2] - 2.0 * ds[:-2, 1:-1] + ds[:-2, 2:]
                - 2.0 * ds[1:-1, :-2] + 4.0 * ds[1:-1, 1:-1] - 2.0 * ds[1:-1, 2:]
                + ds[2:, :-2] - 2.0 * ds[2:, 1:-1] + ds[2:, 2:]
            ) / 6.0
            s2 = 1.4826 * float(np.median(np.abs(hp2 - float(np.median(hp2)))))
            if sigma > 1e-7 and np.isfinite(s2):
                ratios.append(min(2.5, max(0.4, s2 / sigma)))

    mean_ratio = float(np.mean(ratios)) if ratios else 0.5
    est_size_px = max(0.75, min(4.0, 1.0 + max(0.0, mean_ratio - 0.5) * 4.0))
    patch_mean = [round(float(np.mean(patch[:, :, c])), 5) for c in range(3)]
    return {
        "patch_px": [int(x0), int(y0), int(x1), int(y1)],
        "sigma_rgb": [round(float(s), 6) for s in sigmas],
        "sigma_luma": round(float(0.2126 * sigmas[0] + 0.7152 * sigmas[1] + 0.0722 * sigmas[2]), 6),
        "estimated_grain_size_px": round(float(est_size_px), 3),
        "patch_mean_rgb": patch_mean,
    }


def estimate_plate_levels(plate_rgb):
    """Estimate live-action plate black floor (1st percentile) and white ceiling (99.5th percentile) per channel."""
    img = np.asarray(plate_rgb, dtype=np.float64)
    if img.ndim != 3 or img.shape[2] < 3:
        raise ValueError("estimate_plate_levels expects an (H, W, 3+) image array")
    rgb = img[:, :, :3]
    black = [round(float(np.percentile(rgb[:, :, c], 1.0)), 6) for c in range(3)]
    white = [round(float(np.percentile(rgb[:, :, c], 99.5)), 6) for c in range(3)]
    mid = [round(float(np.percentile(rgb[:, :, c], 50.0)), 6) for c in range(3)]
    return {
        "black_floor_rgb": black,
        "midtone_rgb": mid,
        "white_ceiling_rgb": white,
    }


def compose_shadow_catcher_pro(plate_rgb, cg_rgba, shadow_ratio_rgb, *,
                               ao_pass=None, shadow_tint=(0.88, 0.93, 1.0),
                               shadow_density=1.0, ao_strength=0.35,
                               gi_bounce_rgb=None, gi_bounce_gain=1.0,
                               black_floor_rgb=(0.0, 0.0, 0.0)):
    """Reference Shadow Catcher Pro compositing equation (eliminates Cycles background brightening).

    Key mathematical invariant:
    - Separating ``shadow_only = clamp(ratio, 0, 1)`` from ``bounce_only = max(ratio - 1, 0)`` guarantees
      that unshadowed background pixels (``ratio == 1.0, ao == 1.0, cg_alpha == 0.0``) pass through
      **bit-exact unchanged** (zero milky brightening or tint shift!).
    - Contact AO deepens crevices both in shadow and on ambient-lit contact zones (where ``ao < 1.0``),
      while staying strictly ``1.0`` where ``ao == 1.0``.
    """
    plate = np.asarray(plate_rgb, dtype=np.float64)
    cg = np.asarray(cg_rgba, dtype=np.float64)
    ratio = np.asarray(shadow_ratio_rgb, dtype=np.float64)
    if ratio.ndim == 2:
        ratio = np.repeat(ratio[:, :, None], 3, axis=2)

    shadow_factor = np.clip(ratio, 0.0, 1.0)
    shadow_mask = 1.0 - shadow_factor  # 0 in lit area, 1 in full occlusion
    tint = np.asarray(shadow_tint, dtype=np.float64).reshape(1, 1, 3)
    dens = max(0.0, float(shadow_density))

    # Linear shadow attenuation scaled by density, tinted ONLY inside shadow_mask (identity where shadow_mask == 0).
    shadow_atten = np.clip(1.0 - shadow_mask * dens, 0.0, 1.0)
    shadow_color_mult = (1.0 - shadow_mask) + shadow_mask * tint
    bg = plate * shadow_atten * shadow_color_mult
    contact_active = shadow_mask > 1e-5
    if ao_pass is not None and float(ao_strength) > 0.0:
        ao = np.clip(np.asarray(ao_pass, dtype=np.float64), 0.0, 1.0)
        if ao.ndim == 2:
            ao = ao[:, :, None]
        ao_occ = 1.0 - ao
        bg = bg * np.clip(1.0 - float(ao_strength) * ao_occ, 0.0, 1.0)
        contact_active = contact_active | (ao_occ > 1e-5)

    bfloor = np.asarray(black_floor_rgb, dtype=np.float64).reshape(1, 1, 3)
    bg = np.where(contact_active, np.maximum(bg, np.minimum(plate, bfloor)), plate)

    # Positive GI bounce scaled independently (zero when ratio <= 1.0 and gi_bounce_rgb is None/0).
    bounce = np.maximum(ratio - 1.0, 0.0)
    if gi_bounce_rgb is not None:
        bounce = bounce + np.maximum(np.asarray(gi_bounce_rgb, dtype=np.float64), 0.0)
    bg = bg + plate * bounce * float(gi_bounce_gain)

    alpha = np.clip(cg[:, :, 3:4], 0.0, 1.0)
    out = cg[:, :, :3] + bg * (1.0 - alpha)
    return out


def extract_temporal_median_clean_plate(frames_rgb):
    """Compute a per-pixel temporal median across aligned ``(N, H, W, 3+)`` frames to remove moving occluders."""
    arr = np.asarray(frames_rgb, dtype=np.float32)
    if arr.ndim != 4 or arr.shape[0] < 3:
        raise ValueError(f"Clean-plate median requires at least 3 aligned frames (got shape {arr.shape})")
    median_frame = np.median(arr, axis=0).astype(np.float32)
    motion_removed = float(np.mean(np.abs(arr - median_frame[None, ...])))
    return median_frame, {
        "frame_count": int(arr.shape[0]),
        "width": int(arr.shape[2]),
        "height": int(arr.shape[1]),
        "mean_motion_removed": round(motion_removed, 6),
    }
