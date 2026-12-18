# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Panel detail and cables in the scene: made, adjusted and read back (doc/angelo/detail_kit.rst).

``add_panels`` adds one Geometry Nodes modifier running a new ``detail_nodes`` group to a mesh object (the mesh's
geometry is never edited; the SELECTED choice writes one boolean face attribute of its own, so a later call never
changes this one). Its choice of faces and its work estimate read what that modifier will receive: the object's
evaluated mesh (every modifier above it), in world space, as the node reads it. ``add_cables`` adds one new object
at the world origin, in the active collection, whose modifier runs a new cables or pipes group over its anchors
(objects in this view layer, or empties it makes as its children at given points). ``panel_facts`` and
``cable_facts`` read what the evaluated result holds, for the receipt and the agent's checks: counts per role, how
far detail rises (world space), each run's centreline, sag and ends. Linked or otherwise uneditable data is refused
before anything changes.
"""

import hashlib
import json
import math
import uuid

import numpy as np

import bpy

from . import detail_cable_nodes, detail_frame, detail_frame_record, detail_nodes, detail_spec, detail_templates, mesh_buffers

PANELS_MODIFIER = "Angelo Panels"
CABLES_MODIFIER = "Angelo Cables"


def _identifier(group, name):
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            return item.identifier
    raise KeyError(name)


def set_inputs(obj, modifier_name, values):
    """Set a detail modifier's inputs by name (Blender 5.3 keeps them at ``properties.inputs.<identifier>``)."""
    mod = obj.modifiers[modifier_name]
    for name, value in values.items():
        getattr(mod.properties.inputs, _identifier(mod.node_group, name)).value = value
    obj.update_tag()


def get_input(obj, modifier_name, name):
    mod = obj.modifiers[modifier_name]
    return getattr(mod.properties.inputs, _identifier(mod.node_group, name)).value


def mesh_digest(mesh):
    """The mesh's geometry and topology (positions, face corners), unchanged by an attribute or a modifier."""
    co = np.zeros(len(mesh.vertices) * 3)
    mesh_buffers.read_positions(mesh, co)
    corners = np.zeros(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    return hashlib.sha256(np.round(co, 6).tobytes() + corners.tobytes()).hexdigest()


def refuse(message, reason, code="VALIDATION"):
    return detail_spec.DetailError(message, code=code, details={"reason": reason})


def editable(data):
    """Local data this file saves: not linked from a library, not a library override's linked part."""
    return data is not None and data.library is None and getattr(data, "is_editable", True)


def _world_points(mesh, matrix):
    co = np.zeros(len(mesh.vertices) * 3)
    mesh_buffers.read_positions(mesh, co)
    m = np.array(matrix)
    return co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]


def input_faces(obj, depsgraph, attribute=""):
    """What a new last modifier on ``obj`` receives, in world space: each face's area, unit normal (by the inverse
    transpose, as the node turns normals), corners, Edit Mode selection, ``attribute``'s values (None when absent,
    the domain otherwise), its loop triangles (areas, owners, corners), ``points`` (4, F, 3: each face's first four
    corners, all four meaningful for quads only; a triangle's fourth is another face's), ``shape``
    (``detail_spec.quad_shape``) and the bounds."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        count = len(mesh.polygons)
        normal, select = np.zeros(count * 3), np.zeros(count, dtype=bool)
        corners = np.zeros(count, dtype=np.int32)   # foreach_get fills int properties as 32-bit.
        mesh.polygons.foreach_get("normal", normal)
        mesh.polygons.foreach_get("select", select)
        mesh.polygons.foreach_get("loop_total", corners)
        starts = np.zeros(count, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        loops = np.zeros(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loops)
        world = np.array(evaluated.matrix_world)   # The graph's pose: the frame and normals Add uses.
        if not detail_frame_record.admissible(world[:3, :3]):   # No inverse for its normals: refused, never NaN.
            raise refuse("%s has a zero, extreme or degenerate scale; panels need its three axes (scale it, or "
                         "apply its scale first)" % obj.name, "degenerate_frame")
        own = np.zeros(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, own)
        own = own.reshape(-1, 3)
        framed = own @ world[:3, :3].T   # The frame's coordinates (no translation): shapes and sizes keep short
        co = framed + world[:3, 3]       # edges far from the origin; world positions for the bounds.
        mesh.calc_loop_triangles()
        tris = np.zeros(len(mesh.loop_triangles) * 3, dtype=np.int32)
        owner = np.zeros(len(mesh.loop_triangles), dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        mesh.loop_triangles.foreach_get("polygon_index", owner)
        tris = framed[tris.reshape(-1, 3)]
        tri_area = detail_spec.polygon_area(tris)
        values = domain = None
        named = mesh.attributes.get(attribute) if attribute else None
        if named is not None:
            domain = named.domain
            values = np.zeros(len(named.data))
            if named.data_type in {"FLOAT", "INT", "BOOLEAN", "INT8"}:
                named.data.foreach_get("value", values)
    finally:
        evaluated.to_mesh_clear()
    normal = normal.reshape(-1, 3) @ np.linalg.inv(world[:3, :3])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    area = np.bincount(owner, tri_area, minlength=count)
    # As the node sorts the faces before its quadtree: bent quads triangulated, long quads cut into strips.
    corner = [loops[np.minimum(starts + k, len(loops) - 1)] for k in range(4)]
    points = np.array([framed[c] for c in corner]) if count else np.zeros((4, 0, 3))
    # Bent and sizes read in the frame (the world axes without the translation), as the node reads both.
    shape = detail_spec.quad_shape(corners, points)
    bounds = [co.min(axis=0).tolist(), co.max(axis=0).tolist()] if len(co) else [[0.0] * 3, [0.0] * 3]
    return {"area": area, "normal": normal, "corners": corners, "points": points, "shape": shape, "tri_points": tris,
            "select": select, "values": values, "domain": domain, "tri_area": tri_area, "tri_owner": owner,
            "bounds": bounds}


def chosen_faces(obj, params, faces):
    """Which of ``faces`` (``input_faces``) the panels go on, by the node's rule."""
    choice = params["faces"]
    if choice == "ALL":
        return np.ones(len(faces["area"]), dtype=bool)
    if choice == "SELECTED":
        return faces["select"]
    if choice == "FACING":
        return detail_spec.facing(faces["normal"], params["direction"], params["angle"])
    if faces["values"] is None:
        raise refuse("%s has no numeric attribute named %s" % (obj.name, params["attribute"]), "no_attribute")
    if faces["domain"] != "FACE":
        raise refuse("attribute %s is on the %s domain; panels read a face attribute"
                     % (params["attribute"], faces["domain"].lower()), "no_attribute")
    return faces["values"] > 0.5


def estimate(faces, chosen, panel_size, variation):
    """The panels the node makes on the chosen faces, at most except for n-gons and float32 rounding (doc "Limits"):
    ``detail_spec.quadtree_panels`` on the faces cut as the node cuts them: n-gons and bent quads as their loop
    triangles (a bent quad's are the node's: both split it as Blender draws it), a long quad as its strips. Past
    ``MAX_PANELS`` it returns a count over the limit at once."""
    shape, split = faces["shape"], (faces["corners"] >= detail_spec.NGON) | faces["shape"]["bent"]
    plain = chosen & ~split
    quad, triangle = plain & (faces["corners"] == 4), plain & (faces["corners"] == 3)
    count = shape["strips"][quad]
    loop_tris = (chosen & split)[faces["tri_owner"]]
    pieces = int(count.sum()) + int(triangle.sum()) + int(loop_tris.sum())
    if pieces > detail_spec.MAX_PANELS:   # Every starting piece counted before any is laid out.
        return pieces
    _owner, quads = detail_spec.strip_quads(faces["points"][:, quad], count, shape["along"][quad])
    triangles = np.stack([faces["points"][k][triangle] for k in range(3)], axis=1)
    made = detail_spec.quadtree_panels([quads, triangles, faces["tri_points"][loop_tris]], panel_size, variation)
    return detail_spec.MAX_PANELS + 1 if made is None else int(sum(c.sum() for c in made))


OWNERS = "angelo_detail_owners"   # On the mesh: {attribute: persistent_uid of the panels modifier that made it}.
# On the mesh: owned masks made with a tagged group (provenance so UID-only retention applies only to pre-tag records).
TAGGED = "angelo_detail_owners_tagged"
# On a panels group: the Selected mask its Add wrote ("" for other faces). Blender seeds persistent_uid from the
# default modifier name before renaming, so unrelated modifiers on linked users can share a uid.
MASK = "angelo_detail_mask"


def _scan_users(mesh):
    """Walk objects using ``mesh`` once: every String input value held by a Geometry Nodes modifier (attribute names
    something may still read), every live ``(persistent_uid, mask)`` pair from tagged groups, and every live
    ``persistent_uid`` whose modifier has no string MASK tag (for pre-tag legacy records)."""
    referenced, tagged, untagged = set(), set(), set()
    for obj in bpy.data.objects:
        if obj.data is not mesh:
            continue
        for mod in obj.modifiers:
            group = getattr(mod, "node_group", None) if mod.type == "NODES" else None
            tag = group.get(MASK) if group is not None else None
            if isinstance(tag, str):
                if tag:
                    tagged.add((mod.persistent_uid, tag))
            else:
                untagged.add(mod.persistent_uid)
            if group is not None:
                for item in group.interface.items_tree:
                    if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.socket_type == "NodeSocketString":
                        value = getattr(getattr(mod.properties.inputs, item.identifier, None), "value", None)
                        if isinstance(value, str):
                            referenced.add(value)
    return referenced, tagged, untagged


def _owners(mesh):
    raw = mesh.get(OWNERS)
    try:
        owners = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        owners = {}
    return owners if isinstance(owners, dict) else {}   # A record edited by hand: no maker known, nothing removed.


def _tagged_owners(mesh):
    raw = mesh.get(TAGGED)
    try:
        names = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        names = []
    return {name for name in names if isinstance(name, str)} if isinstance(names, list) else set()


def write_selection(mesh, select):
    """A new boolean face attribute holding ``select``, its name unused on ``mesh``. An earlier one is removed only
    when the modifier that made it is gone from every object using the mesh (its ``persistent_uid``, and its group's
    MASK tag; untagged modifiers count only for pre-tag records without provenance in ``TAGGED``) and no Geometry Nodes
    modifier names it in a String input; an attribute with no owner on record is never removed."""
    prefix = detail_spec.FACE_ATTRIBUTE + "_"
    owners, tagged_records = _owners(mesh), _tagged_owners(mesh)
    candidates = [a.name for a in mesh.attributes if a.name.startswith(prefix)]
    if candidates and owners:
        kept, tagged_makers, untagged_uids = _scan_users(mesh)
        for name in candidates:
            owner = owners.get(name)
            if type(owner) is not int or name in kept:
                continue
            alive = (owner, name) in tagged_makers or (name not in tagged_records and owner in untagged_uids)
            if not alive:
                mesh.attributes.remove(mesh.attributes[name])
                owners.pop(name, None)
                tagged_records.discard(name)
    mesh[OWNERS] = json.dumps(owners)
    if TAGGED in mesh or tagged_records:
        mesh[TAGGED] = json.dumps(sorted(tagged_records & set(owners)))
    name = prefix + uuid.uuid4().hex[:12]   # Unique in any file: never reused, and Join never merges two of them.
    attribute = mesh.attributes.new(name, "BOOLEAN", "FACE")
    attribute.data.foreach_set("value", np.asarray(select, dtype=bool))
    mesh.update()
    return attribute.name


def has_instances(obj, depsgraph):
    """Whether what reaches a new last modifier on ``obj`` holds instances (the panels count realized meshes only)."""
    geometry = obj.evaluated_get(depsgraph).evaluated_geometry()
    points = geometry.instances_pointcloud() if geometry is not None else None
    return points is not None and len(points.points) > 0


def world_axes(obj, depsgraph=None):
    """The object's world axes as ``depsgraph`` (or the context's graph) evaluates it: the frame Add gives."""
    graph = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    return np.array(obj.evaluated_get(graph).matrix_world)[:3, :3]


def check_local(obj, depsgraph=None):
    """Refuse, before anything changes (its mode included), a library override (the panels frame is kept for local
    objects only, detail_kit.rst "Native frame") and an object whose world axes cannot stand as a frame."""
    if obj is None:
        return
    if obj.override_library is not None:
        raise refuse("%s is a library override of an object linked from another file; make it local first"
                     % obj.name, "not_editable")
    if obj.type == "MESH" and not detail_frame_record.admissible(world_axes(obj, depsgraph)):
        raise refuse("%s has a zero, extreme or degenerate scale; panels need its three axes (scale it, or apply "
                     "its scale first)" % obj.name, "degenerate_frame")


def add_panels(obj, params, depsgraph):
    """Panels on ``obj`` (a mesh object) for checked ``params``; the resolved parameters and the modifier's name.
    Every refusal comes before anything changes. The modifier's frame is the object's world axes now: the detail
    keeps the sizes and choice it was added with when the object later moves, turns or scales."""
    check_local(obj, depsgraph)
    world = world_axes(obj, depsgraph)
    if not editable(obj) or (params["faces"] == "SELECTED" and
                             (not editable(obj.data) or obj.data.override_library is not None)):
        raise refuse("%s is linked from another file; make it local first" % obj.name, "not_editable")
    if has_instances(obj, depsgraph):
        raise refuse("the modifiers above %s make instances; realize them first (Realize Instances, or apply "
                     "them)" % obj.name, "has_instances")
    faces = input_faces(obj, depsgraph, params["attribute"] if params["faces"] == "ATTRIBUTE" else "")
    chosen = chosen_faces(obj, params, faces)
    if not chosen.any():
        raise detail_spec.DetailError("no faces of %s are chosen (%s); choose other faces or loosen the angle"
                                      % (obj.name, params["faces"].lower()), code="VALIDATION",
                                      details={"reason": "no_faces", "faces": params["faces"]})
    resolved = detail_spec.resolve_panels(params, float(faces["area"][chosen].sum()))
    count = estimate(faces, chosen, resolved["panel_size"], resolved["variation"])
    if count > detail_spec.MAX_PANELS:
        raise refuse("about %d panels at panel_size %.4g on what reaches the modifier (%d faces, modifiers above "
                     "it included); raise panel_size or choose fewer faces (at most %d)"
                     % (count, resolved["panel_size"], len(faces["area"]), detail_spec.MAX_PANELS),
                     "too_many_panels", code="LIMIT_EXCEEDED")
    attribute = resolved["attribute"]
    if params["faces"] == "SELECTED":
        base = np.zeros(len(obj.data.polygons), dtype=bool)
        obj.data.polygons.foreach_get("select", base)
        attribute = write_selection(obj.data, base)
    detail_frame.settle(obj)   # A change to its other panels not yet followed is followed before this record.
    group = detail_templates.new_group("panels", detail_nodes.build_panels, detail_nodes.PANELS_GROUP)
    group[detail_frame.TAG] = True
    group[MASK] = attribute if params["faces"] == "SELECTED" else ""   # Which mask its modifier made (#152).
    mod = obj.modifiers.new(PANELS_MODIFIER, "NODES")
    mod.node_group = group
    if params["faces"] == "SELECTED":
        owners, tagged_records = _owners(obj.data), _tagged_owners(obj.data)
        owners[attribute] = mod.persistent_uid
        tagged_records.add(attribute)
        obj.data[OWNERS] = json.dumps(owners)
        obj.data[TAGGED] = json.dumps(sorted(tagged_records & set(owners)))
    frame = {name: tuple(float(v) for v in world[:, column]) for column, name in enumerate(detail_nodes.FRAME)}
    set_inputs(obj, mod.name, dict(frame, **{
        "Faces": detail_nodes.FACE_CHOICE[params["faces"]], "Direction": tuple(resolved["direction"]),
        "Angle": math.radians(resolved["angle"]),
        "Attribute": attribute, "Panel Size": resolved["panel_size"], "Variation": resolved["variation"],
        "Gap": resolved["gap"], "Depth": resolved["depth"], "Raise Chance": resolved["raise_chance"],
        "Recess Chance": resolved["recess_chance"], "Bevel": resolved["bevel"],
        "Greeble Chance": resolved["greeble_chance"], "Greeble Min": resolved["greeble_size"][0],
        "Greeble Max": resolved["greeble_size"][1], "Seed": resolved["seed"]}))
    detail_frame.record(obj)
    resolved.update(chosen=int(chosen.sum()), unchosen=int((~chosen).sum()), estimate=count, attribute=attribute,
                    source_bounds=faces["bounds"], input_faces=len(faces["area"]))
    return resolved, mod.name


def _attribute(mesh, name, domain=None):
    attribute = mesh.attributes.get(name)
    if attribute is None or (domain and attribute.domain != domain):
        return None
    values = np.zeros(len(attribute.data), dtype=np.int64)
    attribute.data.foreach_get("value", values)
    return values


def _positions(mesh):
    co = np.zeros(len(mesh.vertices) * 3)
    mesh_buffers.read_positions(mesh, co)
    return co.reshape(-1, 3)


def panel_facts(obj, depsgraph):
    """Faces per role, panels (one top face each), greebles, whether the node's limit stopped a split, and the
    evaluated mesh's world-space bounds."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        role = _attribute(mesh, detail_spec.ROLE_ATTRIBUTE, "FACE")
        piece = _attribute(mesh, detail_spec.PIECE_ATTRIBUTE)
        capped = _attribute(mesh, detail_spec.CAPPED_ATTRIBUTE, "FACE")
        co = _world_points(mesh, evaluated.matrix_world)
        counts = {name: int((role == value).sum()) if role is not None else 0
                  for name, value in detail_spec.ROLES.items()}
        pieces = int(len(np.unique(piece[piece > 0]))) if piece is not None else 0
        return {"faces": len(mesh.polygons), "roles": counts, "panels": counts["top"], "greebles": pieces,
                "capped": bool(capped is not None and capped.any()),
                "bounds": [co.min(axis=0).tolist(), co.max(axis=0).tolist()] if len(co) else None}
    finally:
        evaluated.to_mesh_clear()


# -- cables ----------------------------------------------------------------------------------------------------
def home_collection(context):
    """The active collection when this file can save into it, the view layer shows it and no other scene holds it
    (``scene_homes``: a Linked Copy scene shares its source's collections, and a new cable would show there too;
    W-20 review r1 MUST-5), else the scene's own."""
    from . import scene_homes
    layer = context.view_layer.active_layer_collection
    collection = layer.collection if layer is not None else None
    if collection is None or not editable(collection) or layer.exclude:
        return context.scene.collection
    return scene_homes.home(context.scene, [collection])


def _anchor_empty(name, location, parent):
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "SPHERE"
    for collection in parent.users_collection:
        collection.objects.link(empty)
    empty.parent = parent
    empty.location = location
    return empty


def add_cables(context, anchors, points, params, name="Cables", surface=None):
    """A new cables or pipes object for checked ``params`` between ``anchors`` (objects) or ``points`` (world
    positions, made into empties under the new object); the resolved parameters and the object."""
    context.view_layer.update()   # An anchor linked or moved by a script this tick: synced, its matrix current.
    shown = set(context.view_layer.objects)
    for item in list(anchors) + ([surface] if surface is not None else []):
        if item not in shown:
            raise refuse("%s is not in this scene's view layer; cables join objects the scene shows" % item.name,
                         "not_in_scene")
    positions = [tuple(obj.matrix_world.translation) for obj in anchors] if anchors else [tuple(p) for p in points]
    resolved = detail_spec.resolve_cables(params, positions)
    faces, couplings = detail_spec.cable_work(resolved, positions)
    if couplings > detail_spec.MAX_COUPLINGS:
        raise refuse("%d couplings; widen coupling_spacing or lower count (at most %d)"
                     % (couplings, detail_spec.MAX_COUPLINGS), "too_many_couplings", code="LIMIT_EXCEEDED")
    if faces > detail_spec.MAX_CABLE_FACES:
        raise refuse("about %d faces; lower count or resolution (at most %d)" % (faces, detail_spec.MAX_CABLE_FACES),
                     "too_many_points", code="LIMIT_EXCEEDED")
    if resolved["rest"] != "FREE" and surface is None:
        raise refuse("rest %s needs a surface object" % resolved["rest"], "needs_surface")
    home = home_collection(context)
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    home.objects.link(obj)
    obj.matrix_world.identity()
    if not anchors:
        anchors = [_anchor_empty("%s Anchor %d" % (name, i + 1), p, obj) for i, p in enumerate(points)]
        for empty in anchors:
            empty.empty_display_size = max(resolved["radius"] * 3.0, 1e-3)
    pipe = resolved["style"] == "PIPE"
    count = len(anchors)
    if pipe:
        group = detail_templates.new_group("pipes %d" % count,
                                           lambda name: detail_cable_nodes.build_pipes(count, name),
                                           detail_cable_nodes.PIPES_GROUP)
    else:
        group = detail_templates.new_group("cables %d" % count,
                                           lambda name: detail_cable_nodes.build_cables(count, name),
                                           detail_cable_nodes.CABLES_GROUP)
    mod = obj.modifiers.new(CABLES_MODIFIER, "NODES")
    mod.node_group = group
    values = {"Anchor %d" % (i + 1): anchor for i, anchor in enumerate(anchors)}
    values.update({"Count": resolved["count"], "Radius": resolved["radius"], "Resolution": resolved["resolution"],
                   "Sides": detail_spec.CABLE_SIDES, "Seed": resolved["seed"], "Surface": surface})
    if pipe:
        values.update({"Spacing": resolved["spread"] or 3.0 * resolved["radius"],
                       "Route": detail_cable_nodes.ROUTES[detail_spec.ROUTES.index(resolved["route"])],
                       "Rise": resolved["rise"], "Bend Radius": resolved["bend_radius"],
                       "Coupling Spacing": resolved["coupling_spacing"], "Hug": resolved["rest"] == "HUG"})
    else:
        values.update({"Spread": resolved["spread"], "Sag": resolved["sag"], "Sag Variation": resolved["sag_variation"],
                       "Radius Variation": resolved["radius_variation"],
                       "Rest": detail_cable_nodes.RESTS[detail_spec.RESTS.index(resolved["rest"])]})
    set_inputs(obj, mod.name, values)
    context.view_layer.update()   # The new object in the view layer, and its modifier evaluated for the facts.
    layer = context.view_layer   # Named in each call: the selection of the layer the card's override gives.
    for other in layer.objects.selected:
        other.select_set(False, view_layer=layer)
    if obj in set(layer.objects):
        obj.select_set(True, view_layer=layer)
        context.view_layer.objects.active = obj   # A script and the person find the new object as the active one.
    resolved["anchors"] = [anchor.name for anchor in anchors]
    resolved["positions"] = [list(p) for p in positions]
    resolved.update(estimate_faces=faces, couplings=couplings, collection=home.name)
    return resolved, obj


def cable_facts(obj, depsgraph, sides):
    """Each run's centreline (the centres of its profile rings, in object space), from the evaluated mesh."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        run = _attribute(mesh, detail_spec.CABLE_ATTRIBUTE, "POINT")
        co = _positions(mesh)
        lines = []
        if run is not None:
            for number in np.unique(run[run > 0]):
                ring = co[run == number]
                ring = ring[: len(ring) // sides * sides].reshape(-1, sides, 3).mean(axis=1)
                lines.append(ring)
        return {"runs": len(lines), "lines": lines, "faces": len(mesh.polygons)}
    finally:
        evaluated.to_mesh_clear()
