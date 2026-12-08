# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fasteners, grilles and cloth as Geometry Nodes, written by code (doc/angelo/detail_kit.rst, "Fasteners, grilles
and cloth"). Each builder makes one new group, never editing an existing one.

Every group shares the panels' choice of faces and their frame (``detail_nodes``): the Faces menu chooses faces of the
object's own mesh, and sizes are world metres in the frame the Axis X/Y/Z inputs hold (the object's world axes at
Add, kept through Apply by ``detail_frame`` and Blender as for panels; the operator tags the group
``detail_frame.TAG``). Every input but the geometry is a single value (no field), so a live edit has one size to
check. The mesh that comes in is never split or rewritten: the fasteners add heads beside it, the grid kinds replace
only their own faces. What a group makes carries ``detail_pieces_spec.MADE_ATTRIBUTE`` (reset on the way in), so a
receipt counts this modifier's work, never a modifier's above it. Input holding instances passes through unchanged
with the warning; work over the kind's limit (``detail_pieces_spec``; a total that is not a number counts as over)
passes the mesh through unchanged with the warning, and every face carries ``detail_spec.CAPPED_ATTRIBUTE``.

* ``build_fasteners``: heads (``detail_pieces_shapes.fasteners``) at the corners of each chosen face's outline moved
  in by Margin, and with In Rows, Spacing apart between them, facing out along the face normal, lined up with their
  side and seeded a turn about their own axis (and a head for Mixed). A head is kept only where a ray along the face
  normal (each way, as far as the side is long) first meets its own face, and sits there: a moved-in outline that
  leaves a non-convex face, or a head another face hides, makes no head.
* ``build_grilles``: ``detail_pieces_grid``; ``build_cloth``: ``detail_pieces_cloth``.
"""

import math

import bpy

from . import detail_counts, detail_nodes, detail_pieces_shapes as shapes, detail_pieces_spec as spec, detail_spec
from .detail_nodes import FRAME, interface, menu_default, menu_switch, store, transform, vmath
from .scatter_nodes import _Tree as Tree

FASTENERS_GROUP, GRILLES_GROUP, CLOTH_GROUP = "Angelo Fasteners", "Angelo Grilles", "Angelo Cloth"
# The modifier's menus, in the spec's order; words of their own where a shorter one is already translated in another
# sense (a body's head, a table's rows, expansion slots).
HEAD_ITEMS = ("Rivet", "Screw", "Bolt", "Mixed")
LAYOUT_ITEMS = ("At Corners", "In Rows")
GRILLE_ITEMS = ("Round", "Square", "Vent Slots")
CLOTH_ITEMS = ("Squares", "Channels", "Diamonds")
MADE = spec.MADE_ATTRIBUTE
LIMIT_WARNING, FRAME_NOTE = detail_counts.PIECES_WARNING, detail_counts.FRAME_NOTE   # Translated where shown.
_FACE_INPUTS = {name: detail_nodes.PANEL_INPUTS[name] for name in ("Geometry", "Faces", "Direction", "Angle",
                                                                    "Attribute")}
_AXES = {name: detail_nodes.PANEL_INPUTS[name] for name in FRAME}
_SEED = ("NodeSocketInt", 0, 0, 2 ** 31 - 1, None)
FASTENER_INPUTS = dict(_FACE_INPUTS, **{
    "Fastener": ("NodeSocketMenu", "Screw", None, None, None),
    "Layout": ("NodeSocketMenu", "In Rows", None, None, None),
    "Size": ("NodeSocketFloat", 0.02, 1e-5, 1e3, "DISTANCE"),
    "Spacing": ("NodeSocketFloat", 0.08, 1e-5, 1e4, "DISTANCE"),
    "Margin": ("NodeSocketFloat", 0.02, 0.0, 1e3, "DISTANCE"),
    "Seed": _SEED}, **_AXES)
GRILLE_INPUTS = dict(_FACE_INPUTS, **{
    "Pattern": ("NodeSocketMenu", "Round", None, None, None),
    "Cell Size": ("NodeSocketFloat", 0.05, 1e-5, 1e4, "DISTANCE"),
    "Opening": ("NodeSocketFloat", 0.6, 0.05, 0.95, "FACTOR"),
    "Margin": ("NodeSocketFloat", 0.04, 0.0, 1e3, "DISTANCE"),
    "Depth": ("NodeSocketFloat", 0.025, 0.0, 1e3, "DISTANCE"),
    "Through": ("NodeSocketBool", False, None, None, None)}, **_AXES)
CLOTH_INPUTS = dict(_FACE_INPUTS, **{
    "Pattern": ("NodeSocketMenu", "Squares", None, None, None),
    "Cell Size": ("NodeSocketFloat", 0.1, 1e-5, 1e4, "DISTANCE"),
    "Puff": ("NodeSocketFloat", 0.02, 0.0, 1e3, "DISTANCE"),
    "Variation": ("NodeSocketFloat", 0.3, 0.0, 1.0, "FACTOR"),
    "Stitches": ("NodeSocketBool", True, None, None, None),
    "Seed": _SEED}, **_AXES)


# Each number input's own range, the same in every kind that has it (checked at import, never by an assert, which
# an optimized Python drops with the statement).
RANGES = {}
for _table in (FASTENER_INPUTS, GRILLE_INPUTS, CLOTH_INPUTS):
    for _name, (_kind, _default, _low, _high, _subtype) in _table.items():
        if _low is not None and RANGES.setdefault(_name, (_low, _high)) != (_low, _high):
            raise RuntimeError("detail pieces: %s has two ranges" % _name)


def new_tree(name, inputs):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, inputs)
    for socket_name, socket in sockets.items():
        if socket_name != "Geometry" and hasattr(socket, "structure_type"):
            socket.structure_type = "SINGLE"   # One value: no attribute or field can feed a size or a count.
    for axis in FRAME:   # Set by the operator and kept by detail_frame; never a person's control.
        sockets[axis].hide_in_modifier = True
        sockets[axis].description = FRAME_NOTE
    return tree, sockets, Tree(tree)


def over_limit(t, total, limit):
    """True when ``total`` is over ``limit`` or not a number (NaN compares false with everything)."""
    return t.boolean("NOT", t.compare("LESS_EQUAL", total, float(limit)))


def seeded(t, seed, salt, low, high, ident=None):
    """A random float in [low, high) per element, from the integer ``seed`` and a fixed ``salt`` (integer hashing
    only: every seed of the whole range gives its own stream)."""
    ident = t.out(t.node("GeometryNodeInputIndex")) if ident is None else ident
    hashed = t.out(t.node("FunctionNodeHashValue", {"Value": ident, "Seed": salt}, data_type="INT"))
    return t.out(t.node("FunctionNodeRandomValue", {"Min": low, "Max": high, "ID": hashed, "Seed": seed},
                        data_type="FLOAT"))


def mark(t, geometry):
    """``geometry`` made by this modifier: MADE on its faces."""
    return store(t, geometry, MADE, True, data_type="BOOLEAN", domain="FACE")


def geometric_normals(t, geometry):
    """Each face's unit normal from its corners (Newell's: the sum of corner cross products, captured per corner and
    read per face), never the shading normal a custom normal can change. Each cross product is taken relative to the
    face's first corner, so a face far from the origin loses no precision to its absolute coordinates (for a quad the
    sum is the cross product of its diagonals, Blender's own face normal, which the preflight reads). Returns the
    geometry and the face field."""
    position = t.out(t.node("GeometryNodeInputPosition"))
    index = t.out(t.node("GeometryNodeInputIndex"))
    here = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": index}), "Vertex Index")
    after = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": t.out(t.node(
        "GeometryNodeOffsetCornerInFace", {"Corner Index": index, "Offset": 1}), "Corner Index")}), "Vertex Index")
    face = t.out(t.node("GeometryNodeFaceOfCorner", {"Corner Index": index}), "Face Index")
    first = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": t.out(t.node(
        "GeometryNodeCornersOfFace", {"Face Index": face, "Sort Index": 0}), "Corner Index")}), "Vertex Index")
    origin, a, b = [t.out(t.node("GeometryNodeSampleIndex", {"Geometry": geometry, "Value": position, "Index": vertex},
                                 data_type="FLOAT_VECTOR", domain="POINT")) for vertex in (first, here, after)]
    capture = t.node("GeometryNodeCaptureAttribute", domain="CORNER")
    capture.capture_items.new("VECTOR", "Turn")
    t.set(capture, "Geometry", geometry)
    t.set(capture, "Turn", vmath(t, "CROSS_PRODUCT", vmath(t, "SUBTRACT", a, origin), vmath(t, "SUBTRACT", b, origin)))
    face = t.out(t.node("GeometryNodeFieldOnDomain", {"Value": t.out(capture, "Turn")}, domain="FACE",
                        data_type="FLOAT_VECTOR"))
    return t.out(capture, "Geometry"), vmath(t, "NORMALIZE", face)


def _chosen(t, inputs, inverse, normal):
    """The Faces menu's choice (``detail_nodes._chosen``'s rule) with ``normal`` the faces' geometric normal."""
    normals = t.out(t.node("FunctionNodeTransposeMatrix", {"Matrix": inverse}), "Matrix")
    world = vmath(t, "NORMALIZE", t.out(t.node("FunctionNodeTransformDirection", {"Direction": normal,
                                                                                  "Transform": normals})))
    cosine = vmath(t, "DOT_PRODUCT", world, vmath(t, "NORMALIZE", t.out(inputs, "Direction")))
    facing = t.compare("GREATER_EQUAL", cosine, t.math("SUBTRACT", t.math("COSINE", t.out(inputs, "Angle")), 1e-6))
    named = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": t.out(inputs, "Attribute")},
                         data_type="FLOAT"), "Attribute")
    by_name = t.compare("GREATER_THAN", named, 0.5)
    return menu_switch(t, t.out(inputs, "Faces"), dict(zip(detail_nodes.FACE_CHOICES, (True, facing, by_name))),
                       "BOOLEAN")


def finite(t, values, ranges=None):
    """True when every one of ``values`` (single floats) is a number below 1e30 (NaN compares false) and, with
    ``ranges`` (one (low, high) per value), within its socket's own range: a parent group's value can never take a
    group where its own controls cannot."""
    ok = True
    for index, value in enumerate(values):
        good = t.compare("LESS_THAN", t.math("ABSOLUTE", value), 1e30)
        if ranges is not None:
            low, high = ranges[index]
            good = t.boolean("AND", good, t.boolean("AND", t.compare("GREATER_EQUAL", value, low),
                                                     t.compare("LESS_EQUAL", value, high)))
        ok = good if ok is True else t.boolean("AND", ok, good)
    return ok


def too_dense(t, geometry):
    """True when ``geometry``'s mesh has more than spec.MAX_GRID_ELEMENTS vertices, edges or faces (a grid's exact
    identities end there), whatever path added the group."""
    size = t.node("GeometryNodeAttributeDomainSize", {"Geometry": geometry}, component="MESH")
    dense = False
    for name in ("Point Count", "Edge Count", "Face Count"):
        over = t.compare("GREATER_THAN", t.out(size, name), float(spec.MAX_GRID_ELEMENTS))
        dense = over if dense is False else t.boolean("OR", dense, over)
    return dense


def _admissible(t, inputs, matrix):
    """The frame as the Detail Kit admits one: each axis 1e-8 to 1e8 long and |det| over 1e-6 of their lengths'
    product (never Blender's own "not exactly zero", which passes a subnormal axis whose inverse overflows float32)."""
    lengths = [vmath(t, "LENGTH", t.out(inputs, axis)) for axis in FRAME]
    ok = True
    for length in lengths:
        good = t.boolean("AND", t.compare("GREATER_EQUAL", length, 1e-8), t.compare("LESS_EQUAL", length, 1e8))
        ok = good if ok is True else t.boolean("AND", ok, good)
    product = t.math("MULTIPLY", t.math("MULTIPLY", lengths[0], lengths[1]), lengths[2])
    determinant = t.math("ABSOLUTE", t.out(t.node("FunctionNodeMatrixDeterminant", {"Matrix": matrix})))
    return t.boolean("AND", ok, t.compare("GREATER_THAN", determinant, t.math("MULTIPLY", product, 1e-6)))


def int_equal(t, a, b):
    """Integer equality (a float compare would round IDs past 2^24 together)."""
    return t.out(t.node("FunctionNodeCompare", {"A": a, "B": b}, data_type="INT", operation="EQUAL"))


def numbered(t, geometry, temporary):
    """CELL_ATTRIBUTE on the faces of ``geometry`` from the integer point attribute ``temporary`` (every point of a
    head or cell carries its number), which is then removed: a face keeps its number through any weld."""
    value = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": temporary}, data_type="INT"), "Attribute")
    face = t.out(t.node("GeometryNodeFieldOnDomain", {"Value": value}, domain="FACE", data_type="INT"))
    geometry = store(t, geometry, spec.CELL_ATTRIBUTE, face, data_type="INT", domain="FACE")
    return t.out(t.node("GeometryNodeRemoveAttribute", {"Geometry": geometry, "Name": temporary}))


class Front:
    """The mesh coming in (``source``: the Faces menu's choice captured on it, then MADE, CELL_ATTRIBUTE and every
    PRIVATE name reset and the roles put on faces, 0 where the mesh had none),
    the frame, and whether the inputs can make anything (``valid``)."""

    def __init__(self, t, inputs):
        self.t, self.inputs = t, inputs
        self.raw = t.out(inputs, "Geometry")
        self.matrix, self.inverse, self.mirrored, invertible = detail_nodes._frame(t, inputs)
        geometry, normal = geometric_normals(t, self.raw)
        capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
        capture.capture_items.new("BOOLEAN", "Chosen")
        t.set(capture, "Geometry", geometry)
        t.set(capture, "Chosen", _chosen(t, inputs, self.inverse, normal))   # Read before MADE is reset.
        self.chosen = t.out(capture, "Chosen")
        self.source = t.out(capture, "Geometry")
        for name in (MADE, spec.CELL_ATTRIBUTE) + spec.PRIVATE:   # This modifier's own scope, numbers, working data.
            self.source = t.out(t.node("GeometryNodeRemoveAttribute", {"Geometry": self.source, "Name": name}))
        # The roles on the faces (a role under that name on another domain moved there, 0 where there was none),
        # so no domain the join prefers over Face ever carries the roles this modifier writes on its own faces.
        role = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": detail_spec.ROLE_ATTRIBUTE}, data_type="INT"),
                     "Attribute")
        self.source = store(t, self.source, detail_spec.ROLE_ATTRIBUTE, role, domain="FACE")
        self.instanced = t.compare("GREATER_THAN", t.out(t.node(
            "GeometryNodeAttributeDomainSize", {"Geometry": self.raw}, component="INSTANCES"), "Instance Count"),
            0.0)
        bounded = [socket.name for socket in inputs.outputs if socket.name in RANGES]   # Every bounded number input.
        sizes = finite(t, [t.out(inputs, name) for name in bounded], [RANGES[name] for name in bounded])
        frame = t.boolean("AND", invertible, _admissible(t, inputs, self.matrix))
        self.valid = frame if sizes is True else t.boolean("AND", frame, sizes)
        t.next_column()

    def region(self):
        """The chosen faces, a copy in the frame (flipped there for a mirrored frame): where the detail is worked
        out. The mesh itself is never split."""
        t = self.t
        parts = t.node("GeometryNodeSeparateGeometry", {"Geometry": self.source, "Selection": self.chosen},
                       domain="FACE")
        return detail_nodes._flip(t, transform(t, t.out(parts, "Selection"), self.matrix), self.mirrored)

    def back(self, geometry):
        """Frame-space geometry moved back into the object's space."""
        return detail_nodes._flip(self.t, transform(self.t, geometry, self.inverse), self.mirrored)

    def finish(self, tree, sockets, made, over):
        """``made`` (the mesh with this modifier's detail) out; over the limit, with instances, a frame with no
        inverse or a size that is not a number, the mesh passes through as it came, the warning shows and every face
        carries CAPPED_ATTRIBUTE."""
        t = self.t
        t.next_column()
        over = t.boolean("OR", over, t.boolean("NOT", self.valid))
        over = t.out(t.node("GeometryNodeSwitch", {"Switch": self.instanced, "False": over, "True": True},
                            input_type="BOOLEAN"))
        shown = t.out(t.node("GeometryNodeWarning", {"Show": over, "Message": LIMIT_WARNING},
                             warning_type="WARNING"), "Show")
        out = t.out(t.node("GeometryNodeSwitch", {"Switch": shown, "False": made, "True": self.source},
                           input_type="GEOMETRY"))
        out = store(t, out, detail_spec.CAPPED_ATTRIBUTE, shown, data_type="BOOLEAN")
        whole = t.out(t.node("GeometryNodeSwitch", {"Switch": t.boolean("AND", shown, self.instanced),
                                                    "False": out, "True": self.raw}, input_type="GEOMETRY"))
        tree.links.new(whole, t.node("NodeGroupOutput").inputs[0])
        menu_default(tree, sockets, "Faces", "All")


def rounded(t, ratio):
    """round(ratio) as spec._rounded: a half rounds up whatever float noise it carries (SIZE_SLACK)."""
    return t.math("FLOOR", t.math("MULTIPLY_ADD", ratio, 1.0 + detail_spec.SIZE_SLACK, 0.5))


def _corner_value(t, value, corner):
    """``value`` (a point field) at the vertex of ``corner`` (a corner index field)."""
    vertex = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": corner}), "Vertex Index")
    return t.out(t.node("GeometryNodeSampleIndex", {"Value": value, "Index": vertex}, data_type="FLOAT_VECTOR",
                        domain="POINT"))


def _sample(t, geometry, value, index, domain, data_type="FLOAT_VECTOR"):
    return t.out(t.node("GeometryNodeSampleIndex", {"Geometry": geometry, "Value": value, "Index": index},
                        data_type=data_type, domain=domain))


def _offset_corner(t, offset):
    return t.out(t.node("GeometryNodeOffsetCornerInFace", {"Corner Index": t.out(t.node("GeometryNodeInputIndex")),
                                                           "Offset": offset}), "Corner Index")


def _outline(t, region, margin):
    """Each corner's moved-in point (an exact miter, at most MITER_LIMIT margins out), its face normal, and whether
    its face's moved-in outline keeps every side's direction (the face fits): spec.inset_outline."""
    position = t.out(t.node("GeometryNodeInputPosition"))
    here = _corner_value(t, position, t.out(t.node("GeometryNodeInputIndex")))
    after = _corner_value(t, position, _offset_corner(t, 1))
    before = _corner_value(t, position, _offset_corner(t, -1))
    region, normal = geometric_normals(t, region)
    for sample in (here, after, before):
        t.set(sample.node, "Geometry", region)
    side = vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", after, here))
    inward = vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", normal, side))
    inward_prev = vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", normal, vmath(
        t, "NORMALIZE", vmath(t, "SUBTRACT", here, before))))
    bend = t.math("MAXIMUM", t.math("ADD", 1.0, vmath(t, "DOT_PRODUCT", inward, inward_prev)), 1e-6)
    miter = vmath(t, "SCALE", vmath(t, "ADD", inward, inward_prev), scale=t.math("DIVIDE", margin, bend))
    reach = vmath(t, "LENGTH", miter)
    miter = vmath(t, "SCALE", miter, scale=t.math("MINIMUM", 1.0, t.math(
        "DIVIDE", t.math("MULTIPLY", margin, spec.MITER_LIMIT), t.math("MAXIMUM", reach, 1e-30))))
    capture = t.node("GeometryNodeCaptureAttribute", domain="CORNER")
    for name in ("Moved", "Normal", "Side"):
        capture.capture_items.new("VECTOR", name)
    t.set(capture, "Geometry", region)
    t.set(capture, "Moved", vmath(t, "ADD", here, miter))
    t.set(capture, "Normal", normal)
    t.set(capture, "Side", side)
    return t.out(capture, "Geometry"), {name: t.out(capture, name) for name in ("Moved", "Normal", "Side")}


def build_fasteners(name=FASTENERS_GROUP):
    """A new fasteners group (see the module's docstring)."""
    tree, sockets, t = new_tree(name, FASTENER_INPUTS)
    inputs = t.node("NodeGroupInput")
    front = Front(t, inputs)
    mesh, corner = _outline(t, front.region(), t.out(inputs, "Margin"))
    next_index = _offset_corner(t, 1)
    moved_next = _sample(t, mesh, corner["Moved"], next_index, "CORNER")
    span = vmath(t, "SUBTRACT", moved_next, corner["Moved"])
    forward = t.compare("GREATER_THAN", vmath(t, "DOT_PRODUCT", span, corner["Side"]), 0.0)
    sides = t.node("GeometryNodeCaptureAttribute", domain="CORNER")   # Corner fields, read per face below.
    for item, kind in (("Span", "VECTOR"), ("Forward", "FLOAT")):
        sides.capture_items.new(kind, item)
    t.set(sides, "Geometry", mesh)
    t.set(sides, "Span", span)
    t.set(sides, "Forward", t.math("ADD", forward, 0.0))
    mesh, span = t.out(sides, "Geometry"), t.out(sides, "Span")
    fits = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeFieldOnDomain", {
        "Value": t.out(sides, "Forward")}, domain="FACE", data_type="FLOAT")), 1.0 - 1e-6)   # Every side forward.
    rows = t.math("MINIMUM", t.math("MAXIMUM", rounded(t, t.math("DIVIDE", vmath(t, "LENGTH", span), t.out(
        inputs, "Spacing"))), 1.0), float(spec.MAX_PER_SIDE))
    rows = menu_switch(t, t.out(inputs, "Layout"), dict(zip(LAYOUT_ITEMS, (1.0, rows))), "FLOAT")
    count = t.out(t.node("GeometryNodeSwitch", {"Switch": fits, "False": 0.0, "True": rows}, input_type="FLOAT"))
    capture = t.node("GeometryNodeCaptureAttribute", domain="CORNER")
    capture.capture_items.new("FLOAT", "Count")
    t.set(capture, "Geometry", mesh)
    t.set(capture, "Count", count)
    mesh = t.out(capture, "Geometry")
    total = t.out(t.node("GeometryNodeAttributeStatistic", {"Geometry": mesh, "Attribute": t.out(capture, "Count")},
                         data_type="FLOAT", domain="CORNER"), "Sum")
    over = over_limit(t, total, spec.MAX_FASTENERS)
    t.next_column()
    corners = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": mesh}), "Face Corner Count")
    owner = t.out(t.node("GeometryNodeInputIndex"))
    points = t.out(t.node("GeometryNodePoints", {"Count": t.out(t.node("GeometryNodeSwitch", {
        "Switch": over, "False": corners, "True": 0}, input_type="INT"))}))
    points = store(t, points, "_angelo_corner", owner, data_type="INT", domain="POINT")   # New points: no one else's.
    corner_id = t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": "_angelo_corner"}, data_type="INT"),
                      "Attribute")
    copies = t.node("GeometryNodeDuplicateElements", {"Geometry": points, "Amount": _sample(
        t, mesh, t.out(capture, "Count"), corner_id, "CORNER", "FLOAT")}, domain="POINT")
    points = t.out(copies, "Geometry")
    share = t.math("DIVIDE", t.out(copies, "Duplicate Index"), t.math("MAXIMUM", _sample(
        t, mesh, t.out(capture, "Count"), corner_id, "CORNER", "FLOAT"), 1.0))
    span_here = _sample(t, mesh, span, corner_id, "CORNER")
    where = vmath(t, "ADD", _sample(t, mesh, corner["Moved"], corner_id, "CORNER"),
                  vmath(t, "SCALE", span_here, scale=share))
    # Onto the face itself (a face that is not flat bends away from its outline's plane): a ray each way along the
    # normal, one BVH for the whole region; the nearer first hit on its own face seats the head, and without one the
    # head is not made (its point is outside the face, or another face is in the way).
    face = _sample(t, mesh, t.out(t.node("GeometryNodeFaceOfCorner", {"Corner Index": t.out(t.node(
        "GeometryNodeInputIndex"))}), "Face Index"), corner_id, "CORNER", "INT")
    normal_here = _sample(t, mesh, corner["Normal"], corner_id, "CORNER")
    reach = t.math("MAXIMUM", vmath(t, "LENGTH", span_here), t.out(inputs, "Size"))
    owner_id = t.out(t.node("GeometryNodeFieldOnDomain", {"Value": t.out(t.node("GeometryNodeInputIndex"))},
                            domain="FACE", data_type="INT"))
    best, best_distance = where, None
    for sign in (1.0, -1.0):
        ray = t.node("GeometryNodeRaycast", {"Target Geometry": mesh, "Attribute": owner_id, "Source Position": where,
                                             "Ray Direction": vmath(t, "SCALE", normal_here, scale=sign),
                                             "Ray Length": reach, "Interpolation": "Nearest"}, data_type="INT")
        own = t.boolean("AND", t.out(ray, "Is Hit"), int_equal(t, t.out(ray, "Attribute"), face))
        distance = t.out(t.node("GeometryNodeSwitch", {"Switch": own, "False": 1e30, "True": t.out(
            ray, "Hit Distance")}, input_type="FLOAT"))
        closer = own if best_distance is None else t.compare("LESS_THAN", distance, best_distance)
        best = t.out(t.node("GeometryNodeSwitch", {"Switch": closer, "False": best, "True": t.out(
            ray, "Hit Position")}, input_type="VECTOR"))
        best_distance = distance if best_distance is None else t.math("MINIMUM", best_distance, distance)
    seat = t.node("GeometryNodeCaptureAttribute", domain="POINT")   # The rays' answer, before any point moves.
    seat.capture_items.new("VECTOR", "Seat")
    seat.capture_items.new("FLOAT", "Distance")
    t.set(seat, "Geometry", points)
    t.set(seat, "Seat", best)
    t.set(seat, "Distance", best_distance)
    points = t.out(t.node("GeometryNodeSetPosition", {"Geometry": t.out(seat, "Geometry"),
                                                      "Position": t.out(seat, "Seat")}))
    points = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": points, "Selection": t.compare(
        "GREATER_EQUAL", t.out(seat, "Distance"), 1e29)}, domain="POINT"))   # Unseated: none.
    normal = _sample(t, mesh, corner["Normal"], corner_id, "CORNER")
    side = _sample(t, mesh, corner["Side"], corner_id, "CORNER")
    t.next_column()
    seed = t.out(inputs, "Seed")
    turn = t.out(t.node("FunctionNodeAxisAngleToRotation", {"Axis": (0.0, 0.0, 1.0), "Angle": seeded(
        t, seed, 707, 0.0, 2.0 * math.pi)}))
    facing = t.out(t.node("FunctionNodeAxesToRotation", {"Primary Axis": normal, "Secondary Axis": side},
                          primary_axis="Z", secondary_axis="X"))
    rotation = t.out(t.node("FunctionNodeRotateRotation", {"Rotation": facing, "Rotate By": turn},
                            rotation_space="LOCAL"))   # The seeded turn about the head's own axis, then facing out.
    screw = t.math("ADD", 1.0, t.math("FLOOR", seeded(t, seed, 808, 0.0, 2.0 - 1e-3)))
    mixed = t.math("FLOOR", seeded(t, seed, 909, 0.0, shapes.FASTENER_COUNT - 1e-3))
    pick = menu_switch(t, t.out(inputs, "Fastener"), dict(zip(HEAD_ITEMS, (0.0, screw, 3.0, mixed))), "FLOAT")
    size = t.out(inputs, "Size")
    instances = t.node("GeometryNodeInstanceOnPoints", {
        "Points": points, "Instance": shapes.fasteners(t), "Pick Instance": True, "Instance Index": pick,
        "Rotation": rotation, "Scale": t.out(t.node("ShaderNodeCombineXYZ", {"X": size, "Y": size, "Z": size}))})
    number = t.math("ADD", t.out(t.node("GeometryNodeInputIndex")), 1.0)
    heads = store(t, t.out(instances), "_angelo_head", number, domain="INSTANCE")
    # Only now: the rotation above reads each point's corner, and realizing would carry it onto the heads.
    heads = t.out(t.node("GeometryNodeRemoveAttribute", {"Geometry": heads, "Name": "_angelo_corner"}))
    heads = numbered(t, t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": heads})), "_angelo_head")
    heads = t.out(t.node("GeometryNodeSetShadeSmooth", {"Geometry": heads, "Shade Smooth": False},
                         domain="FACE"))
    front.finish(tree, sockets, shapes.joined(t, (front.source, mark(t, front.back(heads)))), over)
    menu_default(tree, sockets, "Fastener", "Screw")
    menu_default(tree, sockets, "Layout", "In Rows")
    return tree


def build_grilles(name=GRILLES_GROUP):
    from . import detail_pieces_grid
    return detail_pieces_grid.build_grilles(name)


def build_cloth(name=CLOTH_GROUP):
    from . import detail_pieces_cloth
    return detail_pieces_cloth.build_cloth(name)
