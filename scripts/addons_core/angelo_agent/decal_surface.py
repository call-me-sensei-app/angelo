# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A decal host's evaluated surface in world space (split from ``decal``, 500-line rule; ``decal`` re-exports it).

Its triangles are read as Blender draws them (a mirrored host's winding turned), with the corner data a decal takes.
Ray and nearest-point queries run in the host's own space. On a host without modifiers they go through Blender's own
BVH of the evaluated mesh (built in C and cached on it), whose face index is the evaluated face. Under a modifier
(Subdivision, Mirror, Array, Solidify, Geometry Nodes...) Blender names the original mesh's face instead (``CD_ORIGINDEX``,
or -1), which can be a face elsewhere, an opposite side or another copy, so there they go through a BVH of this
surface's own evaluated triangles (built on first need), whose answers name the triangle hit. Main thread only.
"""

import bpy
import numpy as np
from mathutils import Vector
from . import mesh_buffers


class HostSurface:
    """A host's evaluated triangles and the corner data a decal takes from it, in world space."""

    def __init__(self, host, depsgraph):
        evaluated = host.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles()
            count = len(mesh.loop_triangles)
            tri_vertices = np.empty(count * 3, dtype=np.int64)
            tri_loops = np.empty(count * 3, dtype=np.int64)
            tri_polygons = np.empty(count, dtype=np.int64)
            mesh.loop_triangles.foreach_get("vertices", tri_vertices)
            mesh.loop_triangles.foreach_get("loops", tri_loops)
            mesh.loop_triangles.foreach_get("polygon_index", tri_polygons)
            local = np.empty(len(mesh.vertices) * 3)
            mesh_buffers.read_positions(mesh, local)
            corner_normals = np.empty(len(mesh.loops) * 3)
            mesh.corner_normals.foreach_get("vector", corner_normals)
            materials = np.empty(len(mesh.polygons), dtype=np.int64)
            mesh.polygons.foreach_get("material_index", materials)
            self.uv_maps = []
            for layer in mesh.uv_layers:
                data = np.empty(len(mesh.loops) * 2)
                layer.data.foreach_get("uv", data)
                self.uv_maps.append((layer.name, layer.active, layer.active_render, data.reshape(-1, 2)))
            self.colours = []
            for attribute in mesh.color_attributes:
                if attribute.domain not in {'CORNER', 'POINT'}:
                    continue
                size = len(mesh.loops) if attribute.domain == 'CORNER' else len(mesh.vertices)
                data = np.empty(size * 4)
                attribute.data.foreach_get("color", data)
                self.colours.append((attribute.name, attribute.data_type, attribute.domain, data.reshape(-1, 4)))
            self.active_colour = mesh.color_attributes.active_color_name
            self.weathering_attrs = []
            for attribute in mesh.attributes:
                if not attribute.name.startswith("angelo_w_"):
                    continue
                if attribute.domain != 'POINT' or attribute.data_type not in {'FLOAT', 'FLOAT_VECTOR'}:
                    continue
                if attribute.data_type == 'FLOAT':
                    vals = np.empty(len(mesh.vertices), dtype=np.float32)
                    attribute.data.foreach_get("value", vals)
                    self.weathering_attrs.append((attribute.name, 'FLOAT', vals.reshape(-1, 1)))
                else:
                    vals = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
                    attribute.data.foreach_get("vector", vals)
                    self.weathering_attrs.append((attribute.name, 'FLOAT_VECTOR', vals.reshape(-1, 3)))
        finally:
            evaluated.to_mesh_clear()
        matrix = np.array(host.matrix_world)
        tri_vertices, tri_loops = tri_vertices.reshape(-1, 3), tri_loops.reshape(-1, 3)
        # Blender draws a mirrored object's faces by their own winding (its front face turns with the mirror), so
        # here each triangle is read in the order that faces out as drawn: its world-space normal is the side seen.
        self.mirrored = bool(np.linalg.det(matrix[:3, :3]) < 0)
        if self.mirrored:
            tri_vertices, tri_loops = tri_vertices[:, [0, 2, 1]], tri_loops[:, [0, 2, 1]]
        local = local.reshape(-1, 3)
        world = local @ matrix[:3, :3].T + matrix[:3, 3]
        normal_matrix = np.linalg.inv(matrix[:3, :3]).T
        normals = corner_normals.reshape(-1, 3) @ normal_matrix.T
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-30)
        self.name = host.name
        self.host_uid = getattr(host, "session_uid", id(host))
        self.vertex_count = len(host.data.vertices)
        self.matrix, self.inverse = matrix, np.linalg.inv(matrix)
        self.normal_matrix = normal_matrix
        self.tri_vertices, self.tri_loops = tri_vertices, tri_loops
        self.tri_polygons = tri_polygons
        self.tri_materials = materials[tri_polygons] if len(materials) else np.zeros(count, dtype=np.int64)
        self.world = world
        self.triangles = world[self.tri_vertices]
        self.bounds = (self.triangles.min(axis=1), self.triangles.max(axis=1))
        self.corner_normals = normals
        self.diagonal = float(np.linalg.norm(world.max(axis=0) - world.min(axis=0))) if len(world) else 0.0
        self.center = (world.max(axis=0) + world.min(axis=0)) / 2 if len(world) else np.zeros(3)
        order = np.argsort(tri_polygons, kind="stable")
        self._by_polygon = (order, np.searchsorted(tri_polygons[order], np.arange(len(materials) + 1)))
        self._own_tree = None
        self._adjacency = None
        self._local = local
        self._geom_digest = None
        self._shading_digest = None
        # Only a modifier makes faces Blender's queries name by another index (``CD_ORIGINDEX``).
        self._native = not any(modifier.show_viewport for modifier in host.modifiers)

    @property
    def geom_digest(self):
        """Lazy zero-copy 64-bit blake2b geometry digest (zero overhead in PLANAR / hover previews)."""
        if self._geom_digest is None:
            import hashlib
            h_w = hashlib.blake2b(memoryview(np.ascontiguousarray(self.world)), digest_size=8).digest()
            h_t = hashlib.blake2b(memoryview(np.ascontiguousarray(self.tri_vertices)), digest_size=8).digest()
            self._geom_digest = (len(self.triangles), h_w, h_t)
        return self._geom_digest

    @property
    def shading_digest(self):
        """Lazy zero-copy 64-bit blake2b digest over shading normals, materials, UVs and color attributes."""
        if self._shading_digest is None:
            import hashlib
            def _h(arr):
                return hashlib.blake2b(memoryview(np.ascontiguousarray(arr)), digest_size=8).digest()
            uv_sig = tuple((nm, bool(act), bool(act_r), _h(arr)) for nm, act, act_r, arr in self.uv_maps)
            col_sig = tuple((nm, dt, dom, _h(arr)) for nm, dt, dom, arr in self.colours)
            self._shading_digest = (_h(self.corner_normals), _h(self.tri_materials), uv_sig, col_sig, self.active_colour)
        return self._shading_digest

    @property
    def adjacency(self):
        """Cached edge adjacency (built lazily on first CONFORM projection for hosts <= 50k tris)."""
        if self._adjacency is None:
            from . import decal_unfold
            self._adjacency = decal_unfold.build_adjacency(self.triangles, tri_vertices=self.tri_vertices)
        return self._adjacency

    def adjacency_for_box(self, box_to_world):
        """Cached full adjacency on hosts <= 50k tris, or None on massive sculpts so ``unfold_chart`` builds
        an O(footprint) local subset adjacency in milliseconds without sorting 1M host vertices."""
        from .decal_unfold_adj import LOCAL_ADJ_THRESHOLD
        if len(self.triangles) <= LOCAL_ADJ_THRESHOLD:
            return self.adjacency
        return None

    def matches(self, host):
        """Whether this copy still describes ``host``: same name, transform and original vertex count."""
        return (self.name == host.name and self.vertex_count == len(host.data.vertices)
                and np.array_equal(self.matrix, np.array(host.matrix_world)))

    # Queries go through Blender's own BVH of the evaluated mesh (built in C and cached on it), in the host's space.
    def _object(self):
        return bpy.data.objects[self.name]

    def _triangle(self, polygon, point, native):
        """Of an evaluated polygon's triangles, the one Blender's hit was on: facing as its hit normal (``native``,
        local) and nearest ``point`` (world) in 3D, plane distance included (a non-planar n-gon's triangles differ)."""
        order, starts = self._by_polygon
        candidates = order[starts[polygon]:starts[polygon + 1]] if 0 <= polygon < len(starts) - 1 else ()
        if len(candidates) <= 1:
            return int(candidates[0]) if len(candidates) else 0
        shown = self.normal_matrix @ np.asarray(native, dtype=np.float64)
        shown /= max(np.linalg.norm(shown), 1e-30)
        return int(min(candidates, key=lambda tri: (-round(float(self._face_normal(tri) @ shown), 6),
                                                    triangle_distance(self.triangles[tri], point))))

    def _face_normal(self, tri):
        a, b, c = self.triangles[tri]
        normal = np.cross(b - a, c - a)
        return normal / max(np.linalg.norm(normal), 1e-30)

    def shading_normal(self, tri, point):
        """Barycentric smooth shading normal at ``point`` on ``tri``, falling back to face normal past 60 deg."""
        face_n = self._face_normal(tri)
        a, b, c = self.triangles[tri]
        p = np.asarray(point, dtype=np.float64)
        v0, v1, v2 = b - a, c - a, p - a
        d00, d01, d11 = float(v0 @ v0), float(v0 @ v1), float(v1 @ v1)
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-24:
            return face_n
        d20, d21 = float(v2 @ v0), float(v2 @ v1)
        w1 = (d11 * d20 - d01 * d21) / denom
        w2 = (d00 * d21 - d01 * d20) / denom
        bary = np.clip(np.array([1.0 - w1 - w2, w1, w2], dtype=np.float64), 0.0, 1.0)
        bsum = float(bary.sum())
        if bsum <= 1e-12:
            return face_n
        bary /= bsum
        smooth = bary @ self.corner_normals[self.tri_loops[tri]]
        slen = float(np.linalg.norm(smooth))
        if slen < 1e-12:
            return face_n
        smooth /= slen
        if float(smooth @ face_n) < 0.5:   # 60 deg sharp-edge guard: never tilt across sharp creases.
            return face_n
        return smooth

    def _tree(self):
        """A BVH of this surface's own evaluated triangles in the host's space (as Blender's queries), built once."""
        if self._own_tree is None:
            from mathutils.bvhtree import BVHTree
            self._own_tree = BVHTree.FromPolygons(self._local.tolist(), self.tri_vertices.tolist(), all_triangles=True)
        return self._own_tree

    def ray_cast(self, origin, direction, depsgraph=None):
        """The first surface hit along a world ray: (point, triangle normal, triangle) in world space, or None."""
        local_origin = self.inverse[:3, :3] @ np.asarray(origin) + self.inverse[:3, 3]
        local_direction = self.inverse[:3, :3] @ np.asarray(direction)
        if self._native:
            hit, location, native, polygon = self._object().ray_cast(
                Vector(local_origin), Vector(local_direction),
                depsgraph=depsgraph or bpy.context.evaluated_depsgraph_get())
        else:
            location, _normal, tri, _distance = self._tree().ray_cast(Vector(local_origin), Vector(local_direction))
            hit = location is not None
        if not hit:
            return None
        point = self.matrix[:3, :3] @ np.array(location) + self.matrix[:3, 3]
        if self._native:
            tri = self._triangle(polygon, point, native)
        return point, self._face_normal(tri), tri

    def find_nearest(self, point, depsgraph=None):
        """The host's surface point nearest ``point`` (world; nearest in the host's own space): (point, triangle
        normal, triangle) or None."""
        local = self.inverse[:3, :3] @ np.asarray(point) + self.inverse[:3, 3]
        if self._native:
            found, location, native, polygon = self._object().closest_point_on_mesh(
                Vector(local), depsgraph=depsgraph or bpy.context.evaluated_depsgraph_get())
        else:
            location, _normal, tri, _distance = self._tree().find_nearest(Vector(local))
            found = location is not None
        if not found:
            return None
        world_point = self.matrix[:3, :3] @ np.array(location) + self.matrix[:3, 3]
        if self._native:
            tri = self._triangle(polygon, world_point, native)
        return world_point, self._face_normal(tri), tri


def closest_on_triangle(corners, point):
    """The point of the triangle ``corners`` (3, 3) nearest ``point`` (world), edges and corners included (Ericson,
    Real-Time Collision Detection, 5.1.5). A collapsed triangle (a zero-length edge or no area, as a modifier can leave
    one) is its nearest edge segment's point instead."""
    a, b, c = (np.asarray(corner, dtype=np.float64) for corner in corners)
    p = np.asarray(point, dtype=np.float64)
    if np.linalg.norm(np.cross(b - a, c - a)) <= 1e-30:
        return min((_closest_on_segment(start, end, p) for start, end in ((a, b), (b, c), (c, a))),
                   key=lambda found: float(np.linalg.norm(p - found)))
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = ab @ ap, ac @ ap
    if d1 <= 0 and d2 <= 0:
        return a
    bp = p - b
    d3, d4 = ab @ bp, ac @ bp
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return a + ab * (d1 / (d1 - d3))
    cp = p - c
    d5, d6 = ab @ cp, ac @ cp
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return a + ac * (d2 / (d2 - d6))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        return b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))
    denominator = 1.0 / (va + vb + vc)
    return a + ab * (vb * denominator) + ac * (vc * denominator)


def _closest_on_segment(start, end, point):
    way = end - start
    length = way @ way
    if length <= 1e-30:
        return start
    return start + way * min(max(((point - start) @ way) / length, 0.0), 1.0)


def triangle_distance(corners, point):
    """The distance (world) from ``point`` to the triangle ``corners`` (``closest_on_triangle``)."""
    return float(np.linalg.norm(np.asarray(point, dtype=np.float64) - closest_on_triangle(corners, point)))
