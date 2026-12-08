# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The block of marble the raven is carved from: its chips, the carving schedule and the chips in flight.

No ``bpy``: host-testable and measured by ``benchmark_blender_chat_waiting``. ``marble_wait`` decides *when*
chips fall (the steady schedule, a chisel tap, the reveal); this module decides *which* and *how*, and builds
the triangles ``marble_draw`` hands to the GPU, in mark units (``marble_mark``: 1254 square, y up).

* **Chips** are a jittered grid of triangles over the concept's block (``BLOCK``, its rounded corners
  chamfered), ordered outside-in with a little randomness, so the carving works inward. Each chip is a pale
  stone gradient (``STONE``), one shade per facet, with a slightly darker edge (``EDGE``) and, on the hero, the
  pieces of a few grey veins (``VEINS``) that cross it, so a vein falls with its chip.
* **Schedule**: ``steady_count(elapsed)`` approaches ``ASYMPTOTE`` of the chips (72%) as ``1 - exp(-t / TAU)``,
  so chips fall steadily, slow down as the block thins, and a long wait never runs out of stone. A tap knocks
  off ``TAP_SHARE`` of the chips at once, never past ``CAP`` (80%); the steady schedule then waits for it.
* **Motion** is analytic in time (no integration), so a frame depends only on its clock: a chip falls outward
  under gravity, turning and fading for ``FALL_SECONDS``; with reduced motion it fades in place instead
  (``FADE_SECONDS``), with no dust and no shake.

Randomness is a fixed-seed Park-Miller generator advanced only by events, so the same events give the same
frames (the GUI suite and the benchmark rely on it).
"""

import math
from collections import namedtuple
from functools import lru_cache
from itertools import repeat

import numpy as np

from .marble_mark import SIZE, polyline

BLOCK = (92.0, SIZE - 1160.0, 1070.0, 1120.0)  # left, bottom, width, height (the concept's 92, 40, 1070, 1120).
CORNER = 120.0
CENTRE = (627.0, SIZE - 600.0)  # Carving works towards this point.
ASYMPTOTE, TAU, CAP, TAP_SHARE = 0.72, 22.0, 0.8, 0.05
FALL_SECONDS, FADE_SECONDS, GRAVITY = 0.9, 0.6, 900.0
DUST_SECONDS, DUST_GRAVITY, MAX_DUST = 0.8, 200.0, 60
SHAKE_UNITS, SHAKE_DECAY = 18.0, 6.0  # Mark units at full strength; strength lost per second.
STONE = ((0.0, (0.965, 0.969, 0.961)), (0.7, (0.890, 0.906, 0.898)), (1.0, (0.788, 0.816, 0.808)))
STONE_CENTRE, STONE_RADIUS = (564.3, SIZE - 501.6), 940.5  # The concept's radial gradient (45%, 40%, r 75%).
EDGE = (0.27, 0.35, 0.35)
EDGE_MIX = 0.12  # A hint of an edge, as the concept's 16% stroke: the stone reads as stone, not as a mesh.
VEIN = (0.663, 0.714, 0.706, 0.5)
DUST = (0.910, 0.925, 0.918)
# (path data in the concept's y-down units, width in mark units).
VEINS = (("M60 300 C320 260 420 520 700 470 S1100 620 1240 560", 20.0),
         ("M120 900 C380 760 560 980 820 840 S1080 760 1200 900", 15.0),
         ("M300 60 C340 300 260 520 420 700 S520 1060 470 1220", 13.0),
         ("M880 120 C820 360 980 520 900 780", 12.0))

Mesh = namedtuple("Mesh", "positions colours indices")  # positions are (x, y, 0); colours RGBA; index triples.
Chip = namedtuple("Chip", "centre mesh")
Flight = namedtuple("Flight", "chip start vx vy spin")
Speck = namedtuple("Speck", "x y vx vy start radius")
EMPTY = Mesh((), (), ())
SEED = 7  # The concept page's seed.


class Random:
    """Park-Miller minimal standard generator, as the concept page's; deterministic per seed."""

    def __init__(self, seed):
        self.state = seed

    def __call__(self):
        self.state = (self.state * 16807) % 2147483647
        return self.state / 2147483647


def _vein_arrays():
    """Flattened vein segments as ``(starts (M,2), ends (M,2), widths (M,))`` float64 arrays."""
    cubics, vein_w = [], []
    for data, width in VEINS:
        toks = data.split()
        idx, cur, last_c = 0, None, None
        while idx < len(toks):
            tok = toks[idx]
            cmd = tok[0]
            if cmd not in "MCS":
                return _vein_arrays_polyline()
            val = float(tok[1:])
            idx += 1
            if cmd == "M":
                cur, last_c = (val, float(toks[idx])), None
                idx += 1
            elif cmd == "C":
                p1 = (val, float(toks[idx]))
                p2 = (float(toks[idx + 1]), float(toks[idx + 2]))
                p3 = (float(toks[idx + 3]), float(toks[idx + 4]))
                idx += 5
                cubics.append((cur, p1, p2, p3))
                vein_w.append(width)
                cur, last_c = p3, p2
            else:
                p1 = (2.0 * cur[0] - last_c[0], 2.0 * cur[1] - last_c[1]) if last_c else cur
                p2 = (val, float(toks[idx]))
                p3 = (float(toks[idx + 1]), float(toks[idx + 2]))
                idx += 3
                cubics.append((cur, p1, p2, p3))
                vein_w.append(width)
                cur, last_c = p3, p2
    if not cubics:
        empty = np.empty((0, 2), dtype=np.float64)
        return empty, empty, np.empty(0, dtype=np.float64)
    cp = np.array(cubics, dtype=np.float64)
    seg_lens = np.hypot(np.diff(cp[:, :, 0], axis=1), np.diff(cp[:, :, 1], axis=1)).sum(axis=1)
    steps = np.clip(np.ceil(seg_lens / 10.0).astype(np.int64), 2, 32)
    offsets = np.cumsum(steps) - steps
    total_pts = int(steps.sum())
    c_idx = np.repeat(np.arange(len(steps)), steps)
    rep_steps = np.repeat(steps, steps)
    t = (np.arange(total_pts, dtype=np.float64) - np.repeat(offsets, steps) + 1.0) / rep_steps
    u = 1.0 - t
    u2, t2 = u * u, t * t
    ends = ((u2 * u)[:, None] * cp[c_idx, 0] + (3.0 * u2 * t)[:, None] * cp[c_idx, 1]
            + (3.0 * u * t2)[:, None] * cp[c_idx, 2] + (t2 * t)[:, None] * cp[c_idx, 3])
    ends[:, 1] = SIZE - ends[:, 1]
    s0 = cp[:, 0].copy()
    s0[:, 1] = SIZE - s0[:, 1]
    starts = np.empty_like(ends)
    starts[1:] = ends[:-1]
    starts[offsets] = s0
    widths = np.repeat(np.array(vein_w, dtype=np.float64), steps)
    return starts, ends, widths


def _vein_arrays_polyline():
    starts, ends, widths = [], [], []
    for data, width in VEINS:
        pts = np.asarray(polyline(data), dtype=np.float64)
        if len(pts) < 2:
            continue
        pts[:, 1] = SIZE - pts[:, 1]
        starts.append(pts[:-1])
        ends.append(pts[1:])
        widths.append(np.full(len(pts) - 1, width, dtype=np.float64))
    if not starts:
        empty = np.empty((0, 2), dtype=np.float64)
        return empty, empty, np.empty(0, dtype=np.float64)
    return np.concatenate(starts), np.concatenate(ends), np.concatenate(widths)


_STONE_C0 = np.array(STONE[0][1], dtype=np.float64)
_STONE_C1 = np.array(STONE[1][1], dtype=np.float64)
_STONE_C2 = np.array(STONE[2][1], dtype=np.float64)
_STONE_S1 = STONE[1][0]
_EDGE_ARR = np.array(EDGE, dtype=np.float64)


def _stone_batch(points, shades):
    """Vectorized radial stone gradient for ``points`` (..., 2) and ``shades`` (N,)."""
    t = np.minimum(1.0, np.hypot(points[..., 0] - STONE_CENTRE[0], points[..., 1] - STONE_CENTRE[1]) / STONE_RADIUS)
    f0 = t / _STONE_S1
    f1 = (t - _STONE_S1) / (1.0 - _STONE_S1)
    rgb = np.where((t <= _STONE_S1)[..., None], _STONE_C0 + (_STONE_C1 - _STONE_C0) * f0[..., None],
                   _STONE_C1 + (_STONE_C2 - _STONE_C1) * f1[..., None])
    return np.minimum(1.0, rgb * shades[:, None, None])


def _inset_batch(tris, distance):
    """Vectorized incentre inset for triangles ``(N, 3, 2)``; returns ``(has_face (N,), faces (N, 3, 2))``."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    la = np.hypot(c[:, 0] - b[:, 0], c[:, 1] - b[:, 1])
    lb = np.hypot(a[:, 0] - c[:, 0], a[:, 1] - c[:, 1])
    lc = np.hypot(b[:, 0] - a[:, 0], b[:, 1] - a[:, 1])
    perimeter = la + lb + lc
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])) * 0.5
    valid = (perimeter > 0.0) & (area > 0.0)
    safe_p = np.where(valid, perimeter, 1.0)
    radius = np.where(valid, 2.0 * area / safe_p, 0.0)
    has_face = valid & (radius > distance)
    centre = (la[:, None] * a + lb[:, None] * b + lc[:, None] * c) / safe_p[:, None]
    k = np.where(has_face, (radius - distance) / np.where(has_face, radius, 1.0), 0.0)
    return has_face, centre[:, None, :] + (tris - centre[:, None, :]) * k[:, None, None]


def _pack_points_colours(xy, rgb):
    """Fast C-level tuple packing for ``xy`` ``(..., 2)`` and ``rgb`` ``(..., 3)``."""
    pts = list(zip(xy[..., 0].ravel().tolist(), xy[..., 1].ravel().tolist(), repeat(0.0)))
    cols = list(zip(rgb[..., 0].ravel().tolist(), rgb[..., 1].ravel().tolist(),
                    rgb[..., 2].ravel().tolist(), repeat(1.0)))
    return pts, cols


def _grid_tris(columns, rows):
    """Build sorted ``(tris (N,3,2), centres (N,2), shades (N,))`` directly in NumPy using the Park-Miller stream."""
    n_grid_rand = max(0, columns - 1) * max(0, rows - 1) * 2
    n_tris = columns * rows * 2
    n_tot = n_grid_rand + n_tris * 2
    state = SEED
    rands = [0.0] * n_tot
    inv_m = 1.0 / 2147483647.0
    for idx in range(n_tot):
        state = (state * 16807) % 2147483647
        rands[idx] = state * inv_m
    r_arr = np.fromiter(rands, dtype=np.float64, count=n_tot)
    left, bottom, width, height = BLOCK
    step_x, step_y = width / columns, height / rows
    chamfer = CORNER * (1.0 - math.sqrt(0.5))
    pts = np.empty((rows + 1, columns + 1, 2), dtype=np.float64)
    pts[:, :, 0] = left + np.arange(columns + 1, dtype=np.float64)[None, :] * step_x
    pts[:, :, 1] = bottom + np.arange(rows + 1, dtype=np.float64)[:, None] * step_y
    if columns > 1 and rows > 1:
        jr = (r_arr[:n_grid_rand].reshape(rows - 1, columns - 1, 2) - 0.5) * 0.55
        pts[1:rows, 1:columns, 0] += jr[:, :, 0] * step_x
        pts[1:rows, 1:columns, 1] += jr[:, :, 1] * step_y
    pts[0, 0] += (chamfer, chamfer)
    pts[0, columns] += (-chamfer, chamfer)
    pts[rows, 0] += (chamfer, -chamfer)
    pts[rows, columns] += (-chamfer, -chamfer)
    a, b, c, d = pts[:-1, :-1], pts[:-1, 1:], pts[1:, 1:], pts[1:, :-1]
    parity = ((np.arange(rows)[:, None] + np.arange(columns)[None, :]) & 1).astype(bool)[:, :, None]
    tris = np.empty((rows, columns, 2, 3, 2), dtype=np.float64)
    tris[:, :, 0, 0] = a
    tris[:, :, 0, 1] = b
    tris[:, :, 0, 2] = np.where(parity, c, d)
    tris[:, :, 1, 0] = np.where(parity, a, b)
    tris[:, :, 1, 1] = c
    tris[:, :, 1, 2] = d
    tris = tris.reshape(n_tris, 3, 2)
    centres = tris.mean(axis=1)
    tr = r_arr[n_grid_rand:].reshape(n_tris, 2)
    orders = np.hypot(centres[:, 0] - CENTRE[0], centres[:, 1] - CENTRE[1]) + tr[:, 0] * 260.0
    shades = 1.0 + (tr[:, 1] - 0.5) * 0.05
    perm = np.argsort(-orders, kind="stable")
    return tris[perm], centres[perm], shades[perm]


def _vein_quads(tris, starts, ends, widths):
    """Vectorized AABB culling + 1-pass (K, 3) Cyrus-Beck vein clipping against all ``tris`` ``(N, 3, 2)``."""
    if not len(starts):
        return {}
    t_min, t_max = tris.min(axis=1), tris.max(axis=1)
    v_min, v_max = np.minimum(starts, ends), np.maximum(starts, ends)
    overlap = ((v_max[None, :, 0] >= t_min[:, None, 0]) & (v_min[None, :, 0] <= t_max[:, None, 0])
               & (v_max[None, :, 1] >= t_min[:, None, 1]) & (v_min[None, :, 1] <= t_max[:, None, 1]))
    hit_tri, hit_vein = np.nonzero(overlap)
    if not len(hit_tri):
        return {}
    ea = tris[hit_tri]
    eb = ea[:, (1, 2, 0), :]
    sx, sy = starts[hit_vein, 0], starts[hit_vein, 1]
    dx, dy = ends[hit_vein, 0] - sx, ends[hit_vein, 1] - sy
    nx = -(eb[:, :, 1] - ea[:, :, 1])
    ny = eb[:, :, 0] - ea[:, :, 0]
    num = nx * (sx[:, None] - ea[:, :, 0]) + ny * (sy[:, None] - ea[:, :, 1])
    den = nx * dx[:, None] + ny * dy[:, None]
    par = np.abs(den) < 1e-12
    t = -num / np.where(par, 1.0, den)
    low = np.where((~par) & (den > 0.0), t, 0.0).max(axis=1)
    high = np.where((~par) & (den < 0.0), t, 1.0).min(axis=1)
    alive = (~np.any(par & (num < 0.0), axis=1)) & (low <= high)
    if not np.any(alive):
        return {}
    hit_tri, hit_vein = hit_tri[alive], hit_vein[alive]
    x1, y1 = sx[alive] + dx[alive] * low[alive], sy[alive] + dy[alive] * low[alive]
    x2, y2 = sx[alive] + dx[alive] * high[alive], sy[alive] + dy[alive] * high[alive]
    length = np.hypot(x2 - x1, y2 - y1)
    keep = length >= 1e-6
    if not np.any(keep):
        return {}
    hit_tri, hit_vein = hit_tri[keep], hit_vein[keep]
    x1, y1, x2, y2, length = x1[keep], y1[keep], x2[keep], y2[keep], length[keep]
    half_w = widths[hit_vein] * 0.5 / length
    vnx = -(y2 - y1) * half_w
    vny = (x2 - x1) * half_w
    z = repeat(0.0)
    by_tri = {}
    for tri_idx, q0, q1, q2, q3 in zip(
        hit_tri.tolist(),
        zip((x1 - vnx).tolist(), (y1 - vny).tolist(), z),
        zip((x2 - vnx).tolist(), (y2 - vny).tolist(), z),
        zip((x2 + vnx).tolist(), (y2 + vny).tolist(), z),
        zip((x1 + vnx).tolist(), (y1 + vny).tolist(), z),
    ):
        by_tri.setdefault(tri_idx, []).append((q0, q1, q2, q3))
    return by_tri


@lru_cache(maxsize=4)
def chips(columns, rows, inset=0.0, veins=False):
    """The block's chips in the order they fall (outside first): ``Chip(centre, mesh)``; built once, cached."""
    if columns <= 0 or rows <= 0:
        return ()
    tris, centres, shades_arr = _grid_tris(columns, rows)
    c_list = list(zip(centres[:, 0].tolist(), centres[:, 1].tolist()))
    has_face_list = None
    stride = 3
    if inset:
        has_face, faces = _inset_batch(tris, inset)
        both_xy = np.concatenate((tris, faces), axis=1)
        both_rgb = _stone_batch(both_xy, shades_arr)
        edge_rgb = both_rgb[:, :3] + (_EDGE_ARR - both_rgb[:, :3]) * EDGE_MIX
        both_rgb[:, :3] = np.where(has_face[:, None, None], edge_rgb, both_rgb[:, :3])
        all_pts, all_cols = _pack_points_colours(both_xy, both_rgb)
        has_face_list = has_face.tolist()
        stride = 6
    else:
        all_pts, all_cols = _pack_points_colours(tris, _stone_batch(tris, shades_arr))
    veins_by_tri = _vein_quads(tris, *_vein_arrays()) if veins else {}
    out = []
    vein_four = (VEIN, VEIN, VEIN, VEIN)
    base_idx = ((0, 1, 2),)
    inset_idx = ((0, 1, 2), (3, 4, 5))
    for idx in range(len(tris)):
        base = idx * stride
        has_inset = bool(has_face_list and has_face_list[idx])
        quads = veins_by_tri.get(idx)
        end = base + (6 if has_inset else 3)
        if not quads:
            out.append(Chip(c_list[idx], Mesh(tuple(all_pts[base:end]), tuple(all_cols[base:end]),
                                              inset_idx if has_inset else base_idx)))
            continue
        positions = all_pts[base:end]
        colours = all_cols[base:end]
        indices = [(0, 1, 2), (3, 4, 5)] if has_inset else [(0, 1, 2)]
        for quad in quads:
            start = len(positions)
            positions.extend(quad)
            colours.extend(vein_four)
            indices.append((start, start + 1, start + 2))
            indices.append((start, start + 2, start + 3))
        out.append(Chip(c_list[idx], Mesh(tuple(positions), tuple(colours), tuple(indices))))
    return tuple(out)


def merge(meshes):
    positions, colours, indices = [], [], []
    pos_ext, col_ext, idx_ext = positions.extend, colours.extend, indices.extend
    for mesh in meshes:
        start = len(positions)
        pos_ext(mesh.positions)
        col_ext(mesh.colours)
        if start:
            idx_ext([(a + start, b + start, c + start) for a, b, c in mesh.indices])
        else:
            idx_ext(mesh.indices)
    return Mesh(positions, colours, indices)


def steady_count(total, elapsed):
    """How many of ``total`` chips the steady schedule has removed after ``elapsed`` seconds of waiting."""
    return int(total * ASYMPTOTE * (1 - math.exp(-max(0.0, elapsed) / TAU)))


def steady_time(total, count):
    """When (seconds of waiting) the steady schedule removes chip number ``count``, or None: never."""
    share = count / (total * ASYMPTOTE)
    return None if share >= 1 else -TAU * math.log(1 - share)


class Block:
    """One block over one mark (the hero or the live row's icon); time is ``time.monotonic`` seconds."""

    def __init__(self, columns, rows, inset=0.0, veins=False, dust=False):
        self.chips = chips(columns, rows, inset, veins)
        self.dust = dust
        self.random = Random(SEED * 31 + 1)
        self.removed = 0
        self.flights, self.specks = [], []
        self.shake = (0.0, -1e9)  # (strength, when)
        self._solid = None

    @property
    def total(self):
        return len(self.chips)

    def drop(self, count, when, strength=0.35):
        """Let the next ``count`` chips fall, starting at ``when``; returns how many fell."""
        count = max(0, min(count, self.total - self.removed))
        for index in range(self.removed, self.removed + count):
            centre = self.chips[index].centre
            angle = math.atan2(centre[1] - CENTRE[1], centre[0] - CENTRE[0])
            speed = 120 + 160 * self.random()
            self.flights.append(Flight(index, when, math.cos(angle) * speed, 120 + 140 * self.random(),
                                       (self.random() - 0.5) * 240))
            if self.dust and len(self.specks) < MAX_DUST:
                for _ in range(3):
                    self.specks.append(Speck(centre[0], centre[1], (self.random() - 0.5) * 220,
                                             60 + self.random() * 120, when, 10 + self.random() * 12))
        self.removed += count
        if count:
            self.shake = max(self.shake, (strength, when), key=lambda item: self.shake_at(when, item))
        return count

    def carve(self, elapsed, started):
        """Drop whatever the steady schedule owes after ``elapsed`` seconds, each at its own scheduled time."""
        while self.removed < steady_count(self.total, elapsed):
            due = steady_time(self.total, self.removed + 1)
            self.drop(1, started + (due if due is not None else elapsed))

    def next_drop(self, started):
        """When (monotonic) the steady schedule drops its next chip, or None when it never will."""
        due = steady_time(self.total, self.removed + 1)
        return None if due is None else started + due

    def tap(self, when):
        """A chisel tap: a bigger burst at once, never past ``CAP``; returns how many chips fell."""
        room = int(self.total * CAP) - self.removed
        return self.drop(min(max(2, round(self.total * TAP_SHARE)), room), when, 1.0)

    def fall_all(self, when):
        """The reveal: every chip still standing falls."""
        return self.drop(self.total - self.removed, when, 1.0)

    def clear(self):
        """Every chip gone, nothing in flight: a block already carved when it is first seen."""
        self.removed, self.flights, self.specks = self.total, [], []

    def shake_at(self, now, shake=None):
        strength, when = shake or self.shake
        return max(0.0, strength - (now - when) * SHAKE_DECAY) if now >= when else 0.0

    def prune(self, now):
        self.flights = [f for f in self.flights if now - f.start < FALL_SECONDS]
        self.specks = [s for s in self.specks if now - s.start < DUST_SECONDS]

    def moving(self, now, reduced):
        """Whether anything in the block changes between frames at ``now``."""
        life = FADE_SECONDS if reduced else FALL_SECONDS
        return (any(now - f.start < life for f in self.flights)
                or (not reduced and (any(now - s.start < DUST_SECONDS for s in self.specks)
                                     or self.shake_at(now) > 0)))

    def solid(self):
        """The chips still standing as one mesh, rebuilt only when a chip falls."""
        if self._solid is None or self._solid[0] != self.removed:
            self._solid = (self.removed, merge(chip.mesh for chip in self.chips[self.removed:]))
        return self._solid[1]

    def offset(self, now, reduced):
        """The standing block's shake at ``now``: a small jitter that dies away, in mark units."""
        amount = 0.0 if reduced else self.shake_at(now) * SHAKE_UNITS
        if not amount:
            return 0.0, 0.0
        frame = int(now * 60)
        return (((frame * 7919) % 101) / 100 - 0.5) * amount, (((frame * 104729) % 97) / 96 - 0.5) * amount

    def flying(self, now, reduced):
        """The chips in flight at ``now``, moved, turned and faded, as one mesh."""
        positions, colours, indices = [], [], []
        pos_ext, col_ext, idx_ext = positions.extend, colours.extend, indices.extend
        life = FADE_SECONDS if reduced else FALL_SECONDS
        inv_life = 1.0 / life
        half_g = GRAVITY * 0.5
        chips_list = self.chips
        radians, sin, cos = math.radians, math.sin, math.cos
        for flight in self.flights:
            age = now - flight.start
            if age < 0.0 or age >= life:
                continue
            chip = chips_list[flight.chip]
            mesh = chip.mesh
            alpha = 1.0 - age * inv_life
            start = len(positions)
            if reduced:
                pos_ext(mesh.positions)
            else:
                dx = flight.vx * age
                dy = flight.vy * age - half_g * age * age
                angle = radians(flight.spin * age)
                ts, tc = sin(angle), cos(angle)
                cx, cy = chip.centre
                tx = cx + dx - cx * tc + cy * ts
                ty = cy + dy - cx * ts - cy * tc
                pos_ext([(x * tc - y * ts + tx, x * ts + y * tc + ty, 0.0) for x, y, _ in mesh.positions])
            col_ext([(r, g, b, a * alpha) for r, g, b, a in mesh.colours])
            if start:
                idx_ext([(a + start, b + start, c + start) for a, b, c in mesh.indices])
            else:
                idx_ext(mesh.indices)
        return Mesh(positions, colours, indices)

    def dust_mesh(self, now, reduced):
        """The specks of dust at ``now``: small diamonds that rise, fall and fade (none with reduced motion)."""
        if reduced:
            return EMPTY
        positions, colours, indices = [], [], []
        for speck in self.specks:
            age = now - speck.start
            alpha = 0.8 - age
            if age < 0 or age >= DUST_SECONDS or alpha <= 0:
                continue
            x = speck.x + speck.vx * age
            y = speck.y + speck.vy * age - DUST_GRAVITY * age * age / 2
            r = speck.radius
            start = len(positions)
            positions += [(x, y - r, 0.0), (x + r, y, 0.0), (x, y + r, 0.0), (x - r, y, 0.0)]
            colours += [DUST + (alpha,)] * 4
            indices += [(start, start + 1, start + 2), (start, start + 2, start + 3)]
        return Mesh(positions, colours, indices)
