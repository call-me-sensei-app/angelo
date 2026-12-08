# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preserve the target's loose geometry and vertex bindings across the Exact Boolean."""

# The mesh, BMesh and mathutils spatial queries use float32 coordinates.
FLOAT_EPSILON = 2.0 ** -23


class Bindings:
    """Capture index bindings on all users of a Mesh in Main."""

    def __init__(self, mesh):
        import bpy

        self.hooks = []
        self.parents = []
        for obj in bpy.data.objects:
            if obj.data == mesh:
                self.hooks.extend((obj, mod, tuple(mod.vertex_indices)) for mod in obj.modifiers
                                  if mod.type == 'HOOK' and mod.vertex_indices)
            if obj.parent is not None and obj.parent.data == mesh and obj.parent_type in {'VERTEX', 'VERTEX_3'}:
                self.parents.append((obj, tuple(obj.parent_vertices), 1 if obj.parent_type == 'VERTEX' else 3))

    def indices(self):
        return {i for _, _, indices in self.hooks for i in indices} | {
            i for _, indices, count in self.parents for i in indices[:count]}

    def write(self, mapping=None):
        for obj, mod, indices in self.hooks:
            new = [mapping[i] for i in indices] if mapping is not None else indices
            if tuple(mod.vertex_indices) != tuple(new):
                mod.vertex_indices_set(new)
                obj.update_tag(refresh={'DATA'})
        for obj, indices, count in self.parents:
            new = tuple(mapping[i] for i in indices[:count]) + indices[count:] if mapping is not None else indices
            if tuple(obj.parent_vertices) != new:
                obj.parent_vertices = new


class LooseGeometry:
    """Keep an Exact operand face-only, then append the original wires and isolated points."""

    def __init__(self, original):
        self.original = original
        original.verts.index_update()
        original.edges.index_update()
        self.edges = [edge.index for edge in original.edges if edge.is_wire]
        self.points = [vert.index for vert in original.verts if not vert.link_edges]
        self.wire_vertices = set(self.points)
        self.wire_vertices.update(vert.index for edge in original.edges if edge.is_wire for vert in edge.verts)
        self.anchors = {vert.index for vert in original.verts if vert.index in self.wire_vertices and vert.link_faces}

    def strip(self, holder):
        """Return the original indices in the face-only operand's point order."""
        if not (self.edges or self.points):
            return range(len(self.original.verts))
        copy = self.original.copy()
        try:
            copy.edges.ensure_lookup_table()
            for edge in [copy.edges[i] for i in self.edges]:
                copy.edges.remove(edge)
            for vert in [vert for vert in copy.verts if not vert.link_edges]:
                copy.verts.remove(vert)
            copy.uv_select_sync_valid = self.original.uv_select_sync_valid
            indices = [vert.index for vert in copy.verts]
            copy.to_mesh(holder)
            return indices
        finally:
            copy.free()

    def has_ambiguous_binding(self, bound, detail_mesh):
        """Exact discards duplicate input identity before deciding which face fans survive."""
        import math

        original = self.original
        needed = bound | self.anchors
        if not needed:
            return False
        original.verts.ensure_lookup_table()
        if any(i < 0 or i >= len(original.verts) for i in needed):
            return True
        protected = {}
        for i in needed:
            position = tuple(original.verts[i].co)
            if position in protected or not all(map(math.isfinite, position)):
                return True
            protected[position] = i

        def exact_position(vert):
            # The operands already share a frame, and Exact replaces nonfinite components with zero.
            return tuple(value if math.isfinite(value) else 0.0 for value in vert.co)

        for vert in original.verts:
            owner = protected.get(exact_position(vert))
            if owner is not None and owner != vert.index:
                return True
        return any(exact_position(vert) in protected for vert in detail_mesh.vertices)

    def _wire_mesh(self, temp, mesh_from_bmesh):
        """Keep the source custom data by importing the wire mesh into the result BMesh."""
        import bmesh
        import bpy

        copy = self.original.copy()
        try:
            wire_edges = set(self.edges)
            for edge in [edge for edge in copy.edges if edge.index not in wire_edges]:
                copy.edges.remove(edge)
            bmesh.ops.delete(copy, geom=[vert for vert in copy.verts if vert.index not in self.wire_vertices],
                             context='VERTS')
            # bmesh.ops.delete renumbers what is left; it keeps the order, so the survivors are the wire vertices in
            # the original's order (indexed in __init__).
            indices = sorted(self.wire_vertices)
            if len(indices) != len(copy.verts):
                return None, None   # Not one for one: the caller refuses rather than guess.
            if mesh_from_bmesh is not None:
                mesh = mesh_from_bmesh(copy)
            else:
                mesh = bpy.data.meshes.new("_angelo_detail_wires")
                temp.callback(bpy.data.meshes.remove, mesh)
                copy.to_mesh(mesh)
            return mesh, indices
        finally:
            copy.free()

    def restore_weights(self, result, point_origin):
        """Carry target vertex-group values by Exact's surviving point provenance."""
        source = self.original.verts.layers.deform.active
        if source is None:
            return
        self.original.verts.ensure_lookup_table()
        layer = result.verts.layers.deform.verify()
        point = result.verts.layers.int[point_origin]
        for vert in result.verts:
            weights = vert[layer]
            weights.clear()
            index = vert[point] - 1
            if 0 <= index < len(self.original.verts):
                for group, value in self.original.verts[index][source].items():
                    weights[group] = value

    def append_and_map(self, result, bound, point_origin, temp, *, origins=None, mesh_from_bmesh=None):
        """Keep a protected surface point only when its original incident fan also survives."""
        layer = result.verts.layers.int.get(point_origin)
        if not (bound or self.edges or self.points):
            if layer is not None:
                result.verts.layers.int.remove(layer)
            return {}
        import bmesh

        original = self.original
        original.verts.ensure_lookup_table()
        needed = bound | self.anchors
        if any(i < 0 or i >= len(original.verts) for i in needed):
            return None
        surface = {i for i in needed if original.verts[i].link_faces}
        count = len(result.verts)
        # Use integer result indices until all custom-data layers are in place. Adding a layer can
        # invalidate BMesh element references owned by Python.
        mapped = {}
        if layer is not None and surface:
            result.faces.index_update()
            for result_index, vert in enumerate(result.verts):
                source_index = vert[layer] - 1
                if source_index in surface and tuple(vert.co) == tuple(original.verts[source_index].co):
                    if source_index in mapped or (origins is not None and
                            not _same_fan(original.verts[source_index], vert, origins)):
                        return None
                    mapped[source_index] = result_index
        if not surface.issubset(mapped):
            return None

        if self.wire_vertices:
            wire, wire_indices = self._wire_mesh(temp, mesh_from_bmesh)
            if wire is None:
                return None
            uv_sync = result.uv_select_sync_valid
            result.from_mesh(wire)
            result.uv_select_sync_valid = uv_sync
            result.verts.ensure_lookup_table()
            appended = list(result.verts)[count:]
            weld = {vert: result.verts[mapped[i]] for i, vert in zip(wire_indices, appended, strict=True)
                    if i in self.anchors}
            # A wire must stay attached and stay a wire. Reusing a surface edge would lose it.
            for start, anchor in weld.items():
                for edge in start.link_edges:
                    other = weld.get(edge.other_vert(start))
                    if other is not None and (anchor == other or result.edges.get((anchor, other)) is not None):
                        return None
            survivors = {i: result.verts[j] for i, j in mapped.items()}
            survivors.update((i, vert) for i, vert in zip(wire_indices, appended, strict=True) if i not in self.anchors)
            if weld:
                bmesh.ops.weld_verts(result, targetmap=weld)
            original.edges.ensure_lookup_table()
            for i in self.edges:
                endpoints = tuple(survivors[vert.index] for vert in original.edges[i].verts)
                restored = result.edges.get(endpoints)
                if restored is None or not restored.is_wire:
                    return None
            result.verts.index_update()
            mapped = {i: vert.index for i, vert in survivors.items()}

        layer = result.verts.layers.int.get(point_origin)
        if layer is not None:
            result.verts.layers.int.remove(layer)
        if not bound.issubset(mapped) or len(set(mapped.values())) != len(mapped):
            return None
        return {i: mapped[i] for i in bound}


def _same_fan(source, result, origins):
    """A constructed intersection cannot inherit a Hook by retaining only its coordinate or ID."""
    from .detail_insert_validation import _overlap

    source_loops = {loop.face.index + 1: loop for loop in source.link_loops}
    seen = set()
    for loop in result.link_loops:
        origin = origins[loop.face.index]
        old = source_loops.get(origin)
        if old is None:
            return False
        if _overlap(old.edge, loop.edge) and _overlap(old.link_loop_prev.edge, loop.link_loop_prev.edge):
            seen.add(origin)
    return seen == source_loops.keys()
