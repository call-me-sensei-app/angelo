# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Grilles and cloth as Geometry Nodes: a grid of tiles (``detail_pieces_tiles``) on each chosen quad, replacing it
(doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth").

A face takes a grid when it is chosen, has four corners and is strictly convex in world space (every turn of its
outline the same way, by at least CONVEX of the sides' lengths): a bilinear patch over such a quad never folds. Every
other face, and a quad too small for one cell inside its border, stays exactly as it is.

On a quad with corners P0..P3 (the mesh's own corners, in the object's space) a point (U, V) of [0, 1]^2 is the
bilinear P(U, V) = (1-U)(1-V) P0 + U(1-V) P1 + U V P2 + (1-U) V P3. Sizes are measured on the corners in the frame
(world metres): the quad's lengths along U and V are the means of its two sides each way, and a world distance d
along the face's outward normal is d times the frame's inverse applied to the world normal (the inverse transpose of
the object normal), so the detail is in metres on any object scale and outward on a mirrored object, while every
position is computed from the corners themselves. The grid (``detail_pieces_spec.grid_counts``) fills the quad less
a border (a grille's Margin, at least BORDER_SHARE of a cell; cloth's seam allowance, BORDER_SHARE of a cell). Each
tile's skirts on the grid's own edge reach the quad's corners: the border is a fan of triangles from P0..P3, so each
face edge keeps its two vertices and meets its neighbour (a grid of any count, or a face left as it was) edge to
edge. The grids are welded by identity, never by distance: cells share their outline vertices (each named by its
quad and grid column and row) and the skirts' corner vertices (each named by the mesh vertex it sits on), which join
the mesh's own vertex there (_weld); nothing inside a cell (a hole's rim and bottom) is welded. The kept mesh is
exactly what came in less the replaced faces and the edges and vertices only they used, and the weld gives the mesh's
vertices and edges it joins their own data and positions back (RESTORE). U is always the longer side (by world length,
on a tie by spec.AXIS_ORDER; when it is the face's second side the corners are read mirrored and the cells' faces
turned back), so a face wound the other way gets the same grid, seeds and triangulation. Grid faces carry their cell's
number (CELL_ATTRIBUTE), stitches their cell's.

* **Grilles**: each cell a hole: ROUND (a circle whose diameter is Opening of the cell's narrower side), SQUARE or
  SLOT (bars of (1 - Opening) of it, the same width both ways; slot cells SLOT_LENGTH cells long along the quad's
  longer side), Depth deep along the face normal (at least DEPTH_FLOOR of the cell), its bottom removed with Through. Rims and border are ``grille``,
  walls and bottoms ``opening``.
* **Cloth**: ``detail_pieces_cloth``.
"""

from . import detail_pieces_spec as spec, detail_pieces_tiles as tiles, detail_spec
from .detail_nodes import menu_default, menu_switch, store, vmath
from .detail_pieces_nodes import (GRILLE_INPUTS, GRILLE_ITEMS, Front, int_equal, mark,
                                  new_tree, numbered, over_limit, rounded, too_dense)

attribute = tiles.attribute
CONVEX = spec.CONVEX


def pattern_index(t, inputs, items):
    """The Pattern menu as an index (0, 1, ...): one Menu Switch per menu input, since Blender cannot tell a menu's
    items when its input feeds several."""
    return menu_switch(t, t.out(inputs, "Pattern"), {name: float(i) for i, name in enumerate(items)}, "FLOAT")


def pick(t, index, values, input_type="FLOAT"):
    """``values[index]``, a chain of Switch nodes."""
    out = values[-1]
    for i in range(len(values) - 2, -1, -1):
        out = t.out(t.node("GeometryNodeSwitch", {"Switch": t.compare("EQUAL", index, float(i)), "False": out,
                                                  "True": values[i]}, input_type=input_type))
    return out


# Socket types of the per-quad values the cells carry (see _quads and _grid).
_CARRIED = dict({name: "VECTOR" for name in ("P0", "P1", "P2", "P3", "Offset")},
                **{name: "INT" for name in ("Quad", "V0", "V1", "V2", "V3", "E0", "E1", "E2", "E3")},
                **{name: "BOOLEAN" for name in ("Take", "Eligible", "Swapped")},
                **{name: "FLOAT" for name in ("Length U", "Length V", "Share U", "Share V", "Inner U", "Inner V",
                                              "Count U", "Count V")})


def _direction(t, vector, matrix):
    return t.out(t.node("FunctionNodeTransformDirection", {"Direction": vector, "Transform": matrix}))


def _axis_first(t, a, b):
    """spec.axis_first in nodes: the first AXIS_ORDER key whose values differ by more than AXIS_TIE decides."""
    parts = [t.node("ShaderNodeSeparateXYZ", {"Vector": v}) for v in (a, b)]
    first = True
    for absolute, axis in reversed(spec.AXIS_ORDER):   # Built from the last key, so the first key is outermost.
        ka, kb = (t.out(part, "XYZ"[axis]) for part in parts)
        if absolute:
            ka, kb = t.math("ABSOLUTE", ka), t.math("ABSOLUTE", kb)
        decides = t.compare("GREATER_THAN", t.math("ABSOLUTE", t.math("SUBTRACT", ka, kb)), spec.AXIS_TIE)
        first = t.out(t.node("GeometryNodeSwitch", {"Switch": decides, "False": first,
                                                    "True": t.compare("GREATER_THAN", ka, kb)}, input_type="BOOLEAN"))
    return first


def _quads(t, front):
    """Per face of the mesh: its object-space corners P0..P3, its world lengths along U and V, the object-space
    offset of one world metre along its outward normal, and whether it takes a grid (chosen, four corners, strictly
    convex), all captured on the faces."""
    source = front.source
    position = t.out(t.node("GeometryNodeInputPosition"))
    corners, vertices, edges = [], [], []
    for sort in range(4):
        corner = t.out(t.node("GeometryNodeCornersOfFace", {"Sort Index": sort}), "Corner Index")
        vertex = t.out(t.node("GeometryNodeVertexOfCorner", {"Corner Index": corner}), "Vertex Index")
        vertices.append(vertex)
        edges.append(t.out(t.node("GeometryNodeEdgesOfCorner", {"Corner Index": corner}), "Next Edge Index"))
        corners.append(t.out(t.node("GeometryNodeSampleIndex", {"Geometry": source, "Value": position,
                                                                "Index": vertex},
                                    data_type="FLOAT_VECTOR", domain="POINT")))
    world = [_direction(t, corner, front.matrix) for corner in corners]   # The frame has no translation.
    sides = [vmath(t, "SUBTRACT", world[(k + 1) % 4], world[k]) for k in range(4)]
    lengths = [vmath(t, "LENGTH", side) for side in sides]
    length_u = t.math("MULTIPLY", t.math("ADD", lengths[0], lengths[2]), 0.5)
    length_v = t.math("MULTIPLY", t.math("ADD", lengths[3], lengths[1]), 0.5)
    turns = [vmath(t, "CROSS_PRODUCT", sides[k], sides[(k + 1) % 4]) for k in range(4)]
    total = vmath(t, "ADD", vmath(t, "ADD", turns[0], turns[1]), vmath(t, "ADD", turns[2], turns[3]))
    size = vmath(t, "LENGTH", total)
    convex = True
    for k in range(4):
        least = t.math("MULTIPLY", t.math("MULTIPLY", lengths[k], lengths[(k + 1) % 4]),
                       t.math("MULTIPLY", size, CONVEX))
        turn = t.compare("GREATER_THAN", vmath(t, "DOT_PRODUCT", turns[k], total), least)
        convex = turn if convex is True else t.boolean("AND", convex, turn)
    count = t.out(t.node("GeometryNodeCornersOfFace", {"Face Index": t.out(t.node("GeometryNodeInputIndex"))}),
                  "Total")
    eligible = t.boolean("AND", t.boolean("AND", front.chosen, t.compare("EQUAL", count, 4.0)), convex)
    normals = t.out(t.node("FunctionNodeTransposeMatrix", {"Matrix": front.inverse}), "Matrix")
    across = vmath(t, "CROSS_PRODUCT", vmath(t, "SUBTRACT", corners[2], corners[0]),
                   vmath(t, "SUBTRACT", corners[3], corners[1]))   # The quad's own normal (never a custom one).
    outward = vmath(t, "NORMALIZE", _direction(t, vmath(t, "NORMALIZE", across), normals))
    offset = _direction(t, outward, front.inverse)
    # Canonical axes: U is the longer side (spec.long_u: by world length, a tie by spec.AXIS_ORDER), so a
    # face wound the other way (an Apply Scale on a mirrored object) gets the same grid, cells, seeds and
    # triangulation. When V is longer the corners are read as P0, P3, P2, P1 (the face mirrored in its own
    # parameters), and Swapped turns the cells' faces back to the face's own winding.
    along_u = vmath(t, "NORMALIZE", sides[0])
    along_v = vmath(t, "NORMALIZE", vmath(t, "SUBTRACT", world[3], world[0]))
    tie = t.compare("LESS_EQUAL", t.math("ABSOLUTE", t.math("SUBTRACT", length_u, length_v)), t.math(
        "MULTIPLY", t.math("MAXIMUM", length_u, length_v), spec.LONG_TIE))
    longer = t.out(t.node("GeometryNodeSwitch", {"Switch": tie, "False": t.compare("GREATER_THAN", length_u, length_v),
                                                 "True": _axis_first(t, along_u, along_v)}, input_type="BOOLEAN"))
    swapped = t.boolean("NOT", longer)

    def either(a, b, kind):   # a, or b when swapped.
        return t.out(t.node("GeometryNodeSwitch", {"Switch": swapped, "False": a, "True": b}, input_type=kind))
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    values = {"P0": corners[0], "P1": either(corners[1], corners[3], "VECTOR"), "P2": corners[2],
              "P3": either(corners[3], corners[1], "VECTOR"), "Offset": offset,
              "Length U": either(length_u, length_v, "FLOAT"), "Length V": either(length_v, length_u, "FLOAT"),
              "Eligible": eligible, "Quad": t.out(t.node("GeometryNodeInputIndex")), "V0": vertices[0],
              "V1": either(vertices[1], vertices[3], "INT"), "V2": vertices[2],
              "V3": either(vertices[3], vertices[1], "INT"), "Swapped": swapped,
              # The mesh's edges P0-P1, P1-P2, P2-P3, P3-P0 (read mirrored: P0-P3, P3-P2, P2-P1, P1-P0).
              "E0": either(edges[0], edges[3], "INT"), "E1": either(edges[1], edges[2], "INT"),
              "E2": either(edges[2], edges[1], "INT"), "E3": either(edges[3], edges[0], "INT")}
    for name, value in values.items():
        capture.capture_items.new(_CARRIED.get(name, "BOOLEAN"), name)
        t.set(capture, name, value)
    t.set(capture, "Geometry", source)
    return t.out(capture, "Geometry"), {name: t.out(capture, name) for name in values}


def bilinear(t, quad, u, v):
    """P(U, V) on a quad (its captured corners)."""
    iu, iv = t.math("SUBTRACT", 1.0, u), t.math("SUBTRACT", 1.0, v)
    weights = (t.math("MULTIPLY", iu, iv), t.math("MULTIPLY", u, iv), t.math("MULTIPLY", u, v),
               t.math("MULTIPLY", iu, v))
    total = None
    for weight, name in zip(weights, ("P0", "P1", "P2", "P3")):
        term = vmath(t, "SCALE", quad[name], scale=weight)
        total = term if total is None else vmath(t, "ADD", total, term)
    return total


def _least(t, value, low):
    return t.math("MAXIMUM", rounded(t, value), low)


def _grid(t, mesh, quad, inputs, grille, pattern=None):
    """Border shares, cell counts and whether the grid fits (spec.grid_counts), captured on the faces; and the cells
    all the quads that take a grid make."""
    cell = t.out(inputs, "Cell Size")
    floor = t.math("MULTIPLY", cell, spec.BORDER_SHARE)
    border = t.math("MAXIMUM", t.out(inputs, "Margin"), floor) if grille else floor
    shares, inner = [], []
    for name in ("Length U", "Length V"):
        share = t.math("MINIMUM", t.math("DIVIDE", border, t.math("MAXIMUM", quad[name], 1e-30)), 0.45)
        shares.append(share)
        inner.append(t.math("MULTIPLY", quad[name], t.math("SUBTRACT", 1.0, t.math("MULTIPLY", share, 2.0))))
    along = [cell, cell]
    take = quad["Eligible"]
    if grille:
        least = t.math("MULTIPLY", cell, 0.5 * (1.0 - detail_spec.SIZE_SLACK))
        fits = t.boolean("AND", t.compare("GREATER_EQUAL", inner[0], least),
                         t.compare("GREATER_EQUAL", inner[1], least))
        take = t.boolean("AND", take, fits)
        slot = t.compare("EQUAL", pattern, float(GRILLE_ITEMS.index("Vent Slots")))
        along[0] = t.out(t.node("GeometryNodeSwitch", {"Switch": slot, "False": cell, "True": t.math(
            "MULTIPLY", cell, spec.SLOT_LENGTH)}, input_type="FLOAT"))   # Slots along U, the longer side.
    counts = [_least(t, t.math("DIVIDE", inner[axis], along[axis]), 1.0) for axis in (0, 1)]
    capture = t.node("GeometryNodeCaptureAttribute", domain="FACE")
    names = ("Share U", "Share V", "Inner U", "Inner V", "Count U", "Count V", "Take")
    for name, value in zip(names, shares + inner + counts + [take]):
        capture.capture_items.new(_CARRIED[name], name)
        t.set(capture, name, value)
    t.set(capture, "Geometry", mesh)
    grid = {name: t.out(capture, name) for name in names}
    total = t.out(t.node("GeometryNodeAttributeStatistic", {
        "Geometry": t.out(capture, "Geometry"), "Selection": grid["Take"],
        "Attribute": t.math("MULTIPLY", grid["Count U"], grid["Count V"])}, data_type="FLOAT", domain="FACE"), "Sum")
    return t.out(capture, "Geometry"), grid, total


_SAMPLED = {"VECTOR": "FLOAT_VECTOR", "INT": "INT", "BOOLEAN": "BOOLEAN", "FLOAT": "FLOAT"}
CELL_NUMBER = "_angelo_cell_number"   # Each tile vertex's cell number from 1, until it becomes CELL_ATTRIBUTE.


def _cells(t, mesh, quad, grid, tile):
    """One ``tile`` per cell of every quad that takes a grid, realized. The cells start from new points, one per
    face (never the mesh's own, so none of its attributes reaches them), each carrying its face's values sampled by
    index; each tile vertex carries those, its cell's (I, J) and CELL_NUMBER. Returns the cells, the quad's and the
    grid's values as fields there, and (I, J)."""
    faces = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": mesh}), "Face Count")
    carried = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    t.set(carried, "Geometry", t.out(t.node("GeometryNodePoints", {"Count": faces})))
    index = t.out(t.node("GeometryNodeInputIndex"))
    values = dict(quad, **grid)
    for name, kind in _CARRIED.items():
        carried.capture_items.new(kind, name)
        t.set(carried, name, t.out(t.node("GeometryNodeSampleIndex", {
            "Geometry": mesh, "Value": values[name], "Index": index}, data_type=_SAMPLED[kind], domain="FACE")))
    out = {name: t.out(carried, name) for name in _CARRIED}
    points = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": t.out(carried, "Geometry"), "Selection": t.boolean(
        "NOT", out["Take"])}, domain="POINT"))
    quad = {name: out[name] for name in quad if name in out}
    grid = {name: out[name] for name in grid if name in out}
    copies = t.node("GeometryNodeDuplicateElements", {"Geometry": points, "Amount": t.math(
        "MULTIPLY", grid["Count U"], grid["Count V"])}, domain="POINT")
    k = t.out(copies, "Duplicate Index")
    cell = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    for name in ("I", "J"):
        cell.capture_items.new("FLOAT", name)
    t.set(cell, "Geometry", t.out(copies, "Geometry"))
    t.set(cell, "I", t.math("FLOORED_MODULO", k, grid["Count U"]))
    t.set(cell, "J", t.math("FLOOR", t.math("DIVIDE", k, grid["Count U"])))
    numbered = store(t, t.out(cell, "Geometry"), CELL_NUMBER, t.math(
        "ADD", t.out(t.node("GeometryNodeInputIndex")), 1.0), data_type="INT", domain="POINT")
    instances = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": numbered, "Instance": tile}))
    realized = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": instances}))
    return realized, quad, grid, {name: t.out(cell, name) for name in ("I", "J")}


def _param(t, coord, index, count, share):
    """U (or V) of a tile coordinate in [-1, 1] in cell ``index`` of ``count``, inside the border ``share``."""
    inside = t.math("DIVIDE", t.math("ADD", index, t.math("MULTIPLY_ADD", coord, 0.5, 0.5)), count)
    return t.math("ADD", share, t.math("MULTIPLY", inside, t.math("SUBTRACT", 1.0, t.math("MULTIPLY", share, 2.0))))


def _canonical(t, coord, lattice):
    """A seam vertex's tile coordinate as the exact value of its place on the cell side (``lattice``: the sorted
    coordinates of a side's vertices), and that place's number: two cells sharing a vertex compute it to the same
    float, and a skirt's corner from the integer, never from a float that rounding may put either side of half."""
    steps = len(lattice) - 1
    spacing = 2.0 / steps
    number = t.math("FLOOR", t.math("ADD", t.math("DIVIDE", t.math("ADD", coord, 1.0), spacing), 0.5))
    if all(abs(value - (-1.0 + k * spacing)) < 1e-12 for k, value in enumerate(lattice)):
        return t.math("SUBTRACT", t.math("MULTIPLY", number, spacing), 1.0), number   # Exact multiples.
    nearest = None   # Uneven sides (a hole tile's square): the side's own values, picked by number.
    for k in range(steps, -1, -1):
        value = float(lattice[k])
        nearest = value if nearest is None else t.out(t.node("GeometryNodeSwitch", {
            "Switch": t.compare("EQUAL", number, float(k)), "False": nearest, "True": value}, input_type="FLOAT"))
    return nearest, number


def _corner(t, cell, number, count, steps):
    """0 or 1: the quad corner a skirt vertex goes to along its edge, from its place g = cell x steps + number on the
    grid's side (integers): the far corner once 2 g passes the side's steps, the near one at a tie."""
    place = t.math("ADD", t.math("MULTIPLY", cell, float(steps)), number)
    return t.math("ADD", t.compare("GREATER_THAN", t.math("MULTIPLY", place, 2.0), t.math(
        "MULTIPLY", count, float(steps))), 0.0)


WELD, KEY, TRUE = "_angelo_weld", "_angelo_weld_key", "_angelo_weld_true"   # The weld's own (see _weld).
# Which element of the mesh coming in a vertex or edge of the result stands for (its index + 1; 0 for none): the
# restore step (RESTORE) gives those their attributes back exactly. EDGE_OF_SIDE: a skirt's mesh edge, per vertex.
SOURCE_VERTEX, SOURCE_EDGE, EDGE_OF_SIDE = "_angelo_source_vertex", "_angelo_source_edge", "_angelo_edge_of_side"
RESTORE = "Restore attributes"   # A reroute's label: Add splices one restore per attribute of the mesh there.


def _place(t, cells, quad, grid, cell, local, seam, lattice):
    """Each tile vertex's (U, V) on its quad: inside the grid from ``local`` (its tile coordinates; for ``seam``
    vertices their canonical value on ``lattice``), a skirt's outer vertex at the quad's corner; skirts not on the
    grid's edge removed. Stores each weld vertex's identity (WELD, KEY; see _weld). Returns the cells and (U, V)."""
    side = attribute(t, tiles.SIDE, "INT")
    steps = len(lattice) - 1
    canon_u, number_u = _canonical(t, local[0], lattice)
    canon_v, number_v = _canonical(t, local[1], lattice)
    x = t.out(t.node("GeometryNodeSwitch", {"Switch": seam, "False": local[0], "True": canon_u}, input_type="FLOAT"))
    y = t.out(t.node("GeometryNodeSwitch", {"Switch": seam, "False": local[1], "True": canon_v}, input_type="FLOAT"))
    u = _param(t, x, cell["I"], grid["Count U"], grid["Share U"])
    v = _param(t, y, cell["J"], grid["Count V"], grid["Share V"])
    last_u, last_v = t.math("SUBTRACT", grid["Count U"], 1.0), t.math("SUBTRACT", grid["Count V"], 1.0)
    edges = (t.compare("LESS_THAN", cell["J"], 0.5), t.compare("GREATER_THAN", cell["J"], t.math("SUBTRACT", last_v, 0.5)),
             t.compare("LESS_THAN", cell["I"], 0.5), t.compare("GREATER_THAN", cell["I"], t.math("SUBTRACT", last_u, 0.5)))
    drop = False
    for number, edge in enumerate(edges, start=1):
        off = t.boolean("AND", t.compare("EQUAL", side, float(number)), t.boolean("NOT", edge))
        drop = off if drop is False else t.boolean("OR", drop, off)
    cells = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": cells, "Selection": drop}, domain="POINT"))
    corner_u = _corner(t, cell["I"], number_u, grid["Count U"], steps)
    corner_v = _corner(t, cell["J"], number_v, grid["Count V"], steps)
    snapped_u = pick(t, t.math("SUBTRACT", side, 1.0), (corner_u, corner_u, 0.0, 1.0))
    snapped_v = pick(t, t.math("SUBTRACT", side, 1.0), (0.0, 1.0, corner_v, corner_v))
    skirt = t.compare("GREATER_THAN", side, 0.5)
    u = t.out(t.node("GeometryNodeSwitch", {"Switch": skirt, "False": u, "True": snapped_u}, input_type="FLOAT"))
    v = t.out(t.node("GeometryNodeSwitch", {"Switch": skirt, "False": v, "True": snapped_v}, input_type="FLOAT"))
    # Identities: a skirt's outer vertex is the mesh vertex at its corner, -(vertex + 1); a lattice vertex is its
    # quad's (quad + 1, grid column, grid row), the column cell x steps + its place on the cell's side.
    corner = t.math("ADD", snapped_u, t.math("MULTIPLY", snapped_v, 2.0))   # 0 P0, 1 P1, 2 P3, 3 P2.
    vertex = pick(t, corner, (quad["V0"], quad["V1"], quad["V3"], quad["V2"]), "INT")
    lattice_key = t.out(t.node("ShaderNodeCombineXYZ", {
        "X": t.math("ADD", quad["Quad"], 1.0), "Y": t.math("MULTIPLY_ADD", cell["I"], float(steps), number_u),
        "Z": t.math("MULTIPLY_ADD", cell["J"], float(steps), number_v)}))
    corner_key = t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("SUBTRACT", -1.0, vertex)}))
    key = t.out(t.node("GeometryNodeSwitch", {"Switch": skirt, "False": lattice_key, "True": corner_key},
                       input_type="VECTOR"))
    cells = store(t, cells, KEY, key, data_type="FLOAT_VECTOR", domain="POINT")
    cells = store(t, cells, WELD, seam, data_type="BOOLEAN", domain="POINT")
    # A skirt's outer vertex is its corner's mesh vertex, and its side lies on the mesh edge of that side (side 1
    # P0-P1, 2 P3-P2, 3 P0-P3, 4 P1-P2): which source elements its welded vertex and border edge stand for.
    cells = store(t, cells, SOURCE_VERTEX, t.math("ADD", vertex, 1.0), skirt, data_type="INT", domain="POINT")
    edge = pick(t, t.math("SUBTRACT", side, 1.0), (quad["E0"], quad["E2"], quad["E3"], quad["E1"]), "INT")
    cells = store(t, cells, EDGE_OF_SIDE, t.math("ADD", edge, 1.0), skirt, data_type="INT", domain="POINT")
    return cells, u, v


def _weld(t, joined, mesh):
    """Welds by identity, never by distance: each WELD vertex (a cell's shared outline vertex, a skirt's corner, and
    the mesh's own vertex at a replaced face's corner) moves to its KEY (whole numbers, so two keys are equal or at
    least 1 apart), the coincident ones merge, and every vertex returns to its true place: a corner to its mesh
    vertex's position in ``mesh`` bit for bit (the merge blends what it joins by weights that can move a float by an
    ulp), the rest to TRUE (computed to the same floats by both cells, see _canonical). Nothing inside a cell is
    welded. The replaced region and the kept faces then share their vertices and edges: one closed mesh, which
    smoothing, Subdivision Surface, Bevel and Weighted Normal treat as one. The merge blends the attributes of what
    it joins; RESTORE gives the mesh's own vertices and edges theirs back (``detail_pieces_system``)."""
    weld = attribute(t, WELD, "BOOLEAN")
    joined = store(t, joined, TRUE, t.out(t.node("GeometryNodeInputPosition")), weld, data_type="FLOAT_VECTOR",
                   domain="POINT")
    joined = t.out(t.node("GeometryNodeSetPosition", {"Geometry": joined, "Selection": weld,
                                                      "Position": attribute(t, KEY)}))
    joined = t.out(t.node("GeometryNodeMergeByDistance", {"Geometry": joined, "Selection": weld, "Distance": 0.25}))
    joined = t.out(t.node("GeometryNodeSetPosition", {"Geometry": joined, "Selection": attribute(t, WELD, "BOOLEAN"),
                                                      "Position": attribute(t, TRUE)}))
    # The corner's mesh vertex from SOURCE_VERTEX, never from the blended float KEY: Blender mixes integers in
    # double, so the identical numbers the merge joins stay exact, where float32 averaging of a large key can move
    # it past the next integer.
    source = attribute(t, SOURCE_VERTEX, "INT")
    own = t.out(t.node("GeometryNodeSampleIndex", {"Geometry": mesh, "Value": t.out(t.node(
        "GeometryNodeInputPosition")), "Index": t.math("SUBTRACT", source, 1.0)}, data_type="FLOAT_VECTOR",
        domain="POINT"))
    joined = t.out(t.node("GeometryNodeSetPosition", {"Geometry": joined, "Selection": t.boolean(
        "AND", attribute(t, WELD, "BOOLEAN"), t.compare("GREATER_THAN", source, 0.5)), "Position": own}))
    restore = t.node("NodeReroute")
    restore.label = RESTORE
    t.tree.links.new(joined, restore.inputs[0])
    joined = restore.outputs[0]
    for name in tiles.TEMPORARY + (WELD, KEY, TRUE, SOURCE_VERTEX, SOURCE_EDGE, EDGE_OF_SIDE):
        joined = t.out(t.node("GeometryNodeRemoveAttribute", {"Geometry": joined, "Name": name}))
    return joined


def _kept(t, mesh, take):
    """The mesh less the faces that took a grid, and less the edges and vertices only those faces used; everything
    else as it came (loose vertices and edges, every attribute). Its vertices at a replaced face's corner carry
    their identity for the weld (KEY, WELD, SOURCE_VERTEX), and its edges beside a replaced face SOURCE_EDGE."""
    index = t.out(t.node("GeometryNodeInputIndex"))
    taken = t.math("ADD", take, 0.0)
    near_point = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeFieldOnDomain", {"Value": taken},
                                                        domain="POINT", data_type="FLOAT")), 0.0)
    near_edge = t.compare("GREATER_THAN", t.out(t.node("GeometryNodeFieldOnDomain", {"Value": taken},
                                                       domain="EDGE", data_type="FLOAT")), 0.0)
    mesh = store(t, mesh, KEY, t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("SUBTRACT", -1.0, index)})),
                 near_point, data_type="FLOAT_VECTOR", domain="POINT")
    mesh = store(t, mesh, WELD, near_point, data_type="BOOLEAN", domain="POINT")
    mesh = store(t, mesh, SOURCE_VERTEX, t.math("ADD", index, 1.0), near_point, data_type="INT", domain="POINT")
    mesh = store(t, mesh, SOURCE_EDGE, t.math("ADD", index, 1.0), near_edge, data_type="INT", domain="EDGE")
    edge_faces = t.out(t.node("GeometryNodeInputMeshEdgeNeighbors"), "Face Count")
    vertex_faces = t.out(t.node("GeometryNodeInputMeshVertexNeighbors"), "Face Count")
    had = t.node("GeometryNodeCaptureAttribute", domain="EDGE")
    had.capture_items.new("BOOLEAN", "Had")
    t.set(had, "Geometry", mesh)
    t.set(had, "Had", t.compare("GREATER_THAN", edge_faces, 0.0))
    used = t.node("GeometryNodeCaptureAttribute", domain="POINT")
    used.capture_items.new("BOOLEAN", "Had")
    t.set(used, "Geometry", t.out(had, "Geometry"))
    t.set(used, "Had", t.compare("GREATER_THAN", vertex_faces, 0.0))
    kept = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": t.out(used, "Geometry"), "Selection": take},
                        domain="FACE", mode="ONLY_FACE"))
    bare = t.compare("EQUAL", t.out(t.node("GeometryNodeInputMeshEdgeNeighbors"), "Face Count"), 0.0)
    kept = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": kept, "Selection": t.boolean(
        "AND", t.out(had, "Had"), bare)}, domain="EDGE", mode="EDGE_FACE"))
    alone = t.compare("EQUAL", t.out(t.node("GeometryNodeInputMeshVertexNeighbors"), "Vertex Count"), 0.0)
    return t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": kept, "Selection": t.boolean(
        "AND", t.out(used, "Had"), alone)}, domain="POINT"))


def _border_edges(t, detail):
    """SOURCE_EDGE on each generated edge between two different mesh corners (a skirt's outer edge): the mesh edge
    of its side, which it lies on and is welded to."""
    ends = t.node("GeometryNodeInputMeshEdgeVertices")

    def at(name, end):
        return t.out(t.node("GeometryNodeSampleIndex", {"Geometry": detail, "Value": attribute(t, name, "INT"),
                                                        "Index": t.out(ends, end)}, data_type="INT", domain="POINT"))
    first, second = at(SOURCE_VERTEX, "Vertex Index 1"), at(SOURCE_VERTEX, "Vertex Index 2")
    border = t.boolean("AND", t.boolean("AND", t.compare("GREATER_THAN", first, 0.0), t.compare(
        "GREATER_THAN", second, 0.0)), t.boolean("NOT", int_equal(t, first, second)))
    return store(t, detail, SOURCE_EDGE, at(EDGE_OF_SIDE, "Vertex Index 1"), border, data_type="INT", domain="EDGE")


def _replace(t, mesh, grid, detail):
    """The mesh less the faces that took a grid (_kept), joined with ``detail`` and welded to it (_weld)."""
    return _weld(t, tiles.joined(t, (_kept(t, mesh, grid["Take"]), mark(t, _border_edges(t, detail)))), mesh)


def build_grilles(name):
    tree, sockets, t = new_tree(name, GRILLE_INPUTS)
    inputs = t.node("NodeGroupInput")
    front = Front(t, inputs)
    pattern = pattern_index(t, inputs, GRILLE_ITEMS)
    mesh, quad = _quads(t, front)
    mesh, grid, total = _grid(t, mesh, quad, inputs, True, pattern)
    over = t.boolean("OR", over_limit(t, total, spec.MAX_GRILLE_CELLS), too_dense(t, front.raw))
    t.next_column()
    faces = grid   # The mesh's own (which faces are taken); below, quad and grid are the cells' copies.
    cells, quad, grid, cell = _cells(t, mesh, quad, grid, tiles.hole_tile(t))
    cells = numbered(t, cells, CELL_NUMBER)
    t.next_column()
    # Cell sizes in metres, then the hole's half extents in tile units (a cell is 2 across).
    size_u = t.math("DIVIDE", grid["Inner U"], grid["Count U"])
    size_v = t.math("DIVIDE", grid["Inner V"], grid["Count V"])
    narrow = t.math("MINIMUM", size_u, size_v)
    opening = t.out(inputs, "Opening")
    diameter = t.math("MULTIPLY", opening, narrow)
    bar = t.math("MULTIPLY", t.math("SUBTRACT", 1.0, opening), narrow)
    round_half = (t.math("DIVIDE", diameter, size_u), t.math("DIVIDE", diameter, size_v))
    bar_half = (t.math("SUBTRACT", 1.0, t.math("DIVIDE", bar, size_u)),
                t.math("SUBTRACT", 1.0, t.math("DIVIDE", bar, size_v)))
    kind = attribute(t, tiles.KIND, "INT")
    direction = attribute(t, tiles.DIRECTION)
    xyz = t.node("ShaderNodeSeparateXYZ", {"Vector": direction})
    c, s = t.out(xyz, "X"), t.out(xyz, "Y")
    square = tiles.squared(t, direction)
    is_round = t.compare("EQUAL", pattern, float(GRILLE_ITEMS.index("Round")))
    outer = t.boolean("OR", t.compare("EQUAL", kind, 1.0), t.compare("GREATER_THAN", attribute(
        t, tiles.SIDE, "INT"), 0.5))
    local = []
    for axis in range(2):
        hole = t.out(t.node("GeometryNodeSwitch", {"Switch": is_round, "False": t.math(
            "MULTIPLY", square[axis], bar_half[axis]), "True": t.math("MULTIPLY", (c, s)[axis], round_half[axis])},
            input_type="FLOAT"))
        local.append(t.out(t.node("GeometryNodeSwitch", {"Switch": outer, "False": hole, "True": square[axis]},
                                  input_type="FLOAT")))
    cells, u, v = _place(t, cells, quad, grid, cell, local, outer, tiles.HOLE_SIDE)
    bottom = t.math("ADD", t.compare("EQUAL", kind, 2.0), 0.0)
    depth = t.math("MAXIMUM", t.out(inputs, "Depth"), t.math("MULTIPLY", narrow, spec.DEPTH_FLOOR))
    down = vmath(t, "SCALE", quad["Offset"], scale=t.math("MULTIPLY", depth, bottom))
    cells = t.out(t.node("GeometryNodeSetPosition", {"Geometry": cells, "Position": vmath(
        t, "SUBTRACT", bilinear(t, quad, u, v), down)}))
    cells = t.out(t.node("GeometryNodeFlipFaces", {"Mesh": cells, "Selection": quad["Swapped"]}))   # See _quads.
    cap = attribute(t, tiles.CAP, "BOOLEAN")
    cells = t.out(t.node("GeometryNodeDeleteGeometry", {"Geometry": cells, "Selection": t.boolean(
        "AND", cap, t.out(inputs, "Through"))}, domain="FACE"))
    cells = store(t, cells, detail_spec.ROLE_ATTRIBUTE, detail_spec.ROLES["grille"])
    cells = store(t, cells, detail_spec.ROLE_ATTRIBUTE, detail_spec.ROLES["opening"], t.boolean(
        "OR", attribute(t, tiles.WALL, "BOOLEAN"), cap))
    cells = t.out(t.node("GeometryNodeSetShadeSmooth", {"Geometry": cells, "Shade Smooth": False}, domain="FACE"))
    t.next_column()
    front.finish(tree, sockets, _replace(t, mesh, faces, cells), over)
    menu_default(tree, sockets, "Pattern", "Round")
    return tree
