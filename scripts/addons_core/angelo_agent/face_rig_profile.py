# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The face's middle line read from the front (doc/angelo/face_expressions.rst, "Landmarks"): its profile (the
front-most surface per height), how far it rises above the cheeks beside it, its bumps, the nose tip and the bridge.
numpy only; used by ``face_rig_landmarks``. Heights run from the head's top down, ``BINS`` of them.
"""

import numpy as np

BINS = 96              # Profile slices from the head's top to its bottom.
RELIEF_OFFSET = 0.14   # Of the head's width (about a third of the eye spacing): the cheeks beside the nose.
WIDE = 0.8             # Of the head's widest: the heights where the face's relief is read.


def profile(a, b, c, middle, half_band, bottom, top):
    """(heights, front-most c per height) along the middle line; NaN where the band has no point."""
    sel = (np.abs(a - middle) <= half_band) & (b >= bottom)
    heights = np.linspace(top, bottom, BINS)
    step = heights[0] - heights[1]
    front = np.full(BINS, np.nan)
    bins = np.clip(((top - b[sel]) / step).astype(int), 0, BINS - 1)
    np.fmax.at(front, bins, c[sel])
    valid = ~np.isnan(front)
    if valid.sum() < 3:   # Too few points near the middle line: the head's own front stands in.
        front[:] = float(c[b >= bottom].max())
    elif valid.sum() >= 3:
        front = np.interp(np.arange(BINS), np.flatnonzero(valid), front[valid])
        front = np.convolve(np.pad(front, 1, mode="edge"), np.ones(3) / 3.0, mode="valid")
    return heights, front


def rise(a, b, c, middle, width, bottom, top, offset=RELIEF_OFFSET, band=0.03):
    """Per profile height (``BINS``, top down): how far the middle line's front stands out of the front a little to
    either side, over the head's middle height where it is near its full width; NaN elsewhere."""
    heights = np.linspace(top, bottom, BINS)
    step = heights[0] - heights[1]
    keep = (b >= bottom) & (b < top - 0.1 * (top - bottom)) & (b > bottom + 0.1 * (top - bottom))

    def front(centre):
        sel = keep & (np.abs(a - centre) <= band * width)
        out = np.full(BINS, np.nan)
        np.fmax.at(out, np.clip(((top - b[sel]) / step).astype(int), 0, BINS - 1), c[sel])
        return out

    # Only where the head is near its full width: below it the neck, above it the crown, are narrower than the
    # offset, so the side bands would run off them (a neck read as a nose 10 times taller than any nose).
    wide = np.zeros(BINS, dtype=bool)
    bins = np.clip(((top - b) / step).astype(int), 0, BINS - 1)
    for k in range(BINS):
        sel = keep & (bins == k)
        wide[k] = sel.sum() >= 3 and np.ptp(a[sel]) >= WIDE * width
    mid, left, right = front(middle), front(middle + offset * width), front(middle - offset * width)
    return np.where(wide, mid - np.maximum(left, right), np.nan)   # NaN where a band has no point too.


def relief(rise, width):
    """A nose's height above the cheeks beside it, of the head's width: the middle line's largest rise."""
    rise = rise[np.isfinite(rise)]
    return float(rise.max()) / width if len(rise) else 0.0


def peaks(values):
    return [k for k in range(1, len(values) - 1) if values[k] >= values[k - 1] and values[k] > values[k + 1]]


def bridge(heights, profile, nose_k, top):
    """Index of the nose's bridge: the first dip of the profile going up from the nose tip, within the lower half of
    the way to the top (above it the forehead curves away), or None when the profile has no dip there."""
    limit = heights[nose_k] + 0.5 * (top - heights[nose_k])
    for k in range(nose_k - 1, 0, -1):
        if heights[k] > limit:
            break
        if profile[k] <= profile[k - 1] and profile[k] <= profile[k + 1] and profile[k] < profile[nose_k]:
            return k
    return None


def nose(heights, profile, eye_b, bottom, top, mouth_b):
    """Index of the nose tip: the profile's largest bump between the eyes (or the head's upper third) and the mouth
    (or its lower fifth). A fringe standing further forward than the nose inside that window is read as the nose
    (a documented limit: choosing the bump that stands out most of its cheeks instead was tried on the development
    sets and lost more faces than it fixed)."""
    hi = eye_b if eye_b is not None else bottom + 0.7 * (top - bottom)
    lo = mouth_b if mouth_b is not None else bottom + 0.2 * (top - bottom)
    window = np.flatnonzero((heights < hi) & (heights > lo))
    if not len(window):
        window = np.arange(len(heights))
    return int(window[np.argmax(profile[window])])
