# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fasteners, grilles and cloth on faces: parameters, automatic sizes and the work a call makes. Pure (NumPy, no
Blender). Contract: doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth".

The three kinds share the panels' choice of faces (``detail_spec.FACES``, ``direction``, ``angle``, ``attribute``)
and their world frame; each puts its own geometry on every chosen face:

* **FASTENERS**: a head (rivet, slotted or cross screw, hex bolt, or a seeded mix) at each corner of the face's
  outline moved in by ``margin`` (an exact miter: ``margin`` from both edges), and with ROWS, ``spacing`` apart
  along each side between them. A face too small to hold its moved-in outline gets none.
* **GRILLE**: a chosen face that is a strictly convex quad (``convex_quad``) keeps a ``margin`` border (at least
  BORDER_SHARE of a cell) and the rest becomes a grid of cells about ``cell_size`` square (SLOT cells SLOT_LENGTH
  times longer along the face's longer side), each with a ROUND opening whose diameter, or a SQUARE or SLOT opening
  whose width, is ``opening`` of the cell's narrower side, ``depth`` deep, open at the bottom with ``through``. Other
  faces stay as they are.
* **CLOTH**: such a quad, less a seam allowance of BORDER_SHARE of a cell, becomes puffed cells about ``cell_size``
  across, SQUARES, CHANNELS along the longer side or DIAMONDS, rising ``puff`` at most (each cell seeded down by up
  to ``variation``), pinched at every seam and flat at the border, with stitch rows beside the seams.

``fastener_counts`` and ``grid_counts`` are the node's own arithmetic in float64, for the refusal before anything
changes; the node holds the same limits itself, and the operator checks what the node made before it keeps the
modifier. Heads are counted before seating (a head whose point is off its face is not made), so their estimate is an
upper bound; cells are counted exactly. Every count rounds with ``detail_spec.SIZE_SLACK`` as panels
do: round dimensions land exactly on a half (a 3.8 m row at 0.4 m spacing), and without the slack float32 in the node,
float64 here or the noise an Apply Transform leaves would round it either way.
Model-facing refusals are English.
"""

import math

from . import detail_spec, lazy_import, read_only

np = lazy_import.module("numpy", globals(), "np")   # The registry's bare-python import (lazy_import).

KINDS = ("FASTENERS", "GRILLE", "CLOTH")
MADE_ATTRIBUTE = "angelo_detail_made"   # On the faces a pieces modifier made (reset at its input): its receipt's scope.
CELL_ATTRIBUTE = "angelo_detail_cell"   # On those faces: the head's or cell's number from 1 (faces survive any weld).
# The most vertices, edges or faces a grille or cloth takes: its weld and restore carry each one's index (+ 1) through
# float32 and Blender's Round (floor(x + 0.5) in float32), exact only while x + 0.5 is: up to 2**22. Add refuses more,
# and the groups themselves pass a denser mesh through with the warning (nodes.too_dense).
MAX_GRID_ELEMENTS = 2 ** 22
# Every working attribute the groups write and remove before their output; each is removed at the input too, so a
# mesh's own attribute under one of these names never steers a weld or a placement (checked: test_native_detail_pieces).
PRIVATE = ("_angelo_cell_number", "_angelo_weld", "_angelo_weld_key", "_angelo_weld_true", "_angelo_source_vertex",
           "_angelo_source_edge", "_angelo_edge_of_side", "_angelo_head", "_angelo_corner", "_angelo_tile_kind",
           "_angelo_tile_direction", "_angelo_tile_side", "_angelo_tile_cap", "_angelo_tile_wall", "_angelo_tile_axis")
HEADS = ("RIVET", "SCREW", "BOLT", "MIXED")
LAYOUTS = ("CORNERS", "ROWS")
GRILLE_PATTERNS = ("ROUND", "SQUARE", "SLOT")
CLOTH_PATTERNS = ("SQUARES", "CHANNELS", "DIAMONDS")
MAX_FASTENERS = 20_000      # Heads one modifier makes at most (about 60 faces each).
MAX_PER_SIDE = 1024         # Heads along one side of a face at most.
MAX_GRILLE_CELLS = 30_000   # Grille cells one modifier makes at most (33 faces each).
MAX_CLOTH_CELLS = 10_000    # Cloth cells one modifier makes at most (80 faces each, 104 with stitches).
MITER_LIMIT = 4.0           # A corner's moved-in point is at most this many margins from the corner.
BORDER_SHARE = 0.02         # A grid's thinnest border, of a cell: a grille's Margin floor, cloth's seam allowance.
CONVEX = 1e-4               # A quad's outline must turn the same way at every corner by this share of its sides.
SLOT_LENGTH = 4.0           # A slot cell is this many cell sizes long.
LONG_TIE = 1e-5             # Sides within this share of each other are a tie, decided by AXIS_ORDER.
# The tie's order of a side's world direction: nearer world X, then Y, then Z, then the signed components (keys
# within AXIS_TIE are equal): two sides of one face differ in one of them, so the order never needs a winding.
AXIS_ORDER = ((True, 0), (True, 1), (True, 2), (False, 0), (False, 1), (False, 2))
AXIS_TIE = 1e-5
AUTO_FASTENER = 0.05        # A head's diameter, of the square root of the median chosen face's area.
AUTO_SPACING = 4.0          # Head diameters between heads in a row.
AUTO_GRILLE_CELL = 0.1      # Of the square root of the median chosen face's area.
AUTO_CLOTH_CELL = 0.25
AUTO_PUFF = 0.2             # Of the cell size.
AUTO_GRILLE_DEPTH = 0.5     # Of the cell size.
AUTO_GRILLE_MARGIN = 0.75   # Of the cell size.
DEPTH_FLOOR = 0.01           # A hole is at least this share of its narrower cell side deep (walls never vanish).

PIECE_DEFAULTS = read_only.frozen({
    "kind": "FASTENERS", "faces": "ALL", "direction": [0.0, 0.0, 1.0], "angle": 30.0, "attribute": "",
    "head": "SCREW", "layout": "ROWS", "size": 0.0, "spacing": 0.0, "margin": 0.0,
    "grille_pattern": "ROUND", "cloth_pattern": "SQUARES", "cell_size": 0.0, "opening": 0.6, "depth": 0.0,
    "through": False, "puff": 0.0, "variation": 0.3, "stitches": True, "seed": 0,
})   # Read only: an agent script cannot change what a check fills in.
# The parameters each kind reads beyond the face choice and seed; another kind's must stay at their defaults.
KIND_KEYS = read_only.frozen({
    "FASTENERS": ["head", "layout", "size", "spacing", "margin", "seed"],
    "GRILLE": ["grille_pattern", "cell_size", "opening", "depth", "through", "margin"],   # Nothing seeded.
    "CLOTH": ["cloth_pattern", "cell_size", "puff", "variation", "stitches", "seed"],
})
SHARED = ("kind", "faces", "direction", "angle", "attribute")
_error, _number, _choice = detail_spec._error, detail_spec._number, detail_spec._choice


def check_pieces(params):
    """Checked parameters with every default filled; 0 for a size means automatic (``resolve_pieces``)."""
    p = detail_spec._merged(params, PIECE_DEFAULTS)
    panel_keys = {key: p[key] for key in ("faces", "direction", "angle", "attribute", "seed")}
    out = detail_spec.check_panels(panel_keys)
    out = {key: out[key] for key in panel_keys}
    out["kind"] = _choice(p, "kind", KINDS)
    if out["faces"] == "ATTRIBUTE" and out["attribute"].startswith("."):
        raise _error("attribute %s begins with a dot: Pieces Add rejects face-mask names beginning with a dot; "
                     "rename or copy the mask to a name without a leading dot" % out["attribute"])
    used = set(SHARED) | set(KIND_KEYS[out["kind"]])
    stray = sorted(key for key in PIECE_DEFAULTS if key not in used and not _default(p[key], PIECE_DEFAULTS[key]))
    if stray:
        raise _error("%s %s not read by kind %s; leave %s out or pick the kind that reads %s"
                     % (", ".join(stray), "is" if len(stray) == 1 else "are", out["kind"],
                        "it" if len(stray) == 1 else "them", "it" if len(stray) == 1 else "them"))
    out.update(head=_choice(p, "head", HEADS), layout=_choice(p, "layout", LAYOUTS),
               grille_pattern=_choice(p, "grille_pattern", GRILLE_PATTERNS),
               cloth_pattern=_choice(p, "cloth_pattern", CLOTH_PATTERNS))
    for key, high in (("size", 1e3), ("spacing", 1e4), ("margin", 1e3), ("cell_size", 1e4), ("depth", 1e3),
                      ("puff", 1e3)):
        out[key] = _number(p, key, 0.0, high)
    out["opening"] = _number(p, "opening", 0.05, 0.95)
    out["variation"] = _number(p, "variation", 0.0, 1.0)
    for key in ("through", "stitches"):
        if not isinstance(p[key], bool):
            raise _error("%s is true or false" % key)
        out[key] = p[key]
    return out


def _default(value, default):
    """Whether ``value`` is the default, a float within float32 rounding of it (an operator's property is float32)."""
    if isinstance(default, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return abs(value - default) <= 1e-6 * max(1.0, abs(default))
    if isinstance(default, (list, tuple)) and isinstance(value, (list, tuple)) and len(value) == len(default):
        return all(_default(a, b) for a, b in zip(value, default))
    return value == default


def resolve_pieces(params, median_area):
    """``params`` (checked) with automatic sizes from the median chosen face's world area."""
    out = dict(params)
    side = math.sqrt(max(median_area, 0.0))
    if side <= 0.0:
        raise _error("the chosen faces have no area", reason="no_area")
    if out["kind"] == "FASTENERS":
        out["size"] = out["size"] or AUTO_FASTENER * side
        out["spacing"] = out["spacing"] or AUTO_SPACING * out["size"]
        out["margin"] = out["margin"] or out["size"]
        if out["layout"] == "ROWS" and out["spacing"] < out["size"] * (1.0 - 1e-9):
            raise _error("spacing %.4g is under the head size %.4g: heads would overlap; widen spacing"
                         % (out["spacing"], out["size"]), reason="spacing_too_close")
    elif out["kind"] == "GRILLE":
        out["cell_size"] = out["cell_size"] or AUTO_GRILLE_CELL * side
        out["depth"] = out["depth"] or AUTO_GRILLE_DEPTH * out["cell_size"]
        out["margin"] = out["margin"] or AUTO_GRILLE_MARGIN * out["cell_size"]
    else:
        out["cell_size"] = out["cell_size"] or AUTO_CLOTH_CELL * side
        out["puff"] = out["puff"] or AUTO_PUFF * out["cell_size"]
    return out


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-30)


def inset_outline(points, normal, margin):
    """A face's outline moved in by ``margin`` (``points`` its corners in order, ``normal`` its unit normal): each
    corner's miter point, at most MITER_LIMIT margins away. As the node computes it."""
    points = np.asarray(points, dtype=np.float64)
    nxt, prv = np.roll(points, -1, axis=0), np.roll(points, 1, axis=0)
    inward = _unit(np.cross(normal, _unit(nxt - points)))
    inward_prev = _unit(np.cross(normal, _unit(points - prv)))
    miter = (inward + inward_prev) * margin / np.maximum(1.0 + np.einsum("ij,ij->i", inward, inward_prev), 1e-6)[:,
                                                                                                                 None]
    length = np.linalg.norm(miter, axis=1)
    miter *= np.minimum(1.0, MITER_LIMIT * margin / np.maximum(length, 1e-30))[:, None]
    return points + miter


def fastener_counts(points, normal, margin, spacing, rows):
    """Heads per side of one face (0 for every side when the moved-in outline does not fit the face)."""
    points = np.asarray(points, dtype=np.float64)
    moved = inset_outline(points, normal, margin)
    sides = np.roll(moved, -1, axis=0) - moved
    forward = np.einsum("ij,ij->i", sides, _unit(np.roll(points, -1, axis=0) - points)) > 0.0
    if not forward.all():
        return np.zeros(len(points), dtype=np.int64)
    if not rows:
        return np.ones(len(points), dtype=np.int64)
    lengths = np.linalg.norm(sides, axis=1)
    return np.clip(_rounded(lengths / spacing), 1, MAX_PER_SIDE).astype(np.int64)


def convex_quad(points):
    """Whether a face (its corners, world space) takes a grid: four corners, its outline turning the same way at every
    corner by at least CONVEX of its sides' lengths (a bilinear patch over it never folds)."""
    points = np.asarray(points, dtype=np.float64)
    if len(points) != 4:
        return False
    sides = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(sides, axis=1)
    turns = np.cross(sides, np.roll(sides, -1, axis=0))
    total = turns.sum(axis=0)
    size = np.linalg.norm(total)
    return bool(np.all(turns @ total > CONVEX * lengths * np.roll(lengths, -1) * size))


def quad_sides(quad):
    """A quad's mean lengths along its first side (U) and across (V), as the node measures them."""
    p0, p1, p2, p3 = quad
    return (0.5 * (np.linalg.norm(p1 - p0) + np.linalg.norm(p2 - p3)),
            0.5 * (np.linalg.norm(p3 - p0) + np.linalg.norm(p2 - p1)))


def _rounded(ratio):
    """round(ratio), a half rounding up whatever float noise it carries (SIZE_SLACK)."""
    return np.floor(np.asarray(ratio, dtype=np.float64) * (1.0 + detail_spec.SIZE_SLACK) + 0.5)


def long_u(length_u, length_v, along_u=None, along_v=None):
    """Whether U is a quad's longer side (the grid's own U): by world length (``quad_sides``), and on a tie (within
    LONG_TIE) the side whose world direction (``along_u``, ``along_v``: unit vectors or arrays of them, the two
    sides from the first corner) comes first in AXIS_ORDER, so the choice never depends on the face's winding (an
    Apply Scale on a mirrored object swaps the two and keeps the first corner). Without directions a tie goes to U."""
    length_u, length_v = np.asarray(length_u, dtype=np.float64), np.asarray(length_v, dtype=np.float64)
    tie = np.abs(length_u - length_v) <= np.maximum(length_u, length_v) * LONG_TIE
    first = np.ones_like(tie) if along_u is None else axis_first(along_u, along_v)
    return np.where(tie, first, length_u > length_v)


def axis_first(a, b):
    """Whether direction ``a`` comes before ``b`` (arrays of unit vectors) in AXIS_ORDER: the first key whose two
    values differ by more than AXIS_TIE decides, the larger first. Two distinct sides of a convex quad always differ
    in some key, and the order is the same whichever of the two is called ``a``."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    first = np.ones(a.shape[:-1], dtype=bool)
    decided = np.zeros(a.shape[:-1], dtype=bool)
    for absolute, axis in AXIS_ORDER:
        ka, kb = (np.abs(a[..., axis]), np.abs(b[..., axis])) if absolute else (a[..., axis], b[..., axis])
        decides = ~decided & (np.abs(ka - kb) > AXIS_TIE)
        first = np.where(decides, ka > kb, first)
        decided |= decides
    return first


def grid_counts(length_u, length_v, params, along_u=None, along_v=None):
    """Cells along U and V on one quad (0, 0 when a grille's grid does not fit) for resolved GRILLE or CLOTH
    ``params``: inside a border of the grille's margin (at least BORDER_SHARE of a cell) or the cloth's seam
    allowance (BORDER_SHARE of a cell), each side's border at most 0.45 of it; ``along_u``/``along_v`` the sides'
    world directions (``long_u``)."""
    along_u_dir, along_v_dir = along_u, along_v
    cell = params["cell_size"]
    floor = BORDER_SHARE * cell
    border = max(params["margin"], floor) if params["kind"] == "GRILLE" else floor
    share_u = min(border / max(length_u, 1e-30), 0.45)
    share_v = min(border / max(length_v, 1e-30), 0.45)
    inner_u, inner_v = length_u * (1.0 - 2.0 * share_u), length_v * (1.0 - 2.0 * share_v)
    along_u = along_v = cell
    if params["kind"] == "GRILLE":
        least = 0.5 * cell * (1.0 - detail_spec.SIZE_SLACK)
        if inner_u < least or inner_v < least:
            return 0, 0
        if params["grille_pattern"] == "SLOT":
            if long_u(length_u, length_v, along_u_dir, along_v_dir):
                along_u = cell * SLOT_LENGTH
            else:
                along_v = cell * SLOT_LENGTH
    return max(1, int(_rounded(inner_u / along_u))), max(1, int(_rounded(inner_v / along_v)))


def limit(kind):
    return {"FASTENERS": MAX_FASTENERS, "GRILLE": MAX_GRILLE_CELLS, "CLOTH": MAX_CLOTH_CELLS}[kind]


def estimate(polygons, normals, params):
    """Heads (FASTENERS, at most: before seating) or cells (GRILLE, CLOTH, exactly) a call makes on ``polygons`` (each
    a corner array, world space): ``estimate_groups`` over the faces grouped by their number of corners."""
    groups = {}
    for poly, normal in zip(polygons, normals):
        poly = np.asarray(poly, dtype=np.float64)
        corners, ups = groups.setdefault(len(poly), ([], []))
        corners.append(poly)
        ups.append(np.zeros(3) if normal is None else np.asarray(normal, dtype=np.float64))
    return estimate_groups({k: (np.array(c), np.array(n)) for k, (c, n) in groups.items()}, params)


def estimate_groups(groups, params):
    """``estimate`` vectorised: ``groups`` maps a corner count k to (corners (n, k, 3), unit normals (n, 3)), world
    space; the same arithmetic as ``fastener_counts`` and ``grid_counts`` per face, so a mesh of any size is counted
    in one pass per corner count."""
    total = 0
    for k, (points, normals) in groups.items():
        if not len(points):
            continue
        if params["kind"] == "FASTENERS":
            total += int(_heads(points, normals, params).sum())
        elif k == 4:
            total += int(_cells(points, params).sum())
    return total


def _unit_rows(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-30)


def _heads(points, normals, params):
    """Heads per face (n faces of k corners), as ``fastener_counts``."""
    margin = params["margin"]
    nxt, prv = np.roll(points, -1, axis=1), np.roll(points, 1, axis=1)
    side = _unit_rows(nxt - points)
    up = normals[:, None, :]
    inward = _unit_rows(np.cross(up, side))
    inward_prev = _unit_rows(np.cross(up, _unit_rows(points - prv)))
    bend = np.maximum(1.0 + np.sum(inward * inward_prev, axis=-1), 1e-6)
    miter = (inward + inward_prev) * (margin / bend)[..., None]
    length = np.linalg.norm(miter, axis=-1)
    miter *= np.minimum(1.0, MITER_LIMIT * margin / np.maximum(length, 1e-30))[..., None]
    moved = points + miter
    sides = np.roll(moved, -1, axis=1) - moved
    fits = np.all(np.sum(sides * side, axis=-1) > 0.0, axis=1)
    if params["layout"] == "ROWS":
        rows = np.clip(_rounded(np.linalg.norm(sides, axis=-1) / params["spacing"]), 1, MAX_PER_SIDE)
    else:
        rows = np.ones(sides.shape[:2])
    return np.where(fits, rows.sum(axis=1), 0.0)


def _cells(quads, params):
    """Cells per quad (n quads), as ``convex_quad`` and ``grid_counts``: 0 for a quad that takes no grid."""
    take, count_u, count_v, _inner_u, _inner_v = _grids(quads, params)
    return np.where(take, count_u * count_v, 0.0)


def depth_floor(groups, params):
    """The deepest DEPTH_FLOOR a GRILLE ``params`` call gives its openings on ``groups`` (``estimate_groups``'s): a
    hundredth of each taken quad's narrower cell side, as the node computes it; 0.0 when no quad takes a grid. A
    depth under it is raised to it on those cells (the walls never vanish), which the receipt and report say."""
    quads = groups.get(4, ((), ()))[0]
    if params["kind"] != "GRILLE" or not len(quads):
        return 0.0
    take, count_u, count_v, inner_u, inner_v = _grids(np.asarray(quads, dtype=np.float64), params)
    if not take.any():
        return 0.0
    return float(DEPTH_FLOOR * np.minimum(inner_u / count_u, inner_v / count_v)[take].max())


def restore_note():
    """The grids' stated limit in every grille or cloth receipt (English: the agent reads it)."""
    return ("the weld gives back the point and edge attributes the mesh had at Add; one added to the mesh later is "
            "blended along the replaced border, as every one is with the bare Grilles or Cloth group from Node Groups: "
            "add the detail again with Pieces Add to include it")


def depth_note(depth, floor):
    """The receipt's note (English: the agent reads it; the operator's report is translated) when a grille's depth
    is under its openings' floor (``depth_floor``)."""
    return ("by Add's estimate, depth %.4g is under a hundredth of a cell's narrower side on some cells: openings "
            "there are made up to %.4g deep (Blender units)" % (depth, floor))


def _grids(quads, params):
    """Per quad: whether it takes a grid, its cells along U and V, and its inner lengths (``grid_counts``)."""
    sides = np.roll(quads, -1, axis=1) - quads
    lengths = np.linalg.norm(sides, axis=-1)
    turns = np.cross(sides, np.roll(sides, -1, axis=1))
    whole = turns.sum(axis=1)
    size = np.linalg.norm(whole, axis=-1)
    convex = np.all(np.einsum("nkd,nd->nk", turns, whole) > CONVEX * lengths * np.roll(lengths, -1, axis=1)
                    * size[:, None], axis=1)
    length_u = 0.5 * (lengths[:, 0] + lengths[:, 2])
    length_v = 0.5 * (lengths[:, 3] + lengths[:, 1])
    cell = params["cell_size"]
    floor = BORDER_SHARE * cell
    border = max(params["margin"], floor) if params["kind"] == "GRILLE" else floor
    share_u = np.minimum(border / np.maximum(length_u, 1e-30), 0.45)
    share_v = np.minimum(border / np.maximum(length_v, 1e-30), 0.45)
    inner_u, inner_v = length_u * (1.0 - 2.0 * share_u), length_v * (1.0 - 2.0 * share_v)
    along_u = np.full(len(quads), cell)
    along_v = np.full(len(quads), cell)
    take = convex
    if params["kind"] == "GRILLE":
        least = 0.5 * cell * (1.0 - detail_spec.SIZE_SLACK)
        take = take & (inner_u >= least) & (inner_v >= least)
        if params["grille_pattern"] == "SLOT":
            longer = long_u(length_u, length_v, _unit_rows(sides[:, 0]), _unit_rows(quads[:, 3] - quads[:, 0]))
            along_u = np.where(longer, cell * SLOT_LENGTH, cell)
            along_v = np.where(longer, cell, cell * SLOT_LENGTH)
    count_u = np.maximum(_rounded(inner_u / along_u), 1.0)
    count_v = np.maximum(_rounded(inner_v / along_v), 1.0)
    return take, count_u, count_v, inner_u, inner_v


def reach(kind, resolved):
    """How far what a call makes may reach beyond the input's bounds (world metres): any point of a head from its
    seat (half its width across, a bolt's 0.42 up: under 0.66 of its size), a cloth's puff and its stitches (a
    stitch is at most 0.03 of its cell, and a cell at most 1.5 times cell_size), a grille's depth (inward, which
    passes an open surface's bounds; at least DEPTH_FLOOR of a cell, which is under 1.5 cell sizes across)."""
    if kind == "FASTENERS":
        return 0.66 * resolved["size"]
    if kind == "CLOTH":
        return resolved["puff"] + 0.05 * resolved["cell_size"]
    return max(resolved["depth"], DEPTH_FLOOR * 1.5 * resolved["cell_size"])
