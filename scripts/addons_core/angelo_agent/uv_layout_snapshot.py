# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout's edit-mesh snapshot (doc/angelo/uv_layout.rst). Every finish restores selection. A refusal, stop or
failure also rolls back UV coordinates and layers. Main thread only."""

import hashlib
import logging

import bmesh
import bpy
import numpy as np

from . import scene_queries

LOG = logging.getLogger(__name__)


def edit_lifetime(obj):
    """Unique runtime lifetime of ``obj``'s active edit mesh, or None when not editing (or in host fakes)."""
    try:
        from _bpy import _angelo_uv_inspect
    except ImportError:
        return None
    reader = getattr(_angelo_uv_inspect, "edit_mesh_lifetime", None)
    return None if reader is None else reader(obj)


def is_confined():
    """Whether this thread currently runs under Angelo's script confinement."""
    try:
        from _bpy import _angelo_guard
    except ImportError:
        return False
    check = getattr(_angelo_guard, "confined", None)
    return bool(check()) if check is not None else False


def _visible(obj, view_layer, viewport):
    return obj.visible_get(view_layer=view_layer) if viewport is None else obj.visible_get(
        view_layer=view_layer, viewport=viewport)


def edit_mode_meshes(view_layer, *, include_hidden=False, viewport=None, include_shared_data=False):
    """Synchronized list of mesh objects currently in Edit Mode (or sharing an active edit-mesh datablock when
    ``include_shared_data``) in ``view_layer`` (native when available)."""
    if view_layer is None:
        return []
    try:
        from _bpy import _angelo_uv_inspect
    except ImportError:
        _angelo_uv_inspect = None
    reader = getattr(_angelo_uv_inspect, "edit_mode_meshes", None)
    if reader is not None:
        return reader(view_layer, bool(include_hidden), viewport, bool(include_shared_data))
    return [obj for obj in view_layer.objects if obj.type == "MESH"
            and (obj.mode == "EDIT"
                 or (include_shared_data and getattr(getattr(obj, "data", None), "is_editmode", False)))
            and (include_hidden or _visible(obj, view_layer, viewport))]


def _owned_stock_exit(obj, editing, owned_meshes, life_of):
    """Whether stock ``object.mode_set(mode='OBJECT')`` touching ``obj`` only affects edit state owned by ``editing``."""
    uid = getattr(obj, "session_uid", id(obj))
    if obj.mode == "EDIT":
        return uid in editing
    data = getattr(obj, "data", None)
    if data is None:
        return False
    mesh_uid = getattr(data, "session_uid", id(data))
    if mesh_uid not in owned_meshes:
        return False
    expected = owned_meshes[mesh_uid]
    return expected is None or life_of is None or life_of(obj) == expected


def _stock_leave_layer(scene, layer, editing, life_of=None):
    """Exit Edit Mode via stock ``mode_set`` only if every edit object and edit datablock reachable in ``layer`` is
    owned by ``editing``."""
    layer_reachable = edit_mode_meshes(layer, include_hidden=True, include_shared_data=True)
    owned_in_layer = [obj for obj in layer_reachable
                      if obj.mode == "EDIT" and getattr(obj, "session_uid", id(obj)) in editing]
    if not owned_in_layer:
        return False
    owned_meshes = {getattr(obj.data, "session_uid", id(obj.data)): expected
                    for obj, expected in editing.values() if getattr(obj, "data", None) is not None}
    if any(not _owned_stock_exit(obj, editing, owned_meshes, life_of) for obj in layer_reachable):
        return False
    active = owned_in_layer[0]
    prev_active = layer.objects.active
    changed_active = prev_active != active
    try:
        if changed_active:
            layer.objects.active = active
        with bpy.context.temp_override(scene=scene, view_layer=layer, object=active, active_object=active):
            result = bpy.ops.object.mode_set("EXEC_DEFAULT", False, mode="OBJECT")
    finally:
        if changed_active:
            layer.objects.active = prev_active
    for uid in list(editing):
        if editing[uid][0].mode != "EDIT":
            del editing[uid]
    return result == {"FINISHED"}


def late_exit_report(cleanup_error):
    """Describe actual UV, mode and Undo state when Object Mode exit fails after packing already succeeded."""
    return "%s; packed UVs remain in Edit Mode with no layout Undo step pushed" % cleanup_error


def leave_edit_sessions(opened_sessions, scene, view_layer_ref, log=None, *, allow_stock=False):
    """Exit only edit sessions opened by a layout whose edit-mesh lifetime still matches, within ``scene``.
    Returns None on success or an error string when any opened session could not be exited."""
    if not opened_sessions or scene is None:
        return None
    logger = LOG if log is None else log
    try:
        from _bpy import _angelo_uv_inspect
        life_of = getattr(_angelo_uv_inspect, "edit_mesh_lifetime", None)
        editing = {}
        for obj in bpy.data.objects:
            uid = obj.session_uid
            if uid not in opened_sessions or obj.mode != "EDIT":
                continue
            expected = opened_sessions[uid]
            if expected is not None and life_of is not None and life_of(obj) != expected:
                continue   # Original edit session ended and was replaced: never close the new one.
            editing[uid] = (obj, expected)
        if not editing:
            return None
        held = view_layer_ref() if view_layer_ref is not None else None
        layers = [layer for layer in scene.view_layers if layer != held]
        if held is not None:
            layers.insert(0, held)
        use_stock = allow_stock and is_confined()
        for layer in layers:
            if use_stock:
                _stock_leave_layer(scene, layer, editing, life_of)
            else:
                for uid, (obj, expected) in list(editing.items()):
                    exited = (_angelo_uv_inspect.leave_edit_mode(layer, obj) if expected is None
                              else _angelo_uv_inspect.leave_edit_mode(layer, obj, expected))
                    if exited:
                        del editing[uid]
            if not editing:
                return None
        names = ", ".join(obj.name for obj, _expected in editing.values())
        logger.warning("UV Layout: no synchronized view layer holds %s for Object Mode restore", names)
        return "UV Layout: Object Mode could not be restored for %s" % names
    except Exception as error:
        logger.exception("UV Layout: Object Mode could not be restored")
        return "UV Layout: Object Mode could not be restored: %s" % (str(error) or type(error).__name__)


def verify_sessions(saved):
    """First mesh name whose document epoch, identity, Edit Mode or edit-mesh lifetime changed since ``snapshot``."""
    snap_epoch, entries = saved
    if scene_queries.document_epoch() != snap_epoch:
        return entries[0][0] if entries else None
    for name, obj_uid, mesh_uid, lifetime, *_rest in entries:
        obj = bpy.data.objects.get(name)
        if (obj is None or obj.type != "MESH" or not obj.data.is_editmode
                or getattr(obj, "session_uid", None) != obj_uid
                or getattr(obj.data, "session_uid", None) != mesh_uid
                or (lifetime is not None and edit_lifetime(obj) != lifetime)):
            return name
    return None


def mesh_topology(obj, scratch=None):
    """What a layout's fixed islands and its snapshot assume of a mesh in Edit Mode: its vertex count, ordered edge
    endpoints, and every face's corners by vertex in order (as one hash). Packing never changes them; faces or edges
    added, removed or rebuilt meanwhile (by the person between two packs, a timer or a script) do, and then neither the
    islands nor the saved corners fit."""
    owned = scratch is None
    if owned:
        scratch = bpy.data.meshes.new("Angelo UV Layout topology")
    try:
        if owned:
            bmesh.from_edit_mesh(obj.data).to_mesh(scratch)
        corners = np.empty(len(scratch.loops), dtype=np.int32)
        attribute = scratch.attributes.get(".corner_vert")
        (attribute.data.foreach_get("value", corners) if attribute is not None
         else scratch.loops.foreach_get("vertex_index", corners))
        starts = np.empty(len(scratch.polygons), dtype=np.int32)
        scratch.polygons.foreach_get("loop_start", starts)
        edges = np.empty(len(scratch.edges) * 2, dtype=np.int32)
        if len(scratch.edges):
            scratch.edges.foreach_get("vertices", edges)
        digest = hashlib.blake2b(digest_size=16)
        digest.update(edges.tobytes())
        digest.update(starts.tobytes())
        digest.update(corners.tobytes())
        return len(scratch.vertices), len(scratch.edges), len(scratch.polygons), digest.digest()
    finally:
        if owned:
            bpy.data.meshes.remove(scratch)


def _uv_layer_io(layer, buf, write=False):
    col, prop = (layer.uv, "vector") if hasattr(layer, "uv") else (layer.data, "uv")
    (col.foreach_set if write else col.foreach_get)(prop, buf)


def _uv_mask(scratch, name, size, fallback):
    if not size:
        return np.empty(0, dtype=bool)
    attribute = scratch.attributes.get(name)
    if attribute is None:
        # BMesh exports these attributes only when it has a UV map. Its raw flags can outlive that map.
        return np.fromiter(fallback, dtype=bool, count=size)
    mask = np.empty(size, dtype=bool)
    attribute.data.foreach_get("value", mask)
    return mask


def snapshot(objects):
    """Record the mesh and UV selections, UV coordinates and layers, and the identity and topology they fit."""
    epoch = scene_queries.document_epoch()
    saved = []
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        active = bm.loops.layers.uv.active
        active_name, uv_names = (active.name if active else None), set(bm.loops.layers.uv.keys())
        scratch = bpy.data.meshes.new("Angelo UV Layout snapshot")
        try:
            bm.to_mesh(scratch)
            topology = mesh_topology(obj, scratch=scratch)
            corners = np.empty(len(scratch.loops) * 2 if active_name is not None else 0, dtype=np.float32)
            if active_name is not None and len(scratch.loops):
                _uv_layer_io(scratch.uv_layers[active_name], corners, write=False)
            selected = tuple(np.empty(len(c), dtype=bool) for c in (scratch.vertices, scratch.edges, scratch.polygons))
            for col, buf in zip((scratch.vertices, scratch.edges, scratch.polygons), selected):
                if len(col):
                    col.foreach_get("select", buf)
            uv_selected = (
                _uv_mask(scratch, ".uv_select_face", len(scratch.polygons), (face.uv_select for face in bm.faces)),
                _uv_mask(scratch, ".uv_select_vert", len(scratch.loops),
                         (loop.uv_select_vert for face in bm.faces for loop in face.loops)),
                _uv_mask(scratch, ".uv_select_edge", len(scratch.loops),
                         (loop.uv_select_edge for face in bm.faces for loop in face.loops)),
            )
        finally:
            bpy.data.meshes.remove(scratch)
        saved.append((obj.name, getattr(obj, "session_uid", None), getattr(obj.data, "session_uid", None),
                      edit_lifetime(obj), uv_names, active_name, corners, selected, uv_selected,
                      bm.uv_select_sync_valid, topology))
    return epoch, saved


def restore(saved, *, restore_uvs=True):
    """Restore selection in place on the live edit BMesh, and roll back UVs when requested.
    Returns the names it could not restore (epoch, identity, edit-mesh lifetime or topology changed, or out of Edit
    Mode), never raising."""
    snap_epoch, entries = saved
    if scene_queries.document_epoch() != snap_epoch:
        return [entry[0] for entry in entries]
    missed = []
    for (name, obj_uid, mesh_uid, lifetime, uv_names, active_name, corners, selected, uv_selected,
         sync_valid, topology) in entries:
        obj = bpy.data.objects.get(name)
        if (obj is None or obj.type != "MESH" or not obj.data.is_editmode
                or getattr(obj, "session_uid", None) != obj_uid
                or getattr(obj.data, "session_uid", None) != mesh_uid
                or (lifetime is not None and edit_lifetime(obj) != lifetime)):
            missed.append(name)
            continue
        try:
            bm = bmesh.from_edit_mesh(obj.data)
            if restore_uvs and active_name is not None and bm.loops.layers.uv.get(active_name) is None:
                missed.append(name)
                continue
            if mesh_topology(obj) != topology or (
                    len(bm.verts), len(bm.edges), len(bm.faces)) != tuple(len(s) for s in selected):
                missed.append(name)
                continue
            uv_pairs = None
            if restore_uvs:
                for uv_layer in [layer for key, layer in bm.loops.layers.uv.items() if key not in uv_names]:
                    bm.loops.layers.uv.remove(uv_layer)
                if active_name is not None:
                    uv_layer = bm.loops.layers.uv[active_name]
                    uv_pairs = iter(corners.reshape(-1, 2).tolist())
            # Mesh selection writes cascade to lower domains. Restore faces, then edges, then vertices.
            for elem_seq, mask in ((bm.faces, selected[2]), (bm.edges, selected[1]), (bm.verts, selected[0])):
                for elem, was in zip(elem_seq, memoryview(mask)):
                    elem.select = was
            uv_faces, uv_verts, uv_edges = map(memoryview, uv_selected)
            uv_loops = zip(uv_verts, uv_edges)
            for face, was in zip(bm.faces, uv_faces):
                face.uv_select = was
                for loop in face.loops:
                    loop.uv_select_vert, loop.uv_select_edge = next(uv_loops)
                    if uv_pairs is not None:
                        loop[uv_layer].uv = next(uv_pairs)
            bm.uv_select_sync_valid = sync_valid
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        except Exception:  # noqa: BLE001 - isolate per-mesh rollback failures so remaining meshes restore.
            missed.append(name)
    return missed
