# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Match a supported front lip crease to the source mesh's visible depth valley."""

import numpy as np

from . import char_conform_head2d_metrics as metrics


def _crease(values, mid_x, chin, height, nose, minimum, *, allow_tilt=False):
    """Fit a symmetric shallow curve in head units to a continuous dark or recessed line."""
    if values is None or height < 64:
        return None
    center, step = round(mid_x), max(2, round(0.018 * height))
    width = min(center, values.shape[1] - center - 1, round(0.16 * height))
    lo = max(step, round(chin + 0.085 * height))
    hi = min(len(values) - step, round(chin + min(0.30, 0.80 * nose) * height))
    if hi - lo < 3 or width < 0.08 * height:
        return None
    # Use the weaker side of both contrasts. A sloping shadow, profile
    # highlight or a one-sided mark must not drag the corners up or down.
    strip = values[:, center - width:center + width + 1]
    dip = np.minimum(strip[lo - step:hi - step], strip[lo + step:hi + step]) - strip[lo:hi]
    if not np.all(np.isfinite(dip)):
        return None
    straight = np.minimum(dip[:, width:], dip[:, width::-1])
    # A modest camera roll separates the left and right ends of a
    # photographic crease. Search a short vertical interval independently
    # on each side, then use their midpoint for a symmetric fit.
    offset = max(1, round(0.015 * height)) if allow_tilt else 0
    if offset:
        padded = np.pad(dip, ((offset, offset), (0, 0)), constant_values=-np.inf)
        windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * offset + 1, axis=0)
        shift = windows.argmax(axis=-1) - offset
        dip = windows.max(axis=-1)
    paired = np.minimum(dip[:, width:], dip[:, width::-1])
    # Estimate noise from second differences. A smooth sloping chin has
    # large first differences even on a perfectly clean depth buffer.
    curvature = 0.5 * (strip[lo - 1:hi - 1] + strip[lo + 1:hi + 1]) - strip[lo:hi]
    noise = np.median(np.abs(curvature - np.median(curvature)))
    threshold = max(minimum, 4.0 * noise)
    support = np.clip(paired / threshold, 0.0, 1.0)
    score = support.sum(axis=1)
    if offset:
        score += 0.25 * np.clip(straight / threshold, 0.0, 1.0).sum(axis=1)
    best = int(np.argmax(score))
    if score[best] < 0.035 * height:
        return None
    rows = np.arange(len(paired))
    window = np.abs(rows - best) <= max(1, 0.025 * height)
    penalty = threshold * np.abs(rows - best) / max(offset, 1) if offset else np.zeros(len(rows))
    peaks = np.where(window[:, None], paired - penalty[:, None], -np.inf).argmax(axis=0)
    x = np.arange(width + 1)
    valid = x[paired[peaks, x] >= threshold]
    if len(valid) < 3:
        return None
    run = np.split(valid, np.flatnonzero(np.diff(valid) > max(2, 0.012 * height)) + 1)[0]
    if run[0] > 0.025 * height or run[-1] < 0.04 * height or len(run) < 0.65 * run[-1]:
        return None
    radius = run[-1] / height
    z = (lo + peaks[run] - chin) / height
    if offset:
        z += 0.5 * (shift[peaks[run], width + run] + shift[peaks[run], width - run]) / height
    design = np.column_stack([np.ones(len(run)), (run / run[-1]) ** 2])
    # Exclude isolated peaks from highlights or the crease below the lip.
    keep = np.abs(z - np.median(z)) <= max(0.018, 1.5 / height)
    if keep.sum() < 0.75 * len(run):
        return None
    center_z, rise = np.linalg.lstsq(design[keep], z[keep], rcond=None)[0]
    residual = z - design @ (center_z, rise)
    if np.median(np.abs(residual)) > max(0.005, 0.75 / height) or abs(rise) > 0.35 * radius:
        return None
    return float(center_z), float(rise), float(radius)


def measure_mouth(luma, mid_x, chin, height, side):
    """Return no anchor unless the front crease is below the side-view nose."""
    if not side or "z_nose" not in side or side["z_crown"] <= side["z_men"]:
        return {}
    nose = (side["z_nose"] - side["z_men"]) / (side["z_crown"] - side["z_men"])
    curve = _crease(luma, mid_x, chin, height, nose, 0.035, allow_tilt=True)
    return {"mouth_curve": curve} if curve else {}


def fit_mouth(verts, source, tris, source_side, side, front, pivot_x, lock):
    """Follow the original lips through the warp, even when the new profile obscures the seam."""
    if not source_side or not side or not front or not front.get("mouth_curve"):
        return verts
    src_h = source_side["z_crown"] - source_side["z_men"]
    height = side["z_crown"] - side["z_men"]
    if min(src_h, height) <= 0.0:
        return verts
    rel = (source - (pivot_x, source_side["y_cerv"], source_side["z_men"])) / src_h
    x, y, z = rel.T
    near = (np.abs(x) < 0.23) & (z < 0.33) & (z > 0.0) & (y < 0.1)
    shell = tris[near[tris].any(axis=1)]
    if not len(shell):
        return verts
    visible, depth, _ = metrics.rasterize_ortho_zbuf(rel, shell, "front", (0.0, 0.0, 0.16), 0.16, 161)
    # A ray through an open seam can miss the skin. Bound that depth so
    # one pixel cannot outweigh an entire arc of shallow lip valleys.
    depth[~visible] = -0.2
    nose = (source_side["z_nose"] - source_side["z_men"]) / src_h
    curve = _crease(depth, 80, 0, 500, nose, 0.003)
    if not curve:
        return verts
    src_z, src_rise, radius = curve
    tz, rise, target_radius = front["mouth_curve"]
    u = np.abs(x) / radius
    dz = z - (src_z + src_rise * np.minimum(u, 1.0) ** 2)
    band = near & (u < 1.1) & (np.abs(dz) < 0.012)
    if np.count_nonzero(band) < 8:
        return verts
    lip_depth = np.percentile(y[band], 15)
    band &= y < lip_depth + 0.09
    inner, outer = band & (u < 0.38), band & (u > 0.72)
    if min(inner.sum(), outer.sum()) < 3:
        return verts
    # Track center and corner movement separately. Move both lips and
    # their pocket together so that the opening itself is preserved.
    lateral = np.abs(verts[:, 0] - pivot_x) / height
    current_z = (verts[:, 2] - side["z_men"]) / height
    error = tz + rise * np.minimum(u, 1.0) ** 2 - current_z
    d0, d1 = np.median(error[inner]), np.median(error[outer])
    delta = np.clip(d0 + (d1 - d0) * np.minimum(u, 1.0) ** 2, -0.045, 0.045)
    width = np.median(lateral[outer] / u[outer])
    scale = np.clip(target_radius / max(width, 1e-6), 0.68, 1.32)
    falloff = (np.maximum(np.abs(x) - radius, 0) / 0.085) ** 2 + (dz / 0.065) ** 2
    falloff += (np.maximum(y - lip_depth - 0.06, 0) / 0.10) ** 2
    weight = np.where(falloff < 9, np.exp(-falloff), 0.0) * (1.0 - lock)
    out = verts.copy()
    out[:, 0] += weight * (scale - 1.0) * (verts[:, 0] - pivot_x)
    out[:, 2] += weight * delta * height
    return out
