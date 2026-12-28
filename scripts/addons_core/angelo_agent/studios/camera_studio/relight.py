# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy backplate relighting solver: primary shadow-cue 3D sun solver + low-confidence pixel fallback."""

from __future__ import annotations

import math
import numpy as np

from .solve import intersect_ray_floor, pixel_to_world_ray


def _srgb_to_linear(rgb):
    arr = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 10.0)
    return np.where(arr <= 0.04045, arr / 12.92, np.power((arr + 0.055) / 1.055, 2.4))


def estimate_light_from_shadow_cue(shadow_cue, solve_result):
    """Solve exact 3D sun direction from a user-drawn shadow cue ``{base, top, tip}`` on the solved floor."""
    R_c2w = np.asarray(solve_result["rotation_matrix_c2w"], dtype=np.float64)
    cam_pos = np.asarray(solve_result["camera_location"], dtype=np.float64)
    f_px = float(solve_result["focal_px"])
    cx, cy = float(solve_result["principal_point_px"][0]), float(solve_result["principal_point_px"][1])

    _, d_base = pixel_to_world_ray(shadow_cue["base"][0], shadow_cue["base"][1], R_c2w, cam_pos, f_px, cx, cy)
    _, d_top = pixel_to_world_ray(shadow_cue["top"][0], shadow_cue["top"][1], R_c2w, cam_pos, f_px, cx, cy)
    _, d_tip = pixel_to_world_ray(shadow_cue["tip"][0], shadow_cue["tip"][1], R_c2w, cam_pos, f_px, cx, cy)

    p_base = intersect_ray_floor(cam_pos, d_base, 0.0)
    p_tip = intersect_ray_floor(cam_pos, d_tip, 0.0)

    # Vertical caster top = p_base + h * e_z, closest to top ray
    A = np.column_stack([d_top, np.array([0.0, 0.0, -1.0])])
    sol, *_ = np.linalg.lstsq(A, p_base - cam_pos, rcond=None)
    caster_height = float(sol[1])
    if caster_height <= 1e-4:
        raise ValueError("Shadow cue 'top' point must sit vertically above 'base'")
    p_top = p_base + np.array([0.0, 0.0, caster_height], dtype=np.float64)

    # Light direction FROM floor tip TOWARD sun = normalize(p_top - p_tip)
    to_sun = p_top - p_tip
    sun_len = float(np.linalg.norm(to_sun))
    if sun_len < 1e-6:
        raise ValueError("Shadow tip coincides with caster top; cannot infer sun direction")
    to_sun /= sun_len
    elevation_rad = math.asin(max(0.02, min(0.999, float(to_sun[2]))))
    azimuth_rad = math.atan2(float(to_sun[1]), float(to_sun[0]))

    # Key-to-fill ratio in linear light when lit & shadow RGB samples are supplied: (lit/shadow - 1) / cos(theta)
    cos_theta = max(0.08, float(to_sun[2]))
    key_to_fill = 3.5
    sun_rgb = [1.0, 0.96, 0.90]
    fill_rgb = [0.58, 0.72, 0.95]
    if shadow_cue.get("lit_rgb") is not None and shadow_cue.get("shadow_rgb") is not None:
        lit_lin = _srgb_to_linear(shadow_cue["lit_rgb"])
        shd_lin = np.maximum(1e-4, _srgb_to_linear(shadow_cue["shadow_rgb"]))
        lit_y = float(0.2126 * lit_lin[0] + 0.7152 * lit_lin[1] + 0.0722 * lit_lin[2])
        shd_y = float(0.2126 * shd_lin[0] + 0.7152 * shd_lin[1] + 0.0722 * shd_lin[2])
        key_to_fill = max(0.25, min(40.0, ((lit_y / max(1e-4, shd_y)) - 1.0) / cos_theta))
        diff_lin = np.maximum(0.05, lit_lin - shd_lin)
        diff_lin /= max(1e-5, float(np.max(diff_lin)))
        fill_norm = shd_lin / max(1e-5, float(np.max(shd_lin)))
        sun_rgb = [round(float(v), 4) for v in diff_lin]
        fill_rgb = [round(float(v), 4) for v in fill_norm]

    return {
        "method": "SHADOW_CUE",
        "confidence": "HIGH",
        "to_sun_world": [round(float(v), 5) for v in to_sun],
        "elevation_deg": round(math.degrees(elevation_rad), 2),
        "azimuth_deg": round(math.degrees(azimuth_rad), 2),
        "key_to_fill_ratio": round(float(key_to_fill), 3),
        "sun_color_linear": sun_rgb,
        "fill_color_linear": fill_rgb,
        "caster_height_m": round(float(caster_height), 4),
        "warnings": [],
    }


def estimate_light_from_pixels(rgba_hwc, *, R_c2w=None, bottom_up=False):
    """Low-confidence automatic backplate key-light & fill-tint fallback from image brightness/color.

    Expects top-down ``(H, W, 3+)`` image rows (row 0 = sky top) unless ``bottom_up=True`` (Blender raw pixels).
    When ``R_c2w`` (3x3 camera-to-world rotation) is supplied, unprojects the bright sky centroid through camera orientation.
    """
    arr = np.asarray(rgba_hwc, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("Expected (H, W, 3+) image array")
    rgb = np.clip(arr[..., :3], 0.0, 10.0)
    if bottom_up:
        rgb = rgb[::-1, :, :]
    h, w = rgb.shape[:2]
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    top_half = rgb[: max(1, h // 2), :, :]
    top_luma = luma[: max(1, h // 2), :]

    # Brightest upper-hemisphere centroid gives rough sun azimuth/elevation proxy
    thr = float(np.percentile(top_luma, 92.0))
    mask = top_luma >= thr
    ys, xs = np.nonzero(mask)
    if len(xs):
        cx = float(np.mean(xs)) / max(1.0, float(w - 1))  # 0 left -> 1 right
        cy = float(np.mean(ys)) / max(1.0, float(max(1, top_half.shape[0] - 1)))  # 0 top sky -> 1 horizon
        sun_rgb_raw = np.mean(top_half[mask], axis=0)
    else:
        cx, cy = 0.5, 0.35
        sun_rgb_raw = np.array([1.0, 0.96, 0.92], dtype=np.float32)

    az_deg = (cx - 0.5) * 140.0
    el_deg = max(12.0, min(78.0, (1.0 - cy) * 65.0 + 12.0))
    az_r, el_r = math.radians(az_deg), math.radians(el_deg)
    # Direction toward sky highlight in camera space (camera looks along -Z, +X right, +Y up)
    dir_cam = np.array([math.cos(el_r) * math.sin(az_r), math.sin(el_r), -math.cos(el_r) * math.cos(az_r)], dtype=np.float64)
    if R_c2w is not None:
        R = np.asarray(R_c2w, dtype=np.float64)
        to_sun_v = R @ dir_cam
        n = float(np.linalg.norm(to_sun_v))
        if n > 1e-6:
            to_sun_v = to_sun_v / n
            if to_sun_v[2] < 0.08:
                to_sun_v[2] = 0.08
                to_sun_v = to_sun_v / float(np.linalg.norm(to_sun_v))
            to_sun = [float(to_sun_v[0]), float(to_sun_v[1]), float(to_sun_v[2])]
            el_deg = math.degrees(math.asin(max(0.02, min(0.999, to_sun[2]))))
            az_deg = math.degrees(math.atan2(to_sun[1], to_sun[0]))
        else:
            to_sun = [math.cos(el_r) * math.sin(az_r), math.cos(el_r) * math.cos(az_r), math.sin(el_r)]
    else:
        to_sun = [math.cos(el_r) * math.sin(az_r), math.cos(el_r) * math.cos(az_r), math.sin(el_r)]

    sun_rgb = sun_rgb_raw / max(1e-5, float(np.max(sun_rgb_raw)))
    fill_raw = np.mean(top_half, axis=(0, 1))
    fill_rgb = fill_raw / max(1e-5, float(np.max(fill_raw)))

    return {
        "method": "PIXEL_HEURISTIC",
        "confidence": "LOW",
        "to_sun_world": [round(float(v), 5) for v in to_sun],
        "elevation_deg": round(float(el_deg), 2),
        "azimuth_deg": round(float(az_deg), 2),
        "key_to_fill_ratio": 2.5,
        "sun_color_linear": [round(float(v), 4) for v in sun_rgb],
        "fill_color_linear": [round(float(v), 4) for v in fill_rgb],
        "warnings": [{"code": "LOW_CONFIDENCE_PIXEL_ESTIMATE", "hint": "Provide shadow_cue {base, top, tip} for exact lighting"}],
    }
