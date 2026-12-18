# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy multi-pass buffer transforms for 3D Blockout Video Guides.

Converts linear Z-depth, world normals, and object IDs into synchronized,
flicker-free Depth, Camera-Space Normal, deterministic Color-ID, and multi-cue
Canny-ready Edge silhouette frames.
"""

import colorsys
import numpy as np


_SKY_DEPTH_CUTOFF = 1e8


def golden_ratio_color(index):
    """Return a high-contrast sRGB triplet ``(r, g, b)`` for 1-based ID ``index``."""
    idx = int(index)
    if idx <= 0:
        return (0.0, 0.0, 0.0)
    phi = 0.6180339887498949
    hue = ((idx * phi) % 1.0)
    sat = 0.82 if (idx % 3) != 0 else 0.68
    val = 0.94 if (idx % 2) == 1 else 0.78
    return tuple(round(float(c), 4) for c in colorsys.hsv_to_rgb(hue, sat, val))


def assign_id_palette(names):
    """Map sorted unique names deterministically to 1-based IDs and sRGB colors."""
    unique = sorted({str(n) for n in names if n})
    mapping = {}
    for i, name in enumerate(unique, start=1):
        mapping[name] = {"id": i, "color": golden_ratio_color(i)}
    return mapping


def compute_global_depth_bounds(depth_frames, percentile_low=0.5, percentile_high=99.5, pad=0.04):
    """Compute a single global ``(near, far)`` in meters across all frames to prevent flicker."""
    samples = []
    for d in depth_frames:
        arr = np.asarray(d, dtype=np.float32)
        finite = arr[np.isfinite(arr) & (arr > 1e-4) & (arr < _SKY_DEPTH_CUTOFF)]
        if finite.size:
            samples.append(finite)
    if not samples:
        return 0.1, 25.0
    all_d = np.concatenate(samples)
    lo = float(np.percentile(all_d, percentile_low))
    hi = float(np.percentile(all_d, percentile_high))
    span = max(0.05, hi - lo)
    near = max(0.01, lo - pad * span)
    far = max(near + 0.1, hi + pad * span)
    return round(near, 5), round(far, 5)


def normalize_linear_depth(depth_hw, near, far, invert=True):
    """Map linear meter depth ``(H, W)`` into ``(H, W, 3)`` float32 sRGB grayscale in ``[0, 1]``.

    Sky/background pixels (`>= 1e8` or non-finite) always remain black ``(0, 0, 0)``.
    When ``invert=True`` (standard video-gen depth convention), closer geometry is bright (`1.0`).
    """
    d = np.asarray(depth_hw, dtype=np.float32)
    fg = np.isfinite(d) & (d > 1e-4) & (d < _SKY_DEPTH_CUTOFF)
    span = max(1e-5, float(far) - float(near))
    norm = np.clip((d - float(near)) / span, 0.0, 1.0)
    val = (1.0 - norm) if invert else norm
    val = np.where(fg, val, 0.0).astype(np.float32)
    return np.repeat(val[..., None], 3, axis=-1)


def world_normals_to_camera_space(world_normal_hw3, cam_rot_3x3, depth_hw=None):
    """Transform world-space normals ``(H, W, 3)`` into Blender camera-space RGB ``[0, 1]``.

    Camera local axes follow Blender convention: ``+X`` right, ``+Y`` up, ``+Z`` toward viewer.
    Sky/background pixels (where ``depth_hw >= 1e8`` or normal magnitude near zero) map to neutral
    flat camera-facing normal `(0.5, 0.5, 1.0)` when foreground exists else `(0, 0, 0)`.
    """
    wn = np.asarray(world_normal_hw3, dtype=np.float32)[..., :3]
    rot = np.asarray(cam_rot_3x3, dtype=np.float32)
    # Camera-space coordinates: v_cam = R^T @ v_world -> cn = wn @ R
    cn = wn @ rot
    mag = np.linalg.norm(cn, axis=-1, keepdims=True)
    valid = mag[..., 0] > 1e-4
    if depth_hw is not None:
        d = np.asarray(depth_hw, dtype=np.float32)
        valid = valid & np.isfinite(d) & (d < _SKY_DEPTH_CUTOFF)
    safe_cn = np.where(mag > 1e-6, cn / np.maximum(mag, 1e-6), 0.0)
    encoded = np.clip(0.5 * safe_cn + 0.5, 0.0, 1.0).astype(np.float32)
    bg = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    return np.where(valid[..., None], encoded, bg)


def color_id_from_index(index_hw, id_colors):
    """Map integer-valued `Object Index` buffer ``(H, W)`` to deterministic Color-ID RGB."""
    ids = np.rint(np.asarray(index_hw, dtype=np.float32)).astype(np.int32)
    rgb = np.zeros(ids.shape + (3,), dtype=np.float32)
    for obj_id, color in id_colors.items():
        if obj_id > 0:
            rgb[ids == obj_id] = color
    return rgb


def _sobel_mag(scalar_hw):
    p = np.pad(scalar_hw, 1, mode="edge")
    gx = (-p[:-2, :-2] + p[:-2, 2:]
          - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:]
          - p[2:, :-2] + p[2:, 2:])
    gy = (-p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:]
          + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:])
    return np.sqrt(gx * gx + gy * gy)


def compute_crisp_edge_map(depth_hw, cam_normal_hw3, index_hw=None, color_id_hw3=None,
                           near=None, far=None, threshold=0.18, invert=True):
    """Extract crisp multi-cue silhouette/crease/object-boundary edge guide ``(H, W, 3)``.

    Combines normalized log-depth discontinuities, camera-space normal angular curvature, and
    exact 4-neighbor object-ID transitions so boundaries stay razor-sharp for video-gen control.
    """
    d = np.asarray(depth_hw, dtype=np.float32)
    fg = np.isfinite(d) & (d > 1e-4) & (d < _SKY_DEPTH_CUTOFF)
    if near is None or far is None:
        near, far = compute_global_depth_bounds([d])
    span = max(1e-5, float(far) - float(near))
    d_norm = np.where(fg, np.clip((d - float(near)) / span, 0.0, 1.0), 1.35).astype(np.float32)
    depth_edge = _sobel_mag(d_norm) * 0.45

    n = np.asarray(cam_normal_hw3, dtype=np.float32)[..., :3] * 2.0 - 1.0
    n_norm = np.linalg.norm(n, axis=-1, keepdims=True)
    n = np.where(n_norm > 1e-4, n / np.maximum(n_norm, 1e-4), 0.0)
    max_angle_diff = np.zeros(d.shape, dtype=np.float32)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        shifted = np.roll(np.roll(n, dy, axis=0), dx, axis=1)
        dot = np.clip(np.sum(n * shifted, axis=-1), -1.0, 1.0)
        diff = 0.5 * (1.0 - dot)
        # Clear wrap-around border artifacts cleanly
        if dy == -1:
            diff[-1, :] = 0.0
        elif dy == 1:
            diff[0, :] = 0.0
        if dx == -1:
            diff[:, -1] = 0.0
        elif dx == 1:
            diff[:, 0] = 0.0
        max_angle_diff = np.maximum(max_angle_diff, diff)
    # Ignore background self-difference
    fg_pad = np.pad(fg.astype(np.float32), 1, mode="edge")
    fg_boundary = ((np.abs(fg_pad[1:-1, 1:-1] - fg_pad[:-2, 1:-1]) > 0.5)
                   | (np.abs(fg_pad[1:-1, 1:-1] - fg_pad[2:, 1:-1]) > 0.5)
                   | (np.abs(fg_pad[1:-1, 1:-1] - fg_pad[1:-1, :-2]) > 0.5)
                   | (np.abs(fg_pad[1:-1, 1:-1] - fg_pad[1:-1, 2:]) > 0.5))
    score = np.maximum(depth_edge, max_angle_diff * np.where(fg, 1.25, 0.0))
    score = np.where(fg_boundary, np.maximum(score, float(threshold) * 2.2), score)

    if index_hw is not None:
        ids = np.rint(np.asarray(index_hw, dtype=np.float32)).astype(np.int32)
        ip = np.pad(ids, 1, mode="edge")
        id_edge = ((ip[1:-1, 1:-1] != ip[:-2, 1:-1])
                   | (ip[1:-1, 1:-1] != ip[2:, 1:-1])
                   | (ip[1:-1, 1:-1] != ip[1:-1, :-2])
                   | (ip[1:-1, 1:-1] != ip[1:-1, 2:]))
        score = np.where(id_edge, np.maximum(score, float(threshold) * 2.5), score)
    elif color_id_hw3 is not None:
        cid = np.asarray(color_id_hw3, dtype=np.float32)[..., :3]
        cp = np.pad(cid, ((1, 1), (1, 1), (0, 0)), mode="edge")
        c_diff = np.maximum.reduce([
            np.max(np.abs(cp[1:-1, 1:-1] - cp[:-2, 1:-1]), axis=-1),
            np.max(np.abs(cp[1:-1, 1:-1] - cp[2:, 1:-1]), axis=-1),
            np.max(np.abs(cp[1:-1, 1:-1] - cp[1:-1, :-2]), axis=-1),
            np.max(np.abs(cp[1:-1, 1:-1] - cp[1:-1, 2:]), axis=-1),
        ])
        score = np.where(c_diff > 0.08, np.maximum(score, float(threshold) * 2.5), score)

    lo = max(1e-4, float(threshold) * 0.55)
    hi = max(lo + 1e-4, float(threshold) * 1.45)
    edge = np.clip((score - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)
    out = edge if invert else (1.0 - edge)
    return np.repeat(out[..., None], 3, axis=-1)


def rgba_pixels_from_rgb(rgb_hw3):
    """Pack ``(H, W, 3)`` float32 RGB into flat Blender RGBA float32 buffer."""
    h, w, _ = rgb_hw3.shape
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[..., :3] = np.clip(rgb_hw3, 0.0, 1.0)
    return rgba.ravel()
