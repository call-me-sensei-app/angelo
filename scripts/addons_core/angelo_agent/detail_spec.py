# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural detail: panel greebles on faces and cables or pipes between points. Pure (NumPy, no Blender).

Contract: doc/angelo/detail_kit.rst. Two operations share this module:

* **Panels** split the chosen faces of a mesh into panels (a size-driven quadtree: a face larger than the panel size
  is split, its four children tested again), inset each panel by a gap and raise or recess some of them, with an
  optional chamfer, then put a greeble piece (box, cylinder, vent, dome) on some panels' tops. Faces are chosen as
  all, the Edit Mode selection, those facing a direction, or a named attribute.
* **Cables** hang between consecutive anchors (2 to 16 objects or points) as catenaries with a mid-span sag given as a
  share of the span, several per span with their ends spread on a disc; they can rest on a surface (never below its
  top) or hug it. **Pipes** are rigid: straight, or a bridge (up, across, down) with filleted bends and couplings.

``catenary_k`` and ``catenary_drop`` are the same math ``detail_nodes`` builds (sinh form, no cancellation at small
sag), for host tests and the receipt. ``check_panels``/``check_cables`` turn a call's parameters into checked values
with every default filled; ``auto_*`` derive scale-free defaults from the input's own size, never fixed metres.

Model-facing refusals are English.
"""

import math

from . import lazy_import, read_only
from .refusal_codes import RefusalError

np = lazy_import.module("numpy", globals(), "np")   # The registry's bare-python import (lazy_import).

FACES = ("ALL", "SELECTED", "FACING", "ATTRIBUTE")
STYLES = ("CABLE", "PIPE")
ROUTES = ("DIRECT", "BRIDGE")
RESTS = ("FREE", "DRAPE", "HUG")
FACE_ATTRIBUTE = "angelo_detail_faces"   # SELECTED faces: a boolean face attribute per modifier, this name + "_<n>".
CAPPED_ATTRIBUTE = "angelo_detail_capped"  # True on every output face when the node's own limit stopped a split.
ROLE_ATTRIBUTE = "angelo_detail"         # Each output face's role (ROLES), on the face domain.
ROLES = read_only.frozen({"base": 0, "floor": 1, "wall": 2, "top": 3, "greeble": 4,
                          # The pieces groups (detail_pieces_nodes): heads, grille surface and its openings'
                          # walls and bottoms, cloth and its stitches.
                          "fastener": 5, "grille": 6, "opening": 7, "cloth": 8, "stitch": 9})
PIECE_ATTRIBUTE = "angelo_detail_piece"  # Each greeble's number from 1 (0: not a greeble), on its points.
CABLE_ATTRIBUTE = "angelo_cable"         # Each run's number from 1 (0: not a cable or pipe), on its points.
MAX_ANCHORS = 16
MAX_CABLES = 64
MAX_RESOLUTION = 256
MAX_LEVELS = 6               # Quadtree splits: a k-sided face makes at most k x 4^5 panels, whatever its size.
MAX_PANELS = 100_000         # Panels one modifier may make (the estimate refuses beyond it, and the node stops there):
# the largest size whose p95 fits the turn budget on Mac 1 and the Windows VM, cold calls included (doc, "Limits").
NGON = 5                     # Faces with this many corners or more are triangulated before the split (concave n-gons).
DEGENERATE = 1e-6            # The minimum shape ratio, area / perimeter squared, at any scale: under it (collinear
                             # corners, a rectangular strip of ~250,000:1) a face is degenerate and never raised.
NORMAL_AGREE = 0.9           # Blender's face normal and its corners' own agree at least this much (unit dot), or the
                             # face is degenerate (a rounded-away normal and its +Z fallback; detail_quads.degenerate).
CONVEX_MIN = 1e-4            # A quad is convex when every corner's signed sine (along its normal) is over this:
                             # others (concave, a zero-length edge, a straight corner) are triangulated like n-gons.
STRIP_RATIO = 2.0            # A quad this many times longer than wide is cut into strips along its length first.
MAX_STRIPS = 64              # Strips one quad makes at most.
SIZE_SLACK = 1e-5            # Relative slack on every size test (strip ratio, its rounding, the quadtree split): a
# measure exactly at a threshold for round dimensions (a 2:1 face, a 2.5:1 face, a face the panel size's square at
# Variation 0) lands on one side whatever float noise a transform or Apply left, so the panels stay as they were.
CABLE_SIDES = 8              # The profile's sides a new cables or pipes modifier gets.
FILLET_POINTS = 8            # A pipe's points per filleted bend.
RING_FACES = 18              # A coupling ring: 16 sides and two caps.
MAX_CABLE_FACES = 1_600_000  # Faces one cables or pipes call may make.
MAX_COUPLINGS = 20_000       # Couplings one pipes modifier may make (the node widens their spacing to stay under).
MIN_COUPLING_RADII = 2.0     # Couplings are at least this many pipe radii apart.
AUTO_PANELS_ACROSS = 8.0     # An automatic panel size gives about this many panels across the chosen region.
AUTO_GAP = 0.04              # Of the panel size.
AUTO_DEPTH = 0.12            # Of the panel size.
AUTO_RADIUS = 0.006          # Of the mean span.
AUTO_SPREAD = 4.0            # Cable radii per sqrt(count): a bundle that does not overlap.
MIN_K = 1e-4                 # The catenary's shape parameter below which it is a parabola to float precision.

PANEL_DEFAULTS = read_only.frozen({
    "faces": "ALL", "direction": [0.0, 0.0, 1.0], "angle": 30.0, "attribute": "",
    "panel_size": 0.0, "variation": 0.5, "gap": 0.0, "depth": 0.0, "raise_chance": 0.6, "recess_chance": 0.15,
    "bevel": 0.25, "greeble_chance": 0.35, "greeble_size": [0.25, 0.6], "seed": 0,
})   # Read only: an agent script cannot change what a check fills in (test_native_dialog_consent).
CABLE_DEFAULTS = read_only.frozen({
    "count": 1, "spread": 0.0, "sag": 0.08, "sag_variation": 0.3, "radius": 0.0, "radius_variation": 0.2,
    "style": "CABLE", "route": "DIRECT", "rise": 0.0, "bend_radius": 0.0, "coupling_spacing": 0.0,
    "rest": "FREE", "resolution": 48, "seed": 0,
})


class DetailError(RefusalError):
    partial_changes_possible = False


def _error(message, code="VALIDATION", reason="invalid"):
    """A refusal in English (the agent reads it); ``reason`` names it for the card's own translated sentence."""
    return DetailError(message, code=code, details={"reason": reason})


def _number(params, key, low, high, integer=False):
    value = params[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and int(value) != value):
        raise _error("%s is a %s" % (key, "whole number" if integer else "number"))
    if not (low <= value <= high) or not math.isfinite(value):
        raise _error("%s is from %s to %s, not %s" % (key, low, high, value))
    return int(value) if integer else float(value)


def _choice(params, key, options):
    if params[key] not in options:
        raise _error("%s is one of %s, not %r" % (key, ", ".join(options), params[key]))
    return params[key]


def vector(value, key, size=3):
    if not (isinstance(value, (list, tuple)) and len(value) == size
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        raise _error("%s is %d numbers" % (key, size))
    return [float(v) for v in value]


def _merged(params, defaults):
    if not isinstance(params, dict):
        raise _error("parameters are an object")
    unknown = sorted(set(params) - set(defaults))
    if unknown:
        raise _error("unknown parameter(s): %s" % ", ".join(unknown))
    merged = read_only.thawed(defaults)
    merged.update(params)
    return merged


# -- panels ----------------------------------------------------------------------------------------------------
def check_panels(params):
    """Checked panel parameters with every default filled; 0 for panel_size, gap and depth means automatic."""
    p = _merged(params, PANEL_DEFAULTS)
    out = {"faces": _choice(p, "faces", FACES), "angle": _number(p, "angle", 0.0, 180.0),
           "attribute": p["attribute"], "seed": _number(p, "seed", 0, 2 ** 31 - 1, integer=True)}
    direction = np.asarray(vector(p["direction"], "direction"))
    if np.linalg.norm(direction) < 1e-9:
        raise _error("direction is not a zero vector")
    out["direction"] = (direction / np.linalg.norm(direction)).tolist()
    if not isinstance(out["attribute"], str) or len(out["attribute"]) > 63:
        raise _error("attribute is a name of up to 63 characters")
    if out["faces"] == "ATTRIBUTE" and not out["attribute"]:
        raise _error("faces ATTRIBUTE needs the attribute's name")
    for key, high in (("panel_size", 1e4), ("gap", 1e3), ("depth", 1e3)):
        out[key] = _number(p, key, 0.0, high)
    for key in ("variation", "raise_chance", "recess_chance", "bevel", "greeble_chance"):
        out[key] = _number(p, key, 0.0, 1.0)
    if out["raise_chance"] + out["recess_chance"] > 1.0 + 1e-9:
        raise _error("raise_chance and recess_chance add up to at most 1")
    size = vector(p["greeble_size"], "greeble_size", 2)
    if not (0.05 <= size[0] <= size[1] <= 0.95):
        raise _error("greeble_size is [smallest, largest] shares of a panel's width, 0.05 to 0.95")
    out["greeble_size"] = size
    return out


def auto_panel_size(area):
    """A panel size from the chosen faces' total area: about AUTO_PANELS_ACROSS panels across a square of it."""
    return math.sqrt(max(area, 0.0)) / AUTO_PANELS_ACROSS if area > 0.0 else 0.0


def resolve_panels(params, area):
    """``params`` (checked) with its automatic sizes set from ``area``, the chosen faces' world-space area."""
    out = dict(params)
    if out["panel_size"] <= 0.0:
        out["panel_size"] = auto_panel_size(area)
    if out["panel_size"] <= 0.0:
        raise _error("the chosen faces have no area", reason="no_area")
    if out["gap"] <= 0.0:
        out["gap"] = AUTO_GAP * out["panel_size"]
    if out["depth"] <= 0.0:
        out["depth"] = AUTO_DEPTH * out["panel_size"]
    if out["gap"] * 2.0 >= out["panel_size"]:
        raise _error("gap %.4g leaves no panel at panel_size %.4g; keep gap under half the panel size"
                     % (out["gap"], out["panel_size"]), reason="gap_too_wide")
    return out


def estimate_panels(face_areas, panel_size, corners=None, variation=0.0):
    """How many panels the quadtree makes at most, as the node splits: a face over the threshold (the panel size's
    square, as low as 4^-variation of it) splits into one quad per corner, each quad into four after that, MAX_LEVELS
    splits in all. ``corners`` per face (default 4); pass triangulated n-gons (NGON corners and more) as triangles."""
    areas = np.asarray(face_areas, dtype=np.float64)
    if not len(areas) or panel_size <= 0.0:
        return 0
    sides = np.full(len(areas), 4.0) if corners is None else np.asarray(corners, dtype=np.float64)
    threshold = panel_size ** 2 * 4.0 ** -float(variation)
    threshold *= 1.0 + SIZE_SLACK
    split = areas > threshold
    after = np.clip(np.ceil(np.log(np.maximum(areas / sides / threshold, 1.0)) / np.log(4.0)), 0, MAX_LEVELS - 1)
    return int(np.sum(np.where(split, sides * 4.0 ** after, 1.0)))


def strips(lengths, widths, corners):
    """How many strips the node cuts each face into first: round(long / short) for a quad at least STRIP_RATIO times
    longer than wide (at most MAX_STRIPS), else 1."""
    lengths, widths = np.asarray(lengths, dtype=np.float64), np.asarray(widths, dtype=np.float64)
    ratio = np.maximum(lengths, widths) / np.maximum(np.minimum(lengths, widths), 1e-9)
    count = np.minimum(np.floor(ratio * (1.0 + SIZE_SLACK) + 0.5), MAX_STRIPS)
    long_quad = (np.asarray(corners) == 4) & (ratio >= STRIP_RATIO * (1.0 - SIZE_SLACK))
    return np.where(long_quad, count, 1.0).astype(np.int64)


def quad_shape(corners, points):
    """Each face as the node sorts it before its quadtree (detail_quads.bent, detail_nodes._strips), from its first
    four corners' positions ``points`` (4, F, 3): ``bent`` (a quad that is not strictly convex, triangulated like an
    n-gon), its strip count, and ``along`` (its 0-1 / 3-2 edges the long pair), all read on world corners as the node
    reads them in its frame. Each quad's normal is its own corners' (by its diagonals, Newell's), so it always agrees
    with their winding, a mirrored object's included. Per face only: strips are laid out by ``strip_quads`` for the
    chosen faces, once their count is bounded."""
    p = np.asarray(points, dtype=np.float64).reshape(4, -1, 3)
    corners = np.asarray(corners)
    normals = np.cross(p[2] - p[0], p[3] - p[1])
    normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-300)[:, None]
    dots = np.empty((4, len(corners)))
    for k in range(4):
        out, back = p[(k + 1) % 4] - p[k], p[(k - 1) % 4] - p[k]
        # The corner's signed sine (detail_quads.bent): float noise at a straight corner stays near 0 (bent).
        span = np.maximum(np.linalg.norm(out, axis=1) * np.linalg.norm(back, axis=1), 1e-30)
        dots[k] = np.einsum("ij,ij->i", np.cross(out, back), normals) / span
    bent = (dots.min(axis=0) <= CONVEX_MIN) & (corners == 4)
    length = 0.5 * (np.linalg.norm(p[1] - p[0], axis=1) + np.linalg.norm(p[2] - p[3], axis=1))
    width = 0.5 * (np.linalg.norm(p[2] - p[1], axis=1) + np.linalg.norm(p[3] - p[0], axis=1))
    return {"bent": bent, "strips": np.where(bent, 1, strips(length, width, corners)), "along": length >= width}


def strip_quads(points, count, along):
    """Every strip's owner (an index into these faces) and its four corners (S, 4, 3), for faces of ``count`` strips
    each: strip i of n has its corners at i/n and (i+1)/n along the long edge pair, as the node cuts it. Bound
    ``count.sum()`` before calling: memory grows with it."""
    p = np.asarray(points, dtype=np.float64).reshape(4, -1, 3)
    count = np.asarray(count, dtype=np.int64)
    owner = np.repeat(np.arange(len(count)), count)
    a = (np.arange(len(owner)) - np.repeat(np.cumsum(count) - count, count)) / count[owner]
    b = a + 1.0 / count[owner]
    along = np.asarray(along)[owner][:, None]
    c0, c1, c2, c3 = (p[k][owner] for k in range(4))
    end0, start1 = np.where(along, c1, c3), np.where(along, c3, c1)   # Rails c0->end0 and start1->c2.
    q0, q3 = c0 + (end0 - c0) * a[:, None], c0 + (end0 - c0) * b[:, None]
    q1, q2 = start1 + (c2 - start1) * a[:, None], start1 + (c2 - start1) * b[:, None]
    return owner, np.stack([q0, q1, q2, q3], axis=1)


def polygon_area(polygons):
    """Blender's area of each (n, k, 3) triangle or quad (a quad's by its diagonals, warped or not)."""
    p = np.asarray(polygons, dtype=np.float64)
    if p.shape[1] == 3:
        return 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    return 0.5 * np.linalg.norm(np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]), axis=1)


def quadtree_panels(groups, panel_size, variation=0.0, limit=MAX_PANELS):
    """Panels the node's quadtree makes at most from each face of ``groups`` (a list of (n, k, 3) arrays of
    triangles or quads), splitting them as Subdivide Mesh does (a k-cornered face into k quads at its centre and edge
    midpoints) wherever a piece's own area passes the lowest threshold any face can draw (the panel size's square x
    4^-variation): unequal children are counted from their geometry. Returns each group's per-face counts, or None as
    soon as the running total passes ``limit`` (the work stays bounded by it)."""
    threshold = panel_size ** 2 * 4.0 ** -float(variation) * (1.0 + SIZE_SLACK)
    counts = [np.zeros(len(g)) for g in groups]
    level = [(np.asarray(g, dtype=np.float64), n, np.arange(len(g))) for n, g in enumerate(groups) if len(g)]
    made = 0
    for _ in range(MAX_LEVELS):
        following = []
        splits = [polygon_area(pieces) > threshold for pieces, _n, _root in level]
        made += sum(int((~split).sum()) for split in splits)
        if made + sum(int(split.sum()) * pieces.shape[1] for split, (pieces, _n, _root) in zip(splits, level)) > limit:
            return None   # Before this level's children are laid out: memory stays bounded by the limit.
        for split, (pieces, n, root) in zip(splits, level):
            np.add.at(counts[n], root[~split], 1.0)
            pieces, root, k = pieces[split], root[split], pieces.shape[1]
            if not len(pieces):
                continue
            centre = pieces.mean(axis=1)
            middle = 0.5 * (pieces + np.roll(pieces, -1, axis=1))   # Edge i's midpoint, corner i to i + 1.
            children = np.stack([pieces, middle, np.repeat(centre[:, None], k, axis=1), np.roll(middle, 1, axis=1)],
                                axis=2).reshape(-1, 4, 3)   # Child i: corner i, its next midpoint, centre, previous.
            following.append((children, n, np.repeat(root, k)))
        level = following
    for pieces, n, root in level:
        np.add.at(counts[n], root, 1.0)
    return counts


def pipe_length(a, b, route, rise):
    """A pipe's run length at most: the straight span, or up to ``rise`` above the higher end, across and down."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    span = float(np.linalg.norm(b - a))
    return span if route == "DIRECT" else span + 2.0 * (rise + abs(float(b[2] - a[2])))


def cable_work(resolved, positions):
    """Faces and couplings a cables or pipes call makes at most, from its resolved parameters and anchor positions."""
    runs = len(positions) - 1
    runs *= resolved["count"]
    if resolved["style"] == "CABLE":
        return runs * (resolved["resolution"] + 1) * CABLE_SIDES, 0
    points = resolved["resolution"] if resolved["rest"] == "HUG" else 4 + 2 * FILLET_POINTS
    couplings = 0
    if resolved["coupling_spacing"] > 0.0:
        for a, b in zip(positions[:-1], positions[1:]):
            length = pipe_length(a, b, resolved["route"], resolved["rise"])
            couplings += resolved["count"] * (int(length / resolved["coupling_spacing"]) + 1)
    return runs * (points + 1) * CABLE_SIDES + couplings * RING_FACES, couplings


def facing(normals, direction, angle):
    """Faces whose unit normals are within ``angle`` degrees of ``direction`` (the FACING choice)."""
    normals = np.asarray(normals, dtype=np.float64).reshape(-1, 3)
    return normals @ np.asarray(direction, dtype=np.float64) >= math.cos(math.radians(angle)) - 1e-6


# -- cables ----------------------------------------------------------------------------------------------------
def check_cables(params, anchors):
    """Checked cable parameters; ``anchors`` is the count of anchors (objects or points), 2 to MAX_ANCHORS."""
    if not isinstance(anchors, int) or not 2 <= anchors <= MAX_ANCHORS:
        raise _error("a cable runs between 2 and %d anchors (objects or points), in order" % MAX_ANCHORS,
                     reason="anchor_count")
    p = _merged(params, CABLE_DEFAULTS)
    out = {"style": _choice(p, "style", STYLES), "route": _choice(p, "route", ROUTES),
           "rest": _choice(p, "rest", RESTS),
           "count": _number(p, "count", 1, MAX_CABLES, integer=True),
           "resolution": _number(p, "resolution", 4, MAX_RESOLUTION, integer=True),
           "seed": _number(p, "seed", 0, 2 ** 31 - 1, integer=True)}
    for key, high in (("spread", 1e4), ("radius", 1e3), ("rise", 1e4), ("bend_radius", 1e3),
                      ("coupling_spacing", 1e4)):
        out[key] = _number(p, key, 0.0, high)
    out["sag"] = _number(p, "sag", 0.0, 2.0)
    for key in ("sag_variation", "radius_variation"):
        out[key] = _number(p, key, 0.0, 1.0)
    if out["style"] == "PIPE" and out["rest"] == "DRAPE":
        raise _error("a pipe is rigid: rest is FREE or HUG for pipes, DRAPE is for cables")
    if out["style"] == "CABLE" and out["route"] != "DIRECT":
        raise _error("route BRIDGE is for pipes; a cable hangs directly between its anchors")
    return out


def resolve_cables(params, anchor_points):
    """``params`` (checked) with automatic radius and spread from the anchors' own spacing."""
    points = np.asarray(anchor_points, dtype=np.float64).reshape(-1, 3)
    spans = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if not len(spans) or float(spans.min()) <= 1e-9:
        raise _error("two consecutive anchors are at the same place; a cable needs a span", reason="same_place")
    out = dict(params)
    if out["radius"] <= 0.0:
        out["radius"] = AUTO_RADIUS * float(spans.mean())
    if out["spread"] <= 0.0 and out["count"] > 1:
        out["spread"] = AUTO_SPREAD * out["radius"] * math.sqrt(out["count"])
    if out["bend_radius"] <= 0.0:
        out["bend_radius"] = 3.0 * out["radius"]
    if out["style"] == "PIPE" and out["route"] == "BRIDGE" and out["rise"] <= 0.0:
        out["rise"] = 0.25 * float(spans.mean())
    if out["style"] == "PIPE" and 0.0 < out["coupling_spacing"] < MIN_COUPLING_RADII * out["radius"]:
        raise _error("coupling_spacing %.4g is under %g pipe radii (%.4g); widen it or use 0 for none"
                     % (out["coupling_spacing"], MIN_COUPLING_RADII, MIN_COUPLING_RADII * out["radius"]),
                     reason="couplings_too_close")
    out["spans"] = spans.tolist()
    return out


def catenary_k(ratio):
    """The catenary's shape parameter k = span / (2a) for a mid-span sag of ``ratio`` x span (level ends): the root of
    sinh(k/2)^2 / k = ratio, by four Newton steps from asinh(4 ratio) (within 0.03 % for ratios 1e-4 to 30)."""
    ratio = np.asarray(ratio, dtype=np.float64)
    k = np.maximum(np.arcsinh(4.0 * ratio), MIN_K)
    for _ in range(4):
        half = np.sinh(0.5 * k)
        f = half * half / k - ratio
        df = (0.5 * k * np.sinh(k) - half * half) / (k * k)
        k = np.maximum(k - f / df, MIN_K)
    return k


def catenary_drop(t, ratio):
    """The drop below the chord at parameter t (0 to 1), as a share of the sag: sinh(t k) sinh((1 - t) k) /
    sinh(k/2)^2, which is 4 t (1 - t) as the sag goes to 0 and exactly 1 at mid-span."""
    t = np.asarray(t, dtype=np.float64)
    k = catenary_k(ratio)
    return np.sinh(t * k) * np.sinh((1.0 - t) * k) / np.sinh(0.5 * k) ** 2


def cable_points(a, b, sag_ratio, samples, gravity=(0.0, 0.0, -1.0)):
    """A cable from ``a`` to ``b`` sampled at ``samples`` points: the chord plus the catenary drop along gravity."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    t = np.linspace(0.0, 1.0, samples)
    span = float(np.linalg.norm(b - a))
    drop = catenary_drop(t, sag_ratio) * sag_ratio * span
    return a + np.outer(t, b - a) + np.outer(drop, np.asarray(gravity, dtype=np.float64))


def polyline_length(points):
    points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    return float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())


def mid_span_drop(points, gravity=(0.0, 0.0, -1.0)):
    """How far a sampled cable's lowest point lies below its chord, along gravity (what ``sag`` x span asks for
    when the ends are level)."""
    points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    g = np.asarray(gravity, dtype=np.float64)
    a, b = points[0], points[-1]
    t = np.linspace(0.0, 1.0, len(points))
    chord = a + np.outer(t, b - a)
    return float(((points - chord) @ g).max())
