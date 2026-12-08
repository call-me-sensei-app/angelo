# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact bounded original/live-edit mesh fingerprints and topology/UV metadata."""

from array import array
import hashlib
from itertools import islice
from . import attribute_types, script_mesh_check
from .refusal_codes import coded
from .scene_read_values import BudgetExceeded, SceneQueryError, all_finite, count_nonzero, dump, label


# (domain, element property) -> (attribute, data type, attribute property,
# value when the attribute is absent or None if it must exist, inverted flag).
MESH_ATTRIBUTE_SOURCES = {
    ("POINT", "co"): ("position", "FLOAT_VECTOR", "vector", None, False),
    ("EDGE", "vertices"): (".edge_verts", "INT32_2D", "value", None, False),
    ("CORNER", "vertex_index"): (".corner_vert", "INT", "value", None, False),
    ("CORNER", "edge_index"): (".corner_edge", "INT", "value", None, False),
    ("POINT", "select"): (".select_vert", "BOOLEAN", "value", 0, False),
    ("EDGE", "select"): (".select_edge", "BOOLEAN", "value", 0, False),
    ("FACE", "select"): (".select_poly", "BOOLEAN", "value", 0, False),
    ("POINT", "hide"): (".hide_vert", "BOOLEAN", "value", 0, False),
    ("EDGE", "hide"): (".hide_edge", "BOOLEAN", "value", 0, False),
    ("FACE", "hide"): (".hide_poly", "BOOLEAN", "value", 0, False),
    ("FACE", "material_index"): ("material_index", "INT", "value", 0, False),
    # MeshPolygon.use_smooth is the inverse of sharp_face; absent means smooth.
    ("FACE", "use_smooth"): ("sharp_face", "BOOLEAN", "value", 1, True),
}
# How each attribute type's values are read exactly: (property, array code, width), from the shared table
# (attribute_types). A type it does not read makes every program targeting the mesh refuse
# (``unread_mesh_attribute_type``): STRING. The codes are the revision's bytes: they never change.
ATTRIBUTE_READS = attribute_types.codes({"float": "f", "int": "i", "int8": "b", "bool": "b"})
_INVERT_FLAGS = bytes([1, 0]) + bytes(range(2, 256))


def _attribute_source(mesh, domain, prop, count, width):
    """(source spec, attribute or None for a documented default), or None."""
    source = MESH_ATTRIBUTE_SOURCES.get((domain, prop))
    if source is None:
        return None
    attribute = mesh.attributes.get(source[0])
    if attribute is None:
        return (source, None) if source[3] is not None else None
    if attribute.data_type == source[1] and attribute.domain == domain and len(attribute.data) * width == count:
        return source, attribute
    return None


def mesh_array(mesh, domain, collection, prop, code, width):
    """An element property's values and whether one C copy produced them.

    Values come from the property's contiguous attribute. Element RNA
    (``MeshVertex.select`` and so on) costs a getter per element; the attribute
    arrays in MESH_ATTRIBUTE_SOURCES hold the same values and copy in one call,
    so hashes of the returned bytes are unchanged. A missing flag/material
    attribute means its documented default; any other missing or unexpected
    layout falls back to the exact element read.
    """
    count = len(collection) * width
    found = _attribute_source(mesh, domain, prop, count, width)
    if found is not None:
        source, attribute = found
        if attribute is None:
            return array(code, [source[3]]) * count, True
        values = array(code, [0]) * count
        try:
            if count:
                from . import native_fingerprint
                if not native_fingerprint.mesh_attribute_read(mesh, source[0], domain, source[1], values):
                    attribute.data.foreach_get(source[2], values)
            return (array(code, bytes(values).translate(_INVERT_FLAGS)) if source[4] else values), True
        except (AttributeError, TypeError, RuntimeError):
            pass  # An unexpected accessor keeps the exact element read below.
    values = array(code, [0]) * count
    if count:
        try:
            collection.foreach_get(prop, values)
        except (AttributeError, TypeError, RuntimeError):
            raise BudgetExceeded("Native attribute API is unsupported by this bounded reader") from None
    return values, False


class GeometryReader:
    """Read original/live-edit meshes within caller-owned budgets.

    Metric counters belong to scene_queries; no meshes/pointers are retained.
    """
    def __init__(self, metadata, counters, max_list):
        self.metadata = metadata
        self.counters = counters
        self.max_list = max_list

    def read(self, collection, prop, code, width, work, digest=None, packed=False, reader=None):
        """``packed`` marks a contiguous Attribute.data copy, charged by bytes."""
        count = len(collection) * width
        work.take(packed=count * array(code).itemsize) if packed else work.take(elements=count)
        values = array(code, [0]) * count
        if count:
            if reader is None or not reader(values):
                try:
                    collection.foreach_get(prop, values)
                except (AttributeError, TypeError, RuntimeError):
                    raise BudgetExceeded("Native attribute API is unsupported by this bounded reader") from None
        if code == "f" and not all_finite(values):
            raise coded(SceneQueryError("Non-finite original geometry cannot provide a trustworthy revision"),
                        "UNSUPPORTED")
        if digest is not None:
            digest.update(prop.encode("ascii"))
            digest.update(values)
            self.counters["fingerprint_bytes"] += len(values) * values.itemsize
        return values

    def read_mesh_array(self, mesh, domain, collection, prop, code, width, work, digest=None):
        """Like read(), but from the contiguous attribute backing the property."""
        count = len(collection) * width
        planned = _attribute_source(mesh, domain, prop, count, width) is not None
        # Charge the planned path before any copy: one C copy costs bytes, the
        # element-getter fallback costs per element.
        work.take(packed=count * array(code).itemsize) if planned else work.take(elements=count)
        values, packed = mesh_array(mesh, domain, collection, prop, code, width)
        if planned and not packed:
            work.take(elements=count)  # An unexpected accessor fell back to elements.
        if code == "f" and not all_finite(values):
            raise coded(SceneQueryError("Non-finite original geometry cannot provide a trustworthy revision"),
                        "UNSUPPORTED")
        if digest is not None:
            digest.update(prop.encode("ascii"))
            digest.update(values)
            self.counters["fingerprint_bytes"] += len(values) * values.itemsize
        return values

    def mesh(self, obj, work, details=False, output=None, captured=None):
        """Original geometry, or live BMesh in Edit Mode; no evaluated mesh export. A read only: a mesh whose
        topology seal held before it is sealed again after it (script_mesh_check.reading)."""
        if obj.type != "MESH":
            return None
        with script_mesh_check.reading(obj.data):
            return self._mesh(obj, work, details, output, captured=captured)

    def _mesh_details_from_arrays(self, count, positions, edge_vertices, corner_edges, polygon_sizes, selection, output, work=None):
        """Vectorized topology, selection listing, and local bounds from packed geometry arrays."""
        import numpy as np
        for field, selected in selection.items():
            selected["indices"] = output.listing(selected["indices"], "mesh.selected_" + field)
        nv, ne, nf = count[0], count[1], count[2]
        ce = np.frombuffer(corner_edges, dtype=np.int32) if isinstance(corner_edges, array) else np.asarray(corner_edges, dtype=np.int32)
        if ne:
            uses = np.bincount(ce[(ce >= 0) & (ce < ne)], minlength=ne)
            loose_edges = int(np.count_nonzero(uses == 0))
            boundary_edges = int(np.count_nonzero(uses == 1))
            manifold_edges = int(np.count_nonzero(uses == 2))
            nonmanifold_edges = int(np.count_nonzero(uses > 2))
        else:
            loose_edges = boundary_edges = manifold_edges = nonmanifold_edges = 0
        ps = np.frombuffer(polygon_sizes, dtype=np.int32) if isinstance(polygon_sizes, array) else np.asarray(polygon_sizes, dtype=np.int32)
        triangles = int(np.count_nonzero(ps == 3))
        quads = int(np.count_nonzero(ps == 4))
        ngons = int(np.count_nonzero(ps > 4))
        triangulated = int(np.maximum(0, ps - 2).sum()) if ps.size else 0
        if len(edge_vertices):
            ev_raw = np.frombuffer(edge_vertices, dtype=np.int32) if isinstance(edge_vertices, array) else np.asarray(edge_vertices, dtype=np.int32)
            ev = ev_raw.reshape(-1, 2)
        else:
            ev = np.empty((0, 2), dtype=np.int32)
        if len(ev) and nv:
            ev_ok = ev[(ev[:, 0] >= 0) & (ev[:, 0] < nv) & (ev[:, 1] >= 0) & (ev[:, 1] < nv)]
        else:
            ev_ok = np.empty((0, 2), dtype=np.int32)
        if nv == 0:
            isolated = connected = 0
        elif len(ev_ok) == 0:
            isolated = connected = nv
        else:
            v_used = np.zeros(nv, dtype=bool)
            v_used[ev_ok[:, 0]] = True
            v_used[ev_ok[:, 1]] = True
            isolated = int(nv - np.count_nonzero(v_used))
            # Union-by-size with path halving in bounded chunks so high-valence hubs never stall past deadline.
            parent = array("i", range(nv))
            size = array("i", [1]) * nv
            chunk = 4096
            for start in range(0, len(ev_ok), chunk):
                if work is not None:
                    work.take(items=0)
                for a, b in ev_ok[start:start + chunk].tolist():
                    while parent[a] != a:
                        parent[a] = parent[parent[a]]
                        a = parent[a]
                    while parent[b] != b:
                        parent[b] = parent[parent[b]]
                        b = parent[b]
                    if a != b:
                        if size[a] < size[b]:
                            a, b = b, a
                        parent[b] = a
                        size[a] += size[b]
            connected = int(np.count_nonzero(np.frombuffer(parent, dtype=np.int32) == np.arange(nv, dtype=np.int32)))
        topology = {"triangles": triangles, "quads": quads, "ngons": ngons,
                    "triangulated_faces": triangulated, "loose_edges": loose_edges,
                    "boundary_edges": boundary_edges, "manifold_edges": manifold_edges,
                    "nonmanifold_edges": nonmanifold_edges, "isolated_vertices": isolated,
                    "connected_components": connected, "euler_characteristic": nv - ne + nf}
        if nv:
            pos_raw = np.frombuffer(positions, dtype=np.float32) if isinstance(positions, array) else np.asarray(positions, dtype=np.float32)
            pos = pos_raw.reshape(nv, 3)
            bounds = [pos.min(axis=0).tolist(), pos.max(axis=0).tolist()]
        else:
            bounds = None
        return topology, bounds

    def _mesh_native_details(self, obj, work, output, captured=None):
        """Object-mode ``details=True`` reusing native XXH3 revision without Python blake2b re-hashing."""
        from . import native_fingerprint
        mesh = obj.data
        captured_attrs = {"position", ".edge_verts", ".corner_vert", ".corner_edge", ".select_vert", ".select_edge",
                          ".select_poly", ".hide_vert", ".hide_edge", ".hide_poly", "material_index", "sharp_face",
                          *(l.name for l in mesh.uv_layers)}
        for attribute in mesh.attributes:
            if attribute.name not in captured_attrs and not attribute.name.startswith(".pn.") and attribute.data_type not in ATTRIBUTE_READS:
                return None   # Unread attribute type: fall back to full path to emit exact limitations.
        counts_now = (len(mesh.vertices), len(mesh.edges), len(mesh.polygons), len(mesh.loops))
        if (isinstance(captured, dict) and captured.get("source") == "ORIGINAL_MESH"
                and not captured.get("revision_limitations")
                and (captured.get("vertices"), captured.get("edges"), captured.get("faces"), captured.get("corners")) == counts_now):
            fast = dict(captured)
        else:
            fast = native_fingerprint.mesh_capture(obj, work, self.counters)
        if fast is None:
            return None
        import numpy as np
        attributes = []
        for attribute in mesh.attributes:
            work.take(items=1)
            attributes.append({"name": label(attribute.name), "domain": attribute.domain,
                               "type": attribute.data_type, "count": len(attribute.data)})
        count = (fast["vertices"], fast["edges"], fast["faces"], fast["corners"])
        positions = self.read_mesh_array(mesh, "POINT", mesh.vertices, "co", "f", 3, work)
        edge_vertices = self.read_mesh_array(mesh, "EDGE", mesh.edges, "vertices", "i", 2, work)
        corner_edges = self.read_mesh_array(mesh, "CORNER", mesh.loops, "edge_index", "i", 1, work)
        polygon_sizes = self.read(
            mesh.polygons, "loop_total", "i", 1, work,
            reader=lambda buf: native_fingerprint.mesh_polygon_sizes_read(mesh, buf))
        selection = {}
        for field, domain, collection in (("vertices", "POINT", mesh.vertices), ("edges", "EDGE", mesh.edges),
                                          ("faces", "FACE", mesh.polygons)):
            selected = self.read_mesh_array(mesh, domain, collection, "select", "b", 1, work)
            cnt = count_nonzero(selected)
            idx = np.flatnonzero(np.frombuffer(selected, dtype=np.int8)).tolist() if cnt else []
            selection[field] = {"count": cnt, "indices": idx}
        uv_layers = self.uv_details(obj, work)
        topology, local_bounds = self._mesh_details_from_arrays(
            count, positions, edge_vertices, corner_edges, polygon_sizes, selection, output, work=work)
        fast["selection"] = selection
        fast["uv_layers"] = uv_layers
        fast["attributes"] = attributes
        fast["topology"] = topology
        fast["local_bounds"] = local_bounds
        return fast

    def _mesh(self, obj, work, details, output, captured=None):
        if obj.mode != "EDIT":
            if not details:
                from . import native_fingerprint
                fast = native_fingerprint.mesh_capture(obj, work, self.counters)
                if fast is not None:
                    return fast
            else:
                fast = self._mesh_native_details(obj, work, output, captured=captured)
                if fast is not None:
                    return fast
        mesh = obj.data
        digest = hashlib.blake2b(digest_size=32)
        selection = {}
        uv_layers = []
        limitations = []
        weights = hashlib.blake2b(digest_size=32)
        if obj.mode == "EDIT":
            import bmesh
            bm = bmesh.from_edit_mesh(mesh)
            count = (len(bm.verts), len(bm.edges), len(bm.faces), sum(len(f.loops) for f in bm.faces))
            work.take(elements=sum(count) * 4)
            indices = {v: i for i, v in enumerate(bm.verts)}
            positions = array("f", (v for vertex in bm.verts for v in vertex.co))
            edge_vertices = array("i", (indices[v] for e in bm.edges for v in e.verts))
            polygon_sizes = array("i", (len(f.verts) for f in bm.faces))
            edge_indices = {e: i for i, e in enumerate(bm.edges)}
            corner_edges = array("i", (edge_indices[l.edge] for f in bm.faces for l in f.loops))
            for field, collection in (("vertices", bm.verts), ("edges", bm.edges), ("faces", bm.faces)):
                selection[field] = {"count": sum(bool(v.select) for v in collection),
                                    "indices": [i for i, v in enumerate(collection) if v.select] if details else []}
                digest.update(array("b", (int(v.select) | (int(v.hide) << 1) for v in collection)))
            for f in bm.faces:
                digest.update(array("i", [f.material_index]))
                digest.update(array("i", [indices[v] for v in f.verts]))
            # Native Mesh attributes are not synchronized while editing. These
            # flags live on BMesh and must be read even before update_edit_mesh.
            work.take(elements=count[2] + count[1] * 2)
            digest.update(b"live_shading")
            digest.update(array("b", (int(f.smooth) for f in bm.faces)))
            digest.update(array("b", (int(e.smooth) | (int(e.seam) << 1) for e in bm.edges)))
            deform = bm.verts.layers.deform.active
            if deform:
                for index, vertex in enumerate(bm.verts):
                    for group, weight in sorted(vertex[deform].items()):
                        work.take(elements=3)
                        weights.update(array("i", [index, group])); weights.update(array("f", [weight]))
            for name in bm.loops.layers.uv.keys():
                layer = bm.loops.layers.uv[name]
                work.take(elements=count[3] * 5)
                values = array("f", (v for face in bm.faces for loop in face.loops for v in loop[layer].uv))
                digest.update(name.encode("utf-8")); digest.update(values)
                flags = array("b", (int(loop.uv_select_vert if hasattr(loop, "uv_select_vert") else loop[layer].select)
                                    | (int(loop.uv_select_edge if hasattr(loop, "uv_select_edge") else loop[layer].select_edge) << 1) | (int(loop[layer].pin_uv) << 2)
                                    for face in bm.faces for loop in face.loops))
                digest.update(flags)
                uv_layers.append({"name": label(name), "loop_count": count[3],
                                  "selected": sum(bool(v & 1) for v in flags), "pinned": sum(bool(v & 4) for v in flags)})
            # Scalar named built-in sculpt/selection attributes only; no user props.
            for name, domain, code in ((".sculpt_mask", bm.verts, "f"), (".sculpt_face_set", bm.faces, "i")):
                layers = domain.layers.float if code == "f" else domain.layers.int
                layer = layers.get(name)
                if layer:
                    digest.update(name.encode("ascii")); digest.update(array(code, (v[layer] for v in domain)))
            # Base shape-key buffers/custom attributes do not describe every live
            # edit BMesh layer. Inspection is available, authorization is not guessed.
            if mesh.shape_keys:
                limitations.append("live_edit_shape_keys")
            admitted_attrs = {"position", ".edge_verts", ".corner_vert", ".corner_edge", ".select_vert", ".select_edge", ".select_poly",
                              ".hide_vert", ".hide_edge", ".hide_poly", "material_index", "sharp_face", "sharp_edge", "uv_seam", ".sculpt_mask", ".sculpt_face_set",
                              ".uv_select_vert", ".uv_select_edge", ".uv_select_face"}
            if any(a.name not in admitted_attrs and a.name not in bm.loops.layers.uv.keys() and not a.name.startswith(".pn.") for a in mesh.attributes):
                limitations.append("live_edit_custom_mesh_layers")
        else:
            count = (len(mesh.vertices), len(mesh.edges), len(mesh.polygons), len(mesh.loops))
            positions = self.read_mesh_array(mesh, "POINT", mesh.vertices, "co", "f", 3, work, digest)
            edge_vertices = self.read_mesh_array(mesh, "EDGE", mesh.edges, "vertices", "i", 2, work, digest)
            self.read_mesh_array(mesh, "CORNER", mesh.loops, "vertex_index", "i", 1, work, digest)
            corner_edges = self.read_mesh_array(mesh, "CORNER", mesh.loops, "edge_index", "i", 1, work, digest)
            from . import native_fingerprint
            polygon_sizes = self.read(
                mesh.polygons, "loop_total", "i", 1, work, digest,
                reader=lambda buf: native_fingerprint.mesh_polygon_sizes_read(mesh, buf))
            for field, domain, collection in (("vertices", "POINT", mesh.vertices), ("edges", "EDGE", mesh.edges),
                                              ("faces", "FACE", mesh.polygons)):
                selected = self.read_mesh_array(mesh, domain, collection, "select", "b", 1, work, digest)
                self.read_mesh_array(mesh, domain, collection, "hide", "b", 1, work, digest)
                cnt = count_nonzero(selected)
                if details and cnt:
                    import numpy as np
                    indices = np.flatnonzero(np.frombuffer(selected, dtype=np.int8)).tolist()
                else:
                    indices = []
                selection[field] = {"count": cnt, "indices": indices}
            self.read_mesh_array(mesh, "FACE", mesh.polygons, "material_index", "i", 1, work, digest)
            self.read_mesh_array(mesh, "FACE", mesh.polygons, "use_smooth", "b", 1, work, digest)
            native = getattr(mesh, "angelo_vertex_group_weights", None)
            if isinstance(native, bytes):
                # Angelo's native bulk read: exactly the (vertex, group, weight)
                # records the per-vertex walk below hashes, in the same order.
                if len(native) % 12:
                    raise BudgetExceeded("Vertex-group weights exceed the native bulk read")
                work.take(packed=len(native))
                weights.update(native)
            else:
                for vertex in mesh.vertices:
                    for group in vertex.groups:
                        work.take(elements=3)
                        weights.update(array("i", [vertex.index, group.group])); weights.update(array("f", [group.weight]))
            for layer in mesh.uv_layers:
                digest.update(layer.name.encode("utf-8"))
                if hasattr(layer, "uv"):
                    self.read(layer.uv, "vector", "f", 2, work, digest,
                              reader=lambda buf, n=layer.name: native_fingerprint.mesh_attribute_read(
                                  mesh, n, "CORNER", "FLOAT2", buf))
                    pins = self.read(layer.pin, "value", "b", 1, work, digest,
                                     reader=lambda buf, n=layer.name: native_fingerprint.mesh_uv_pin_read(
                                         mesh, n, buf))
                    attribute = mesh.attributes.get(".uv_select_vert")
                    selected = self.read(
                        attribute.data, "value", "b", 1, work, digest,
                        reader=lambda buf: native_fingerprint.mesh_attribute_read(
                            mesh, ".uv_select_vert", "CORNER", "BOOLEAN", buf)) if attribute else []
                else:
                    self.read(layer.data, "uv", "f", 2, work, digest)
                    pins = self.read(layer.data, "pin_uv", "b", 1, work, digest)
                    selected = self.read(layer.data, "select", "b", 1, work, digest)
                    self.read(layer.data, "select_edge", "b", 1, work, digest)
                uv_layers.append({"name": label(layer.name), "loop_count": len(layer.data),
                                  "active": layer.name == mesh.uv_layers.active.name if mesh.uv_layers.active else False,
                                  "active_render": bool(layer.active_render), "selected": count_nonzero(selected),
                                  "pinned": count_nonzero(pins)})
            captured_attrs = {"position", ".edge_verts", ".corner_vert", ".corner_edge", ".select_vert", ".select_edge", ".select_poly",
                              ".hide_vert", ".hide_edge", ".hide_poly", "material_index", "sharp_face", *[l.name for l in mesh.uv_layers]}
            attributes = []
            for attribute in mesh.attributes:
                work.take(items=1)
                name = attribute.name
                attributes.append({"name": label(name), "domain": attribute.domain, "type": attribute.data_type, "count": len(attribute.data)})
                if name in captured_attrs or name.startswith(".pn."):
                    continue
                digest.update(dump([name, attribute.domain, attribute.data_type]).encode("utf-8"))
                spec = ATTRIBUTE_READS.get(attribute.data_type)
                if spec:
                    self.read(attribute.data, *spec, work, digest, packed=True,
                              reader=lambda buf, a=attribute: native_fingerprint.mesh_attribute_read(
                                  mesh, a.name, a.domain, a.data_type, buf))
                else:
                    limitations.append("unread_mesh_attribute_type:" + attribute.data_type)
            if mesh.shape_keys:  # Every Key setting, key setting and point (shape_key_state, as for lattices and curves).
                from .shape_key_state import key_digest
                digest.update(key_digest(mesh.shape_keys, "MESH", work).encode("ascii"))
        # Also covers live Edit Mode positions, which come from BMesh, not read().
        if not all_finite(positions):
            raise coded(SceneQueryError("Non-finite original geometry cannot provide a trustworthy revision"),
                        "UNSUPPORTED")
        digest.update(positions); digest.update(edge_vertices); digest.update(polygon_sizes)
        digest.update(str(count).encode("ascii")); digest.update(weights.digest())
        digest.update(dump(uv_layers).encode("utf-8"))
        digest.update(dump(self.metadata.settings(obj, ("active_shape_key_index", "use_shape_key_edit_mode", "show_only_shape_key"))).encode("utf-8"))
        result = {"source": "LIVE_EDIT_MESH" if obj.mode == "EDIT" else "ORIGINAL_MESH",
                  "vertices": count[0], "edges": count[1], "faces": count[2], "corners": count[3],
                  "geometry_revision": digest.hexdigest(), "selection": selection,
                  "uv_layers": uv_layers, "shape_key_count": len(mesh.shape_keys.key_blocks) if mesh.shape_keys else 0,
                  "revision_limitations": limitations}
        if obj.mode != "EDIT" and not limitations:
            from . import native_fingerprint
            native_rev = native_fingerprint.mesh_revision_for_details(obj, work)
            if native_rev is not None:
                result["geometry_revision"] = native_rev
        if obj.mode != "EDIT":
            result["attributes"] = attributes
        if details:
            result["topology"], result["local_bounds"] = self._mesh_details_from_arrays(
                count, positions, edge_vertices, corner_edges, polygon_sizes, selection, output, work=work)
        return result

    def uv_details(self, obj, work):
        """Exact UV layer summary (with pin/selection counts) for detail queries on native-hashed meshes."""
        if obj.type != "MESH" or obj.mode == "EDIT":
            return self.uv_metadata(obj, work)
        mesh = obj.data
        result = []
        active_layer = getattr(mesh.uv_layers, "active", None)
        active_name = active_layer.name if active_layer is not None else None
        from . import native_fingerprint
        for layer in mesh.uv_layers:
            if hasattr(layer, "uv"):
                pins = self.read(layer.pin, "value", "b", 1, work,
                                 reader=lambda buf, n=layer.name: native_fingerprint.mesh_uv_pin_read(
                                     mesh, n, buf))
                attribute = mesh.attributes.get(".uv_select_vert")
                selected = self.read(
                    attribute.data, "value", "b", 1, work,
                    reader=lambda buf: native_fingerprint.mesh_attribute_read(
                        mesh, ".uv_select_vert", "CORNER", "BOOLEAN", buf)) if attribute else []
            else:
                pins = self.read(layer.data, "pin_uv", "b", 1, work)
                selected = self.read(layer.data, "select", "b", 1, work)
            result.append({"name": label(layer.name), "loop_count": len(layer.data),
                           "active": (bool(getattr(layer, "active", False)) if active_name is None
                                      else layer.name == active_name),
                           "active_render": bool(getattr(layer, "active_render", False)),
                           "selected": count_nonzero(selected), "pinned": count_nonzero(pins)})
        return result

    def uv_metadata(self, obj, work):
        """Useful layer metadata even when coordinates exceed the mesh budget."""
        if obj.type != "MESH":
            return []
        result = []
        for layer in islice(obj.data.uv_layers, self.max_list):
            work.take(items=1)
            item = {"name": label(layer.name), "active": bool(layer.active), "active_render": bool(layer.active_render),
                    "source": "ORIGINAL_LAYER_METADATA", "loop_count": len(layer.uv) if hasattr(layer, "uv") else len(layer.data),
                    "selection_counts_available": False}
            if obj.mode == "EDIT":
                item.update(source="LIVE_EDIT_COUNTS_UNAVAILABLE", loop_count=None)
            result.append(item)
        return result
