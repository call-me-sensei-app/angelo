# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rebuild Scatter: a system Angelo 2.1 built, placed again by today's builder (doc/angelo/scatter.rst, "The system";
``scatter_system.rebuild``).

Only a group 2.1 built is admitted: no version on the group, and 2.1's inputs (``LEGACY_INPUTS``) each once with its
kind. The objects come from the old group itself, never from names: each layer's assets are the Object Info nodes
joined, in the order 2.1 linked them (a multi-input lists its newest link first), into the Geometry to Instance its
Instance on Points draws, so each weight stays with its asset whatever the objects are called now; its distance
rule's objects are the Object Info nodes its Density Factor reads, carried into the new group as the objects
themselves. The walk follows each link once, and refuses an invalid link, a loop, a reader it does not know and a
deleted object. The saved layers are checked as a new scatter's are (``scatter_spec.check_layers``) before anything
is made; the builder removes its own group if it fails; a failure after the swap puts the old group back with every
input as it was. So a refusal or an error leaves the scene as it was. Refusals are templates (``scatter_spec.refusal``)
the interface shows in its language.
"""

import json
import math

import bpy
import numpy as np

from . import scatter_nodes, scatter_nodes_2_1, scatter_spec
from .ui_text import n_
from .rna_fields import property_declarations

LEGACY_INPUTS = tuple(("Surface|Density Scale|Seed|Cull Camera|Cull Viewport|Cull Render|"   # i18n: socket names
                       "Cull Distance|Cull Tan X|Cull Tan Y|Viewport Display|Proxy").split("|"))   # i18n: ditto
# 2.1's group interface, matched against the group and never shown.

NOT_SYSTEM = n_("{system} is not a scatter system")
NOT_ACTIVE = n_("{name} is not a scatter system; make one active or name it")
CURRENT = n_("{system} already places by today's rules; nothing to rebuild")
UNKNOWN = n_("{system}'s node group was not built by an Angelo this one can rebuild; scatter again")
SOCKET = n_("{system}'s input {input} was changed or removed; scatter again")
NO_LAYERS = n_("{system} has no saved layers to rebuild from; scatter again")
LAYOUT = n_("{system}'s node group was edited (layer {layer} is not as Angelo built it); scatter again")
EXTRA = n_("{system}'s node group was edited (layer {layer} reads objects it has no rule for); scatter again")
ASSET_GONE = n_("{system}'s layer {layer}: one of its assets is no longer in the file; scatter again")
RULE_GONE = n_("{system}'s layer {layer}: an object of its distance rule is no longer in the file; scatter again")
ASSET_COUNT = n_("{system}'s layer {layer}: its node group and its settings list different numbers of assets "
                 "({found} and {saved}); scatter again")
RULE_COUNT = n_("{system}'s layer {layer}: its node group and its distance rule list different numbers of objects "
                "({found} and {saved}); scatter again")
FAILED = n_("{system} could not be rebuilt ({error}); nothing was changed")
EDITED = n_("{system}'s node group was edited after Angelo 2.1 made it ({what}); scatter again")
SURFACE_GONE = n_("{system}'s surface is no longer in the file; scatter again")
SAVED_INVALID = n_("{system}'s saved layers are not valid ({why}); scatter again")
SHARED_ANIMATION = n_("{system}'s animation is shared with other objects; scatter again")
LINKED_ANIMATION = n_("{system}'s animation comes from a linked file; scatter again")
TWEAKING = n_("{system}'s animation is being edited in the NLA editor (tweak mode); finish that, then rebuild")
FLAT = n_("{system} is scaled to nothing along an axis, so the area it scatters on cannot be measured; give it a "
          "scale, then rebuild")
ANIMATED_GROUP = n_("its own animation")   # What of an edited group differs, as a reason.
TOO_MANY = n_("{system} would place about {count} instances on its surface as it is now (at most {limit}); "
              "scatter again at a lower density")
DRIVEN_GONE = n_("A driver reads {system}'s input {input}, which today's scatter no longer has; remove the driver "
                 "or scatter again")
HOLDER_PROPS = ("type", "attribute_name", "value")   # What a modifier input holds, in the order it is restored.
REFERENCE = "Angelo Scatter 2.1 reference"   # i18n: a temporary node group's name, never shown


def _refuse(template, **fields):
    return scatter_spec.refusal(template, code="VALIDATION", **fields)


def _enabled(node, name):
    return next((s for s in node.inputs if s.name == name and s.enabled), None)


def _source(socket, system, layer):
    """The one node feeding ``socket`` (None when unlinked); refuses an invalid, muted or doubled link."""
    links = list(socket.links)
    if not links:
        return None
    if len(links) > 1 or not links[0].is_valid or links[0].is_muted:
        raise _refuse(LAYOUT, system=system.name, layer=layer)
    return links[0].from_node


def _upstream(socket, system, layer):
    """Every node feeding ``socket``, each once (a loop ends where it began); refuses an invalid or muted link."""
    seen, out, todo = set(), [], list(socket.links)
    while todo:
        link = todo.pop()
        if not link.is_valid or link.is_muted:
            raise _refuse(LAYOUT, system=system.name, layer=layer)
        node = link.from_node
        if node.as_pointer() in seen:
            continue
        seen.add(node.as_pointer())
        out.append(node)
        todo.extend(link for socket in node.inputs for link in socket.links)
    return out


def _layer_nodes(group, index, system, layer):
    """Layer ``index``'s Instance on Points and Distribute Points on Faces, as 2.1 built them; refused otherwise."""
    def tags(node):
        name, value = node.inputs["Name"], _enabled(node, "Value")
        return not name.is_linked and name.default_value == scatter_nodes.LAYER_ATTRIBUTE and value is not None \
            and not value.is_linked and value.default_value == index
    stores = [node for node in group.nodes if node.bl_idname == "GeometryNodeStoreNamedAttribute" and tags(node)]
    if len(stores) != 1:
        raise _refuse(LAYOUT, system=system.name, layer=layer)
    placing = _source(stores[0].inputs["Geometry"], system, layer)
    if placing is None or placing.bl_idname != "GeometryNodeInstanceOnPoints":
        raise _refuse(LAYOUT, system=system.name, layer=layer)
    socket, seen = placing.inputs["Points"], set()
    while True:
        node = _source(socket, system, layer)
        if node is None or node.as_pointer() in seen:
            raise _refuse(LAYOUT, system=system.name, layer=layer)
        seen.add(node.as_pointer())
        if node.bl_idname == "GeometryNodeDistributePointsOnFaces":
            return placing, node
        if node.bl_idname != "GeometryNodeDeleteGeometry":
            raise _refuse(LAYOUT, system=system.name, layer=layer)
        socket = node.inputs["Geometry"]


def _object(info, gone, system, layer):
    obj = info.inputs["Object"].default_value
    if obj is None:
        raise _refuse(gone, system=system.name, layer=layer)
    return obj


def _assets(placing, saved, system, layer):
    """The layer's assets in their saved order: 2.1 joined one Object Info per asset, in order, into one Geometry to
    Instance (a multi-input lists its newest link first, so the order is the links' reversed)."""
    pieces = _source(placing.inputs["Instance"], system, layer)
    join = _source(pieces.inputs["Geometry"], system, layer) \
        if pieces is not None and pieces.bl_idname == "GeometryNodeGeometryToInstance" else None
    if join is None or join.bl_idname != "GeometryNodeJoinGeometry":
        raise _refuse(LAYOUT, system=system.name, layer=layer)
    links = list(reversed(join.inputs["Geometry"].links))
    infos = [link.from_node for link in links]
    if any(not link.is_valid or link.is_muted for link in links) or any(
            info.bl_idname != "GeometryNodeObjectInfo" or info.inputs["Object"].is_linked
            or info.inputs["As Instance"].is_linked or not info.inputs["As Instance"].default_value for info in infos):
        raise _refuse(LAYOUT, system=system.name, layer=layer)
    if len(infos) != len(saved):
        raise _refuse(ASSET_COUNT, system=system.name, layer=layer, found=len(infos), saved=len(saved))
    return [_object(info, ASSET_GONE, system, layer) for info in infos]


def _rule_objects(distribute, group, rule, system, layer):
    """The objects the layer's Density Factor reads (its distance rule's), the system's own Surface input aside."""
    surface_sockets = {node.outputs["Surface"].as_pointer() for node in group.nodes
                       if node.bl_idname == "NodeGroupInput" and "Surface" in node.outputs}
    readers = []
    made = {node.as_pointer(): i for i, node in enumerate(group.nodes)}   # 2.1 made the readers in the rule's order.
    for node in sorted(_upstream(distribute.inputs["Density Factor"], system, layer),
                       key=lambda node: made[node.as_pointer()]):
        if node.bl_idname not in {"GeometryNodeObjectInfo", "GeometryNodeCollectionInfo"}:
            continue
        socket = node.inputs[0]
        if socket.is_linked:
            if node.bl_idname == "GeometryNodeObjectInfo" and len(socket.links) == 1 \
                    and socket.links[0].from_socket.as_pointer() in surface_sockets:
                continue   # The surface itself (a relative height rule reads its range).
            raise _refuse(EXTRA, system=system.name, layer=layer)
        if node.bl_idname != "GeometryNodeObjectInfo":
            raise _refuse(EXTRA, system=system.name, layer=layer)
        readers.append(_object(node, RULE_GONE, system, layer))
    if rule is None:
        if readers:
            raise _refuse(EXTRA, system=system.name, layer=layer)
        return []
    if len(readers) != len(rule["objects"]):   # 2.1 made one reader per listed object, a repeated one included.
        raise _refuse(RULE_COUNT, system=system.name, layer=layer, found=len(readers), saved=len(rule["objects"]))
    return readers


def _holder_state(mod, identifier):
    """What the modifier's input ``identifier`` holds: its value, whether it reads an attribute and which."""
    holder = getattr(mod.properties.inputs, identifier, None)
    if holder is None:
        return None
    out = {}
    for name in HOLDER_PROPS:
        prop = property_declarations(holder.bl_rna).get(name)
        if prop is None or prop.is_readonly:
            continue
        value = getattr(holder, name)
        if prop.type == "ENUM" and value not in prop.enum_items.keys():
            continue   # No item holds it (a Geometry input's holder): nothing to put back.
        out[name] = tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    return out


def _set_holder(mod, identifier, state):
    holder = getattr(mod.properties.inputs, identifier, None)
    if holder is None or state is None:
        return
    for name in HOLDER_PROPS:
        if name in state:
            setattr(holder, name, state[name])


def _snapshot(mod):
    """Every input of the modifier's current group as it holds it, by identifier (a group swap can reset them)."""
    return {item.identifier: _holder_state(mod, item.identifier) for item in mod.node_group.interface.items_tree
            if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.socket_type != "NodeSocketGeometry"}


def _restore(mod, states):
    for identifier, state in states.items():
        _set_holder(mod, identifier, state)


def _identifiers(group):
    return {item.name: item.identifier for item in group.interface.items_tree
            if item.item_type == "SOCKET" and item.in_out == "INPUT"}


UI_PROPS = frozenset(("rna_type name label location location_absolute width height dimensions color color_tag "
                      "use_custom_color select show_options show_preview hide show_texture parent "
                      "warning_propagation").split())   # i18n: RNA names; where a node sits and how it looks


def _plain(value):
    """A setting as a comparable value: an ID by identity, a vector or matrix as nested tuples."""
    if isinstance(value, bpy.types.ID):
        return ("ID", value.as_pointer())
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(_plain(item) for item in value)
    return value


def _settings(struct, skip=UI_PROPS):
    """Every editable setting of an RNA struct (a node, an interface socket) that changes what it computes."""
    out = []
    for prop in struct.bl_rna.properties:
        if prop.identifier in skip or prop.identifier.startswith("bl_") or prop.type == "COLLECTION" \
                or (prop.is_readonly and prop.type != "POINTER"):
            continue
        out.append((prop.identifier, _plain(getattr(struct, prop.identifier, None))))
    return out


def _canonical(group):
    """What a group computes, without where its nodes sit or what they are called (Blender names new nodes in the
    interface language), as three flat lists of comparable entries: the interface (each item, then each of its
    settings), the nodes in the order they were made (each node's kind and mute state, then each setting, then each
    unlinked input's value) and the links (a multi-input's in its order)."""
    interface = []
    for i, item in enumerate(group.interface.items_tree):
        interface.append((i, item.item_type, getattr(item, "in_out", None), getattr(item, "name", None),
                          getattr(item, "socket_type", None)))
        interface.extend((i,) + entry for entry in _settings(item, UI_PROPS | {"identifier", "description"}))
    index = {node.as_pointer(): i for i, node in enumerate(group.nodes)}
    nodes = []
    for i, node in enumerate(group.nodes):
        nodes.append((i, node.bl_idname, node.mute))
        nodes.extend((i,) + entry for entry in _settings(node))
        nodes.extend((i, socket.identifier, _plain(getattr(socket, "default_value", None)))
                     for socket in node.inputs if socket.enabled and not socket.is_linked)
    links = sorted((index[link.from_node.as_pointer()], link.from_socket.identifier,
                    index[link.to_node.as_pointer()], link.to_socket.identifier, order, link.is_muted)
                   for node in group.nodes for socket in node.inputs for order, link in enumerate(socket.links))
    return interface, nodes, links


def _baked(wanted, other):
    """Positions where two references built for different asset sizes differ: the numbers 2.1 baked from each
    layer's size (its spacing), which the comparison leaves out."""
    return [{i for i, (a, b) in enumerate(zip(x, y)) if a != b} for x, y in zip(wanted, other)]


def _masked(canonical, baked):
    """``canonical`` with the baked positions blanked, every part as long as before."""
    return tuple([None if i in marks else entry for i, entry in enumerate(part)]
                 for part, marks in zip(canonical, baked))


PARTS = (n_("its inputs"), n_("its nodes"), n_("its links"))   # What of an edited group differs, as a reason.


def _first_difference(found, wanted):
    for part, (a, b) in zip(PARTS, zip(found, wanted)):
        if a != b:
            return (part, {})
    return None


def _strips(strips):
    """Every strip, the strips inside meta strips included."""
    for strip in strips:
        yield strip
        yield from _strips(strip.strips)


def _animation_curves(system):
    """The system's own F-curves and drivers that may address its modifier's inputs: ``[(owner, curve)]``, the
    owner being the collection the curve sits in (for removal). Actions in NLA meta strips included."""
    data = system.animation_data
    if data is None:
        return []
    out = [(data.drivers, curve) for curve in data.drivers]
    actions = [data.action] + [strip.action for track in data.nla_tracks for strip in _strips(track.strips)]
    for action in {id(a): a for a in actions if a is not None}.values():
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    out.extend((bag.fcurves, curve) for curve in bag.fcurves)
    return out


def _driver_targets(system):
    """Every driver variable target, on any ID, that reads a property of ``system`` by path (Blender counts each as
    a use of the system, so ``user_map`` finds their owners; an owner's embedded node tree is searched too)."""
    owners = set(bpy.data.user_map(subset=[system]).get(system, ())) | {system}
    out = []
    for owner in owners:
        for holder in (owner, getattr(owner, "node_tree", None)):
            data = getattr(holder, "animation_data", None)
            for curve in (data.drivers if data is not None else ()):
                for variable in curve.driver.variables:
                    out.extend(target for target in variable.targets
                               if target.id == system and target.data_path)
    return out


def _input_path(path, mod_name):
    """``(prefix, identifier, rest)`` when ``path`` addresses one of the named modifier's inputs, else None."""
    for quote in ('"', "'"):
        prefix = "modifiers[%s%s%s].properties.inputs." % (quote, mod_name, quote)   # i18n: an RNA path
        if path.startswith(prefix):
            identifier, dot, rest = path[len(prefix):].partition(".")
            return prefix, identifier, dot + rest
    return None


def plan(system):
    """Everything Rebuild needs, checked, with nothing changed: ``{"group", "layers" (as saved, current names),
    "build" (layers for the builder, rule objects as objects), "assets", "values"}``."""
    from . import scatter_system
    mod = scatter_system.modifier(system)
    if mod is None:
        raise _refuse(NOT_SYSTEM, system=system.name)
    group = mod.node_group
    if scatter_nodes.VERSION_PROPERTY in group:
        version = group[scatter_nodes.VERSION_PROPERTY]
        raise _refuse(CURRENT if version == scatter_nodes.VERSION else UNKNOWN, system=system.name)
    sockets = {}
    for item in group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT":
            sockets.setdefault(item.name, []).append(item)
    for name in LEGACY_INPUTS:
        found = sockets.get(name, [])
        if len(found) != 1 or found[0].socket_type != scatter_nodes_2_1.INPUTS[name][0]:
            raise _refuse(SOCKET, system=system.name, input=name)
    old_ids = _identifiers(group)
    names = {identifier: name for name, identifier in old_ids.items()}
    for target in _driver_targets(system):   # It would read whatever input takes that identifier next.
        found = _input_path(target.data_path, mod.name)
        if found is not None and names.get(found[1]) in LEGACY_INPUTS and names[found[1]] not in scatter_nodes.INPUTS:
            raise _refuse(DRIVEN_GONE, system=system.name, input=names[found[1]])
    for _owner, curve in _animation_curves(system):   # Linked data cannot be re-pathed or removed.
        action = getattr(curve, "id_data", None)
        if _input_path(curve.data_path, mod.name) is not None and action is not None \
                and (action.library is not None or action.override_library is not None):
            raise _refuse(LINKED_ANIMATION, system=system.name)
    states = {name: _holder_state(mod, old_ids[name]) for name in LEGACY_INPUTS}
    values = {name: scatter_system.get_input(system, name) for name in LEGACY_INPUTS}
    surface = values["Surface"]
    if surface is None or surface.type != "MESH":
        raise _refuse(SURFACE_GONE, system=system.name)
    data = system.animation_data
    if data is not None and data.use_tweak_mode:   # The action under edit is not where its strip says.
        raise _refuse(TWEAKING, system=system.name)
    actions = [] if data is None else [data.action] + [strip.action for track in data.nla_tracks
                                                       for strip in _strips(track.strips)]
    if any(action is not None and action.users - int(action.use_fake_user) > 1 for action in actions):
        raise _refuse(SHARED_ANIMATION, system=system.name)   # Renaming its paths would retarget other objects'.
    try:
        saved = json.loads(system.get(scatter_system.LAYERS_PROPERTY, "[]"))
    except (TypeError, ValueError):
        raise _refuse(NO_LAYERS, system=system.name) from None
    if not isinstance(saved, list) or not saved:
        raise _refuse(NO_LAYERS, system=system.name)
    try:
        layers = scatter_spec.check_layers(saved)   # As a new scatter's: weights, seeds and streams.
    except scatter_spec.ScatterError as error:
        if error.display is not None:
            raise
        raise _refuse(SAVED_INVALID, system=system.name, why=str(error)) from None
    group_data = group.animation_data   # 2.1 never animated its group: keys or drivers in it are the person's.
    if group_data is not None and (group_data.action is not None or len(group_data.drivers)
                                   or len(group_data.nla_tracks)):
        raise _refuse(EDITED, system=system.name, what=(ANIMATED_GROUP, {}))
    from . import scatter_bounds, scatter_ui
    # Measured where its points are placed: the surface relative to the system. Only a transform that cannot be
    # inverted, or an area that comes out unmeasurable, is flat (a system and surface scaled down together are not).
    try:
        area = scatter_bounds.surface_area(surface, space=system.matrix_world)
    except np.linalg.LinAlgError:
        area = float("nan")
    if not math.isfinite(area):
        raise _refuse(FLAT, system=system.name)
    count = int(sum(layer["density"] for layer in layers) * area)   # Candidates: full density, as the distributor.
    if count > scatter_ui.MAX_ESTIMATE:   # The same cap as a new scatter's, on the surface as it evaluates now.
        raise _refuse(TOO_MANY, system=system.name, count=count, limit=scatter_ui.MAX_ESTIMATE)
    build, assets = [], []
    for index, layer in enumerate(layers):
        placing, distribute = _layer_nodes(group, index, system, layer["name"])
        objects = _assets(placing, layer["assets"], system, layer["name"])
        rule = layer["rules"].get("distance")
        targets = _rule_objects(distribute, group, rule, system, layer["name"])
        for asset, obj in zip(layer["assets"], objects):   # The saved layers take the objects' current names.
            asset["object_name" if "object_name" in asset else "object"] = obj.name
        built = json.loads(json.dumps(layer))
        if rule is not None:
            rule["objects"] = [obj.name for obj in targets]
            built["rules"]["distance"]["objects"] = targets   # The objects themselves into the new group.
        build.append(built)
        assets.append(objects)
    # The group must be exactly what 2.1's builder makes for these layers and objects: anything edited (a subgroup,
    # a rewired link, a reordered input, an added socket) would be lost by rebuilding, so it is refused.
    # Two references for different sizes tell which numbers 2.1 baked from each layer's size; every other value,
    # setting, mute state, interface setting and link must be as 2.1 made it.
    references = []
    try:
        for size in (1.0, 2.0):
            references.append(scatter_nodes_2_1.build(build, assets, [size] * len(build), name=REFERENCE))
        wanted, other = (_canonical(reference) for reference in references)
        baked = _baked(wanted, other)
        what = _first_difference(_masked(_canonical(group), baked), _masked(wanted, baked))
    finally:
        for reference in references:
            bpy.data.node_groups.remove(reference)
    if what is not None:
        raise _refuse(EDITED, system=system.name, what=what)
    return {"group": group, "layers": layers, "build": build, "assets": assets, "values": values,
            "states": states, "old_ids": old_ids}


def rebuild(context, system):
    """Rebuild ``system`` from its own layers and its group's own objects with today's builder, keeping every input's
    value, in one change that is whole or none."""
    from . import scatter_bounds, scatter_system
    planned = plan(system)
    layers, assets, old = planned["layers"], planned["assets"], planned["group"]
    mod = scatter_system.modifier(system)
    before = _snapshot(mod)
    with scatter_bounds.cached():
        slopes = scatter_system.layer_slopes(planned["values"]["Surface"], layers, system)
        radii = [scatter_system.asset_radius(objects, layer, slope)
                 for objects, layer, slope in zip(assets, layers, slopes)]
        extents = [scatter_system.asset_extent(objects, layer) for objects, layer in zip(assets, layers)]
    candidate = None
    try:
        candidate = scatter_nodes.build(planned["build"], assets, radii, name=scatter_nodes.GROUP_NAME,
                                        extents=extents, render_open=scatter_system.render_open(assets))
        # (``build`` removes its own group if it fails.)
        mod.node_group = candidate
        new_ids = _identifiers(candidate)
        for name, state in planned["states"].items():   # Value, attribute mode and name, by socket name.
            if name in new_ids:
                _set_holder(mod, new_ids[name], state)
        # Keys, drivers and driver variables on the inputs follow them by name (on any ID, in any NLA strip); keys
        # and drivers of inputs today's group no longer has go (``plan`` refused variables reading those).
        names = {identifier: name for name, identifier in planned["old_ids"].items()}
        moved, dropped = [], []
        for owner, curve in _animation_curves(system):
            found = _input_path(curve.data_path, mod.name)
            name = names.get(found[1]) if found is not None else None
            if name in new_ids:
                moved.append((curve, curve.data_path))
                curve.data_path = found[0] + new_ids[name] + found[2]
            elif name is not None:
                dropped.append((owner, curve))
        for target in _driver_targets(system):
            found = _input_path(target.data_path, mod.name)
            name = names.get(found[1]) if found is not None else None
            if name in new_ids:
                moved.append((target, target.data_path))
                target.data_path = found[0] + new_ids[name] + found[2]
        for owner, curve in dropped:   # Last: nothing after it can fail (``plan`` refused linked animation).
            owner.remove(curve)
    except Exception as error:
        for item, path in reversed(locals().get("moved", [])):
            item.data_path = path
        if mod.node_group != old:
            mod.node_group = old
            _restore(mod, before)
        if candidate is not None and candidate.users == 0:
            bpy.data.node_groups.remove(candidate)
        system.update_tag()
        if isinstance(error, scatter_spec.ScatterError):
            raise
        raise _refuse(FAILED, system=system.name, error=str(error)) from error
    system[scatter_system.LAYERS_PROPERTY] = json.dumps(layers)
    if old.users == 0:
        bpy.data.node_groups.remove(old)
    return {"object": system.name, "layers": [layer["name"] for layer in layers]}
