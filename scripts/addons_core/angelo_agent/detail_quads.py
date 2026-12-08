# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panels group's view of a face's corners (doc/angelo/detail_kit.rst): its first four corner positions, which
quads are not strictly convex, so ``detail_nodes`` triangulates them before cutting quads into strips, and which of
those fold on their 0-2 diagonal, so they split as Blender draws them (``mesh_tessellate``: 0-2 unless it folds)."""

from . import detail_spec


def corners(t, mesh):
    """Each face's first four corners' positions (by corner order), sampled on ``mesh``."""
    position = t.out(t.node("GeometryNodeInputPosition"))
    points = []
    for sort in range(4):
        corner = t.out(t.node("GeometryNodeCornersOfFace", {"Sort Index": sort}), "Corner Index")
        vertex = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": corner}), "Vertex Index")
        points.append(t.out(t.node("GeometryNodeSampleIndex", {"Geometry": mesh, "Value": position, "Index": vertex},
                                   data_type="FLOAT_VECTOR", domain="POINT")))
    return points


def bent(t, mesh, matrix):
    """Quads that are not strictly convex in the frame the panels are built in (their corners through ``matrix``, the
    frame): a corner turning against the quad's own normal (its diagonals' cross, so a mirrored frame stays
    consistent) is concave, a zero-length edge or straight corner degenerate. Read there because the strips and the
    inset need convex quads in that frame; a non-uniform scale can bend a non-planar quad. They are triangulated (as
    Blender draws them, ``folds_02``); only convex quads are cut into strips or subdivided as quads
    (detail_spec.CONVEX_MIN; detail_spec.quad_shape is the same test on world corners)."""
    from . import detail_nodes   # Imports this module: read at call time.
    vmath = detail_nodes.vmath
    points = corners(t, mesh)

    def framed(a, b):   # b - a in the frame: subtracted in object space first, so a short edge keeps its precision.
        return t.out(t.node("FunctionNodeTransformDirection", {"Direction": vmath(t, "SUBTRACT", b, a),
                                                              "Transform": matrix}))
    normal = vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", framed(points[0], points[2]),
                                         framed(points[1], points[3])))
    bent = False
    for k in range(4):
        here, after, before = points[k], points[(k + 1) % 4], points[(k - 1) % 4]
        out, back = framed(here, after), framed(here, before)
        # The corner's signed sine (its turn over both edges' lengths), so float noise at a straight corner stays
        # near 0 (bent), never a unit turn either way.
        sine = t.math("DIVIDE", vmath(t, "DOT_PRODUCT", vmath(t, "CROSS_PRODUCT", out, back), normal),
                      t.math("MAXIMUM", t.math("MULTIPLY", vmath(t, "LENGTH", out), vmath(t, "LENGTH", back)), 1e-30))
        sharp = t.compare("LESS_EQUAL", sine, detail_spec.CONVEX_MIN)
        bent = sharp if bent is False else t.boolean("OR", bent, sharp)
    return t.boolean("AND", t.compare("EQUAL", detail_nodes._corners(t), 4.0), bent)


def folds_02(t, mesh):
    """Quads whose 0-2 diagonal folds them (Blender's is_quad_flip_v3_first_third_fast: the triangles (0, 1, 2) and
    (0, 2, 3) face apart); Blender draws those on 1-3, every other quad on 0-2."""
    from . import detail_nodes   # Imports this module: read at call time.
    vmath = detail_nodes.vmath
    p0, p1, p2, p3 = corners(t, mesh)
    across = vmath(t, "SUBTRACT", p2, p0)
    first = vmath(t, "CROSS_PRODUCT", vmath(t, "SUBTRACT", p1, p0), across)
    second = vmath(t, "CROSS_PRODUCT", vmath(t, "SUBTRACT", p3, p0), across)
    return t.compare("GREATER_THAN", vmath(t, "DOT_PRODUCT", first, second), 0.0)


def degenerate(t, mesh):
    """Faces of ``mesh`` (read on the faces in context) whose normal cannot be trusted, so they are never raised,
    recessed or given a greeble; each stage reads the geometry it is given. Two tests, both scale-free:

    * under the minimum shape ratio: area at most ``detail_spec.DEGENERATE`` x perimeter squared (collinear corners,
      a collapsed edge, a rectangular strip of about 250,000:1 or thinner), at any scale (a 10 micrometre square is
      not one, a kilometre-long line is);
    * a normal that disagrees with the face's own: Blender's (Newell's, summed from absolute positions) against the
      cross of its diagonals (differences of its corners, which stay exact). A tiny face far from the origin can
      round Blender's sums to nothing and get its +Z fallback, which would move the panel sideways; for any other face
      the two agree (a quad's Newell normal is its diagonals' cross)."""
    from . import detail_nodes   # Imports this module: read at call time.
    vmath = detail_nodes.vmath
    c0, c1, c2, c3 = corners(t, mesh)   # A triangle's fourth wraps to its first: its diagonals' cross is its own.
    own = vmath(t, "NORMALIZE", vmath(t, "CROSS_PRODUCT", vmath(t, "SUBTRACT", c2, c0), vmath(t, "SUBTRACT", c3, c1)))
    blender = t.out(t.node("GeometryNodeInputNormal"), "True Normal")
    disagree = t.compare("LESS_THAN", vmath(t, "DOT_PRODUCT", own, blender), detail_spec.NORMAL_AGREE)
    edge = t.node("GeometryNodeInputMeshEdgeVertices")
    # Each edge's length measured on the edges themselves (Evaluate on Domain): read per face, Blender averages the
    # lengths. Averaging the endpoint positions onto the face first would measure nothing (their means coincide).
    length = detail_nodes.vmath(t, "DISTANCE", t.out(edge, "Position 1"), t.out(edge, "Position 2"))
    mean_edge = t.out(t.node("GeometryNodeFieldOnDomain", {"Value": length}, domain="EDGE", data_type="FLOAT"))
    perimeter = t.math("MULTIPLY", mean_edge, detail_nodes._corners(t))
    area = t.out(t.node("GeometryNodeInputMeshFaceArea"), "Area")
    thin = t.compare("LESS_EQUAL", area, t.math("MULTIPLY", t.math("MULTIPLY", perimeter, perimeter),
                                                detail_spec.DEGENERATE))
    return t.boolean("OR", thin, disagree)
