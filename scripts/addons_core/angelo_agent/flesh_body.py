# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh on a body: measuring it, the modifier, its colliders and removal (doc/angelo/flesh.rst).

The deformation is the native **Flesh** modifier (``FleshModifier``, type ``FLESH``): joints swell and tighten from the
pose, colliders press in with a bulge around each contact. It reads each vertex's thickness through the body at rest
from the ``flesh_thickness`` point attribute, which ``measure`` writes once (a ray through the body along each
vertex's inward normal). Each body's colliders are a collection of their own, not linked to any scene, named
``<body> Colliders``. Nothing here pushes an Undo step; the operators do (``flesh``).
"""

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from . import flesh_logic as logic, mesh_buffers


def has_armature(obj):
    return obj is not None and obj.type == 'MESH' and any(
        m.type == 'ARMATURE' and m.object is not None for m in obj.modifiers)


def flesh_modifier(obj):
    """The body's Flesh modifier (the first), or None."""
    if obj is None or obj.type != 'MESH':
        return None
    return next((m for m in obj.modifiers if m.type == 'FLESH'), None)


def levels_above(obj):
    """Subdivision Surface and Multiresolution levels enabled in the viewport above the Flesh modifier."""
    levels = 0
    for modifier in obj.modifiers:
        if modifier.type == 'FLESH':
            break
        if modifier.type == 'SUBSURF' and modifier.show_viewport:
            levels += modifier.levels
        elif modifier.type == 'MULTIRES' and modifier.show_viewport:
            levels += modifier.levels
    return levels


def is_set_up(obj):
    return flesh_modifier(obj) is not None


def is_measured(obj):
    return obj is not None and obj.type == 'MESH' and obj.data.attributes.get(logic.THICKNESS_ATTRIBUTE) is not None


# -- Measuring -------------------------------------------------------------------------------------------------------

def _rest_arrays(mesh):
    count = len(mesh.vertices)
    co = np.empty(count * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, co)
    normals = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("normal", normals)
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    return co.reshape(-1, 3), normals.reshape(-1, 3), edges.reshape(-1, 2)


def measure_thickness(mesh):
    """Each vertex's thickness through the body at rest via a cavity-aware 5-ray inward cone,
    kept within the body's median bounds and smoothed. Returns (per-vertex thickness, median, median_edge)."""
    co, normals, edges = _rest_arrays(mesh)
    polygons = [tuple(p.vertices) for p in mesh.polygons]
    tree = BVHTree.FromPolygons(co.tolist(), polygons, all_triangles=False)
    lengths = np.linalg.norm(co[edges[:, 0]] - co[edges[:, 1]], axis=1) if len(edges) else np.zeros(1)
    median_edge = float(np.median(lengths)) if len(lengths) else 0.0
    n_verts = len(co)
    local_edge = np.full(n_verts, median_edge, dtype=np.float64)
    if len(edges) and n_verts:
        deg = np.bincount(edges.ravel(), minlength=n_verts).astype(np.float64)
        esum = np.zeros(n_verts, dtype=np.float64)
        np.add.at(esum, edges[:, 0], lengths)
        np.add.at(esum, edges[:, 1], lengths)
        local_edge = np.where(deg > 0.0, esum / np.maximum(deg, 1.0), median_edge)

    start = max(median_edge * 0.01, 1e-7)
    found = []
    cavity_exit = np.zeros(n_verts, dtype=bool)
    ray_cast = tree.ray_cast
    for idx, (point, normal) in enumerate(zip(co.tolist(), normals.tolist())):
        dx, dy, dz = -normal[0], -normal[1], -normal[2]
        nlen = (dx * dx + dy * dy + dz * dz) ** 0.5
        if nlen < 1e-6:
            found.append(None)
            continue
        dx, dy, dz = dx / nlen, dy / nlen, dz / nlen
        # Build orthonormal tangent pair (t1, t2) for a 5-ray ~23 deg inward cone
        rx, ry, rz = (0.0, 0.0, 1.0) if abs(dz) < 0.85 else (1.0, 0.0, 0.0)
        t1x, t1y, t1z = dy * rz - dz * ry, dz * rx - dx * rz, dx * ry - dy * rx
        t1l = (t1x * t1x + t1y * t1y + t1z * t1z) ** 0.5
        t1x, t1y, t1z = t1x / t1l, t1y / t1l, t1z / t1l
        t2x, t2y, t2z = dy * t1z - dz * t1y, dz * t1x - dx * t1z, dx * t1y - dy * t1x
        cone = [(dx, dy, dz)]
        for sx, sy, sz in ((t1x, t1y, t1z), (-t1x, -t1y, -t1z), (t2x, t2y, t2z), (-t2x, -t2y, -t2z)):
            vx, vy, vz = dx + 0.42 * sx, dy + 0.42 * sy, dz + 0.42 * sz
            vl = (vx * vx + vy * vy + vz * vz) ** 0.5
            cone.append((vx / vl, vy / vl, vz / vl))
        le = max(float(local_edge[idx]), start)
        thin_thr, cav_span = 4.5 * le, 12.0 * le
        samples = []
        n_exiting = 0
        px, py, pz = point
        for rdx, rdy, rdz in cone:
            hit = ray_cast((px + rdx * start, py + rdy * start, pz + rdz * start), (rdx, rdy, rdz))
            if hit[0] is None:
                continue
            d_ray = hit[3] + start
            exiting_wall = (hit[1][0] * rdx + hit[1][1] * rdy + hit[1][2] * rdz) > 0.05
            if exiting_wall:
                n_exiting += 1
            if exiting_wall and d_ray < thin_thr:
                h1 = hit[0]
                hit2 = ray_cast((h1[0] + rdx * start, h1[1] + rdy * start, h1[2] + rdz * start), (rdx, rdy, rdz), cav_span)
                if hit2[0] is not None and (hit2[1][0] * rdx + hit2[1][1] * rdy + hit2[1][2] * rdz) < -0.10:
                    h2 = hit2[0]
                    hit3 = ray_cast((h2[0] + rdx * start, h2[1] + rdy * start, h2[2] + rdz * start), (rdx, rdy, rdz))
                    if hit3[0] is not None:
                        h3 = hit3[0]
                        d3 = ((h3[0] - px) ** 2 + (h3[1] - py) ** 2 + (h3[2] - pz) ** 2) ** 0.5
                        if d3 > d_ray:
                            d_ray = d3
            samples.append(d_ray)
        if samples:
            samples.sort()
            found.append(samples[len(samples) // 2])
            cavity_exit[idx] = n_exiting > 0
        else:
            found.append(None)

    values, median = logic.clamp_thickness(found)
    values = np.asarray(values, dtype=np.float64)
    if median > 0.0 and len(values):
        edge_floor = np.minimum(median * 0.65, 4.0 * local_edge)
        values = np.where(cavity_exit & (values < edge_floor) & (values < 0.45 * median), edge_floor, values)
        values = np.clip(values, median * logic.THICKNESS_MIN_RATIO, median * logic.THICKNESS_MAX_RATIO)
    if len(edges) and len(values):
        values = _smooth(values, edges, logic.THICKNESS_SMOOTH_PASSES)
    return values, median, median_edge


def pieces(count, edges):
    """Each vertex's connected piece (0, 1, ...: vertices joined by edges share one), by hooking each edge's larger
    label onto its smaller one and jumping labels until nothing changes (a few dozen passes, whatever the mesh)."""
    labels = np.arange(count, dtype=np.int64)
    if len(edges):
        a, b = edges[:, 0].astype(np.int64), edges[:, 1].astype(np.int64)
        while True:
            la, lb = labels[a], labels[b]
            low = np.minimum(la, lb)
            hooked = labels.copy()
            np.minimum.at(hooked, la, low)
            np.minimum.at(hooked, lb, low)
            while True:
                jumped = hooked[hooked]
                if np.array_equal(jumped, hooked):
                    break
                hooked = jumped
            if np.array_equal(hooked, labels):
                break
            labels = hooked
    return np.unique(labels, return_inverse=True)[1].astype(np.int32)


def store_pieces(mesh, values):
    attribute = mesh.attributes.get(logic.PIECE_ATTRIBUTE)
    if attribute is not None and (attribute.domain != 'POINT' or attribute.data_type != 'INT'):
        mesh.attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = mesh.attributes.new(logic.PIECE_ATTRIBUTE, 'INT', 'POINT')
    attribute.data.foreach_set("value", np.asarray(values, dtype=np.int32))


def _smooth(values, edges, passes):
    count = len(values)
    degree = np.bincount(edges.ravel(), minlength=count).astype(np.float64)
    for _ in range(passes):
        total = np.zeros(count)
        np.add.at(total, edges[:, 0], values[edges[:, 1]])
        np.add.at(total, edges[:, 1], values[edges[:, 0]])
        values = np.where(degree > 0, 0.5 * values + 0.5 * total / np.maximum(degree, 1.0), values)
    return values


def store_thickness(mesh, values):
    attribute = mesh.attributes.get(logic.THICKNESS_ATTRIBUTE)
    if attribute is not None and (attribute.domain != 'POINT' or attribute.data_type != 'FLOAT'):
        mesh.attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = mesh.attributes.new(logic.THICKNESS_ATTRIBUTE, 'FLOAT', 'POINT')
    attribute.data.foreach_set("value", np.asarray(values, dtype=np.float32))
    mesh.update()


def measure(obj, size_smoothing=True):
    """Measure the body's thickness at rest (again; ``check_body`` first) and, with ``size_smoothing``, size the strain
    smoothing to it (a new modifier, or the person asking to measure again; a rerun of setup keeps their value).
    Returns the median thickness and edge."""
    check_body(obj)
    values, median, median_edge = measure_thickness(obj.data)
    _, _, edges = _rest_arrays(obj.data)
    obj.data[logic.MEASURED_PROPERTY] = True
    store_pieces(obj.data, pieces(len(obj.data.vertices), edges))
    store_thickness(obj.data, values)
    modifier = flesh_modifier(obj)
    if modifier is not None and size_smoothing:
        modifier.smooth_iterations = logic.smooth_passes(median, median_edge)
    return median, median_edge


# -- What a body must be before anything is written -------------------------------------------------------------

class Refused(Exception):
    """A body Flesh must not write to, with the person-facing reason (``flesh`` reports it; nothing was written)."""

    def __init__(self, message, **fields):
        super().__init__(message)
        self.message, self.fields = message, fields


NOT_EDITABLE, IN_EDIT_MODE, FOREIGN_ATTRIBUTE = logic.NOT_EDITABLE, logic.IN_EDIT_MODE, logic.FOREIGN_ATTRIBUTE
IN_OTHER_MODE = logic.IN_OTHER_MODE


def check_mode(obj):
    """Raise ``Refused`` unless ``obj`` is in Object or Pose Mode and its mesh is not in Edit Mode. Its mesh can be
    in Edit Mode through another object sharing it, anywhere in the file (its attributes are not writable then): that
    object is named, the one to take out of Edit Mode. Pose Mode uses global Undo; any other mode (Sculpt, Particle
    Edit, Weight Paint...) makes Blender's Undo step that mode's own kind, which would not hold Flesh's change."""
    mesh = obj.data
    if getattr(mesh, "is_editmode", False):
        editor = next((o for o in bpy.data.objects if o.data == mesh and o.mode == 'EDIT'), obj)
        raise Refused(IN_EDIT_MODE, object=editor.name)
    if obj.mode == 'EDIT':
        raise Refused(IN_EDIT_MODE, object=obj.name)
    if obj.mode not in ('OBJECT', 'POSE'):
        raise Refused(IN_OTHER_MODE, object=obj.name)


def check_body(obj):
    """Raise ``Refused`` unless Flesh may write to ``obj``: a local object whose mesh is local and editable (a local
    object can use a linked or overridden mesh), in Object Mode with its mesh (``check_mode``), and whose
    ``flesh_thickness`` / ``flesh_piece`` attributes, if any, are Flesh's own (an artist's attribute of that name is
    never overwritten, nor deleted by Remove)."""
    mesh = obj.data
    if obj.library is not None or mesh is None or mesh.library is not None or mesh.override_library is not None:
        raise Refused(NOT_EDITABLE, object=obj.name)
    check_mode(obj)
    if not mesh.get(logic.MEASURED_PROPERTY):
        for attribute in (logic.THICKNESS_ATTRIBUTE, logic.PIECE_ATTRIBUTE):
            if mesh.attributes.get(attribute) is not None:
                raise Refused(FOREIGN_ATTRIBUTE, object=obj.name, attribute=attribute)


# -- The modifier and its colliders ----------------------------------------------------------------------------------

def owns(obj, collection):
    """Whether ``collection`` is ``obj``'s own collider collection, the only kind Flesh changes: one Flesh made
    (marked), local, and used by nothing but this body's modifier. A scene collection the agent or a person chose, a
    duplicated body's shared one, a linked one: never changed in place (the body gets its own copy, ``_replace``)."""
    modifier = flesh_modifier(obj)
    return (collection is not None and modifier is not None and modifier.collection == collection
            and collection.library is None and collection.override_library is None
            and bool(collection.get(logic.OWNER_PROPERTY)) and collection.users == 1)


def _acting(obj, objects):
    """Of ``objects``, those that can press into ``obj``: a surface, never the body itself."""
    return [o for o in objects if o != obj and o.type in logic.SURFACE_TYPES]


def _new_collection(obj, members):
    collection = bpy.data.collections.new(obj.name + logic.COLLIDERS_SUFFIX)
    collection[logic.OWNER_PROPERTY] = True
    for member in members:
        collection.objects.link(member)
    return collection


def _discard(collection):
    """Remove ``collection`` when it is one Flesh made (marked, local, no override) and nothing uses it any more: the
    same ownership test as every change (``owns``), never someone else's collection."""
    if (collection is not None and collection.users == 0 and collection.get(logic.OWNER_PROPERTY)
            and collection.library is None and collection.override_library is None):
        bpy.data.collections.remove(collection)


def _replace(obj, members):
    """Point the body's modifier at its own new collection holding ``members`` (None when there are none); the old
    one is left as it was, and removed only when it was Flesh's own and nothing uses it any more."""
    modifier = flesh_modifier(obj)
    old = modifier.collection
    modifier.collection = _new_collection(obj, members) if members else None
    _discard(old)
    return modifier.collection


def depends_on(source, target):
    """Whether ``source``'s result reads ``target``'s shape (its evaluated geometry or pose), so that ``target``
    reading ``source`` back would be a dependency cycle: the add-on's one dependency walker
    (``object_dependencies.walk``), which tells placement from shape. A prop parented to the body by its transform,
    or a constraint reading only its origin, reads its placement and is no cycle; a vertex parent (also through an
    intermediate object), a Geometry Nodes input, a modifier or a pose bone's constraint reading its shape is. A walk
    cut short by its limit counts as a cycle."""
    from . import object_dependencies
    found = object_dependencies.walk(source, DEPENDENCY_LIMIT, roles=(object_dependencies.PLACEMENT,
                                                                      object_dependencies.SHAPE),
                                     relations=True,   # The graph's edges, muted constraints' too,
                                     scenes=tuple(target.users_scene))   # in the graphs that hold the body.
    return object_dependencies._key(target) in found.shaped or not found.complete


DEPENDENCY_LIMIT = 512   # Objects one collider's dependencies may reach before the check refuses it.


def setup(obj):
    """Set flesh up on one body (``check_body`` first): add the Flesh modifier when it has none (Blender places it
    right after the deform-only modifiers, so a Subdivision Surface after them smooths the result) and measure it.
    Running it again re-measures and keeps the person's settings (the strain smoothing too) and colliders. Returns
    the modifier."""
    check_body(obj)
    modifier = flesh_modifier(obj)
    added = modifier is None
    if added:
        modifier = obj.modifiers.new(logic.MODIFIER_NAME, 'FLESH')
        from .studios.body_jiggle.gn_builder import enforce_modifier_order
        enforce_modifier_order(obj)
    measure(obj, size_smoothing=added)
    return modifier


def add_colliders(obj, colliders):
    """Make ``colliders`` press into the body. Returns (added, refused): names added, and names refused because they
    read the body back (a body that is its collider's collider, both ways, is a dependency cycle). Nothing changes,
    and no collection is made, when nothing is added. A collection the body does not own (``owns``) is never changed:
    the body gets its own, holding the same colliders and the new ones."""
    modifier = flesh_modifier(obj)
    present = _acting(obj, modifier.collection.all_objects) if modifier.collection is not None else []
    chosen, refused = [], []
    for collider in colliders:
        if collider in present or collider in chosen or _acting(obj, [collider]) == []:
            continue
        if depends_on(collider, obj):
            refused.append(collider.name)
        else:
            chosen.append(collider)
    if not chosen:
        return [], refused
    if owns(obj, modifier.collection):
        for collider in chosen:
            modifier.collection.objects.link(collider)
    else:
        _replace(obj, present + chosen)
    obj.update_tag()
    return [collider.name for collider in chosen], refused


def remove_colliders(obj, colliders=None):
    """Stop ``colliders`` (objects; None: every one) pressing into the body. Returns the names removed. The body's
    own collection loses them; a collection it does not own, or a collider in a child collection, is never changed:
    the body gets its own with the rest (none left: no collection)."""
    modifier = flesh_modifier(obj)
    if modifier is None or modifier.collection is None:
        return []
    present = _acting(obj, modifier.collection.all_objects)
    leaving = [o for o in present if colliders is None or o in colliders]
    if not leaving:
        return []
    direct = list(modifier.collection.objects)
    if owns(obj, modifier.collection) and all(o in direct for o in leaving):
        for collider in leaving:
            modifier.collection.objects.unlink(collider)
    if not owns(obj, modifier.collection) or any(o in leaving for o in modifier.collection.all_objects):
        # A collection it does not own, or a collider also reached through a child collection: its own new one with
        # the rest, so the removed collider really stops pressing.
        _replace(obj, [o for o in present if o not in leaving])
    obj.update_tag()
    return [o.name for o in leaving]


def clear_colliders(obj):
    """No collider collection at all, whatever it held (only the body, or objects with no surface, too). Returns
    whether anything changed."""
    modifier = flesh_modifier(obj)
    if modifier is None or modifier.collection is None:
        return False
    _replace(obj, [])
    obj.update_tag()
    return True


def in_scene(obj, scene):
    """Whether ``obj`` is in ``scene`` (its collections, recursively): Blender's own name lookup of the scene's
    objects first (C-speed, no list of every scene the object is in), and the object's scenes only when another
    object (a linked one) answers to the same name."""
    found = scene.objects.get(obj.name)
    if found is None:
        return False
    return found == obj or scene in obj.users_scene


def colliders(obj, scene=None):
    """The objects pressing into the body: its collection's (with child collections), surfaces only, never the body,
    and only those in ``scene`` when given (a collider deleted from the scene stays in the collection, as the
    collection is one of its users, but no longer presses: the modifier reads the evaluated scene's objects only)."""
    modifier = flesh_modifier(obj)
    if modifier is None or modifier.collection is None:
        return []
    found = _acting(obj, modifier.collection.all_objects)
    return [o for o in found if scene is None or in_scene(o, scene)]


def colliders_by_modifier(obj, scene=None):
    """(modifier, its colliders in ``scene`` when given) for each Flesh modifier of the body, in stack order: each
    modifier's own, as each one presses only its own collection's."""
    found = []
    for modifier in (m for m in obj.modifiers if m.type == 'FLESH'):
        members = _acting(obj, modifier.collection.all_objects) if modifier.collection is not None else []
        found.append((modifier, [o for o in members if scene is None or in_scene(o, scene)]))
    return found


def collider_names(obj, scene=None):
    return tuple(o.name for o in colliders(obj, scene))


def check_remove(obj):
    """Raise ``Refused`` unless ``remove`` may take flesh off ``obj``: a local object, in Object Mode with its mesh
    (``check_mode``: a mesh edited through another object sharing it names that object). Callers removing from
    several bodies check every one first, so a refusal changes nothing."""
    if obj.library is not None:
        raise Refused(NOT_EDITABLE, object=obj.name)
    if obj.data is not None:
        check_mode(obj)


def remove(obj, changed=None):
    """Take flesh off a body (``check_remove`` first): its Flesh modifiers, the thickness and pieces Flesh wrote
    (unless another set-up object shares the mesh; an attribute Flesh did not make is never removed) and its own
    collider collections once nothing uses them (a scene collection it was pointed at is left alone). Returns whether
    anything was removed. ``changed`` (a one-item list) is set the moment the first change is made, so a caller
    knows of it even when a later step raises."""
    check_remove(obj)
    if not is_set_up(obj):
        return False
    collections = {m.collection for m in obj.modifiers if m.type == 'FLESH' and m.collection is not None}
    for modifier in [m for m in obj.modifiers if m.type == 'FLESH']:
        obj.modifiers.remove(modifier)
        if changed is not None:
            changed[0] = True
    mesh = obj.data
    editable = mesh is not None and mesh.library is None and mesh.override_library is None
    if editable and mesh.get(logic.MEASURED_PROPERTY) and not any(
            is_set_up(o) for o in bpy.data.objects if o.data == mesh and o != obj):
        for name in (logic.THICKNESS_ATTRIBUTE, logic.PIECE_ATTRIBUTE):
            attribute = mesh.attributes.get(name)
            if attribute is not None:
                mesh.attributes.remove(attribute)
        del mesh[logic.MEASURED_PROPERTY]
    for collection in collections:
        _discard(collection)
    return True
