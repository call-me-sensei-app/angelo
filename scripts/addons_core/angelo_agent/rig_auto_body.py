# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A character's surface as a point cloud in its own upright frame, for Rig from Markers' landmarks (``rig_auto_landmarks``).
numpy only, no Blender.

* **Points**: the mesh's vertices (at most ``VERTEX_CAP``: evenly through the list, plus the outermost ones along
  each axis) plus points sampled evenly over its faces by area, so a low-poly mesh with long faces is measured as
  densely as a dense one and a dense one costs no more to measure past the cap than at it. The sampling is seeded:
  the same mesh always gives the same points.
* **Facing**: the shins part into two legs, so forward is square to the line between them, and each foot reaches
  further forward of its own shin than its heel reaches back. The frame keeps this angle even between the four
  ground-plane axes. When the legs or feet don't show it (a robe, boots that are round) the character faces -Y,
  Blender's convention, and a note says so.
* **Frame**: the points turned so the character faces -Y with its left side toward +X (Rigify's metarig convention),
  its midline at x = 0 and the floor at z = 0. ``to_world`` maps a point of this frame back.
* **Front silhouette**: an occupancy grid of the front view (x across, z up), closed once so a sampled surface
  reads as a solid shape.

Z is up and the character stands on the floor; a lying or upside-down mesh is not a standing character, and the
landmarks it gives are wrong in ways their notes cannot see (doc/angelo/rigging.rst, "Rig from Markers"). The
gate is on length and legs, never on width or depth alone (a ball gown is deep; wings and a tail reach past the
height), each extent between the 1st and 99th percentiles of the points so a thin prop held out never counts:

* ``sections``: the shin band's separate leg-sized cross-sections (``SECTION_CELL`` grid, ``SECTION_JOIN``, no wider
  than ``LEG_SECTION``): 2 for two legs apart, 4 for four legs, 3 for two and a tail crossing them; a gown's hem or a
  lying body's slice is wider than a leg and never counts. Legs touching at the shins are one section.
* ``lying`` refuses a body more than ``LYING`` times longer than tall that does not stand on two legs, nor on three or
  more: a Y-up import lying along Y or X (a person lying is 3-7 times longer than thick).
* ``upright_doubt``: three or more sections (four legs, a tail crossing the shins), however long or tall; two legs at
  the shins that do not part at the ankles (``ANKLE_BAND``: one is a tail); or a body longer than tall (``FLAT``)
  without two legs that is not lying. Its markers open, every one to check (``rig_auto_review.doubtful``'s
  ``upright``).
* ``two_legs``: the shin band parts into two legs, each a compact cross-section (``LEG_SECTION``), and no more than two
  sections.

A body lying on its side with its arms spread has a standing body's extents; its finder note ("no two legs over
feet") reaches the receipt. Known limit (doc/angelo/rigging.rst, Owed): one lying on its back with a long tail held
straight up where no two legs show at all reads like a gown; only its finder notes and the plausibility rules warn.
"""

import numpy as np

SAMPLES = 60000          # surface points sampled over the faces (besides the vertices)
VERTEX_CAP = 40000       # the most of the mesh's own vertices measured (the samples cover the surface past it)
FOOT_BAND = 0.04         # of the height: the floor band where the feet are
SHIN_BAND = (0.15, 0.25)  # of the height: a band through the shins, above any foot, shoe or ankle boot
ANKLE_BAND = (0.05, 0.09)  # of the height: a band through the ankles, where each leg still stands apart on its way down
FACING_MIN = 0.015       # of the height: the feet must reach at least this far past the shins to show a direction
FACING_RATIO = 1.4       # ... and this many times further forward than in the opposite direction
CELL = 1.0 / 200         # of the height: one cell of the front silhouette
FLAT = 1.0               # of the height: a horizontal extent past the height is a long body (a person's depth is about
#                          0.15-0.2 of it, a long stride 0.45, a ball gown 0.75; a T pose's span is about the height)
LYING = 2.5              # of the height: longer than this without two legs is lying (lying, a person is 3-7 times
#                          longer than thick; wings or a tail on a standing one reach about 2, on two legs)
SECTION_CELL = 0.02      # of the height: the grid the shin band's cross-sections are counted on (a shin is 3-8 cells)
SECTION_JOIN = 2         # cells: occupied cells this close are one section (a shin's surface samples form a ring)
SECTION_MIN = 0.02       # of the band's points: a smaller section is noise, not a leg
LEG_SECTION = 0.25       # of the height: a shin's cross-section is at most about 0.15 across (a stocky or cartoon
#                          leg); two legs side by side, a four-legged pair or a lying body's slice are wider

# Each candidate forward direction and the turn about Z that brings it to -Y: (x, y) -> (c*x - s*y, s*x + c*y).
DIRECTIONS = {"-Y": (np.array([0.0, -1.0]), 0.0), "+Y": (np.array([0.0, 1.0]), np.pi),
              "-X": (np.array([-1.0, 0.0]), np.pi / 2), "+X": (np.array([1.0, 0.0]), -np.pi / 2)}


PART_PASSES = 32    # lowest-label passes before the rest joins by union-find


def some_vertices(vertices, cap=VERTEX_CAP):
    """At most ``cap`` of ``vertices``: evenly through the list, and always the outermost along each axis (the head's
    top, the toes, the fingertips the landmarks measure from)."""
    if len(vertices) <= cap:
        return vertices
    picks = np.concatenate([np.linspace(0, len(vertices) - 1, cap - 6).astype(np.int64),
                            vertices.argmin(axis=0), vertices.argmax(axis=0)])
    return vertices[np.unique(picks)]


def sample_surface(vertices, triangles, count=SAMPLES, seed=0):
    """The vertices (``some_vertices``) plus ``count`` points spread over the triangles by area (seeded)."""
    vertices = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(triangles) or count <= 0:
        return some_vertices(vertices).copy()
    a, b, c = vertices[triangles[:, 0]], vertices[triangles[:, 1]], vertices[triangles[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    total = float(area.sum())
    if total <= 0.0:
        return some_vertices(vertices).copy()
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(triangles), size=count, p=area / total)
    u, v = rng.random(count), rng.random(count)
    flip = u + v > 1.0
    u[flip], v[flip] = 1.0 - u[flip], 1.0 - v[flip]
    points = a[pick] + u[:, None] * (b[pick] - a[pick]) + v[:, None] * (c[pick] - a[pick])
    return np.concatenate([some_vertices(vertices), points])


def _spread(points):
    """The widest horizontal extent of ``points`` (x, y), between their 1st and 99th percentiles."""
    return max(float(np.percentile(points[:, k], 99)) - float(np.percentile(points[:, k], 1)) for k in (0, 1))


def _sections(band, height):
    """The number of separate cross-sections in ``band`` (x, y points): occupied ``SECTION_CELL`` cells within
    ``SECTION_JOIN`` cells of each other are one section; sections under ``SECTION_MIN`` of the points are dropped."""
    if len(band) < 16:
        return 0
    cells = np.floor(band / (SECTION_CELL * height)).astype(np.int64)
    keys, inverse = np.unique(cells, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    index = {tuple(k): i for i, k in enumerate(keys)}
    label = np.full(len(keys), -1)
    reach = range(-SECTION_JOIN, SECTION_JOIN + 1)
    sections = 0
    for start in range(len(keys)):
        if label[start] >= 0:
            continue
        label[start], stack = sections, [start]
        while stack:
            x, y = keys[stack.pop()]
            for dx in reach:
                for dy in reach:
                    j = index.get((x + dx, y + dy))
                    if j is not None and label[j] < 0:
                        label[j] = sections
                        stack.append(j)
        sections += 1
    per_point = label[inverse]
    found = 0
    for s in range(sections):
        part = band[per_point == s]
        # Only a leg-sized section counts: a gown's hem around the legs, or a lying body's slice, is wider.
        if len(part) >= SECTION_MIN * len(band) and _spread(part) <= LEG_SECTION * height:
            found += 1
    return found


def _turn(points, angle):
    c, s = np.cos(angle), np.sin(angle)
    out = points.copy()
    out[:, 0] = c * points[:, 0] - s * points[:, 1]
    out[:, 1] = s * points[:, 0] + c * points[:, 1]
    return out


def _two_legs(band):
    """The shin band split into its two legs (2-means, started across its widest spread): the two centres, or None
    when the band is not two legs (one leg, a robe, legs too close to part)."""
    centred = band - band.mean(axis=0)
    _, vectors = np.linalg.eigh(centred.T @ centred)
    side = centred @ vectors[:, -1] > 0.0
    for _ in range(12):
        if side.all() or not side.any():
            return None
        a, b = band[side].mean(axis=0), band[~side].mean(axis=0)
        side = np.linalg.norm(band - a, axis=1) < np.linalg.norm(band - b, axis=1)
    if min(side.sum(), (~side).sum()) < 0.25 * len(band):
        return None
    a, b = band[side].mean(axis=0), band[~side].mean(axis=0)
    # Two legs have a gap between them; the two halves of one blob (a robe, a single leg) meet in the middle.
    if np.count_nonzero(np.linalg.norm(band - 0.5 * (a + b), axis=1) < 0.2 * np.linalg.norm(a - b)) > 0.03 * len(band):
        return None
    return a, b


def _facing_frame(points):
    """Return the nearest facing label, reach, note and turn into the character's front view.

    The shins, cut above any shoe or boot top, part into two legs; the line between them is across the body, so
    forward is square to it. Each foot reaches further past its own shin forward than back: the side both feet reach
    furthest toward is the front. Keep the measured turn so the two feet stay separate in the silhouette."""
    z0, z1 = float(points[:, 2].min()), float(points[:, 2].max())
    height = z1 - z0
    low = points[points[:, 2] < z0 + FOOT_BAND * height][:, :2]
    band = points[(points[:, 2] > z0 + SHIN_BAND[0] * height) & (points[:, 2] < z0 + SHIN_BAND[1] * height)][:, :2]
    legs = _two_legs(band) if len(low) >= 8 and len(band) >= 16 else None
    if legs is None:
        return "-Y", 0.0, "no two legs over feet on the floor: facing -Y assumed", 0.0
    across = legs[0] - legs[1]
    across /= np.linalg.norm(across)
    forward = np.array([-across[1], across[0]])
    reach = {1.0: 0.0, -1.0: 0.0}
    for centre in legs:
        foot = low[np.linalg.norm(low - centre, axis=1) < 0.15 * height] - centre
        if len(foot) < 4:
            continue
        for sign in reach:
            reach[sign] += float(np.percentile(foot @ (sign * forward), 99))
    sign = max(reach, key=reach.get)
    if reach[sign] < 2 * FACING_MIN * height or reach[sign] < FACING_RATIO * max(reach[-sign], 1e-9):
        return "-Y", reach[sign], "the feet don't show which way the character faces: facing -Y assumed", 0.0
    front = sign * forward
    best = max(DIRECTIONS, key=lambda name: float(DIRECTIONS[name][0] @ front))
    angle = float(np.arctan2(-front[0], -front[1]))
    # Ignore sampling noise below one silhouette cell at half a body's height from the midline.
    if abs(np.sin(angle - DIRECTIONS[best][1])) < 2.0 * CELL:
        angle = DIRECTIONS[best][1]
    return best, reach[sign] / 2, None, angle


def facing(points):
    """The four-way label, reach and note used in the rig receipt."""
    return _facing_frame(points)[:3]


def bend_pivot(points, start, end, fallback, min_points):
    """Stabilize the bend plane of a nearly straight limb in the body's front view.

    A tiny sideways error can turn the hinge almost ninety degrees. Ease the
    automatic estimate toward the chord in XZ, retaining depth and joint station.
    A pronounced bend keeps its measured plane. Placed markers are applied later.
    """
    pivot = _fit_pivot(points, start, end, fallback, min_points)
    chord = end - start
    length = np.linalg.norm(chord)
    across = np.array([chord[2], 0., -chord[0]])
    span = np.linalg.norm(across)
    if length < 1e-9 or span < 0.5 * length:
        return pivot
    across /= span
    sideways = np.dot(pivot - start, across)
    # Judge the lateral bend alone. A forward bend is no evidence of a side bend.
    retain = np.clip((abs(sideways) / length - 0.06) / 0.04, 0., 1.)
    return pivot - (1. - retain) * sideways * across


def _fit_pivot(points, start, end, fallback, min_points):
    """Fit two straight centre lines meeting at a hinge, only when they explain a clear bend.

    Use cross-section centres, independent of the density on either side of the limb. Work in
    fractions of the shoulder-wrist or hip-ankle chord. Avoid the trunk, hand and foot at the ends.
    """
    chord = end - start
    length = np.linalg.norm(chord)
    if length <= 1e-9:
        return fallback
    axis = chord / length
    rel = (points - start) / length
    along = rel @ axis
    offset = rel - along[:, None] * axis
    near = np.einsum("ij,ij->i", offset, offset) < 0.25 ** 2
    along, offset = along[near], offset[near]
    slices = np.linspace(0.18, 0.82, 21)
    centres = []
    for t in slices:
        ring = offset[np.abs(along - t) < 0.018]
        if len(ring) < min_points:
            return fallback
        bounds = np.percentile(ring, [5, 95], axis=0)
        centres.append(bounds.mean(axis=0))
    centres = np.asarray(centres)
    # A cut near the armpit may also contain the chest. Keep the longest continuous run, breaking
    # where the centre jumps farther sideways than the distance between two slices.
    jumps = np.linalg.norm(np.diff(centres, axis=0), axis=1) > np.diff(slices)
    run = max(np.split(np.arange(len(slices)), np.flatnonzero(jumps) + 1), key=len)
    slices, centres = slices[run], centres[run]
    if len(slices) < 12:
        return fallback
    line = np.column_stack((np.ones(len(slices)), slices))
    base = np.linalg.lstsq(line, centres, rcond=None)[0]
    error = np.sum((centres - line @ base) ** 2)
    best = None
    # Continuous broken line. The coefficient of the ramp is the change in slope at its start.
    for t in np.linspace(0.34, 0.66, 33):
        design = np.column_stack((line, np.maximum(slices - t, 0.0)))
        fit = np.linalg.lstsq(design, centres, rcond=None)[0]
        residual = np.sum((centres - design @ fit) ** 2)
        if best is None or residual < best[0]:
            best = residual, t, fit
    residual, t, fit = best
    if (residual > 0.3 * error or np.linalg.norm(fit[2]) < 0.15 or
            min(np.sum(slices < t), np.sum(slices > t)) < 4):
        return fallback   # A straight limb, noisy clothing, or a curve without a distinct joint.
    pivot = start + t * chord + length * (fit[0] + t * fit[1])
    return pivot if np.linalg.norm(pivot - fallback) < 0.20 * length else fallback


def parts(vertices, triangles):
    """The loose parts of a mesh: arrays of vertex indices joined by triangles (connected components). A few passes of
    lowest-label spreading settle most meshes; whatever is still split then joins by union-find over the edges that
    still cross labels, so the time grows with the mesh, never with its length."""
    n = len(vertices)
    if not n or not len(triangles):
        return []
    triangles = np.asarray(triangles, dtype=np.int64)
    labels = np.arange(n)
    for _ in range(PART_PASSES):
        low = labels[triangles].min(axis=1)
        new = labels.copy()
        for column in range(triangles.shape[1]):
            np.minimum.at(new, triangles[:, column], low)
        new = new[new]   # Pointer jumping: a label takes its label's label.
        if np.array_equal(new, labels):
            break
        labels = new
    else:
        labels = _join(labels, triangles)
    used = np.zeros(n, dtype=bool)
    used[triangles.ravel()] = True
    indices = np.flatnonzero(used)
    indices = indices[np.argsort(labels[indices], kind="stable")]
    return np.split(indices, np.flatnonzero(np.diff(labels[indices])) + 1)


def _join(labels, triangles):
    """Labels made final by union-find over the label pairs the triangles still join."""
    pairs = np.concatenate([labels[triangles[:, [a, b]]] for a, b in ((0, 1), (1, 2), (0, 2))])
    pairs = np.unique(np.sort(pairs[pairs[:, 0] != pairs[:, 1]], axis=1), axis=0)
    parent = {}

    def root(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x
    for a, b in pairs.tolist():
        ra, rb = root(a), root(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    values, inverse = np.unique(labels, return_inverse=True)
    return np.array([root(v) for v in values.tolist()], dtype=labels.dtype)[inverse.reshape(-1)]


def bone_pieces(vertices, triangles, bones):
    """Which vertices to keep of a voxel stand-in: every loose part a bone ((head, tail) pairs, the mesh's space)
    passes through (a point of the bone inside the part's bounds), and the largest part. A speck no bone passes
    through is dropped: heat weighting fails for every bone at once when one part has no bone to weight it from."""
    vertices = np.asarray(vertices, dtype=np.float64)
    keep = np.zeros(len(vertices), dtype=bool)
    pieces = parts(vertices, triangles)
    if not pieces:
        return keep
    samples = np.concatenate([np.asarray(h, float) + np.outer(np.linspace(0.1, 0.9, 9), np.asarray(t, float)
                                                                - np.asarray(h, float)) for h, t in bones]) \
        if len(bones) else np.zeros((0, 3))
    for piece in pieces:
        lo, hi = vertices[piece].min(axis=0), vertices[piece].max(axis=0)
        if np.any(np.all((samples >= lo) & (samples <= hi), axis=1)):
            keep[piece] = True
    keep[max(pieces, key=len)] = True
    return keep


class Body:
    """The surface points in the character's frame (faces -Y, left toward +X, midline x = 0, floor z = 0)."""

    def __init__(self, vertices, triangles, count=SAMPLES, seed=0, face=None):
        world = sample_surface(vertices, triangles, count, seed)
        if len(world) < 16:
            raise ValueError("too few points to measure a character")
        self.notes = []
        name, _, note, self.angle = _facing_frame(world) if face is None else (face, 0.0, None, DIRECTIONS[face][1])
        if note:
            self.notes.append(note)
        self.facing = name
        turned = _turn(world, self.angle)
        self.floor = float(turned[:, 2].min())
        self.height = float(turned[:, 2].max()) - self.floor
        if self.height <= 0.0:
            raise ValueError("the mesh has no height")
        # The midline: the middle of the trunk's width, measured in the waist/chest band where only the trunk sits
        # (keeping a tight core window so hanging A-pose arms never bias the percentiles).
        z = turned[:, 2] - self.floor
        trunk = turned[(z > 0.54 * self.height) & (z < 0.68 * self.height)]
        middle = trunk if len(trunk) >= 16 else turned
        med_x = float(np.median(middle[:, 0]))
        core = middle[np.abs(middle[:, 0] - med_x) < 0.14 * self.height]
        if len(core) < 16:
            core = middle
        self.middle = float(np.mean([
            0.5 * (float(np.percentile(core[:, 0], p)) + float(np.percentile(core[:, 0], 100 - p)))
            for p in (2, 5, 10)
        ]))
        self.points = turned - np.array([self.middle, 0.0, self.floor])
        self._doubt = False   # upright_doubt, measured once
        self._sections = None

    def lying(self):
        """None for a standing body, else its longer horizontal extent over its height: a body more than ``LYING``
        times longer than tall that stands on no legs (two, or more than two: four legs stand)."""
        doubt = self.upright_doubt()
        return doubt if doubt is not None and doubt > LYING and self.sections() < 3 else None

    def upright_doubt(self):
        """None when the body is no longer than tall or stands on two legs, else its longer horizontal extent over
        its height."""
        if self._doubt is not False:
            return self._doubt
        across, depth = ((float(np.percentile(self.points[:, k], 99)) - float(np.percentile(self.points[:, k], 1)))
                         / self.height for k in (0, 1))
        longest = max(across, depth)
        if self.sections() >= 3:   # More than two legs (or a tail crossing the shins): no biped's joints to vouch for.
            self._doubt = longest
        elif self.two_legs():   # Two legs at the shins that do not part at the ankles: one is not a leg (a tail).
            self._doubt = None if self._ankles_part() else longest
        else:
            self._doubt = None if longest <= FLAT else longest
        return self._doubt

    def _ankles_part(self):
        z = self.points[:, 2] / self.height
        band = self.points[(z > ANKLE_BAND[0]) & (z < ANKLE_BAND[1])][:, :2]
        return len(band) >= 16 and _two_legs(band) is not None

    def sections(self):
        """How many separate cross-sections the shin band cuts: 2 for two legs apart, 1 for legs together or a robe,
        4 for four legs, 3 for two legs and a tail crossing them."""
        if self._sections is None:
            z = self.points[:, 2] / self.height
            band = self.points[(z > SHIN_BAND[0]) & (z < SHIN_BAND[1])][:, :2]
            self._sections = _sections(band, self.height)
        return self._sections

    def two_legs(self):
        """True when the shin band parts into two legs over feet on the floor, each a compact cross-section."""
        z = self.points[:, 2] / self.height
        low = self.points[z < FOOT_BAND][:, :2]
        band = self.points[(z > SHIN_BAND[0]) & (z < SHIN_BAND[1])][:, :2]
        legs = _two_legs(band) if len(low) >= 8 and len(band) >= 16 and self.sections() < 3 else None
        if legs is None:
            return False
        first = np.linalg.norm(band - legs[0], axis=1) < np.linalg.norm(band - legs[1], axis=1)
        return all(_spread(half) <= LEG_SECTION * self.height for half in (band[first], band[~first]))

    def to_world(self, point):
        p = np.asarray(point, dtype=np.float64) + np.array([self.middle, 0.0, self.floor])
        return _turn(p.reshape(1, 3), -self.angle)[0]

    def from_world(self, point):
        turned = _turn(np.asarray(point, dtype=np.float64).reshape(1, 3), self.angle)[0]
        return turned - np.array([self.middle, 0.0, self.floor])

    def direction_to_world(self, vector):
        return _turn(np.asarray(vector, dtype=np.float64).reshape(1, 3), -self.angle)[0]

    def slab(self, lo, hi, side=0):
        """Points with lo <= z < hi (heights in metres of this frame); ``side`` +1 / -1 keeps one side of the
        midline."""
        z = self.points[:, 2]
        keep = (z >= lo) & (z < hi)
        if side:
            keep &= self.points[:, 0] * side > 0.0
        return self.points[keep]


class Silhouette:
    """The front view as an occupancy grid: ``grid[row, column]``, rows up from the floor, columns across from -x."""

    def __init__(self, body, cell=CELL):
        self.size = cell * body.height
        pts = body.points
        self.x0 = float(pts[:, 0].min()) - 2 * self.size
        columns = int(np.ceil((float(pts[:, 0].max()) - self.x0) / self.size)) + 3
        rows = int(np.ceil(body.height / self.size)) + 2
        grid = np.zeros((rows, columns), dtype=bool)
        c = np.clip(((pts[:, 0] - self.x0) / self.size).astype(np.int64), 0, columns - 1)
        r = np.clip((pts[:, 2] / self.size).astype(np.int64), 0, rows - 1)
        grid[r, c] = True
        self.grid = _close(grid)

    def column(self, x):
        return int(np.clip((x - self.x0) / self.size, 0, self.grid.shape[1] - 1))

    def row(self, z):
        return int(np.clip(z / self.size, 0, self.grid.shape[0] - 1))

    def x(self, column):
        return self.x0 + (column + 0.5) * self.size

    def z(self, row):
        return (row + 0.5) * self.size

    def runs(self, row):
        """The occupied intervals of one row as (first, last) columns."""
        return _runs(self.grid[row])

    def column_runs(self, column):
        return _runs(self.grid[:, column])


def _runs(line):
    padded = np.concatenate([[False], line, [False]])
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2])]


def _shift_or(grid):
    out = grid.copy()
    out[1:] |= grid[:-1]
    out[:-1] |= grid[1:]
    out[:, 1:] |= grid[:, :-1]
    out[:, :-1] |= grid[:, 1:]
    return out


def _close(grid):
    """One dilation then one erosion (4-neighbourhood): closes the one-cell gaps between sampled points."""
    dilated = _shift_or(grid)
    return ~_shift_or(~dilated)
