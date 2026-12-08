# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cloth as Geometry Nodes, on the grid of ``detail_pieces_grid`` (its quads, frame, cells, placement, identity welds
and replacement; doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth").

**Cloth**: cells raised along the face normal by Puff x h, with c the cell coordinates and p(x) = sin(pi x)^0.7:
SQUARES p(frac(c_u)) p(frac(c_v)); CHANNELS (along the quad's longer side) p of the across coordinate times the
ends' ease; DIAMONDS p(frac(a)) p(frac(b)) times both eases, a and b the coordinates' sum and difference. The ease
is p(min(distance to the grid's end / cell, 0.5)), so the cloth meets its border flat. Each cell's height is
scaled by 1 - Variation r, r seeded per cell (per diamond, per channel) by integer hashing. Stitches: short ridges
beside the seams (along the channels for CHANNELS), seated by a ray on their own quad's cloth, sized by the cell. Faces are
``cloth``, stitches ``stitch``.
"""

import math

from . import detail_pieces_spec as spec, detail_pieces_tiles as tiles, detail_spec
from .detail_nodes import menu_default, store, vmath
from .detail_pieces_grid import (CELL_NUMBER, _cells, _direction, _grid, _place, _quads, _replace, attribute,
                                 bilinear, pattern_index, pick)
from .detail_pieces_nodes import (CLOTH_INPUTS, CLOTH_ITEMS, Front, int_equal, new_tree, numbered, over_limit,
                                  too_dense)

def _profile(t, x):
    """p(x) = sin(pi clamp(x, 0, 1))^0.7: 0 at a seam, 1 mid-cell, steep at the seam (a pinched puff)."""
    clamped = t.math("MINIMUM", t.math("MAXIMUM", x, 0.0), 1.0)
    return t.math("POWER", t.math("MAXIMUM", t.math("SINE", t.math("MULTIPLY", clamped, math.pi)), 0.0), 0.7)


def _ease(t, share, length, cell):
    """p(min(distance to the grid's nearer end / cell, 0.5)): 0 at the grid's edge, 1 half a cell in."""
    to_end = t.math("MULTIPLY", t.math("MINIMUM", share, t.math("SUBTRACT", 1.0, share)), length)
    return _profile(t, t.math("MINIMUM", t.math("DIVIDE", to_end, cell), 0.5))


def _hash(t, value, seed):
    return t.out(t.node("FunctionNodeHashValue", {"Value": value, "Seed": seed}, data_type="INT"))


def _height(t, inputs, grid, cu, cv, quad_id, pattern):
    """The cloth's height share h x (1 - Variation r) at cell coordinates (cu, cv) (see the module's docstring)."""
    cell = t.out(inputs, "Cell Size")
    ease_u = _ease(t, t.math("DIVIDE", cu, grid["Count U"]), grid["Inner U"], cell)
    ease_v = _ease(t, t.math("DIVIDE", cv, grid["Count V"]), grid["Inner V"], cell)
    squares = t.math("MULTIPLY", _profile(t, t.math("FRACT", cu)), _profile(t, t.math("FRACT", cv)))
    channels = t.math("MULTIPLY", _profile(t, t.math("FRACT", cv)), ease_u)   # Along U, the longer side.
    a, b = t.math("ADD", cu, cv), t.math("SUBTRACT", cu, cv)
    diamonds = t.math("MULTIPLY", t.math("MULTIPLY", _profile(t, t.math("FRACT", a)), _profile(t, t.math("FRACT", b))),
                      t.math("MULTIPLY", ease_u, ease_v))
    height = pick(t, pattern, (squares, channels, diamonds))
    across = cv

    def whole(value):   # An integer, as the hash takes it.
        return t.math("FLOOR", value)
    ident = pick(t, pattern, (_hash(t, whole(cu), _hash(t, whole(cv), quad_id)), _hash(t, whole(across), quad_id),
                              _hash(t, whole(a), _hash(t, whole(b), quad_id))), "INT")
    r = t.out(t.node("FunctionNodeRandomValue", {"Min": 0.0, "Max": 1.0, "ID": ident, "Seed": t.out(inputs, "Seed")},
                     data_type="FLOAT"))
    return t.math("MULTIPLY", height, t.math("SUBTRACT", 1.0, t.math("MULTIPLY", t.out(inputs, "Variation"), r)))


def build_cloth(name):
    tree, sockets, t = new_tree(name, CLOTH_INPUTS)
    inputs = t.node("NodeGroupInput")
    front = Front(t, inputs)
    pattern = pattern_index(t, inputs, CLOTH_ITEMS)
    mesh, quad = _quads(t, front)
    mesh, grid, total = _grid(t, mesh, quad, inputs, False)
    over = t.boolean("OR", over_limit(t, total, spec.MAX_CLOTH_CELLS), too_dense(t, front.raw))
    t.next_column()
    squares, diamonds = tiles.stitches(t)
    seams = pick(t, t.math("MINIMUM", pattern, 2.0), (squares, squares, diamonds), "GEOMETRY")
    faces = grid   # The mesh's own (which faces are taken); below, quad and grid are the cells' copies.
    cells, quad, grid, cell = _cells(t, mesh, quad, grid, tiles.joined(t, (tiles.cloth_tile(t), seams)))
    t.next_column()
    xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": attribute(t, tiles.DIRECTION)})
    local = (t.out(xyz, "X"), t.out(xyz, "Y"))
    seam = t.boolean("OR", t.compare("EQUAL", attribute(t, tiles.KIND, "INT"), 1.0), t.compare(
        "GREATER_THAN", attribute(t, tiles.SIDE, "INT"), 0.5))   # Not the stitch points: they are off the lattice.
    cells, u, v = _place(t, cells, quad, grid, cell, local, seam, tiles.CLOTH_SIDE)
    cu = t.math("ADD", cell["I"], t.math("MULTIPLY_ADD", local[0], 0.5, 0.5))
    cv = t.math("ADD", cell["J"], t.math("MULTIPLY_ADD", local[1], 0.5, 0.5))
    inside = t.compare("LESS_THAN", attribute(t, tiles.SIDE, "INT"), 0.5)
    height = _height(t, inputs, grid, cu, cv, t.math("ADD", quad["Quad"], 0.0), pattern)
    lift = t.math("MULTIPLY", t.out(inputs, "Puff"), t.math("MULTIPLY", height, t.math("ADD", inside, 0.0)))
    cells = t.out(t.node("GeometryNodeSetPosition", {"Geometry": cells, "Position": vmath(
        t, "ADD", bilinear(t, quad, u, v), vmath(t, "SCALE", quad["Offset"], scale=lift))}))
    cells = t.out(t.node("GeometryNodeFlipFaces", {"Mesh": cells, "Selection": quad["Swapped"]}))   # See _quads.
    parts = t.node("GeometryNodeSeparateComponents", {"Geometry": cells})
    cloth = numbered(t, t.out(parts, "Mesh"), CELL_NUMBER)
    cloth = store(t, cloth, detail_spec.ROLE_ATTRIBUTE, detail_spec.ROLES["cloth"])
    cloth = t.out(t.node("GeometryNodeSetShadeSmooth", {"Geometry": cloth, "Shade Smooth": True}, domain="FACE"))
    t.next_column()
    stitches = _stitches(t, front, inputs, quad, grid, cloth, t.out(parts, "Point Cloud"), pattern)
    stitches = t.out(t.node("GeometryNodeSwitch", {"Switch": t.out(inputs, "Stitches"), "True": stitches},
                            input_type="GEOMETRY"))   # Off: an empty geometry.
    detail = tiles.joined(t, (cloth, stitches))
    front.finish(tree, sockets, _replace(t, mesh, faces, detail), over)
    menu_default(tree, sockets, "Pattern", "Squares")
    return tree


def _stitches(t, front, inputs, quad, grid, cloth, cloud, pattern):
    """A short ridge on each stitch point, along its row (for channels only the rows along the channels), seated on
    the cloth by a ray along the face normal and sized by its cell, all in the frame (world metres), then moved back:
    the same in the world on any object scale, and through Apply Transform."""
    axis = t.node("ShaderNodeSeparateXYZ", {"Vector": attribute(t, tiles.STITCH_AXIS)})
    along_u = t.compare("GREATER_THAN", t.math("ABSOLUTE", t.out(axis, "X")), 0.5)
    channels = t.compare("EQUAL", pattern, float(CLOTH_ITEMS.index("Channels")))
    across = t.boolean("AND", channels, t.boolean("NOT", along_u))   # Channels run along U, the longer side.
    cloud = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": cloud, "Selection": across}, domain="POINT"))
    in_frame = (lambda geometry: tiles_transform(t, geometry, front.matrix))
    cloud, target = in_frame(cloud), in_frame(cloth)
    up = vmath(t, "NORMALIZE", _direction(t, quad["Offset"], front.matrix))   # The world outward normal.
    span_u = _direction(t, vmath(t, "SUBTRACT", quad["P1"], quad["P0"]), front.matrix)
    span_v = _direction(t, vmath(t, "SUBTRACT", quad["P3"], quad["P0"]), front.matrix)
    tangent = vmath(t, "NORMALIZE", vmath(t, "ADD", vmath(t, "SCALE", span_u, scale=t.out(axis, "X")), vmath(
        t, "SCALE", span_v, scale=t.out(axis, "Y"))))
    cell = t.math("MINIMUM", t.math("DIVIDE", grid["Inner U"], grid["Count U"]),
                  t.math("DIVIDE", grid["Inner V"], grid["Count V"]))   # World metres.
    rise = t.math("ADD", t.out(inputs, "Puff"), cell)
    here = t.out(t.node("GeometryNodeInputPosition"))
    ray = t.node("GeometryNodeRaycast", {"Target Geometry": target, "Attribute": quad["Quad"], "Source Position": vmath(
        t, "ADD", here, vmath(t, "SCALE", up, scale=rise)), "Ray Direction": vmath(t, "SCALE", up, scale=-1.0),
        "Ray Length": t.math("MULTIPLY", rise, 3.0), "Interpolation": "Nearest"}, data_type="INT")
    thick = t.math("MULTIPLY", cell, 0.02)
    # Seated only on its own quad's cloth (a ray that first meets another patch drops the stitch), the answer read
    # before any point moves.
    seat = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    seat.capture_items.new("VECTOR", "Seat")
    seat.capture_items.new("BOOLEAN", "Own")
    t.set(seat, "Geometry", cloud)
    t.set(seat, "Seat", vmath(t, "SUBTRACT", t.out(ray, "Hit Position"), vmath(
        t, "SCALE", up, scale=t.math("MULTIPLY", thick, 0.2))))
    t.set(seat, "Own", t.boolean("AND", t.out(ray, "Is Hit"), int_equal(t, t.out(ray, "Attribute"), quad["Quad"])))
    cloud = t.out(t.node("GeometryNodeSetPosition", {"Geometry": t.out(seat, "Geometry"),
                                                     "Position": t.out(seat, "Seat")}))
    cloud = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": cloud, "Selection": t.boolean(
        "NOT", t.out(seat, "Own"))}, domain="POINT"))
    rotation = t.out(t.node("FunctionNodeAxesToRotation", {"Primary Axis": up, "Secondary Axis": tangent},
                            primary_axis="Z", secondary_axis="X"))
    dash = store(t, tiles.stitch(t), detail_spec.ROLE_ATTRIBUTE, detail_spec.ROLES["stitch"])
    length = t.math("MULTIPLY", cell, 0.07)
    dashes = t.out(t.node("GeometryNodeInstanceOnPoints", {
        "Points": cloud, "Instance": dash, "Rotation": rotation,
        "Scale": t.out(t.node("ShaderNodeCombineXYZ", {"X": length, "Y": thick, "Z": thick}))}))
    return front.back(numbered(t, t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": dashes})), CELL_NUMBER))


def tiles_transform(t, geometry, matrix):
    node = t.node("GeometryNodeTransform", {"Geometry": geometry})
    t.set(node, "Mode", "Matrix")
    t.set(node, "Transform", matrix)
    return t.out(node)
