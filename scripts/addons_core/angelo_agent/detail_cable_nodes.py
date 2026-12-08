# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cables and pipes as Geometry Nodes, written by code for a number of anchors (doc/angelo/detail_kit.rst).

``build_cables(anchors)`` makes a new ``Angelo Cables`` group with ``Anchor 1`` .. ``Anchor n`` object inputs read
relative to the modifier's object (so the cables follow the anchors, and the object's -Z is down). Each span between
consecutive anchors carries ``Count`` cables, each a catenary (``detail_spec.catenary_drop``: the shape parameter
found by four Newton steps in nodes, the drop in the sinh form) with a mid-span sag of ``Sag`` x span, varied per
cable and span by ``Sag Variation``; each cable's ends are spread on a disc of ``Spread`` across the run at each
anchor, the same at an anchor for both spans that meet there, so a chain of spans stays continuous. ``Rest``:
Free; Drape (a point beneath the top of ``Surface`` is lifted onto it plus the radius); Hug (the straight span pressed
onto the surface's nearest point plus the radius).

``build_pipes(anchors)`` makes ``Angelo Pipes``: per span ``Count`` parallel pipes ``Spacing`` apart, Direct or a
Bridge (up to ``Rise`` above the higher end, across, down), bends filleted at ``Bend Radius``, couplings every
``Coupling Spacing`` (0: none), optionally hugging ``Surface``. Both join the input geometry with theirs and tag each
run's faces with ``detail_spec.CABLE_ATTRIBUTE`` (its index, span-major).
"""

import math

import bpy

from . import detail_spec
from .detail_nodes import interface, menu_default, menu_switch, random_float, store, vmath
from .scatter_nodes import _Tree as Tree

CABLES_GROUP, PIPES_GROUP = "Angelo Cables", "Angelo Pipes"
RESTS = ("Free", "Drape", "Hug")       # detail_spec.RESTS, as the menu shows them.
ROUTES = ("Direct", "Bridge")          # detail_spec.ROUTES.
_COMMON = {
    "Geometry": ("NodeSocketGeometry", None, None, None, None),
    "Count": ("NodeSocketInt", 1, 1, detail_spec.MAX_CABLES, None),
    "Radius": ("NodeSocketFloat", 0.02, 1e-5, 1e3, "DISTANCE"),
    "Sides": ("NodeSocketInt", 8, 3, 16, None),   # The socket bounds are a live edit's only bound for cables.
    "Resolution": ("NodeSocketInt", 48, 4, detail_spec.MAX_RESOLUTION, None),
    "Surface": ("NodeSocketObject", None, None, None, None),
    "Seed": ("NodeSocketInt", 0, 0, 2 ** 31 - 1, None),
}
CABLE_INPUTS = dict(_COMMON, **{
    "Spread": ("NodeSocketFloat", 0.0, 0.0, 1e4, "DISTANCE"),
    "Sag": ("NodeSocketFloat", 0.08, 0.0, 2.0, "FACTOR"),
    "Sag Variation": ("NodeSocketFloat", 0.3, 0.0, 1.0, "FACTOR"),
    "Radius Variation": ("NodeSocketFloat", 0.2, 0.0, 1.0, "FACTOR"),
    "Rest": ("NodeSocketMenu", "Free", None, None, None),
})
PIPE_INPUTS = dict(_COMMON, **{
    "Spacing": ("NodeSocketFloat", 0.1, 0.0, 1e4, "DISTANCE"),
    "Route": ("NodeSocketMenu", "Direct", None, None, None),
    "Rise": ("NodeSocketFloat", 0.5, 0.0, 1e4, "DISTANCE"),
    "Bend Radius": ("NodeSocketFloat", 0.06, 0.0, 1e3, "DISTANCE"),
    "Coupling Spacing": ("NodeSocketFloat", 0.0, 0.0, 1e4, "DISTANCE"),
    "Hug": ("NodeSocketBool", False, None, None, None),
})
UP = (0.0, 0.0, 1.0)


def anchor_inputs(count):
    return {"Anchor %d" % (i + 1): ("NodeSocketObject", None, None, None, None) for i in range(count)}


def _anchor_positions(t, inputs, count):
    return [t.out(t.node("GeometryNodeObjectInfo", {"Object": t.out(inputs, "Anchor %d" % (i + 1))},
                         transform_space="RELATIVE"), "Location") for i in range(count)]


def _pick(t, values, index, data_type="VECTOR"):
    node = t.node("GeometryNodeIndexSwitch", data_type=data_type)
    while len(node.index_switch_items) < len(values):
        node.index_switch_items.new()
    t.set(node, "Index", index)
    for i, value in enumerate(values):
        t.set(node, 1 + i, value)
    return t.out(node)


def _int(t, value):
    return t.math("FLOOR", value)


def _surface(t, inputs):
    info = t.node("GeometryNodeObjectInfo", {"Object": t.out(inputs, "Surface")}, transform_space="RELATIVE")
    return t.out(info, "Geometry")


def _hug(t, position, surface, radius):
    """``position`` pressed onto the surface's nearest point, ``radius`` out along its normal."""
    near = t.node("GeometryNodeProximity", {"Target": surface, "Source Position": position}, target_element="FACES")
    normal = t.out(t.node("GeometryNodeSampleNearestSurface", {"Mesh": surface, "Value": t.out(
        t.node("GeometryNodeInputNormal"), "Normal"), "Sample Position": position}, data_type="FLOAT_VECTOR"))
    onto = vmath(t, "ADD", t.out(near, "Position"), vmath(t, "SCALE", normal, scale=radius))
    return t.out(t.node("GeometryNodeSwitch", {"Switch": t.out(near, "Is Valid"), "False": position, "True": onto},
                        input_type="VECTOR"))


def _drape(t, position, surface, radius):
    """A point beneath an upward-facing part of the surface (inside a solid, under the ground) lifted onto it."""
    cast = t.node("GeometryNodeRaycast", {"Target Geometry": surface, "Source Position": position,
                                          "Ray Direction": UP, "Ray Length": 1e6}, data_type="FLOAT")
    facing_up = t.compare("GREATER_THAN", vmath(t, "DOT_PRODUCT", t.out(cast, "Hit Normal"), UP), 0.0)
    lift = t.boolean("AND", t.out(cast, "Is Hit"), facing_up)
    onto = vmath(t, "ADD", t.out(cast, "Hit Position"), vmath(t, "SCALE", UP, scale=radius))
    return t.out(t.node("GeometryNodeSwitch", {"Switch": lift, "False": position, "True": onto},
                        input_type="VECTOR"))


def _catenary_drop(t, param, ratio):
    """``detail_spec.catenary_drop`` in nodes: k by four Newton steps from asinh(4 ratio), then
    sinh(t k) sinh((1 - t) k) / sinh(k/2)^2."""
    k = t.math("MAXIMUM", _asinh(t, t.math("MULTIPLY", ratio, 4.0)), detail_spec.MIN_K)
    for _ in range(4):
        half = t.math("SINH", t.math("MULTIPLY", k, 0.5))
        half2 = t.math("MULTIPLY", half, half)
        f = t.math("SUBTRACT", t.math("DIVIDE", half2, k), ratio)
        df = t.math("DIVIDE", t.math("SUBTRACT", t.math("MULTIPLY", t.math("MULTIPLY", k, 0.5), t.math("SINH", k)),
                                     half2), t.math("MULTIPLY", k, k))
        k = t.math("MAXIMUM", t.math("SUBTRACT", k, t.math("DIVIDE", f, df)), detail_spec.MIN_K)
    a = t.math("SINH", t.math("MULTIPLY", param, k))
    b = t.math("SINH", t.math("MULTIPLY", t.math("SUBTRACT", 1.0, param), k))
    half = t.math("SINH", t.math("MULTIPLY", k, 0.5))
    return t.math("DIVIDE", t.math("MULTIPLY", a, b), t.math("MULTIPLY", half, half))


def _asinh(t, x):
    """asinh(x) = ln(x + sqrt(x^2 + 1)) for x >= 0 (Blender's Math node has no inverse hyperbolic sine)."""
    return t.math("LOGARITHM", t.math("ADD", x, t.math("SQRT", t.math("MULTIPLY_ADD", x, x, 1.0))), math.e)


def _disc(t, seed, ident, radius, e1, e2):
    angle = random_float(t, 0.0, 2.0 * math.pi, seed, ident)
    r = t.math("MULTIPLY", radius, t.math("SQRT", random_float(t, 0.0, 1.0, t.math("ADD", seed, 1.0), ident)))
    return vmath(t, "ADD", vmath(t, "SCALE", e1, scale=t.math("MULTIPLY", r, t.math("COSINE", angle))),
                 vmath(t, "SCALE", e2, scale=t.math("MULTIPLY", r, t.math("SINE", angle))))


def _across(t, direction):
    """Two unit vectors across ``direction``: horizontal first (world X when the run is vertical)."""
    side = vmath(t, "CROSS_PRODUCT", direction, UP)
    vertical = t.compare("LESS_THAN", vmath(t, "LENGTH", side), 1e-6)
    side = t.out(t.node("GeometryNodeSwitch", {"Switch": vertical, "False": side, "True": (1.0, 0.0, 0.0)},
                        input_type="VECTOR"))
    e1 = vmath(t, "NORMALIZE", side)
    return e1, vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", e1, direction))


def _points(t, total):
    return t.out(t.node("GeometryNodePoints", {"Count": total}))


def _to_mesh(t, curves, inputs, radius):
    curves = t.out(t.node("GeometryNodeSetCurveRadius", {"Curve": curves, "Radius": radius}))
    profile = t.out(t.node("GeometryNodeCurvePrimitiveCircle", {"Resolution": t.out(inputs, "Sides"), "Radius": 1.0},
                           mode="RADIUS"), "Curve")
    node = t.node("GeometryNodeCurveToMesh", {"Curve": curves, "Profile Curve": profile, "Fill Caps": True})
    if "Scale" in node.inputs:   # Blender 5: the profile's scale is an input, the radius no longer implied.
        t.set(node, "Scale", t.out(t.node("GeometryNodeInputRadius")))
    return t.out(node)


def _finish(t, tree, inputs, meshes, sockets, menus):
    t.next_column()
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in [t.out(inputs, "Geometry")] + list(meshes):
        tree.links.new(geometry, t.socket(join, "Geometry"))
    output = t.node("NodeGroupOutput")
    tree.links.new(t.out(join), output.inputs[0])
    for name, value in menus:
        menu_default(tree, sockets, name, value)
    return tree


def build_cables(anchors, name=CABLES_GROUP):
    """A new cables group for ``anchors`` (2 to MAX_ANCHORS) anchor inputs."""
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, dict(anchor_inputs(anchors), **CABLE_INPUTS))
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    spans, positions = anchors - 1, _anchor_positions(t, inputs, anchors)
    count, res = t.out(inputs, "Count"), t.out(inputs, "Resolution")
    per_span = t.math("MULTIPLY", count, res)
    t.next_column()
    index = t.out(t.node("GeometryNodeInputIndex"))
    span = _int(t, t.math("DIVIDE", index, per_span))
    cable = _int(t, t.math("DIVIDE", t.math("FLOORED_MODULO", index, per_span), res))
    step = t.math("FLOORED_MODULO", index, res)
    param = t.math("DIVIDE", step, t.math("SUBTRACT", res, 1.0))
    start, end = _pick(t, positions, span), _pick(t, positions, t.math("ADD", span, 1.0))
    e1, e2 = _across(t, vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", positions[-1], positions[0])))
    seed = t.out(inputs, "Seed")
    stride = float(detail_spec.MAX_ANCHORS + 1)
    spread = t.out(inputs, "Spread")
    t.next_column()
    a = vmath(t, "ADD", start, _disc(t, seed, t.math("MULTIPLY_ADD", cable, stride, span), spread, e1, e2))
    b = vmath(t, "ADD", end, _disc(t, seed, t.math("MULTIPLY_ADD", cable, stride, t.math("ADD", span, 1.0)),
                                   spread, e1, e2))
    run = t.math("MULTIPLY_ADD", span, detail_spec.MAX_CABLES, cable)   # One id per cable and span.
    vary = random_float(t, -1.0, 1.0, t.math("ADD", seed, 707.0), run)
    ratio = t.math("MAXIMUM", t.math("MULTIPLY", t.out(inputs, "Sag"),
                                     t.math("MULTIPLY_ADD", vary, t.out(inputs, "Sag Variation"), 1.0)), 0.0)
    chord = t.out(t.node("ShaderNodeMix", {"Factor": param, "A": a, "B": b}, data_type="VECTOR"), "Result")
    length = vmath(t, "DISTANCE", a, b)
    t.next_column()
    drop = t.math("MULTIPLY", _catenary_drop(t, param, ratio), t.math("MULTIPLY", ratio, length))
    hanging = vmath(t, "ADD", chord, vmath(t, "SCALE", (0.0, 0.0, -1.0), scale=drop))
    thick = random_float(t, -1.0, 1.0, t.math("ADD", seed, 808.0), run)
    radius = t.math("MULTIPLY", t.out(inputs, "Radius"),
                    t.math("MAXIMUM", t.math("MULTIPLY_ADD", thick, t.out(inputs, "Radius Variation"), 1.0), 0.05))
    surface = _surface(t, inputs)
    t.next_column()
    position = menu_switch(t, t.out(inputs, "Rest"), dict(zip(RESTS, (
        hanging, _drape(t, hanging, surface, radius), _hug(t, chord, surface, radius)))), "VECTOR")
    points = t.out(t.node("GeometryNodeSetPosition", {"Geometry": _points(t, t.math("MULTIPLY", per_span, spans)),
                                                      "Position": position}))
    capture = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    capture.capture_items.new("FLOAT", "Radius")
    t.set(capture, "Geometry", points)
    t.set(capture, "Radius", radius)
    curves = t.out(t.node("GeometryNodePointsToCurves", {"Points": t.out(capture, "Geometry"),
                                                         "Curve Group ID": _int(t, t.math("DIVIDE", index, res)),
                                                         "Weight": index}))
    curves = store(t, curves, detail_spec.CABLE_ATTRIBUTE,
                   t.math("ADD", t.out(t.node("GeometryNodeInputIndex")), 1.0), domain="CURVE")
    mesh = _to_mesh(t, curves, inputs, t.out(capture, "Radius"))
    return _finish(t, tree, inputs, [mesh], sockets, [("Rest", "Free")])


def build_pipes(anchors, name=PIPES_GROUP):
    """A new pipes group for ``anchors`` (2 to MAX_ANCHORS) anchor inputs."""
    from .detail_pipe_nodes import pipes
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, dict(anchor_inputs(anchors), **PIPE_INPUTS))
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    mesh = pipes(t, inputs, _anchor_positions(t, inputs, anchors))
    return _finish(t, tree, inputs, [mesh], sockets, [("Route", "Direct")])
