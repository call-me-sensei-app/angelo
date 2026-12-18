# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make a scatter system editable: its instances become objects placed by hand (doc/angelo/scatter.rst, "Make
Editable"). Each is a linked duplicate of its asset, so a person selects it in the view and moves, rotates, scales,
duplicates or deletes it with Blender's own tools and gizmo, seeing the asset itself, with Undo.

``plan`` decides everything and refuses before any change (the card and the operator share it):

* the instances the system places with its own viewport-only inputs set aside (Proxy off, every instance shown,
  viewport culling as render culling), after ``scatter_realize_checks`` has shown nothing placing them evaluates
  differently in a render; every input it sets is resolved before anything is written;
* every instance read from the system's evaluated geometry through every level of instancing at once (NumPy, per
  reference): its asset, matrix in the system's own space, layer and index; only objects, every layer known;
* every asset one a linked duplicate reproduces (``scatter_realize_checks.not_copyable``);
* every transform one a Blender object can hold: through one new empty carrying the system's matrix when the system's
  own scale would skew them, refused when skewed even in the system's space.

A large conversion asks first: above ``ASK_ABOVE`` objects ``realize`` refuses with the measured estimate of its time,
memory and the frame cost afterwards unless ``confirm`` is given (the card's second click, the operator's
``confirm_large``). Nothing is capped.

``realize`` then makes one linked duplicate per instance (shares the asset's mesh and materials; keeps its modifiers,
object materials, drivers and keys except those that place it) in ``<system> Objects``, one child collection per
layer, linked under every collection the system is in; each records its source (``SOURCE``). It checks every copy
after Blender evaluated it (its matrix, and one copy per asset vertex for vertex against the asset), and only then
hides the system and its wind with their modifiers off. Any error or mismatch removes everything it made and puts the
system back. The record (``EDITABLE``) holds what it made and what it changed, so **Bring Back Scatter**
(``scatter_restore``) deletes exactly those objects (by recorded link and source, so a person's own duplicates stay)
and its actions once unused, leaves its collections and holder empty in place (with anything else the person put in
them), and gives the system and its wind back what they were, also after the collection was deleted. One Undo does
the same for either.
"""

import json
import time

import numpy as np

import bpy
from mathutils import Matrix

from . import scatter_nodes, scatter_realize_checks as checks, scatter_spec, scatter_system, scatter_wind, mesh_buffers
from .id_session import original_uid
from .scatter_realize_read import evaluate  # noqa: F401  (also read by the card through plan)
from .scatter_restore import ARRANGED_FIRST, _arrangement, _put_back, _remove, _switches, restore  # noqa: F401
from .ui_text import n_

SOURCE = {"system": "angelo_scatter_system", "layer": "angelo_scatter_layer", "asset": "angelo_scatter_asset",
          "seed": "angelo_scatter_seed", "index": "angelo_scatter_index"}
EDITABLE = scatter_system.REALIZED   # On the system: {"collection", "collections", "holder", "actions", "before"}.
MADE = "angelo_scatter_made"        # On the system: links to the objects it made ({"0": object, ...}), for Bring
                                    # Back: a rename keeps a link, a deletion clears it, a duplicate is never in it.
COLLECTION = "%s Objects"   # i18n: a collection's name, like the system's own "Scatter"
LAYER_COLLECTION = "%s %s"  # i18n: "<system> <layer>", a collection's name
HOLDER = "%s Holder"   # i18n: an empty's name; never the collection's, so Bring Back's note names each once
VIEW_INPUTS = ("Proxy", "Viewport Display", "Cull Viewport", "Cull Render")   # i18n: the system's own input names
REFERENCE = ".reference_index"   # i18n: Blender's attribute name for which reference each instance draws
COMPONENTS = ("mesh", "curves", "pointcloud", "volume", "grease_pencil")
TOLERANCE = 1e-5
ASK_ABOVE = scatter_spec.ASK_ABOVE

ALREADY = n_("{system} was already made editable (its objects are in {collection})")
NOTHING = n_("{system} places no instances to make editable")
SPLIT = n_("{name} can place the instances differently in renders than in the viewport ({why}); make them match, "
           "then make the scatter editable")
OUTDATED = n_("{system} was made by an earlier Angelo; rebuild it first (Rebuild Scatter)")
EDITED = n_("{system}'s node group was changed ({what}); rebuild it, then make it editable")
UNTAGGED = n_("{system}'s node group no longer marks each instance's layer; rebuild it, then make it editable")
NOT_OBJECTS = n_("{system} places geometry that is not an object ({what}); only scattered objects can be made "
                 "editable")
NOT_COPYABLE = n_("{asset} cannot be copied as it is scattered: {why}")
SKEWED = n_("An instance of {asset} is skewed in a way an object cannot hold; give {system} an even scale, "
            "then make it editable")
MISMATCH = n_("A copy of {asset} did not come out as its instance ({why}); nothing was made")
PLACE_DIFFERS = n_("its place differs by {amount}")
SHAPE_DIFFERS = n_("its shape differs")


def _matrices(cloud):
    values = np.zeros(len(cloud.points) * 16, dtype=np.float64)
    cloud.attributes["instance_transform"].data.foreach_get("value", values)
    return values.reshape(-1, 4, 4).transpose(0, 2, 1)   # Stored by column.


def _ints(cloud, name):
    values = np.zeros(len(cloud.points), dtype=np.int32)
    cloud.attributes[name].data.foreach_get("value", values)
    return values


def _refuse_other(system, geometry):
    """Refuses non-empty components besides instances (an empty mesh object keeps an empty mesh)."""
    other = []
    for name in COMPONENTS:
        part = getattr(geometry, name, None)
        if part is None:
            continue
        sizes = [len(getattr(part, items)) for items in ("vertices", "points", "grids", "layers")
                 if getattr(part, items, None) is not None]
        if not sizes or max(sizes) > 0:
            other.append(name)
    if other:
        raise scatter_spec.refusal(NOT_OBJECTS, code="UNSUPPORTED", system=system.name, what=", ".join(other))


def _leaves(system, geometry):
    """``[(object, matrices (m, 4, 4))]``: every object ``geometry`` instances, through every level, in its space."""
    _refuse_other(system, geometry)
    cloud = geometry.instances_pointcloud()
    if cloud is None or not len(cloud.points):
        return []
    picks, local = _ints(cloud, REFERENCE), _matrices(cloud)
    out = []
    for slot, reference in enumerate(geometry.instance_references()):
        here = local[picks == slot]
        if not len(here):
            continue
        if isinstance(reference, bpy.types.Object):
            out.append((reference.original, here))
        elif isinstance(reference, bpy.types.GeometrySet):
            for obj, below in _leaves(system, reference):
                out.append((obj, np.einsum("nij,mjk->nmik", here, below).reshape(-1, 4, 4)))   # i18n: einsum subscripts
        else:
            raise scatter_spec.refusal(NOT_OBJECTS, code="UNSUPPORTED", system=system.name,
                                       what=type(reference).__name__)
    return out


def instances(system, geometry):
    """What ``geometry`` (the system's evaluated output) draws, in the system's own space: ``{"objects": [asset per
    instance], "matrices": (n, 4, 4), "layers": (n,), "index": (n,)}``, in the order of the system's own instances."""
    empty = {"objects": [], "matrices": np.zeros((0, 4, 4)), "layers": np.zeros(0, np.int32),
             "index": np.zeros(0, np.int64)}
    if geometry is None:
        return empty
    _refuse_other(system, geometry)
    cloud = geometry.instances_pointcloud()
    if cloud is None or not len(cloud.points):
        return empty
    if scatter_nodes.LAYER_ATTRIBUTE not in cloud.attributes:
        raise scatter_spec.refusal(UNTAGGED, code="UNSUPPORTED", system=system.name)
    layers, picks, local = _ints(cloud, scatter_nodes.LAYER_ATTRIBUTE), _ints(cloud, REFERENCE), \
        _matrices(cloud)
    objects, matrices, layer_of, index_of = [], [], [], []
    for slot, reference in enumerate(geometry.instance_references()):
        rows = np.nonzero(picks == slot)[0]
        if not len(rows):
            continue
        if isinstance(reference, bpy.types.Object):
            leaves = [(reference.original, np.eye(4)[None])]
        elif isinstance(reference, bpy.types.GeometrySet):
            leaves = _leaves(system, reference)
        else:
            raise scatter_spec.refusal(NOT_OBJECTS, code="UNSUPPORTED", system=system.name,
                                       what=type(reference).__name__)
        for obj, below in leaves:
            whole = np.einsum("nij,mjk->nmik", local[rows], below).reshape(-1, 4, 4)   # i18n: einsum subscripts
            objects.extend([obj] * len(whole))
            matrices.append(whole)
            layer_of.append(np.repeat(layers[rows], len(below)))
            index_of.append(np.repeat(rows, len(below)))
    if not matrices:
        return empty
    order = np.argsort(np.concatenate(index_of), kind="stable")
    return {"objects": [objects[i] for i in order], "matrices": np.concatenate(matrices)[order],
            "layers": np.concatenate(layer_of)[order], "index": np.concatenate(index_of)[order]}


def record(system):
    value = system.get(EDITABLE)
    return value if hasattr(value, "keys") else None


def realized_collection(system):
    made = record(system)
    value = made.get("collection") if made is not None else None
    return value if isinstance(value, bpy.types.Collection) else None


def _check(context, system):
    if scatter_wind.system_of(system) is not system:
        raise scatter_spec.refusal(scatter_wind.NOT_A_SYSTEM, name=system.name)
    if record(system) is not None:
        made = realized_collection(system)
        raise scatter_spec.refusal(ALREADY, code="UNSUPPORTED", system=system.name,
                                   collection=made.name if made is not None else "?")
    if scatter_system.outdated(system):
        raise scatter_spec.refusal(OUTDATED, code="UNSUPPORTED", system=system.name)
    wind = scatter_wind.wind_of(system)
    bound = scatter_wind.drawing(system, switched=False)
    if wind is not None and wind in bound:   # The copies go where the wind draws.
        scatter_wind.check_place(system, wind)
    # What Bring Back could not restore exactly is refused before converting, while the scatter is still in place.
    why = _arrangement(system, wind if wind in bound else None, bound)
    if why is not None:
        raise scatter_spec.refusal(ARRANGED_FIRST, code="UNSUPPORTED", system=system.name, what=(why, {}))
    if not scatter_system.readable(system):   # A draft's or a newer Angelo's group: nothing here can read it.
        from . import scatter_rebuild
        raise scatter_spec.refusal(scatter_rebuild.UNKNOWN, code="UNSUPPORTED", system=system.name)
    from . import scatter_nodes, scatter_rebuild
    group = scatter_system.modifier(system).node_group
    kinds = {}
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT":
            kinds.setdefault(item.name, []).append(item.socket_type)
    for name, (kind, *_rest) in scatter_nodes.INPUTS.items():   # Every input it reads, once, of its kind.
        if kinds.get(name) != [kind]:
            raise scatter_spec.refusal(scatter_rebuild.SOCKET, code="UNSUPPORTED", system=system.name, input=name)
    surface = scatter_system.get_input(system, "Surface")
    cull_render = getattr(scatter_system.modifier(system).properties.inputs,
                          scatter_system._identifier(group, "Cull Render"))   # i18n: an input name
    # As renders take it: its value, or an attribute that can be true anywhere (Blender reads the attribute).
    culls_renders = bool(cull_render.value) or getattr(cull_render, "type", "VALUE") != "VALUE"
    if culls_renders and scatter_system.get_input(system, "Cull Camera"):   # i18n: an input name
        # Renders keep some layers whole (scatter_nodes.RENDER_OPEN_PROPERTY), so the read takes those from an
        # unculled pass (scatter_realize_read.evaluate). A group without the flags for every layer (a draft's)
        # cannot say which layers those are.
        flags = group.get(scatter_nodes.RENDER_OPEN_PROPERTY)
        if flags is None or len(flags) != len(scatter_system._layers(system)):
            raise scatter_spec.refusal(scatter_rebuild.UNKNOWN, code="UNSUPPORTED", system=system.name)
    split = checks.placement_split(system, context.scene, surface)
    if split is not None:
        raise scatter_spec.refusal(SPLIT, code="UNSUPPORTED", name=split[0], why=split[1])


def _representable(matrices):
    """Per matrix: whether its 3x3 part is a rotation times a scale along its own axes (columns at right angles),
    which an object's location, rotation and scale hold."""
    part = matrices[:, :3, :3]
    gram = np.einsum("nji,njk->nik", part, part)   # i18n: einsum subscripts
    diagonal = np.abs(np.einsum("nii->ni", gram)).max(axis=1)
    off = np.abs(gram - np.einsum("nii->ni", gram)[:, :, None] * np.eye(3)).max(axis=(1, 2))
    return off <= TOLERANCE * np.maximum(diagonal, 1e-12)


def plan(context, system):
    """Everything Make Editable will make, checked: ``{"objects", "matrices", "layers", "index", "layers_spec",
    "parent": bool, "estimate"}``. Refuses before any change."""
    _check(context, system)
    layers = scatter_system._layers(system)
    found = evaluate(context, system)
    total = len(found["objects"])
    if not total:
        raise scatter_spec.refusal(NOTHING, code="UNSUPPORTED", system=system.name)
    if int(found["layers"].min()) < 0 or int(found["layers"].max()) >= len(layers):
        raise scatter_spec.refusal(UNTAGGED, code="UNSUPPORTED", system=system.name)
    for asset in {original_uid(obj): obj for obj in found["objects"]}.values():
        why = checks.not_copyable(asset)
        if why:
            raise scatter_spec.refusal(NOT_COPYABLE, code="UNSUPPORTED", asset=asset.name, why=why)
    world = np.array(system.matrix_world)
    placed = np.einsum("ij,njk->nik", world, found["matrices"])   # i18n: einsum subscripts
    parent = not bool(_representable(placed).all())
    if parent:   # Through an empty holding the system's matrix, each object keeps a plain transform.
        local = _representable(found["matrices"])
        if not local.all() or not _representable(world[None])[0]:
            bad = int(np.argmin(local)) if not local.all() else 0
            raise scatter_spec.refusal(SKEWED, code="UNSUPPORTED", asset=found["objects"][bad].name,
                                       system=system.name)
    return dict(found, layers_spec=layers, parent=parent,
                estimate=scatter_spec.estimate(total, len(context.scene.objects)))


def count(context, system):
    """``(objects, estimate)`` Make Editable would make for ``system``; refuses as it would (the card and the
    operator share ``plan``)."""
    made = plan(context, system)
    return len(made["objects"]), made["estimate"]


def ask(made):
    """The refusal that asks before a large conversion, with its measured estimate (``scatter_spec.ask``)."""
    return scatter_spec.ask(len(made["objects"]), made["estimate"])


def _copy_animation(asset, copy, actions):
    """The copy keeps every key and driver of its asset except those that place it; an action that keys placement
    as well as other things is copied once per asset without it (``actions``: asset name -> action)."""
    data = copy.animation_data
    if data is None:
        return
    for driver in list(data.drivers):
        if checks.places(driver.data_path):
            data.drivers.remove(driver)
    action = data.action
    if action is None or not checks.moves(action):
        return
    if all(checks.places(curve.data_path) for curve in checks.action_curves(action)):
        data.action = None
        return
    if asset.name not in actions:
        kept = action.copy()
        for layer in kept.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in [c for c in bag.fcurves if checks.places(c.data_path)]:
                        bag.fcurves.remove(curve)
        actions[asset.name] = kept
    slot = data.action_slot.identifier if data.action_slot is not None else None
    data.action = actions[asset.name]
    match = next((item for item in data.action.slots if item.identifier == slot), None)
    if match is not None:
        data.action_slot = match


def _vertices(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    try:
        mesh = evaluated.to_mesh()
    except RuntimeError:
        mesh = None
    if mesh is None:
        return np.array([tuple(corner) for corner in evaluated.bound_box])
    try:
        co = np.zeros(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, co)
        return co.reshape(-1, 3)
    finally:
        evaluated.to_mesh_clear()


def _verify(context, made, copies):
    """Every copy where its instance was, and one copy per asset vertex for vertex as its asset, after Blender
    evaluated them."""
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    expected = np.einsum("ij,njk->nik", made["world"], made["matrices"])   # i18n: einsum subscripts
    got = np.array([np.array(copy.matrix_world) for copy in copies])
    scale = np.maximum(1.0, np.abs(expected).max(axis=(1, 2)))
    off = np.abs(got - expected).max(axis=(1, 2)) / scale
    if len(off) and off.max() > TOLERANCE:
        bad = int(np.argmax(off))
        raise scatter_spec.refusal(MISMATCH, code="CHECK_FAILED", asset=made["objects"][bad].name,
                                   why=(PLACE_DIFFERS, {"amount": "%.3g" % off[bad]}))
    seen = set()
    for asset, copy in zip(made["objects"], copies):
        uid = original_uid(asset)
        if uid in seen:
            continue
        seen.add(uid)
        mine, theirs = _vertices(copy, depsgraph), _vertices(asset, depsgraph)
        size = max(1.0, float(np.abs(theirs).max()) if len(theirs) else 1.0)
        if mine.shape != theirs.shape or (len(mine) and np.abs(mine - theirs).max() > TOLERANCE * size):
            raise scatter_spec.refusal(MISMATCH, code="CHECK_FAILED", asset=asset.name, why=(SHAPE_DIFFERS, {}))


def realize(context, system, confirm=False):
    """Turn ``system``'s instances into objects; its receipt. Every refusal comes before anything changes (above
    ``ASK_ABOVE`` objects without ``confirm``, the estimate), and any failure afterwards undoes every change."""
    start = time.perf_counter()
    made = plan(context, system)
    total = len(made["objects"])
    # ``confirm``: True (the agent's confirm_large, any size), or the count the person was shown (the card's second
    # click), which a scatter grown since must ask again for.
    if total > scatter_spec.ASK_ABOVE and (confirm is False or confirm is None
                                            or (confirm is not True and total > int(confirm))):
        raise ask(made)
    layers = made["layers_spec"]
    seed = int(scatter_system.get_input(system, "Seed"))
    wind = scatter_wind.wind_of(system)
    # The copies replace what draws the scatter now (its wind when it draws it): they go where it is and take its
    # viewport and render switches, its drawing modifier's, and its eye in this view layer.
    drawn = wind if wind is not None and wind in scatter_wind.drawing(system) else system
    drawing_mod = scatter_wind.modifier(drawn) if drawn is wind else scatter_system.modifier(system)
    homes = list(drawn.users_collection) or [context.scene.collection]
    # What the objects' collection is linked under, as IDs (a scene for its embedded master collection), so Bring
    # Back tells these links from ones a person adds.
    masters = {sc.collection.session_uid: sc for sc in bpy.data.scenes}
    linked_under = [masters.get(home.session_uid, home) for home in homes]
    # Hidden where anything on its drawing path is off: the wind's object and modifier, and the scatter modifier
    # that makes the instances the wind sways (off in the viewport, it gives the wind nothing to draw there).
    source = scatter_system.modifier(system)
    shown_viewport = bool(drawn.hide_viewport) or not drawing_mod.show_viewport or not source.show_viewport
    shown_render = bool(drawn.hide_render) or not drawing_mod.show_render or not source.show_render
    shown_eye = bool(drawn.hide_get(view_layer=context.view_layer))
    before = {"system": _switches(system), "wind": _switches(wind) if wind else None}
    copies, collections, actions, holder = [], [], {}, None
    try:
        parent = bpy.data.collections.new(COLLECTION % system.name)
        collections.append(parent)
        for home in homes:   # Under every collection the system is in, so the objects show and render as it did.
            home.children.link(parent)
        if made["parent"]:
            holder = bpy.data.objects.new(HOLDER % system.name, None)
            parent.objects.link(holder)
            holder.matrix_world = system.matrix_world.copy()
        children = {}
        world = system.matrix_world
        # Every copy is made first, asset by asset in the order of their names. Blender keeps the file's objects
        # sorted by name and places a new one by walking back from the last, so a copy whose name sorts before
        # many objects costs a walk past all of them: copying two assets in turn, or the later-named asset first,
        # grew to 22 s for 75,000 copies; in name order each copy lands at the end (4 s; build VM). Each is then set
        # up and linked, in the instances' order.
        copies = [None] * len(made["objects"])
        names = [asset.name for asset in made["objects"]]
        for slot in sorted(range(len(copies)), key=lambda i: (names[i].casefold(), names[i])):
            copies[slot] = made["objects"][slot].copy()   # Linked duplicate: mesh and materials shared, not copied.
        for asset, copy, matrix, layer, index in zip(made["objects"], copies, made["matrices"], made["layers"],
                                                     made["index"]):
            layer = int(layer)
            if layer not in children:
                child = bpy.data.collections.new(LAYER_COLLECTION % (system.name, layers[layer]["name"]))
                collections.append(child)
                parent.children.link(child)
                children[layer] = child
            copy.parent = None
            copy.constraints.clear()
            _copy_animation(asset, copy, actions)
            copy.delta_location, copy.delta_scale = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
            copy.delta_rotation_euler, copy.delta_rotation_quaternion = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0)
            # As the system showed before Make Editable (or before wind hid it): a scatter kept out of renders
            # makes objects kept out of renders.
            copy.hide_viewport, copy.hide_render, copy.hide_select = shown_viewport, shown_render, False
            local = Matrix(matrix.tolist())
            if holder is not None:
                copy.parent = holder
                copy.matrix_parent_inverse.identity()
                copy.matrix_basis = local
            else:
                copy.matrix_world = world @ local
            copy[SOURCE["system"]] = system
            copy[SOURCE["layer"]] = layers[layer]["name"]
            copy[SOURCE["asset"]] = asset
            copy[SOURCE["seed"]] = seed
            copy[SOURCE["index"]] = int(index)
        for copy, layer in zip(copies, made["layers"]):
            children[int(layer)].objects.link(copy)
        if shown_eye:
            context.view_layer.update()
            for copy in copies:
                copy.hide_set(True, view_layer=context.view_layer)
        made["world"] = np.array(world)
        _verify(context, made, copies)
        system[MADE] = {str(number): copy for number, copy in enumerate(copies)}
        system[EDITABLE] = {"collection": parent, "before": json.dumps(before),
                            "homes": {str(n): h for n, h in enumerate(linked_under)},
                            "collections": {str(n): c for n, c in enumerate(collections)},
                            "actions": {str(n): a for n, a in enumerate(actions.values())},
                            **({"holder": holder} if holder is not None else {})}
        for obj in (system, wind):
            if obj is None:
                continue
            obj.hide_viewport = obj.hide_render = True
            for mod in obj.modifiers:
                if mod.type == "NODES":
                    mod.show_viewport = mod.show_render = False
    except Exception:
        for key in (EDITABLE, MADE):
            if key in system:
                del system[key]
        _put_back(system, before["system"])
        _put_back(wind, before["wind"])
        _remove(copies, collections, holder, list(actions.values()), linked_under)
        raise
    counts = np.bincount(made["layers"], minlength=len(layers))
    return {"system": system.name, "collection": parent.name, "objects": len(copies),
            "layers": [{"name": layer["name"], "objects": int(count)} for layer, count in zip(layers, counts)],
            "parent": holder.name if holder is not None else None,
            "ms": round((time.perf_counter() - start) * 1e3, 1)}
