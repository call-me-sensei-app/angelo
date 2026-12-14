# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Resolve a small local fold by compressing a lock around its original guide."""

import numpy as np


def intersections(tree, faces):
    """Ignore polygons with a shared vertex. Report each non-adjacent pair once."""
    return [(i, j) for i, j in tree.overlap(tree) if i < j and not set(faces[i]).intersection(faces[j])]


def compress(points, rows, centers, amount):
    return points + (centers[rows] - points) * amount[rows, None]


def resolve(tree, faces, points, rows, centers, limit, build_tree):
    """Find a small, feathered correction within the artist's allowed section loss."""
    hits = intersections(tree, faces)
    if not hits:
        return None
    mask = np.zeros(int(rows.max()) + 1)
    index = np.arange(len(mask))
    for pair in hits:
        touched = [rows[v] for i in pair for v in faces[i]]
        lo, hi = min(touched), max(touched)
        offset = index - np.clip(index, lo, hi)
        mask = np.maximum(mask, np.exp(-.5 * (offset / 2.)**2))
    mask[0] = 0.

    def clears(amount):
        candidate = compress(points, rows, centers, mask * amount)
        return not intersections(build_tree(candidate, faces), faces)

    if not clears(limit):
        raise ValueError("Fold exceeds permitted section compression")
    low, high = 0., limit
    for _ in range(8):
        mid = (low + high) * .5
        if clears(mid):
            high = mid
        else:
            low = mid
    return mask * high
