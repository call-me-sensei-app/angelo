# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo 2.1.0's Camera Look node builder, frozen as it shipped (tag v2.1.0, look_nodes.py ``build`` and its helpers).

Take Off and Apply over a look 2.1.0 saved (``look_owned_nodes._legacy_group``) rebuild the group 2.1.0 built from the
stages the scene stored and take the scene's group as the look's only when it computes exactly that, node for node
(``matches``); any other difference is a look the person changed, which stays theirs. Never edit this file to follow
the current builder: it describes what 2.1.0 wrote.
"""

import bpy

GROUP_NAME = "Angelo Look 2.1 Reference"   # The comparison's temporary rebuild, removed at once.
HALATION_TINT = (1.0, 0.38, 0.18, 1.0)   # Film halation is red-orange: the base reflects what the red layer saw.
MECHANICAL_EDGE = (0.75, 1.45)     # Mechanical cut-off: from 3/4 of the way to the side to past the corner.
GRAIN_SHAPE = 0.9                  # Noise detail: one octave reads as grain, more as clouds.

# name: (socket type, default): the group's inputs; drivers keep Focal Length and Frame current (look_system).
INPUTS = {"Image": ("NodeSocketColor", (0.0, 0.0, 0.0, 1.0)), "Focal Length": ("NodeSocketFloat", 50.0),
          "Sensor Width": ("NodeSocketFloat", 36.0), "Frame": ("NodeSocketFloat", 1.0)}


class _Tree:
    def __init__(self, tree):
        self.tree, self.x = tree, 0.0

    def node(self, idname, inputs=None, **props):
        node = self.tree.nodes.new(idname)
        for key, value in props.items():
            setattr(node, key, value)
        node.location = (self.x, 0.0)
        self.x += 200.0
        for key, value in (inputs or {}).items():
            self.set(node, key, value)
        return node

    @staticmethod
    def socket(sockets, key):
        if isinstance(key, int):
            return [s for s in sockets if s.enabled][key]
        enabled = [s for s in sockets if s.name == key and s.enabled]
        return enabled[0] if enabled else sockets[key]

    def set(self, node, key, value):
        target = self.socket(node.inputs, key)
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, target)
        else:
            target.default_value = value

    def out(self, node, key=0):
        return self.socket(node.outputs, key)

    def math(self, operation, a, b=0.0, c=0.0):
        node = self.node("ShaderNodeMath", operation=operation)
        shown = sum(s.enabled for s in node.inputs)
        for index, value in enumerate((a, b, c)[:shown]):
            self.set(node, index, value)
        return self.out(node)

    def mix(self, blend, factor, a, b):
        return self.out(self.node("ShaderNodeMix", {"Factor": factor, "A": a, "B": b}, data_type="RGBA",
                                  blend_type=blend, clamp_result=False))


def _frame_xy(t, image):
    """Each pixel's place on the frame in half-widths (x from -1 to 1 across, y in the same unit: the sensor fitted
    horizontally), half the frame's width and its height, in pixels."""
    coords = t.out(t.node("CompositorNodeImageCoordinates", {"Image": image}), "Pixel")
    size = t.out(t.node("CompositorNodeImageInfo", {"Image": image}), "Resolution")
    pixel = t.node("ShaderNodeSeparateXYZ", {"Vector": coords})
    res = t.node("ShaderNodeSeparateXYZ", {"Vector": size})
    width, height = t.out(res, "X"), t.out(res, "Y")
    half = t.math("MULTIPLY", width, 0.5)
    x = t.math("DIVIDE", t.math("SUBTRACT", t.math("ADD", t.out(pixel, "X"), 0.5), half), half)
    y = t.math("DIVIDE", t.math("SUBTRACT", t.math("ADD", t.out(pixel, "Y"), 0.5), t.math("MULTIPLY", height, 0.5)),
               half)
    return x, y, half, height


def _vignette(t, image, values, inputs):
    x, y, _half, _height = _frame_xy(t, image)
    radius = t.math("SQRT", t.math("ADD", t.math("MULTIPLY", x, x), t.math("MULTIPLY", y, y)))
    off_axis = t.math("MULTIPLY", radius, t.math("MULTIPLY", t.out(inputs, "Sensor Width"), 0.5))
    tangent = t.math("DIVIDE", off_axis, t.math("MAXIMUM", t.out(inputs, "Focal Length"), 1e-3))
    falloff = t.math("POWER", t.math("ADD", 1.0, t.math("MULTIPLY", tangent, tangent)), -2.0)
    light = t.math("SUBTRACT", 1.0, t.math("MULTIPLY", values["amount"], t.math("SUBTRACT", 1.0, falloff)))
    if values["mechanical"] > 0.0:
        cut = t.out(t.node("ShaderNodeMapRange", {"Value": radius, "From Min": MECHANICAL_EDGE[0],
                                                  "From Max": MECHANICAL_EDGE[1], "To Min": 0.0, "To Max": 1.0},
                           interpolation_type="SMOOTHSTEP", clamp=True))
        light = t.math("MULTIPLY", light, t.math("SUBTRACT", 1.0, t.math("MULTIPLY", values["mechanical"], cut)))
    return t.mix("MULTIPLY", 1.0, image, light)


def _glare(t, image, kind, strength, threshold, **extra):
    node = t.node("CompositorNodeGlare", {"Image": image, "Type": kind, "Quality": "High", "Threshold": threshold,
                                          "Strength": strength, **extra})
    return t.out(node, "Image")


def _grain(t, image, values, inputs):
    x, y, half, height = _frame_xy(t, image)
    across = t.math("MAXIMUM", t.math("MULTIPLY", height, values["size"]), 1e-3)   # grain_pixels, in nodes.
    position = t.node("ShaderNodeCombineXYZ", {"X": x, "Y": y, "Z": t.math("MULTIPLY", t.out(inputs, "Frame"), 7.31)})
    scale = t.math("DIVIDE", half, across)   # Grains per half-width: the noise's unit is a half-width.
    noise = t.node("ShaderNodeTexNoise", {"Vector": t.out(position), "Scale": scale, "Detail": 0.0,
                                          "Roughness": GRAIN_SHAPE}, noise_dimensions="3D")
    centred = t.math("MULTIPLY", t.math("SUBTRACT", t.out(noise, "Factor"), 0.5), 2.0 * values["amount"])
    return t.mix("ADD", 1.0, image, centred)


def _film(t, image, values):
    if values["exposure"]:
        image = t.out(t.node("CompositorNodeExposure", {"Image": image, "Exposure": values["exposure"]}))
    if values["contrast"] or values["saturation"] != 1.0:
        image = t.out(t.node("CompositorNodeColorCorrection", {"Image": image}))
        node = image.node
        node.inputs[2].default_value = values["saturation"]     # Master saturation.
        node.inputs[3].default_value = 1.0 + values["contrast"]  # Master contrast.
    if values["fade"]:
        image = t.mix("MIX", values["fade"], image, (1.0, 1.0, 1.0, 1.0))
    return image


def build(stages, name=GROUP_NAME):
    """A new compositor node group for ``stages`` (``look_spec.resolve``)."""
    tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
    for key, (kind, default) in INPUTS.items():
        socket = tree.interface.new_socket(key, in_out="INPUT", socket_type=kind)
        socket.default_value = default
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    t = _Tree(tree)
    inputs = t.node("NodeGroupInput")
    image = t.out(inputs, "Image")
    if "lens" in stages:
        values = stages["lens"]
        image = t.out(t.node("CompositorNodeLensdist", {"Image": image, "Type": "Radial",
                                                        "Distortion": values["distortion"],
                                                        "Dispersion": values["dispersion"], "Fit": False}))
    if "vignette" in stages:
        image = _vignette(t, image, stages["vignette"], inputs)
    if "glare" in stages:
        values = stages["glare"]
        for kind, strength, extra in (("Bloom", values["bloom"], {}), ("Ghosts", values["ghosts"], {}),
                                      ("Streaks", values["streaks"], {"Streaks": 2, "Streaks Angle": 0.0})):
            if strength > 0.0:
                image = _glare(t, image, kind, strength, values["threshold"], **extra)
    if "halation" in stages and stages["halation"]["amount"] > 0.0:
        values = stages["halation"]
        image = _glare(t, image, "Bloom", values["amount"], values["threshold"], Tint=HALATION_TINT,
                       Size=min(1.0, values["radius"] / 0.05))
    if "film" in stages:
        image = _film(t, image, stages["film"])
    if "grain" in stages and stages["grain"]["amount"] > 0.0:
        image = _grain(t, image, stages["grain"], inputs)
    output = t.node("NodeGroupOutput")
    tree.links.new(image, output.inputs[0])
    return tree


# What the comparison reads (not 2.1 code). A node's place, size, name, label, colour and selection are presentation;
# everything that changes the picture is compared.
_PRESENTATION = {"name", "label", "location", "location_absolute", "width", "height", "dimensions", "select",
                 "show_options", "show_preview", "hide", "show_texture", "use_custom_color", "color", "color_tag",
                 "is_active_output", "bl_idname", "bl_label", "bl_description", "bl_icon", "bl_static_type",
                 "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default", "bl_height_min",
                 "bl_height_max", "type", "warning_propagation", "panel_states"}
# Inside a node's structs (a curve's points, a ramp's elements, mappings) only selection is presentation: a point's
# location or a ramp stop's colour is what it computes.
_NESTED_PRESENTATION = {"select"}
_VALUE_TYPES = {"BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"}


def _value(value):
    """A value exactly as RNA reads it (both trees are built in this runtime, so equal values are equal floats); vectors
    and colours component by component."""
    if isinstance(value, (float, str, int, bool)) or value is None:
        return value
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(value))
    try:
        return tuple(_value(v) for v in value)
    except TypeError:
        return repr(value)


# A node's own structure, compared elsewhere (sockets and links in canonical) or not part of what it computes.
_STRUCTURE = {"rna_type", "inputs", "outputs", "internal_links", "parent", "id_data"}


def _settings(owner, presentation=_PRESENTATION, nested=True, seen=frozenset()):
    """Every writable value setting of ``owner``; with ``nested``, also every struct it holds (a Noise Texture's
    Texture Mapping and Color Mapping, a curve's points, a ramp's elements), setting by setting, and every data-block it
    points to by identity. Both trees are built in this runtime, so a data-block either side shares is the same one."""
    out = []
    for prop in owner.bl_rna.properties:
        name = prop.identifier
        if name in presentation:
            continue
        if prop.type in _VALUE_TYPES:
            if not prop.is_readonly:
                out.append((name, _value(getattr(owner, name))))
        elif nested and prop.type in {"POINTER", "COLLECTION"} and name not in _STRUCTURE:
            out.append((name, _nested(getattr(owner, name), prop.type == "COLLECTION", seen)))
    return tuple(out)


def _nested(value, collection, seen):
    if value is None:
        return None
    if collection:
        return tuple(_nested(item, False, seen) for item in value)
    if isinstance(value, bpy.types.ID):
        return ("ID", value.as_pointer())
    # A struct can share its address with the first member it embeds (a Color Mapping and its Color Ramp), so a struct
    # is the same one only at the same address with the same type.
    key = (value.as_pointer(), value.bl_rna.identifier)
    if key in seen:   # A struct that points back to one being read (none of the node types here do).
        return ("cycle",)
    return _settings(value, _NESTED_PRESENTATION, True, seen | {key})


def canonical(tree):
    """The tree as what it computes, independent of node names, creation order and layout: its interface, then every
    node reached backward from the active output (each node's type, mute, settings, unlinked input values and the
    links into it, by socket identifier), numbered in the order reached; None when a node is not reached (a node
    feeding nothing is a change too) or there is no active output."""
    # Every writable setting of every interface item (name, type, default, Default Input, range, ...): the group's
    # inputs decide what its nodes read.
    # Selecting an item (clicking it in the interface panel) is not an edit.
    interface = tuple((item.item_type, _settings(item, {"select"}, nested=False),
                       _value(getattr(item, "default_value", None)))
                      for item in tree.interface.items_tree)
    output = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput" and n.is_active_output), None)
    if output is None:
        return None
    # Breadth first from the output, iteratively (a long chain of reroutes is no recursion): each node numbered when
    # first reached, its inputs in socket order.
    numbers, nodes, queue = {output.as_pointer(): 0}, [], [output]
    for node in queue:
        entry = [node.bl_idname, node.mute, _settings(node)]
        nodes.append(entry)
        for socket in node.inputs:
            if socket.is_linked:
                sources = []
                for link in socket.links:
                    key = link.from_node.as_pointer()
                    if key not in numbers:
                        numbers[key] = len(numbers)
                        queue.append(link.from_node)
                    sources.append((numbers[key], link.from_socket.identifier, link.is_muted, link.is_valid))
                entry.append((socket.identifier, tuple(sources)))
            else:
                entry.append((socket.identifier, socket.enabled, _value(getattr(socket, "default_value", None))))
    if len(numbers) != len(tree.nodes):
        return None
    return interface, tuple(tuple(entry) for entry in nodes)


def _authored(tree):
    """Everything Blender saves on the group's nodes and their sockets, as the builder left it, beyond what computes the
    picture (``canonical``): each node's name, place and every writable setting (label, size, colour, collapse, options,
    preview, propagation...), and every writable setting of each of its sockets (hidden, hidden value...)."""
    import json
    from . import look_owned
    skip = {"location", "location_absolute", "select"}

    def sockets(node):
        return [[s.identifier, look_owned._rna_values(s, {"select", "default_value"})]
                for s in list(node.inputs) + list(node.outputs)]
    return sorted(json.dumps([n.bl_idname, [round(v, 2) for v in n.location], look_owned._rna_values(n, skip),
                              sockets(n), n.parent is not None], sort_keys=True, default=str) for n in tree.nodes)


def matches(tree, stages):
    """Whether ``tree`` is exactly what 2.1 built for ``stages`` (the scene's stored resolved stages)."""
    if not isinstance(stages, dict):
        return False
    before = {group.as_pointer() for group in bpy.data.node_groups}
    try:
        reference = build(stages)
        # Different node types (or counts) can't match: refused before any setting is read.
        if sorted(n.bl_idname for n in tree.nodes) != sorted(n.bl_idname for n in reference.nodes):
            return False
        mine = canonical(tree)
        return mine is not None and mine == canonical(reference) and _authored(tree) == _authored(reference)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False   # Stages 2.1 could not have built: not a 2.1 look.
    finally:   # The rebuild, also when build() raised part way (it made its group first).
        for group in [g for g in bpy.data.node_groups if g.as_pointer() not in before]:
            bpy.data.node_groups.remove(group)
