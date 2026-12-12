# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tension-only constraints for moving cloth. All distances are in world metres."""

import numpy as np


def _length(delta):
    return np.sqrt(np.einsum("ij,ij->i", delta, delta))


def _continuations(rest, edges):
    """Pair incident edges into roughly straight runs in the rest mesh."""
    start, end = np.vstack((edges, edges[:, ::-1])).T
    delta = rest[end] - rest[start]
    tangent = delta / np.maximum(_length(delta)[:, None], 1.e-9)
    degree = np.bincount(start, minlength=len(rest))
    offsets = np.cumsum(degree) - degree
    # Stop at poles. Limit setup work even for a large fan of triangles.
    eligible = np.flatnonzero((degree[end] >= 2) & (degree[end] <= 8))
    at = end[eligible]
    col = np.arange(8)
    choices = np.argsort(start, kind="stable")[offsets[at, None] + col % degree[at, None]]
    score = np.einsum("ik,ijk->ij", tangent[eligible], tangent[choices])
    score[col >= degree[at, None]] = -1.
    winner = score.argmax(axis=1)
    row = np.arange(len(at))
    # Continue within about 37 degrees. Avoid arbitrary branches at forks.
    top = score[row, winner]
    score[row, winner] = -1.
    good = (top > .8) & (top > score.max(axis=1) + 1.e-6)
    link = np.full(len(start), -1, dtype=np.int32)
    link[eligible[good]] = choices[row[good], winner[good]]
    reverse = np.roll(np.arange(len(start)), len(edges))
    valid = np.flatnonzero(link >= 0)
    mutual = link[reverse[link[valid]]] == reverse[valid]
    link[valid[~mutual]] = -1
    return start, end, link


def tension_spans(rest, edges, lengths, tolerance, inv_mass):
    """Precompute nested spans of 2, 4, ... 32 edges with painted stretch allowances."""
    if not len(edges):
        return []
    start, end, link = _continuations(rest, edges)
    reach = np.tile(lengths * (1. + tolerance), 2)
    spans = []
    for _ in range(5):
        # Double path lengths by joining two adjacent spans. Mutual links
        # allow each path to be emitted just once, regardless of edge order.
        valid = link >= 0
        if not np.any(valid):
            break
        end = np.where(valid, end[link], -1)
        reach = reach + reach[link]
        link = np.where(valid, link[link], -1)
        keep = (end > start) & ((inv_mass[start] + inv_mass[end]) > 0.)
        # Long arcs around a tube have ample slack. Leave them to shorter spans.
        keep &= _length(rest[end] - rest[start]) > .6 * reach
        a, b = start[keep], end[keep]
        if len(a):
            spans.append((a, b, reach[keep], inv_mass[a] / (inv_mass[a] + inv_mass[b])))
    return spans[::-1]


def _pull(pos, a, b, limit, share, relaxation):
    """Mass-weighted Jacobi projection of tensile strain. Slack spans may fold."""
    delta = np.take(pos, b, axis=0) - np.take(pos, a, axis=0)
    length = _length(delta)
    use = length > limit
    if not np.any(use):
        return False
    i, j = a[use], b[use]
    correction = delta[use] * (1. - limit[use] / length[use])[:, None]
    w = share[use]
    n = len(pos)
    scale = relaxation / np.maximum(1, np.bincount(i, minlength=n) + np.bincount(j, minlength=n))
    for axis, c in enumerate(correction.T):
        pos[:, axis] += scale * (np.bincount(i, weights=c*w, minlength=n)
                                - np.bincount(j, weights=c*(1. - w), minlength=n))
    return True


def spread_tension(pos, spans):
    """Transfer tension over many edges before solving local stretch and bending."""
    for span in spans:
        _pull(pos, *span, 1.)


def relax_contact(pos, local, free, surface, gap, radius, iterations):
    """Let the sheet slide along contact planes while sharing tension with free neighbors."""
    a, b, limit, _ = local
    # Skip the extra solve on unloaded cloth. The regular final clearance
    # pass still handles first contact, smoothed faces and open edges.
    size = _length(np.take(pos, b, axis=0) - np.take(pos, a, axis=0))
    if not np.any(size > limit):
        return
    _, normals, sd = surface.query(pos, max_radius=radius)
    ids = np.flatnonzero(free & (np.abs(sd) < radius))
    normals = normals[ids]
    offset = np.einsum("ij,ij->i", normals, pos[ids]) + np.minimum(gap - sd[ids], 2.5 * gap)
    old = pos.copy()
    for it in range(iterations):
        previous = pos.copy()
        if not _pull(pos, *local, 1.2):
            break
        if it:
            pos += .5 * (previous - old)
        old = previous
        shortfall = offset - np.einsum("ij,ij->i", normals, pos[ids])
        pos[ids] += normals * np.maximum(0., shortfall)[:, None]
