# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Place Character: import each part's generated model and put the character together. Main thread.

Runs inside one undoable operator (``angelo.flow_place_character``). Each part
stays its own object, named by its slot, under one root empty at the 3D cursor,
so clothing, hair and accessories can be swapped later.

Image-to-3D providers return closed solids, not cloth: a coat can't be put on a
body. So parts are placed where the sheet drew them (``character_layout``),
clothing is pushed just outside the body (Shrinkwrap, outside only), and what a
part covers is hidden rather than physically fitted: a vertex of the body or of
an inner layer is masked (non-destructive Mask modifier, vertex group
``angelo_covered``) when no outside view sees it once the layers above are on,
or when it pokes through the layer above by up to ``POKE_SHARE`` of the height.
Openings such as an unbuttoned coat stay visible. Research numbers (stock
Blender 5.2, three characters): 0.3-6% of a garment's silhouette still shows
body after masking; 2-4 s per character.

Where each part goes comes from the fit to the character image when the
person ran it (``value["grounding"]``, ``parts_ground``), else from the sheet.
"""

import time

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import character_geometry, character_layout as layout, mesh_buffers
from . import mesh_transform
from .flow_fanout import part_label

ASSEMBLY_MODE = "LAYOUT_PROVIDER_SOLID"
CLOTHING = frozenset({"INNER", "OUTER", "LOWER", "FOOTWEAR"})
FITTED = CLOTHING | {"HAIR", "HEADWEAR"}          # pushed outside the body
COVERING = CLOTHING | {"HEADWEAR"}                # hide what they cover
LAYER = {"BODY": 0, "INNER": 1, "LOWER": 2, "FOOTWEAR": 3, "OUTER": 4, "HAIR": 5, "HEADWEAR": 6, "ACCESSORY": 7}
POKE_SHARE = 0.02
OUTSIDE_OFFSET_SHARE = 0.0025
MASK_GROUP = "angelo_covered"


class ComposeError(ValueError):
    """The character can't be placed; nothing was added (the operator's Undo step is not pushed)."""


def _vertices(obj):
    """The positions ``obj`` shows at rest: its reference shape key's when it has keys, else its vertices."""
    keys = obj.data.shape_keys
    points = keys.reference_key.data if keys is not None and keys.reference_key is not None else obj.data.vertices
    data = np.empty(len(points) * 3)
    points.foreach_get("co", data)
    return data.reshape(-1, 3)


def _point_sets(mesh):
    """Every set of positions ``mesh`` holds: its vertices and, with shape keys, each key (Blender shows a keyed mesh
    from its keys, the reference key at rest, never from the vertices)."""
    return [mesh.vertices] + ([key.data for key in mesh.shape_keys.key_blocks] if mesh.shape_keys else [])


def _move(obj, scale, move):
    """Scale, then move, every position of ``obj`` (``v * scale + move``): the vertices and each shape key alike, so a
    key keeps its offsets in the placed size. A mirroring scale also reverses the faces, as Blender's Apply."""
    scale, move = np.asarray(scale, float), np.asarray(move, float)
    for points in _point_sets(obj.data):
        data = np.empty(len(points) * 3)
        points.foreach_get("co", data)
        points.foreach_set("co", (data.reshape(-1, 3) * scale + move).ravel())
    if np.prod(scale) < 0:
        obj.data.flip_normals()
    obj.data.update()


def _one_mesh(window, objects, name):
    """Join imported objects into one mesh object with its transform applied; delete the rest."""
    meshes = [o for o in objects if o.type == 'MESH']
    if not meshes:
        raise ComposeError(f"The model for '{name}' contains no mesh")
    # Before any parent is baked or unparented: each part's world, and whether a zero scale collapsed it.
    worlds = [(obj.matrix_world.copy(), mesh_transform.collapsed(obj)) for obj in meshes]
    for obj, (world, flat) in zip(meshes, worlds):
        obj.parent = None
        obj.data = obj.data.copy() if obj.data.users > 1 else obj.data
        # Faces reversed for a mirrored part (a GLB node with a -1 scale): baked inside out, it would turn
        # _mask_hidden's ray casts and _push_outside's Shrinkwrap (outside only) around.
        # A collapsed part flattens as before, keeping its side. Shape keys are baked with it (Blender shows a keyed
        # part from its keys), and its vertices then match its reference key, so every later step reads what is shown.
        mesh_transform.bake(obj.data, world, flat=flat, shape_keys=True)
        keys = obj.data.shape_keys
        if keys is not None and keys.reference_key is not None:
            rest = np.empty(len(obj.data.vertices) * 3)
            keys.reference_key.data.foreach_get("co", rest)
            mesh_buffers.write_positions(obj.data, rest)
            obj.data.update()
        obj.matrix_world.identity()
    for obj in objects:
        if obj.type != 'MESH':
            bpy.data.objects.remove(obj)
    target = meshes[0]
    if len(meshes) > 1:
        _own_key_channels(meshes)
        override = dict(active_object=target, object=target, selected_objects=meshes, selected_editable_objects=meshes)
        if isinstance(window, bpy.types.Window):
            override["window"] = window
        with bpy.context.temp_override(**override):
            bpy.ops.object.join()
    target.name = name
    return target


KEY_NAME_BYTES = 63   # A shape key's name in Blender: 64 bytes with its terminator, cut (UTF-8 safe) when longer.


def _key_state(block):   # Compared exactly: two weights a rounding would merge are still two.
    return (block.value, block.mute, block.vertex_group, block.relative_key.name, block.slider_min, block.slider_max,
            block.interpolation)


def _free_name(name, taken):
    """``name`` with the first ``.NNN`` suffix no name in ``taken`` has, the name cut (on a character boundary) so
    the whole fits a shape key name: a suffix Blender cut off would merge the keys again."""
    number = 1
    while True:
        suffix = ".%03d" % number
        room = KEY_NAME_BYTES - len(suffix.encode())
        stem = name.encode()[:room].decode("utf-8", errors="ignore")
        if stem + suffix not in taken:
            return stem + suffix
        number += 1


def _own_key_channels(meshes):
    """Join merges shape keys by name into one, with one value: two glTF nodes sharing a mesh with different morph
    weights would change shape on one side. A name parts use with different settings becomes one per part."""
    first, taken = {}, {block.name for obj in meshes if obj.data.shape_keys for block in obj.data.shape_keys.key_blocks}
    for obj in meshes:
        keys = obj.data.shape_keys
        if keys is None:
            continue
        for block in keys.key_blocks:
            if block == keys.reference_key or first.setdefault(block.name, _key_state(block)) == _key_state(block):
                continue
            block.name = _free_name(block.name, taken)
            taken.add(block.name)
            first[block.name] = _key_state(block)


def _shown(obj):
    """``obj``'s vertex positions and normals (local) as the scene shows it: its evaluated mesh (shape keys at their
    values) when that keeps its vertices, else its own."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        source = mesh if len(mesh.vertices) == len(obj.data.vertices) else obj.data
        count = len(source.vertices)
        positions, normals = np.empty(count * 3), np.empty(count * 3)
        mesh_buffers.read_positions(source, positions)
        source.vertex_normals.foreach_get("vector", normals)
    finally:
        evaluated.to_mesh_clear()
    return positions.reshape(-1, 3), normals.reshape(-1, 3)


def _bvh(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    positions, _normals = _shown(obj)   # The pose placed: what covers is what the scene shows.
    for vertex, position in zip(bm.verts, positions):
        vertex.co = position
    bm.transform(obj.matrix_world)
    # bm.transform moves the vertices only. Tessellation (BVHTree.FromBMesh, calc_loop_triangles) projects each ngon
    # along its stored normal, so a turned or mirrored object's concave ngon can be triangulated across its notch.
    bm.normal_update()
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    return tree


def _shown_positions(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        data = np.empty(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, data)
    finally:
        evaluated.to_mesh_clear()
    return data.reshape(-1, 3)


def _shrinkwrap(obj, body, offset):
    modifier = obj.modifiers.new("angelo_outside", 'SHRINKWRAP')
    modifier.target, modifier.wrap_method, modifier.wrap_mode, modifier.offset = body, 'NEAREST_SURFACEPOINT', 'OUTSIDE', offset
    return modifier


def _push_outside(obj, body, offset):
    keyed = obj.data.shape_keys is not None
    before = _shown_positions(obj) if keyed else None
    modifier = _shrinkwrap(obj, body, offset)
    if keyed:   # The push moves every shape key alike (a baked copy would drop the keys).
        after = _shown_positions(obj)
        obj.modifiers.remove(modifier)
        if before.shape == after.shape == (len(obj.data.vertices), 3):
            for points in _point_sets(obj.data):
                data = np.empty(len(points) * 3)
                points.foreach_get("co", data)
                points.foreach_set("co", (data.reshape(-1, 3) + (after - before)).ravel())
            obj.data.update()
            return
        modifier = _shrinkwrap(obj, body, offset)   # Another modifier changed the count: bake as before.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=depsgraph)
    obj.modifiers.remove(modifier)
    old, obj.data = obj.data, mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)


def _directions(count=40):
    golden = (1 + 5 ** 0.5) / 2
    directions = []
    for i in range(count):
        z = 1 - 2 * (i + 0.5) / count
        r = (1 - z * z) ** 0.5
        a = 2 * np.pi * i / golden
        directions.append(Vector((r * np.cos(a), r * np.sin(a), z)))
    return directions


def _mask_hidden(obj, covers, height):
    """Mask the vertices of ``obj`` that the covering trees hide from every outside view, or that poke through them."""
    directions, far, poke = _directions(), 2.0 * height, POKE_SHARE * height
    world = obj.matrix_world
    normal_matrix = world.to_3x3().inverted().transposed()
    hidden = []
    positions, normals = _shown(obj)
    for index, (local, local_normal) in enumerate(zip(positions, normals)):
        co = world @ Vector(local)
        normal = (normal_matrix @ Vector(local_normal)).normalized()
        if any(tree.ray_cast(co - normal * 1e-4, -normal, poke)[0] is not None for tree in covers):
            hidden.append(index)
            continue
        origin = co + normal * 2e-3
        seen = any(direction.dot(normal) >= 0.2 and all(tree.ray_cast(origin, direction, far)[0] is None for tree in covers)
                   for direction in directions)
        if not seen:
            hidden.append(index)
    if hidden:
        group = obj.vertex_groups.get(MASK_GROUP) or obj.vertex_groups.new(name=MASK_GROUP)
        group.add(hidden, 1.0, 'REPLACE')
        mask = obj.modifiers.new("angelo_hide_covered", 'MASK')
        mask.vertex_group, mask.invert_vertex_group = MASK_GROUP, True
    return len(hidden) / max(1, len(obj.data.vertices))


def compose(window, value, import_model, model_path, *, name="Character"):
    """Place a character from Place Character's READY value. Returns a receipt for the report and fixtures.

    ``import_model(path)`` imports one GLB and returns its new object names (Media Studio's checked import);
    ``model_path(asset_id)`` is the library file of a chosen model.
    """
    started = time.perf_counter()
    parts = [p for p in value["parts"] if p["id"] in value["models"]]
    body_part = next((p for p in parts if p["kind"] == "BODY"), None)
    if body_part is None:
        raise ComposeError("The body's model isn't ready; run its part first")
    height = value["height"]
    # Every chosen model is found before anything is added, and a failure later removes what was added: a refused
    # Place leaves the scene as it was (the operator then pushes no undo step that could record half a character).
    paths = {part["id"]: model_path(value["models"][part["id"]]) for part in parts}
    collection, added = bpy.data.collections.new(name), []
    window.scene.collection.children.link(collection)
    try:
        return _compose(window, value, parts, body_part, height, paths, import_model, collection, added, name, started)
    except Exception:
        _discard(collection, added)
        raise


def _discard(collection, names):
    """Remove a failed placement: the objects its imports added (and their now unused meshes) and its collection."""
    for object_name in names:
        obj = bpy.data.objects.get(object_name)
        if obj is None:
            continue
        data = obj.data
        bpy.data.objects.remove(obj)
        if isinstance(data, bpy.types.Mesh) and data.users == 0:
            bpy.data.meshes.remove(data)
    for obj in list(collection.objects):   # The root, if it was made.
        bpy.data.objects.remove(obj)
    bpy.data.collections.remove(collection)


def _compose(window, value, parts, body_part, height, paths, import_model, collection, added, name, started):
    objects = {}
    for part in sorted(parts, key=lambda p: LAYER.get(p["kind"], 9)):
        names = import_model(paths[part["id"]])
        added += names
        imported = [bpy.data.objects[n] for n in names if n in bpy.data.objects]
        obj = _one_mesh(window, imported, f"{name} · {part_label(part)}")
        for owner in list(obj.users_collection):
            owner.objects.unlink(obj)
        collection.objects.link(obj)
        obj["angelo_character_part"] = part["id"]
        objects[part["id"]] = obj
    body = objects[body_part["id"]]
    scale, move = layout.body_transform(_vertices(body), height)
    _move(body, scale, move)
    sheet_frame = layout.Frame(body_part["box"], height)
    grounding = value.get("grounding") or {}
    image_frame = layout.Frame(grounding["body"], height) if grounding.get("body") else None
    boxes = grounding.get("boxes") or {}
    body_vertices = _vertices(body)
    placements = {}
    for part in parts:
        if part is body_part:
            continue
        obj = objects[part["id"]]
        vertices = _vertices(obj)
        # A part fitted to the character image (parts_ground) goes where the character wears it: the sheet draws
        # each part at its own scale (garments about 1.5x, small parts 2.4x and away from where they're worn), so its
        # box is only the fallback for a part the fit didn't find.
        grounded = image_frame is not None and boxes.get(part["id"]) is not None
        box, frame = (boxes[part["id"]], image_frame) if grounded else (part["box"], sheet_frame)
        scale, move, info = layout.place(part["kind"], vertices, box, frame, body_part.get("profile"), body_vertices,
                                         sheet_frame=sheet_frame)
        info["grounded"] = float(grounded)
        _move(obj, scale, move)
        placements[part["id"]] = {k: round(v, 3) for k, v in info.items()}
        if part["kind"] in FITTED:
            _push_outside(obj, body, OUTSIDE_OFFSET_SHARE * height)
    trees = {pid: _bvh(objects[pid]) for pid, p in ((p["id"], p) for p in parts) if p["kind"] in COVERING}
    masked = {}
    for part in parts:
        above = [trees[q["id"]] for q in parts
                 if q["id"] in trees and q["id"] != part["id"] and LAYER.get(q["kind"], 9) > LAYER.get(part["kind"], 9)]
        if part["kind"] != "ACCESSORY" and above:
            masked[part["id"]] = round(_mask_hidden(objects[part["id"]], above, height), 3)
    root = bpy.data.objects.new(name, None)
    root.empty_display_type, root.empty_display_size = 'PLAIN_AXES', 0.2 * height
    root["angelo_assembly_mode"] = ASSEMBLY_MODE
    root["angelo_draped_garment_ready"] = False
    collection.objects.link(root)
    root.location = window.scene.cursor.location
    sockets_spec = value.get("sockets") or {}
    socket_empties = {}
    for sock_name, sock_pos in sockets_spec.items():
        s_obj = bpy.data.objects.new(f"{name} · Socket · {sock_name}", None)
        s_obj.empty_display_type, s_obj.empty_display_size = 'SPHERE', 0.02 * height
        s_obj.location = tuple(float(c) for c in sock_pos[:3])
        s_obj.parent = root
        collection.objects.link(s_obj)
        socket_empties[str(sock_name)] = s_obj

    body_bvh = _bvh(body)
    accessory_checks = {}
    for part in parts:
        obj = objects[part["id"]]
        sock = part.get("socket")
        if part["kind"] == "ACCESSORY" and sock and str(sock) in socket_empties:
            s_obj = socket_empties[str(sock)]
            # Subtract socket offset so parenting under s_obj does not double-translate the accessory.
            obj.location = obj.location - s_obj.location
            obj.parent = s_obj
        else:
            obj.parent = root
        if part["kind"] == "ACCESSORY":
            pts = _vertices(obj)
            if len(pts):
                dists = [
                    d for p in pts[::max(1, len(pts) // 256)]
                    for d in (body_bvh.find_nearest(Vector(p))[3],)
                    if d is not None
                ]
                min_dist = min(dists, default=0.0)
                accessory_checks[part["id"]] = {
                    "socket": sock,
                    "min_body_distance_mm": round(float(min_dist) * 1000.0, 3),
                    "detached_warning": float(min_dist) > 0.05 * height,
                }
    window.view_layer.update()
    geometry_checks = {}
    for part in parts:
        obj = objects[part["id"]]
        me = obj.data
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if nt:
            t_buf = np.empty(nt * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", t_buf)
            tris = t_buf.reshape(nt, 3).astype(np.int64)
            chk = character_geometry.check(_vertices(obj), tris, height=height)
            geometry_checks[part["id"]] = {"shells": chk["shells"], "facts": chk["facts"]}
    recipe_check = None
    if isinstance(value.get("recipe"), dict) and isinstance(value.get("catalog"), dict):
        from . import rig_bind_audit
        recipe_check = rig_bind_audit.validate_character_recipe(value["recipe"], value["catalog"])
    left_out = [p["id"] for p in value["parts"] if p["id"] not in value["models"]]
    out = {"collection": collection.name, "root": root.name, "objects": [o.name for o in objects.values()],
           "assembly_mode": ASSEMBLY_MODE, "draped_garment_ready": False,
           "parts": len(objects), "left_out": left_out, "placements": placements, "masked": masked,
           "accessory_checks": accessory_checks, "geometry_checks": geometry_checks,
           "seconds": round(time.perf_counter() - started, 2)}
    if recipe_check is not None:
        out["recipe_check"] = recipe_check
    return out
