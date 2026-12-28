# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scatter system's Geometry Nodes, written by code from checked layers (doc/angelo/scatter.rst).

``build(layers, assets, radii)`` makes one new node group, never editing an existing one: the surface (an Object
input, read in world space) gets each layer's points (Poisson-disk, ``Density Max`` the layer's density, ``Density
Factor`` the product of its rules as ``scatter_spec.factor`` defines them, ``Distance Min`` twice its collision
radius), minus the points within the sum of both radii of an earlier layer's, instanced from its assets by weight,
with its transform. The system's own mesh (the group's first input, ``PAINTED_INPUT``) holds the instances painted
by hand (``scatter_paint``): each of its points is one, of the layer, asset, rotation and scale it carries
(``PAINT_ATTRIBUTES``); every layer's procedural points keep clear of every painted point as of an earlier layer's,
and both are instanced, culled and shown alike. The modifier's inputs (``INPUTS``) change the system without a
rebuild: density scale, seed, camera culling, viewport display share and proxy points.

Instances carry ``angelo_layer`` (the layer's index) on the instance domain, so a reader can tell layers apart, and
the point values they were made from (``angelo_asset``, ``angelo_rotation``, ``angelo_scale``). Those are left on
them: Remove Named Attribute walks into nested instances and turns each asset's object reference into a copy of its
geometry, which Make Editable could no longer read as the object.
"""

import math

import bpy

from . import scatter_nodes_cull, scatter_spec

GROUP_NAME = "Angelo Scatter"
LAYER_ATTRIBUTE = "angelo_layer"
VERSION_PROPERTY = "angelo_scatter_version"   # On a group: what ``build`` made it with (``VERSION``).
RENDER_OPEN_PROPERTY = "angelo_scatter_render_open"   # i18n: a property name; per layer, renders keep it whole
# 3 (2.2.0): one asset per point (a layer of several assets used to place every one of them at each point), seeds
# one-to-one in every allowed Seed and layer seed (float maths merged seeds above 2^24), culling in the system's own
# space by each asset's reach against the frame's planes, and every Is Viewport read Angelo builds carrying
# ``VIEWPORT_LABEL``, so Make Editable can tell them from one a person added (``scatter_realize_checks``). 2 was an
# unreleased draft. A group without a version was built by 2.1 and places as 2.1 did (``scatter_system.outdated``).
# 4 (2.3.0): the system's own mesh points are painted instances (``PAINTED_INPUT``, ``PAINT_ATTRIBUTES``), which the
# procedural layers avoid; the radii are kept on the group (``RADII_PROPERTY``). 3 was 2.2.0's, never released: like
# 2, a draft.
VERSION = 4
# The versions whose instances Make Editable reads the same way (the inputs it reads are unchanged; 4 adds painted
# points, which it reads as instances like the rest). Files saved by a 2.3.0 candidate hold version 3 groups (review
# r1 MUST 5); Paint alone needs 4.
READABLE_VERSIONS = (3, 4)
PAINTED_INPUT = "Geometry"   # i18n: the group's first input, the system's own mesh, matched by code
RADII_PROPERTY = "angelo_scatter_radii"   # On a group: each layer's collision radius, in the system's space.
# Each painted point (and, inside the group, each procedural one) carries its layer, its asset's index in the
# layer, its rotation and its uniform scale.
ASSET_ATTRIBUTE, ROTATION_ATTRIBUTE, SCALE_ATTRIBUTE = "angelo_asset", "angelo_rotation", "angelo_scale"
PAINT_ATTRIBUTES = (("angelo_layer", "INT"), (ASSET_ATTRIBUTE, "INT"), (ROTATION_ATTRIBUTE, "QUATERNION"),
                    (SCALE_ATTRIBUTE, "FLOAT"))
VIEWPORT_LABEL = "Angelo viewport switch"   # i18n: a node label, never shown translated
NOISE_EDGE = (0.45, 0.55)    # The noise rule's patches: a soft step in the middle of Blender's noise range.
DEGREES = 180.0 / math.pi

# name: (socket type, default, min, max): the modifier's inputs, read by the operator and the card.
INPUTS = {
    "Surface": ("NodeSocketObject", None, None, None),
    "Density Scale": ("NodeSocketFloat", 1.0, 0.0, 1.0),
    "Seed": ("NodeSocketInt", 0, 0, 2 ** 31 - 1),
    "Cull Camera": ("NodeSocketObject", None, None, None),
    "Cull Viewport": ("NodeSocketBool", False, None, None),
    "Cull Render": ("NodeSocketBool", False, None, None),
    "Cull Distance": ("NodeSocketFloat", 0.0, 0.0, 1e6),     # 0: no distance limit.
    "Viewport Display": ("NodeSocketFloat", 1.0, 0.0, 1.0),   # The share of instances drawn in the viewport.
    "Proxy": ("NodeSocketBool", False, None, None),           # The viewport draws points, not the assets.
    # Off for a camera whose projection has no frame to test against (panoramic): only the distance culls.
    "Cull Frame": ("NodeSocketBool", True, None, None),
}


class _Tree:
    """Adding nodes and links, laid out in columns so a person can read the group."""

    def __init__(self, tree):
        self.tree, self.column, self.row = tree, 0, 0

    def node(self, idname, inputs=None, **props):
        node = self.tree.nodes.new(idname)
        for key, value in props.items():
            setattr(node, key, value)
        node.location = (self.column * 220.0, -self.row * 160.0)
        self.row += 1
        for key, value in (inputs or {}).items():
            self.set(node, key, value)
        return node

    def next_column(self):
        self.column, self.row = self.column + 1, 0

    def socket(self, node, key, outputs=False):
        sockets = node.outputs if outputs else node.inputs
        if isinstance(key, int):   # Among the sockets the node's mode shows.
            return [s for s in sockets if s.enabled][key]
        enabled = [s for s in sockets if s.name == key and s.enabled]
        return enabled[0] if enabled else sockets[key]

    def set(self, node, key, value):
        target = self.socket(node, key)
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, target)
        else:
            target.default_value = value

    def out(self, node, key=0):
        return self.socket(node, key, outputs=True)

    # -- arithmetic --------------------------------------------------------------------------------------------
    def math(self, operation, a, b=0.0, c=0.0):
        node = self.node("ShaderNodeMath", operation=operation)
        shown = sum(s.enabled for s in node.inputs)
        for index, value in enumerate((a, b, c)[:shown]):
            self.set(node, index, value)
        return self.out(node)

    def compare(self, operation, a, b):
        return self.out(self.node("FunctionNodeCompare", {"A": a, "B": b}, data_type="FLOAT", operation=operation))

    def boolean(self, operation, a, b=False):
        node = self.node("FunctionNodeBooleanMath", operation=operation)
        self.set(node, 0, a)
        if operation != "NOT":
            self.set(node, 1, b)
        return self.out(node)

    def smoothstep(self, value, edge0, edge1, to_min=0.0, to_max=1.0):
        return self.out(self.node("ShaderNodeMapRange", {"Value": value, "From Min": edge0, "From Max": edge1,
                                                         "To Min": to_min, "To Max": to_max},
                                  data_type="FLOAT", interpolation_type="SMOOTHSTEP", clamp=True))

    def band(self, value, low, high, soft):
        """``scatter_spec.band`` in nodes: 1 between ``low`` and ``high``, eased to 0 over ``soft`` outside."""
        if soft <= 0.0:
            inside = True
            if math.isfinite(low):
                inside = self.compare("GREATER_EQUAL", value, low)
            if math.isfinite(high):
                upper = self.compare("LESS_EQUAL", value, high)
                inside = upper if inside is True else self.boolean("AND", inside, upper)
            return 1.0 if inside is True else self.math("ADD", inside, 0.0)   # Bool to float.
        factor = 1.0
        if math.isfinite(low):
            factor = self.smoothstep(value, low - soft, low)
        if math.isfinite(high):
            fall = self.smoothstep(value, high, high + soft, 1.0, 0.0)
            factor = fall if factor == 1.0 else self.math("MULTIPLY", factor, fall)
        return factor

    def product(self, factors):
        out = 1.0
        for factor in factors:
            out = factor if out == 1.0 else (out if factor == 1.0 else self.math("MULTIPLY", out, factor))
        return out


def _interface(tree):
    # First, so the modifier hands it the system's own mesh: the painted points.
    tree.interface.new_socket(PAINTED_INPUT, in_out="INPUT", socket_type="NodeSocketGeometry")
    sockets = {}
    for name, (kind, default, low, high) in INPUTS.items():
        socket = tree.interface.new_socket(name, in_out="INPUT", socket_type=kind)
        if default is not None:
            socket.default_value = default
        if low is not None:
            socket.min_value, socket.max_value = low, high
        sockets[name] = socket
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return sockets


def _objects_geometry(t, objects):
    """The objects' geometry in world space, joined (curves as their wires, so a path's distance is its line)."""
    join = t.node("GeometryNodeJoinGeometry")
    for obj in objects:
        obj = bpy.data.objects[obj] if isinstance(obj, str) else obj   # A layer names its objects.
        info = t.node("GeometryNodeObjectInfo", {"Object": obj}, transform_space="RELATIVE")
        geometry = t.out(info, "Geometry")
        if obj.type in {"CURVE", "CURVES"}:
            geometry = t.out(t.node("GeometryNodeCurveToMesh", {"Curve": geometry}))
        t.tree.links.new(geometry, t.socket(join, "Geometry"))
    return t.out(join)


def _distance_elements(objects):
    """Smallest sound set of Proximity target elements for ``objects``: avoids redundant EDGES BVHs on pure face meshes
    and redundant FACES BVHs on pure curves, while keeping both for mixed or modifier-generated targets."""
    need_faces, need_edges = False, False
    for obj in objects:
        obj = bpy.data.objects[obj] if isinstance(obj, str) else obj
        if getattr(obj, "modifiers", None):
            return ("FACES", "EDGES")
        if obj.type in {"CURVE", "CURVES"}:
            need_edges = True
        elif obj.type == "MESH" and obj.data is not None and len(obj.data.polygons) > 0:
            need_faces = True
        else:
            need_faces, need_edges = True, True
    if need_faces and need_edges:
        return ("FACES", "EDGES")
    return ("FACES",) if need_faces else ("EDGES",)


def _rules_factor(t, rules, surface, inputs):
    """Surface-domain rules evaluated on face corners before distribution (cheap per-corner fields: Density Scale,
    slope, height, vertex-group mask). Expensive BVH proximity (distance) and 3D procedural noise run post-distribution
    on the sparse candidate points via ``_point_rules_factor`` (50x-1000x fewer queries on dense terrains)."""
    factors = [t.out(inputs, "Density Scale")]
    if "slope" in rules:
        rule = rules["slope"]
        normal = t.out(t.node("GeometryNodeInputNormal"), "Normal")
        up = t.node("ShaderNodeVectorMath", operation="DOT_PRODUCT")
        t.set(up, 0, normal)
        t.set(up, 1, (0.0, 0.0, 1.0))
        cosine = t.math("MINIMUM", t.math("MAXIMUM", t.out(up, "Value"), -1.0), 1.0)
        degrees = t.math("MULTIPLY", t.math("ARCCOSINE", cosine), DEGREES)
        factors.append(t.band(degrees, rule["min"], rule["max"], rule["soft"]))
    if "height" in rules:
        rule = rules["height"]
        position = t.out(t.node("GeometryNodeInputPosition"))
        z = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": position}), "Z")
        if rule.get("relative"):
            stats = t.node("GeometryNodeAttributeStatistic", {"Geometry": surface, "Attribute": z},
                           data_type="FLOAT", domain="POINT")
            span = t.math("MAXIMUM", t.out(stats, "Range"), 1e-9)
            z = t.math("DIVIDE", t.math("SUBTRACT", z, t.out(stats, "Min")), span)
        factors.append(t.band(z, rule["min"], rule["max"], rule["soft"]))
    if "mask" in rules:
        rule = rules["mask"]
        value = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": rule["name"]}, data_type="FLOAT"),
                      "Attribute")
        value = t.math("MINIMUM", t.math("MAXIMUM", value, 0.0), 1.0)
        factors.append(t.math("SUBTRACT", 1.0, value) if rule["invert"] else value)
    return t.product(factors)


def _point_rules_factor(t, rules):
    """Expensive spatial rules (distance proximity, 3D noise) evaluated on distributed candidate points instead of
    millions of terrain face corners. Returns None when no post-distribution rules apply."""
    factors = []
    if "distance" in rules:
        rule = rules["distance"]
        target = _objects_geometry(t, rule["objects"])
        position = t.out(t.node("GeometryNodeInputPosition"))
        nearest = None
        for element in _distance_elements(rule["objects"]):
            proximity = t.node("GeometryNodeProximity", {"Target": target, "Source Position": position},
                               target_element=element)
            valid = t.out(proximity, "Is Valid")
            distance = t.out(t.node("GeometryNodeSwitch", {"Switch": valid, "False": 1e9,
                                                           "True": t.out(proximity, "Distance")},
                                    input_type="FLOAT"))
            nearest = distance if nearest is None else t.math("MINIMUM", nearest, distance)
        if "keep_away" in rule:
            factors.append(t.band(nearest, rule["keep_away"] + rule["falloff"], math.inf, rule["falloff"]))
        else:
            factors.append(t.band(nearest, -math.inf, rule["near"], rule["falloff"]))
    if "noise" in rules:
        rule = rules["noise"]
        position = t.out(t.node("GeometryNodeInputPosition"))
        noise = t.node("ShaderNodeTexNoise", {"Vector": position, "Scale": 1.0 / rule["scale"]},
                       noise_dimensions="3D")
        patches = t.smoothstep(t.out(noise, "Factor"), *NOISE_EDGE)
        factors.append(t.math("SUBTRACT", 1.0, t.math("MULTIPLY", rule["amount"], t.math("SUBTRACT", 1.0, patches))))
    return t.product(factors) if factors else None


SEED_RANGE, offset = scatter_spec.SEED_RANGE, scatter_spec.offset   # Seeds: whole numbers modulo 2^31.


def seeded(t, seed, constant):
    """``(seed + constant) mod 2^31`` in whole-number nodes, with no step leaving 32-bit integers: a seed socket and a
    build-time ``constant`` (``offset``) give a Random Value or point seed. One-to-one in the seed, so two allowed
    seeds never share a stream (hashing them together did: Blender's integer hash merges some pairs, Seed 5840 and
    75987 among them). A seed below 0 counts as 0."""
    seed = t.out(t.node("FunctionNodeIntegerMath", {0: seed, 1: 0}, operation="MAXIMUM"))
    constant = int(constant) % SEED_RANGE
    if constant == 0:
        return seed
    gap = SEED_RANGE - constant   # seed + constant reaches 2^31 exactly when seed >= gap.
    wraps = t.out(t.node("FunctionNodeCompare", {"A": seed, "B": gap}, data_type="INT", operation="GREATER_EQUAL"))
    low = t.out(t.node("FunctionNodeIntegerMath", {0: seed, 1: gap}, operation="SUBTRACT"))
    high = t.out(t.node("FunctionNodeIntegerMath", {0: seed, 1: constant}, operation="ADD"))
    return t.out(t.node("GeometryNodeSwitch", {"Switch": wraps, "False": high, "True": low}, input_type="INT"))


def _seed(t, inputs, layer, index, use):
    """The seed of one random choice (``use``) of layer ``index``: the system's Seed plus an offset from the layer's
    seed and the choice, so a different system Seed or layer seed always gives a different stream."""
    return seeded(t, t.out(inputs, "Seed"), offset(layer["seed"], index * 16 + use))


def _pick(t, weights, seed):
    """The index of an asset drawn by weight: how many running shares of the weights a random value in [0, 1)
    reaches. The weights are normalised first, so their scale never matters, and every accepted weight is at least a
    millionth of the total (``scatter_spec.MIN_WEIGHT_SHARE``), wider than a float step."""
    if len(weights) == 1:
        return 0
    total = math.fsum(weights)
    value = t.out(t.node("FunctionNodeRandomValue", {"Min": 0.0, "Max": 1.0, "Seed": seed}, data_type="FLOAT"))
    index, running = 0.0, 0.0
    for weight in weights[:-1]:
        running += weight
        reached = t.math("ADD", t.compare("GREATER_EQUAL", value, running / total), 0.0)
        index = reached if index == 0.0 else t.math("ADD", index, reached)
    return index


def _rotation(t, transform, normal, seed, tilt_seed):
    rotation = t.out(t.node("FunctionNodeAlignRotationToVector", {"Factor": transform["align"], "Vector": normal},
                            axis="Z", pivot_axis="AUTO"))
    if transform["yaw"]:
        angle = t.out(t.node("FunctionNodeRandomValue", {"Min": 0.0, "Max": 2.0 * math.pi, "Seed": seed},
                             data_type="FLOAT"))
        yaw = t.out(t.node("FunctionNodeAxisAngleToRotation", {"Axis": (0.0, 0.0, 1.0), "Angle": angle}))
        rotation = t.out(t.node("FunctionNodeRotateRotation", {"Rotation": rotation, "Rotate By": yaw},
                                rotation_space="LOCAL"))
    if transform["tilt"] > 0.0:
        tilt = math.radians(transform["tilt"])
        euler = t.out(t.node("FunctionNodeRandomValue", {"Min": (-tilt, -tilt, 0.0), "Max": (tilt, tilt, 0.0),
                                                         "Seed": tilt_seed}, data_type="FLOAT_VECTOR"))
        lean = t.out(t.node("FunctionNodeEulerToRotation", {"Euler": euler}))
        rotation = t.out(t.node("FunctionNodeRotateRotation", {"Rotation": rotation, "Rotate By": lean},
                                rotation_space="LOCAL"))
    return rotation


def _stored(t, geometry, name, data_type, value):
    """``geometry`` with ``value`` (a field, or a constant) stored on its points as ``name``."""
    return t.out(t.node("GeometryNodeStoreNamedAttribute", {"Geometry": geometry, "Name": name, "Value": value},
                        data_type=data_type, domain="POINT"))


def _read(t, name, data_type):
    return t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": name}, data_type=data_type), "Attribute")


def _painted(t, painted, index):
    """Layer ``index``'s painted points: the system's own mesh points of that layer (``PAINT_ATTRIBUTES``)."""
    other = t.out(t.node("FunctionNodeCompare", {"A": _read(t, LAYER_ATTRIBUTE, "INT"), "B": index},
                         data_type="INT", operation="NOT_EQUAL"))
    return t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": painted, "Selection": other}, domain="POINT"))


def _layer(t, index, layer, objects, radius, extent, surface, inputs, earlier, painted, render_open=False):
    """One layer's procedural points (for later layers to avoid) and its instances (or proxy points in the viewport)
    of those and of its painted points (``painted``, which every procedural layer avoids as it avoids an earlier
    layer's points: ``earlier`` lists both, with their radii)."""
    t.next_column()
    density = _rules_factor(t, layer["rules"], surface, inputs)
    seed = _seed(t, inputs, layer, index, 0)
    points = t.node("GeometryNodeDistributePointsOnFaces", distribute_method="POISSON")
    for key, value in (("Mesh", surface), ("Distance Min", 2.0 * radius), ("Density Max", layer["density"]),
                       ("Density Factor", density), ("Seed", seed)):
        t.set(points, key, value)
    normal = t.out(points, "Normal")
    geometry = t.out(points, "Points")
    post_factor = _point_rules_factor(t, layer["rules"])
    if post_factor is not None:
        keep_pt = t.out(t.node("FunctionNodeRandomValue", {"Probability": post_factor,
                                                           "Seed": _seed(t, inputs, layer, index, 1)},
                               data_type="BOOLEAN"))
        geometry = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": geometry,
                                                               "Selection": t.boolean("NOT", keep_pt)},
                                domain="POINT"))
    drop = False
    for other_points, other_radius in earlier:
        proximity = t.node("GeometryNodeProximity", {"Target": other_points}, target_element="POINTS")
        close = t.compare("LESS_THAN", t.out(proximity, "Distance"), radius + other_radius)
        close = t.boolean("AND", t.out(proximity, "Is Valid"), close)
        drop = close if drop is False else t.boolean("OR", drop, close)
    if drop is not False:
        geometry = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": geometry, "Selection": drop},
                                domain="POINT"))
    placed = geometry
    # Each procedural point's asset, rotation and scale, stored as a painted point holds its own, so one instancing
    # serves both. Every random value reads the point's ID, so storing them before culling changes none of them.
    geometry = _stored(t, geometry, ASSET_ATTRIBUTE, "INT", _pick(
        t, [asset["weight"] for asset in layer["assets"]], _seed(t, inputs, layer, index, 3)))
    geometry = _stored(t, geometry, ROTATION_ATTRIBUTE, "QUATERNION", _rotation(
        t, layer["transform"], normal, _seed(t, inputs, layer, index, 4), _seed(t, inputs, layer, index, 5)))
    geometry = _stored(t, geometry, SCALE_ATTRIBUTE, "FLOAT", t.out(t.node(
        "FunctionNodeRandomValue", {"Min": layer["transform"]["scale"][0], "Max": layer["transform"]["scale"][1],
                                    "Seed": _seed(t, inputs, layer, index, 6)}, data_type="FLOAT")))
    both = t.node("GeometryNodeJoinGeometry")
    for item in (painted, geometry):   # Newest link first: the procedural points stay first, as before.
        t.tree.links.new(item, t.socket(both, "Geometry"))
    geometry = t.out(both)
    viewport = t.out(t.node("GeometryNodeIsViewport", label=VIEWPORT_LABEL))
    shown = t.out(t.node("FunctionNodeRandomValue", {"Probability": t.out(inputs, "Viewport Display"),
                                                     "Seed": _seed(t, inputs, layer, index, 2)}, data_type="BOOLEAN"))
    hidden = t.boolean("AND", viewport, t.boolean("NOT", shown))
    culled = scatter_nodes_cull.culled(t, inputs, extent, render_open)
    geometry = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": geometry,
                                                           "Selection": t.boolean("OR", hidden, culled)},
                            domain="POINT"))
    t.next_column()
    # One instance per asset, in the layer's order, so Pick Instance draws exactly one asset per point. (Joining
    # them first made a single instance holding every asset, so each point placed all of them at once.) A
    # multi-input socket lists its newest link first, so the assets are linked last to first.
    pieces = t.node("GeometryNodeGeometryToInstance")
    for obj in reversed(objects):
        info = t.node("GeometryNodeObjectInfo", {"Object": obj, "As Instance": True}, transform_space="ORIGINAL")
        t.tree.links.new(t.out(info, "Geometry"), t.socket(pieces, "Geometry"))
    instances = t.out(t.node("GeometryNodeInstanceOnPoints", {
        "Points": geometry, "Instance": t.out(pieces), "Pick Instance": len(objects) > 1,
        "Instance Index": _read(t, ASSET_ATTRIBUTE, "INT"), "Rotation": _read(t, ROTATION_ATTRIBUTE, "QUATERNION"),
        "Scale": _read(t, SCALE_ATTRIBUTE, "FLOAT")}))
    tagged = t.out(t.node("GeometryNodeStoreNamedAttribute", {"Geometry": instances, "Name": LAYER_ATTRIBUTE,
                                                              "Value": index}, data_type="INT", domain="INSTANCE"))
    proxy = t.boolean("AND", viewport, t.out(inputs, "Proxy"))
    dots = t.out(t.node("GeometryNodeSetPointRadius", {"Points": geometry, "Radius": radius}))
    shown = t.out(t.node("GeometryNodeSwitch", {"Switch": proxy, "False": tagged, "True": dots},
                         input_type="GEOMETRY"))
    return placed, shown


def build(layers, assets, radii, name=GROUP_NAME, extents=None, render_open=None):
    """A new node group for checked ``layers``; ``assets[i]`` lists layer i's objects (in its assets' order),
    ``radii[i]`` its collision radius and ``extents[i]`` how far its assets reach from an instance's origin (camera
    culling widens the view by it), in scene units; ``render_open[i]`` when its assets can render differently from
    the viewport (nothing of it is culled in renders)."""
    scatter_spec.stream_offsets(layers)   # Refuses, before anything is made, layers whose streams would coincide.
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    try:
        _fill(tree, layers, assets, radii, radii if extents is None else extents,
              render_open or [False] * len(layers))
    except BaseException:
        bpy.data.node_groups.remove(tree)   # The builder owns its group until it returns it.
        raise
    return tree


def _fill(tree, layers, assets, radii, extents, render_open):
    tree[VERSION_PROPERTY] = VERSION
    tree[RENDER_OPEN_PROPERTY] = [int(bool(flag)) for flag in render_open]   # Read by Make Editable's render set.
    tree[RADII_PROPERTY] = [float(radius) for radius in radii]   # Read by the paint brush's spacing.
    _interface(tree)
    t = _Tree(tree)
    inputs = t.node("NodeGroupInput")
    surface_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(inputs, "Surface")}, transform_space="RELATIVE")
    # Realized, so a surface whose own nodes output instances places points where those instances are (Distribute
    # Points on Faces would place them in each instance's own space, and culling would read those coordinates).
    surface = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": t.out(surface_info, "Geometry")}))
    mesh_points = t.out(t.node("GeometryNodeMeshToPoints", {"Mesh": t.out(inputs, PAINTED_INPUT)}, mode="VERTICES"))
    painted = [_painted(t, mesh_points, index) for index in range(len(layers))]
    earlier = [(points, radii[index]) for index, points in enumerate(painted)]
    shown = []
    for index, layer in enumerate(layers):
        placed, layer_out = _layer(t, index, layer, assets[index], radii[index], extents[index], surface, inputs,
                                   list(earlier), painted[index], render_open[index])
        earlier.append((placed, radii[index]))
        shown.append(layer_out)
    t.next_column()
    join = t.node("GeometryNodeJoinGeometry")
    for item in shown:
        tree.links.new(item, t.socket(join, "Geometry"))
    output = t.node("NodeGroupOutput")
    tree.links.new(t.out(join), output.inputs[0])
