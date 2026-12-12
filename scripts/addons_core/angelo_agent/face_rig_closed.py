# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face features read from a closed face's surface (doc/angelo/face_expressions.rst). numpy only, no Blender.

A sculpted or generated head often has no eye or mouth openings and no eyeballs of its own; its features are still in
its surface, read across the face (side to side) from surface samples (``face_rig_mesh.surface_samples``) in the
head's own (across, up, forward) coordinates:

* **Eyes**: near the bridge of the nose, the front of the face across it rises from the inner corner of each eye to the
  bulge of the closed lids over the eyeball and falls to the temple. The eyes are the mirrored pair of those bulges
  that stands out most, at the height where it does.
* **Lips**: the two bumps of the middle profile just below the nose with the deepest groove between them.
* **Mouth corners**: along the lips' meeting line the face has a groove; the corners are where it fades out to either
  side.

Each returns None when the surface does not show the feature clearly, and the caller places it by proportion.
"""

import numpy as np

STEP = 0.02         # Eye spacings between samples across the face.
SLAB = 0.03         # Eye spacings: half the height of the strip read at one height.
EYE_REACH = (0.18, 0.75)   # Eye spacings from the middle line an eye's centre may be (an adult's: 0.5).
EYE_STANDS_OUT = 0.015     # Eye spacings an eye's bulge must stand above the dip between it and the bridge.
GROOVE_DEPTH = 0.008       # Eye spacings deep the lips' meeting line must be to be read.
GROOVE_END = 0.3           # Of its deepest: where the groove counts as faded, at the mouth's corners.


def across(sa, sb, sc, height, middle, reach, spacing):
    """(across positions, front-most forward value at each) of the strip ``SLAB`` high at ``height`` (NaN where it has
    no point and too few to fill in)."""
    grid = np.arange(middle - reach, middle + reach + 1e-12, STEP * spacing)
    sel = np.abs(sb - height) <= SLAB * spacing
    front = np.full(len(grid), np.nan)
    if sel.any():
        bins = np.clip(np.round((sa[sel] - grid[0]) / (STEP * spacing)).astype(int), 0, len(grid) - 1)
        np.fmax.at(front, bins, sc[sel])
    good = np.isfinite(front)
    if good.sum() >= 3:
        front = np.interp(np.arange(len(grid)), np.flatnonzero(good), front[good])
        front = np.convolve(np.pad(front, 1, mode="edge"), np.ones(3) / 3.0, mode="valid")
    return grid, front


def _bulge(grid, front, middle, spacing, side):
    """(position, how far it stands above the dip towards the middle) of the highest bump on one side, or None."""
    offsets = (grid - middle) * side
    best = None
    for k in range(1, len(grid) - 1):
        if not EYE_REACH[0] * spacing <= offsets[k] <= EYE_REACH[1] * spacing:
            continue
        if not (front[k] >= front[k - 1] and front[k] > front[k + 1]):
            continue
        inner = (offsets >= 0.0) & (offsets <= offsets[k])
        stands = front[k] - float(front[inner].min())
        if best is None or stands > best[1]:
            best = (grid[k], stands, front[k])
    return best


def eyes(sa, sb, sc, middle, guess_height, spacing, window=(-0.35, 0.15)):
    """(left across, right across, height, front at the eye, how far the lower bulge stands above its dip) of the
    clearest mirrored pair of eye bulges within ``window`` (eye spacings below and above the guessed height), or
    None."""
    best = None
    for height in guess_height + spacing * np.arange(window[0], window[1] + 0.01, 0.05):
        grid, front = across(sa, sb, sc, height, middle, EYE_REACH[1] * spacing + 0.1 * spacing, spacing)
        if np.isnan(front).all():
            continue
        left, right = _bulge(grid, front, middle, spacing, 1.0), _bulge(grid, front, middle, spacing, -1.0)
        if left is None or right is None:
            continue
        span = left[0] - right[0]
        if abs(left[0] + right[0] - 2.0 * middle) > 0.15 * span:
            continue
        stands = min(left[1], right[1])
        if stands >= EYE_STANDS_OUT * spacing and (best is None or stands > best[0]):
            best = (stands, left[0], right[0], float(height), 0.5 * (left[2] + right[2]))
    return None if best is None else best[1:] + best[:1]


def lips(heights, profile, bumps, nose_k, spacing, reach):
    """(upper, lower) profile indices: of the bumps within ``reach`` below the nose tip, the neighbouring pair with the
    deepest groove between them (the lips' meeting line), or None."""
    near = [k for k in bumps if heights[k] >= heights[nose_k] - reach * spacing]
    best = None
    for up, low in zip(near, near[1:]):
        depth = min(profile[up], profile[low]) - float(profile[up:low + 1].min())
        if best is None or depth > best[0]:
            best = (depth, up, low)
    return None if best is None else best[1:]


def corners(sa, sb, sc, middle, seam, spacing):
    """(left across, right across) where the lips' meeting-line groove fades out to either side, or None when the
    surface shows no groove there."""
    reach = 1.0 * spacing
    grid, at = across(sa, sb, sc, seam, middle, reach, spacing)
    _, above = across(sa, sb, sc, seam + 0.12 * spacing, middle, reach, spacing)
    _, below = across(sa, sb, sc, seam - 0.12 * spacing, middle, reach, spacing)
    groove = 0.5 * (above + below) - at
    centre = int(np.argmin(np.abs(grid - middle)))
    if not np.isfinite(groove[centre]):
        return None   # A strip may sample the cheeks alone. No centre from which to follow the groove.
    deepest = float(np.nanmax(groove[max(0, centre - 5):centre + 6]))
    if deepest < GROOVE_DEPTH * spacing or groove[centre] < GROOVE_END * deepest:
        return None
    ends = []
    for direction in (1, -1):
        k = centre
        while 0 < k < len(grid) - 1 and groove[k] >= GROOVE_END * deepest:
            k += direction
        ends.append(grid[k])
    return ends[0], ends[1]
