# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy VFX LookDev Calibration & Clipped-HDRI Sun/Key Light Extractor.

Matches Cycles' exact equirectangular environment texture mapping
(``intern/cycles/kernel/camera/projection.h``: ``u = 0.5 - atan2(dir.y, dir.x) / (2*pi)``),
isolates the single brightest connected hotspot component (preventing multi-lamp centroid errors),
computes physical removed-irradiance sun energy, and dynamically frames the LookDev reference rig
inside the active camera's actual FOV.
"""

from collections import deque
import math
import numpy as np


def _connected_hotspot_mask(mask, seed_y, seed_x):
    """Extract the single 4-connected component (wrapping horizontally across u=0/1) containing ``(seed_y, seed_x)``."""
    h, w = mask.shape
    out = np.zeros((h, w), dtype=bool)
    if not mask[seed_y, seed_x]:
        return out
    q = deque([(int(seed_y), int(seed_x))])
    out[seed_y, seed_x] = True
    while q:
        y, x = q.popleft()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny = y + dy
            if ny < 0 or ny >= h:
                continue
            nx = (x + dx) % w
            if mask[ny, nx] and not out[ny, nx]:
                out[ny, nx] = True
                q.append((ny, nx))
    return out


def analyze_and_unclip_hdri(equirect_rgb, *, clip_threshold=10.0, sun_boost=8.0, world_rot_z_rad=0.0):
    """Detect primary sun/key hotspot in an equirectangular HDRI and produce a cleanly clamped fill HDRI.

    Cycles equirectangular convention (``projection.h:54``, ``node_environment_texture.osl:10``):
    - Row ``0`` = bottom (``-Z``, elevation ``-pi/2``), row ``H-1`` = top (``+Z``, ``+pi/2``).
    - ``u = (x + 0.5) / W`` maps azimuth ``phi = (0.5 - u) * 2 * pi`` around ``+Z``.
    - World ``Mapping`` node Z rotation ``world_rot_z_rad`` rotates direction around ``+Z`` by ``-world_rot_z_rad``
      (matching Blender's inverse texture-coordinate rotation).
    """
    img = np.asarray(equirect_rgb, dtype=np.float64)
    if img.ndim != 3 or img.shape[2] < 3:
        raise ValueError("Expected equirectangular HDRI array of shape (H, W, 3+)")
    h, w = img.shape[:2]
    rgb = np.maximum(img[:, :, :3], 0.0)
    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]

    peak_luma = float(np.max(luma))
    if peak_luma < 1e-6:
        raise ValueError("HDRI has zero luminance; cannot extract sun/key light")

    by, bx = np.unravel_index(int(np.argmax(luma)), (h, w))
    thresh = float(clip_threshold)
    raw_mask = luma >= max(thresh, 0.35 * peak_luma) if peak_luma >= thresh else (luma >= max(float(np.percentile(luma, 99.85)), 0.85 * peak_luma))
    # Isolate ONLY the single connected hotspot component around the brightest peak so multi-lamp HDRIs never average to 0°!
    mask = _connected_hotspot_mask(raw_mask, by, bx)
    if not np.any(mask):
        mask[by, bx] = True

    # Detect true flat-top saturation plateau (many pixels pinned near peak_luma in a low-dynamic-range HDRI).
    near_peak_px = int(np.sum(mask & (luma >= 0.96 * peak_luma)))
    plateau_clipped = bool(near_peak_px >= 4 and peak_luma <= max(thresh * 25.0, 250.0))
    detected_clipped = bool(peak_luma >= thresh)

    # Exact Cycles spherical coordinates: phi = (0.5 - u) * 2 * pi, adjusted for World Mapping Z rotation.
    u = (np.arange(w, dtype=np.float64) + 0.5) / float(w)
    v = (np.arange(h, dtype=np.float64) + 0.5) / float(h)
    phi = (0.5 - u) * (2.0 * math.pi) - float(world_rot_z_rad)
    elev = (v - 0.5) * math.pi
    cos_e = np.maximum(np.cos(elev), 1e-6)
    d_omega = (2.0 * math.pi / float(w)) * (math.pi / float(h)) * cos_e[:, None]

    dx = np.outer(cos_e, np.cos(phi))
    dy = np.outer(cos_e, np.sin(phi))
    dz = np.outer(np.sin(elev), np.ones(w, dtype=np.float64))

    weights = np.where(mask, luma * d_omega, 0.0)
    w_sum = float(np.sum(weights))
    if w_sum <= 1e-12:
        sun_dir = np.array([dx[by, bx], dy[by, bx], dz[by, bx]], dtype=np.float64)
        sun_rgb = rgb[by, bx].copy()
        solid_angle = float(d_omega[by, 0])
        hotspot_px = 1
    else:
        sun_dir = np.array([
            float(np.sum(weights * dx) / w_sum),
            float(np.sum(weights * dy) / w_sum),
            float(np.sum(weights * dz) / w_sum),
        ], dtype=np.float64)
        nrm = float(np.linalg.norm(sun_dir)) or 1.0
        sun_dir /= nrm
        solid_angle = float(np.sum(np.where(mask, d_omega, 0.0)))
        mw = np.where(mask, d_omega, 0.0)
        mw_sum = float(np.sum(mw)) or 1.0
        sun_rgb = np.array([float(np.sum(mw * rgb[:, :, c]) / mw_sum) for c in range(3)], dtype=np.float64)
        hotspot_px = int(np.sum(mask))

    rgb_max = float(np.max(sun_rgb)) or 1.0
    sun_color = np.clip(sun_rgb / rgb_max, 0.0, 1.0)
    cos_half = max(-1.0, min(1.0, 1.0 - solid_angle / (2.0 * math.pi)))
    angular_diam_deg = max(0.53, min(25.0, math.degrees(2.0 * math.acos(cos_half))))

    ring_luma = float(np.percentile(luma[~mask], 85)) if np.any(~mask) else min(thresh, 1.0)
    fill_cap = max(0.25, min(thresh * 0.65, ring_luma * 1.5))

    cos_ang = dx * sun_dir[0] + dy * sun_dir[1] + dz * sun_dir[2]
    cone_rad = math.radians(max(angular_diam_deg * 1.25, 3.0))
    soft_rad = cone_rad * 2.0
    ang = np.arccos(np.clip(cos_ang, -1.0, 1.0))
    t = np.clip((ang - cone_rad) / max(soft_rad - cone_rad, 1e-6), 0.0, 1.0)
    blend = t * t * (3.0 - 2.0 * t)
    scale_factor = np.where(luma > fill_cap, fill_cap / np.maximum(luma, 1e-8), 1.0)
    effective_scale = blend + (1.0 - blend) * scale_factor
    unclipped = rgb * effective_scale[:, :, None]

    # Physical sun irradiance (W/m^2) = integral of removed radiance over solid angle.
    # Only apply sun_boost when actual flat-top saturation plateau clipping was detected!
    removed_irradiance = float(np.sum((luma - (luma * effective_scale)) * d_omega))
    eff_boost = float(sun_boost) if plateau_clipped else 1.0
    sun_energy = max(0.1, min(500.0, removed_irradiance * eff_boost))

    az = math.atan2(sun_dir[1], sun_dir[0])
    el = math.asin(max(-1.0, min(1.0, float(sun_dir[2]))))
    rot_x = (0.5 * math.pi) - el
    rot_z = az + 0.5 * math.pi

    out_arr = img.astype(np.float32).copy()
    out_arr[:, :, :3] = unclipped.astype(np.float32)

    return out_arr, {
        "detected_clipped": detected_clipped,
        "plateau_clipped": plateau_clipped,
        "clip_threshold_used": round(float(thresh), 4),
        "peak_luma_before": round(peak_luma, 4),
        "peak_luma_after": round(float(np.max(0.2126 * unclipped[:, :, 0] + 0.7152 * unclipped[:, :, 1] + 0.0722 * unclipped[:, :, 2])), 4),
        "hotspot_pixels": hotspot_px,
        "removed_irradiance": round(removed_irradiance, 5),
        "sun_direction": [round(float(v), 6) for v in sun_dir],
        "sun_azimuth_deg": round(math.degrees(az), 3),
        "sun_elevation_deg": round(math.degrees(el), 3),
        "sun_euler_xyz_rad": [round(float(rot_x), 6), 0.0, round(float(rot_z), 6)],
        "sun_angular_diameter_deg": round(float(angular_diam_deg), 3),
        "sun_color_rgb": [round(float(v), 5) for v in sun_color],
        "sun_energy": round(float(sun_energy), 4),
    }


def lookdev_rig_layout(rig_scale=0.12, rig_distance=1.5, *, focal_mm=35.0, sensor_width_mm=36.0, aspect=16.0 / 9.0):
    """Compute FOV-safe camera-space positions for the calibrated LookDev reference rig.

    Guarantees all 3 spheres (18% mid-grey, pristine mirror chrome, realistic micro-roughness chrome)
    and the 24-patch Macbeth ColorChecker fit cleanly inside the lower camera frame margin at ANY focal length.
    """
    d = max(0.2, float(rig_distance))
    f = max(8.0, float(focal_mm))
    sw = max(10.0, float(sensor_width_mm))
    asp = max(0.5, float(aspect))

    # Visible half-width & half-height at plane z = -d.
    half_w = d * (sw / (2.0 * f))
    half_h = half_w / asp
    # Clamp radius so the entire 4-element horizontal strip (spanning ~11.2 * r) fits within 76% of frame width
    # and height fits within 28% of frame height!
    max_r_w = (half_w * 2.0 * 0.76) / 11.4
    max_r_h = (half_h * 2.0 * 0.26) / 2.2
    r = max(0.012, min(float(rig_scale), max_r_w, max_r_h))
    spacing = 2.45 * r
    # Center the strip horizontally near lower-left / bottom margin with guaranteed margin inside frustum.
    base_x = -half_w * 0.78 + r
    base_y = -half_h * 0.74 + r
    z = -d

    return {
        "radius": round(r, 5),
        "distance": round(d, 5),
        "grey_18_pos": [round(base_x, 5), round(base_y, 5), round(z, 5)],
        "chrome_mirror_pos": [round(base_x + spacing, 5), round(base_y, 5), round(z, 5)],
        "chrome_real_pos": [round(base_x + 2.0 * spacing, 5), round(base_y, 5), round(z, 5)],
        "macbeth_pos": [round(base_x + 3.45 * spacing, 5), round(base_y, 5), round(z, 5)],
        "macbeth_size": [round(3.0 * r, 5), round(2.0 * r, 5)],
        "grey_18_albedo": 0.18,
        "chrome_real_roughness": 0.032,
        "frame_half_extents": [round(half_w, 5), round(half_h, 5)],
    }
