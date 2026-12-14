# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local shape matching for supported hems in a moving cloth bake."""

import heapq

import numpy as np


def _rim_vertices(obj, triangles, pins):
    """Prefer the pattern's hem. For unmarked tubes, use free closed rims only."""
    groups = getattr(obj, "vertex_groups", None)
    tag = groups.get("angelo_hem") if groups is not None else None
    if tag is not None:
        return [v.index for v in obj.data.vertices if not pins[v.index]
                and any(g.group == tag.index and g.weight > 0 for g in v.groups)]
    pairs = np.concatenate([triangles[:, (i, (i+1) % 3)] for i in range(3)])
    edges, counts = np.unique(np.sort(pairs, axis=1), axis=0, return_counts=True)
    neighbors = {}
    for a, b in edges[counts == 1]:
        neighbors.setdefault(a, []).append(b)
        neighbors.setdefault(b, []).append(a)
    seen, rim = set(), []
    for root in neighbors:
        if root in seen:
            continue
        loop, stack = [], [root]
        while stack:
            v = stack.pop()
            if v not in seen:
                seen.add(v)
                loop.append(v)
                stack.extend(neighbors[v])
        if all(len(neighbors[v]) == 2 and not pins[v] for v in loop):
            rim.extend(loop)
    return rim


def _neighborhood(root, graph, radius):
    """Follow sewn mesh edges, never spatial proximity across a pleat or leg."""
    best, queue = {root: 0.}, [(0., root)]
    while queue:
        distance, i = heapq.heappop(queue)
        if distance > best[i]:
            continue
        for j, length in graph.get(i, ()):
            d = distance + length
            if d < best.get(j, radius):
                best[j] = d
                heapq.heappush(queue, (d, j))
    return best


def _patches(rest, edges, pins, depth, rim, reach):
    graph = {}
    lengths = np.linalg.norm(rest[edges[:, 1]] - rest[edges[:, 0]], axis=1)
    for (i, j), length in zip(edges, lengths):
        if not pins[i] and not pins[j]:
            graph.setdefault(i, []).append((j, length))
            graph.setdefault(j, []).append((i, length))
    covered = set()
    for root in rim:
        if root in covered or not np.isfinite(depth[root]):
            continue
        # A local fold spans several cantilever lengths. Do not couple the
        # whole panel to its bottom edge on very short garments.
        radius = min(6. * reach, depth[root] / 3.)
        if radius <= 0.:
            continue
        patch = _neighborhood(root, graph, radius)
        if len(patch) < 3:
            continue
        covered.update(i for i, d in patch.items() if d < radius / 3.)
        yield list(patch), np.array(list(patch.values())) / radius


class HemSupport:
    """Overlapping patches keep local folds while the rim translates and rotates."""

    def __init__(self, rest, mass, patches, reach, paint, edges):
        # Pack variable-size patches once, leaving only 3x3 rotations per substep.
        indices, distances = zip(*patches)
        sizes = [len(idx) for idx in indices]
        self.start = np.cumsum([0] + sizes[:-1])
        self.patch = np.repeat(np.arange(len(sizes)), sizes)
        ids = np.concatenate(indices)
        self.vertices, self.scatter = np.unique(ids, return_inverse=True)
        taper = 1. - np.concatenate(distances)**2
        weights = taper * mass[ids]
        self.weights = (weights / np.add.reduceat(weights, self.start)[self.patch])[:, None]
        self.rest = rest[ids] - self._centers(rest[ids])[self.patch]
        self.weighted = self.rest * self.weights
        # Taper the total response at the inner edge, regardless of sampling density.
        self.blend = taper / np.maximum(1., np.bincount(self.scatter, weights=taper)[self.scatter])
        # An artist-facing approximation. Flexural rigidity per area density
        # scales as g * bending_length**3. Use a 15 mm reference fold to
        # convert that rigidity to a rate and integrate over the substep.
        rate = np.sqrt(9.80665 * reach**3 / .015**4)
        self.rate = rate * (np.sqrt(paint[self.vertices]) if paint is not None else 1.)
        local = np.full(len(rest), -1, dtype=np.int32)
        local[self.vertices] = np.arange(len(self.vertices))
        pairs = local[edges]
        self.i, self.j = pairs[(pairs >= 0).all(axis=1)].T
        band = rest[self.vertices]
        self.lengths = np.linalg.norm(band[self.j] - band[self.i], axis=1)
        masses = mass[self.vertices]
        self.share = masses[self.j] / (masses[self.i] + masses[self.j])
        # Never let the fold target move a point by an entire mesh interval.
        self.step = np.full(len(band), np.inf)
        for ends in (self.i, self.j):
            np.minimum.at(self.step, ends, .5 * self.lengths)

    def _centers(self, points):
        return np.add.reduceat(self.weights * points, self.start, axis=0)

    def project(self, pos, dt):
        points = pos[self.vertices][self.scatter]
        local = points - self._centers(points)[self.patch]
        covariance = np.add.reduceat(self.weighted[:, :, None] * local[:, None, :], self.start, axis=0)
        u, _, vt = np.linalg.svd(covariance)
        # Exclude reflections even when a moving collider flattens a fold.
        u[:, :, 2] *= np.where(np.linalg.det(u @ vt) < 0, -1., 1.)[:, None]
        goal = np.einsum("ni,nij->nj", self.rest, (u @ vt)[self.patch])
        correction = (goal - local) * self.blend[:, None]
        factor = -np.expm1(-dt * self.rate)
        delta = np.column_stack([np.bincount(self.scatter, weights=c) for c in correction.T])
        scale = np.minimum(factor, self.step / np.maximum(np.linalg.norm(delta, axis=1), 1.e-12))
        pos[self.vertices] += delta * scale[:, None]

    def resolve_contact(self, pos, surface, gap, radius):
        """Spread a leg's displacement along the band before the final surface check."""
        x = pos[self.vertices]
        _, normals, signed = surface.query(x, max_radius=radius)
        near = np.abs(signed) < radius
        if not np.any(near & (signed < gap)):
            return
        # Keep each contacted vertex outside its local tangent plane. A free
        # neighbor can take up the displacement instead of stretching one edge.
        planes = np.einsum("ij,ij->i", normals, x) + np.minimum(gap - signed, 2.5 * gap)
        planes[~near] = -np.inf
        for _ in range(8):
            penetration = np.maximum(0., planes - np.einsum("ij,ij->i", normals, x))
            x += normals * penetration[:, None]
            d = x[self.j] - x[self.i]
            length = np.sqrt(np.einsum("ij,ij->i", d, d))
            excess = length - self.lengths
            active = np.abs(excess) > .01 * self.lengths
            if not np.any(active):
                break
            i, j = self.i[active], self.j[active]
            share = self.share[active]
            delta = d[active] * (excess[active] / np.maximum(length[active], 1.e-10))[:, None]
            scale = 1. / np.maximum(1, np.bincount(i, minlength=len(x)) + np.bincount(j, minlength=len(x)))
            for axis, c in enumerate(delta.T):
                x[:, axis] += scale * (np.bincount(i, weights=share*c, minlength=len(x))
                                      - np.bincount(j, weights=(1.-share)*c, minlength=len(x)))
        pos[self.vertices] = x


def build_hem(obj, rest, triangles, edges, pins, depth, mass, length, support, paint=None):
    """Build only for attached cloth with a configured fabric and usable edge."""
    if support <= 0. or length <= 0. or not pins.any() or not len(triangles):
        return None
    rim = _rim_vertices(obj, triangles, pins)
    if not rim:
        return None
    reach = length * np.cbrt(support)
    patches = list(_patches(rest, edges, pins, depth, rim, reach))
    return HemSupport(rest, mass, patches, reach, paint, edges) if patches else None
