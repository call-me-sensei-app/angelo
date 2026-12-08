# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Panel detail as Geometry Nodes, written by code (doc/angelo/detail_kit.rst). No node-group file ships.

``build_panels()`` makes one new ``Angelo Panels`` group, never editing an existing one. It works in the frame its
``Axis X``/``Y``/``Z`` inputs give (the operator sets them to the object's world axes when it adds the modifier, so
sizes are world metres and ``Direction`` a world direction as the object stood then; the group reads no live
transform, so moving, rotating or animating the object never re-evaluates or reshuffles the detail) and hands the
result back in the object's space. A frame with a negative determinant (a mirrored object) flips the faces there and
back, so raises and greebles stay outward. Input carrying instances passes through unchanged with the warning. On
the faces its ``Faces`` menu chooses (all, those facing
``Direction`` within ``Angle``, or those an attribute named ``Attribute`` marks; the operator's SELECTED writes one
such attribute per modifier) it:

1. triangulates n-gons (``detail_spec.NGON`` corners and more, so concave ones split cleanly) and quads that are
   not strictly convex (concave or degenerate, split as Blender draws them), cuts each long quad
   (``detail_spec.STRIP_RATIO`` or more times longer than wide) into near-square strips along its own two long edges
   (so they tile any quad shape), then splits each face
   whose area is over the panel size's square, ``detail_spec.MAX_LEVELS`` times at most, the threshold for each face
   scaled by 4^(variation x (2 r - 1)) with r random per face and level, so ``Variation`` 0 is an even grid and 1 a
   mix of large and small panels. A split that would pass ``detail_spec.MAX_PANELS`` faces is not made (and a
   chosen region already over it passes through unchanged): the node shows a warning and marks every output face
   ``detail_spec.CAPPED_ATTRIBUTE``, so a live edit of the modifier stays bounded too;
2. extrudes every panel by nothing and moves its top's edges in by ``Gap`` (``detail_inset``: a ring inside
   the panel, the floor between panels);
3. raises ``Raise Chance`` of the panels by 35-100 % of ``Depth`` and recesses ``Recess Chance`` by 30-70 %, the
   last ``Bevel`` share of a raise chamfered (45 degrees on a rectangle's edges, unclamped, ``detail_inset``);
4. puts a greeble piece (``detail_pieces``) on ``Greeble Chance`` of the panel tops, sized by ``Greeble Min``/``Max``
   of the panel's width and up to ``Depth`` tall, aligned to the panel's first edge.

Every output face carries ``detail_spec.ROLE_ATTRIBUTE`` (base, floor, wall, top, greeble), and the faces not chosen
pass through unchanged. All randomness is seeded by ``Seed``.
"""

import math

import bpy

from . import detail_inset, detail_pieces, detail_quads, detail_spec
from .scatter_nodes import _Tree as Tree   # The shared column-laid node writer (scatter, panels, cables).

PANELS_GROUP = "Angelo Panels"
FACE_CHOICES = ("All", "Facing", "Attribute")   # The modifier's menu; detail_spec.FACES maps by FACE_CHOICE.
FACE_CHOICE = {"ALL": "All", "SELECTED": "Attribute", "FACING": "Facing", "ATTRIBUTE": "Attribute"}
LIMIT_WARNING = "Over the panel limit or instanced input: nothing added"   # i18n: node data, shown as written
ROLES = detail_spec.ROLES

# name: (socket type, default, min, max, subtype): the modifier's inputs, read by the operator and the card.
PANEL_INPUTS = {
    "Geometry": ("NodeSocketGeometry", None, None, None, None),
    "Faces": ("NodeSocketMenu", "All", None, None, None),
    "Direction": ("NodeSocketVector", (0.0, 0.0, 1.0), None, None, "DIRECTION"),
    "Angle": ("NodeSocketFloat", math.radians(30.0), 0.0, math.pi, "ANGLE"),
    "Attribute": ("NodeSocketString", "", None, None, None),
    "Panel Size": ("NodeSocketFloat", 0.25, 1e-4, 1e4, "DISTANCE"),
    "Variation": ("NodeSocketFloat", 0.5, 0.0, 1.0, "FACTOR"),
    "Gap": ("NodeSocketFloat", 0.01, 0.0, 1e3, "DISTANCE"),
    "Depth": ("NodeSocketFloat", 0.03, 0.0, 1e3, "DISTANCE"),
    "Raise Chance": ("NodeSocketFloat", 0.6, 0.0, 1.0, "FACTOR"),
    "Recess Chance": ("NodeSocketFloat", 0.15, 0.0, 1.0, "FACTOR"),
    "Bevel": ("NodeSocketFloat", 0.25, 0.0, 1.0, "FACTOR"),
    "Greeble Chance": ("NodeSocketFloat", 0.35, 0.0, 1.0, "FACTOR"),
    "Greeble Min": ("NodeSocketFloat", 0.25, 0.05, 0.95, "FACTOR"),
    "Greeble Max": ("NodeSocketFloat", 0.6, 0.05, 0.95, "FACTOR"),
    "Seed": ("NodeSocketInt", 0, 0, 2 ** 31 - 1, None),
    "Axis X": ("NodeSocketVector", (1.0, 0.0, 0.0), None, None, None),   # The frame: the object's world axes at Add.
    "Axis Y": ("NodeSocketVector", (0.0, 1.0, 0.0), None, None, None),
    "Axis Z": ("NodeSocketVector", (0.0, 0.0, 1.0), None, None, None),
}
FRAME = ("Axis X", "Axis Y", "Axis Z")
OUTPUTS = (("Geometry", "NodeSocketGeometry"),)


def interface(tree, inputs, outputs=OUTPUTS):
    """The group's sockets from an ``{name: (type, default, min, max, subtype)}`` table (menus get their default
    once their Menu Switch is linked, ``menu_default``)."""
    sockets = {}
    for name, (kind, default, low, high, subtype) in inputs.items():
        socket = tree.interface.new_socket(name, in_out="INPUT", socket_type=kind)
        if subtype and hasattr(socket, "subtype"):
            socket.subtype = subtype   # How the modifier shows it (degrees, metres, a slider); cosmetic.
        if default is not None and kind != "NodeSocketMenu":
            socket.default_value = default
        if low is not None:
            socket.min_value, socket.max_value = low, high
        sockets[name] = socket
    for name, kind in outputs:
        tree.interface.new_socket(name, in_out="OUTPUT", socket_type=kind)
    return sockets


def menu_switch(t, menu, items, data_type):
    """A Menu Switch whose items are ``items`` ({name: value}), driven by the group input socket ``menu``."""
    node = t.node("GeometryNodeMenuSwitch", data_type=data_type)
    node.enum_items.clear()
    for name in items:
        node.enum_items.new(name)
    t.set(node, "Menu", menu)
    for index, value in enumerate(items.values()):
        t.set(node, 1 + index, value)
    return t.out(node)


def menu_default(tree, sockets, name, value):
    tree.interface_update(bpy.context)
    sockets[name].default_value = value


def vmath(t, operation, a, b=None, scale=None):
    node = t.node("ShaderNodeVectorMath", operation=operation)
    t.set(node, 0, a)
    if b is not None:
        t.set(node, 1, b)
    if scale is not None:
        t.set(node, "Scale", scale)
    return t.out(node, "Value" if operation in {"DOT_PRODUCT", "LENGTH", "DISTANCE"} else "Vector")


def random_float(t, low, high, seed, ident=None):
    inputs = {"Min": low, "Max": high, "Seed": seed}
    if ident is not None:
        inputs["ID"] = ident
    return t.out(t.node("FunctionNodeRandomValue", inputs, data_type="FLOAT"))


def store(t, geometry, name, value, selection=True, data_type="INT", domain="FACE"):
    return t.out(t.node("GeometryNodeStoreNamedAttribute", {"Geometry": geometry, "Selection": selection,
                                                            "Name": name, "Value": value},
                        data_type=data_type, domain=domain))


def _frame(t, inputs):
    """The frame matrix from the Axis X/Y/Z inputs (its columns), its inverse, and whether it mirrors."""
    node = t.node("FunctionNodeCombineMatrix")
    for column, name in enumerate(FRAME, start=1):
        xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(inputs, name)})
        for row, part in enumerate("XYZ", start=1):
            t.set(node, "Column %d Row %d" % (column, row), t.out(xyz, part))
        t.set(node, "Column %d Row 4" % column, 0.0)
    for row in (1, 2, 3):
        t.set(node, "Column 4 Row %d" % row, 0.0)
    t.set(node, "Column 4 Row 4", 1.0)
    matrix = t.out(node)
    determinant = t.out(t.node("FunctionNodeMatrixDeterminant", {"Matrix": matrix}))
    mirrored = t.compare("LESS_THAN", determinant, 0.0)
    invert = t.node("FunctionNodeInvertMatrix", {"Matrix": matrix})
    return matrix, t.out(invert, "Matrix"), mirrored, t.out(invert, "Invertible")


def _flip(t, mesh, mirrored):
    """Faces flipped when the frame mirrors: a mirrored transform turns winding normals inward."""
    return t.out(t.node("GeometryNodeFlipFaces", {"Mesh": mesh, "Selection": mirrored}))


def transform(t, geometry, matrix):
    node = t.node("GeometryNodeTransform", {"Geometry": geometry})
    t.set(node, "Mode", "Matrix")
    t.set(node, "Transform", matrix)
    return t.out(node)


def _chosen(t, inputs, inverse):
    """The Faces menu's choice as a boolean face field on the object's own mesh; normals are compared in world space
    (the inverse transpose of the object's matrix), as the operator's estimate compares them."""
    normal = t.out(t.node("GeometryNodeInputNormal"), "True Normal")   # Geometric, as the estimate reads it.
    normals = t.out(t.node("FunctionNodeTransposeMatrix", {"Matrix": inverse}), "Matrix")
    world = vmath(t, "NORMALIZE", t.out(t.node("FunctionNodeTransformDirection", {"Direction": normal,
                                                                                  "Transform": normals})))
    cosine = vmath(t, "DOT_PRODUCT", world, vmath(t, "NORMALIZE", t.out(inputs, "Direction")))
    facing = t.compare("GREATER_EQUAL", cosine, t.math("SUBTRACT", t.math("COSINE", t.out(inputs, "Angle")), 1e-6))
    named = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": t.out(inputs, "Attribute")},
                         data_type="FLOAT"), "Attribute")
    by_name = t.compare("GREATER_THAN", named, 0.5)
    return menu_switch(t, t.out(inputs, "Faces"), dict(zip(FACE_CHOICES, (True, facing, by_name))), "BOOLEAN")


def _face_count(t, geometry):
    return t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": geometry}), "Face Count")


def _corners(t):
    return t.out(t.node("GeometryNodeCornersOfFace", {"Face Index": t.out(t.node("GeometryNodeInputIndex"))}),
                 "Total")


def _quadtree(t, region, inputs):
    """Split faces over the panel size's square, MAX_LEVELS times at most, with a seeded threshold per face. A level
    whose split would pass MAX_PANELS faces (a k-cornered face becomes k) is not made; the second output is True
    when that stopped one."""
    size = t.out(inputs, "Panel Size")
    square = t.math("MULTIPLY", size, size)
    capped = False
    for level in range(detail_spec.MAX_LEVELS):
        t.next_column()
        r = random_float(t, -1.0, 1.0, t.math("ADD", t.out(inputs, "Seed"), 17.0 * level + 3.0))
        factor = t.math("POWER", 4.0, t.math("MULTIPLY", t.out(inputs, "Variation"), r))
        area = t.out(t.node("GeometryNodeInputMeshFaceArea"), "Area")
        split = t.compare("GREATER_THAN", area, t.math("MULTIPLY", square, t.math("MULTIPLY", factor,
                                                                              1.0 + detail_spec.SIZE_SLACK)))
        extra = t.node("GeometryNodeAttributeStatistic", {"Geometry": region, "Selection": split,
                                                          "Attribute": t.math("SUBTRACT", _corners(t), 1.0)},
                       data_type="FLOAT", domain="FACE")
        predicted = t.math("ADD", _face_count(t, region), t.out(extra, "Sum"))
        over = t.compare("GREATER_THAN", predicted, float(detail_spec.MAX_PANELS))
        capped = over if capped is False else t.boolean("OR", capped, over)
        parts = t.node("GeometryNodeSeparateGeometry", {"Geometry": region, "Selection": split}, domain="FACE")
        finer = t.out(t.node("GeometryNodeSubdivideMesh", {"Mesh": t.out(parts, "Selection"), "Level": 1}))
        join = t.node("GeometryNodeJoinGeometry")
        t.tree.links.new(t.out(parts, "Inverted"), t.socket(join, "Geometry"))
        t.tree.links.new(finer, t.socket(join, "Geometry"))
        region = t.out(t.node("GeometryNodeSwitch", {"Switch": over, "False": t.out(join), "True": region},
                              input_type="GEOMETRY"))
    return region, capped


def _axes(t, mesh):
    """Each face's two axes (its first edge, and across it in its plane) and its width along each, captured on
    ``mesh`` so a scale along one axis leaves the other's values as they were."""
    points, first = _first_edge(t)
    for sample in points:
        t.set(sample.node, "Geometry", mesh)
    corner = t.out(t.node("GeometryNodeCornersOfFace", {"Sort Index": 2}), "Corner Index")
    vertex = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": corner}), "Vertex Index")
    third = t.out(t.node("GeometryNodeSampleIndex", {"Geometry": mesh, "Value": t.out(t.node(
        "GeometryNodeInputPosition")), "Index": vertex}, data_type="FLOAT_VECTOR", domain="POINT"))
    normal = t.out(t.node("GeometryNodeInputNormal"), "True Normal")
    second = vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", normal, first))
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    for name, kind in (("First", "VECTOR"), ("Second", "VECTOR"), ("Length", "FLOAT"), ("Width", "FLOAT")):
        capture.capture_items.new(kind, name)
    t.set(capture, "Geometry", mesh)
    t.set(capture, "First", first)
    t.set(capture, "Second", second)
    t.set(capture, "Length", vmath(t, "DISTANCE", points[1], points[0]))
    t.set(capture, "Width", t.math("ABSOLUTE", vmath(t, "DOT_PRODUCT", vmath(t, "SUBTRACT", third, points[1]),
                                                     second)))
    return t.out(capture, "Geometry"), {name: t.out(capture, name) for name in ("First", "Second", "Length", "Width")}


def _pick(t, switch, false, true, kind="VECTOR"):
    return t.out(t.node("GeometryNodeSwitch", {"Switch": switch, "False": false, "True": true}, input_type=kind))


def _strips(t, region):
    """Each quad at least STRIP_RATIO times longer than wide as round(ratio) strips along its length (at most
    MAX_STRIPS), so a long face makes square panels, not slivers; other faces as they are. A quad's length and width
    are the means of its two opposite edge pairs (corners 0-1 with 3-2, and 1-2 with 0-3), and strip i of n takes
    its corners at i/n and (i+1)/n along the two long edges, so the strips tile any convex quad exactly (a
    trapezoid, a skewed or tapered side) and never leave it (bent quads were triangulated before, detail_quads.bent).
    Every face comes out on its own, which the panels are anyway.
    When the strips would pass MAX_PANELS faces the region is left as it is; the second output is True then."""
    c0, c1, c2, c3 = detail_quads.corners(t, region)
    along = t.math("MULTIPLY", t.math("ADD", vmath(t, "DISTANCE", c0, c1), vmath(t, "DISTANCE", c3, c2)), 0.5)
    across = t.math("MULTIPLY", t.math("ADD", vmath(t, "DISTANCE", c1, c2), vmath(t, "DISTANCE", c0, c3)), 0.5)
    first_long = t.compare("GREATER_EQUAL", along, across)
    ratio = t.math("DIVIDE", t.math("MAXIMUM", along, across),
                   t.math("MAXIMUM", t.math("MINIMUM", along, across), 1e-9))
    quad = t.compare("EQUAL", _corners(t), 4.0)
    slack = detail_spec.SIZE_SLACK   # A 2:1 or 2.5:1 face lands on one side whatever noise a transform left.
    long_quad = t.boolean("AND", quad, t.compare("GREATER_EQUAL", ratio, detail_spec.STRIP_RATIO * (1.0 - slack)))
    count = t.math("MINIMUM", t.math("FLOOR", t.math("MULTIPLY_ADD", ratio, 1.0 + slack, 0.5)),
                   float(detail_spec.MAX_STRIPS))
    count = _pick(t, long_quad, 1.0, count, "FLOAT")
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    items = (("Count", "FLOAT", count), ("Along", "FLOAT", _pick(t, first_long, 0.0, 1.0, "FLOAT")),
             ("C0", "VECTOR", c0), ("C1", "VECTOR", c1), ("C2", "VECTOR", c2), ("C3", "VECTOR", c3))
    for name, kind, _value in items:
        capture.capture_items.new(kind, name)
    t.set(capture, "Geometry", region)
    for name, _kind, value in items:
        t.set(capture, name, value)
    count, along_rails = t.out(capture, "Count"), t.compare("GREATER_THAN", t.out(capture, "Along"), 0.5)
    c0, c1, c2, c3 = (t.out(capture, name) for name in ("C0", "C1", "C2", "C3"))
    extra = t.node("GeometryNodeAttributeStatistic", {"Geometry": t.out(capture, "Geometry"),
                                                      "Attribute": t.math("SUBTRACT", count, 1.0)},
                   data_type="FLOAT", domain="FACE")
    over = t.compare("GREATER_THAN", t.math("ADD", _face_count(t, region), t.out(extra, "Sum")),
                     float(detail_spec.MAX_PANELS))
    t.next_column()
    copies = t.node("GeometryNodeDuplicateElements", {"Geometry": t.out(capture, "Geometry"), "Amount": count},
                    domain="FACE")
    # Per point (each copy owns its corners, so the face values read at a point are its own face's): corner k of
    # strip i lies on a long edge, at i/n (start side) or (i+1)/n (end side) along it.
    corner = t.out(t.node("GeometryNodeCornersOfVertex", {"Sort Index": 0}), "Corner Index")
    k = t.out(t.node("GeometryNodeFaceOfCorner", {"Corner Index": corner}), "Index in Face")
    first, second, third, fourth = (t.compare("EQUAL", k, float(n)) for n in range(4))
    start = t.math("DIVIDE", t.out(copies, "Duplicate Index"), count)
    end = t.math("DIVIDE", t.math("ADD", t.out(copies, "Duplicate Index"), 1.0), count)
    # Rails 0-1 and 3-2 long: corners 0, 1 on rail 0-1, corners 3, 2 on rail 3-2; corners 1, 2 at the end side.
    # Rails 0-3 and 1-2 long: corners 0, 3 on rail 0-3, corners 1, 2 on rail 1-2; corners 2, 3 at the end side.
    low = t.boolean("OR", first, second)
    rail0 = _pick(t, along_rails, _pick(t, t.boolean("OR", first, fourth), c1, c0), _pick(t, low, c3, c0))
    rail1 = _pick(t, along_rails, _pick(t, t.boolean("OR", first, fourth), c2, c3), _pick(t, low, c2, c1))
    at_end = _pick(t, along_rails, t.boolean("OR", third, fourth), t.boolean("OR", second, third), "BOOLEAN")
    share = _pick(t, at_end, start, end, "FLOAT")
    position = vmath(t, "ADD", rail0, vmath(t, "SCALE", vmath(t, "SUBTRACT", rail1, rail0), scale=share))
    cut = t.out(t.node("GeometryNodeSetPosition", {"Geometry": t.out(copies, "Geometry"),
                                                   "Selection": t.compare("GREATER_THAN", count, 1.5),
                                                   "Position": position}))
    return _pick(t, over, cut, region, "GEOMETRY"), over


def _inset(t, mesh, selection, distance):
    """Move the selected faces' edges in by ``distance``, never out of them (``detail_inset``)."""
    return detail_inset.inset(t, mesh, selection, distance)


def _extrude(t, mesh, selection, offset_scale):
    """Extrude each selected face on its own along its geometric normal (True Normal, set explicitly: the implicit
    Offset reads custom shading normals, which would move a panel sideways)."""
    node = t.node("GeometryNodeExtrudeMesh", {"Mesh": mesh, "Selection": selection, "Offset Scale": offset_scale,
                                              "Individual": True,
                                              "Offset": t.out(t.node("GeometryNodeInputNormal"), "True Normal")},
                  mode="FACES")
    return t.out(node, "Mesh"), t.out(node, "Top"), t.out(node, "Side")


def _role(name):
    return ROLES[name]


def _panels(t, region, inputs):
    """Inset, raise or recess, chamfer: the panels, every face tagged with its role."""
    t.next_column()
    mesh, top, side = _extrude(t, region, True, 0.0)
    mesh = _inset(t, mesh, top, t.out(inputs, "Gap"))
    mesh = store(t, mesh, detail_spec.ROLE_ATTRIBUTE, _role("floor"), side)
    mesh = store(t, mesh, detail_spec.ROLE_ATTRIBUTE, _role("top"), top)
    t.next_column()
    seed = t.out(inputs, "Seed")
    roll = random_float(t, 0.0, 1.0, t.math("ADD", seed, 101.0))
    size = random_float(t, 0.0, 1.0, t.math("ADD", seed, 202.0))
    depth = t.out(inputs, "Depth")
    raise_chance, recess_chance = t.out(inputs, "Raise Chance"), t.out(inputs, "Recess Chance")
    raised = t.compare("LESS_THAN", roll, raise_chance)
    recessed = t.compare("GREATER_EQUAL", roll, t.math("SUBTRACT", 1.0, recess_chance))
    recessed = t.boolean("AND", recessed, t.boolean("NOT", raised))
    up = t.math("MULTIPLY", depth, t.math("MULTIPLY_ADD", size, 0.65, 0.35))
    down = t.math("MULTIPLY", depth, t.math("MULTIPLY_ADD", size, -0.4, -0.3))
    height = t.out(t.node("GeometryNodeSwitch", {"Switch": raised, "False": t.out(t.node(
        "GeometryNodeSwitch", {"Switch": recessed, "False": 0.0, "True": down}, input_type="FLOAT")),
        "True": up}, input_type="FLOAT"))
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    capture.capture_items.new("FLOAT", "Height")
    t.set(capture, "Geometry", mesh)
    t.set(capture, "Height", height)
    mesh, height = t.out(capture, "Geometry"), t.out(capture, "Height")
    moving = t.boolean("AND", top, t.compare("GREATER_THAN", t.math("ABSOLUTE", height), 1e-9))
    # A panel whose Blender normal cannot be trusted (collinear corners, a sliver, a normal rounded away to the +Z
    # fallback: detail_quads.degenerate, scale-free) never rises or sinks: it would extrude sideways out of its face.
    moving = t.boolean("AND", moving, t.boolean("NOT", detail_quads.degenerate(t, mesh)))
    bevel = t.out(inputs, "Bevel")
    straight = t.math("MULTIPLY", height, t.math("SUBTRACT", 1.0, bevel))
    t.next_column()
    mesh, top2, side2 = _extrude(t, mesh, moving, straight)
    mesh = store(t, mesh, detail_spec.ROLE_ATTRIBUTE, _role("wall"), side2)
    chamfer = t.math("MULTIPLY", height, bevel)
    beveled = t.boolean("AND", top2, t.compare("GREATER_THAN", t.math("ABSOLUTE", chamfer), 1e-9))
    mesh, top3, side3 = _extrude(t, mesh, beveled, chamfer)
    mesh = _inset(t, mesh, top3, t.math("ABSOLUTE", chamfer))
    mesh = store(t, mesh, detail_spec.ROLE_ATTRIBUTE, _role("wall"), side3)
    return mesh


def _first_edge(t):
    """Each face's first edge direction (corner 0 to corner 1), a tangent the greebles line up with."""
    corners = []
    for sort in (0, 1):
        corner = t.out(t.node("GeometryNodeCornersOfFace", {"Sort Index": sort}), "Corner Index")
        vertex = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": corner}), "Vertex Index")
        corners.append(vertex)
    position = t.out(t.node("GeometryNodeInputPosition"))
    points = [t.out(t.node("GeometryNodeSampleIndex", {"Value": position, "Index": vertex},
                           data_type="FLOAT_VECTOR", domain="POINT")) for vertex in corners]
    return points, vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", points[1], points[0]))


def _greebles(t, mesh, inputs):
    """Greeble pieces on some panel tops, realized, tagged ``greeble``."""
    t.next_column()
    role = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": detail_spec.ROLE_ATTRIBUTE}, data_type="INT"),
                 "Attribute")
    is_top = t.out(t.node("FunctionNodeCompare", {"A": role, "B": _role("top")}, data_type="INT",
                          operation="EQUAL"))
    seed = t.out(inputs, "Seed")
    lucky = t.compare("LESS_THAN", random_float(t, 0.0, 1.0, t.math("ADD", seed, 303.0)),
                      t.out(inputs, "Greeble Chance"))
    mesh, axes = _axes(t, mesh)   # A greeble fits the panel's narrower side, so slivers get slim pieces.
    square, rho = detail_inset.face_shape(t, mesh)
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    for name, kind in (("Normal", "VECTOR"), ("Square", "BOOLEAN"), ("Rho", "FLOAT")):
        capture.capture_items.new(kind, name)
    t.set(capture, "Geometry", mesh)
    t.set(capture, "Normal", t.out(t.node("GeometryNodeInputNormal"), "True Normal"))   # Never custom normals.
    t.set(capture, "Square", square)
    t.set(capture, "Rho", rho)
    width = t.math("MINIMUM", axes["Length"], axes["Width"])
    seated = t.boolean("AND", t.boolean("AND", is_top, lucky),
                       t.boolean("NOT", detail_quads.degenerate(t, t.out(capture, "Geometry"))))
    points = t.out(t.node("GeometryNodeMeshToPoints", {"Mesh": t.out(capture, "Geometry"), "Selection": seated},
                          mode="FACES"))   # No piece on a degenerate top (detail_quads.degenerate).
    # The points carry the tops' role; left on, it would become an instance attribute that realizing writes over
    # the pieces' own face role, moving the role to the point domain for the whole joined mesh.
    points = t.out(t.node("GeometryNodeRemoveAttribute", {"Geometry": points, "Name": detail_spec.ROLE_ATTRIBUTE}))
    t.next_column()
    rotation = t.out(t.node("FunctionNodeAxesToRotation", {"Primary Axis": t.out(capture, "Normal"),
                                                           "Secondary Axis": axes["First"]},
                            primary_axis="Z", secondary_axis="X"))
    share = random_float(t, t.out(inputs, "Greeble Min"), t.out(inputs, "Greeble Max"), t.math("ADD", seed, 404.0))
    across = t.math("MULTIPLY", width, share)
    # On any panel but a rectangle, a piece's half-diagonal stays inside the circle of radius rho about the panel's
    # centre, so it never leaves the panel (rectangles keep their width-based size, as before).
    fits = t.math("MINIMUM", across, t.math("MULTIPLY", t.out(capture, "Rho"), detail_inset.GREEBLE_FIT))
    across = t.out(t.node("GeometryNodeSwitch", {"Switch": t.out(capture, "Square"), "False": fits, "True": across},
                          input_type="FLOAT"))
    tall = t.math("MULTIPLY", t.out(inputs, "Depth"), random_float(t, 0.3, 0.9, t.math("ADD", seed, 505.0)))
    scale = t.out(t.node("ShaderNodeCombineXYZ", {"X": across, "Y": across, "Z": tall}))
    pieces = detail_pieces.library(t)
    pick = t.math("FLOOR", random_float(t, 0.0, detail_pieces.COUNT - 1e-3, t.math("ADD", seed, 606.0)))
    instances = t.node("GeometryNodeInstanceOnPoints", {"Points": points, "Instance": pieces, "Pick Instance": True,
                                                        "Instance Index": pick, "Rotation": rotation,
                                                        "Scale": scale})
    number = t.math("ADD", t.out(t.node("GeometryNodeInputIndex")), 1.0)
    numbered = store(t, t.out(instances), detail_spec.PIECE_ATTRIBUTE, number, domain="INSTANCE")
    return t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": numbered}))


def build_panels(name=PANELS_GROUP):
    """A new panels node group (see the module's docstring), usable as a modifier and as an asset."""
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, PANEL_INPUTS)
    for name in FRAME:   # Set by the operator and kept by detail_frame; never a person's control.
        sockets[name].hide_in_modifier = True
        # i18n: node data, shown as written
        sockets[name].description = "The object's world axis when the detail was added (kept through Apply)"
    t = Tree(tree)
    inputs = t.node("NodeGroupInput")
    source = t.out(inputs, "Geometry")
    matrix, inverse, mirrored, invertible = _frame(t, inputs)
    parts = t.node("GeometryNodeSeparateGeometry", {"Geometry": source, "Selection": _chosen(t, inputs, inverse)},
                   domain="FACE")
    base = t.out(parts, "Inverted")
    instanced = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": source},
                                                       component="INSTANCES"), "Instance Count"), 0.0)
    t.next_column()
    region = t.out(parts, "Selection")
    # Bent quads (convex or not in the frame, where strips and insets are built) split as Blender draws them: which
    # diagonal folds is read in the object's own space (before the frame), as Blender's drawing and the estimate's
    # loop triangles read it. Apply Scale re-reads it, so a non-planar quad's split can change then (doc "Limits").
    for method, folded in (("Fixed", False), ("Fixed Alternate", True)):
        folds = detail_quads.folds_02(t, region)
        triangulate = t.node("GeometryNodeTriangulate", {"Mesh": region, "Selection": t.boolean(
            "AND", detail_quads.bent(t, region, matrix), folds if folded else t.boolean("NOT", folds))})
        t.set(triangulate, "Quad Method", method)
        region = t.out(triangulate)
    region = _flip(t, transform(t, region, matrix), mirrored)
    region = t.out(t.node("GeometryNodeTriangulate", {"Mesh": region, "Selection": t.compare(
        "GREATER_EQUAL", _corners(t), float(detail_spec.NGON))}))
    too_many = t.boolean("OR", instanced, t.compare("GREATER_THAN", _face_count(t, region),
                                                    float(detail_spec.MAX_PANELS)))
    region, strips_over = _strips(t, region)
    region, capped = _quadtree(t, region, inputs)
    capped = t.boolean("OR", capped, strips_over)
    panels = _panels(t, region, inputs)
    panels = t.out(t.node("GeometryNodeSetShadeSmooth", {"Geometry": panels, "Shade Smooth": False},
                          domain="FACE"))
    greebles = _greebles(t, panels, inputs)
    t.next_column()
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in (panels, greebles):
        tree.links.new(geometry, t.socket(join, "Geometry"))
    detail = _flip(t, transform(t, t.out(join), inverse), mirrored)
    t.next_column()
    over = t.out(t.node("GeometryNodeSwitch", {"Switch": too_many, "False": capped, "True": True},
                        input_type="BOOLEAN"))   # Lazy: a region over the limit is never split to find out.
    warning = t.node("GeometryNodeWarning", {"Show": over,
                                             "Message": LIMIT_WARNING}, warning_type="WARNING")
    shown = t.out(warning, "Show")   # Read below, so the warning is evaluated and shows on the modifier.
    detail = t.out(t.node("GeometryNodeSwitch", {"Switch": too_many, "False": detail,
                                                 "True": t.out(parts, "Selection")},
                          input_type="GEOMETRY"))   # A region over the limit passes through as it came.
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in (store(t, base, detail_spec.ROLE_ATTRIBUTE, _role("base")), detail):
        tree.links.new(geometry, t.socket(join, "Geometry"))
    marked = store(t, t.out(join), detail_spec.CAPPED_ATTRIBUTE, shown, data_type="BOOLEAN")
    whole = t.out(t.node("GeometryNodeSwitch", {"Switch": t.boolean("AND", shown, instanced), "False": marked,
                                                "True": source}, input_type="GEOMETRY"))   # Instances: all as it came.
    # A frame with no inverse (axes edited to a zero or lined-up set) never reaches the output: the input passes
    # through as it came, so no NaN position is ever made (Add and Blender's frame keeping refuse such frames).
    whole = t.out(t.node("GeometryNodeSwitch", {"Switch": invertible, "False": source, "True": whole},
                         input_type="GEOMETRY"))
    output = t.node("NodeGroupOutput")
    tree.links.new(whole, output.inputs[0])
    menu_default(tree, sockets, "Faces", "All")
    return tree
