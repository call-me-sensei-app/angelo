# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' arithmetic: where a helper puts things, with no Blender (doc/angelo/helpers.rst).

Everything here takes and returns plain numbers, tuples and lists, so the host tests check it without Blender;
``helpers_system`` reads the scene, calls these and writes the result. World space, metres, Z up throughout.
"""

import json
import math
import re

AXES = ("X", "Y", "Z")
ANCHORS = ("MIN", "CENTER", "MAX", "ORIGIN")
ORIGINS = ("BOTTOM", "CENTER", "SELECTION", "CURSOR", "WORLD")
SUPPORTS = ("SURFACE", "FLOOR")
LINE_UP_TARGETS = ("ACTIVE", "CURSOR", "WORLD")
MIRROR_CENTRES = ("ACTIVE", "CURSOR", "WORLD")
MIRROR_METHODS = ("LIVE", "COPY")
# Tidy Mesh's distance is in world metres. The straight-point angle is measured on the mesh.
MERGE_DISTANCE = 0.0001
STRAIGHT_DEGREES = 0.1
TIDY_STEPS = ("merge", "degenerate", "duplicate_faces", "loose", "straight", "normals")
TIDY_DEFAULTS = tuple(step for step in TIDY_STEPS if step != "loose")
VERSION_DIGITS = 3


class HelperError(Exception):
    """A key and named fields for Quick Helpers' translated refusal templates."""

    def __init__(self, message, code="VALIDATION", **fields):
        super().__init__(message)
        self.code = code
        self.fields = fields


def object_names(encoded):
    """Ordered unique names. Omitted or an empty array requests the selection."""
    try:
        names = json.loads(encoded) if encoded != "" else []
    except (ValueError, TypeError):
        raise HelperError("object_names_json") from None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise HelperError("object_names_json")
    return list(dict.fromkeys(names))


def movement_roots(objects, parent_of, fixed=None):
    """Exclude the fixed object's ancestor chain before grouping the remaining movers."""
    blocked = set()
    while fixed is not None:
        blocked.add(fixed)
        fixed = parent_of(fixed)
    chosen = dict.fromkeys(obj for obj in objects if obj not in blocked)
    roots = []
    for obj in chosen:
        parent = parent_of(obj)
        while parent is not None and parent not in chosen:
            parent = parent_of(parent)
        if parent is None:
            roots.append(obj)
    return roots


def bounds(points):
    """``(minimum, maximum)`` corners of ``points`` ([x, y, z] each); HelperError when there are none."""
    points = list(points)
    if not points:
        raise HelperError("no_points")
    low = tuple(min(point[axis] for point in points) for axis in range(3))
    high = tuple(max(point[axis] for point in points) for axis in range(3))
    return low, high


def anchor(box, origin, axis, which):
    """The coordinate on ``axis`` (0-2) of ``which`` (ANCHORS) for a world bounding box and an origin."""
    if which == "ORIGIN":
        return origin[axis]
    low, high = box
    return {"MIN": low[axis], "CENTER": (low[axis] + high[axis]) / 2, "MAX": high[axis]}[which]


def origin_point(choice, box, selection=None, cursor=None):
    """The world point a new origin goes to (ORIGINS); ``selection`` is the selected points' centre (Edit Mode)."""
    low, high = box
    centre = tuple((low[axis] + high[axis]) / 2 for axis in range(3))
    if choice == "BOTTOM":
        return (centre[0], centre[1], low[2])
    if choice == "CENTER":
        return centre
    if choice == "SELECTION":
        if selection is None:
            raise HelperError("origin_no_selection")
        return tuple(selection)
    if choice == "CURSOR":
        return tuple(cursor)
    if choice == "WORLD":
        return (0.0, 0.0, 0.0)
    raise HelperError("origin_where")


def line_up_moves(items, target, axes, anchor_from="CENTER", anchor_to=None):
    """Per item, the world move that lines its ``anchor_from`` up with the target's ``anchor_to`` on each axis.

    ``items``: ``[(box, origin)]``; ``target``: ``(box, origin)``, or a point (cursor, world origin) as a box of zero
    size. Axes not named do not move. "Put it on top" is anchor_from MIN, anchor_to MAX on Z.
    """
    anchor_to = anchor_to or anchor_from
    if anchor_from not in ANCHORS or anchor_to not in ANCHORS:
        raise HelperError("invalid_anchor")
    indices = _axes(axes)
    moves = []
    for box, origin in items:
        move = [0.0, 0.0, 0.0]
        for axis in indices:
            move[axis] = anchor(target[0], target[1], axis, anchor_to) - anchor(box, origin, axis, anchor_from)
        moves.append(tuple(move))
    return moves


def distribute_moves(items, axis, anchor_from="CENTER"):
    """Moves and the spacing actually used. Overfilled GAPS uses evenly spaced centers with the same fixed ends."""
    index = _axes([axis])[0]
    if anchor_from not in ("GAPS", *ANCHORS):
        raise HelperError("invalid_anchor")
    moves = [(0.0, 0.0, 0.0)] * len(items)
    if len(items) < 3:
        return moves, anchor_from
    by = "CENTER" if anchor_from == "GAPS" else anchor_from
    coordinates = [anchor(box, origin, index, by) for box, origin in items]
    order = sorted(range(len(items)), key=coordinates.__getitem__)
    first, last = order[0], order[-1]
    if anchor_from == "GAPS":
        sizes = [items[i][0][1][index] - items[i][0][0][index] for i in order]
        start, end = items[first][0][1][index], items[last][0][0][index]
        free = end - start - math.fsum(sizes[1:-1])
        if free >= 0.0:
            gap = free / (len(order) - 1)
            cursor = start
            for position, i in enumerate(order[1:-1], start=1):
                low = cursor + gap
                moves[i] = _along(index, low - items[i][0][0][index])
                cursor = low + sizes[position]
            return moves, "GAPS"
    start, end = coordinates[first], coordinates[last]
    step = (end - start) / (len(order) - 1)
    for position, i in enumerate(order[1:-1], start=1):
        moves[i] = _along(index, start + step * position - coordinates[i])
    return moves, by


def reflection(axis, centre, basis=None):
    """Reflect in the center's local coordinates, as Blender's Mirror modifier does.

    ``basis`` holds the three world-space columns of the center's transform. Under shear the fixed plane still
    spans the other two columns, and points move parallel to the reflected column.
    """
    index = _axes([axis])[0]
    if basis is None:
        basis = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    direction, b, c = (basis[(index + offset) % 3] for offset in range(3))
    normal = tuple(b[(i + 1) % 3] * c[(i + 2) % 3] - b[(i + 2) % 3] * c[(i + 1) % 3] for i in range(3))
    determinant = math.fsum(n * v for n, v in zip(normal, direction))
    if not determinant or not math.isfinite(determinant):
        raise HelperError("mirror_singular")
    reciprocal = tuple(n / determinant for n in normal)
    rows = []
    for row in range(3):
        values = [(1.0 if row == col else 0.0) - 2.0 * direction[row] * reciprocal[col] for col in range(3)]
        offset = 2.0 * direction[row] * math.fsum(n * value for n, value in zip(reciprocal, centre))
        rows.append(values + [offset])
    rows.append([0.0, 0.0, 0.0, 1.0])
    return rows


def straight(a, b, c, degrees=STRAIGHT_DEGREES):
    """True when ``b`` lies on the straight line from ``a`` to ``c`` (the turn at ``b`` is under ``degrees``)."""
    u = tuple(y - x for x, y in zip(a, b))
    v = tuple(z - y for y, z in zip(b, c))
    lu, lv = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in v))
    if lu < 1e-12 or lv < 1e-12:
        return True
    cosine = max(-1.0, min(1.0, sum(x * y for x, y in zip(u, v)) / (lu * lv)))
    return math.degrees(math.acos(cosine)) < degrees


def duplicate_faces(faces):
    """Indices of faces that repeat an earlier face's corners (in any order or winding): the later copies."""
    seen, repeats = set(), []
    for index, corners in enumerate(faces):
        key = tuple(sorted(corners))
        if key in seen:
            repeats.append(index)
        else:
            seen.add(key)
    return repeats


def version_name(stem, existing):
    """The next numbered copy's file name for ``stem`` (the .blend's name without its extension), after the highest
    number among ``existing`` names: "<stem> v001.blend", "<stem> v002.blend"... Other files are ignored."""
    pattern = re.compile(r"^%s v(\d+)\.blend$" % re.escape(stem), re.IGNORECASE)
    numbers = [int(match.group(1)) for match in (pattern.match(name) for name in existing) if match]
    return "%s v%0*d.blend" % (stem, VERSION_DIGITS, max(numbers, default=0) + 1)


def versions_folder(stem):
    """The folder beside the .blend that keeps its numbered copies."""
    return "%s versions" % stem


def _axes(axes):
    names = [axis.upper() for axis in axes]
    if not names or any(name not in AXES for name in names):
        raise HelperError("invalid_axis")
    return sorted({AXES.index(name) for name in names})


def _along(index, distance):
    move = [0.0, 0.0, 0.0]
    move[index] = distance
    return tuple(move)
