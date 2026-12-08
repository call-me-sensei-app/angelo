# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's models (``sky_spec``, ``sky_places``), without Blender. Contract: doc/angelo/sky_atmosphere.rst.

The sun's position against published almanac values for places on every continent and both hemispheres (none of
which the model was written from); named moments against published sunrise and sunset times; refusals where the sun
never reaches a moment's height; the Sky Texture's rotation against Cycles' own direction formula; Koschmieder's
haze; cloud cover by oktas; the request's refusals; the places table.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import sky_places, sky_spec as spec  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

try:
    import zoneinfo
    zoneinfo.ZoneInfo("Europe/Lisbon")
    HAS_TZ = True
except Exception:   # Windows without tzdata: the standard-time fallback is tested below instead.
    HAS_TZ = False


def minutes(text):
    hours, mins = text.split(":")
    return int(hours) * 60 + int(mins)


class SunPositionTests(unittest.TestCase):
    def test_equinox_noon_elevation_is_ninety_minus_latitude(self):
        # 2024-03-20 03:06 UTC was the equinox: at solar noon the sun stands 90 - latitude high, within the day's
        # declination change (about 0.4 degrees a day near the equinox).
        for latitude in (-33.9, 0.0, 51.5, 64.1):
            noon = spec._solar_noon({"latitude": latitude, "longitude": 0.0}, dt.date(2024, 3, 20), 0.0)
            utc = dt.datetime(2024, 3, 20) + dt.timedelta(minutes=noon)
            position = spec.sun_position(latitude, 0.0, utc)
            self.assertAlmostEqual(position["elevation"], 90.0 - abs(latitude), delta=0.5, msg=latitude)

    def test_solstice_declination(self):
        # 2026-06-21 08:24 UTC: the June solstice, declination +23.44 degrees.
        declination, _eot = spec._solar(dt.datetime(2026, 6, 21, 8, 24))
        self.assertAlmostEqual(math.degrees(declination), 23.44, delta=0.01)

    def test_equation_of_time_extremes(self):
        # About +16.4 min in early November and -14.2 min in mid-February (almanac values).
        self.assertAlmostEqual(spec._solar(dt.datetime(2026, 11, 3, 12))[1], 16.4, delta=0.2)
        self.assertAlmostEqual(spec._solar(dt.datetime(2026, 2, 11, 12))[1], -14.2, delta=0.2)

    def test_morning_sun_is_east_and_afternoon_west(self):
        for latitude, longitude in ((40.7, -74.0), (-33.9, 151.2), (1.35, 103.8)):
            morning = spec.sun_position(latitude, longitude, dt.datetime(2026, 4, 10) +
                                        dt.timedelta(hours=9 - longitude / 15.0))
            evening = spec.sun_position(latitude, longitude, dt.datetime(2026, 4, 10) +
                                        dt.timedelta(hours=15 - longitude / 15.0))
            self.assertTrue(0 < morning["azimuth"] < 180, morning)
            self.assertTrue(180 < evening["azimuth"] < 360, evening)

    def test_refraction_lifts_the_horizon_by_about_half_a_degree(self):
        self.assertAlmostEqual(spec.refraction(0.0), 0.48, delta=0.02)
        self.assertEqual(spec.refraction(89.0), 0.0)


class MomentTests(unittest.TestCase):
    # Published sunrise and sunset (local clock, daylight saving where it applies), 2026, to the minute; the model
    # agrees within 2 minutes (tables round, and use slightly different refraction and horizons). Sources: New York,
    # sunrise-sunset.net's March 2026 table (surf-life.blue: 06:57); Nairobi, maplogs.com for Loresho, a western
    # suburb (18:32:33); Lisbon, Tokyo and Sydney, the solstice times almanacs commonly publish. No subpolar city: at
    # 64 degrees published tables disagree by up to 6 minutes for one sunrise, so no 2-minute reference exists there
    # (the polar refusals below cover high latitudes).
    # Each with its clock's UTC offset that day (daylight saving included), so no time-zone database is needed.
    PUBLISHED = (("Lisbon", 1, "2026-06-21", "SUNSET", "21:05"), ("Tokyo", 9, "2026-12-21", "SUNRISE", "06:47"),
                 ("Sydney", 11, "2026-12-21", "SUNSET", "20:05"), ("New York", -4, "2026-03-20", "SUNRISE", "06:58"),
                 ("Nairobi", 3, "2026-09-16", "SUNSET", "18:32"))

    def test_published_sunrise_and_sunset(self):
        for city, offset, date, moment, published in self.PUBLISHED:
            result = spec.resolve({"place": {"city": city, "utc_offset": offset}, "date": date, "moment": moment})
            self.assertLessEqual(abs(minutes(result["time"]) - minutes(published)), 2, (city, result["time"]))

    def test_moments_are_in_order_through_the_day(self):
        times = [minutes(spec.resolve({"place": {"city": "Rome"}, "date": "2026-05-01", "moment": m})["time"])
                 for m in spec.MOMENT_ORDER]
        self.assertEqual(times, sorted(times))

    def test_a_moment_is_at_its_stated_height(self):
        for moment in ("GOLDEN_HOUR", "BLUE_HOUR_MORNING", "SUNRISE"):
            result = spec.resolve({"place": {"city": "Denver"}, "date": "2026-08-01", "moment": moment})
            self.assertAlmostEqual(result["elevation"], spec.MOMENTS[moment][0], delta=0.01)

    def test_morning_and_afternoon_exist_every_day_the_sun_rises(self):
        # Halfway between sunrise and noon (noon and sunset): a winter day at 60 degrees north has them too, and a
        # midnight-sun day takes a quarter-day from noon.
        for place, date in (({"city": "Stockholm"}, "2026-12-21"), ({"city": "Sydney"}, "2026-06-21"),
                            ({"latitude": 78.2, "longitude": 15.6, "utc_offset": 1}, "2026-06-21")):
            morning = spec.resolve({"place": place, "date": date, "moment": "MORNING"})
            noon = spec.resolve({"place": place, "date": date, "moment": "NOON"})
            afternoon = spec.resolve({"place": place, "date": date, "moment": "AFTERNOON"})
            self.assertTrue(minutes(morning["time"]) < minutes(noon["time"]) < minutes(afternoon["time"]), place)
            self.assertGreater(morning["elevation"], 0.0, place)
        with self.assertRaises(spec.SkyError):   # Polar night: no sunrise, so no morning.
            spec.resolve({"place": {"latitude": 78.2, "longitude": 15.6, "utc_offset": 1}, "date": "2026-12-21",
                          "moment": "MORNING"})

    @unittest.skipUnless(HAS_TZ, environment_skip("no time-zone database on this platform (Windows without tzdata): "
                                                  "the standard-time fallback is tested below"))
    def test_lisbon_at_17_40_in_june_through_the_tz_database(self):
        result = spec.resolve({"place": {"city": "Lisbon"}, "date": "2026-06-21", "time": "17:40"})
        self.assertEqual((result["utc_offset"], result["offset_from"]), (1.0, "timezone"))
        self.assertTrue(30 < result["elevation"] < 45 and 250 < result["azimuth"] < 290, result)


class RefusalTests(unittest.TestCase):
    def test_polar_day_has_no_blue_hour_and_polar_night_no_noon_sun_above(self):
        with self.assertRaises(spec.SkyError) as raised:
            spec.resolve({"place": {"latitude": 78.2, "longitude": 15.6, "utc_offset": 1}, "date": "2026-06-21",
                          "moment": "BLUE_HOUR"})
        self.assertEqual(raised.exception.code, "UNSUPPORTED")
        with self.assertRaises(spec.SkyError):
            spec.resolve({"place": {"latitude": 78.2, "longitude": 15.6, "utc_offset": 1}, "date": "2026-12-21",
                          "moment": "SUNRISE"})

    def test_bad_requests(self):
        for request in ({"place": {"city": "Atlantis"}}, {"date": "21/06/2026"}, {"time": "25:00"},
                        {"time": "12:00", "moment": "NOON"}, {"moment": "TEATIME"}, {"clouds": "PARTLY"},
                        {"clouds": 1.5}, {"haze": "SMOG"}, {"place": {"latitude": 91, "longitude": 0}},
                        {"sun": {"elevation": 10}, "place": {"city": "Rome"}}, {"colour": 1}):
            with self.assertRaises(spec.SkyError, msg=request):
                spec.resolve(request)

    def test_unknown_city_is_not_found(self):
        with self.assertRaises(spec.SkyError) as raised:
            spec.resolve({"place": {"city": "Atlantis"}})
        self.assertEqual(raised.exception.code, "NOT_FOUND")


class TimeZoneTests(unittest.TestCase):
    def test_without_a_tz_database_standard_time_is_used_and_said(self):
        with mock.patch.dict(sys.modules, {"zoneinfo": None}):
            result = spec.resolve({"place": {"city": "Lisbon"}, "date": "2026-06-21", "time": "17:40"})
        self.assertEqual((result["utc_offset"], result["offset_from"]), (0.0, "standard_time"))

    def test_stated_offset_and_nautical_time(self):
        stated = spec.resolve({"place": {"latitude": 10, "longitude": 100, "utc_offset": 7}, "date": "2026-01-01",
                               "time": "12:00"})
        self.assertEqual(stated["offset_from"], "stated")
        nautical = spec.resolve({"place": {"latitude": 10, "longitude": 100}, "date": "2026-01-01", "time": "12:00"})
        self.assertEqual((nautical["utc_offset"], nautical["offset_from"]), (7, "longitude"))

    def test_direct_sun(self):
        result = spec.resolve({"sun": {"elevation": 12.0, "azimuth": 250.0}})
        self.assertEqual((result["elevation"], result["azimuth"]), (12.0, 250.0))


class SkyTextureTests(unittest.TestCase):
    def test_rotation_points_the_sky_texture_at_the_sun(self):
        # Both engines hand the kernel 2 pi - sun_rotation (Cycles scene/shader_nodes.cpp, EEVEE
        # node_shader_tex_sky.cc); the kernel (Cycles svm/sky.h) points the sun at
        # spherical_to_direction(elevation - pi/2, rotation - pi/2), with
        # spherical_to_direction(theta, phi) = (sin theta cos phi, sin theta sin phi, cos theta).
        for azimuth in (0.0, 45.0, 90.0, 200.0, 333.0):
            for north in (0.0, 30.0):
                elevation = math.radians(20.0)
                rotation = 2 * math.pi - spec.sky_rotation(azimuth, north)
                theta, phi = elevation - math.pi / 2, rotation - math.pi / 2
                cycles = (math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta))
                ours = spec.sun_direction(20.0, azimuth, north)
                for a, b in zip(cycles, ours):
                    self.assertAlmostEqual(a, b, places=9)

    def test_compass(self):
        east = spec.sun_direction(0.0, 90.0)
        self.assertAlmostEqual(east[0], 1.0)   # East is +X with north +Y.


class HazeAndCloudTests(unittest.TestCase):
    def test_koschmieder(self):
        haze = spec.haze("HAZY")
        self.assertAlmostEqual(haze["density"] * 5000.0, 3.912)
        # Contrast over the visibility distance is 2 %.
        self.assertAlmostEqual(math.exp(-haze["density"] * haze["visibility"] * 1000), 0.02, places=3)
        self.assertIsNone(spec.haze("CLEAR"))
        self.assertEqual(spec.haze("FOG")["height"], spec.HAZE_HEIGHT["FOG"])

    def test_a_stated_visibility_takes_the_nearest_layer(self):
        self.assertEqual(spec.haze(None, 0.25)["height"], spec.HAZE_HEIGHT["FOG"])
        self.assertEqual(spec.haze(None, 25.0)["height"], spec.HAZE_HEIGHT["LIGHT"])

    def test_clouds_by_oktas(self):
        self.assertEqual(spec.clouds("OVERCAST"), 1.0)
        self.assertEqual([spec.clouds(n) for n in spec.CLOUD_ORDER],
                         sorted(spec.clouds(n) for n in spec.CLOUD_ORDER))
        self.assertEqual(spec.clouds(0.3), 0.3)


class PlacesTests(unittest.TestCase):
    def test_table(self):
        names = [row[0] for row in sky_places.CITIES]
        self.assertEqual(len(names), len(set(n.casefold() for n in names)))
        hemispheres = {(row[1] > 0, row[2] > 0) for row in sky_places.CITIES}
        self.assertEqual(len(hemispheres), 4)   # All four quarters of the globe.
        for name, latitude, longitude, zone, offset in sky_places.CITIES:
            self.assertTrue(-90 <= latitude <= 90 and -180 <= longitude <= 180, name)
            self.assertEqual(sky_places.standard_offset(zone), offset, name)   # One offset per zone.
            # The zone's standard offset is within 3.5 h of the city's solar time (zones follow borders).
            self.assertLessEqual(abs(offset - longitude / 15.0), 3.5, name)

    def test_find_ignores_case_and_spacing(self):
        self.assertEqual(sky_places.find("  rio-de  janeiro ")["name"], "Rio de Janeiro")
        self.assertIsNone(sky_places.find("Atlantis"))


if __name__ == "__main__":
    unittest.main()
