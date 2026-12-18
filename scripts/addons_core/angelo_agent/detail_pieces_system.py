# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fasteners, grilles and cloth in the scene: added and read back (doc/angelo/detail_kit.rst, "Fasteners, grilles
and cloth").

``add_pieces`` adds one Geometry Nodes modifier running a new fasteners, grilles or cloth group to a mesh object,
on the panels' terms (``detail_system.add_panels``): the faces are chosen on what that modifier will receive (the
evaluated mesh, every modifier above it, in world space), sizes resolve from the chosen faces' own size, the work
is estimated and refused over the kind's limit before anything changes, SELECTED writes one face attribute of the
modifier's own, and the modifier's frame is the object's world axes now, kept as a panels frame is
(``detail_frame``). What the node made is read before the modifier is kept, so a node that capped or made nothing
leaves nothing behind. ``piece_facts`` reads what a pieces modifier made (its faces carry
``detail_pieces_spec.MADE_ATTRIBUTE``, each head's or cell's ``CELL_ATTRIBUTE``) for the receipt and the agent's
checks.
"""

import hashlib
import math
import uuid

import numpy as np

import bpy

from . import (attribute_types, detail_frame, detail_nodes, detail_pieces_nodes as nodes, detail_pieces_spec as spec,
               detail_pieces_tiles as tiles, detail_spec, detail_system, detail_templates)
from . import mesh_buffers

MODIFIERS = {"FASTENERS": "Angelo Fasteners", "GRILLE": "Angelo Grilles", "CLOTH": "Angelo Cloth"}
BUILDERS = {"FASTENERS": ("fasteners", nodes.build_fasteners, nodes.FASTENERS_GROUP),
            "GRILLE": ("grilles", nodes.build_grilles, nodes.GRILLES_GROUP),
            "CLOTH": ("cloth", nodes.build_cloth, nodes.CLOTH_GROUP)}
UNIT = {"FASTENERS": "heads", "GRILLE": "cells", "CLOTH": "cells"}   # What a kind's count and limit count.
# The automatic sizes the card's Size (Small, Medium, Large) scales, per kind.
SCALED = {"FASTENERS": ("size", "spacing", "margin"), "GRILLE": ("cell_size", "depth", "margin"),
          "CLOTH": ("cell_size", "puff")}


def polygons(obj, depsgraph, chosen):
    """The chosen faces of what reaches a new last modifier, grouped by corner count for
    ``detail_pieces_spec.estimate_groups``: {k: (corners (n, k, 3), unit normals (n, 3))}, world space (normals by
    Newell's formula, for any face). Arrays all the way: a mesh of any size is read in one pass per corner count."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        count = len(mesh.polygons)
        starts, totals = np.zeros(count, dtype=np.int32), np.zeros(count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.polygons.foreach_get("loop_total", totals)
        loops = np.zeros(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loops)
        co = np.zeros(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, co)
    finally:
        evaluated.to_mesh_clear()
    matrix = np.array(obj.matrix_world)
    co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    groups = {}
    for k in np.unique(totals[chosen]):
        faces = np.flatnonzero(chosen & (totals == k))
        corners = co[loops[starts[faces][:, None] + np.arange(k)[None, :]]]
        nxt = np.roll(corners, -1, axis=1)
        normal = np.stack([np.sum((corners[..., 1] - nxt[..., 1]) * (corners[..., 2] + nxt[..., 2]), axis=1),
                           np.sum((corners[..., 2] - nxt[..., 2]) * (corners[..., 0] + nxt[..., 0]), axis=1),
                           np.sum((corners[..., 0] - nxt[..., 0]) * (corners[..., 1] + nxt[..., 1]), axis=1)], axis=1)
        groups[int(k)] = (corners, normal / np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-30))
    return groups


def _values(kind, resolved):
    if kind == "FASTENERS":
        return {"Fastener": nodes.HEAD_ITEMS[spec.HEADS.index(resolved["head"])],
                "Layout": nodes.LAYOUT_ITEMS[spec.LAYOUTS.index(resolved["layout"])], "Size": resolved["size"],
                "Spacing": resolved["spacing"], "Margin": resolved["margin"], "Seed": resolved["seed"]}
    if kind == "GRILLE":
        return {"Pattern": nodes.GRILLE_ITEMS[spec.GRILLE_PATTERNS.index(resolved["grille_pattern"])],
                "Cell Size": resolved["cell_size"], "Opening": resolved["opening"], "Margin": resolved["margin"],
                "Depth": resolved["depth"], "Through": resolved["through"]}
    return {"Pattern": nodes.CLOTH_ITEMS[spec.CLOTH_PATTERNS.index(resolved["cloth_pattern"])],
            "Cell Size": resolved["cell_size"], "Puff": resolved["puff"], "Variation": resolved["variation"],
            "Stitches": resolved["stitches"], "Seed": resolved["seed"]}


def live_values(obj, modifier, kind):
    """The pieces modifier's own inputs now, as resolved parameters (``_values`` read back): what New Seed's receipt
    states and checks against after a person changed them on the modifier."""
    def get(name):
        return detail_system.get_input(obj, modifier, name)

    def item(name, items, values):
        return values[items.index(get(name))] if get(name) in items else None
    if kind == "FASTENERS":
        out = {"head": item("Fastener", nodes.HEAD_ITEMS, spec.HEADS),
               "layout": item("Layout", nodes.LAYOUT_ITEMS, spec.LAYOUTS)}
        names = (("size", "Size"), ("spacing", "Spacing"), ("margin", "Margin"), ("seed", "Seed"))
    elif kind == "GRILLE":
        out = {"grille_pattern": item("Pattern", nodes.GRILLE_ITEMS, spec.GRILLE_PATTERNS), "seed": 0}
        names = (("cell_size", "Cell Size"), ("opening", "Opening"), ("margin", "Margin"), ("depth", "Depth"),
                 ("through", "Through"))
    else:
        out = {"cloth_pattern": item("Pattern", nodes.CLOTH_ITEMS, spec.CLOTH_PATTERNS)}
        names = (("cell_size", "Cell Size"), ("puff", "Puff"), ("variation", "Variation"), ("stitches", "Stitches"),
                 ("seed", "Seed"))
    out.update({key: get(name) for key, name in names})
    out["kind"] = kind
    return out


def _topology(mesh, kind):
    """The counts of ``mesh``'s vertices, edges and faces and a digest of its connectivity (each edge's two vertices,
    each face's corners in order): any change to which vertices make which edges and faces changes it, a moved
    vertex or a changed attribute does not. For a grille or cloth past spec.MAX_GRID_ELEMENTS (which Add refuses)
    the counts alone, so a refused input is never read twice over; fasteners, which take any size, always get one."""
    counts = [len(mesh.vertices), len(mesh.edges), len(mesh.polygons)]
    if kind != "FASTENERS" and max(counts) > spec.MAX_GRID_ELEMENTS:
        return counts + [None]
    digest = hashlib.sha256()
    for collection, prop, width in ((mesh.edges, "vertices", 2), (mesh.loops, "vertex_index", 1),
                                    (mesh.polygons, "loop_total", 1)):
        values = np.zeros(len(collection) * width, dtype=np.int32)
        collection.foreach_get(prop, values)
        digest.update(memoryview(values))
    return counts + [digest.hexdigest()[:24]]


def face_choice(obj, modifier):
    """The modifier's face choice as Add set it (Faces, Attribute, Direction, Angle), at full precision: the receipt
    states it with the face counts it gave (moved under ``at_add`` once New Seed reads the result again)."""
    def get(name):
        value = detail_system.get_input(obj, modifier, name)
        return [float(v) for v in value] if hasattr(value, "__len__") and not isinstance(value, str) else value
    return {name: get(name) for name in ("Faces", "Attribute", "Direction", "Angle")}


def input_state(obj, modifier, kind):
    """What reaches ``modifier`` now (it and every modifier after it switched off for the read): its world-space
    bounds as Add's preflight states them, its topology (counts and connectivity digest, ``_topology``, as Add
    records it) and
    whether it holds instances (which Add refuses and the group passes through)."""
    mods = list(obj.modifiers)
    off = [mod for mod in mods[mods.index(obj.modifiers[modifier]):] if mod.show_viewport]
    for mod in off:
        mod.show_viewport = False
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(depsgraph)
        instanced = detail_system.has_instances(obj, depsgraph)
        mesh = evaluated.to_mesh()
        try:
            co = detail_system._world_points(mesh, evaluated.matrix_world)
            topology = _topology(mesh, kind)
        finally:
            evaluated.to_mesh_clear()
    finally:
        for mod in off:
            mod.show_viewport = True
    bounds = [co.min(axis=0).tolist(), co.max(axis=0).tolist()] if len(co) else [[0.0] * 3, [0.0] * 3]
    return {"bounds": bounds, "topology": topology, "instances": instanced}


def add_pieces(obj, params, depsgraph, keep=None):
    """Fasteners, a grille or cloth on ``obj`` (a mesh object) for checked ``params``; the resolved parameters, the
    modifier's name and the facts of what it made, and what ``keep(resolved, modifier, facts)`` returned (the
    receipt, persisted). Nothing is kept when the call is refused: every check that can come first does, and from
    the first change on the call is one transaction (_Made): the Selected mask (registered before its values are
    written, never entered in the shared owner record), the group (tagged as a kept frame before it is assigned, as
    the panels' is), the modifier, the frame's record on the object (restored to its state before the call) and
    ``keep`` are all taken back when the node capped or made nothing, or anything fails. Masks of removed modifiers
    are never pruned: a node graph can build a mask's name (Join Strings, a driver), so no scan can rule its use out,
    and a leftover mask changes nothing."""
    detail_system.check_local(obj, depsgraph)
    world = detail_system.world_axes(obj, depsgraph)
    if not detail_system.editable(obj) or (params["faces"] == "SELECTED" and (
            not detail_system.editable(obj.data) or obj.data.override_library is not None)):
        raise detail_system.refuse("%s is linked from another file; make it local first" % obj.name, "not_editable")
    if detail_system.has_instances(obj, depsgraph):
        raise detail_system.refuse("the modifiers above %s make instances; realize them first (Realize Instances, "
                                   "or apply them)" % obj.name, "has_instances")
    found = detail_system.input_faces(obj, depsgraph, params["attribute"] if params["faces"] == "ATTRIBUTE" else "")
    chosen = detail_system.chosen_faces(obj, params, found)
    if not chosen.any():
        raise detail_spec.DetailError("no faces of %s are chosen (%s); choose other faces or loosen the angle"
                                      % (obj.name, params["faces"].lower()), code="VALIDATION",
                                      details={"reason": "no_faces", "faces": params["faces"]})
    kind = params["kind"]
    resolved = spec.resolve_pieces(params, float(np.median(found["area"][chosen])))
    groups = polygons(obj, depsgraph, chosen)
    count = spec.estimate_groups(groups, resolved)
    resolved["depth_floor"] = spec.depth_floor(groups, resolved)
    if count > spec.limit(kind):
        raise detail_system.refuse(
            "about %d %s on what reaches the modifier (%d faces, modifiers above it included); %s or choose fewer "
            "faces (at most %d)" % (count, UNIT[kind], len(found["area"]), _lever(kind), spec.limit(kind)),
            "too_many_pieces", code="LIMIT_EXCEEDED")
    if count == 0:
        raise _nothing(obj, kind)
    names = attribute_names(obj, depsgraph, kind)
    if kind != "FASTENERS" and names["ELEMENTS"] > spec.MAX_GRID_ELEMENTS:
        raise detail_system.refuse("what reaches the modifier on %s has %d elements; a grille or cloth takes at most "
                                   "%d vertices, edges or faces (fasteners have no such limit)" % (
                                       obj.name, names["ELEMENTS"], spec.MAX_GRID_ELEMENTS), "too_many_elements",
                                   code="LIMIT_EXCEEDED")
    if kind != "FASTENERS" and names["UNKEPT"]:
        raise detail_system.refuse("%s has point or edge attributes a grille or cloth cannot keep exactly (%s); remove "
                                   "them or add the detail on a copy" % (obj.name, ", ".join(names["UNKEPT"])),
                                   "unkept_attributes")
    if names["STRING"]:
        raise detail_system.refuse("%s has text attributes (%s), which Geometry Nodes cannot carry through the detail; "
                                   "remove them or add the detail on a copy" % (obj.name, ", ".join(names["STRING"])),
                                   "text_attributes")
    attribute, made = resolved["attribute"], _Made(obj)   # Before settling: a refusal puts back what it changed.
    try:
        detail_frame.settle(obj)   # A change to its other panels not yet followed is followed before this record.
        if params["faces"] == "SELECTED":
            base = np.zeros(len(obj.data.polygons), dtype=bool)
            obj.data.polygons.foreach_get("select", base)
            attribute = _provisional_mask(obj.data, base, made)
        key, build, name = BUILDERS[kind]
        made.group = detail_templates.new_group(key, build, name)
        if kind != "FASTENERS":
            restore_attributes(made.group, names)
        made.group[detail_frame.TAG] = True   # A pieces modifier's frame is kept as a panels frame is.
        made.mod = obj.modifiers.new(MODIFIERS[kind], "NODES")
        made.mod.node_group = made.group
        frame = {axis: tuple(float(v) for v in world[:, column]) for column, axis in enumerate(detail_nodes.FRAME)}
        detail_system.set_inputs(obj, made.mod.name, dict(frame, **_values(kind, resolved), **{
            "Faces": detail_nodes.FACE_CHOICE[params["faces"]], "Direction": tuple(resolved["direction"]),
            "Angle": math.radians(resolved["angle"]), "Attribute": attribute}))
        facts = piece_facts(obj, bpy.context.evaluated_depsgraph_get())   # Evaluated with the new modifier.
        if facts["capped"]:
            raise detail_system.refuse("the node's own limit stopped it (%d %s at most); %s" % (
                spec.limit(kind), UNIT[kind], _lever(kind)), "too_many_pieces", code="LIMIT_EXCEEDED")
        if facts["pieces"] == 0:
            raise _nothing(obj, kind)
        bounds = np.asarray([found["bounds"], facts["bounds"] or found["bounds"]], dtype=np.float64)
        if not np.isfinite(bounds).all():
            raise detail_system.refuse("what reaches the modifier on %s has a vertex with no finite position; fix or "
                                       "remove it first" % obj.name, "not_finite")
        detail_frame.record(obj)
        resolved.update(chosen=int(chosen.sum()), unchosen=int((~chosen).sum()), estimate=count,
                        attribute=attribute, source_bounds=found["bounds"], input_faces=len(found["area"]),
                        input_topology=names["TOPOLOGY"])
        kept = keep(resolved, made.mod.name, facts) if keep is not None else None
        # The mask is never put in the shared owner record: Panels' Add removes a recorded mask whose owner is gone,
        # and a node graph can still read a Pieces mask by a name it builds, so an unrecorded mask is never removed.
    except BaseException:
        made.take_back()
        raise
    return resolved, made.mod.name, facts, kept


def _socket_type(data_type):
    """The type Named Attribute and Sample Index read an attribute of ``data_type`` as (derived from the one table,
    ``attribute_types.FIELDS``), or None for a type a single socket cannot carry exactly (FLOAT4, the 2D integers),
    which the weld then blends like any later attribute."""
    prop, width, kind = attribute_types.FIELDS.get(data_type, (None, 0, None))
    if kind in ("int", "int8") and width == 1:
        return "INT"
    if kind == "bool":
        return "BOOLEAN"
    if kind != "float":
        return None
    if prop == "color":
        return "FLOAT_COLOR"
    if width == 4 and prop == "value":
        return "QUATERNION"
    return {1: "FLOAT", 2: "FLOAT_VECTOR", 3: "FLOAT_VECTOR", 16: "FLOAT4X4"}.get(width)


def attribute_names(obj, depsgraph, kind="CLOTH"):
    """The point and edge attributes of what reaches a new last modifier on ``obj`` that a grid's weld must give
    back to the mesh's own vertices and edges: {domain: [(name, type)]}, the vertex groups among the points, and
    under "STRING" the text attributes of any domain and name (which Geometry Nodes' joins drop: Add refuses them),
    under "UNKEPT" a point or edge attribute of a type no single socket carries exactly (refused for a grid), under
    "ELEMENTS" the most vertices, edges or faces (spec.MAX_GRID_ELEMENTS). Hidden
    names (a leading dot: selection, topology) and position are not attributes a person reads."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        topology = _topology(mesh, kind)
        names = {"POINT": [], "EDGE": [], "STRING": [], "UNKEPT": [], "TOPOLOGY": topology,
                 "ELEMENTS": max(topology[:3])}   # Counted before anything larger is read.
        for found in mesh.attributes:
            if found.data_type == "STRING":   # Hidden (dot) names too: a join drops every text layer.
                names["STRING"].append(found.name)
            elif (found.domain in ("POINT", "EDGE") and not found.is_internal and not found.is_required
                  and found.name not in spec.PRIVATE):   # Blender's own readable rule; PRIVATE reset at the input.
                if _socket_type(found.data_type):
                    names[found.domain].append((found.name, found.data_type))
                else:
                    names["UNKEPT"].append(found.name)
    finally:
        evaluated.to_mesh_clear()
    taken = {name for name, _kind in names["POINT"]}
    names["POINT"] += [(group.name, "FLOAT") for group in obj.vertex_groups if group.name not in taken]
    return names


def restore_attributes(group, names):
    """Splices into a grille or cloth ``group`` (at ``detail_pieces_grid.RESTORE``) one exact restore per attribute
    in ``names``: each of the mesh's own vertices and edges the weld joined takes its value back from the mesh coming
    in (by its SOURCE_VERTEX or SOURCE_EDGE), so welding never blends a person's data (vertex groups, colours,
    creases, bevel weights, sharp edges, seams). A name the group stores itself (its receipt's scope and numbers, the
    roles) is never restored: a person's attribute under it (of any domain, reset at the input) would replace the
    group's own."""
    from . import detail_pieces_grid as grid
    nodes, links = group.nodes, group.links
    own = {node.inputs["Name"].default_value for node in nodes
           if node.bl_idname == "GeometryNodeStoreNamedAttribute" and not node.inputs["Name"].is_linked}
    names = {domain: [(name, kind) for name, kind in names.get(domain, ()) if name not in own]
             for domain in ("POINT", "EDGE")}
    reroute = next(node for node in nodes if node.bl_idname == "NodeReroute" and node.label == grid.RESTORE)
    feed = reroute.inputs[0].links[0].from_socket
    source = next(node for node in nodes if node.bl_idname == "NodeGroupInput").outputs["Geometry"]
    for domain, key in (("POINT", grid.SOURCE_VERTEX), ("EDGE", grid.SOURCE_EDGE)):
        if not names.get(domain):
            continue
        number = nodes.new("GeometryNodeInputNamedAttribute")
        number.data_type = "INT"
        number.inputs["Name"].default_value = key
        index = nodes.new("ShaderNodeMath")
        index.operation = "SUBTRACT"
        links.new(number.outputs["Attribute"], index.inputs[0])
        index.inputs[1].default_value = 1.0
        mine = nodes.new("FunctionNodeCompare")
        mine.data_type, mine.operation = "INT", "GREATER_THAN"
        links.new(number.outputs["Attribute"], mine.inputs["A"])
        mine.inputs["B"].default_value = 0
        for name, kind in names[domain]:
            read = nodes.new("GeometryNodeInputNamedAttribute")
            read.data_type = _socket_type(kind)
            read.inputs["Name"].default_value = name
            sample = nodes.new("GeometryNodeSampleIndex")
            sample.data_type, sample.domain = _socket_type(kind), domain
            links.new(source, sample.inputs["Geometry"])
            links.new(read.outputs["Attribute"], sample.inputs["Value"])
            links.new(index.outputs[0], sample.inputs["Index"])
            write = nodes.new("GeometryNodeStoreNamedAttribute")
            write.data_type, write.domain = kind, domain
            write.inputs["Name"].default_value = name
            links.new(feed, write.inputs["Geometry"])
            links.new(mine.outputs[0], write.inputs["Selection"])
            links.new(sample.outputs[0], write.inputs["Value"])
            feed = write.outputs["Geometry"]
    links.new(feed, reroute.inputs[0])


def _lever(kind):
    return "widen spacing or raise size" if kind == "FASTENERS" else "raise cell_size"


def _provisional_mask(mesh, select, made):
    """The Selected faces as a new boolean face attribute named as ``detail_system.write_selection`` names them,
    neither owned nor pruning anything, registered with ``made`` before its values are written: a refused Add
    leaves the mesh exactly as it was."""
    name = detail_spec.FACE_ATTRIBUTE + "_" + uuid.uuid4().hex[:12]
    made.written = mesh.attributes.new(name, "BOOLEAN", "FACE").name
    mesh.attributes[made.written].data.foreach_set("value", np.asarray(select, dtype=bool))
    mesh.update()
    return made.written


class _Made:
    """What an Add has put in place so far, and taking it back: each step guarded, so a failure in one never leaves
    the rest; the mesh's owners record, every kept frame's axes and the object's frame record (SEEN, BASIS) put back
    exactly as they were before the Add settled anything."""

    def __init__(self, obj):
        self.obj, self.mod, self.group, self.written = obj, None, None, None
        mesh = obj.data
        self.owners = (detail_system.OWNERS in mesh, mesh.get(detail_system.OWNERS))
        # The object's frame record as it was, and every kept frame's axes (settling, the group's tag and the
        # modifier's removal can each write them).
        self.frame = {key: (key in obj, _copied(obj.get(key))) for key in (detail_frame.SEEN, detail_frame.BASIS)}
        self.axes = {}
        for mod in obj.modifiers:
            if mod.type == "NODES" and mod.node_group is not None and mod.node_group.get(detail_frame.TAG):
                try:
                    self.axes[mod.name] = {axis: tuple(detail_system.get_input(obj, mod.name, axis))
                                           for axis in detail_nodes.FRAME}
                except (AttributeError, KeyError, TypeError):   # A group without a frame's inputs: nothing to keep.
                    pass

    def take_back(self):
        mesh = self.obj.data
        had, value = self.owners
        steps = (lambda: self.mod is not None and self.obj.modifiers.remove(self.mod),
                 lambda: self.group is not None and bpy.data.node_groups.remove(self.group),
                 lambda: self.written and self.written in mesh.attributes and mesh.attributes.remove(
                     mesh.attributes[self.written]),
                 lambda: mesh.__setitem__(detail_system.OWNERS, value) if had else (
                     detail_system.OWNERS in mesh and mesh.pop(detail_system.OWNERS))) + tuple(
            (lambda name=name, axes=axes: name in self.obj.modifiers and detail_system.set_inputs(
                self.obj, name, axes)) for name, axes in self.axes.items()) + tuple(
            (lambda key=key, was=was: self.obj.__setitem__(key, was[1]) if was[0] else (
                key in self.obj and self.obj.pop(key))) for key, was in self.frame.items())
        for step in steps:
            try:
                step()
            except Exception:   # noqa: BLE001  Every later step still runs; the first error is what is raised.
                pass


def _copied(value):
    """An ID property's value detached from the ID (an array as a list), to write back later."""
    return value.to_list() if hasattr(value, "to_list") else value


def _nothing(obj, kind):
    what = {"FASTENERS": "a head", "GRILLE": "a grille cell", "CLOTH": "a cloth cell"}[kind]
    where = "four corners and a convex outline " if kind != "FASTENERS" else ""
    return detail_system.refuse("no chosen face of %s %shas room for %s at these sizes; lower margin or size, or "
                                "choose other faces" % (obj.name, where and "with " + where, what), "no_room")


def piece_facts(obj, depsgraph, modifier=None):
    """What a pieces modifier made (its faces carry MADE_ATTRIBUTE; by default the last modifier, else the one named
    ``modifier``, read with the modifiers after it switched off for the read): faces per role, pieces (heads or cells:
    the distinct CELL_ATTRIBUTE numbers on those faces), stitches; the faces it kept; whether its limit stopped it;
    the world-space bounds of its result, and of what it made alone."""
    later = []
    if modifier is not None and modifier in obj.modifiers:
        index = list(obj.modifiers).index(obj.modifiers[modifier])
        later = [mod for mod in list(obj.modifiers)[index + 1:] if mod.show_viewport]
    for mod in later:
        mod.show_viewport = False
    try:
        if later:
            depsgraph = bpy.context.evaluated_depsgraph_get()
        return _facts(obj, depsgraph)
    finally:
        for mod in later:
            mod.show_viewport = True


def _face_values(mesh, name):
    """A scalar face attribute's values as integers; None when the mesh has none of that name, domain and kind (an
    attribute a person made under the same name, of another kind, is not ours)."""
    found = mesh.attributes.get(name)
    if found is None or found.domain != "FACE" or found.data_type not in {"INT", "BOOLEAN", "INT8"}:
        return None
    return detail_system._attribute(mesh, name, "FACE")


def _facts(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        faces = len(mesh.polygons)
        role, cell, made, capped = (_face_values(mesh, name) for name in (
            detail_spec.ROLE_ATTRIBUTE, spec.CELL_ATTRIBUTE, spec.MADE_ATTRIBUTE, detail_spec.CAPPED_ATTRIBUTE))
        co = detail_system._world_points(mesh, obj.matrix_world)
        made = made.astype(bool) if made is not None else np.zeros(faces, dtype=bool)
        if role is None:
            role = np.zeros(faces, dtype=np.int64)
        counts = {name: int(((role == value) & made).sum()) for name, value in detail_spec.ROLES.items()}
        starts = np.zeros(faces, dtype=np.int32)
        totals = np.zeros(faces, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        mesh.polygons.foreach_get("loop_total", totals)
        loops = np.zeros(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loops)
        owner = np.repeat(np.arange(len(totals)), totals)
        mine = np.unique(loops[made[owner]]) if len(loops) else np.zeros(0, dtype=np.int64)
        numbers = cell[made] if cell is not None else np.zeros(0, dtype=np.int64)
        return {"faces": faces, "made_faces": int(made.sum()), "kept_faces": int((~made).sum()),
                "roles": counts, "pieces": int(len(np.unique(numbers[numbers > 0]))),
                "stitches": counts["stitch"] // tiles.STITCH_FACES,
                "capped": bool(capped is not None and capped.any()),
                "bounds": [co.min(axis=0).tolist(), co.max(axis=0).tolist()] if len(co) else None,
                "made_bounds": [co[mine].min(axis=0).tolist(), co[mine].max(axis=0).tolist()] if len(mine)
                else None}
    finally:
        evaluated.to_mesh_clear()
