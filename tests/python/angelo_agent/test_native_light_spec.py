# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Place and Light Rig's models (``light_spec``), without Blender. Contract: doc/angelo/light_tools.rst.

Placing by a highlight obeys the law of reflection for any viewer and surface (random cases, seeded); direct
placement sits on the normal; a shadow placement puts the light, the caster and the point on one line with the caster
between; the aim basis is orthonormal with -Z on the target; power and irradiance are inverses and keep the light on
the target across a move; rig roles sit where the camera sees them, mirrored by side.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import light_spec as spec  # noqa: E402


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(v):
    length = math.sqrt(dot(v, v))
    return tuple(x / length for x in v)


def random_unit(rng):
    return unit((rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)))


class PlaceTests(unittest.TestCase):
    def test_highlight_obeys_the_law_of_reflection(self):
        rng = random.Random(7)
        for _ in range(200):
            normal = random_unit(rng)
            point = tuple(rng.uniform(-5, 5) for _ in range(3))
            viewer = tuple(p + n * rng.uniform(1, 20) + rng.uniform(-3, 3) for p, n in zip(point, normal))
            location, target = spec.place("HIGHLIGHT", point, normal, rng.uniform(0.5, 10), viewer=viewer)
            self.assertEqual(target, point)
            seen = normal if dot(sub(viewer, point), normal) > 0 else tuple(-x for x in normal)
            to_viewer, to_light = unit(sub(viewer, point)), unit(sub(location, point))
            # Equal angles to the normal, and coplanar with it (the mirror direction).
            self.assertAlmostEqual(dot(to_viewer, seen), dot(to_light, seen), places=9)
            mirrored = tuple(2 * dot(to_viewer, seen) * n - v for n, v in zip(seen, to_viewer))
            for a, b in zip(mirrored, to_light):
                self.assertAlmostEqual(a, b, places=9)

    def test_direct_is_on_the_normal_at_the_distance(self):
        location, target = spec.place("DIRECT", (1, 2, 3), (0, 0, 2), 4.0)
        self.assertEqual((location, target), ((1, 2, 7), (1, 2, 3)))

    def test_direct_on_a_face_seen_from_behind_lands_on_the_viewers_side(self):
        """A room's wall modelled outward, a one-sided ground: Direct puts the light where the viewer is, never behind
        the surface (break-it review of ab463e585ef, SHOULD-2)."""
        location, _ = spec.place("DIRECT", (0, 0, 0), (0, 0, 1), 2.0, viewer=(0, 0, -5))
        self.assertEqual(location, (0, 0, -2))
        location, _ = spec.place("DIRECT", (0, 0, 0), (0, 0, 1), 2.0, viewer=(0, 0, 5))   # Seen from the front.
        self.assertEqual(location, (0, 0, 2))

    def test_shadow_lines_up_light_caster_and_point(self):
        rng = random.Random(11)
        for _ in range(100):
            point = tuple(rng.uniform(-5, 5) for _ in range(3))
            caster = tuple(rng.uniform(-5, 5) for _ in range(3))
            distance = rng.uniform(1, 30)
            location, target = spec.place("SHADOW", point, (0, 0, 1), distance, caster=caster)
            self.assertEqual(target, caster)
            self.assertAlmostEqual(math.dist(location, caster), distance, places=9)
            a, b = unit(sub(location, caster)), unit(sub(caster, point))
            self.assertAlmostEqual(dot(a, b), 1.0, places=9)   # point -> caster -> light, one straight line.

    def test_refusals(self):
        for call in (lambda: spec.place("BOUNCE", (0, 0, 0), (0, 0, 1), 1),
                     lambda: spec.place("DIRECT", (0, 0, 0), (0, 0, 1), 0),
                     lambda: spec.place("DIRECT", (0, 0, 0), (0, 0, 0), 1),
                     lambda: spec.place("HIGHLIGHT", (0, 0, 0), (0, 0, 1), 1),
                     lambda: spec.place("SHADOW", (0, 0, 0), (0, 0, 1), 1),
                     lambda: spec.place("SHADOW", (1, 1, 1), (0, 0, 1), 1, caster=(1, 1, 1))):
            with self.assertRaises(spec.LightError):
                call()


class AimTests(unittest.TestCase):
    def test_basis_is_orthonormal_with_minus_z_on_the_target(self):
        rng = random.Random(3)
        for _ in range(100):
            location = tuple(rng.uniform(-9, 9) for _ in range(3))
            target = tuple(rng.uniform(-9, 9) for _ in range(3))
            x, y, z = spec.aim_basis(location, target)
            for a, b in ((x, y), (y, z), (z, x)):
                self.assertAlmostEqual(dot(a, b), 0.0, places=9)
            for v in (x, y, z):
                self.assertAlmostEqual(dot(v, v), 1.0, places=9)
            self.assertAlmostEqual(dot(tuple(-c for c in z), unit(sub(target, location))), 1.0, places=9)
            cross = (x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0])
            for a, b in zip(cross, z):   # Right-handed: a rotation, never a mirror.
                self.assertAlmostEqual(a, b, places=9)

    def test_straight_down(self):
        x, y, z = spec.aim_basis((0, 0, 5), (0, 0, 0))
        self.assertAlmostEqual(z[2], 1.0)


class PowerTests(unittest.TestCase):
    def test_energy_and_irradiance_are_inverses(self):
        for kind in ("AREA", "POINT", "SPOT", "SUN"):
            for distance in (0.5, 2.0, 40.0):
                energy = spec.energy_for(kind, 3.0, distance)
                self.assertAlmostEqual(spec.irradiance_of(kind, energy, distance), 3.0)

    def test_inverse_square(self):
        self.assertAlmostEqual(spec.energy_for("POINT", 1.0, 2.0), 4 * spec.energy_for("POINT", 1.0, 1.0))
        self.assertAlmostEqual(spec.energy_for("POINT", 1.0, 1.0), 4 * math.pi)
        self.assertAlmostEqual(spec.energy_for("AREA", 1.0, 1.0), math.pi)
        moved = spec.keep_irradiance(100.0, 2.0, 6.0)
        self.assertAlmostEqual(spec.irradiance_of("AREA", moved, 6.0), spec.irradiance_of("AREA", 100.0, 2.0))

    def test_stops(self):
        self.assertAlmostEqual(spec.stops(10.0, 1), 20.0)
        self.assertAlmostEqual(spec.stops(10.0, -3), 1.25)


class RigTests(unittest.TestCase):
    def test_roles_sit_where_the_camera_sees_them(self):
        rng = random.Random(5)
        for _ in range(50):
            centre = tuple(rng.uniform(-5, 5) for _ in range(3))
            heading = rng.uniform(0, 2 * math.pi)
            camera = (centre[0] + 10 * math.sin(heading), centre[1] - 10 * math.cos(heading), centre[2] + 2)
            front = unit((camera[0] - centre[0], camera[1] - centre[1], 0.0))
            right = (-front[1], front[0], 0.0)   # The camera's right as it looks at the subject.
            for role in spec.ROLE_ORDER:
                for side, sign in (("RIGHT", 1), ("LEFT", -1)):
                    location, distance = spec.rig_location(role, side, centre, 1.0, camera)
                    offset = sub(location, centre)
                    azimuth, elevation, _stops, _angle = spec.ROLES[role]
                    self.assertAlmostEqual(math.dist(location, centre), distance, places=9)
                    self.assertAlmostEqual(offset[2] / distance, math.sin(math.radians(elevation)), places=9)
                    flat = math.cos(math.radians(elevation)) * distance
                    self.assertAlmostEqual(dot(offset, right), sign * flat * math.sin(math.radians(azimuth)),
                                           places=9)
                    self.assertAlmostEqual(dot(offset, front), flat * math.cos(math.radians(azimuth)), places=9)

    def test_a_rim_light_from_camera_left_is_behind_on_the_left(self):
        location, _ = spec.rig_location("RIM", "LEFT", (0, 0, 0), 1.0, (0, -10, 1))   # Camera looks along +Y.
        self.assertLess(location[0], 0)      # Camera left is -X here.
        self.assertGreater(location[1], 0)   # Behind the subject.

    def test_usual_sides_put_fill_and_rim_opposite_the_key(self):
        camera = (0.0, -10.0, 0.0)   # Looking along +Y: camera right is +X.
        sides = {role: spec.rig_location(role, spec.DEFAULT_SIDE[role], (0, 0, 0), 1.0, camera)[0][0]
                 for role in ("KEY", "FILL", "RIM")}
        self.assertGreater(sides["KEY"], 0)
        self.assertLess(sides["FILL"], 0)
        self.assertLess(sides["RIM"], 0)
        for role in spec.ROLE_ORDER:   # A side is the light's side, whatever the role.
            self.assertGreaterEqual(spec.rig_location(role, "RIGHT", (0, 0, 0), 1.0, camera)[0][0], -1e-9, role)
            self.assertLessEqual(spec.rig_location(role, "LEFT", (0, 0, 0), 1.0, camera)[0][0], 1e-9, role)

    def test_ratios(self):
        key = spec.rig_light("KEY", "RIGHT", (0, 0, 0), 1.0, (0, -10, 0), 4.0)
        fill = spec.rig_light("FILL", "LEFT", (0, 0, 0), 1.0, (0, -10, 0), 4.0)
        self.assertAlmostEqual(key["irradiance"] / fill["irradiance"], 2 ** 1.5)
        self.assertAlmostEqual(spec.irradiance_of("AREA", key["energy"], key["distance"]), 4.0)
        self.assertGreater(fill["size"], key["size"])   # The fill is the softer source.

    def test_refusals(self):
        with self.assertRaises(spec.LightError):
            spec.rig_location("KICKER", "LEFT", (0, 0, 0), 1, (0, -1, 0))
        with self.assertRaises(spec.LightError):
            spec.rig_location("KEY", "UP", (0, 0, 0), 1, (0, -1, 0))
        with self.assertRaises(spec.LightError):
            spec.rig_light("KEY", "LEFT", (0, 0, 0), 1, (0, -1, 0), 0)


if __name__ == "__main__":
    unittest.main()
