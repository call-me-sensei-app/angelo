# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate Insert Detail's staged topology, including open perimeters and cavity shells."""

from collections import Counter
from dataclasses import dataclass
from math import fsum, isclose, isfinite, tau

from .detail_insert_footprint import loop_triangles
from .detail_insert_mesh import FLOAT_EPSILON
from . import mesh_buffers


@dataclass
class Shell:
    faces: list
    origins: int
    closed: bool
    inward: bool
    triangles: list


@dataclass
class Topology:
    faces: int
    volume: float
    non_manifold: int
    defects: list
    shells: list
    pinched: bool

    @property
    def solid_shells(self):
        return sum(not shell.inward for shell in self.shells)


def _inward(triangles):
    """Sign of the tessellated shell volume, relative to one of its points."""
    import numpy as np

    points = np.asarray(triangles, dtype=np.float64)
    a, b, c = (points - points[0, 0]).transpose(1, 0, 2)
    return fsum(np.einsum("ij,ij->i", a, np.cross(b, c))) < 0.0


def topology(bm, origins=None):
    edges = [edge for edge in bm.edges if not edge.is_manifold]
    defects = [edge for edge in edges if not edge.is_wire]
    bm.faces.index_update()
    remaining = set(bm.faces)
    shells = []
    face_shells = {}
    while remaining:
        todo = [remaining.pop()]
        faces = []
        shell_origin = 0
        closed = True
        while todo:
            face = todo.pop()
            faces.append(face)
            face_shells[face.index] = len(shells)
            if origins is not None:
                shell_origin |= 2 if origins[face.index] < 0 else 1
            for edge in face.edges:
                closed &= edge.is_manifold
                for neighbor in edge.link_faces:
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        todo.append(neighbor)
        shells.append(Shell(faces, shell_origin, closed, False, []))
    for loops in loop_triangles(bm):
        shell = shells[face_shells[loops[0].face.index]]
        if shell.closed:
            shell.triangles.append(tuple(tuple(loop.vert.co) for loop in loops))
    for shell in shells:
        shell.inward = shell.closed and bool(shell.triangles) and _inward(shell.triangles)
    pinched = origins is not None and (any(edge.is_manifold and not edge.is_contiguous for edge in bm.edges) or
                                       any(vert.link_faces and not vert.is_manifold for vert in bm.verts))
    return Topology(len(bm.faces), abs(bm.calc_volume()), len(edges), defects, shells, pinched)


def _shell_triangles(shell):
    import numpy as np

    coords = np.asarray(shell.triangles, dtype=np.float64)
    return coords, coords.min(axis=(0, 1)), coords.max(axis=(0, 1))


def _encloses(triangles, point):
    """Strict winding containment. A point on a triangle can otherwise add an apparent half turn."""
    import numpy as np

    a, b, c = (triangles - point).transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    products = normal * a
    # The bound uses the sum of the three absolute products in the plane equation, independent of translation.
    on_plane = np.abs(products.sum(axis=1)) <= np.finfo(np.float64).eps * np.abs(products).sum(axis=1)
    coplanar = on_plane & np.any(normal, axis=1)
    if np.any(coplanar):
        normals = normal[coplanar]
        sides = [np.einsum("ij,ij->i", np.cross(start[coplanar], end[coplanar]), normals)
                 for start, end in ((a, b), (b, c), (c, a))]
        if np.any(np.logical_and.reduce([side >= 0.0 for side in sides])):
            return False
    lengths = tuple(np.linalg.norm(v, axis=1) for v in (a, b, c))
    if any(np.any(length == 0) for length in lengths):
        return False
    a, b, c = (v / length[:, None] for v, length in zip((a, b, c), lengths))
    dot = lambda x, y: np.einsum("ij,ij->i", x, y)
    numerator = dot(a, np.cross(b, c))
    denominator = 1 + dot(a, b) + dot(b, c) + dot(c, a)
    winding = abs(2 * fsum(np.arctan2(numerator, denominator)))
    return isclose(winding, 2 * tau, rel_tol=1e-6)


def attached(before, after):
    """A detail shell contributes to a joined surface, or bounds a cavity inside a joined solid."""
    mixed = [shell for shell in after.shells if shell.origins == 3]
    if not mixed or not 0 < after.solid_shells <= before.solid_shells:
        return False
    detail_only = [shell for shell in after.shells if shell.origins == 2]
    if not all(shell.inward for shell in detail_only):
        return False
    return not detail_only or _cavities_belong_to_joined_solids(after.shells)


def _cavities_belong_to_joined_solids(shells):
    """Associate inward shells with their immediate outward enclosure, including mixed void walls."""
    closed = {i: _shell_triangles(shell) for i, shell in enumerate(shells) if shell.closed and shell.triangles}
    containers = {}
    trees = {}
    for i, (triangles, low, high) in closed.items():
        point = triangles[0, 0]
        containers[i] = [j for j, (candidate, lo, hi) in closed.items()
                         if j != i and (lo < low).all() and (hi > high).all() and
                         _encloses(candidate, point) and not _shell_contact(i, j, closed, trees)]

    joined_solids = {i for i, shell in enumerate(shells) if shell.origins == 3 and not shell.inward}
    cavity_owner = {}
    for i in closed:
        if not shells[i].inward:
            continue
        owner = max(containers[i], key=lambda j: len(containers[j]), default=None)
        if owner is not None and not shells[owner].inward:
            cavity_owner[i] = owner
            if shells[i].origins == 3:
                joined_solids.add(owner)
    return all(cavity_owner.get(i) in joined_solids for i, shell in enumerate(shells) if shell.origins == 2)


def _shell_contact(first, second, shells, trees):
    import numpy as np
    from mathutils.bvhtree import BVHTree

    for index in (first, second):
        if index not in trees:
            triangles = shells[index][0]
            flat = triangles.reshape(-1, 3)
            trees[index] = (BVHTree.FromPolygons(flat.tolist(), [(i, i + 1, i + 2) for i in range(0, len(flat), 3)],
                                                 all_triangles=True), np.unique(flat, axis=0))
    a, av = trees[first]
    b, bv = trees[second]
    if a.overlap(b):
        return True
    # BVH triangle overlap tests crossing edges. An isolated contact or a coplanar point inside a face
    # needs the vertex-to-triangle test as well. One float32 spacing of the local shell spans the query error.
    scale = float(max(np.ptp(av, axis=0).max(), np.ptp(bv, axis=0).max()))
    return any(tree.find_nearest(point, FLOAT_EPSILON * scale)[0] is not None
               for points, tree in ((av, b), (bv, a)) for point in points)


def preserves_remote_faces(original, result, origins, part):
    """Exact may split a target face the detail's surface crosses and drop one its volume encloses. Every other
    target face, wherever it lies (an unrelated shell inside the detail's bounds, under a ring's hole), must keep
    its directed polygon and provenance: Exact's winding classification can otherwise erase it."""
    import numpy as np
    from mathutils.bvhtree import BVHTree

    points = np.empty(len(part.vertices) * 3, dtype=np.float32)
    mesh_buffers.read_positions(part, points)
    points = points.reshape(-1, 3)
    bounds = list(zip(points.min(axis=0).tolist(), points.max(axis=0).tolist()))
    part.calc_loop_triangles()
    corners = np.empty(len(part.loop_triangles) * 3, dtype=np.int32)
    part.loop_triangles.foreach_get("vertices", corners)
    corners = corners.reshape(-1, 3)
    triangles = points.astype(np.float64)[corners]
    part_tree = BVHTree.FromPolygons(points.tolist(), corners.tolist(), all_triangles=True)
    original.faces.index_update()   # FromBMesh reports face indices.
    crossed = {index for index, _other in BVHTree.FromBMesh(original).overlap(part_tree)}

    def cycle(face):
        positions = tuple(tuple(vert.co) for vert in face.verts)
        start = min(range(len(positions)), key=positions.__getitem__)
        return positions[start:] + positions[:start]

    remote = {}
    for face in original.faces:
        positions = [tuple(vert.co) for vert in face.verts]
        outside = any(all(p[axis] < low for p in positions) or all(p[axis] > high for p in positions)
                      for axis, (low, high) in enumerate(bounds))
        if outside or (face.index not in crossed and
                       not _inside_nonzero(triangles, np.asarray(inner_point(face), dtype=np.float64))):
            remote[face.index + 1] = cycle(face)
    for face in result.faces:
        origin = origins[face.index]
        if origin in remote and (remote[origin] is None or not _same_polygon(remote[origin], cycle(face))):
            return False
        if origin in remote:
            remote[origin] = None   # A second result polygon with this origin will fail the comparison.
    return all(polygon is None for polygon in remote.values())


def _inside_nonzero(triangles, point):
    """Inside by the nonzero winding rule Exact's self-union uses: overlapping kit shells wind a point inside
    both of them 2 turns, which the strict single-turn test reads as outside."""
    import numpy as np

    a, b, c = (triangles - point).transpose(1, 0, 2)
    lengths = tuple(np.linalg.norm(v, axis=1) for v in (a, b, c))
    if any(np.any(length == 0) for length in lengths):
        return False
    a, b, c = (v / length[:, None] for v, length in zip((a, b, c), lengths))
    dot = lambda x, y: np.einsum("ij,ij->i", x, y)
    winding = abs(2 * fsum(np.arctan2(dot(a, np.cross(b, c)), 1 + dot(a, b) + dot(b, c) + dot(c, a))))
    return winding >= 2 * tau * (1 - 1e-6)


def inner_point(face):
    """A point inside ``face`` itself: its largest tessellation triangle's centroid (a concave face's vertex median
    can lie in its cutout)."""
    triangles = [(abs((b.co - a.co).cross(c.co - a.co).length), (a.co + b.co + c.co) / 3)
                 for a, b, c in ((loops[0].vert, loops[1].vert, loops[2].vert) for loops in _face_triangles(face))]
    return max(triangles, key=lambda item: item[0])[1] if triangles else face.calc_center_median()


def _face_triangles(face):
    """The face's corners as triangles, by ear clipping (valid for concave faces too)."""
    loops = list(face.loops)
    if len(loops) == 3:
        return [loops]
    from mathutils.geometry import tessellate_polygon
    indices = tessellate_polygon([[loop.vert.co for loop in loops]])
    return [tuple(loops[i] for i in triangle) for triangle in indices]


def _same_polygon(before, after):
    """``after`` is ``before`` (both from their smallest corner) with, at most, extra vertices on its own edges:
    Exact splits the edge an untouched face shares with a face the seam crossed, so the shared edge stays
    manifold. Any other change of corners, order or orientation is not the same polygon."""
    from mathutils.geometry import intersect_point_line

    if after == before:
        return True
    corners = set(before)
    if not corners <= set(after):
        return False
    start = after.index(before[0])
    after = after[start:] + after[:start]
    index = 0
    for point in after:
        if point == before[index % len(before)]:
            index += 1
            continue
        a, b = before[(index - 1) % len(before)], before[index % len(before)]
        closest, factor = intersect_point_line(point, a, b)
        length = max(abs(x - y) for x, y in zip(a, b))
        scale = max(1.0, *map(abs, (*a, *b)))
        if not 0.0 < factor < 1.0 or max(abs(x - y) for x, y in zip(point, closest)) > 1e-5 * scale or not length:
            return False
    return index == len(before)


def _rounded_line_parameter(point, start, end, delta, length_squared):
    """Find a source-line position whose float32 rounding could produce `point`."""
    import numpy as np

    if point == start:
        return 0.0
    if point == end:
        return 1.0
    if not all(map(isfinite, point)):
        return None
    value = np.asarray(point, dtype=np.float32)
    with np.errstate(over="ignore"):
        below = np.nextafter(value, np.float32(-np.inf)).astype(np.float64)
        above = np.nextafter(value, np.float32(np.inf)).astype(np.float64)
    low, high = -float("inf"), float("inf")
    for i, step in enumerate(delta):
        if step == 0.0:
            if point[i] != start[i]:
                return None
            continue
        difference = point[i] - start[i]
        limits = ((difference + 0.5 * (below[i] - point[i])) / step,
                  (difference + 0.5 * (above[i] - point[i])) / step)
        low, high = max(low, min(limits)), min(high, max(limits))
    if low > high:
        return None
    projected = sum((value - origin) * step for value, origin, step in zip(point, start, delta)) / length_squared
    return min(max(projected, low), high)


def _overlap(source, result):
    """Carry one overlap back to both edges in their respective [0,1] parameter spaces."""
    start, end = (tuple(vert.co) for vert in source.verts)
    delta = tuple(b - a for a, b in zip(start, end))
    length_squared = sum(step * step for step in delta)
    if not length_squared:
        return None
    a, b = (_rounded_line_parameter(tuple(vert.co), start, end, delta, length_squared) for vert in result.verts)
    if a is None or b is None or a == b:
        return None
    low, high = max(min(a, b), 0.0), min(max(a, b), 1.0)
    if low >= high:
        return None
    return (low, high), tuple(sorted(((low - a) / (b - a), (high - a) / (b - a))))


def _covered(intervals):
    end = 0.0
    for start, stop in sorted(intervals):
        if abs(start - end) > FLOAT_EPSILON:
            return False
        end = max(end, stop)
    return end >= 1.0 - FLOAT_EPSILON


def preserves_boundaries(before, after, origins):
    """Use source face IDs to compare coverage of the original and result perimeters."""
    if not (before.defects or after.defects):
        return True
    source = {}
    coverage = {}
    incident_faces = {}
    for edge in before.defects:
        incident_faces[edge] = Counter(face.index + 1 for face in edge.link_faces)
        coverage[edge] = []
        for face in edge.link_faces:
            source.setdefault(face.index + 1, []).append(edge)
    for edge in after.defects:
        incident = Counter(origins[face.index] for face in edge.link_faces)
        candidates = {old for face_id in incident for old in source.get(face_id, ()) if incident_faces[old] == incident}
        intervals = []
        for old in candidates:
            if overlap := _overlap(old, edge):
                along_source, along_result = overlap
                intervals.append(along_result)
                coverage[old].append(along_source)
        if not _covered(intervals):
            return False
    return all(_covered(intervals) for intervals in coverage.values())
