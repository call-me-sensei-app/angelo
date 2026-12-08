# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The grille's and the cloth's cell tiles, built in nodes (doc/angelo/detail_kit.rst, "Fasteners, grilles and
cloth"). A tile spans [-1, 1] in X and Y; ``detail_pieces_grid`` maps every tile vertex onto its cell of a quad.

Point attributes, read only by the grid groups and removed from their output (named ``_angelo_tile_*``, so they
never meet a mesh's own):

* ``KIND``: 0 a grille hole's rim or a cloth vertex inside the cell, 1 the cell's outline (shared with the next
  cell), 2 a grille hole's bottom.
* ``DIRECTION``: the vertex's direction in the tile (the unit-circle direction for a grille's loops, the grid
  position for cloth), from which the grid computes where it goes.
* ``SIDE``: 0, or 1-4 for a border skirt's outer vertex (bottom, top, left, right). Every tile carries four skirts:
  each side's outline edges extruded outward. The grid keeps a skirt only on a cell at that edge of its quad's grid
  and moves its outer vertices onto the quad's corners (the nearer one along that edge), so the border between the
  grid and the face's outline is a fan of triangles from the face's own corners: every face edge keeps its two
  original vertices, and a neighbouring face meets it edge to edge, whatever its own grid.

Faces carry ``CAP`` (a hole's bottom) and ``WALL`` (a hole's walls). Rims, caps, skirts and cloth face +Z; walls face
the hole's axis. A grille hole's two loops have 16 vertices at the same angles, the outline pushed onto the square,
so the five vertices on a cell side are the same for both cells sharing it.
"""

import math

from .detail_nodes import store, vmath

# Names of the tiles' own (never a mesh's: a person's attribute named "direction" passes through untouched).
KIND, DIRECTION, SIDE, CAP, WALL, STITCH_AXIS = ("_angelo_tile_kind", "_angelo_tile_direction", "_angelo_tile_side",
                                                 "_angelo_tile_cap", "_angelo_tile_wall", "_angelo_tile_axis")
TEMPORARY = (KIND, DIRECTION, SIDE, CAP, WALL, STITCH_AXIS)
SIDES = 16                 # Vertices of a hole's loops (corners at 45 degrees land on the square's corners).
CLOTH_RESOLUTION = 8       # Quads along a cloth cell's side (even, so diamond seams run through vertices).
STITCHES = 5               # Stitches along each seam side of a cloth cell.
STITCH_INSET = 0.16        # A stitch row's distance from its seam, in tile units (a cell is 2 across).
STITCH_FACES = 2           # A stitch: a ridge of two quads (thread seen from above), not a closed box.
_HALF = math.tan(math.pi / 8.0)   # A hole tile's outline: 16 directions pushed onto the square.
HOLE_SIDE = (-1.0, -_HALF, 0.0, _HALF, 1.0)   # The coordinates of a side's vertices (the seam lattice).
CLOTH_SIDE = tuple(-1.0 + 2.0 * k / CLOTH_RESOLUTION for k in range(CLOTH_RESOLUTION + 1))
# Skirt sides: (axis of the tile coordinate, its sign at that side, the outward extrusion).
SKIRTS = ((1, -1.0, (0.0, -0.5, 0.0)), (1, 1.0, (0.0, 0.5, 0.0)), (0, -1.0, (-0.5, 0.0, 0.0)),
          (0, 1.0, (0.5, 0.0, 0.0)))


def joined(t, geometries):
    join = t.node("GeometryNodeJoinGeometry")
    for geometry in geometries:
        t.tree.links.new(geometry, t.socket(join, "Geometry"))
    return t.out(join)


def _moved(t, geometry, translation):
    return t.out(t.node("GeometryNodeTransform", {"Geometry": geometry, "Translation": translation}))


def attribute(t, name, data_type="FLOAT_VECTOR"):
    return t.out(t.node("GeometryNodeInputNamedAttribute", {"Name": name}, data_type=data_type), "Attribute")


def _store_vector(t, geometry, name, value, selection=True):
    return store(t, geometry, name, value, selection, data_type="FLOAT_VECTOR", domain="POINT")


def squared(t, direction):
    """A direction pushed onto the tile's square: (x, y) / max(|x|, |y|)."""
    xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": direction})
    x, y = t.out(xyz, "X"), t.out(xyz, "Y")
    big = t.math("MAXIMUM", t.math("MAXIMUM", t.math("ABSOLUTE", x), t.math("ABSOLUTE", y)), 1e-6)
    return t.math("DIVIDE", x, big), t.math("DIVIDE", y, big)


def _point_value(t, geometry, value, index):
    return t.out(t.node("GeometryNodeSampleIndex", {"Geometry": geometry, "Value": value, "Index": index},
                        data_type="BOOLEAN", domain="POINT"))


def _skirts(t, mesh, coordinates):
    """Four border skirts: each side's outline edges (both vertices on the outline, KIND 1, at that side) extruded
    outward, the new vertices marked SIDE 1-4. ``coordinates`` gives a vertex's (x, y) on the tile's square."""
    mesh = store(t, mesh, SIDE, 0, domain="POINT")
    for side, (axis, sign, offset) in enumerate(SKIRTS, start=1):
        outline = t.compare("EQUAL", attribute(t, KIND, "INT"), 1.0)
        plain = t.compare("EQUAL", attribute(t, SIDE, "INT"), 0.0)
        at_side = t.compare("GREATER_EQUAL", t.math("MULTIPLY", coordinates()[axis], sign), 0.999)
        member = t.boolean("AND", t.boolean("AND", outline, plain), at_side)
        edge = t.node("GeometryNodeInputMeshEdgeVertices")
        selection = t.boolean("AND", _point_value(t, mesh, member, t.out(edge, "Vertex Index 1")),
                              _point_value(t, mesh, member, t.out(edge, "Vertex Index 2")))
        before = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": mesh}), "Point Count")
        # Linked, never a socket value: an unlinked Offset is the implicit normal field, which would stand every
        # skirt up off the tile's plane, where _orient cannot tell its winding (the grille's ends came out flipped).
        outward = t.out(t.node("ShaderNodeCombineXYZ", {"X": offset[0], "Y": offset[1], "Z": offset[2]}))
        mesh = t.out(t.node("GeometryNodeExtrudeMesh", {"Mesh": mesh, "Selection": selection, "Offset": outward,
                                                        "Offset Scale": 1.0}, mode="EDGES"), "Mesh")
        new = t.compare("GREATER_EQUAL", t.out(t.node("GeometryNodeInputIndex")), before)
        mesh = store(t, mesh, SIDE, side, new, domain="POINT")
    return mesh


def _orient(t, mesh):
    """Every face up (+Z), but walls (WALL) toward the tile's centre axis."""
    normal = t.out(t.node("GeometryNodeInputNormal"), "Normal")
    up = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": normal}), "Z")
    position = t.out(t.node("GeometryNodeInputPosition"))
    outward = vmath(t, "DOT_PRODUCT", normal, vmath(t, "MULTIPLY", position, (1.0, 1.0, 0.0)))
    wrong = t.out(t.node("GeometryNodeSwitch", {"Switch": attribute(t, WALL, "BOOLEAN"),
                                                "False": t.compare("LESS_THAN", up, 0.0),
                                                "True": t.compare("GREATER_THAN", outward, 0.0)},
                         input_type="BOOLEAN"))
    return t.out(t.node("GeometryNodeFlipFaces", {"Mesh": mesh, "Selection": wrong}))


def _mark_walls(t, mesh):
    """WALL: a face with a vertex on a hole's bottom (KIND 2) that is not the bottom itself (the test per vertex,
    captured there, then read per face)."""
    capture = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    capture.capture_items.new("FLOAT", "Deep")
    t.set(capture, "Geometry", mesh)
    t.set(capture, "Deep", t.math("ADD", t.compare("EQUAL", attribute(t, KIND, "INT"), 2.0), 0.0))
    mesh = t.out(capture, "Geometry")
    touches = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeFieldOnDomain", {
        "Value": t.out(capture, "Deep")}, domain="FACE", data_type="FLOAT")), 0.0)
    wall = t.boolean("AND", touches, t.boolean("NOT", attribute(t, CAP, "BOOLEAN")))
    return store(t, mesh, WALL, wall, data_type="BOOLEAN", domain="FACE")


def hole_tile(t):
    """One grille cell: the rim ring, the walls and the cap, and the four skirts."""
    t.next_column()
    position = t.out(t.node("GeometryNodeInputPosition"))
    circle = t.out(t.node("GeometryNodeMeshCircle", {"Vertices": SIDES, "Radius": 1.0}, fill_type="NONE"), "Mesh")
    ring = t.out(t.node("GeometryNodeExtrudeMesh", {"Mesh": circle, "Offset": position, "Offset Scale": 1.0},
                        mode="EDGES"), "Mesh")   # Out to radius 2, so the weld below never joins the two loops.
    ring = store(t, ring, KIND, 1, t.compare("GREATER_EQUAL", t.out(t.node("GeometryNodeInputIndex")),
                                             float(SIDES)), domain="POINT")
    walls = t.out(t.node("GeometryNodeMeshCylinder", {"Vertices": SIDES, "Radius": 1.0, "Depth": 1.0},
                         fill_type="NONE"), "Mesh")
    walls = _moved(t, walls, (0.0, 0.0, -0.5))
    low = t.compare("LESS_THAN", t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": position}), "Z"), -0.5)
    walls = store(t, walls, KIND, 2, low, domain="POINT")
    cap = t.out(t.node("GeometryNodeMeshCircle", {"Vertices": SIDES, "Radius": 1.0}, fill_type="NGON"), "Mesh")
    cap = store(t, _moved(t, cap, (0.0, 0.0, -1.0)), KIND, 2, domain="POINT")
    cap = store(t, cap, CAP, True, data_type="BOOLEAN", domain="FACE")
    mesh = joined(t, (ring, walls, cap))
    mesh = _store_vector(t, mesh, DIRECTION, vmath(t, "NORMALIZE", vmath(t, "MULTIPLY", position, (1.0, 1.0, 0.0))))
    t.next_column()
    mesh = t.out(t.node("GeometryNodeMergeByDistance", {"Geometry": mesh, "Distance": 1e-4}))
    mesh = _skirts(t, mesh, lambda: squared(t, attribute(t, DIRECTION)))
    return _orient(t, _mark_walls(t, mesh))


def cloth_tile(t):
    """One cloth cell: CLOTH_RESOLUTION quads a side over [-1, 1], the quads on each diagonal split along it (so a
    diamond seam is an edge both ways), the outline KIND 1, and the four skirts."""
    grid = t.out(t.node("GeometryNodeMeshGrid", {"Size X": 2.0, "Size Y": 2.0, "Vertices X": CLOTH_RESOLUTION + 1,
                                                 "Vertices Y": CLOTH_RESOLUTION + 1}), "Mesh")
    position = t.out(t.node("GeometryNodeInputPosition"))
    grid = _store_vector(t, grid, DIRECTION, position)
    xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": position})
    x, y = t.out(xyz, "X"), t.out(xyz, "Y")
    near = 0.5 / CLOTH_RESOLUTION
    for along, method in ((t.math("SUBTRACT", x, y), "Fixed"), (t.math("ADD", x, y), "Fixed Alternate")):
        grid = t.out(t.node("GeometryNodeTriangulate", {"Mesh": grid, "Selection": t.compare(
            "LESS_THAN", t.math("ABSOLUTE", along), near), "Quad Method": method}))
    edge = t.compare("GREATER_EQUAL", t.math("MAXIMUM", t.math("ABSOLUTE", x), t.math("ABSOLUTE", y)), 0.999)
    grid = store(t, grid, KIND, edge, domain="POINT")

    def coordinates():
        parts = t.node("ShaderNodeSeparateXYZ", {"Vector": attribute(t, DIRECTION)})
        return t.out(parts, "X"), t.out(parts, "Y")
    grid = _skirts(t, grid, coordinates)
    return _orient(t, store(t, grid, WALL, False, data_type="BOOLEAN", domain="FACE"))


def stitch(t):
    """One stitch, a unit ridge along X: two quads rising from Y = -0.5 and 0.5 to Z = 0.5 at Y = 0, facing up."""
    grid = t.out(t.node("GeometryNodeMeshGrid", {"Size X": 1.0, "Size Y": 1.0, "Vertices X": 2, "Vertices Y": 3}),
                 "Mesh")
    y = t.out(t.node("ShaderNodeSeparateXYZ", {"Vector": t.out(t.node("GeometryNodeInputPosition"))}), "Y")
    ridge = t.out(t.node("ShaderNodeCombineXYZ", {"Z": t.math("SUBTRACT", 0.5, t.math("ABSOLUTE", y))}))
    grid = t.out(t.node("GeometryNodeSetPosition", {"Geometry": grid, "Offset": ridge}))
    return _orient(t, store(t, grid, WALL, False, data_type="BOOLEAN", domain="FACE"))


def _stitch_points(t, rows):
    """Points along ``rows`` (each (start, end) in tile units), STITCHES evenly spaced on each, every point carrying
    its row's direction as ``STITCH_AXIS``."""
    clouds = []
    for start, end in rows:
        index = t.out(t.node("GeometryNodeInputIndex"))
        share = t.math("DIVIDE", t.math("ADD", index, 0.5), float(STITCHES))
        delta = tuple(b - a for a, b in zip(start, end))
        position = vmath(t, "ADD", (start[0], start[1], 0.0), vmath(t, "SCALE", (delta[0], delta[1], 0.0),
                                                                     scale=share))
        cloud = t.out(t.node("GeometryNodePoints", {"Count": STITCHES, "Position": position, "Radius": 0.01}))
        cloud = _store_vector(t, cloud, DIRECTION, t.out(t.node("GeometryNodeInputPosition")))
        clouds.append(_store_vector(t, cloud, STITCH_AXIS, (delta[0], delta[1], 0.0)))
    return joined(t, clouds)


def stitches(t):
    """Stitch points: inside all four seams of a cell (squares; channels keep the rows along their channel) and
    either side of both diagonals (diamonds)."""
    t.next_column()
    a, b = -1.0 + STITCH_INSET, 1.0 - STITCH_INSET
    along_u = [((a, y), (b, y)) for y in (a, b)]
    along_v = [((x, a), (x, b)) for x in (a, b)]
    shift = STITCH_INSET / math.sqrt(2.0)
    diagonals = []
    for sign in (1.0, -1.0):
        for side in (1.0, -1.0):
            offset = (shift * side, -shift * side * sign)
            start, end = (-1.0, -sign), (1.0, sign)
            diagonals.append(((start[0] + offset[0] + 0.1, start[1] + offset[1] + 0.1 * sign),
                              (end[0] + offset[0] - 0.1, end[1] + offset[1] - 0.1 * sign)))
    return _stitch_points(t, along_u + along_v), _stitch_points(t, diagonals)
