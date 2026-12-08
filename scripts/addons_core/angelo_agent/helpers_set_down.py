# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Set Down: snapshot the evaluated scene, settle assemblies in memory, then commit the translations."""

from contextlib import nullcontext
from functools import cached_property
from operator import attrgetter

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from . import helpers_contact as contact, helpers_scene as scene, helpers_spec as spec
from .helpers_contact import CONTACT_TOL, _on_surface, _pca_basis, _point_on_triangle, _triangle_normal
from .helpers_origin import OriginPlan
from .helpers_spec import HelperError


def _closed_components(faces):
    """Triangles of closed shells. Parity needs two distinct faces per undirected edge."""
    if not len(faces):
        return
    edges = faces[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2)
    low, high = edges.min(axis=1), edges.max(axis=1)
    order = np.lexsort((high, low))
    a, b = low[order], high[order]
    starts = np.flatnonzero(np.r_[True, (a[1:] != a[:-1]) | (b[1:] != b[:-1])])
    paired = starts[np.diff(np.r_[starts, len(order)]) == 2]
    left, right = order[paired], order[paired + 1]
    proper = (left // 3 != right // 3) & (low[left] != high[left])
    left, right = left[proper], right[proper]
    neighbours = np.full(len(edges), -1, dtype=np.int32)
    neighbours[left], neighbours[right] = right // 3, left // 3
    neighbours = neighbours.reshape(-1, 3)
    open_faces = (neighbours < 0).any(axis=1)
    if open_faces.any() and not open_faces.all():
        todo = np.flatnonzero(open_faces).tolist()
        while todo:
            for neighbour in neighbours[todo.pop()]:
                if neighbour >= 0 and not open_faces[neighbour]:
                    open_faces[neighbour] = True
                    todo.append(neighbour)
    for seed in np.flatnonzero(~open_faces):
        if open_faces[seed]:
            continue
        component = [seed]
        open_faces[seed] = True
        for face in component:
            for neighbour in neighbours[face]:
                if not open_faces[neighbour]:
                    open_faces[neighbour] = True
                    component.append(neighbour)
        yield faces[component]


def _segments_intersect_2d(p1, q1, p2, q2, tol):
    if (max(p1[0], q1[0]) + tol < min(p2[0], q2[0]) or max(p2[0], q2[0]) + tol < min(p1[0], q1[0]) or
            max(p1[1], q1[1]) + tol < min(p2[1], q2[1]) or max(p2[1], q2[1]) + tol < min(p1[1], q1[1])):
        return False
    e1, e2 = q1 - p1, q2 - p2
    l1, l2 = float(np.hypot(*e1)), float(np.hypot(*e2))
    c1 = float(e2[0] * (p1[1] - p2[1]) - e2[1] * (p1[0] - p2[0]))
    c2 = float(e2[0] * (q1[1] - p2[1]) - e2[1] * (q1[0] - p2[0]))
    c3 = float(e1[0] * (p2[1] - p1[1]) - e1[1] * (p2[0] - p1[0]))
    c4 = float(e1[0] * (q2[1] - p1[1]) - e1[1] * (q2[0] - p1[0]))
    return not ((c1 > tol * l2 and c2 > tol * l2) or (c1 < -tol * l2 and c2 < -tol * l2)
                or (c3 > tol * l1 and c4 > tol * l1) or (c3 < -tol * l1 and c4 < -tol * l1))


def _segment_hits_triangle(p, q, triangle, tol):
    if _point_on_triangle(p, triangle, tol) or _point_on_triangle(q, triangle, tol):
        return True
    n = _triangle_normal(triangle)
    n_len = float(np.linalg.norm(n))
    if n_len == 0.0:
        return True   # Degenerate candidate from BVH overlap: keep conservative.
    unit_n = n / n_len
    dp, dq = float(unit_n @ (p - triangle[0])), float(unit_n @ (q - triangle[0]))
    if (dp > tol and dq > tol) or (dp < -tol and dq < -tol):
        return False
    if abs(dp) <= tol and abs(dq) <= tol:
        drop = int(np.argmax(np.abs(unit_n)))
        axes = [i for i in range(3) if i != drop]
        return any(_segments_intersect_2d(p[axes], q[axes], triangle[i, axes], triangle[(i + 1) % 3, axes], tol)
                   for i in range(3))
    return _point_on_triangle(p + (q - p) * float(np.clip(dp / (dp - dq), 0.0, 1.0)), triangle, tol)


def _triangles_intersect(first, second):
    """Exact float64 triangle-triangle intersection, filtering false positives from the float32 BVH overlap."""
    tol = CONTACT_TOL * max(float(np.abs(first).max()), float(np.abs(second).max()))
    u, v = first - first[0], second - first[0]
    return (any(_segment_hits_triangle(u[i], u[(i + 1) % 3], v, tol) for i in range(3))
            or any(_segment_hits_triangle(v[i], v[(i + 1) % 3], u, tol) for i in range(3)))


def _aabb_touch(points, faces, query):
    """Float64 surface contact with 6-axis world+PCA bounds and vectorized plane/OBB rejection."""
    return contact.surface_touch(points, faces, query, _on_surface)


class _Shell:
    def __init__(self, points, faces):
        vertices, inverse = np.unique(faces, return_inverse=True)
        self.points = points[vertices]
        self.faces = inverse.reshape(faces.shape)
        self.low, self.high = self.points.min(axis=0), self.points.max(axis=0)

    @cached_property
    def footprint(self):
        return contact.Footprint(self.points, self.faces)

    def inside(self, point):
        return ((self.low < point) & (point < self.high)).all() and self.footprint.inside(point)

    @cached_property
    def _bvh_frame(self):
        origin = self.points.mean(axis=0)
        basis = _pca_basis(self.points)
        rotated = (self.points - origin) @ basis
        low, high = rotated.min(axis=0), rotated.max(axis=0)
        span = np.where(high > low, high - low, 1.0)
        return origin, basis, low, span

    def _boundary(self, shell):
        # Use this shell's PCA-oriented unit frame so angled tubes stay tight for Blender's float32 BVH.
        origin, basis, low, span = self._bvh_frame
        points = ((shell.points - origin) @ basis - low) / span
        return BVHTree.FromPolygons(points, shell.faces.tolist(), all_triangles=True)

    @cached_property
    def boundary(self):
        return self._boundary(self)

    def encloses(self, inner):
        """Strict nesting, vertex-order independent: touching at any vertex or crossing boundaries is separate."""
        if not ((self.low < inner.low) & (inner.high < self.high)).all():
            return False
        tol = CONTACT_TOL * max(float(np.abs(self.points).max()), float(np.abs(inner.points).max()))
        near = self.points[((inner.low - tol <= self.points) & (self.points <= inner.high + tol)).all(axis=1)]
        if (_aabb_touch(self.points, self.faces, inner.points) or _aabb_touch(inner.points, inner.faces, near)
                or any(_triangles_intersect(self.points[self.faces[i]], inner.points[inner.faces[j]])
                       for i, j in self.boundary.overlap(self._boundary(inner)))):
            return False
        anchor = inner.points[np.lexsort(inner.points.T[::-1])[0]]
        return self.inside(anchor)


class _Volume:
    def __init__(self, points, faces):
        self.shells = [_Shell(points, component) for component in _closed_components(faces)]
        # A strict container must start farther left than the shell it encloses.
        self.shells.sort(key=lambda shell: shell.low[0])
        self.lows = np.array([shell.low for shell in self.shells]).reshape(-1, 3)
        self.highs = np.array([shell.high for shell in self.shells]).reshape(-1, 3)
        self.bounds = None
        if self.shells:
            centers = (self.lows + self.highs) * 0.5
            self.bounds = contact._Cell(self.lows, self.highs, centers, np.arange(len(self.shells)), dimensions=3)
        self._last_query = (), False

    def _candidates(self, point):
        pending = [self.bounds] if self.bounds is not None else []
        while pending:
            cell = pending.pop()
            if ((point <= cell.low) | (point >= cell.high)).any():
                continue
            if cell.children:
                pending.extend(cell.children)
            else:
                indices = cell.indices
                holds = ((self.lows[indices] < point) & (point < self.highs[indices])).all(axis=1)
                yield from indices[holds]

    def _material(self, hits):
        shells = [self.shells[index] for index in hits]
        # All hits share a point. In a laminar family they form a single chain,
        # so checking consecutive shells proves its parity by transitivity.
        if all(outer.encloses(inner) for outer, inner in zip(shells, shells[1:])):
            return len(shells) % 2 == 1

        indices = list(hits)
        lows, highs = self.lows[indices], self.highs[indices]
        even = np.ones(len(shells), dtype=bool)
        odd = np.zeros(len(shells), dtype=bool)
        innermost = np.ones(len(shells), dtype=bool)
        for index, inner in enumerate(shells):
            holds = ((lows[:index] < inner.low) & (inner.high < highs[:index])).all(axis=1)
            parents = []
            for candidate in np.flatnonzero(holds)[::-1]:
                outer = shells[candidate]
                # Visit nearer containers first. A container of a parent would
                # skip a shell on that chain, so it must not contribute parity.
                if not any(outer.encloses(shells[parent]) for parent in parents) and outer.encloses(inner):
                    parents.append(candidate)
            if parents:
                innermost[parents] = False
                even[index] = odd[parents].any()
                odd[index] = even[parents].any()
        return (innermost & even).any()

    def inside(self, point):
        hits = tuple(sorted(index for index in self._candidates(point) if self.shells[index].inside(point)))
        # Adjacent sample points often hit the same shells. Reuse just that
        # classification so the cache stays linear in the number of shells.
        if hits != self._last_query[0]:
            self._last_query = hits, self._material(hits)
        return self._last_query[1]


class _Part:
    """One evaluated mesh or instance. A planned shift leaves the XY search tree valid."""

    def __init__(self, points, faces, extra, visible, name):
        self.points, self.faces, self.extra, self.visible = points, faces, extra, visible
        self.name = name
        self.low, self.high = points.min(axis=0), points.max(axis=0)
        self.shift = 0.0

    @cached_property
    def footprint(self):
        if not len(self.extra):
            return self.surface
        return contact.Footprint(self.points, np.concatenate((self.faces, self.extra)))

    @cached_property
    def surface(self):
        return contact.Footprint(self.points, self.faces)

    @cached_property
    def volume(self):
        return _Volume(self.points, self.faces)

    def encloses(self, other, shift):
        low, high = self.low, self.high
        if (other.high[:2] <= low[:2]).any() or (other.low[:2] >= high[:2]).any() or \
                other.high[2] + shift <= low[2] or other.low[2] + shift >= high[2] or not len(self.faces):
            return False
        offset = (0.0, 0.0, shift)
        if not self.volume.shells:
            return False
        points = other.points[((low - offset < other.points) & (other.points < high - offset)).all(axis=1)]
        return any(self.volume.inside(point) for point in points + offset)


def _primitives(mesh, faces):
    """Loose edges and loose vertices translate with the mesh, including wire-only parts."""
    loose = np.empty(len(mesh.edges), dtype=np.bool_)
    mesh.edges.foreach_get("is_loose", loose)
    endpoints = np.empty((0, 2), dtype=np.int32)
    if loose.any():
        endpoints = np.empty(len(mesh.edges) * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", endpoints)
        endpoints = endpoints.reshape(-1, 2)[loose]
    used = np.zeros(len(mesh.vertices), dtype=np.bool_)
    used[faces] = True
    used[endpoints] = True
    singles = np.flatnonzero(~used)
    return np.concatenate((np.column_stack((endpoints, endpoints[:, 1])), np.repeat(singles[:, None], 3, axis=1)))


def _part(owner, matrix, name, moving, visible):
    with scene.evaluated_mesh(owner) as mesh:
        if mesh is None or not len(mesh.vertices):
            return None
        faces = scene.triangles(mesh)
        if not moving and not len(faces):
            return None
        extra = _primitives(mesh, faces) if moving else np.empty((0, 3), dtype=np.int32)
        points = scene.world(scene.coordinates(mesh.vertices), matrix)
    if not np.isfinite(points).all():
        raise HelperError("nonfinite_geometry", name=name)
    return _Part(points, faces, extra, visible, name)


def _snapshot(context, roots, owners, surfaces):
    depsgraph = context.evaluated_depsgraph_get()
    assemblies = {root: {} for root in roots}
    layer = context.view_layer
    visible = {obj for obj in layer.objects if obj.visible_get(view_layer=layer)}
    direct, supports, skipped = set(), {}, set()
    for instance, evaluated, owner in scene.evaluated_instances(depsgraph):
        instanced = instance.is_instance
        root = owners.get(owner)
        shown = owner in visible and (instanced or instance.show_self)
        if root is None and (not surfaces or not shown):
            continue
        if not instanced:
            direct.add(owner)
        if root is not None and evaluated.type in scene.OTHER_GEOMETRY:
            raise HelperError("set_down_geometry_type", name=owner.name)
        if evaluated.type not in scene.MESHLIKE:
            continue
        part = _part(evaluated, instance.matrix_world, owner.name, root is not None, shown)
        if part is None:
            if root is None:
                skipped.add(owner.name)
            continue
        identity = (owner.session_uid, evaluated.original.session_uid, tuple(instance.persistent_id) if instanced else ())
        (supports if root is None else assemblies[root])[identity] = part

    # An invisible descendant's own geometry still travels with its parent. The visible
    # instance iterator cannot prove what an invisible instancer would carry.
    for obj, root in owners.items():
        if obj in direct:
            continue
        if obj not in visible and (obj.instance_type != "NONE" or len(obj.particle_systems)):
            raise HelperError("set_down_hidden_instances", name=obj.name)
        if obj.type in scene.MESHLIKE:
            evaluated = obj.evaluated_get(depsgraph)
            if obj not in visible and any(modifier.type == "NODES" for modifier in obj.modifiers):
                raise HelperError("set_down_hidden_instances", name=obj.name)
            part = _part(evaluated, evaluated.matrix_world, obj.name, True, False)
            if part is not None:
                assemblies[root][obj.session_uid, obj.session_uid, ()] = part

    for root, parts in assemblies.items():
        if not parts:
            raise HelperError("set_down_no_geometry", name=root.name)
    return assemblies, supports, sorted(skipped)


def _assembly_box(parts):
    return (np.min([part.low for part in parts.values()], axis=0),
            np.max([part.high for part in parts.values()], axis=0))


def _distance(parts, supports, floor_distance):
    if not supports:
        return floor_distance, False

    def pairs():
        for mover in parts.values():
            for support in supports:
                if (mover.high[:2] >= support.low[:2]).all() and (support.high[:2] >= mover.low[:2]).all():
                    yield mover, support

    def batches(limits):
        for mover, support in pairs():
            yield from mover.footprint.spans(support.surface, mover.shift - support.shift, limits)

    def contains(distance):
        for mover, support in pairs():
            relative = mover.shift - support.shift - distance
            if support.encloses(mover, relative) or mover.encloses(support, -relative):
                return True
        return False

    # An achieved Z bound is conclusive for a separated drop, even with coincident XY trees.
    lower_bound = (min(part.low[2] + part.shift for part in parts.values()) -
                   max(part.high[2] + part.shift for part in supports))
    contact_distance = contact.first_contact(batches, contains, lower_bound)
    return (floor_distance, False) if contact_distance is None else (contact_distance, True)


def _matches(part, expected):
    return (scene.matches(part.points, expected.points + (0.0, 0.0, expected.shift))
            and np.array_equal(part.faces, expected.faces) and np.array_equal(part.extra, expected.extra))


def _verify(context, roots, owners, expected, supports, surface):
    after, after_supports, _skipped = _snapshot(context, roots, owners, surface)
    for root, parts in expected.items():
        found = after[root]
        if found.keys() != parts.keys() or any(not _matches(found[key], part) for key, part in parts.items()):
            raise HelperError("set_down_verify", name=root.name)
    for key, part in supports.items():
        if key not in after_supports or not _matches(after_supports[key], part):
            raise HelperError("set_down_support_changed", name=part.name)
    for key in after_supports.keys() - supports.keys():
        raise HelperError("set_down_support_changed", name=after_supports[key].name)


def _assembly_owners(context, roots):
    for root in roots:
        scene.require_local(root, "location")
    owners = scene.assembly_owners(context, roots)
    for obj in owners:
        if obj.type in scene.OTHER_GEOMETRY:
            raise HelperError("set_down_geometry_type", name=obj.name)
    return owners


def placement_inputs(context, objects, support="SURFACE"):
    """Resolve which objects will move before evaluating their geometry."""
    if support not in spec.SUPPORTS:
        raise HelperError("set_down_support")
    roots = spec.movement_roots(objects, attrgetter("parent"))
    if not roots:
        raise HelperError("set_down_no_objects")
    owners = _assembly_owners(context, roots)
    candidates = {root for obj, root in owners.items() if (
        obj.instance_type != "NONE" or len(obj.particle_systems) or
        (obj.type in scene.MESHLIKE and (obj.type != "MESH" or len(obj.data.vertices) or len(obj.modifiers))))}
    for root in roots:
        if root not in candidates:
            raise HelperError("set_down_no_geometry", name=root.name)
        scene.inverse(root, scene.parent_space(root))
    return roots, owners


def set_down(context, objects, support="SURFACE", origin_to_bottom=False):
    context.view_layer.update()
    roots, owners = placement_inputs(context, objects, support)

    surface = support == "SURFACE"
    assemblies, supports, skipped = _snapshot(context, roots, owners, surface)
    candidates = list(supports.values())
    bounds = {root: _assembly_box(parts) for root, parts in assemblies.items()}
    origins = OriginPlan(context, roots, "BOTTOM", bounds=bounds) if origin_to_bottom else None
    locations, placed = {}, []
    for root in sorted(roots, key=lambda obj: bounds[obj][0][2]):
        bottom = bounds[root][0][2]
        distance, on_surface = _distance(assemblies[root], candidates, bottom)
        move = (0.0, 0.0, -distance)
        locations[root] = scene.translated_location(root, move)
        if origins is not None:
            locations[root] += origins.locations[root] - root.location
        for part in assemblies[root].values():
            part.shift = -distance
            if surface and part.visible and len(part.faces):
                candidates.append(part)
        placed.append({"object": root.name, "moved": round(-distance, 6),
                       "rests_on": "surface" if on_surface else "floor", "bottom": round(bottom - distance, 6)})
    with origins.apply() if origins is not None else nullcontext():
        with scene.write_locations(context, locations):
            _verify(context, roots, owners, assemblies, supports, surface)
    return {"objects": placed, "support": support, "origin_to_bottom": bool(origin_to_bottom),
            "skipped_supports": skipped}
