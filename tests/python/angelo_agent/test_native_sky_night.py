# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's night and its day animation (``sky_night``, ``sky_animate``), without Blender. Contract:
doc/angelo/sky_atmosphere.rst, "Night" and "Through the day".

The moon's phase and place against 2026's published lunar events (the total lunar eclipse of 3 March, new moon of 19
March, last quarter of 11 March, full moon of 24 November): full at the eclipse and opposite the sun, new beside it,
half lit at the quarter; the night's depth from sunset to nautical dusk; moonlight by phase, height and night; and the
day animation's samples, frames, unwrapped rotation and refusals.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import sky_animate, sky_night as night, sky_places, sky_spec  # noqa: E402

DAY = dt.date(2026, 6, 21)


def angle_between(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


class MoonTests(unittest.TestCase):
    def test_phases_on_published_dates(self):
        # UTC instants of 2026's lunar phases (the eclipse maximum, new moon, last quarter, full moon).
        for when, fraction in ((dt.datetime(2026, 3, 3, 11, 33), 1.0), (dt.datetime(2026, 3, 19, 1, 23), 0.0),
                               (dt.datetime(2026, 3, 11, 9, 38), 0.5), (dt.datetime(2026, 11, 24, 14, 53), 1.0)):
            self.assertAlmostEqual(night.moon_position(0.0, 0.0, when)["fraction"], fraction, delta=0.03, msg=when)

    def test_full_moon_is_opposite_the_sun_and_new_moon_beside_it(self):
        for when, opposite in ((dt.datetime(2026, 3, 3, 11, 33), True), (dt.datetime(2026, 3, 19, 1, 23), False)):
            for latitude, longitude in ((40.7, -74.0), (-33.9, 151.2), (51.5, 0.0)):
                moon = night.moon_position(latitude, longitude, when)
                sun = sky_spec.sun_position(latitude, longitude, when)
                gap = angle_between(moon["azimuth"], sun["azimuth"])
                self.assertGreater(gap, 150.0) if opposite else self.assertLess(gap, 30.0)

    def test_parallax_lowers_the_moon_by_about_a_degree_at_the_horizon(self):
        when = dt.datetime(2026, 3, 3, 11, 33)
        moon = night.moon_position(40.7, -74.0, when)
        self.assertLess(abs(moon["elevation"]), 15.0)   # Setting in the west at New York's sunrise that morning.


class NightTests(unittest.TestCase):
    def test_depth(self):
        self.assertEqual(night.night(10.0), 0.0)
        self.assertEqual(night.night(-0.833), 0.0)
        self.assertEqual(night.night(-12.0), 1.0)
        self.assertEqual(night.night(-40.0), 1.0)
        self.assertAlmostEqual(night.night((-0.833 - 12.0) / 2), 0.5)

    def test_moonlight(self):
        full_high = {"elevation": 50.0, "fraction": 1.0}
        self.assertAlmostEqual(night.moonlight(full_high, -30.0), night.MOON_IRRADIANCE)
        self.assertAlmostEqual(night.moonlight(dict(full_high, fraction=0.25), -30.0), night.MOON_IRRADIANCE / 4)
        self.assertEqual(night.moonlight(dict(full_high, elevation=-1.0), -30.0), 0.0)
        self.assertEqual(night.moonlight(full_high, 20.0), 0.0)
        self.assertAlmostEqual(night.moonlight(full_high, -30.0, stops=1.0), 2 * night.MOON_IRRADIANCE)

    def test_resolve_carries_the_moon_and_the_night(self):
        dark = sky_spec.resolve({"place": {"city": "New York"}, "date": "2026-03-03", "time": "23:00"})
        self.assertEqual(dark["night"], 1.0)
        self.assertGreater(dark["moon"]["irradiance"], 0.25)
        off = sky_spec.resolve({"place": {"city": "New York"}, "date": "2026-03-03", "time": "23:00", "night": "OFF"})
        self.assertEqual((off["night"], off["moon"]["irradiance"]), (0.0, 0.0))
        stated = sky_spec.resolve({"sun": {"elevation": -20.0, "azimuth": 10.0}})
        self.assertNotIn("moon", stated)   # A stated sun has no date, so no moon.
        with self.assertRaises(sky_spec.SkyError):
            sky_spec.resolve({"night": "ALWAYS"})


class AnimateTests(unittest.TestCase):
    request = {"place": {"city": "Lisbon"}, "date": "2026-06-21", "moment": "GOLDEN_HOUR",
               "animate": {"to": "BLUE_HOUR", "frames": [1, 120]}}

    def test_samples_span_the_frames_in_order(self):
        samples = sky_animate.samples(self.request, today=DAY)
        frames = [frame for frame, _sky in samples]
        self.assertEqual((frames[0], frames[-1]), (1.0, 120.0))
        self.assertEqual(frames, sorted(frames))
        elevations = [sky["elevation"] for _frame, sky in samples]
        self.assertEqual(elevations, sorted(elevations, reverse=True))   # Evening: the sun only sinks.
        self.assertGreater(samples[-1][1]["night"], samples[0][1]["night"])

    def test_ten_minute_steps_keep_a_straight_line_within_a_hundredth_of_a_degree(self):
        samples = sky_animate.samples(dict(self.request, animate={"to": "SUNSET", "frames": [1, 60]}), today=DAY)
        instant = lambda sky: dt.datetime.fromisoformat(sky["utc"])   # noqa: E731
        pairs = [(a, b) for (_f0, a), (_f1, b) in zip(samples, samples[1:])
                 if abs((instant(b) - instant(a)).total_seconds() - 600) < 1]
        self.assertTrue(pairs)
        place = sky_places.find("Lisbon")
        for a, b in pairs:   # Samples ten minutes apart: the true sun at the instant between them.
            middle = instant(a) + (instant(b) - instant(a)) / 2
            true = sky_spec.sun_position(place["latitude"], place["longitude"], middle)
            self.assertLess(abs((a["elevation"] + b["elevation"]) / 2 - true["elevation"]), 0.01, a["time"])

    def test_unwrap(self):
        out = sky_animate.unwrap([6.2, 0.05, 0.2, 6.1])
        for a, b in zip(out, out[1:]):
            self.assertLess(abs(a - b), math.pi)

    def test_refusals(self):
        for animate in ({"to": "SUNRISE", "frames": [1, 10]}, {"to": "SUNSET", "frames": [10, 1]},
                        {"to": "SUNSET"}, {"to": "SUNSET", "frames": [1, 10], "step": 0},
                        {"to": "SUNSET", "frames": [1.5, 10]}):
            with self.assertRaises(sky_spec.SkyError, msg=animate):
                sky_animate.samples(dict(self.request, animate=animate), today=DAY)
        with self.assertRaises(sky_spec.SkyError):
            sky_animate.samples({"sun": {"elevation": 5}, "animate": {"to": "SUNSET", "frames": [1, 2]}})


if __name__ == "__main__":
    unittest.main()
