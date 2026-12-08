# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pipe runs in nodes, for ``detail_cable_nodes.build_pipes`` (doc/angelo/detail_kit.rst).

Every span gets ``Count`` pipes side by side (``Spacing`` apart, centred, across the span horizontally; across world X
for a vertical span), each four corners: Direct puts the two middle ones on the straight line, Bridge lifts them to
``Rise`` above the higher end, so the run goes up, across and down. Bends are filleted at ``Bend Radius``; with
``Hug`` the run is resampled at ``Resolution`` points and pressed onto ``Surface``. Couplings (rings 1.35 radii wide,
0.9 radii long) sit every ``Coupling Spacing`` along the run, never closer than ``detail_spec.MIN_COUPLING_RADII``
radii, and spaced wider when needed so the whole modifier makes at most ``detail_spec.MAX_COUPLINGS``: each run gets
(MAX_COUPLINGS - runs) / runs spacings at most, plus its first ring (a live edit of the modifier stays bounded)."""

from . import detail_spec
from .detail_cable_nodes import (ROUTES, UP, _hug, _int, _pick, _points, _surface, _to_mesh, menu_switch, store,
                                 vmath)

CORNERS = 4


def _corner(t, a, b, top, step, route):
    """Corner ``step`` (0-3) of a run from ``a`` to ``b``."""
    third = [t.out(t.node("ShaderNodeMix", {"Factor": f, "A": a, "B": b}, data_type="VECTOR"), "Result")
             for f in (1.0 / 3.0, 2.0 / 3.0)]
    lifted = []
    for point in (a, b):
        xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": point})
        lifted.append(t.out(t.node("ShaderNodeCombineXYZ", {"X": t.out(xyz, "X"), "Y": t.out(xyz, "Y"), "Z": top})))
    direct = _pick(t, [a, third[0], third[1], b], step)
    bridge = _pick(t, [a, lifted[0], lifted[1], b], step)
    return menu_switch(t, route, dict(zip(ROUTES, (direct, bridge))), "VECTOR")


def pipes(t, inputs, positions):
    """The pipes' mesh (and couplings), tagged with each run's index."""
    spans = len(positions) - 1
    count = t.out(inputs, "Count")
    per_span = t.math("MULTIPLY", count, float(CORNERS))
    t.next_column()
    index = t.out(t.node("GeometryNodeInputIndex"))
    span = _int(t, t.math("DIVIDE", index, per_span))
    pipe = _int(t, t.math("DIVIDE", t.math("FLOORED_MODULO", index, per_span), float(CORNERS)))
    step = t.math("FLOORED_MODULO", index, float(CORNERS))
    a, b = _pick(t, positions, span), _pick(t, positions, t.math("ADD", span, 1.0))
    flat = vmath(t, "MULTIPLY", vmath(t, "SUBTRACT", b, a), (1.0, 1.0, 0.0))
    side = vmath(t, "CROSS_PRODUCT", flat, UP)
    vertical = t.compare("LESS_THAN", vmath(t, "LENGTH", side), 1e-6)
    side = vmath(t, "NORMALIZE", t.out(t.node("GeometryNodeSwitch", {"Switch": vertical, "False": side,
                                                                      "True": (1.0, 0.0, 0.0)}, input_type="VECTOR")))
    middle = t.math("MULTIPLY", t.math("SUBTRACT", count, 1.0), 0.5)
    offset = vmath(t, "SCALE", side, scale=t.math("MULTIPLY", t.math("SUBTRACT", pipe, middle),
                                                  t.out(inputs, "Spacing")))
    a, b = vmath(t, "ADD", a, offset), vmath(t, "ADD", b, offset)
    za = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": a}), "Z")
    zb = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": b}), "Z")
    top = t.math("ADD", t.math("MAXIMUM", za, zb), t.out(inputs, "Rise"))
    t.next_column()
    corner = _corner(t, a, b, top, step, t.out(inputs, "Route"))
    points = t.out(t.node("GeometryNodeSetPosition", {"Geometry": _points(t, t.math("MULTIPLY", per_span, spans)),
                                                      "Position": corner}))
    curves = t.out(t.node("GeometryNodePointsToCurves", {"Points": points,
                                                         "Curve Group ID": _int(t, t.math("DIVIDE", index, CORNERS)),
                                                         "Weight": index}))
    curves = store(t, curves, detail_spec.CABLE_ATTRIBUTE,
                   t.math("ADD", t.out(t.node("GeometryNodeInputIndex")), 1.0), domain="CURVE")
    t.next_column()
    radius = t.out(inputs, "Radius")
    curves = t.out(t.node("GeometryNodeFilletCurve", {"Curve": curves, "Radius": t.out(inputs, "Bend Radius"),
                                                      "Limit Radius": True, "Count": 8, "Mode": "Poly"}))
    resampled = t.out(t.node("GeometryNodeResampleCurve", {"Curve": curves, "Mode": "Count",
                                                           "Count": t.out(inputs, "Resolution")}))
    hugged = t.out(t.node("GeometryNodeSetPosition", {"Geometry": resampled, "Position": _hug(
        t, t.out(t.node("GeometryNodeInputPosition")), _surface(t, inputs), radius)}))
    curves = t.out(t.node("GeometryNodeSwitch", {"Switch": t.out(inputs, "Hug"), "False": curves, "True": hugged},
                          input_type="GEOMETRY"))
    mesh = _to_mesh(t, curves, inputs, radius)
    return _couplings(t, inputs, curves, mesh, radius)


def _couplings(t, inputs, curves, mesh, radius):
    t.next_column()
    spacing = t.out(inputs, "Coupling Spacing")
    runs = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": curves}, component="CURVE"), "Spline Count")
    length = t.out(t.node("GeometryNodeSplineLength"), "Length")   # Per run, in the resample's curve context.
    share = t.math("DIVIDE", t.math("MULTIPLY", length, runs),
                   t.math("MAXIMUM", t.math("SUBTRACT", float(detail_spec.MAX_COUPLINGS), runs), 1.0))
    floor = t.math("MAXIMUM", t.math("MULTIPLY", radius, detail_spec.MIN_COUPLING_RADII), share)
    along = t.out(t.node("GeometryNodeResampleCurve", {"Curve": curves, "Mode": "Length",
                                                       "Length": t.math("MAXIMUM", t.math("MAXIMUM", spacing, floor),
                                                                        1e-3)}))
    marks = t.node("GeometryNodeCurveToPoints", {"Curve": along}, mode="EVALUATED")
    rotation = t.out(t.node("FunctionNodeAlignRotationToVector", {"Vector": t.out(marks, "Tangent")}, axis="Z",
                            pivot_axis="AUTO"))
    ring = t.out(t.node("GeometryNodeMeshCylinder", {"Vertices": 16, "Radius": 1.0, "Depth": 1.0},
                        fill_type="NGON"), "Mesh")
    size = t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("MULTIPLY", radius, 1.35),
                                                 "Y": t.math("MULTIPLY", radius, 1.35),
                                                 "Z": t.math("MULTIPLY", radius, 0.9)}))
    rings = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": t.out(marks, "Points"), "Instance": ring,
                                                          "Rotation": rotation, "Scale": size}))
    rings = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": rings}))
    join = t.node("GeometryNodeJoinGeometry")
    t.tree.links.new(mesh, t.socket(join, "Geometry"))
    shown = t.node("GeometryNodeSwitch", {"Switch": t.compare("GREATER_THAN", spacing, 0.0), "True": rings},
                   input_type="GEOMETRY")   # Its False is empty geometry: no couplings at spacing 0.
    t.tree.links.new(t.out(shown), t.socket(join, "Geometry"))
    return t.out(join)
