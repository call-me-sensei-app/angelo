# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels group's inset (doc/angelo/detail_kit.rst): each selected face's edges move in by a distance, and a
panel's gap ring and chamfer never leave it, turn it over or cross its edges, whatever its shape.

A rectangular face (a quad whose four corners are square, ``RIGHT_ANGLE``) is scaled along its two axes, so its edges
move in by exactly the distance (each scale never under 5 %, as since 2.2.0's first panels). Any other face (a
trapezoid, a skewed strip, a triangle) is scaled uniformly about its centre by 1 - distance / rho, rho its centre's
distance to its nearest edge (never under 5 %): a convex face scaled toward an inner point stays inside itself, and
its nearest edge moves in by min(distance, 0.95 rho) and the far ones by more (so an unclamped chamfer is 45
degrees on the nearest edge and shallower on the others). Panels reach the inset as triangles and convex
quads (``detail_quads.bent`` triangulates the rest)."""

from . import detail_quads

GREEBLE_FIT = 0.95 * 2.0 ** 0.5   # A greeble's side at most this x rho on a non-rectangular panel: inside it.
RIGHT_ANGLE = 1e-5   # A corner is square when its two edges' unit directions' dot is at most this: above the float32
                     # noise a rectangle carries (~1e-7, 2.4e-6 after Apply Location 64 m out), below a skewed sliver's
                     # (a 2.5 mm skew over 32 m is 7.8e-5); the axes' spill on a face that passes stays under
                     # RIGHT_ANGLE x its length (10 micrometres on a metre).


def face_shape(t, mesh):
    """Per face (fields read on ``mesh``'s faces): whether it is a rectangle (``RIGHT_ANGLE``) and rho, its centre's
    distance to its nearest edge in its own plane (edges projected along its geometric normal, so a warped face's
    footprint is measured where a piece seated on it stands): the largest circle about its centre inside the face."""
    from . import detail_nodes   # Imports this module: read at call time.
    vmath = detail_nodes.vmath
    points = detail_quads.corners(t, mesh)   # A triangle's fourth wraps to its first: a zero-length edge.
    centre = t.out(t.node("GeometryNodeInputPosition"))   # Read per face: the mean of its corners.
    normal = t.out(t.node("GeometryNodeInputNormal"), "True Normal")   # Distances in the face's plane (warped too).

    def flat(v):
        return vmath(t, "SUBTRACT", v, vmath(t, "SCALE", normal, scale=vmath(t, "DOT_PRODUCT", v, normal)))
    square, rho = True, 1e30
    for k in range(4):
        here, after, before = points[k], points[(k + 1) % 4], points[(k - 1) % 4]
        # Square on the corners' own 3D edges (four right angles in 3D make a planar rectangle; a twisted quad's
        # projected outline can look square): never on projected ones. Rho on projected edges, in the face's plane.
        corner = vmath(t, "DOT_PRODUCT", vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", after, here)),
                       vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", before, here)))
        edge = flat(vmath(t, "SUBTRACT", after, here))
        length = vmath(t, "LENGTH", edge)
        square = t.boolean("AND", square, t.compare("LESS_EQUAL", t.math("ABSOLUTE", corner), RIGHT_ANGLE))
        away = t.math("DIVIDE", vmath(t, "LENGTH", vmath(t, "CROSS_PRODUCT", edge, flat(vmath(
            t, "SUBTRACT", centre, here)))), t.math("MAXIMUM", length, 1e-12))
        away = t.out(t.node("GeometryNodeSwitch", {"Switch": t.compare("GREATER_THAN", length, 1e-9),
                                                   "False": 1e30, "True": away}, input_type="FLOAT"))
        rho = t.math("MINIMUM", rho, away)
    return t.boolean("AND", square, t.compare("EQUAL", detail_nodes._corners(t), 4.0)), rho


def inset(t, mesh, selection, distance):
    """``mesh`` with the ``selection`` faces' edges moved in by ``distance`` (a face field), as described above."""
    from . import detail_nodes   # Imports this module: read at call time.
    square, rho = face_shape(t, mesh)
    shape = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    for name, kind in (("Square", "BOOLEAN"), ("Rho", "FLOAT")):
        shape.capture_items.new(kind, name)
    t.set(shape, "Geometry", mesh)
    t.set(shape, "Square", square)
    t.set(shape, "Rho", rho)
    mesh, square, rho = t.out(shape, "Geometry"), t.out(shape, "Square"), t.out(shape, "Rho")
    t.next_column()
    mesh, axes = detail_nodes._axes(t, mesh)
    for axis, extent in (("First", "Length"), ("Second", "Width")):
        scale = t.math("SUBTRACT", 1.0, t.math("DIVIDE", t.math("MULTIPLY", distance, 2.0),
                                               t.math("MAXIMUM", axes[extent], 1e-9)))
        node = t.node("GeometryNodeScaleElements", {"Geometry": mesh, "Selection": t.boolean("AND", selection, square),
                                                    "Scale": t.math("MAXIMUM", scale, 0.05)}, domain="FACE")
        t.set(node, "Scale Mode", "Single Axis")
        t.set(node, "Axis", axes[axis])
        mesh = t.out(node)
    scale = t.math("SUBTRACT", 1.0, t.math("DIVIDE", distance, t.math("MAXIMUM", rho, 1e-12)))
    return t.out(t.node("GeometryNodeScaleElements", {
        "Geometry": mesh, "Selection": t.boolean("AND", selection, t.boolean("NOT", square)),
        "Scale": t.math("MAXIMUM", scale, 0.05)}, domain="FACE"))
