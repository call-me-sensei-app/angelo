# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The lens and film look's compositor node group, written by code from resolved stages (doc/angelo/camera_look.rst).

``build(stages)`` makes one new ``CompositorNodeTree`` with an Image input and output and the stages in physical order
(``look_spec.ORDER``), only those the look has: lens (Lens Distortion), vignette (cos^4 of each pixel's angle from the
optical axis, from the group's Focal Length and Sensor Width inputs, plus a mechanical cut-off), glare (Bloom, Streaks,
Ghosts), halation (a warm bloom of the highlights), film (exposure, contrast about middle grey, saturation, faded blacks; white balance is
colour management's, set by ``look_system``) and grain (luminance noise a share of the frame's height across, moving
with the Frame input, in proportion to each pixel's light, so it reads the same at any exposure). ``insert`` puts it before the scene's compositing output, keeping what the person built.
"""

import math

import bpy

from . import look_owned, look_owned_nodes, look_spec

GROUP_NAME = "Angelo Look"
NODE_NAME = "Angelo Look"          # The group node in the scene's compositing group; reapplying replaces it.
# Custom property Camera Look sets, to the applying scene look's token (``look_system``'s ``state["owner"]``), on the
# node group it builds and the group node it inserts: its own pieces, the only ones reapplying
# or Take Off may replace or remove. A name alone is never proof (a person can name a node anything), and a mark alone
# is not either (Blender copies it to a duplicate): the node is also the one the look recorded (``find``).
MARK = "angelo_look"
HALATION_TINT = (1.0, 0.38, 0.18, 1.0)   # Film halation is red-orange: the base reflects what the red layer saw.
MECHANICAL_EDGE = (0.75, 1.45)     # Mechanical cut-off: from 3/4 of the way to the side to past the corner.
GRAIN_SHAPE = 0.9                  # Noise detail: one octave reads as grain, more as clouds.
EXPOSURE_NODE_STOPS = 10.0         # The Exposure node's range, either way.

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
    """Grain in proportion to each pixel's light: ``image * max(0, 1 + n * amount / MIDDLE_GREY)`` with ``n`` the noise
    in -1..1, so ``amount`` is the grain at middle grey (as an added grain of that amount was) and the grain-to-signal
    ratio of the scene-linear RGB leaving this stage is the same at every brightness. View exposure scales that RGB
    before the view transform, so a dark shot brought up with it shows the grain of a brighter-lit one. 2.1.0 added a
    fixed scene-linear amount: a dark shot brought up with View exposure (+4 for night) became pure grain
    (camera_look.rst, "grain"). Alpha is the image's; black stays black; negative RGB keeps its sign."""
    x, y, half, height = _frame_xy(t, image)
    across = t.math("MAXIMUM", t.math("MULTIPLY", height, values["size"]), 1e-3)   # grain_pixels, in nodes.
    position = t.node("ShaderNodeCombineXYZ", {"X": x, "Y": y, "Z": t.math("MULTIPLY", t.out(inputs, "Frame"), 7.31)})
    scale = t.math("DIVIDE", half, across)   # Grains per half-width: the noise's unit is a half-width.
    noise = t.node("ShaderNodeTexNoise", {"Vector": t.out(position), "Scale": scale, "Detail": 0.0,
                                          "Roughness": GRAIN_SHAPE}, noise_dimensions="3D")
    relative = t.math("MULTIPLY", t.math("SUBTRACT", t.out(noise, "Factor"), 0.5),
                      2.0 * values["amount"] / look_spec.MIDDLE_GREY)
    # A gain below zero would flip a pixel's sign. Above amount 0.18 the darkest grains are floored at zero (at the
    # largest amount, 0.3, noise below -0.6), so there ``amount`` is the bright half's grain at middle grey.
    gain = t.math("MAXIMUM", t.math("ADD", relative, 1.0), 0.0)
    return t.mix("MULTIPLY", 1.0, image, gain)


def _film(t, image, values):
    """``look_spec.film_curve`` per channel, then saturation and fade. Contrast is never Blender's Color Correction
    contrast: that pivots on 0.5 (``0.5 + (v - 0.5) * c``) and in a scene-linear render pushed shadows below zero, so
    Documentary's 0.15 turned a moonlit frame red (2.1.0)."""
    power = max(1.0 + values["contrast"], look_spec.MIN_FILM_POWER)
    # (v * 2^e)^p * g^(1 - p): one Gamma node, then one Exposure node of p * e + (1 - p) * log2(g) stops.
    stops = power * values["exposure"] + (1.0 - power) * math.log2(look_spec.MIDDLE_GREY)
    if values["contrast"]:
        image = t.out(t.node("ShaderNodeGamma", {"Color": image, "Gamma": power}))
    while abs(stops) > 1e-9:   # The Exposure node takes -10 to 10 stops; contrast 1 at +5 needs 12.5.
        step = max(-EXPOSURE_NODE_STOPS, min(EXPOSURE_NODE_STOPS, stops))
        image = t.out(t.node("CompositorNodeExposure", {"Image": image, "Exposure": step}))
        stops -= step
    if values["saturation"] != 1.0:
        image = t.out(t.node("CompositorNodeColorCorrection", {"Image": image}))
        image.node.inputs[2].default_value = values["saturation"]     # Master saturation; contrast stays 1.
    if values["fade"]:
        image = t.mix("MIX", values["fade"], image, (1.0, 1.0, 1.0, 1.0))
    return image


def build(stages, token, name=GROUP_NAME):
    """A new compositor node group for ``stages`` (``look_spec.resolve``), marked for the look ``token``."""
    tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
    tree[MARK] = token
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


def compositing_group(scene):
    """The scene's compositing group (its active effect's), made (Render Layers to the output) when it has none; and
    whether it was made. Take Off leaves a group it made (it passes the picture through; a stated limit)."""
    group = scene.compositing_node_group
    if group is not None:
        return group, False
    group = bpy.data.node_groups.new("Compositing", "CompositorNodeTree")
    group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    layers = group.nodes.new("CompositorNodeRLayers")
    output = group.nodes.new("NodeGroupOutput")
    output.location = (400.0, 0.0)
    group.links.new(layers.outputs["Image"], output.inputs[0])
    scene.compositing_node_group = group   # With no effect, Blender makes one ("Scene Effect").
    return group, True


def output_of(group):
    """The compositing group's output node (the active one first), or None."""
    return next((n for n in group.nodes if n.bl_idname == "NodeGroupOutput" and n.is_active_output), None) \
        or next((n for n in group.nodes if n.bl_idname == "NodeGroupOutput"), None)


def output_socket(group):
    """The output node's first real input (not Blender's virtual extend socket), which the look feeds; or None."""
    output = output_of(group)
    socket = output.inputs[0] if output is not None and len(output.inputs) else None
    return socket if socket is not None and socket.bl_idname != "NodeSocketVirtual" else None


def _legacy_tree(tree):
    """A look group from a file 2.2.0 saved: named as the look names them, with exactly its inputs (``INPUTS``) and
    one Image output, no mark."""
    if tree is None or tree.bl_idname != "CompositorNodeTree" or MARK in tree or not tree.name.startswith(GROUP_NAME):
        return False
    items = [item for item in tree.interface.items_tree if item.item_type == "SOCKET"]
    inputs = sorted(item.name for item in items if item.in_out == "INPUT")
    outputs = [item.name for item in items if item.in_out == "OUTPUT"]
    return inputs == sorted(INPUTS) and outputs == ["Image"]


def owned_tree(tree, token):
    """Whether ``tree`` is the look ``token``'s node group (None: a 2.2.0 look's, by its form)."""
    if tree is None:
        return False
    return _legacy_tree(tree) if token is None else tree.get(MARK) == token


def _holding(record, token):
    """The compositor groups holding a node the look ``token`` marked with the recorded identifier."""
    if not record:
        return []
    return [tree for tree in bpy.data.node_groups if tree.bl_idname == "CompositorNodeTree"
            and any(n.get(MARK) == token and n.angelo_identifier == record.get("id") for n in tree.nodes)]


def record_tree(scene, record, token):
    """The scene's active compositing group when it is the one the look's node went into, else None (Take Off never
    reaches into another group). Within the loaded file it was recorded in: by session_uid. After a reload: when it
    is the one group holding the look's marked node (Blender copies node identifiers with a whole group, so two such
    groups are ambiguous). A 2.2.0 look (``token`` None): the active group."""
    tree = scene.compositing_node_group
    if tree is None or token is None:
        return tree
    if not record:   # A look with no node of its own (a camera-only look).
        return None
    recorded = record.get("tree") or {}
    if recorded.get("run") == look_owned.RUN:
        return tree if tree.session_uid == recorded.get("uid") else None
    return tree if _holding(record, token) == [tree] else None


REMOVAL_PREFIX_BYTES = 128   # node.cc node_remove_node: the animation path prefix's buffer (MAX_IDPROP_NAME * 2).


def removable(node):
    """Whether Blender's node removal deletes exactly this node's animation: it removes every channel under the
    prefix ``nodes["<name>"]``, built in a fixed buffer; a name so long its prefix is cut there would take other
    nodes' channels too, so such a node is left."""
    return len(look_owned_nodes.node_prefix(node).encode("utf-8")) < REMOVAL_PREFIX_BYTES


def find(scene, record, token):
    """The applied look's own group node, or None (the person's nodes stay theirs). ``record`` is what the look kept
    when it inserted it: its compositing group by identity (whatever effect is active now) and the node's
    ``Node.angelo_identifier``, unique in that group and never given to a copy. A 2.2.0 look (``token`` None): the
    node named ``NODE_NAME`` in the scene's compositing group holding a group of the look's form; ``look_system``
    corroborates it by its input drivers before taking it (``look_owned_nodes.customized``)."""
    if token is not None:
        tree = record_tree(scene, record, token)
        if tree is None:
            return None
        # Named as the look names it, as Take Off required before this fix: a node the person renamed is theirs (its
        # removal could also shift indexed paths to the nodes after it).
        return next((n for n in tree.nodes if n.bl_idname == "CompositorNodeGroup" and n.name == NODE_NAME
                     and removable(n) and n.angelo_identifier == record.get("id") and n.get(MARK) == token
                     and owned_tree(n.node_tree, token)), None)
    group = scene.compositing_node_group
    node = group.nodes.get(NODE_NAME) if group is not None else None
    if node is None or node.bl_idname != "CompositorNodeGroup" or MARK in node or not _legacy_tree(node.node_tree):
        return None
    return node


def drop(tree, record_ident, print_):
    """Remove the look's earlier node group once nothing uses it: only when it is provably the one recorded (within
    the loaded file it was made in) and unchanged since. Any other is left to Blender (with no user it is not saved)."""
    if tree is None or tree.users != 0 or any(block == tree for block, _path in look_owned.driver_reads()) \
            or (record_ident or {}).get("run") != look_owned.RUN \
            or not look_owned.is_block(tree, record_ident) \
            or not look_owned.same_print(print_, look_owned.tree_print(tree)):
        return
    bpy.data.node_groups.remove(tree)


def marked(scene, record, token):
    """A node in the scene's active group carrying the look's mark and recorded identifier, whatever its name or
    group: the look's own node, possibly edited since."""
    tree = scene.compositing_node_group
    if tree is None or not token or not record:
        return None
    return next((n for n in tree.nodes if n.get(MARK) == token and n.angelo_identifier == record.get("id")), None)


def insert(group, look, token, node=None):
    """Put ``look`` before ``group``'s output, in the look's own ``node`` when it has one (its earlier group is left
    to Blender, or ``drop`` removes it), else in a new group node marked for ``token``. Returns the node and what the
    insertion changed (the output and socket by identifier, and the earlier link's mute state) for ``remove``.
    The caller checked the output (``output_socket``)."""
    if node is not None:
        node.node_tree, node[MARK] = look, token
        return node, None
    target = output_socket(group)
    output = target.node
    link = target.links[0] if target.links else None
    changed = {"output": output.angelo_identifier, "socket": target.identifier, "tree": look_owned.ident(group)}
    node = group.nodes.new("CompositorNodeGroup")
    node.node_tree, node.name, node.label = look, NODE_NAME, NODE_NAME
    node[MARK] = token
    node.location = (output.location.x, output.location.y)
    output.location.x += 220.0
    if link is not None:
        group.links.new(link.from_socket, node.inputs["Image"])
    group.links.new(node.outputs["Image"], target)
    return node, changed


def remove(group, node, changed):
    """Take the look's own ``node`` out of ``group`` (``look_owned_nodes.customized`` found its wiring as the look left
    it), reconnecting what fed it to what it fed, live, as before this fix: a link has no identity Blender keeps, so a
    mute state the look saw before it cannot be tied to the link there now (a stated limit). The output's place stays
    where it is. Its node group is left to Blender, or ``drop`` removes it."""
    source = node.inputs["Image"].links[0].from_socket if node.inputs["Image"].links else None
    targets = [link.to_socket for link in node.outputs["Image"].links]
    group.nodes.remove(node)
    for target in targets if source is not None else ():
        group.links.new(source, target)
