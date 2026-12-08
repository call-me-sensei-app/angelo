# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The fasteners' heads, built in nodes (doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth"). Written from
scratch in-house; nothing ships as a file. (The grille's and cloth's tiles: ``detail_pieces_tiles``.)

* ``fasteners``: four heads, one diameter wide, standing on Z = 0 and sunk 0.1 below it so they sit on a gently
  curved face: a dome rivet, a slotted and a cross screw (pan heads with the recess cut out), a hex bolt on a
  washer. Every face is tagged ``fastener``.
"""

import math

from . import detail_spec
from .detail_nodes import store

FASTENER_COUNT = 4         # RIVET, SLOTTED, CROSS, BOLT, in that order.


def _moved(t, geometry, translation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), rotation=None):
    inputs = {"Geometry": geometry, "Translation": translation, "Scale": scale}
    if rotation is not None:
        inputs["Rotation"] = rotation
    return t.out(t.node("GeometryNodeTransform", inputs))


def joined(t, geometries):
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in geometries:
        t.tree.links.new(geometry, t.socket(join, "Geometry"))
    return t.out(join)


def _cylinder(t, vertices, radius, bottom, top):
    cylinder = t.out(t.node("GeometryNodeMeshCylinder", {"Vertices": vertices, "Radius": radius,
                                                         "Depth": top - bottom}, fill_type="NGON"), "Mesh")
    return _moved(t, cylinder, (0.0, 0.0, 0.5 * (top + bottom)))


def _rivet(t):
    sphere = t.out(t.node("GeometryNodeMeshUVSphere", {"Segments": 16, "Rings": 8, "Radius": 0.5}), "Mesh")
    z = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(t.node("GeometryNodeInputPosition"))}), "Z")
    dome = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": sphere,
                                                       "Selection": t.compare("LESS_THAN", z, -1e-4)},
                        domain="POINT"))
    dome = _moved(t, dome, (0.0, 0.0, 0.05), (1.0, 1.0, 0.5))
    seat = _cylinder(t, 16, 0.5, -0.1, 0.05)
    top = t.compare("GREATER_THAN", t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(t.node(
        "GeometryNodeInputPosition"))}), "Z"), 0.04)
    seat = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": seat, "Selection": top}, domain="FACE",
                        mode="ONLY_FACE"))   # Its top cap: the dome closes it, welded below into one shell.
    return t.out(t.node("GeometryNodeMergeByDistance", {"Geometry": joined(t, (seat, dome)), "Distance": 1e-4}))


def _cross_curve(t, half_width, half_length):
    """A 12-point closed plus-shaped spline in XY (four 90-degree quadrants of three corners each)."""
    curve = t.out(t.node("GeometryNodeCurvePrimitiveCircle", {"Resolution": 12, "Radius": 1.0}), "Curve")
    index = t.out(t.node("GeometryNodeInputIndex"))
    quadrant = t.math("FLOOR", t.math("DIVIDE", index, 3.0))
    step = t.math("MODULO", index, 3.0)
    lx = t.out(t.node("GeometryNodeSwitch", {
        "Switch": t.compare("GREATER_THAN", step, 1.5), "False": half_length, "True": half_width}, input_type="FLOAT"))
    ly = t.out(t.node("GeometryNodeSwitch", {
        "Switch": t.compare("LESS_THAN", step, 0.5), "False": half_width, "True": -half_width}, input_type="FLOAT"))
    angle = t.math("MULTIPLY", quadrant, 0.5 * math.pi)
    cos_a, sin_a = t.math("COSINE", angle), t.math("SINE", angle)
    x = t.math("SUBTRACT", t.math("MULTIPLY", lx, cos_a), t.math("MULTIPLY", ly, sin_a))
    y = t.math("ADD", t.math("MULTIPLY", lx, sin_a), t.math("MULTIPLY", ly, cos_a))
    position = t.out(t.node("ShaderNodeCombineXYZ", {"X": x, "Y": y, "Z": 0.0}))
    return t.out(t.node("GeometryNodeSetPosition", {"Geometry": curve, "Position": position}))


def _slotted_screw(t):
    """A pan head (radius 0.5, Z in [-0.1, 0.17]) with a 0.13-wide slot down to Z = 0.10, built without Mesh Boolean
    so it never depends on optional Boolean solvers (WITH_MANIFOLD / WITH_GMP)."""
    half_slot, radius = 0.065, 0.5
    half_len = math.sqrt(radius * radius - half_slot * half_slot)
    angle = math.acos(half_slot / radius)
    cheeks = []
    for start in (-angle, math.pi - angle):
        arc = t.out(t.node("GeometryNodeCurveArc", {
            "Resolution": 12, "Radius": radius, "Start Angle": start, "Sweep Angle": 2.0 * angle}), "Curve")
        cheeks.append(t.out(t.node("GeometryNodeSetSplineCyclic", {"Geometry": arc, "Cyclic": True})))
    slot = t.out(t.node("GeometryNodeCurvePrimitiveQuadrilateral", {
        "Width": 2.0 * half_slot, "Height": 2.0 * half_len}), "Curve")
    cheeks_flat = t.out(t.node("GeometryNodeFillCurve", {"Curve": joined(t, cheeks), "Mode": "N-gons"}), "Mesh")
    slot_flat = t.out(t.node("GeometryNodeFillCurve", {"Curve": slot, "Mode": "N-gons"}), "Mesh")
    disk = t.out(t.node("GeometryNodeMergeByDistance", {
        "Geometry": _moved(t, joined(t, (cheeks_flat, slot_flat)), (0.0, 0.0, -0.1)), "Distance": 1e-4}))
    base = t.node("GeometryNodeExtrudeMesh", {"Mesh": disk, "Offset Scale": 0.2, "Individual": False})
    x = t.math("ABSOLUTE", t.out(t.node("ShaderNodeSeparateXYZ", {
        "Vector": t.out(t.node("GeometryNodeInputPosition"))}), "X"))
    raise_cheeks = t.boolean("AND", t.out(base, "Top"), t.compare("GREATER_THAN", x, 0.01))
    top = t.out(t.node("GeometryNodeExtrudeMesh", {
        "Mesh": t.out(base, "Mesh"), "Selection": raise_cheeks, "Offset Scale": 0.07, "Individual": False}), "Mesh")
    bottom = t.out(t.node("GeometryNodeFlipFaces", {"Mesh": disk}))
    return t.out(t.node("GeometryNodeMergeByDistance", {"Geometry": joined(t, (top, bottom)), "Distance": 1e-4}))


def _cross_screw(t):
    """A pan head (radius 0.5, Z in [-0.1, 0.17]) with a 0.13 x 0.62 cross recess down to Z = 0.10, built without
    Mesh Boolean so it evaluates identically on every build configuration."""
    outer = t.out(t.node("GeometryNodeCurvePrimitiveCircle", {"Resolution": 24, "Radius": 0.5}), "Curve")
    inner = _cross_curve(t, 0.065, 0.31)
    ring_flat = t.out(t.node("GeometryNodeFillCurve", {"Curve": joined(t, (outer, inner)), "Mode": "N-gons"}), "Mesh")
    recess_flat = t.out(t.node("GeometryNodeFillCurve", {"Curve": inner, "Mode": "N-gons"}), "Mesh")
    body = _cylinder(t, 24, 0.5, -0.1, 0.17)
    z = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(t.node("GeometryNodeInputPosition"))}), "Z")
    body = t.out(t.node("GeometryNodeDeleteGeometry", {
        "Geometry": body, "Selection": t.compare("GREATER_THAN", z, 0.16)}, domain="FACE", mode="ONLY_FACE"))
    top_ring = _moved(t, ring_flat, (0.0, 0.0, 0.17))
    recess_floor = _moved(t, recess_flat, (0.0, 0.0, 0.1))
    recess_ext = t.node("GeometryNodeExtrudeMesh", {"Mesh": recess_floor, "Offset Scale": 0.07, "Individual": False})
    recess_walls = t.out(t.node("GeometryNodeDeleteGeometry", {
        "Geometry": t.out(recess_ext, "Mesh"), "Selection": t.out(recess_ext, "Top")}, domain="FACE"))
    recess_walls = t.out(t.node("GeometryNodeFlipFaces", {"Mesh": recess_walls}))
    return t.out(t.node("GeometryNodeMergeByDistance", {
        "Geometry": joined(t, (body, top_ring, recess_floor, recess_walls)), "Distance": 1e-4}))


def _screw(t, cross):
    return _cross_screw(t) if cross else _slotted_screw(t)


def _bolt(t):
    washer = _cylinder(t, 24, 0.5, -0.1, 0.06)
    hexagon = _cylinder(t, 6, 0.36, 0.06, 0.32)
    stud = _cylinder(t, 12, 0.17, 0.32, 0.42)
    return joined(t, (washer, hexagon, stud))


def fasteners(t):
    """The four heads as instances (index 0 to FASTENER_COUNT - 1), each tagged ``fastener``."""
    t.next_column()
    node = t.node("GeometryNodeGeometryToInstance")
    heads = [store(t, geometry, detail_spec.ROLE_ATTRIBUTE, detail_spec.ROLES["fastener"])
             for geometry in (_rivet(t), _screw(t, False), _screw(t, True), _bolt(t))]
    link_in_order(t, node, heads)
    return t.out(node)


def link_in_order(t, node, sources):
    """``sources`` linked into ``node``'s multi-input socket so its instances come out in that order (index 0 the
    first): a multi-input socket may list a new link first, so the order read back decides."""
    socket = t.socket(node, "Geometry")
    for source in sources:
        t.tree.links.new(source, socket)
    if [link.from_socket for link in socket.links] != list(sources):
        for link in list(socket.links):
            t.tree.links.remove(link)
        for source in reversed(sources):
            t.tree.links.new(source, socket)
    assert [link.from_socket for link in socket.links] == list(sources)
