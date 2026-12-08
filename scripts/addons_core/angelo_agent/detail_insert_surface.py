# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conform the detail to one projected target sheet and verify its Exact seam against reached cells."""

from collections import defaultdict
from dataclasses import dataclass
from math import hypot
from sys import float_info

from .detail_insert_footprint import (Footprint, Projection, _clip, _contains, _side, _sides, area, loop_triangles,
                                     pieces, projected_triangles)
from .detail_insert_mesh import FLOAT_EPSILON

SINK = 0.01   # Sink the base by this fraction of the detail's size to avoid a coplanar union.


class FacingAway(Exception):
    """The detail's local Z points into the target: the back of a sheet is nearer its base than the surface it
    would join."""


@dataclass
class SurfaceTriangle:
    face: int
    vertices: tuple
    xy: tuple
    z: tuple
    normal: object
    # The largest height of its face's vertices off this triangle's plane: a point on ANY triangulation of the face
    # (Exact cuts a warped face along its own diagonals) lies within it of this plane, being an affine combination of
    # three of those vertices.
    warp: float = 0.0

    def height(self, xy):
        a, b, c = self.xy
        size = _side(a, b, c)
        u, v = _side(a, xy, c) / size, _side(a, b, xy) / size
        return self.z[0] + u * (self.z[1] - self.z[0]) + v * (self.z[2] - self.z[0])

    def height_margin(self, epsilon):
        """Propagate the positional error through the triangle's affine height function."""
        a, b, c = self.xy
        size = _side(a, b, c)
        u, v = self.z[1] - self.z[0], self.z[2] - self.z[0]
        dx = ((c[1] - a[1]) * u - (b[1] - a[1]) * v) / size
        dy = ((b[0] - a[0]) * v - (c[0] - a[0]) * u) / size
        return epsilon[2] + abs(dx) * epsilon[0] + abs(dy) * epsilon[1]


def _surface(original, coordinates, orientation, to_world_normal):
    """Use tessellation vertices so an n-gon's triangles retain their individual planes. The triangles facing away
    from the cast come back apart (``back``), only to tell a detail standing behind a sheet."""
    triangles, edges, back = [], defaultdict(list), []
    for loops in loop_triangles(original):
        verts = [loop.vert for loop in loops]
        indices = tuple(vert.index for vert in verts)
        a, b, c = (tuple(coordinates[i]) for i in indices)
        signed = _side(a, b, c)
        if signed * orientation < 0:
            ccw = (a, b, c) if signed > 0 else (c, b, a)
            back.append(SurfaceTriangle(0, indices, tuple(p[:2] for p in ccw), tuple(p[2] for p in ccw), None))
        if signed * orientation <= 0:
            continue
        normal = (verts[1].co - verts[0].co).cross(verts[2].co - verts[0].co)
        if not normal.length_squared:
            continue
        xyz = (a, b, c) if signed > 0 else (c, b, a)
        triangle = SurfaceTriangle(loops[0].face.index + 1, indices, tuple(p[:2] for p in xyz),
                                   tuple(p[2] for p in xyz), (to_world_normal @ normal).normalized())
        if len(loops[0].face.verts) > 3:
            triangle.warp = max(abs(coordinates[vert.index][2] - triangle.height(tuple(coordinates[vert.index][:2])))
                                for vert in loops[0].face.verts)
        i = len(triangles)
        triangles.append(triangle)
        for j, vert in enumerate(indices):
            edges[tuple(sorted((vert, indices[j - 1])))].append(i)
    blocked = {tuple(sorted(vert.index for vert in edge.verts)) for edge in original.edges
               if not edge.is_manifold or not edge.is_contiguous}
    neighbors = defaultdict(list)
    for edge, adjacent in edges.items():
        if len(adjacent) == 2 and edge not in blocked:
            a, b = adjacent
            segment = tuple(tuple(coordinates[i, :2]) for i in edge)
            neighbors[a].append((b, segment))
            neighbors[b].append((a, segment))
    return triangles, neighbors, back


def _single_sheet(projection, triangles, cells):
    """Reached triangles must agree wherever occupied cells overlap, including along their boundaries."""
    for i, pieces in cells.items():
        a = triangles[i]
        for polygon in pieces:
            for j in projection.near(polygon):
                if j <= i or j not in cells:
                    continue
                b = triangles[j]
                if len(set(a.vertices) & set(b.vertices)) == 2:
                    # Two co-oriented projected triangles sharing an edge are on opposite sides of it.
                    # A folded pair has equal directed edge orders in projection and needs the overlap test.
                    shared = set(a.xy) & set(b.xy)
                    if len(shared) == 2:
                        start, end = shared
                        if _side(start, end, next(p for p in a.xy if p not in shared)) * _side(
                                start, end, next(p for p in b.xy if p not in shared)) < 0:
                            continue
                for other in cells[j]:
                    intersection = _clip(polygon, other)
                    if not intersection:
                        continue
                    # Roundoff of the projected polygon area scales with the clip operands. This is a
                    # floating-point error bound for cross products and addition, independent of mesh units.
                    scale = max(hypot(x - polygon[0][0], y - polygon[0][1]) for x, y in (*polygon, *other))
                    area_error = float_info.epsilon * len(intersection) * scale * scale
                    if area(intersection) > area_error:
                        return False
                    for xy in intersection:
                        z_a, z_b = a.height(xy), b.height(xy)
                        if abs(z_a - z_b) > FLOAT_EPSILON * max(map(abs, (*a.z, *b.z))):
                            return False
    return True


def _interval(a, b, polygon, margin):
    """Segment parameters lying within a convex cell."""
    low, high = 0.0, 1.0
    for start, end, length in _sides(polygon):
        first, last = (_side(start, end, point) + length * margin for point in (a, b))
        if first < 0.0 and last < 0.0:
            return None
        if first < 0.0:
            low = max(low, first / (first - last))
        if last < 0.0:
            high = min(high, first / (first - last))
    return (low, high) if low <= high else None


@dataclass
class Patch:
    linear: object
    offset: object
    cells: dict

    def covers(self, face, edge):
        """Check the entire seam edge against tessellated cells from its source face."""
        import numpy as np

        points = np.array([tuple(vert.co) for vert in edge.verts], dtype=np.float32)
        projected = points.astype(np.float64) @ self.linear.T + self.offset
        a, b = projected
        # Exact rounds the target-local intersection to float32. Project one spacing from each axis
        # independently, so a distant X translation cannot become a tolerance along Z.
        rounding = np.abs(self.linear) @ np.max(np.abs(np.spacing(points)), axis=0)
        # The cell boundaries carry the float32 rounding of the coordinates they were made from too (the conformed
        # detail and the target, at the scale of the cells and of the placement offset): a seam on the footprint's
        # rim sits on a boundary, a spacing or two either side of it.
        scale = self.__dict__.get("_scale")
        if scale is None:
            scale = self.__dict__["_scale"] = max(
                float(np.abs(self.offset[:2]).max()),   # Only the XY placement reaches the XY cell tests.
                max((abs(c) for cells in self.cells.values() for _tri, polygon in cells for point in polygon
                     for c in point), default=0.0))
        margin = hypot(*rounding[:2]) + 4.0 * FLOAT_EPSILON * scale
        intervals = []
        for triangle, polygon in self.cells.get(face, ()):
            interval = _interval(a, b, polygon, margin)
            if interval is None:
                continue
            error = (triangle.height_margin(rounding) + float_info.epsilon * max(map(abs, triangle.z)) +
                     triangle.warp)
            endpoints = (a + t * (b - a) for t in interval)
            if all(abs(point[2] - triangle.height(point)) <= error for point in endpoints):
                intervals.append(interval)
        covered = 0.0
        for low, high in sorted(intervals):
            if low > covered:
                return False
            covered = max(covered, high)
        return covered >= 1.0


def follow_patch(original, part, detail_to_world, target_to_world, size, normal_layer):
    """Intersect an axis cast by solving the heights of its projected triangles directly."""
    import numpy as np
    from mathutils import Vector

    detail = np.array(detail_to_world, dtype=np.float64)
    target = np.array(target_to_world, dtype=np.float64)
    try:
        world_to_detail = np.linalg.inv(detail[:3, :3])
    except np.linalg.LinAlgError:
        return None
    linear = world_to_detail @ target[:3, :3]
    target_offset = world_to_detail @ (target[:3, 3] - detail[:3, 3])
    part_points = np.array([tuple(vert.co) for vert in part.verts])
    low, high = part_points.min(axis=0), part_points.max(axis=0)
    center = (low + high) * 0.5
    # The base is the local XY plane when it meets the detail. A detail lying wholly off it (its origin moved away,
    # as applying Location does) has no base there: its lowest point is the base instead.
    center[2] = 0.0 if low[2] <= 0.0 <= high[2] else low[2]
    offset = target_offset - center
    span = hypot(*(high - low)[:2])
    if not span:
        return None

    def part_xy(co):
        return co.x - center[0], co.y - center[1]

    # Each disjoint piece of the detail (a vent's slats) anchors and floods its own patch by the rules one piece
    # follows: the gaps between pieces are no part of any footprint, so no flood can cross them.
    piece_of = pieces(part)
    base_triangles = projected_triangles(part, part_xy, piece_of)
    piece_points = defaultdict(set)
    for face in part.faces:
        piece_points[piece_of[face.index]].update(part_xy(vert.co) for vert in face.verts)
    original.verts.index_update()
    original.faces.index_update()
    vertices = np.array([tuple(vert.co) for vert in original.verts])
    coordinates = vertices @ linear.T + offset
    triangles, neighbors, back = _surface(original, coordinates, np.linalg.det(linear),
                                    target_to_world.to_3x3().inverted().transposed())
    surface = {i: triangle.xy for i, triangle in enumerate(triangles)}
    projection = Projection(surface.values(), FLOAT_EPSILON * span)
    up_axis = detail_to_world.to_3x3().col[2]
    up_scale = up_axis.length
    if not up_scale:
        return None
    up = up_axis.normalized()
    reach = 4.0 * size / up_scale
    hits, ties = {}, {}
    for xy in set(map(part_xy, (vert.co for vert in part.verts))):
        candidates = [(abs(z), i, z) for i in projection.near((xy,))
                      if _contains(surface[i], xy, projection.epsilon) and abs(z := triangles[i].height(xy)) <= reach]
        if not candidates:
            return None
        # A triangle that really contains the point wins over one admitted only by the tolerance (a nearer face just
        # past a step's edge), whatever their heights.
        inside = [hit for hit in candidates if _contains(surface[hit[1]], xy, 0.0)]
        hits[xy] = min(inside or candidates)
        # A cast point on a shared edge or vertex lies in every triangle around it at the same height, and any of
        # them may be the one that overlaps the footprint: keep them all, not just the lowest index.
        nearest = hits[xy][2]
        tolerance = FLOAT_EPSILON * (abs(nearest) + span)
        # Only triangles that share a vertex with the nearest one: two pieces that merely touch along a cut (separate
        # vertex IDs) are not one sheet, and the flood from either must reach the footprint on its own.
        shared = set(triangles[hits[xy][1]].vertices)
        ties[xy] = tuple(i for _, i, z in candidates
                         if abs(z - nearest) <= tolerance and shared & set(triangles[i].vertices))
    for vert in part.verts:
        xy = part_xy(vert.co)
        _, index, z = hits[xy]
        height = (vert.co.z - center[2]) * up_scale - SINK * size
        hit = detail[:3, :3] @ (np.array((*xy, z)) + center) + detail[:3, 3]
        outward = triangles[index].normal
        vert.co = Vector(hit) + outward * height
        if normal_layer is not None:
            bend = up.rotation_difference(outward)
            for loop in vert.link_loops:
                loop[normal_layer] = bend @ loop[normal_layer]

    # Normal-directed walls spread on convex targets. Keep the original occupied projection and include the
    # conformed walls, then require all their reached cells to describe the same sheet.
    def world_xy(co):
        return tuple((world_to_detail @ (np.array(co) - detail[:3, 3]) - center)[:2])

    conformed = projected_triangles(part, world_xy, piece_of)
    cells = defaultdict(list)
    for piece, points in piece_points.items():
        base = min(points, key=lambda xy: (hits[xy][0], xy))
        footprints = [*base_triangles.get(piece, ()), *conformed.get(piece, ())]
        reached = Footprint(footprints, span).connected(surface, neighbors, (ties[base], base),
                                                        [(ties[xy], xy) for xy in points],
                                                        len(base_triangles.get(piece, ())))
        if not reached:
            return None
        for i, polygons in reached.items():
            cells[i].extend(polygons)
    if not cells or not _single_sheet(projection, triangles, cells):
        return None
    # After the patch checks (a refusal there names the real problem): along each cast, the surface nearest the
    # detail's authored base must face it (a front face). A back face nearer than the surface it would join means
    # the detail stands on the far side of a sheet, its local Z into the target (rotation applied on an underside,
    # partly embedded through it, or under a thin panel), and the cast would carry it through to join there.
    # Nearer beyond rounding: at an equal distance the detail's own +Z says which way is out. Checked at the
    # detail's vertex casts and inside its occupied footprint (a back face over a pocket between the casts).
    if back:
        behind = Projection((triangle.xy for triangle in back), FLOAT_EPSILON * span)

        def front_height(xy):
            heights = [triangles[i].height(xy) for i in projection.near((xy,))
                       if _contains(surface[i], xy, projection.epsilon)]
            return min(heights, key=abs) if heights else None

        def facing_away(xy, back_height, front):
            return front is not None and abs(back_height) < abs(front) - 4 * FLOAT_EPSILON * max(abs(front), span)

        for xy, (_, _, z) in hits.items():
            if any(_contains(back[i].xy, xy, behind.epsilon) and facing_away(xy, back[i].height(xy), z)
                   for i in behind.near((xy,))):
                raise FacingAway
        # Over the overlap of each back face with each footprint cell: the corners and centres of both, and of every
        # piece of the overlap clipped again to each front face over it (a recess crossing the footprint has no
        # back-face or footprint corner inside the other). The nearest front is taken at every sample, so a front
        # nearer than the back face anywhere sampled clears it there.
        def centre(polygon):
            return tuple(sum(c) / len(polygon) for c in zip(*polygon))

        for cell in (cell for cells_of_piece in base_triangles.values() for cell in cells_of_piece):
            for i in behind.near(cell):
                sheet = back[i]
                # Every candidate's own corners and centres (within the containment tolerance, as before), then the
                # clipped pieces where the strict overlap has area.
                samples = [*sheet.xy, *cell, centre(sheet.xy), centre(cell)]
                overlap = _clip(list(sheet.xy), cell)
                if len(overlap) >= 3:
                    samples += [*overlap, centre(overlap)]
                    for j in projection.near(overlap):
                        piece = _clip(overlap, surface[j])
                        if len(piece) >= 3:
                            samples += [*piece, centre(piece)]
                for xy in samples:
                    if (_contains(cell, xy, behind.epsilon) and _contains(sheet.xy, xy, behind.epsilon) and
                            facing_away(xy, sheet.height(xy), front_height(xy))):
                        raise FacingAway

    by_face = defaultdict(list)
    for i, polygons in cells.items():
        triangle = triangles[i]
        by_face[triangle.face].extend((triangle, polygon) for polygon in polygons)
    return Patch(linear, offset, by_face)


def seam_on_patch(result, origins, patch):
    """Every shared target/detail edge must lie on the reached part of its own source face."""
    has_seam = False
    for edge in result.edges:
        faces = [origins[face.index] for face in edge.link_faces]
        if any(origin < 0 for origin in faces) and any(origin > 0 for origin in faces):
            has_seam = True
            if any(not patch.covers(origin, edge) for origin in faces if origin > 0):
                return False
    return has_seam
