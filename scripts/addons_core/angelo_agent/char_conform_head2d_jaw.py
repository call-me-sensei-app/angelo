# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Recover the lower jaw where a softly shaded chin overlaps the neck."""

import numpy as np


def shaded_chin(luma, mask, center, chin, height, half_widths, jaw_top):
    """Trace a shallow light-to-dark boundary outwards from the profile chin.

    For a rounded chin the lowest part of the contour is almost horizontal.
    A vertical scan per column resolves that part even when there is no ink
    line and several candidate widths share a row. Both sides must support
    the same transition inside the silhouette.
    """
    step = max(2, round(0.016 * height))
    extent = min(int(half_widths[chin]), center, mask.shape[1] - 1 - center)
    stop = min(len(mask) - step, jaw_top, chin + round(0.20 * height))
    if height < 64 or extent < 3 * step or chin < 2 * step or stop <= chin + step:
        return {}, 0.0
    x = np.arange(extent)
    y = np.arange(chin - step, stop)[:, None]
    # Exclude the air beyond a narrow neck and the separate shadow
    # under the lower lip. Limit the rise near the middle of the chin.
    cols = center + np.array([-1, 1])[:, None, None] * x
    inside = (mask[y - step, cols] & mask[y + step, cols]).all(axis=0)
    contrast = (luma[y + step, cols] - luma[y - step, cols]).min(axis=0)
    score = np.where(inside & (y <= chin + 2 * step + x), contrast, 0.0)
    peaks = score.argmax(axis=0)
    strength = score[peaks, x]
    noise = np.median(np.abs(np.diff(contrast, axis=0)))
    valid = x[strength >= max(0.035, 4.0 * noise)]
    if len(valid) < 0.75 * extent or valid[0] > step or np.max(np.diff(valid)) > step:
        return {}, 0.0
    z = peaks[valid] - step
    baseline = np.median(z[:step])
    if abs(baseline) > step or z[-1] - baseline < 2 * step:
        return {}, 0.0
    if np.any(np.maximum.accumulate(z) - z > step) or np.any(np.diff(z) > 2 * step):
        return {}, 0.0
    # Centre the measured curve on the known chin and invert the monotone
    # run. Interpolate through the middle of each horizontal plateau.
    rows, first, counts = np.unique(np.maximum.accumulate(z) - baseline, return_index=True, return_counts=True)
    widths = 0.5 * (valid[first] + valid[first + counts - 1])
    levels = np.arange(int(rows[-1]) + 1)
    curve = np.interp(levels, rows, widths)
    curve = np.minimum(curve, half_widths[chin + levels])
    return {chin + int(r): float(w) for r, w in zip(levels, curve)}, float(np.median(strength[valid]) / max(noise, 0.01))
