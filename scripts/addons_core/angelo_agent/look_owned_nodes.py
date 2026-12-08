# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's own compositor node: what on it the look made, so Take Off and reapplying touch only that
(``look_owned`` for the rules and fingerprints; doc/angelo/camera_look.rst, "What the look owns")."""

import json
import re

import bpy

from . import look_autofocus_anim, look_owned

# -- its compositor node ------------------------------------------------------------------------------------------
# The node's input drivers as the look makes them: expression -> its variable's name and the camera data path it reads.
INPUT_DRIVERS = {"lens": ("lens", "lens"), "sensor": ("sensor", "sensor_width"), "frame": (None, None)}


def node_prefix(node):
    return 'nodes["%s"]' % bpy.utils.escape_identifier(node.name)


INDEXED = re.compile(r"nodes\[\s*[+-]?\d")   # A node by index, as Blender's path parser reads one (atoi).


LOOK_INPUTS = {"lens": "Focal Length", "sensor": "Sensor Width", "frame": "Frame"}   # Its drivers' sockets.


def _socket_path(node, name):
    socket = node.inputs.get(name)
    return socket.path_from_id("default_value") if socket is not None else None


def on_input(curve, node):
    """Whether a driver drives one of the look node's own input sockets (Focal Length, Sensor Width or Frame:
    exactly that socket's value), not another socket or setting of the node."""
    paths = {_socket_path(node, name) for name in LOOK_INPUTS.values()} - {None}
    return curve.data_path in paths and curve.array_index == 0


def _legacy_input(curve, data, node):
    """A node input driver 2.2.0 made: on its own socket, and in every stored setting the driver 2.2.0 made there
    (compared with one made now the same way on a scratch camera reading the look's camera data; ``data`` None: the
    look's camera data is gone, and so is the driver's target)."""
    driver = curve.driver
    form = INPUT_DRIVERS.get(driver.expression)
    if form is None or curve.data_path != _socket_path(node, LOOK_INPUTS[driver.expression]) \
            or curve.array_index != 0:
        return False
    scratch = bpy.data.cameras.new("Angelo Look Reference")
    try:
        made = scratch.driver_add("lens")   # look_system._drive, as 2.2.0 made it.
        made.driver.type = "SCRIPTED"
        name, path = form
        if name is not None:
            var = made.driver.variables.new()
            var.name, var.type = name, "SINGLE_PROP"
            var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = "CAMERA", data, path
        made.driver.expression = driver.expression
        roles = look_owned.breathing_roles(data, None)
        return look_owned.same_print(look_owned.fingerprint(made, roles), look_owned.fingerprint(curve, roles))
    finally:
        bpy.data.cameras.remove(scratch)


def legacy_camera_data(node):
    """The camera data a legacy look's ``node`` reads: the target of its Focal Length driver's one variable (the look
    made it read the camera it was applied to, ``look_system._drive``), and of its Sensor Width driver when it has one
    (they must agree). Returns (found, data): found False when the node carries no such driver or its drivers read
    different data; data None when that camera data is gone (its camera deleted and the file saved)."""
    animation = node.id_data.animation_data
    found = []
    for key in ("lens", "sensor"):
        path = _socket_path(node, LOOK_INPUTS[key])
        curve = animation.drivers.find(path) if animation is not None and path else None
        if curve is None:
            if key == "lens":
                return False, None
            continue   # A vertical fit: Sensor Width is a fixed value.
        variables = curve.driver.variables
        if curve.driver.expression != key or len(variables) != 1 or variables[0].type != "SINGLE_PROP":
            return False, None
        target = variables[0].targets[0]
        if target.id_type != "CAMERA" or target.data_path != INPUT_DRIVERS[key][1]:
            return False, None
        found.append(target.id)
    return (True, found[0]) if all(d == found[0] for d in found) else (False, None)


def judged(group, state, node, data):
    """The camera data to judge a look's ``node`` by (``customized``): the look's own camera data ``data``; for a
    legacy look (no token), the camera data its own camera drivers read when they agree, so the look's untouched node
    is recognised wherever its camera went (renamed, another camera given, deleted). Judging only: which camera Take
    Off writes stays the given camera carrying the recorded name in the scene, as before. An emptied driver target
    while the recorded camera is still in the scene is judged against that camera (the person's edit)."""
    if state.get("owner") or node is None:
        return data
    found, read = legacy_camera_data(node)
    named = bpy.data.objects.get(state.get("camera") or "")
    scenes = [s for s in bpy.data.scenes if s.compositing_node_group == group]
    if found and read is None and named is not None and named.type == "CAMERA" \
            and any(s.objects.get(named.name) == named for s in scenes):
        return named.data
    if data is not None and found and read != data:
        return data   # The camera given (the recorded one) and the node read different data: the person's edit.
    return read if found else data


def wiring(node):
    """Every link on the look's node: each socket's links with the node and socket at the other end (by identifier)
    and their mute state."""
    def links(socket, inward):
        return sorted([(l.from_node if inward else l.to_node).angelo_identifier,
                       (l.from_socket if inward else l.to_socket).identifier, l.is_muted] for l in socket.links)
    def value(socket):
        found = getattr(socket, "default_value", None)
        return list(found) if hasattr(found, "__len__") and not isinstance(found, str) else found
    animation = node.id_data.animation_data
    driven = {curve.data_path for curve in animation.drivers} if animation is not None else set()
    return {"in": {s.identifier: links(s, True) for s in node.inputs if s.is_linked},
            "out": {s.identifier: links(s, False) for s in node.outputs if s.is_linked},
            "values": {s.identifier: value(s) for s in node.inputs   # Undriven values (Sensor Width, say).
                       if not s.is_linked and s.path_from_id("default_value") not in driven},
            "settings": json.loads(json.dumps(look_owned._rna_values(node, skip={"location", "select", "name"}),
                                              default=str)),
            "props": look_owned._props(node),   # Its custom properties (the look's own mark aside).
            "parent": node.parent.name if node.parent is not None else None}   # A frame of the person's.


def _legacy_graph(tree, state):
    """Which builder an unmarked look group is exactly what a look built for its record's stages with: "current" (an
    earlier 2.2.0 build's, as before this fix) or "2.1.0" (``look_nodes_2_1``, a different grain and film grade);
    None for a group the person edited (theirs)."""
    from . import look_nodes
    stages = state.get("stages")   # The resolved stages it built from (look_spec.resolve).
    if tree is None or not isinstance(stages, dict) or not stages:
        return None
    try:
        reference = look_nodes.build(stages, "reference")
    except (KeyError, TypeError, ValueError):
        reference = None
    if reference is not None:
        try:
            if look_owned.tree_print(reference) == look_owned.tree_print(tree):
                return "current"
        finally:
            bpy.data.node_groups.remove(reference)
    return "2.1.0" if _built_by_2_1(tree, stages) else None


def _as_made(node):
    """Whether the look node's own settings (every one Blender saves: label, mute, size, colour, collapse, options,
    preview...) and its sockets' are exactly those of a node made now as the look's insert makes it."""
    from . import look_nodes, look_nodes_2_1
    scratch = bpy.data.node_groups.new(look_nodes_2_1.GROUP_NAME, "CompositorNodeTree")
    try:
        made = scratch.nodes.new("CompositorNodeGroup")
        made.node_tree, made.name, made.label = node.node_tree, look_nodes.NODE_NAME, look_nodes.NODE_NAME
        skip = {"location", "location_absolute", "select", "name"}

        def sockets(n):
            return [(s.identifier, s.hide, s.enabled) for s in list(n.inputs) + list(n.outputs)]
        return look_owned._rna_values(node, skip) == look_owned._rna_values(made, skip) \
            and sockets(node) == sockets(made)
    finally:
        bpy.data.node_groups.remove(scratch)


def _inner_as_built(tree, state):
    """Whether the look group is named as the look names it and its nodes keep everything its builder gave them
    (``look_nodes_2_1._authored``; the current builder's, or 2.1.0's: ``look_nodes_2_1.matches`` compares those for
    2.1.0's graph already)."""
    from . import look_nodes, look_nodes_2_1
    if re.fullmatch(re.escape(look_nodes.GROUP_NAME) + r"(\.\d{3,})?", tree.name) is None:
        return False
    try:
        reference = look_nodes.build(state.get("stages"), "reference")
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    try:
        return look_nodes_2_1._authored(tree) == look_nodes_2_1._authored(reference)
    finally:
        bpy.data.node_groups.remove(reference)


def _as_2_1_left_it(group, node, data, wired, graph="2.1.0"):
    """A look node 2.1.0 made, as 2.1.0 left it (this fix only ever takes off what df60630 kept, so anything of the
    person's keeps it): every setting of its own as the insert made it (``_as_made``), its group's nodes as built, one
    link into Image and Image alone out, into the active output's first input, no copy of it (``_legacy_copied``), and
    an undriven Sensor Width (a vertical frame) still the value the look sets from its camera for a scene running its
    group (a frame changed since, or its camera gone, also keeps it)."""
    from . import look_system
    image_in, image_out = node.inputs["Image"].identifier, node.outputs["Image"].identifier
    if list(wired["in"]) != [image_in] or len(wired["in"][image_in]) != 1 or list(wired["out"]) != [image_out] \
            or any(link.to_node.bl_idname != "NodeGroupOutput" or link.to_socket != link.to_node.inputs[0]
                   or not link.to_node.is_active_output for link in node.outputs["Image"].links) \
            or not _as_made(node) or _legacy_copied(group, node) \
            or (graph == "current" and not _inner_as_built(node.node_tree, wired.get("state") or {})):
        return False
    output = node.outputs["Image"].links[0].to_node   # The look sat where the output was; the output moved 220 on.
    if abs(node.location.x - (output.location.x - 220.0)) > 0.5 or abs(node.location.y - output.location.y) > 0.5:
        return False   # Either node moved by the person.
    socket = node.inputs.get("Sensor Width")
    if socket is None or socket.is_linked:
        return True
    animation = node.id_data.animation_data
    if animation is not None and animation.drivers.find(socket.path_from_id("default_value")) is not None:
        return True   # Driven (the look's driver is compared with the others).
    if data is None:
        return False   # Its camera gone: a fixed value cannot be checked.
    scenes = [s for s in bpy.data.scenes if s.compositing_node_group == node.id_data]   # Fixed only where the look
    return any(abs(socket.default_value - look_system.sensor_width(data, s)) < 1e-4 and (   # fixes it: a vertical fit.
        data.sensor_fit == "VERTICAL" or (data.sensor_fit == "AUTO" and s.render.resolution_y > s.render.resolution_x))
        for s in scenes)


def _legacy_copied(group, node):
    """Whether a legacy look node may be one of several: its look group used elsewhere too (a duplicated effect group
    keeps pointing to it), or any other group node anywhere in the file whose group has the look's interface and no
    look mark, whatever it is named (a duplicated effect, either copy edited or renamed since, or another look df60630
    would keep too). Any such node is left as df60630 left it."""
    from . import look_nodes
    if node.node_tree is not None and node.node_tree.users > 1:
        return True
    for other in bpy.data.node_groups:
        if other.bl_idname != "CompositorNodeTree" or other == node.node_tree:
            continue
        for found in other.nodes:
            if found != node and found.bl_idname == "CompositorNodeGroup" and found.node_tree is not None \
                    and found.node_tree != node.node_tree and (
                        _look_shaped(found.node_tree, look_nodes)   # The look's interface, any name;
                        or look_nodes.NODE_NAME in (found.name, found.label)   # or the look's node name or label,
                        or found.node_tree.name.startswith(look_nodes.GROUP_NAME)):   # or its group's name: a copy.
                return True
    return False


def _look_shaped(tree, look_nodes):
    """A compositor group with the look's interface (its inputs, one Image output) and no look mark, any name."""
    if tree.bl_idname != "CompositorNodeTree" or look_nodes.MARK in tree:
        return False
    items = [item for item in tree.interface.items_tree if item.item_type == "SOCKET"]
    return sorted(i.name for i in items if i.in_out == "INPUT") == sorted(look_nodes.INPUTS) \
        and [i.name for i in items if i.in_out == "OUTPUT"] == ["Image"]


def _built_by_2_1(tree, stages):
    """Whether ``tree`` is the group 2.1.0 built for ``stages``: named as the look named it, computing exactly that,
    node for node and setting for setting (``look_nodes_2_1.matches``), with nothing of the person's on it (animation,
    drivers, custom properties)."""
    from . import look_nodes, look_nodes_2_1
    if re.fullmatch(re.escape(look_nodes.GROUP_NAME) + r"(\.\d{3,})?", tree.name) is None:
        return False   # Renamed by the person (the look's are "Angelo Look", or Blender's ".001" for another).
    animation = tree.animation_data
    if animation is not None and (animation.action is not None or len(animation.nla_tracks) or len(animation.drivers)):
        return False
    if look_owned._props(tree) or any(look_owned._props(node) for node in tree.nodes):
        return False
    fresh = bpy.data.node_groups.new(look_nodes_2_1.GROUP_NAME, "CompositorNodeTree")
    try:   # The group's own settings (a description, a colour tag...) as 2.1.0 left them: Blender's defaults.
        if look_owned._rna_values(tree, skip={"name"}) != look_owned._rna_values(fresh, skip={"name"}):
            return False
    finally:
        bpy.data.node_groups.remove(fresh)
    return look_nodes_2_1.matches(tree, stages)


def customized(group, node, state, data, camera):
    """What on the look's node, or in its group, the look did not make: keys or NLA on the node (or the compositing
    group in NLA Tweak Mode, where Blender's node removal resolves channels differently), a driver it did not write or
    that changed since, another node group in it or its group's content changed since, the sockets it links missing,
    or wiring the person added or changed. Blender's node removal would take these, so such a node is the person's
    to keep. A 2.2.0 look's node needs positive evidence: its Focal Length and Frame drivers as 2.2.0 made them, its
    picture going to the output alone, and its group exactly what that look builds for its record."""
    prefix = node_prefix(node)
    recorded = state.get("inputs") or {}
    roles = look_owned.breathing_roles(data, camera)
    animation = group.animation_data
    drivers = [c for c in (animation.drivers if animation is not None else ()) if c.data_path.startswith(prefix)]
    modern = bool(state.get("owner"))
    beyond = not modern and (data is None or judged(group, state, node, data) != data)   # Past df60630: strictly.
    data = data if modern else judged(group, state, node, data)   # A legacy node: by the camera it reads.

    def ours(curve):
        if not on_input(curve, node):
            return False
        if modern:
            then = recorded.get(curve.data_path[len(prefix):])
            return then is not None and look_owned.matches(then, curve, roles)
        return _legacy_input(curve, data, node)
    theirs = [curve.data_path for curve in drivers if not ours(curve)]
    paths = look_autofocus_anim.animation_paths(group)
    if _read(group, prefix, node.node_tree):   # A driver anywhere may read the look's node or group.
        theirs.append("%s read by a driver" % prefix)
    if any(INDEXED.search(path) for path in paths):   # A node by index: removing the look's shifts it.
        theirs.append("nodes[index] animation")
    keyed = sum(1 for path in paths if path.startswith(prefix)) - len(drivers)
    if keyed > 0:
        theirs.append("%s (%d keyed)" % (prefix, keyed))
    effects = [e for s in bpy.data.scenes for e in s.compositor_effects if e.node_group == group]
    if len(effects) > 1 or group.users > len(effects):   # Another effect, a nested Group node, a fake user...
        theirs.append("compositing group used elsewhere")
    if animation is not None and (animation.use_tweak_mode or animation.action_tweak_storage is not None):
        theirs.append("NLA Tweak Mode")
    if node.inputs.get("Image") is None or node.outputs.get("Image") is None:
        return theirs + ["%s sockets" % prefix]
    tree = node.node_tree
    wired = wiring(node)
    if modern:
        made = (state.get("node") or {}).get("wiring")
        if tree is None or not look_owned.same_print(state.get("group"), look_owned.ident(tree)) \
                or not look_owned.same_print(state.get("group_print"), look_owned.tree_print(tree)):
            theirs.append("%s group" % prefix)
        if made is None or json.loads(json.dumps(wired)) != made:
            theirs.append("%s wiring" % prefix)
    else:
        expressions = sorted(c.driver.expression for c in drivers if _legacy_input(c, data, node))
        if not {"lens", "frame"} <= set(expressions):
            theirs.append("%s drivers" % prefix)
        outputs = [l.to_node.bl_idname for l in node.outputs["Image"].links]
        if outputs != ["NodeGroupOutput"] or len(wired["in"]) > 1 or len(wired["out"]) > 1 or wired["props"] \
                or wired["parent"] is not None \
                or any(link[2] for side in (wired["in"], wired["out"]) for socket in side.values() for link in socket):
            theirs.append("%s wiring" % prefix)
        graph = _legacy_graph(tree, state)
        if graph is None:
            theirs.append("%s group" % prefix)
        elif (graph == "2.1.0" or beyond) and not _as_2_1_left_it(group, node, data, dict(wired, state=state), graph):
            theirs.append("%s edits" % prefix)
    return theirs


def record_inputs(group, node, data, camera):
    """The fingerprints of the drivers now on the look's node, by path after the node's own."""
    prefix = node_prefix(node)
    animation = group.animation_data
    roles = look_owned.breathing_roles(data, camera)
    return {curve.data_path[len(prefix):]: look_owned.fingerprint(curve, roles)
            for curve in (animation.drivers if animation is not None else ()) if curve.data_path.startswith(prefix)}


def remove_input_drivers(group, node):
    """Remove the drivers on the look's own input sockets (``customized`` found none of the person's)."""
    prefix = node_prefix(node)
    animation = group.animation_data
    for curve in [c for c in (animation.drivers if animation is not None else ())
                  if c.data_path.startswith(prefix) and on_input(c, node)]:
        animation.drivers.remove(curve)


def _read(group, prefix, inner=None):
    """Whether a driver variable anywhere may read the look's node or its group: one targeting the compositing group
    or the look's own group (any path: by name, by index, ``nodes.active``...), one reaching the compositor through a
    scene, one whose path names the look's node, or any naming a node by its index (removing the look's would shift
    it). Removing the node would break or redirect it, or leave its group to be dropped on save."""
    for block, path in look_owned.driver_reads():
        if block is not None and (block == group or (inner is not None and block == inner)):
            return True
        if isinstance(block, bpy.types.Scene) and ("compositing" in path or "compositor" in path or "nodes" in path):
            return True
        if prefix in path or INDEXED.search(path):
            return True
    return False
