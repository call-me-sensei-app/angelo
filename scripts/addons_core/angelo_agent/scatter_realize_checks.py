# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a render would place a scatter's instances where the viewport does (``scatter_realize``; doc/angelo/
scatter.rst, "Make Editable").

Make Editable freezes the placement it reads from the viewport, with the system's own viewport-only inputs set
aside, so it first proves nothing that places the instances evaluates differently in renders, from Blender's own data
so it holds for any modifier or node group:

* the system: its modifier on in renders, and every Is Viewport read in its group one Angelo built
  (``scatter_nodes.VIEWPORT_LABEL``: the display share, Proxy and culling switches its inputs set aside);
* every object placement depends on, followed through the whole chain: the surface, every object the system's group
  reads besides its assets, and every object or collection their modifiers and Geometry Nodes read in turn. On each:
  no modifier on in only the viewport or only renders, no modifier setting with a render twin that differs (every RNA
  pair named ``render_X``/``X`` or ``viewport_X``/``X``: Subdivision's levels, Ocean's resolution), no Geometry Nodes
  reading Is Viewport;
* the scene's Simplify subdivision when any of them subdivides.

Each reason is a ``(template, fields)`` pair (``scatter_spec.refusal`` shows it in the interface language).
"""

from . import scatter_nodes
from .id_session import original_uid
from .ui_text import n_

VIEWPORT_NODE = "GeometryNodeIsViewport"
SUBDIVIDING = frozenset({"SUBSURF", "MULTIRES"})
READERS = frozenset({"GeometryNodeObjectInfo", "GeometryNodeCollectionInfo"})

SYSTEM_OFF = n_("the scatter is off in renders")
SYSTEM_READS = n_("its node group reads Is Viewport where Angelo did not build it")
ON_RENDER_ONLY = n_("{modifier} is on in renders only")
ON_VIEWPORT_ONLY = n_("{modifier} is on in the viewport only")
SETTING_DIFFERS = n_("{modifier}'s {setting} is {viewport} in the viewport and {render} in renders")
NODES_READ = n_("{modifier}'s Geometry Nodes read Is Viewport")
SIMPLIFY = n_("Simplify's Max Subdivision is {viewport} in the viewport and {render} in renders")


def nodes(tree, seen=None):
    """Every node of ``tree`` and of the groups it uses, once each."""
    seen = set() if seen is None else seen
    if tree is None or (uid := original_uid(tree)) in seen:
        return
    seen.add(uid)
    for node in tree.nodes:
        yield node
        if getattr(node, "node_tree", None) is not None:
            yield from nodes(node.node_tree, seen)


def _twins(mod):
    names = {prop.identifier for prop in mod.bl_rna.properties}
    for name in sorted(names):
        for prefix in ("render_", "viewport_"):
            twin = name[len(prefix):]
            if name.startswith(prefix) and twin in names and getattr(mod, name) != getattr(mod, twin):
                viewport, render = (getattr(mod, twin), getattr(mod, name)) if prefix == "render_" else \
                    (getattr(mod, name), getattr(mod, twin))
                return (SETTING_DIFFERS, {"modifier": mod.name, "setting": twin, "viewport": str(viewport),
                                          "render": str(render)})
    return None


def modifier_split(mod):
    """Why one modifier may evaluate differently in renders than in the viewport (a reason), or None."""
    if mod.show_viewport != mod.show_render:
        return ((ON_RENDER_ONLY if mod.show_render else ON_VIEWPORT_ONLY), {"modifier": mod.name})
    if not mod.show_render:
        return None
    why = _twins(mod)
    if why:
        return why
    if mod.type == "NODES" and any(node.bl_idname == VIEWPORT_NODE for node in nodes(mod.node_group)):
        return (NODES_READ, {"modifier": mod.name})
    return None


def render_split(obj):
    """Why ``obj`` may evaluate differently in renders than in the viewport (a reason), or None."""
    for mod in obj.modifiers:
        why = modifier_split(mod)
        if why:
            return why
    return None


def _read(value, out):
    import bpy
    if isinstance(value, bpy.types.Object):
        out.append(value)
    elif isinstance(value, bpy.types.Collection):
        out.extend(value.all_objects)


def _reads(obj, drawn_only_slots=False):
    """The objects ``obj``'s modifiers read to place things: every Object or Collection setting, Geometry Nodes
    inputs and the objects and collections set in their nodes, except an Object Info that only instances its object
    (that object is drawn, not placed by; one an asset is also read by elsewhere, as a distance rule's target, still
    counts). Only the scatter's own asset slots are exempt (``drawn_only_slots``, in the scatter's own modifier): an
    object another modifier's or object's nodes instance (a surface's, say) can be realized and place things, so it
    counts."""
    from . import scatter_system
    own = scatter_system.modifier(obj) if drawn_only_slots else None
    out = []
    for mod in obj.modifiers:
        if not (mod.show_viewport or mod.show_render):
            continue
        for prop in mod.bl_rna.properties:
            fixed = getattr(prop, "fixed_type", None)
            if prop.type == "POINTER" and fixed is not None and fixed.identifier in {"Object", "Collection"}:
                _read(getattr(mod, prop.identifier), out)
        if mod.type == "NODES" and mod.node_group is not None:
            inputs = mod.properties.inputs   # Blender 5.3 keeps a modifier input's value here, by identifier.
            for item in mod.node_group.interface.items_tree:
                if item.item_type == "SOCKET" and item.in_out == "INPUT" and \
                        item.socket_type in {"NodeSocketObject", "NodeSocketCollection"}:
                    value = getattr(inputs, item.identifier, None)
                    _read(getattr(value, "value", None), out)
            for node in nodes(mod.node_group):
                if node.bl_idname in READERS and not (mod == own and _instances_only(node)):
                    for socket in node.inputs:
                        if not socket.is_linked:
                            _read(getattr(socket, "default_value", None), out)
    return out


def _instances_only(node):
    """An Object Info that hands its object over as an instance (Angelo's asset slots): it draws, it does not place."""
    if node.bl_idname != "GeometryNodeObjectInfo":
        return False
    flag = node.inputs.get("As Instance")
    return flag is not None and not flag.is_linked and bool(flag.default_value)


def chain(start):
    """``start`` and every object it reads, through every level, once each."""
    seen, out, todo = set(), [], list(start)
    while todo:
        obj = todo.pop()
        if obj is None or obj.session_uid in seen:
            continue
        seen.add(obj.session_uid)
        out.append(obj)
        todo.extend(_reads(obj))
    return out


def assets_of(group):
    """The objects ``group`` instances (Object Info As Instance): they are drawn, not placed by."""
    return [node.inputs["Object"].default_value for node in nodes(group)
            if node.bl_idname == "GeometryNodeObjectInfo" and not node.inputs["Object"].is_linked
            and not node.inputs["As Instance"].is_linked and node.inputs["As Instance"].default_value
            and node.inputs["Object"].default_value is not None]


def placement_split(system, scene, surface):
    """``(object name, reason)`` when a render could place ``system``'s instances elsewhere than the viewport, else
    None."""
    from . import scatter_system
    mod = scatter_system.modifier(system)
    if not mod.show_render:
        return system.name, (SYSTEM_OFF, {})
    group = mod.node_group
    if any(node.bl_idname == VIEWPORT_NODE and node.label != scatter_nodes.VIEWPORT_LABEL for node in nodes(group)):
        return system.name, (SYSTEM_READS, {})
    for other in system.modifiers:   # The rest of its stack: a modifier there can move the instances in renders.
        why = modifier_split(other) if other != mod else None
        if why:
            return system.name, why
    readers = [obj for obj in _reads(system, drawn_only_slots=True) if obj != system]   # Assets only drawn aside.
    objects = chain(([surface] if surface is not None else []) + readers)
    for obj in objects:
        why = render_split(obj)
        if why:
            return obj.name, why
    render = scene.render
    if render.use_simplify and render.simplify_subdivision != render.simplify_subdivision_render \
            and any(mod.type in SUBDIVIDING and mod.show_render for obj in objects for mod in obj.modifiers):
        return scene.name, (SIMPLIFY, {"viewport": str(render.simplify_subdivision),
                                       "render": str(render.simplify_subdivision_render)})
    return None


# -- whether a linked duplicate of an asset shows what its instance shows ---------------------------------------
# An instance draws the asset's evaluated geometry in the asset's own space and ignores everything that places the
# asset (its transform, parent, constraints and their keys and drivers), which the copies drop. A copy matches unless
# the asset's geometry depends on where the asset is.
TRANSFORMS = frozenset({"location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "rotation_mode",
                        "scale", "delta_location", "delta_rotation_euler", "delta_rotation_quaternion",
                        "delta_scale", "matrix_world", "matrix_local", "matrix_basis", "matrix_parent_inverse",
                        "parent", "parent_type", "parent_bone", "constraints"})
PLACING_VARIABLES = frozenset({"TRANSFORMS", "LOC_DIFF", "ROTATION_DIFF"})

CHILDREN = n_("it instances its children on its vertices or faces")
READS_OTHER = n_("{modifier} reads {other}")
WORLD_COORDINATES = n_("{modifier} uses world coordinates")
NODES_PLACE = n_("{modifier}'s Geometry Nodes read where the object is")
DRIVER_PLACE = n_("a driver of {path} reads where the object is")
NLA_MOVES = n_("its NLA strips move it")


def places(path):
    """Whether an animation path sets where an object is (its transform, parent or constraints)."""
    head = path.split("[", 1)[0].split(".", 1)[0]
    return head in TRANSFORMS


def action_curves(action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves


def moves(action):
    """Whether ``action`` keys anything that places an object (any slot)."""
    return any(places(curve.data_path) for curve in action_curves(action))


def _strips(strips):
    for strip in strips:
        yield strip
        yield from _strips(strip.strips)   # A meta-strip holds strips of its own.


def _nla_moves(asset):
    data = asset.animation_data
    return any(strip.action is not None and moves(strip.action)
               for track in (data.nla_tracks if data is not None else ()) for strip in _strips(track.strips))


def _driver_places(asset):
    """The path of a geometry driver that reads where ``asset`` itself is, else None (the copy would read itself).
    A driver that may read its own object through Use Self (``self.location`` in its expression) counts as reading
    where it is: nothing short of running it tells what it reads."""
    data = asset.animation_data
    for curve in (data.drivers if data is not None else ()):
        if places(curve.data_path):
            continue   # Dropped from the copies with the other placing channels.
        if curve.driver.use_self:
            return curve.data_path
        for variable in curve.driver.variables:
            for target in variable.targets:
                if target.id != asset:
                    continue
                if variable.type in PLACING_VARIABLES or (variable.type == "SINGLE_PROP" and places(target.data_path)):
                    return curve.data_path
    return None


def _modifier_reads(mod):
    if mod.type == "NODES":
        for node in nodes(mod.node_group):
            if node.bl_idname == "GeometryNodeSelfObject" or (
                    node.bl_idname in READERS and getattr(node, "transform_space", "ORIGINAL") == "RELATIVE"):
                return (NODES_PLACE, {"modifier": mod.name})
        return None
    for prop in mod.bl_rna.properties:
        fixed = getattr(prop, "fixed_type", None)
        if prop.type == "POINTER" and fixed is not None and fixed.identifier in {"Object", "Collection"}:
            other = getattr(mod, prop.identifier)
            if other is not None:
                return (READS_OTHER, {"modifier": mod.name, "other": other.name})
    if getattr(mod, "texture_coords", None) == "GLOBAL":
        return (WORLD_COORDINATES, {"modifier": mod.name})
    return None


def not_copyable(asset):
    """Why a linked duplicate of ``asset`` would not show what its instance shows (a reason), or None."""
    if asset.instance_type in {"VERTS", "FACES"}:
        return (CHILDREN, {})
    for mod in asset.modifiers:
        if mod.show_viewport or mod.show_render:
            why = _modifier_reads(mod)
            if why:
                return why
    path = _driver_places(asset)
    if path is not None:
        return (DRIVER_PLACE, {"path": path})
    if _nla_moves(asset):
        return (NLA_MOVES, {})
    return None
