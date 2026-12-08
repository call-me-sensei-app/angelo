# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Trace a continuous patch in the occupied projection of an Insert Detail operand."""

from collections import defaultdict
from math import fsum, hypot

from .detail_insert_mesh import FLOAT_EPSILON


def _side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _sides(polygon):
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        yield a, b, hypot(b[0] - a[0], b[1] - a[1])


def _contains(triangle, point, epsilon):
    return all(_side(a, b, point) >= -epsilon * length for a, b, length in _sides(triangle))


def _clip(points, polygon, epsilon=0.0):
    """Clip a convex polygon or segment against a counterclockwise polygon."""
    for a, b, length in _sides(polygon):
        if not points:
            break
        margin = epsilon * length
        clipped = []
        previous = points[-1]
        last_side = _side(a, b, previous) + margin
        for point in points:
            side = _side(a, b, point) + margin
            if (side >= 0) != (last_side >= 0):
                t = last_side / (last_side - side)
                clipped.append(tuple(x + t * (y - x) for x, y in zip(previous, point)))
            if side >= 0:
                clipped.append(point)
            previous, last_side = point, side
        points = clipped
    return points


def area(polygon):
    return 0.5 * fsum(_side(polygon[0], polygon[i], polygon[i + 1]) for i in range(1, len(polygon) - 1))


class Projection:
    """Broad phase for triangles in coordinates relative to the footprint: an exact float64 bounding-box overlap.
    A float32 BVH distance query missed points inside long sliver triangles (a lying cylinder's facets) by its own
    closest-point roundoff, so a broad phase that must never drop a candidate tests boxes in float64 instead."""

    def __init__(self, triangles, epsilon):
        import numpy as np

        self.triangles = list(triangles)
        corners = np.asarray(self.triangles, dtype=np.float64).reshape(-1, 3, 2)
        self.extent = float(np.abs(corners).max()) if len(corners) else 0.0
        self.epsilon = epsilon   # Containment and clipping stay local to the footprint's own precision.
        # The broad phase may over-include: pad its boxes by the coordinates' float32 spacing as well.
        pad = max(epsilon, FLOAT_EPSILON * self.extent)
        self._low = corners.min(axis=1) - pad if len(corners) else None
        self._high = corners.max(axis=1) + pad if len(corners) else None
        self._grid = self._index() if len(corners) > 256 else None

    def _index(self):
        """A uniform grid over the boxes (vectorized), so a query on a dense target reads a few cells, not every box.
        Boxes spanning many cells (long slivers) stay in a short list every query checks."""
        import numpy as np

        low, high = self._low.min(axis=0), self._high.max(axis=0)
        count = int(min(512, max(1, np.sqrt(len(self._low)))))
        size = (high - low) / count
        size[size <= 0.0] = 1.0
        first = np.clip(((self._low - low) / size).astype(np.int64), 0, count - 1)
        last = np.clip(((self._high - low) / size).astype(np.int64), 0, count - 1)
        span = last - first + 1
        cells = span[:, 0] * span[:, 1]
        wide = cells > 64
        small = np.flatnonzero(~wide)
        repeats = cells[small]
        boxes = np.repeat(small, repeats)
        within = np.arange(len(boxes)) - np.repeat(np.cumsum(repeats) - repeats, repeats)
        x = first[boxes, 0] + within % span[boxes, 0]
        y = first[boxes, 1] + within // span[boxes, 0]
        keys = x * count + y
        order = np.argsort(keys, kind="stable")
        return low, size, count, keys[order], boxes[order], np.flatnonzero(wide)

    @property
    def tree(self):
        return self._low   # Kept for callers that only test for an empty projection.

    def near(self, points):
        import numpy as np

        if self._low is None:
            return ()
        points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        low, high = points.min(axis=0), points.max(axis=0)
        candidates = None
        if self._grid is not None:
            origin, size, count, keys, boxes, wide = self._grid
            first = np.clip(((low - origin) / size).astype(np.int64), 0, count - 1)
            last = np.clip(((high - origin) / size).astype(np.int64), 0, count - 1)
            if (last - first + 1).prod() <= 1024:
                xs, ys = np.meshgrid(np.arange(first[0], last[0] + 1), np.arange(first[1], last[1] + 1))
                wanted = (xs * count + ys).ravel()
                starts, ends = np.searchsorted(keys, wanted), np.searchsorted(keys, wanted, side="right")
                candidates = np.unique(np.concatenate([boxes[a:b] for a, b in zip(starts, ends)] + [wide]))
        if candidates is None:
            candidates = np.arange(len(self._low))
        hits = np.all((self._low[candidates] <= high) & (self._high[candidates] >= low), axis=1)
        return candidates[hits].tolist()


def loop_triangles(bm):
    """``bm``'s tessellation with its face normals first brought up to date: BMesh tessellates with the stored
    normals (asserted valid natively), and Insert Detail moves, seals and transforms its meshes before reading."""
    bm.normal_update()
    return bm.calc_loop_triangles()


def pieces(part):
    """Label each face of ``part`` with its connected piece (faces joined through shared vertices)."""
    part.faces.index_update()
    label, count = {}, 0
    for start in part.verts:
        if start in label:
            continue
        label[start], stack = count, [start]
        while stack:
            for edge in stack.pop().link_edges:
                for vert in edge.verts:
                    if vert not in label:
                        label[vert] = count
                        stack.append(vert)
        count += 1
    return {face.index: label[face.verts[0]] for face in part.faces}


def projected_triangles(part, project, piece_of=None):
    """The projected, counter-clockwise tessellation of ``part``, per piece when ``piece_of`` labels faces."""
    triangles = defaultdict(dict)
    for loops in loop_triangles(part):
        tri = tuple(project(loop.vert.co) for loop in loops)
        signed = _side(*tri)
        if signed:
            piece = piece_of[loops[0].face.index] if piece_of is not None else 0
            triangles[piece].setdefault(tuple(sorted(tri)), tri if signed > 0 else tri[::-1])
    if piece_of is None:
        return list(triangles[0].values())
    return {piece: list(found.values()) for piece, found in triangles.items()}


class Footprint(Projection):
    """The union of occupied detail triangles, including holes."""

    def __init__(self, triangles, span):
        # One float32 relative spacing in this footprint's extent, for the BVH and cast boundary queries.
        super().__init__(triangles, FLOAT_EPSILON * span)

    def connected(self, surface, neighbors, anchor, casts, required):
        """Return reached cells and require area coverage of each original footprint triangle.

        A node is the intersection of one target triangle with one footprint triangle. A large
        target face can meet the footprint in disjoint pieces. Flooding just its face ID could
        use the face to leave the footprint and return elsewhere.
        """
        if self.tree is None:
            return None
        pieces = {}

        def clipped(index):
            if index not in pieces:
                target = surface.get(index)
                pieces[index] = ({i: poly for i in self.near(target)
                                  if area(poly := _clip(target, self.triangles[i])) > 0.0}
                                 if target is not None else {})
            return pieces[index]

        # The anchor and each cast name every target triangle their point lies in (see follow_patch).
        triangles, point = anchor
        pending = [(triangle, i) for triangle in triangles for i in clipped(triangle)
                   if _contains(self.triangles[i], point, self.epsilon)]
        reached = defaultdict(set)
        for index, piece in pending:
            reached[index].add(piece)
        while pending:
            index, piece = pending.pop()
            polygon = clipped(index)[piece]
            for other in self.near(polygon):
                if (other in clipped(index) and other not in reached[index] and
                        _clip(polygon, self.triangles[other], self.epsilon)):
                    reached[index].add(other)
                    pending.append((index, other))
            for adjacent, shared_edge in neighbors[index]:
                if piece in reached[adjacent] or piece not in clipped(adjacent):
                    continue
                crossing = _clip(shared_edge, self.triangles[piece])
                if len(set(crossing)) > 1:
                    reached[adjacent].add(piece)
                    pending.append((adjacent, piece))

        if any(not any(_contains(self.triangles[i], base, self.epsilon)
                       for target in targets for i in reached[target])
               for targets, base in casts):
            return None
        by_triangle = {index: [clipped(index)[piece] for piece in indices] for index, indices in reached.items()
                       if indices}
        coverage = defaultdict(list)
        for index, indices in reached.items():
            for piece in indices:
                if piece < required:
                    coverage[piece].append(area(clipped(index)[piece]))
        for i, triangle in enumerate(self.triangles[:required]):
            # A one-spacing strip around the triangle is the area uncertainty of the float32 queries.
            slack = self.epsilon * sum(length for _, _, length in _sides(triangle))
            if not coverage[i] or abs(fsum(coverage[i]) - area(triangle)) > slack:
                return None
        return by_triangle or None
