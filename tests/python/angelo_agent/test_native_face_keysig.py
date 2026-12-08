# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A shape key's ownership signature (``face_rig_keysig``; doc/angelo/face_expressions.rst, "Ownership"), without
Blender. The v7 break-it review (M1) found a summary of offset lengths blind to small and sideways sculpts, so Make
Again overwrote them silently. Each test fails when its property is taken out.

* Any sculpt is seen: brushes of several sizes and falloffs, across and along the key's motion, on meshes of several
  densities, single vertices, a smoothing pass, a key turned sideways or flipped.
* What is not an edit is not seen: an applied rotation or uniform scale (float32 coordinates, as Blender stores them),
  a Basis edit Blender carries into the key, on meshes up to 300,000 vertices.
* A changed vertex count or relative key is an edit; an unreadable record is an edit (the key is kept).

Development cases: quadratic-falloff brushes across and along a jaw-like motion (the review's model). Held out
(written after ``SAME`` was set from float32 noise, never tuned on): gaussian and constant-disc brushes, single
vertices, smoothing, turning and flipping, other mesh sizes and motions.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import face_rig_keysig as ks  # noqa: E402


def head(count, seed):
    """Points of a 0.1 m head-sized ellipsoid surface, float32 as Blender stores them."""
    rng = np.random.default_rng(seed)
    p = rng.normal(size=(count, 3))
    p /= np.linalg.norm(p, axis=1)[:, None]
    return (p * np.array([0.08, 0.1, 0.115])).astype(np.float32)


def jaw(base):
    """A jawOpen-like key: the lower third drops up to 15 mm."""
    d = np.zeros(base.shape)
    low = base[:, 2] < -0.03
    d[low, 2] = -0.015 * np.clip((-0.03 - base[low, 2]) / 0.05 + 0.3, 0.0, 1.0)
    return d


def smile(base):
    """A mouthSmile-like key: one side's corner region moves out and up by up to 6 mm."""
    d = np.zeros(base.shape)
    r = np.linalg.norm(base - np.array([0.04, -0.09, -0.04]), axis=1)
    w = np.clip(1.0 - r / 0.03, 0.0, 1.0)
    d[:, 0], d[:, 2] = 0.004 * w, 0.0045 * w
    return d


def stored(base, offsets):
    """A key as written (float32) and its signature as the record keeps it."""
    key = (base.astype(np.float64) + offsets).astype(np.float32)
    return key, ks.signature(key.astype(np.float64) - base.astype(np.float64), "Basis", base)


def apply(points, linear, move=(0.0, 0.0, 0.0)):
    """Blender's Apply on float32 points: ``mul_m4_v3`` in float32, each product and sum rounded in its order, so a
    product rounds at the coordinate it reads (v13 delta check, SHOULD-1: one float64 product rounded once hid that)."""
    p, m, t = (np.asarray(x, np.float32) for x in (points, linear, move))
    out = np.empty_like(p)
    for i in range(3):
        out[:, i] = m[i, 0] * p[:, 0] + m[i, 1] * p[:, 1] + m[i, 2] * p[:, 2] + t[i]
    return out


def now(base, key, relative="Basis"):
    return ks.signature(np.asarray(key, np.float64) - np.asarray(base, np.float64), relative, base)


class Seen(unittest.TestCase):
    def brush(self, base, key, moving, rng, radius, depth, direction, falloff):
        centre = base[rng.choice(moving)]
        r = np.linalg.norm(base - centre, axis=1)
        w = {"quad": np.clip(1.0 - r / radius, 0.0, 1.0) ** 2,
             "gauss": np.exp(-(r / (radius / 2.0)) ** 2) * (r < radius),
             "disc": (r < radius).astype(float)}[falloff]
        return (key.astype(np.float64) + w[:, None] * depth * np.asarray(direction, float)).astype(np.float32)

    def check_brushes(self, falloffs, counts, motions, trials=12):
        for count in counts:
            base = head(count, seed=count)
            for motion in motions:
                offsets = motion(base)
                key, record = stored(base, offsets)
                moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
                rng = np.random.default_rng(count + 1)
                for falloff in falloffs:
                    for radius in (0.005, 0.01, 0.02):
                        for direction in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):   # Across and along the motion.
                            for _ in range(trials):
                                edited = self.brush(base, key, moving, rng, radius, 0.001, direction, falloff)
                                self.assertFalse(ks.same(record, now(base, edited)),
                                                 (count, motion.__name__, falloff, radius, direction))

    def test_brushes_across_and_along_are_seen(self):   # Development: the review's model.
        self.check_brushes(("quad",), (20000, 50000), (jaw,))

    def test_held_out_brushes_are_seen(self):
        self.check_brushes(("gauss", "disc"), (12000, 80000), (jaw, smile), trials=6)

    def test_single_vertices_smoothing_turning_and_flipping_are_seen(self):
        base = head(30000, seed=3)
        offsets = smile(base)
        key, record = stored(base, offsets)
        rng = np.random.default_rng(4)
        moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
        for size in (1, 5, 20):   # A few vertices pushed 0.5 mm, inside or outside what the key moves.
            for pool in (moving, np.arange(len(base))):
                edited = key.astype(np.float64)
                edited[rng.choice(pool, size, replace=False)] += rng.normal(size=(size, 3)) * 0.0005
                self.assertFalse(ks.same(record, now(base, edited)), (size, len(pool)))
        smoothed = key.astype(np.float64)   # A smoothing pass over the moving region: each toward the region mean.
        smoothed[moving] += 0.2 * (smoothed[moving].mean(axis=0) - smoothed[moving])
        self.assertFalse(ks.same(record, now(base, smoothed)))
        turned = base + offsets[:, [1, 0, 2]] * np.array([-1.0, 1.0, 1.0])   # Every offset turned 90 degrees at length.
        self.assertFalse(ks.same(record, now(base, turned)))
        flipped = base + offsets * np.array([1.0, 1.0, -1.0])   # Opening upward instead of down.
        self.assertFalse(ks.same(record, now(base, flipped)))


class NotSeen(unittest.TestCase):
    def test_applied_rotation_scale_and_moves_are_the_same_key(self):
        for count, seed in ((20000, 5), (300000, 6)):
            base = head(count, seed)
            key, record = stored(base, jaw(base))
            rng = np.random.default_rng(seed)
            q = np.linalg.qr(rng.normal(size=(3, 3)))[0]
            q *= np.sign(np.linalg.det(q))
            for linear, move in ((q, (0, 0, 0)), (np.eye(3) * 0.01, (0, 0, 0)), (np.eye(3) * 100.0, (0, 0, 0)),
                                 (q * 2.5, (3.0, -1.0, 7.0))):
                applied = [apply(x, linear, move) for x in (base, key)]
                self.assertTrue(ks.same(record, now(*applied)), count)

    def test_a_basis_edit_carried_into_the_key_is_the_same_key(self):
        for count, seed in ((20000, 7), (300000, 8)):
            base = head(count, seed)
            key, record = stored(base, jaw(base))
            rng = np.random.default_rng(seed)
            picked = rng.choice(count, 40, replace=False)
            delta = (rng.normal(size=(40, 3)) * 0.002).astype(np.float32)
            base2, key2 = base.copy(), key.copy()
            base2[picked] += delta   # Blender adds the Basis change to every key relative to it.
            key2[picked] += delta
            self.assertTrue(ks.same(record, now(base2, key2)), count)

    def test_float32_noise_is_far_under_the_tolerance(self):
        base = head(300000, seed=9)
        key, record = stored(base, jaw(base))
        q = np.linalg.qr(np.random.default_rng(10).normal(size=(3, 3)))[0]
        q *= np.sign(np.linalg.det(q))
        old, ks.SAME = ks.SAME, ks.SAME / 10.0   # Still the same key at a tenth of the tolerance: a wide margin.
        try:
            applied = [apply(x, q) for x in (base, key)]
            self.assertTrue(ks.same(record, now(*applied)))
        finally:
            ks.SAME = old


def small(base, depth, share):
    """A key moving ``depth`` (2-4 mm, like Angelo's rolls, presses and squints) on ``share`` of the vertices."""
    d = np.zeros(base.shape)
    count = max(1, int(share * len(base)))
    d[:count, 1] = depth * np.linspace(0.3, 1.0, count)
    return d


def rotations(seed, count):
    rng = np.random.default_rng(seed)
    for _ in range(count):
        q = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        yield q * np.sign(np.linalg.det(q))


class OffOrigin(unittest.TestCase):
    """v9 break-it review, SHOULD-1: float32 noise follows the moving vertices' distance from the mesh origin, so a
    head 1.65 m up (a full body's mesh) or a centimetre FBX at 165 must not turn small keys into "edited" after an
    applied rotation or scale. Development: the jaw-like key 1.65 m up. Held out: 2-4 mm and 0.5 mm keys on 1-30% of
    the vertices, the centimetre mesh, the smile-like key."""

    def check_same(self, base, offsets, linear):
        key, record = stored(base, offsets)
        applied = [apply(x, linear) for x in (base, key)]
        return ks.same(record, now(*applied))

    def test_a_head_far_from_its_origin_keeps_its_keys(self):
        up = head(50000, seed=21) + np.array([0.0, 0.0, 1.65], np.float32)
        for offsets in (jaw(up - np.array([0.0, 0.0, 1.65])),) + tuple(small(up, d, f) for d in (0.002, 0.004, 0.0005)
                                                                       for f in (0.01, 0.3)):
            for q in rotations(22, 6):
                self.assertTrue(self.check_same(up, offsets, q), float(np.abs(offsets).max()))

    def test_a_centimetre_mesh_applied_to_metres_keeps_its_keys(self):
        cm = (head(50000, seed=23).astype(np.float64) * 100.0 + np.array([0.0, 0.0, 165.0])).astype(np.float32)
        for offsets in (small(cm, 0.2, 0.3), small(cm, 0.2, 0.05), small(cm, 0.5, 0.05), smile((cm - np.array([0.0, 0.0, 165.0])) / 100.0) * 100.0):
            for q in rotations(24, 4):
                self.assertTrue(self.check_same(cm, offsets, q * 0.01))

    def test_a_sculpt_far_from_the_origin_is_still_seen(self):
        up = head(50000, seed=25) + np.array([0.0, 0.0, 1.65], np.float32)
        offsets = jaw(up - np.array([0.0, 0.0, 1.65]))
        key, record = stored(up, offsets)
        rng = np.random.default_rng(26)
        moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
        for size in (1, 5):   # Half a millimetre on a few vertices, 1.65 m up.
            edited = key.astype(np.float64)
            edited[rng.choice(moving, size, replace=False)] += rng.normal(size=(size, 3)) * 0.0005
            self.assertFalse(ks.same(record, now(up, edited)), size)


def pushed(key, picked, length, rng):
    """``key`` with each of ``picked`` vertices pushed ``length`` (a length, in a random direction)."""
    edited = key.astype(np.float64)
    direction = rng.normal(size=(len(picked), 3))
    edited[picked] += direction / np.linalg.norm(direction, axis=1)[:, None] * length
    return edited


class FarAndLarge(unittest.TestCase):
    """v11 break-it review, SHOULD-1: with nothing applied the float32 allowance is 0, so a sculpt on the largest mesh
    (300,000 vertices) far from its origin is seen; after an applied rotation a few vertices pushed half a millimetre
    still are on a 50,000-vertex head 1.65 m up."""

    def test_untouched_large_far_meshes_see_small_sculpts(self):
        rng = np.random.default_rng(31)
        for lift in (1.65, 10.0):
            base = head(300000, seed=32) + np.array([0.0, 0.0, lift], np.float32)
            for offsets in (jaw(base - np.array([0.0, 0.0, lift])), small(base, 0.003, 0.3)):
                key, record = stored(base, offsets)
                moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
                for count, length in ((1, 0.0005), (50, 0.0003)):
                    picked = rng.choice(moving, count, replace=False)
                    self.assertFalse(ks.same(record, now(base, pushed(key, picked, length, rng))), (lift, count))
                self.assertTrue(ks.same(record, now(base, key)), lift)   # Untouched: the same key.

    def test_after_a_rotation_a_few_half_millimetre_pushes_are_seen(self):
        rng = np.random.default_rng(33)
        base = head(50000, seed=34) + np.array([0.0, 0.0, 1.65], np.float32)
        offsets = jaw(base - np.array([0.0, 0.0, 1.65]))
        key, record = stored(base, offsets)
        moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
        for q in rotations(35, 4):
            edited = pushed(key, rng.choice(moving, 5, replace=False), 0.0005, rng)
            applied = [apply(x, q) for x in (base, edited)]
            self.assertFalse(ks.same(record, now(*applied)))


class Applied(unittest.TestCase):
    """v12 delta check, SHOULD-1: a head modelled at the origin, placed on a body, then Apply Location or Apply All
    Transforms keeps its small keys (v12 marked 5/6 to 6/6 of them "edited": the allowance stayed at the old,
    near-origin noise), and a few half-millimetre pushes are still seen after it. Held out, never tuned on: 2-4 mm and
    0.5 mm keys on 1-30% of the vertices, moves of 1.65 m and 10 m with all three axes non-zero, 50,000 and 300,000
    vertices, with and without a rotation."""

    MOVES = (np.array([0.99, 1.32, 0.5]), np.array([6.0, -7.0, 3.6]), np.array([-0.4, 0.7, -1.45]))

    def test_applied_location_and_all_transforms_keep_small_keys(self):
        for count, seed in ((50000, 41), (300000, 42)):
            base = head(count, seed)
            rng = np.random.default_rng(seed)
            spin = next(rotations(seed, 1))
            for offsets in tuple(small(base, d, f) for d, f in ((0.002, 0.01), (0.004, 0.3), (0.0005, 0.3))):
                key, record = stored(base, offsets[rng.permutation(count)])
                for move in self.MOVES:
                    for q in (np.eye(3), spin):   # Apply Location; Apply All Transforms.
                        applied = [apply(x, q, move) for x in (base, key)]
                        self.assertTrue(ks.same(record, now(*applied)), (count, move.tolist()))

    def test_after_apply_all_a_few_half_millimetre_pushes_are_seen(self):
        rng = np.random.default_rng(43)
        base = head(50000, seed=44)
        offsets = jaw(base)
        key, record = stored(base, offsets)
        moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
        for q, move in zip(rotations(45, 3), self.MOVES):
            edited = pushed(key, rng.choice(moving, 5, replace=False), 0.0005, rng)
            applied = [apply(x, q, move) for x in (base, edited)]
            self.assertFalse(ks.same(record, now(*applied)), move.tolist())


class Toward(unittest.TestCase):
    """v13 delta check, SHOULD-1: a head separated from a full body (1.65 m up in its own space), turned and parked at
    the origin, then Apply All Transforms keeps its small keys: Blender's float32 products round at the distance the
    vertices had, so the stored noise is the allowance's floor. Held out: 1.65 m, 10 m and (0.4, -0.9, 1.4) m to the
    origin, with a rotation and with a rotation and uniform scale, 50,000 and 300,000 vertices; pushes still seen."""

    LIFTS = (np.array([0.0, 0.0, 1.65]), np.array([0.0, 0.0, 10.0]), np.array([0.4, -0.9, 1.4]))

    def test_turned_and_parked_at_the_origin_keeps_small_keys(self):
        for count, seed in ((50000, 51), (300000, 52)):
            rng = np.random.default_rng(seed)
            for lift in self.LIFTS:
                up = head(count, seed) + lift.astype(np.float32)
                spin = next(rotations(seed, 1))
                for offsets in (small(up, 0.002, 0.01), small(up, 0.003, 0.3), small(up, 0.0005, 0.3)):
                    key, record = stored(up, offsets[rng.permutation(count)])
                    for linear in (spin, spin * 2.5):
                        move = -(linear @ lift)   # The head's centre lands on the origin.
                        applied = [apply(x, linear, move) for x in (up, key)]
                        self.assertTrue(ks.same(record, now(*applied)), (count, lift.tolist()))

    def test_after_parking_pushes_are_seen(self):
        rng = np.random.default_rng(53)
        lift = self.LIFTS[0]
        up = head(50000, seed=54) + lift.astype(np.float32)
        offsets = jaw(up - lift.astype(np.float32))
        key, record = stored(up, offsets)
        moving = np.flatnonzero(np.linalg.norm(offsets, axis=1) > 0)
        for q, (count, length) in zip(rotations(55, 3), ((1, 0.0005), (5, 0.0005), (50, 0.0003))):
            edited = pushed(key, rng.choice(moving, count, replace=False), length, rng)
            applied = [apply(x, q, -(q @ lift)) for x in (up, edited)]
            self.assertFalse(ks.same(record, now(*applied)), (count, length))


class Record(unittest.TestCase):
    def test_count_relative_key_and_unreadable_records_are_edits(self):
        base = head(5000, seed=11)
        key, record = stored(base, jaw(base))
        self.assertTrue(ks.same(record, now(base, key)))
        self.assertFalse(ks.same(record, now(base, key, relative="Smile")))   # Rebased on another key.
        self.assertFalse(ks.same(record, now(base[:-1], key[:-1])))   # A vertex fewer.
        for broken in (None, "a1b2c3", {"n": 5000, "relative": "Basis"}, dict(record, sketch=[1.0])):
            self.assertFalse(ks.same(broken, now(base, key)))
        still = np.zeros((10, 3))
        self.assertTrue(ks.same(ks.signature(still, "Basis"), ks.signature(still, "Basis")))
        self.assertFalse(ks.same(ks.signature(still, "Basis"), ks.signature(still + 0.001, "Basis")))
        self.assertFalse(ks.same(dict(record, shape=None), now(base, key)))   # A shape sketch unreadable: an edit.


if __name__ == "__main__":
    unittest.main()
