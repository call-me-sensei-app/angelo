# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tidy Mesh removes redundant topology while preserving authored mesh data (doc/angelo/helpers.rst)."""

from collections import defaultdict
from contextlib import ExitStack
from itertools import product
from math import isfinite

import bmesh
import numpy as np
from mathutils import Matrix, Vector

from . import attribute_types, helpers_scene as scene, helpers_spec as spec
from .helpers_spec import HelperError
from .helpers_tidy_data import (cleanup_distance, clear_split_normals, distance_frame, has_custom_normals, mesh_targets,
                                preserve_hard_edges_from_custom_normals, read_mesh, restore_custom_normals,
                                snapshot_custom_normals, strip_bmesh_custom_normals, write_mesh)
from .ui_text import list_join

# These are the types exposed on all four BMesh domains (from the shared attribute_types table).
# The geometry and flags in STRUCTURAL_ATTRIBUTES are represented by BMesh itself instead of by BMLayers.
LAYER_TYPES = attribute_types.BMESH_LAYERS
STRUCTURAL_ATTRIBUTES = frozenset({
    ("POINT", "position"), ("EDGE", ".edge_verts"), ("CORNER", ".corner_vert"), ("CORNER", ".corner_edge"),
    ("POINT", ".select_vert"), ("EDGE", ".select_edge"), ("FACE", ".select_poly"),
    ("POINT", ".hide_vert"), ("EDGE", ".hide_edge"), ("FACE", ".hide_poly"),
    ("CORNER", ".uv_select_vert"), ("CORNER", ".uv_select_edge"), ("FACE", ".uv_select_face"),
    ("FACE", "material_index"), ("EDGE", "sharp_edge"), ("FACE", "sharp_face"),
    ("EDGE", "uv_seam"),
})
# BMesh coordinates and layers are single precision. This allowance covers evaluation of a linear interpolant.
FLOAT_ROUND = 8 * 2 ** -23


def _layers(domain, kinds):
    return [layer for kind in kinds for layer in getattr(domain.layers, kind).values()]


def _values(element, layers):
    values = (element[layer] for layer in layers)
    return tuple(value if isinstance(value, (bool, int, float, bytes)) else tuple(value) for value in values)


def _interpolates(a, middle, b, fraction):
    return all(abs(y - ((1 - fraction) * x + fraction * z)) <= FLOAT_ROUND * max(abs(x), abs(y), abs(z))
               for x, y, z in zip(a, middle, b))


class _Intent:
    def __init__(self, bm, keep_wires):
        self.points = _layers(bm.verts, LAYER_TYPES.values())
        self.edges = _layers(bm.edges, LAYER_TYPES.values())
        self.faces = _layers(bm.faces, LAYER_TYPES.values())
        self.corners = _layers(bm.loops, LAYER_TYPES.values())
        self.corner_flags = bm.loops.layers.bool.values()
        self.uv_selection = bm.uv_select_sync_valid
        self.uvs = bm.loops.layers.uv.values()
        self.keys = bm.verts.layers.shape.values()
        self.weights = bm.verts.layers.deform.active
        self.keep_wires = keep_wires

    def point(self, vert):
        weights = () if self.weights is None else tuple(sorted(vert[self.weights].items()))
        return weights, _values(vert, self.points)

    def marked(self, edge):
        return (edge.hide or edge.seam or not edge.smooth or
                any(_values(edge, self.edges)) or (self.keep_wires and not edge.link_faces))

    def face(self, face):
        return face.hide, face.material_index, face.smooth, self.uv_selection and face.uv_select, _values(face, self.faces)

    def corner(self, loop):
        # Pin data, when it exists, is already in the corner boolean layers.
        return (_values(loop, self.corners), tuple(tuple(loop[layer].uv) for layer in self.uvs),
                self.uv_selection and loop.uv_select_vert, self.uv_selection and loop.uv_select_edge)

    def weld_key(self, vert, *, dissolve=False):
        if vert.hide or any(self.marked(edge) for edge in vert.link_edges):
            return None
        # Welding keeps each surviving loop's UV. Compare full corners when a
        # collapse is a dissolve, or later if the weld would coalesce faces or loops.
        sides = {(self.face(loop.face), self.corner(loop) if dissolve else _values(loop, self.corners))
                 for loop in vert.link_loops}
        if len(sides) > 1:
            return None
        return self.point(vert), _values(vert, self.keys), next(iter(sides), None)

    def straight(self, vert, selected_only):
        if len(vert.link_edges) != 2 or not vert.link_faces or any(self.marked(e) for e in vert.link_edges):
            return False
        a, b = (edge.other_vert(vert) for edge in vert.link_edges)
        if not spec.straight(a.co, vert.co, b.co) or any(len(face.verts) < 4 for face in vert.link_faces):
            return False
        bridge = next((edge for edge in a.link_edges if edge.other_vert(a) == b), None)
        if bridge is not None:
            if self.marked(bridge):
                return False
            # The existing edge can close a T-junction, or make an equivalent duplicate face disappear.
            for face in vert.link_faces:
                corners = {loop.vert: self.corner(loop) for loop in face.loops if loop.vert != vert}
                for other in bridge.link_faces:
                    if set(other.verts) == corners.keys() and (
                            (selected_only and not other.select) or self.face(other) != self.face(face) or
                            any(corners[loop.vert] != self.corner(loop) for loop in other.loops)):
                        return False
        if self.point(a) != self.point(vert) or self.point(b) != self.point(vert):
            return False
        span = b.co - a.co
        if not span.length_squared:
            return False
        fraction = (vert.co - a.co).dot(span) / span.length_squared
        if not 0 <= fraction <= 1:
            return False
        for key in self.keys:
            if not _interpolates(a[key], vert[key], b[key], fraction):
                return False
        for loop in vert.link_loops:
            before, after = loop.link_loop_prev, loop.link_loop_next
            if any(loop[layer] for layer in self.corner_flags) or (self.uv_selection and
                    (loop.uv_select_vert or loop.uv_select_edge or before.uv_select_edge)):
                return False
            if _values(before, self.corners) != _values(loop, self.corners) or \
                    _values(after, self.corners) != _values(loop, self.corners):
                return False
            along = fraction if before.vert == a else 1 - fraction
            for layer in self.uvs:
                if not _interpolates(before[layer].uv, loop[layer].uv, after[layer].uv, along):
                    return False
        return True


def _weld(bm, targetmap, intent, selected_only):
    # BMesh can drop either face when their remapped corners become identical.
    # Compare every corner, including shared vertices that aren't part of the weld.
    while targetmap:
        affected = {face for vert in targetmap for face in vert.link_faces}
        signatures, unsafe = {}, set()
        candidates = affected | {face for vert in targetmap.values() for face in vert.link_faces}
        for face in candidates:
            corners = [(targetmap.get(loop.vert, loop.vert), intent.corner(loop)) for loop in face.loops]
            ring = [vert for vert, _ in corners]
            key = frozenset(ring)
            edges = frozenset(frozenset((a, b)) for a, b in zip(ring, ring[1:] + ring[:1]) if a != b)
            attributes = intent.face(face), frozenset(corners), edges
            if len(key) < 3 and face in affected and (intent.uvs or intent.corners or intent.faces or
                                                      face.material_index or face.smooth):
                unsafe.add(face)
            if len(set(corners)) > len(key):
                unsafe.add(face)  # The same face would lose a distinct original corner.
            if key in signatures:
                other, other_attributes = signatures[key]
                if attributes != other_attributes or (selected_only and not (face.select and other.select)):
                    unsafe.update((other, face))
            else:
                signatures[key] = face, attributes
        blocked = {vert for face in unsafe for vert in face.verts if vert in targetmap}
        if not blocked:
            bmesh.ops.weld_verts(bm, targetmap=targetmap)
            return
        for vert in blocked:
            del targetmap[vert]


_ADJACENT_CELLS = tuple(product((-1, 0, 1), repeat=3))


def _find_doubles(group, metric, obj):
    points = np.array([tuple(vert.co) for vert in group], dtype=np.float64)
    if not np.isfinite(points).all():
        raise HelperError("nonfinite_geometry", name=obj.name)
    cells, targets = defaultdict(list), {}
    for index, (x, y, z) in enumerate(metric.cells(points)):
        candidates = [other for dx, dy, dz in _ADJACENT_CELLS
                      for other in cells.get((x + dx, y + dy, z + dz), ())]
        if candidates:
            best = metric.nearest_within(points[index], points[candidates])
            if best is not None:
                targets[group[index]] = group[candidates[best]]
                continue
        cells[x, y, z].append(index)
    return targets


def _merge(bm, verts, intent, distance, metric, selected_only, obj):
    groups = defaultdict(list)
    for vert in verts:
        key = intent.weld_key(vert)
        if key is not None:
            groups[key].append(vert)
    targetmap = {}
    for group in groups.values():
        if len(group) > 1:
            targetmap.update(bmesh.ops.find_doubles(bm, verts=group, dist=distance)["targetmap"] if metric is None
                             else _find_doubles(group, metric, obj))
    _weld(bm, targetmap, intent, selected_only)


def _island_origins(bm):
    """Each vertex's island (edge-connected part) and that island's bounding-box centre, in local coordinates."""
    parent = {vert: vert for vert in bm.verts}

    def root(vert):
        while parent[vert] != vert:
            parent[vert] = parent[parent[vert]]
            vert = parent[vert]
        return vert

    for edge in bm.edges:
        a, b = (root(vert) for vert in edge.verts)
        if a != b:
            parent[b] = a
    bounds = {}
    for vert in bm.verts:
        low, high = bounds.setdefault(root(vert), ([*vert.co], [*vert.co]))
        for axis, value in enumerate(vert.co):
            low[axis], high[axis] = min(low[axis], value), max(high[axis], value)
    centres = {island: Vector([(a + b) / 2 for a, b in zip(low, high)]) for island, (low, high) in bounds.items()}
    return {vert: centres[root(vert)] for vert in bm.verts}


def _origin_after(vert, origins):
    """The island origin of a vertex the native collapse created: that of the nearest original vertex it links to."""
    seen, todo = {vert}, [vert]
    while todo:
        current = todo.pop()
        for edge in current.link_edges:
            other = edge.other_vert(current)
            if other in origins:
                return origins[other]
            if other not in seen:
                seen.add(other)
                todo.append(other)
    return None


def _dissolve_plain(bm, edges, distance, linear, obj):
    if linear is None or not edges:
        bmesh.ops.dissolve_degenerate(bm, dist=distance, edges=edges)
        return
    inverse = scene.inverse(obj, linear)
    # Each island is rebased on its own centre before its metric coordinates are stored in float32 (BMesh): one origin
    # for a joined CAD import put a part 640 m away at float32 resolution 2^-13 m, and a 0.1 mm edge collapsed under
    # the default 0.1 mm cutoff (review r7, MUST 6). Islands never share a dissolve, so their frames never meet.
    origins = _island_origins(bm)
    original = {vert: vert.co.copy() for vert in bm.verts}
    metric = {vert: linear @ (point - origins[vert]) for vert, point in original.items()}
    if any(not all(isfinite(value) for value in point) for point in metric.values()):
        raise HelperError("nonfinite_geometry", name=obj.name)
    for vert, point in metric.items():
        vert.co = point
    bmesh.ops.dissolve_degenerate(bm, dist=distance, edges=edges)
    for vert in bm.verts:
        # Retain exact local coordinates for untouched vertices. The native
        # collapse can move survivors or create points along a long thin face.
        local = original.get(vert)
        if local is None or tuple(vert.co) != tuple(metric[vert]):
            origin = origins.get(vert) or _origin_after(vert, origins)
            if origin is None:   # A collapse left a point linked to no original one: its frame is unknown.
                raise HelperError("nonfinite_geometry", name=obj.name)
            local = inverse @ vert.co + origin
        if not all(isfinite(value) for value in local):
            raise HelperError("nonfinite_geometry", name=obj.name)
        vert.co = local
    bm.normal_update()


def _degenerate(bm, verts, edges, intent, distance, linear, selected_only, obj):
    # Blender's thin-face dissolve can collapse an edge that was not supplied as input.
    # Use that operation on plain geometry. Otherwise collapse only proven compatible short edges.
    attributed = intent.points or intent.edges or intent.faces or intent.corners or intent.uvs or \
        intent.keys or intent.weights is not None
    if (not attributed and not selected_only and not any(intent.marked(e) for e in edges) and
            len({intent.face(face) for face in bm.faces}) <= 1):
        _dissolve_plain(bm, edges, distance, linear, obj)
        return
    short = [edge for edge in edges if not intent.marked(edge) and
             (edge.calc_length() if linear is None else (linear @ (edge.verts[0].co - edge.verts[1].co)).length)
             < distance]
    eligible = set(verts)
    keys = {v: intent.weld_key(v, dissolve=True) for e in short for v in e.verts if v in eligible}
    targetmap, targets = {}, set()
    for edge in short:
        a, b = edge.verts
        if a in targets:
            a, b = b, a
        key = keys.get(a)
        if key is not None and key == keys.get(b) and a not in targets and a not in targetmap and b not in targetmap:
            targetmap[a] = b
            targets.add(b)
    _weld(bm, targetmap, intent, selected_only)


def _duplicate_faces(faces, intent):
    """Two faces are duplicates only if their boundary, face data and corresponding corners match."""
    seen, duplicates = set(), []
    for face in faces:
        corners = [(loop.vert.index, intent.corner(loop)) for loop in face.loops]
        first = min(range(len(corners)), key=lambda i: corners[i][0])
        corners = corners[first:] + corners[:first]
        if corners[1][0] > corners[-1][0]:
            corners[1:] = reversed(corners[1:])
        key = intent.face(face), tuple(corners)
        if key in seen:
            duplicates.append(face)
        seen.add(key)
    return duplicates


def _counts(bm):
    return {"points": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces)}


def tidy_bmesh(bm, steps, distance, selected_only, linear, obj):
    """Clean a BMesh with readable layers; return before/after counts and the changes by step."""
    def chosen(elements):
        return [element for element in elements if not element.hide and (not selected_only or element.select)]

    intent = _Intent(bm, keep_wires="loose" not in steps or not bm.faces)
    before = _counts(bm)
    done = {}
    if "merge" in steps or "degenerate" in steps:
        amount, metric = cleanup_distance(distance, linear, obj)
    if "merge" in steps:
        count = len(bm.verts)
        _merge(bm, chosen(bm.verts), intent, amount, metric, selected_only, obj)
        done["merge"] = count - len(bm.verts)
    if "degenerate" in steps:
        count = sum(_counts(bm).values())
        frame = Matrix(linear.tolist()) if metric is not None else None
        _degenerate(bm, chosen(bm.verts), chosen(bm.edges), intent, amount, frame, selected_only, obj)
        done["degenerate"] = count - sum(_counts(bm).values())
    if "duplicate_faces" in steps:
        bm.verts.index_update()
        duplicates = _duplicate_faces(chosen(bm.faces), intent)
        done["duplicate_faces"] = len(duplicates)
        if duplicates:
            bmesh.ops.delete(bm, geom=duplicates, context="FACES_ONLY")
    if "loose" in steps:
        count = sum(_counts(bm).values())
        if bm.faces:
            # EDGES also removes isolated endpoints. EDGES_FACES keeps those vertices for
            # the point pass, which observes the Edit Mode selection and hidden flags.
            loose_edges = [e for e in chosen(bm.edges) if not e.link_faces]
            if loose_edges:
                bmesh.ops.delete(bm, geom=loose_edges, context="EDGES_FACES")
            loose_verts = [v for v in chosen(bm.verts) if not v.link_edges]
            if loose_verts:
                bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
        done["loose"] = count - sum(_counts(bm).values())
    if "straight" in steps:
        count = len(bm.verts)
        redundant = [v for v in chosen(bm.verts) if intent.straight(v, selected_only)]
        if redundant:
            bmesh.ops.dissolve_verts(bm, verts=redundant, use_face_split=False, use_boundary_tear=False)
        done["straight"] = count - len(bm.verts)
    if "normals" in steps:
        faces = chosen(bm.faces)
        was = [face.normal.copy() for face in faces]
        bmesh.ops.recalc_face_normals(bm, faces=faces)
        for face in faces:
            face.normal_update()
        done["normals"] = sum(1 for face, normal in zip(faces, was) if face.normal.dot(normal) < 0)
    return {"before": before, "after": _counts(bm), "steps": done,
            "open_edges": sum(1 for edge in bm.edges if len(edge.link_faces) != 2)}


def _protected(mesh, bm, *, clear_custom_normals=True):
    domains = {"POINT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces, "CORNER": bm.loops}
    for attr in mesh.attributes:
        if (attr.domain, attr.name) in STRUCTURAL_ATTRIBUTES:
            continue
        if attr.name == "custom_normal":
            if clear_custom_normals:
                continue
            return HelperError("tidy_custom_normals", name=mesh.name)
        kind = LAYER_TYPES.get(attr.data_type)
        if attr.domain == "CORNER" and attr.data_type == "FLOAT2":
            kind = "uv"
        if kind is None or getattr(domains[attr.domain].layers, kind).get(attr.name) is None:
            return HelperError("tidy_attribute", name=mesh.name, attribute=attr.name)
    return None


def _publish(context, plans):
    if not plans:
        return
    # Python's BMesh.to_mesh writes only Object Mode meshes. Leave Edit Mode
    # once, using the prepared BMeshes to carry the live selection and shape keys.
    edit = scene.MeshEditSession(context, "tidy_mode") if context.mode == "EDIT_MESH" else None
    attempted = []
    try:
        if edit is not None:
            edit.leave()
        for mesh, original, candidate, clear_normals in plans:
            saved_normals = snapshot_custom_normals(mesh) if clear_normals else None
            attempted.append((mesh, original, saved_normals))
            if clear_normals and has_custom_normals(mesh):
                clear_split_normals(mesh)
            if candidate is not None:
                write_mesh(mesh, candidate)
            if clear_normals and has_custom_normals(mesh):
                clear_split_normals(mesh)
                mesh.update()
        if edit is not None:
            edit.enter()
    except Exception:
        if not attempted:
            raise
        if edit is not None and context.mode == "EDIT_MESH":
            try:
                edit.leave()
            except (HelperError, RuntimeError) as error:
                names = list_join(mesh.name for mesh, _original, _normals in attempted)
                raise HelperError("tidy_restore_failed", names=names) from error
        failed = []
        for mesh, original, saved_normals in reversed(attempted):
            try:
                if original is not None:
                    write_mesh(mesh, original)
                restore_custom_normals(mesh, saved_normals)
            except Exception:
                failed.append(mesh.name)
        if edit is not None and context.mode != "EDIT_MESH":
            try:
                edit.enter()
            except Exception as error:
                if failed:
                    raise HelperError("tidy_restore_failed", names=list_join(failed)) from error
                raise
        if failed:
            raise HelperError("tidy_restore_failed", names=list_join(failed))
        raise


def tidy(context, objects, steps=spec.TIDY_DEFAULTS, distance=spec.MERGE_DISTANCE, clear_custom_normals=True):
    """Plan on detached BMeshes, then write back into the same IDs as one batch."""
    if set(steps) - set(spec.TIDY_STEPS):
        raise HelperError("tidy_steps")
    if not isfinite(distance) or not 0 < distance <= 1.0:
        raise HelperError("tidy_distance")
    context.view_layer.update()
    results, plans, targets = [], [], []
    with ExitStack() as resources:
        for obj in mesh_targets(context, objects, clear_custom_normals=clear_custom_normals):
            mesh = obj.data
            original = read_mesh(mesh)
            resources.callback(original.free)
            had_normals = has_custom_normals(mesh, original)
            if had_normals and not clear_custom_normals:
                raise HelperError("tidy_custom_normals", name=mesh.name)
            refusal = _protected(mesh, original, clear_custom_normals=clear_custom_normals)
            if refusal is not None:
                raise refusal
            candidate = original.copy()
            resources.callback(candidate.free)
            candidate.uv_select_sync_valid = original.uv_select_sync_valid
            preserved_edges = 0
            if clear_custom_normals and had_normals:
                preserved_edges = preserve_hard_edges_from_custom_normals(mesh, candidate)
                strip_bmesh_custom_normals(candidate)
            amount, linear = distance_frame(context, obj, distance) if {"merge", "degenerate"} & set(steps) else (
                distance, None)
            report = tidy_bmesh(candidate, steps, amount, mesh.is_editmode, linear, obj)
            changed = any(report["steps"].values())
            clearing = bool(clear_custom_normals and had_normals and changed)
            if changed:
                plans.append((mesh, original, candidate, clearing))
            entry = dict(report, mesh=mesh.name, objects=[obj.name],
                         custom_normals_before=had_normals,
                         custom_normals_after=had_normals,
                         custom_normals_cleared=False,
                         hard_edges_preserved=preserved_edges if clearing else 0)
            results.append(entry)
            targets.append((mesh, entry, had_normals, clearing))
        _publish(context, plans)
        for mesh, entry, had_normals, clearing in targets:
            bm_now = bmesh.from_edit_mesh(mesh) if mesh.is_editmode else None
            after_normals = has_custom_normals(mesh, bm_now)
            entry["custom_normals_after"] = after_normals
            entry["custom_normals_cleared"] = bool(clearing and had_normals and not after_normals)
    return {"meshes": results, "distance": distance, "steps": [step for step in spec.TIDY_STEPS if step in steps]}
