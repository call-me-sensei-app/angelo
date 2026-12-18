# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What an object shows besides its evaluated mesh, for Hand Grab (``hand_grab_displayed``): a prop's instanced
meshes (colliders) and what it shows that cannot collide; the skin's instances, curves and points (geometry of
unknown owner near the hand)."""

import numpy as np

from . import hand_grab_displayed as HDS, mesh_buffers

OTHER_KINDS = ("EMPTY", "LIGHT", "CAMERA", "SPEAKER", "LIGHT_PROBE")   # instanced, but nothing drawn to collide with
MAX_PLACEMENTS = 200_000   # instance placements composed at once (matrices), checked before composing them


def _positions(component):
    """A Curves or PointCloud component's point positions (its own space), or None when it has none."""
    attribute = getattr(component, "attributes", {}).get("position") if component is not None else None
    if attribute is None or not len(attribute.data):
        return None
    co = np.empty(len(attribute.data) * 3)
    attribute.data.foreach_get("vector", co)
    return co.reshape(-1, 3)


def prop_instances(obj, depsgraph, budget, triangle_budget):
    """(meshes, other, nested) of what a prop displays besides its evaluated mesh: ``meshes`` [(world vertices, triangles in
    the instanced mesh's own winding, the instance's world matrix)]
    of every instanced mesh (Geometry Nodes, particle, vertex, face or collection instancing), ``other`` the kinds
    shown that are not meshes (curves, point clouds, volumes, Grease Pencil, instanced objects of another type),
    which a grab cannot collide with, particles drawn as strands or points, and children instanced from a vertex or
    face instancer anywhere in its instances (found in the scene, not bound with the prop), ``nested`` the name of
    the first such instancer (for the person's message) or None. An instance whose own geometry the viewport hides
    (Blender's per-instance ``show_self``) is no surface. ``budget`` / ``triangle_budget``: instanced vertices and
    triangles allowed (what is left of the prop reader's), checked before anything is copied or tessellated."""
    geometry = obj.evaluated_get(depsgraph).evaluated_geometry()
    other = [kind for kind in ("curves", "pointcloud") if _positions(getattr(geometry, kind, None)) is not None]
    other += [kind for kind in ("volume", "grease_pencil") if getattr(geometry, kind, None) is not None]
    meshes, nested = [], None
    if getattr(obj, "instance_type", "NONE") != "NONE":   # children instanced on it: not bound with the prop
        other.append("instancing")
    if HDS.drawn_particles(obj):
        other.append("particles")   # strands or points drawn on the emitter: no surface to collide with
    from .object_dependencies import PLACEMENT, SHAPE, walk
    reached = walk(obj, 64, roles=(PLACEMENT, SHAPE))   # anything it instances or reads, through any depth
    if not reached.complete:
        other.append("dependencies past the walk's limit")
    for item in reached.objects:
        if getattr(item, "instance_type", "NONE") in ("VERTS", "FACES"):
            other.append("child instancing on %s" % item.name[:64])   # its children come from the scene, unbound
            nested = nested or item.name
    if geometry.instances_pointcloud() is None and not len(getattr(obj, "particle_systems", ())):
        return meshes, other, nested
    key = obj.original.as_pointer() if obj.original is not None else obj.as_pointer()
    counted = triangles = 0
    for instance in depsgraph.object_instances:
        if not instance.is_instance or instance.parent is None or instance.parent.original.as_pointer() != key:
            continue
        source = instance.object.original
        holder = getattr(source, "parent", None)
        while holder is not None:   # the whole parenting chain, as Blender follows it
            if getattr(holder, "instance_type", "NONE") in ("VERTS", "FACES"):
                other.append("child instancing on %s" % holder.name[:64])
                nested = nested or holder.name
                break
            holder = getattr(holder, "parent", None)
        if holder is not None:
            continue
        if HDS.drawn_particles(source):
            other.append("particles on %s" % source.name[:64])
        if instance.object.type != "MESH":
            if instance.object.type not in OTHER_KINDS:
                other.append("instanced %s" % instance.object.type.lower())
            continue
        if not instance.show_self:   # Blender's own per-instance answer: an emitter shown for its particles only
            continue
        data, matrix = instance.object.data, np.array(instance.matrix_world, dtype=np.float64)
        if not len(data.vertices):
            continue
        counted += len(data.vertices)
        triangles += len(data.loops) - 2 * len(data.polygons)   # what tessellation will make, known before it
        if counted > budget:   # before copying or tessellating anything more
            raise HDS.Unverifiable("the prop shows more than %d instanced vertices" % budget)
        if triangles > triangle_budget:
            raise HDS.Unverifiable("the prop shows more than %d instanced triangles" % triangle_budget)
        co = np.empty(len(data.vertices) * 3)
        mesh_buffers.read_positions(data, co)
        data.calc_loop_triangles()
        tris = np.empty(len(data.loop_triangles) * 3, dtype=np.int64)
        data.loop_triangles.foreach_get("vertices", tris)
        # Wound by the caller with the whole instance-to-armature transform (a mirror in either part flips it).
        meshes.append((co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3], tris.reshape(-1, 3), matrix))
    return meshes, other, nested


def shown_besides(obj, depsgraph, inv_armature, budget=None):
    """(k, 3) armature-space points of what the skin ``obj`` shows besides its evaluated mesh, read from its
    evaluated geometry itself: its curves and point clouds, and its Geometry Nodes instances, each referenced
    geometry read once and placed by every instance's transform (nested instances too). Nothing is read when the
    skin shows only its mesh. Object instancing (an instanced collection) is refused, like the skin's own
    instancing (``blocker``); so is what has no points to check (a volume, Grease Pencil). ``budget``: points
    allowed, checked before anything is copied."""
    budget = HDS.MAX_DISPLAYED_VERTICES if budget is None else budget
    evaluated = obj.evaluated_get(depsgraph)
    geometry = evaluated.evaluated_geometry()
    if not _has_extra(geometry):
        return np.zeros((0, 3))
    matrix = inv_armature @ np.array(evaluated.matrix_world, dtype=np.float64)
    chunks, counted = [], [0]
    _visit(geometry, [matrix], depsgraph, chunks, counted, budget, obj.name, top=True, depth=0)
    return np.concatenate(chunks) if chunks else np.zeros((0, 3))


def _has_extra(geometry):
    """Whether a skin's evaluated geometry shows anything besides its mesh (cheap: components present)."""
    return any(getattr(geometry, kind, None) is not None for kind in ("curves", "pointcloud", "volume",
                                                                       "grease_pencil")) or \
        geometry.instances_pointcloud() is not None


def _visit(geometry, matrices, depsgraph, chunks, counted, budget, name, top, depth):
    """Add the points of ``geometry`` placed by each of ``matrices`` (to armature space): its mesh (not the skin's own,
    ``top``), curves and point clouds; its instances recursively."""
    if depth > 16:
        raise HDS.Unverifiable("%r nests instances deeper than Hand Grab follows" % name[:64])
    hidden_own = only_own = None
    if isinstance(geometry, tuple):   # an instanced object's (geometry, the component it hides: Show Instancer off,
        geometry, hidden_own, only_own = geometry   # the only component drawn when it is disabled in viewports)
    if only_own is not None:   # Blender generates no instances for it: only its own type's data is drawn
        geometry = _OnlyOwn(geometry, only_own)
    for kind in ("volume", "grease_pencil"):
        if kind != hidden_own and getattr(geometry, kind, None) is not None:
            raise HDS.Unverifiable("%r shows a %s, which has no points Hand Grab can check" % (
                name[:64], kind.replace("_", " ")))
    local = []
    mesh = getattr(geometry, "mesh", None) if not top and hidden_own != "mesh" else None
    if mesh is not None and len(mesh.vertices):
        _count(counted, len(mesh.vertices) * len(matrices), budget, name)
        co = np.empty(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, co)
        local.append(co.reshape(-1, 3))
    for kind in ("curves", "pointcloud"):
        component = getattr(geometry, kind, None) if hidden_own != kind else None
        attribute = getattr(component, "attributes", {}).get("position") if component is not None else None
        if attribute is not None and len(attribute.data):
            _count(counted, len(attribute.data) * len(matrices), budget, name)
            local.append(_positions(component))
    if local:
        points = np.concatenate(local)
        for m in matrices:
            chunks.append(_moved(points, m))
    cloud = geometry.instances_pointcloud()
    if cloud is None:
        return
    references = geometry.instance_references()
    n = len(cloud.attributes["position"].data) if "position" in cloud.attributes else 0
    if not n:
        return
    raw = np.empty(n * 16)
    cloud.attributes["instance_transform"].data.foreach_get("value", raw)
    transforms = raw.reshape(n, 4, 4).transpose(0, 2, 1)   # Blender stores each matrix column by column
    index = np.empty(n, dtype=np.int32)
    cloud.attributes[".reference_index"].data.foreach_get("value", index)
    for ref_index in np.unique(index):
        reference = references[int(ref_index)] if 0 <= ref_index < len(references) else None
        if reference is None:
            continue
        if hasattr(reference, "all_objects"):   # an instanced collection: object instancing, out of 2.3.0
            raise HDS.Unverifiable("%r instances the collection %r, which Hand Grab does not check" % (
                name[:64], reference.name[:64]), "instancing", reference.name)
        if hasattr(reference, "evaluated_get"):   # an object: what it shows, in its own space
            if getattr(reference, "instance_type", "NONE") == "COLLECTION":
                raise HDS.Unverifiable("%r instances %r, which instances a collection Hand Grab does not check" % (
                    name[:64], reference.name[:64]), "instancing", reference.name)
            evaluated = reference.evaluated_get(depsgraph)
            try:   # what it generates too (an Empty with a node group draws its output)
                shown = evaluated.evaluated_geometry()
            except TypeError:   # no geometry at all: a light, a camera, a plain Empty
                continue
            hidden = None if HDS.shows_self(evaluated, depsgraph) else HDS.OWN_COMPONENT.get(reference.type)
            # Disabled in viewports: Blender makes no instances of it (its generated geometry, for an Empty all of it).
            only = (HDS.OWN_COMPONENT.get(reference.type) or "") if getattr(reference, "hide_viewport", False) else None
            reference = (shown, hidden, only)
        mine = transforms[index == ref_index]
        if len(matrices) * len(mine) > MAX_PLACEMENTS:   # before composing them
            raise HDS.Unverifiable("%r shows more than %d instance placements besides its mesh" % (
                name[:64], MAX_PLACEMENTS))
        placed = [m @ t for m in matrices for t in mine]
        _visit(reference, placed, depsgraph, chunks, counted, budget, name, top=False, depth=depth + 1)


class _OnlyOwn:
    """A geometry set seen through ``kind`` alone (an object disabled in viewports: no instances, no other component)."""

    def __init__(self, geometry, kind):
        self._geometry, self._kind = geometry, kind

    def __getattr__(self, name):
        if name in ("mesh", "curves", "pointcloud", "volume", "grease_pencil"):
            return getattr(self._geometry, name, None) if name == self._kind else None
        return getattr(self._geometry, name)

    def instances_pointcloud(self):
        return None


def _count(counted, more, budget, name):
    counted[0] += more
    if counted[0] > budget:   # before copying anything more
        raise HDS.Unverifiable("%r shows more than %d points besides its mesh" % (name[:64], budget))


def _moved(co, matrix):
    return co @ matrix[:3, :3].T + matrix[:3, 3]
