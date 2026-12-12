# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Continuous contact queries on linearly moving guide faces in head space."""

import numpy as np


def _expand(a, b, offsets):
    """Expand overlapping parent pairs into their Cartesian product of children."""
    size = np.diff(offsets)
    counts = size[a] * size[b]
    end = np.cumsum(counts)
    if end[-1] > 4_000_000:
        raise ValueError("Too many swept candidates. Reduce the simulated selection or shorten the contact region")
    index = np.repeat(np.arange(len(a)), counts)
    inner = np.arange(end[-1]) - (end - counts)[index]
    right = b[index]
    return offsets[a[index]] + inner // size[right], offsets[right] + inner % size[right]


def _overlap(a, b, lo, hi, margin):
    mask = np.ones(len(a), dtype=bool)
    for x, y in zip(lo.T, hi.T):
        mask &= (x[a] <= y[b] + margin) & (x[b] <= y[a] + margin)
    return a[mask], b[mask]


def _split(offsets):
    """Subdivide long runs so a single box overlap does not expand to all leaf pairs."""
    groups = np.concatenate([np.arange(a, b, 4) for a, b in zip(offsets, offsets[1:])])
    return np.r_[groups, offsets[-1]], np.searchsorted(groups, offsets)


class Surface:
    """Group the selected polygons by lock and section for swept box culling."""

    def __init__(self, sections, faces, start):
        self.ids = []
        self.owners = []
        self.rows = []
        self.offsets = []
        indices, bands, locks = [], [], [0]
        for i, (section, polygons) in enumerate(zip(sections, faces, strict=True)):
            arc = np.r_[0., np.linalg.norm(np.diff(section.center, axis=0), axis=1).cumsum()]
            row = section.row
            selected = np.flatnonzero(arc[row] >= start * arc[-1])
            lookup = np.full(len(row), -1, dtype=int)
            lookup[selected] = np.arange(len(selected)) + len(self.rows)
            self.ids.append(selected)
            self.owners.extend([i] * len(selected))
            self.rows.extend(row[selected])
            self.offsets.extend(section.offset[selected])
            groups = {}
            for face in polygons:
                if any(lookup[v] < 0 for v in face):
                    continue
                if len(face) > 4 and all(row[v] == 0 for v in face):
                    # A welded, rigid root cap may be a single polygon.
                    a = lookup[face[0]]
                    groups.setdefault(0, []).extend([a, lookup[v], lookup[w], lookup[w]]
                                                     for v, w in zip(face[1:], face[2:]))
                    continue
                if not 3 <= len(face) <= 4:
                    raise ValueError(f"Guide {i} needs triangles or quads in the contact region")
                corners = [lookup[v] for v in face]
                groups.setdefault(min(row[v] for v in face), []).append(corners + [corners[-1]] * (4-len(face)))
            if not groups:
                raise ValueError(f"Guide {i} has no complete faces. Reduce start_arc")
            for k in sorted(groups):
                bands.append(len(indices))
                indices.extend(groups[k])
            locks.append(len(bands))
        self.faces = np.asarray(indices)
        self.owners = np.asarray(self.owners)
        self.rows = np.asarray(self.rows)
        self.offsets = np.asarray(self.offsets)
        self.levels = (*_split(np.array([*bands, len(indices)])), *_split(np.asarray(locks)))
        self.pairs = np.triu_indices(len(sections), 1)

    def exclude(self, pairs):
        a, b = self.pairs
        keep = np.array([(i, j) not in pairs for i, j in zip(a, b)], dtype=bool)
        self.pairs = a[keep], b[keep]

    def candidates(self, previous, current, margin):
        # Minima and maxima of a linear vertex trajectory lie at the endpoints.
        lo, hi = np.minimum(previous, current), np.maximum(previous, current)
        x, y, z, w = self.faces.T
        low = np.minimum(np.minimum(lo[x], lo[y]), np.minimum(lo[z], lo[w]))
        high = np.maximum(np.maximum(hi[x], hi[y]), np.maximum(hi[z], hi[w]))
        levels = []
        for offsets in self.levels:
            levels.append((offsets, low, high))
            low = np.minimum.reduceat(low, offsets[:-1], axis=0)
            high = np.maximum.reduceat(high, offsets[:-1], axis=0)
        a, b = _overlap(*self.pairs, low, high, margin)
        for offsets, low, high in reversed(levels):
            if not len(a):
                break
            a, b = _overlap(*_expand(a, b, offsets), low, high, margin)
        return self.faces[a], self.faces[b]


_EDGES = np.triu_indices(4, 1)


def _axes(p):
    # The convex cover of a bent quad includes both triangulations.
    edges = p[:, _EDGES[0]] - p[:, _EDGES[1]]
    normals = np.cross(edges[:, [0, 0, 1, 3]], edges[:, [1, 2, 2, 4]])
    # In-plane normals also separate coplanar polygons.
    lateral = np.cross(edges[:, [0, 3, 5, 2]], normals[:, :1])
    return edges, np.concatenate([normals, lateral], axis=1)


def _separating_plane(left, right):
    a, u = _axes(left)
    b, v = _axes(right)
    sides = np.cross(a[:, :, None], b[:, None]).reshape(len(a), -1, 3)
    axes = np.concatenate([u, v, sides], axis=1)
    axes /= np.maximum(np.linalg.norm(axes, axis=2, keepdims=True), 1.e-24)
    first = np.einsum('ijk,ilk->ijl', left, axes)
    second = np.einsum('ijk,ilk->ijl', right, axes)
    distances = np.concatenate([first.min(1) - second.max(1),
                                second.min(1) - first.max(1)], axis=1)
    k = distances.argmax(1)
    idx = np.arange(len(a))
    normal = axes[idx, k % axes.shape[1]]
    normal[k >= axes.shape[1]] *= -1.
    return distances[idx, k], normal


def project(points, normal):
    return np.einsum('ijk,ik->ij', points, normal)


_DIRECTIONS = np.array([[1., i, j] for i in (-1, 0, 1) for j in (-1, 0, 1)] +
                       [[0., 1., i] for i in (-1, 0, 1)] + [[0., 0., 1.]])
_DIRECTIONS /= np.linalg.norm(_DIRECTIONS, axis=1, keepdims=True)


def _intervals(points, left, right):
    a = points[left] @ _DIRECTIONS.T
    b = points[right] @ _DIRECTIONS.T
    return np.concatenate([a.min(1) - b.max(1), b.min(1) - a.max(1)], axis=1)


def advance(previous, current, left, right, margin):
    """Conservatively advance between linear shape keys without temporal sampling."""
    # At any intermediate time the gap along a fixed normal is at least
    # the linear interpolation of its endpoint gaps. Advance to that bound,
    # then look for a new separating plane. Treat exhaustion as contact.
    # Bound working memory even when many surfaces meet at rest.
    contacts = []
    for start in range(0, len(left), 2048):
        batch = slice(start, start + 2048)
        contacts.extend(_advance(previous, current, left[batch], right[batch], margin))
    if contacts:
        return tuple(np.concatenate(part) for part in zip(*contacts))
    return None


def _advance(previous, current, left, right, margin):
    # A cheap common axis often suffices before computing feature axes.
    same = (_intervals(previous, left, right) > margin) & (_intervals(current, left, right) > margin)
    keep = ~same.any(1)
    left, right = left[keep], right[keep]
    start = np.zeros(len(left))
    contacts = []
    for attempt in range(12):
        if not len(left):
            break
        p, q = current[left], current[right]
        t = start[:, None, None]
        gap, normal = _separating_plane((1. - t) * previous[left] + t*p, (1. - t) * previous[right] + t*q)
        final = project(p, normal).min(1) - project(q, normal).max(1)
        hit = (gap <= margin + 1.e-9) | (attempt == 11)
        if hit.any():
            contacts.append((left[hit], right[hit], start[hit], normal[hit], final[hit]))
        keep = (~hit) & (final <= margin)
        left, right = left[keep], right[keep]
        step = (1. - start[keep]) * (gap[keep] - margin) / (gap[keep] - final[keep])
        start = start[keep] + step
    return contacts
