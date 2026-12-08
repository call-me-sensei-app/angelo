# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's star, weather looks, extra moments, named latitudes and keyed-sky model (``sky_star``,
``sky_looks``, ``sky_spec``, ``sky_places``, ``sky_keys``), without Blender. Contract: doc/angelo/sky_atmosphere.rst,
"The star", "Looks", "Keys".

The star is checked against blackbody physics rather than its own table: the disc's size follows from
``E = sigma T^4 (R/d)^2`` at temperatures and irradiances none of the presets use; the disc keeps the irradiance
whatever its size; the limb-darkening correction keeps the disc's flux (integrated over the disc). Moments against
the sun's own path (the lowest sun found by search, nautical twilight's middle), the polar circles against the
solstice's geometry, and keys against the sun computed directly at the interpolated instant.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import sky_animate, sky_keys, sky_looks, sky_places, sky_spec as spec, sky_star  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

try:
    import zoneinfo
    zoneinfo.ZoneInfo("Europe/London")
    HAS_TZ = True
except Exception:   # Windows without tzdata: moments then use the zone's standard offset (test_native_sky_spec).
    HAS_TZ = False

DAY = dt.date(2026, 6, 21)


class StarTests(unittest.TestCase):
    def test_the_sun_draws_as_blender_does(self):
        star = sky_star.resolve({}, spec.SkyError)
        self.assertTrue(sky_star.is_sun(star))
        self.assertAlmostEqual(star["angle"], 0.545, places=9)
        self.assertAlmostEqual(star["disc_intensity"], 1.0, places=9)
        self.assertAlmostEqual(star["strength_scale"], 1.0, places=9)

    def test_disc_size_follows_from_blackbody_geometry(self):
        # Held-out stars: a sphere's irradiance is E = sigma T^4 sin^2(a) for its angular radius a (exact, not only
        # for small discs), so sin^2(a) * T^4 / E is the same constant for every star, small or wide.
        sigma = 5.670374419e-8
        constant = None
        for temperature, irradiance in ((2700.0, 900.0), (5000.0, 2500.0), (7300.0, 300.0), (11000.0, 40000.0),
                                        (1500.0, 100000.0)):
            star = sky_star.resolve({"sun_temperature": temperature, "sun_irradiance": irradiance}, spec.SkyError)
            half = math.sin(math.radians(star["angle"]) / 2.0)
            value = sigma * temperature ** 4 * half ** 2 / irradiance
            constant = constant or value
            self.assertAlmostEqual(value / constant, 1.0, places=6)
        # And it is the Sun's: a blackbody at 5772 K seen 0.545 degrees across gives about 1361 W/m^2 (the Sun's
        # own disc is 0.533 degrees, so Blender's slightly larger one gives ~4.5 % more).
        sun_half = math.sin(math.radians(sky_star.SUN_ANGLE) / 2.0)
        self.assertAlmostEqual(sigma * sky_star.SUN_TEMPERATURE ** 4 * sun_half ** 2 / 1361.0, 1.0, delta=0.06)

    def test_the_disc_keeps_the_irradiance_at_any_size(self):
        # Blender divides the sun's irradiance by the disc's solid angle (sky_multiple_scattering.cpp), so the disc's
        # intensity stays the request's at any size; the background suite measures the drawn disc's light.
        for name in sky_star.STAR_ORDER:
            star = sky_star.resolve({"star": name, "sun_intensity": 1.5}, spec.SkyError)
            self.assertEqual(star["disc_intensity"], 1.5, name)
            self.assertEqual(star["strength_scale"], 1.0, name)   # Presets: the sun's irradiance.
        brighter = sky_star.resolve({"sun_irradiance": 2722.0}, spec.SkyError)
        self.assertAlmostEqual(brighter["strength_scale"], 2.0)
        self.assertAlmostEqual(brighter["angle"], sky_star.SUN_ANGLE * math.sqrt(2.0), places=5)

    def test_the_disc_solid_angle_keeps_its_energy_at_every_size(self):
        # Audit #306: a disc's radiance is its irradiance over its solid angle, so their product is the same at every
        # diameter. 2 pi (1 - cos(d / 2)) cancels at the smallest (in float the engines lost half the disc's energy):
        # the solid angle is 4 pi sin^2(d / 4), here against the small-disc limit pi (d / 2)^2 and the double form.
        for diameter in (sky_star.MIN_ANGLE, sky_star.MIN_ANGLE * 1.5, sky_star.MIN_ANGLE * 2.0, sky_star.SUN_ANGLE,
                         10.0, 90.0):
            d = math.radians(diameter)
            omega = sky_star.solid_angle(diameter)
            self.assertAlmostEqual(omega / (2.0 * math.pi * (1.0 - math.cos(d / 2.0))), 1.0, delta=1e-6, msg=diameter)
            if diameter <= sky_star.SUN_ANGLE:
                self.assertAlmostEqual(omega / (math.pi * (d / 2.0) ** 2), 1.0, delta=1e-5, msg=diameter)
        # Review of 0fad974637f (SHOULD): a disc small enough that 1 - cos(d / 2) is exactly 0 in double still has its
        # solid angle, the small-disc limit pi (d / 2)^2.
        tiny = math.degrees(1e-8)
        self.assertEqual(1.0 - math.cos(math.radians(tiny) / 2.0), 0.0)
        self.assertAlmostEqual(sky_star.solid_angle(tiny) / (math.pi * (1e-8 / 2.0) ** 2), 1.0, delta=1e-9)
        # In single precision, as the engines compute it, the cancelling form is about twice the true solid angle at
        # the minimum (the disc's energy halved), and the stable form exact to float.
        import struct
        f32 = lambda v: struct.unpack("f", struct.pack("f", v))[0]   # noqa: E731
        d = f32(math.radians(sky_star.MIN_ANGLE))
        cancelled = f32(2.0 * math.pi * f32(1.0 - f32(math.cos(f32(d / 2.0)))))
        stable = f32(4.0 * math.pi * f32(f32(math.sin(f32(d / 4.0))) ** 2))
        self.assertGreater(abs(cancelled / sky_star.solid_angle(sky_star.MIN_ANGLE) - 1.0), 0.4)
        self.assertAlmostEqual(stable / sky_star.solid_angle(sky_star.MIN_ANGLE), 1.0, delta=1e-5)

    def test_a_disc_smaller_than_the_engines_draw_is_drawn_at_their_size(self):
        # Both engines clamp sun_size to 0.0005 rad: the limb, EEVEE's sun angle and the keys use the size drawn.
        tiny = sky_star.resolve({"sun_temperature": 12000.0, "sun_irradiance": 1.0}, spec.SkyError)
        self.assertLess(tiny["physical_angle"], sky_star.MIN_ANGLE)
        self.assertAlmostEqual(math.radians(tiny["angle"]), 0.0005)
        wide = sky_star.resolve({"sun_temperature": 1500.0, "sun_irradiance": 100000.0}, spec.SkyError)
        self.assertTrue(70.0 < wide["angle"] < 90.0, wide["angle"])   # Under the Sky Texture's 90 degrees.

    def test_cooler_stars_draw_larger_discs_and_darker_limbs(self):
        stars = sorted((sky_star.resolve({"star": n}, spec.SkyError) for n in sky_star.STAR_ORDER),
                       key=lambda s: s["temperature"])
        for cool, hot in zip(stars, stars[1:]):
            self.assertGreater(cool["angle"], hot["angle"])
            self.assertGreater(cool["limb_darkening"], hot["limb_darkening"])

    def test_limb_correction_keeps_the_disc_flux(self):
        # Integrate Blender's disc times the correction over the disc's area: the flux equals Blender's own.
        def flux(limb):
            total = blender = 0.0
            steps = 4000
            for i in range(steps):
                r = (i + 0.5) / steps
                mu = math.sqrt(1.0 - r * r)
                own = 1.0 - sky_star.SUN_LIMB * (1.0 - mu)
                total += own * sky_star.limb_ratio(mu, limb) * r
                blender += own * r
            return total / blender
        for limb in (0.0, 0.31, 0.6, 0.77, 1.0):
            self.assertAlmostEqual(flux(limb), 1.0, places=4, msg=limb)
        self.assertAlmostEqual(sky_star.limb_ratio(0.3, sky_star.SUN_LIMB), 1.0)
        self.assertLess(sky_star.limb_ratio(0.1, 0.9), sky_star.limb_ratio(0.1, 0.3))   # Darker edge.

    def test_stated_values_win_and_a_stated_temperature_has_its_own_limb(self):
        star = sky_star.resolve({"star": "RED_DWARF", "limb_darkening": 0.2}, spec.SkyError)
        self.assertEqual(star["limb_darkening"], 0.2)
        custom = sky_star.resolve({"sun_temperature": 4000.0}, spec.SkyError)
        self.assertEqual(custom["star"], "CUSTOM")
        self.assertTrue(0.72 < custom["limb_darkening"] < 0.80)
        self.assertFalse(sky_star.is_sun(custom))

    def test_refusals(self):
        for request in ({"star": "PULSAR"}, {"star": ["SUN"]}, {"star": {"a": 1}}, {"sun_temperature": 900.0},
                        {"sun_temperature": 20000.0},
                        {"sun_irradiance": 0.0}, {"limb_darkening": 1.5}, {"sun_temperature": True},
                        {"sun_irradiance": 200000.0}):
            with self.assertRaises(spec.SkyError, msg=request):
                sky_star.resolve(request, spec.SkyError)

    def test_resolve_carries_the_star_and_aerosols(self):
        sky = spec.resolve({"place": {"city": "Perth"}, "date": "2026-02-03", "time": "10:00",
                            "star": "ORANGE_DWARF", "aerosols": 0.4})
        self.assertEqual(sky["star"]["temperature"], 4500.0)
        self.assertEqual(sky["aerosols"], 0.4)
        self.assertEqual(spec.resolve({"sun": {"elevation": 30}})["aerosols"], 1.0)
        with self.assertRaises(spec.SkyError):
            spec.resolve({"sun": {"elevation": 30}, "aerosols": 11})


class LookTests(unittest.TestCase):
    def test_every_look_resolves_and_never_sets_place_or_time(self):
        seen = set()
        for name in sky_looks.LOOK_ORDER:
            look = sky_looks.LOOKS[name]
            self.assertFalse(set(look) & {"place", "date", "time", "moment", "sun"}, name)
            sky = spec.resolve({"sun": {"elevation": 20}, "look": name})
            signature = (sky["clouds"], sky["cloud_altitude"], None if sky["haze"] is None else
                         (sky["haze"]["visibility"], sky["haze"]["height"]), sky["aerosols"])
            self.assertNotIn(signature, seen, name)   # Each look is a different weather.
            seen.add(signature)
        self.assertEqual(set(sky_looks.LOOKS), set(sky_looks.LOOK_ORDER))

    def test_stated_fields_replace_the_looks_group(self):
        sky = spec.resolve({"sun": {"elevation": 20}, "look": "STORM", "clouds": "FEW"})
        self.assertAlmostEqual(sky["clouds"], 1.5 / 8)
        self.assertEqual(sky["cloud_altitude"], spec.CLOUD_ALTITUDE)   # The deck's height went with its clouds.
        self.assertAlmostEqual(sky["haze"]["visibility"], 3.0)          # Its haze stays.
        sky = spec.resolve({"sun": {"elevation": 20}, "look": "DUST", "haze": "CLEAR"})
        self.assertIsNone(sky["haze"])
        self.assertEqual(sky["aerosols"], 8.0)
        for look in ("HAIL", ["FOG"], {"FOG": 1}):   # Malformed values are the same refusal, never a TypeError.
            with self.assertRaises(spec.SkyError):
                spec.resolve({"sun": {"elevation": 20}, "look": look})
        self.assertEqual(spec.resolve({"sun": {"elevation": 20}, "look": "NONE"})["clouds"], 0.0)   # No look.

    def test_weather_fields_from_flat_parameters(self):
        self.assertEqual(spec.weather_fields({"look": "NONE", "clouds": "FEW", "haze": "CLEAR"}),
                         {"clouds": "FEW", "haze": "CLEAR"})
        self.assertEqual(spec.weather_fields({"look": "FOG", "clouds": "CLEAR", "haze": "CLEAR"}), {"look": "FOG"})
        self.assertEqual(spec.weather_fields({"look": "FOG", "clouds": "OVERCAST", "haze": "CLEAR", "star": "BLUE_STAR",
                                              "limb_darkening": -1.0, "sun_temperature": 0.0}),
                         {"look": "FOG", "clouds": "OVERCAST", "star": "BLUE_STAR"})
        for value, sent in ((-1.0, False), (1.0, True), (0.0, True), (-0.5, True)):   # Only -1 is "unset".
            self.assertEqual("aerosols" in spec.weather_fields({"aerosols": value}), sent, value)
        with self.assertRaises(spec.SkyError):
            spec.resolve(dict(spec.weather_fields({"aerosols": -0.5}), sun={"elevation": 10}))


class MomentAndLatitudeTests(unittest.TestCase):
    def test_dawn_and_dusk_are_nautical_twilight(self):
        for city, day in (("Toronto", "2026-03-11"), ("Jakarta", "2026-09-30"), ("Santiago", "2026-07-04")):
            dawn = spec.resolve({"place": {"city": city}, "date": day, "moment": "DAWN"})
            dusk = spec.resolve({"place": {"city": city}, "date": day, "moment": "DUSK"})
            blue = spec.resolve({"place": {"city": city}, "date": day, "moment": "BLUE_HOUR_MORNING"})
            for sky in (dawn, dusk):
                self.assertAlmostEqual(sky["elevation"], -9.0, delta=0.01)
            self.assertLess(dawn["time"], blue["time"])
            self.assertLess(dawn["azimuth"], 180.0)
            self.assertGreater(dusk["azimuth"], 180.0)

    def test_midnight_is_the_lowest_sun_as_the_date_begins(self):
        for city, day in (("Reykjavik", "2026-06-21"), ("Auckland", "2026-01-15"), ("Delhi", "2026-10-02")):
            sky = spec.resolve({"place": {"city": city}, "date": day, "moment": "MIDNIGHT"})
            place = sky_places.find(city)
            utc = dt.datetime.fromisoformat(sky["utc"])
            lowest = min(spec.sun_position(place["latitude"], place["longitude"], utc + dt.timedelta(minutes=m))
                         ["elevation"] for m in range(-90, 91, 2))
            self.assertAlmostEqual(sky["elevation"], lowest, delta=0.02, msg=city)
            noon = spec.resolve({"place": {"city": city}, "date": day, "moment": "NOON"})
            gap = (dt.datetime.fromisoformat(noon["utc"]) - utc).total_seconds() / 3600.0
            self.assertAlmostEqual(gap, 12.0, delta=0.05, msg=city)

    def test_a_run_from_midnight_crosses_the_civil_date(self):
        # East of its zone's meridian the date's solar midnight is the evening before: the run is still later.
        for city in ("Tokyo", "Auckland", "Delhi", "Lima"):
            sky = spec.resolve({"place": {"city": city}, "date": "2026-05-10", "moment": "MIDNIGHT"})
            run = sky_animate.samples({"place": {"city": city}, "date": "2026-05-10", "moment": "MIDNIGHT",
                                       "animate": {"to": "NOON", "frames": [1, 100]}})
            stamps = [s["utc"] if "utc" in s else None for _f, s in run]
            self.assertEqual(run[0][1]["time"], sky["time"], city)
            self.assertGreater(run[-1][1]["elevation"], run[0][1]["elevation"] + 30.0, city)
            self.assertEqual(sky["local_date"] < "2026-05-10", sky["time"] >= "12:00", city)
            self.assertTrue(all(a[0] < b[0] for a, b in zip(run, run[1:])), city)
            del stamps

    def test_a_run_over_midnight_labels_each_sample_by_its_own_clock(self):
        # Tokyo from the date's solar midnight (the evening before on its clock) to noon: the labels cross the date.
        run = sky_animate.samples({"place": {"city": "Tokyo"}, "date": "2026-05-10", "moment": "MIDNIGHT",
                                   "animate": {"to": "NOON", "frames": [1, 100]}})
        dates = [s.get("local_date") for _f, s in run]
        self.assertEqual(dates[0], "2026-05-09")
        self.assertEqual(dates[-1], "2026-05-10")
        self.assertEqual(dates, sorted(dates))
        clock = [s["time"] for _f, s in run if s.get("local_date") == "2026-05-10"]
        self.assertEqual(clock, sorted(clock))

    @unittest.skipUnless(HAS_TZ, environment_skip("no time-zone database on this platform (Windows without tzdata): "
                                                   "moments use the zone's standard offset there"))
    def test_a_moments_clock_is_the_zones_at_its_instant(self):
        # Review of a746210ad52 (MUST-7): solar midnight in London on 2026-03-29 falls before the clocks go forward,
        # so its clock is about 00:05, not 01:05 (the offset at noon). Every moment's label is the zone's clock at the
        # moment's own instant, on daylight-saving change days both ways and an evening-before midnight (held out:
        # New York's and Sydney's change days, and each moment).
        cases = (("London", "2026-03-29"), ("London", "2026-10-25"), ("New York", "2026-11-01"),
                 ("New York", "2026-03-08"), ("Sydney", "2026-04-05"), ("Sydney", "2026-10-04"))
        for city, date in cases:
            zone = zoneinfo.ZoneInfo(sky_places.find(city)["timezone"])
            for moment in spec.MOMENT_ORDER:
                try:
                    sky = spec.resolve({"place": {"city": city}, "date": date, "moment": moment})
                except spec.SkyError:
                    continue   # A moment the date does not have there.
                utc = dt.datetime.fromisoformat(sky["utc"]).replace(tzinfo=dt.timezone.utc)
                local = utc.astimezone(zone)
                self.assertEqual(sky["utc_offset"], local.utcoffset().total_seconds() / 3600.0, (city, date, moment))
                self.assertEqual((sky["local_date"], sky["time"]),
                                 ((local + dt.timedelta(seconds=30)).date().isoformat(),
                                  (local + dt.timedelta(seconds=30)).strftime("%H:%M")), (city, date, moment))
        sky = spec.resolve({"place": {"city": "London"}, "date": "2026-03-29", "moment": "MIDNIGHT"})
        self.assertLess(sky["time"], "00:30")

    def test_moment_order_is_the_days_order(self):
        sky = [spec.resolve({"place": {"latitude": 40.0, "longitude": 10.0, "utc_offset": 1.0}, "date": "2026-04-20",
                             "moment": m}) for m in spec.MOMENT_ORDER]
        stamps = [s["utc"] for s in sky]
        self.assertEqual(stamps, sorted(stamps))

    def test_named_latitudes(self):
        self.assertEqual(sky_places.find("arctic circle")["latitude"], 66.56)
        self.assertEqual(len(sky_places.latitude_names()), 9)
        # At the June solstice the sun just grazes the horizon at midnight on the Arctic Circle (geometric 0).
        sky = spec.resolve({"place": {"city": "Arctic Circle"}, "date": "2026-06-21", "moment": "MIDNIGHT"})
        self.assertAlmostEqual(sky["elevation"], 0.0, delta=0.15)
        self.assertEqual(sky["place"], "Arctic Circle")
        # At a pole the sun's height is its declination all day: the equinox puts it on the horizon.
        for hour in ("03:00", "15:00"):
            pole = spec.resolve({"place": {"city": "North Pole"}, "date": "2026-03-20", "time": hour})
            self.assertAlmostEqual(pole["elevation"], 0.0, delta=0.3)
        # On the equator at an equinox noon the sun stands overhead.
        noon = spec.resolve({"place": {"city": "Equator"}, "date": "2026-09-23", "moment": "NOON"})
        self.assertGreater(noon["elevation"], 89.5)
        with self.assertRaises(spec.SkyError):   # Polar night has no sunrise.
            spec.resolve({"place": {"city": "South Pole"}, "date": "2026-06-21", "moment": "SUNRISE"})


class KeyTests(unittest.TestCase):
    def keyed(self, request):
        return [(f, spec.resolve(r, today=DAY), r) for f, r in sky_keys.expand(request)]

    def test_defaults_and_key_fields(self):
        keys = sky_keys.expand({"place": {"city": "Lima"}, "date": "2026-05-05", "moment": "SUNRISE", "look": "FOG",
                                "keys": [{"frame": 100, "time": "12:00", "clouds": "CLEAR"},
                                         {"frame": 1}, {"frame": 50, "look": "CRISP", "sun": {"elevation": 10}}]})
        self.assertEqual([f for f, _r in keys], [1, 50, 100])
        first, middle, last = (r for _f, r in keys)
        self.assertEqual(first["moment"], "SUNRISE")
        self.assertNotIn("moment", last)       # Its own time replaces the defaults' moment.
        self.assertEqual(last["clouds"], "CLEAR")
        self.assertNotIn("place", middle)      # A stated sun leaves the place and date out.
        self.assertEqual(middle["look"], "CRISP")

    def test_refusals(self):
        for request in ({"keys": []}, {"keys": [{"time": "10:00"}]}, {"keys": [{"frame": 1}, {"frame": 1}]},
                        {"keys": [{"frame": 1.5}]}, {"keys": [{"frame": 1, "animate": {}}]},
                        {"keys": [{"frame": 1}], "animate": {"to": "NOON", "frames": [1, 2]}}):
            with self.assertRaises(spec.SkyError, msg=request):
                sky_keys.expand(request)

    def test_a_weather_group_stated_replaces_the_defaults_group(self):
        keys = dict(sky_keys.expand({"visibility": 8.0, "haze_height": 300.0, "clouds": 0.4, "cloud_altitude": 900.0,
                                     "aerosols": 2.0, "keys": [{"frame": 1}, {"frame": 9, "haze": "CLEAR"},
                                                               {"frame": 20, "clouds": "FEW"}]}))
        self.assertEqual(keys[1]["visibility"], 8.0)
        self.assertFalse({"visibility", "haze_height"} & set(keys[9]))
        self.assertEqual((keys[9]["clouds"], keys[9]["aerosols"]), (0.4, 2.0))   # Other groups inherited.
        self.assertNotIn("cloud_altitude", keys[20])
        self.assertEqual(keys[20]["visibility"], 8.0)

    def test_merge_adds_or_replaces_a_key(self):
        merged = sky_keys.merge(None, {"key": 10, "moment": "NOON"})
        self.assertEqual(merged, {"keys": [{"moment": "NOON", "frame": 10}]})
        merged = sky_keys.merge(merged, {"key": 1, "moment": "SUNRISE"})
        merged = sky_keys.merge(merged, {"key": 10, "moment": "SUNSET"})
        self.assertEqual([(k["frame"], k["moment"]) for k in merged["keys"]], [(1, "SUNRISE"), (10, "SUNSET")])
        still = sky_keys.merge({"place": {"city": "Rome"}, "moment": "NOON"}, {"key": 5, "moment": "DUSK"})
        self.assertEqual(still, {"keys": [{"moment": "DUSK", "frame": 5}]})   # A still sky is not a key.

    def test_between_keys_the_sun_follows_its_true_path(self):
        keyed = self.keyed({"place": {"city": "Cape Town"}, "date": "2026-12-01",
                            "keys": [{"frame": 1, "time": "07:00"}, {"frame": 241, "time": "17:00"}]})
        every = sky_keys.samples(keyed)
        self.assertGreaterEqual(len(every), 61)   # Ten hours every ten minutes at least, keys included.
        self.assertEqual(sum(1 for *_x, is_key in every if is_key), 2)
        # Drawn as the keys draw it (elevation straight between samples), the sun stays within a hundredth of a
        # degree of the true one at every frame, over a high noon (78 degrees) too.
        place_ = sky_places.find("Cape Town")
        start_ = dt.datetime.fromisoformat(keyed[0][1]["utc"])
        for frame in range(1, 242):
            (f0, a, _k0), (f1, b, _k1) = next((p, q) for p, q in zip(every, every[1:]) if p[0] <= frame <= q[0])
            drawn = a["apparent_elevation"] + (b["apparent_elevation"] - a["apparent_elevation"]) * (frame - f0) / (
                f1 - f0)
            utc = start_ + dt.timedelta(hours=10.0 * (frame - 1) / 240.0)
            true = spec.sun_position(place_["latitude"], place_["longitude"], utc)["apparent_elevation"]
            self.assertLess(abs(drawn - true), 0.01, frame)
        place = sky_places.find("Cape Town")
        start = dt.datetime.fromisoformat(keyed[0][1]["utc"])
        for frame, sky, _k in every[::7]:
            utc = start + dt.timedelta(hours=10.0 * (frame - 1) / 240.0)
            want = spec.sun_position(place["latitude"], place["longitude"], utc)
            self.assertAlmostEqual(sky["elevation"], want["elevation"], places=6)
        self.assertGreater(max(s["elevation"] for _f, s, _k in every), keyed[0][1]["elevation"] + 30.0)  # Over noon.

    def test_samples_never_crowd_frames_and_a_stated_sun_moves_straight(self):
        keyed = self.keyed({"place": {"city": "Oslo" if sky_places.find("Oslo") else "Stockholm"},
                            "keys": [{"frame": 10, "date": "2026-01-01", "time": "12:00"},
                                     {"frame": 14, "date": "2026-03-01", "time": "12:00"}]})
        self.assertEqual(len(sky_keys.samples(keyed)), 5)   # Two months over four frames: one sample a frame.
        keyed = self.keyed({"keys": [{"frame": 1, "sun": {"elevation": 5}}, {"frame": 90, "sun": {"elevation": 60}}]})
        self.assertEqual(len(sky_keys.samples(keyed)), 2)

    def test_place_moves_the_short_way_round(self):
        keyed = self.keyed({"date": "2026-08-08", "keys": [
            {"frame": 1, "place": {"latitude": 10.0, "longitude": 170.0, "utc_offset": 0.0}, "time": "00:00"},
            {"frame": 3, "place": {"latitude": 10.0, "longitude": -170.0, "utc_offset": 0.0}, "time": "00:20"}]})
        middle = sky_keys.samples(keyed)[1][1]
        want = spec.sun_position(10.0, 180.0, dt.datetime.fromisoformat(keyed[0][1]["utc"])
                                 + dt.timedelta(minutes=10))
        self.assertAlmostEqual(middle["azimuth"], want["azimuth"], places=6)

    def test_wind_keys_are_the_exact_integral(self):
        keyed = [(0, {"wind": 4.0}, {}), (48, {"wind": 4.0}, {})]
        rows = sky_keys.wind_keys(keyed, 24.0)
        self.assertAlmostEqual(rows[-1][1], -8.0)   # Two seconds at 4 m/s.
        self.assertAlmostEqual(rows[-1][2], -4.0 / 24.0)   # Its slope per frame: the end wind, extended past it.
        keyed = [(0, {"wind": 0.0}, {}), (24, {"wind": 10.0}, {}), (1048, {"wind": 10.0}, {})]
        rows = sky_keys.wind_keys(keyed, 24.0)
        self.assertEqual(len(rows), 3)                # One key per key, whatever the frames between.
        self.assertAlmostEqual(rows[1][1], -5.0)      # A ramp: the mean speed over the first second.

        def bezier(p0, p1, p2, p3, t):
            return [(1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                    for a, b, c, d in zip(p0, p1, p2, p3)]
        (f0, v0, s0), (f1, v1, s1) = rows[0], rows[1]
        third = (f1 - f0) / 3.0
        for t in (0.25, 0.5, 0.8):   # The Bezier with handles at the slopes is the integral of the linear wind.
            frame, value = bezier((f0, v0), (f0 + third, v0 + third * s0), (f1 - third, v1 - third * s1), (f1, v1), t)
            seconds = (frame - f0) / 24.0
            self.assertAlmostEqual(value, -(10.0 / 1.0) * seconds * seconds / 2.0, places=9)

    def test_a_turn_through_noon_at_one_instant_is_sampled(self):
        # Two keys at the same UTC instant, the second a quarter of the globe east: the sun passes over noon.
        keyed = self.keyed({"date": "2026-04-01", "keys": [
            {"frame": 1, "place": {"latitude": 30.0, "longitude": -45.0, "utc_offset": 0.0}, "time": "12:00"},
            {"frame": 200, "place": {"latitude": 30.0, "longitude": 45.0, "utc_offset": 0.0}, "time": "12:00"}]})
        every = sky_keys.samples(keyed)
        self.assertGreater(len(every), 30)
        self.assertGreater(max(s["elevation"] for _f, s, _k in every), max(s["elevation"] for _f, s, _r in keyed) + 5)
        turned = self.keyed({"place": {"city": "Lima"}, "date": "2026-04-01", "time": "09:00",
                             "keys": [{"frame": 1, "north": 0.0}, {"frame": 100, "north": 90.0}]})
        self.assertGreaterEqual(len(sky_keys.samples(turned)), 37)   # 90 degrees of north: 2.5 degrees a sample.

    def test_samples_are_bounded_and_a_long_timeline_still_builds(self):
        # A year over a million frames, then a day: within MAX_SAMPLES, each span its share, never refused (a
        # timeline saved by an earlier build must rebuild for Cancel and Undo).
        keyed = self.keyed({"place": {"city": "Rome"}, "keys": [{"frame": 1, "date": "2026-01-01", "time": "12:00"},
                                                                  {"frame": 1000000, "date": "2026-12-31",
                                                                   "time": "12:00"},
                                                                  {"frame": 1000500, "date": "2026-12-31",
                                                                   "time": "18:00"}]})
        every = sky_keys.samples(keyed)
        self.assertLessEqual(len(every), sky_keys.MAX_SAMPLES)
        self.assertEqual(sum(1 for *_x, is_key in every if is_key), 3)
        late = [f for f, _s, k in every if not k and f > 1000000]
        self.assertGreater(len(late), 3)   # The short span keeps a share.

    def test_the_moon_is_sampled_where_the_sun_stands_still(self):
        # Ten hours later, 150 degrees west: the sun's hour angle is the same, the moon's lags 5 degrees.
        keyed = self.keyed({"date": "2026-03-03", "keys": [
            {"frame": 1, "place": {"latitude": 20.0, "longitude": 75.0, "utc_offset": 0.0}, "time": "02:00"},
            {"frame": 300, "place": {"latitude": 20.0, "longitude": -75.0, "utc_offset": 0.0}, "time": "12:00"}]})
        every = sky_keys.samples(keyed)
        self.assertGreaterEqual(len(every), 4)
        frame, middle, _k = every[len(every) // 2]
        t = (frame - 1) / 299.0
        utc = dt.datetime.fromisoformat(keyed[0][1]["utc"]) + dt.timedelta(hours=10 * t)
        moon = __import__("angelo_agent.sky_night", fromlist=["x"]).moon_position(20.0, 75.0 - 150.0 * t, utc)
        self.assertAlmostEqual(middle["moon"]["azimuth"], moon["azimuth"], places=6)

    def test_a_key_naming_its_star_drops_the_defaults_star(self):
        keys = dict(sky_keys.expand({"star": "RED_DWARF", "sun_temperature": 4100.0, "sun_irradiance": 900.0,
                                     "sun": {"elevation": 20}, "keys": [{"frame": 1}, {"frame": 9, "star": "SUN"}]}))
        self.assertEqual(spec.resolve(keys[9])["star"]["temperature"], 5772.0)
        self.assertEqual(spec.resolve(keys[9])["star"]["irradiance"], 900.0)   # Not a star field: still inherited.
        self.assertEqual(spec.resolve(keys[1])["star"]["temperature"], 4100.0)

    def test_the_drawn_sun_is_compared_at_the_frame_it_is_drawn(self):
        # Review of a746210ad52 (MUST-5): the true sun at a whole middle frame was compared with the drawn sun half
        # way. At one instant at the pole a longitude change turns the sun at constant elevation, drawn exactly by
        # its keys: no sample is added, whatever the frames (held out: 3 to 8 frames, three turns).
        for frames in (3, 4, 5, 8):
            for turn in (1.5, 2.0, 2.4):
                keyed = self.keyed({"date": "2026-06-21", "keys": [
                    {"frame": 1, "place": {"latitude": 90.0, "longitude": 0.0, "utc_offset": 0.0}, "time": "12:00"},
                    {"frame": 1 + frames, "place": {"latitude": 90.0, "longitude": turn, "utc_offset": 0.0},
                     "time": "12:00"}]})
                self.assertEqual(len(sky_keys.samples(keyed)), 2, (frames, turn))

    def test_motion_the_frames_or_the_budget_cannot_show_is_reported(self):
        # Reviews of a746210ad52 and 9caa0ca7d14 (MUST-5): the widest gap between the samples written decides, not
        # their average. Noon keys 4,998 days apart over 9,998 frames (the budget holds only each noon); 2,400 days
        # over 12,000 frames (72 degrees a frame, but whole-frame samples three frames apart turn 216); two days over
        # two frames (more than half a turn a frame); a day over 400 frames is shown and says nothing (held out).
        def unshown(request):
            said = []
            sky_keys.samples(self.keyed(request), said)
            return said
        equator = {"latitude": 0.0, "longitude": 0.0, "utc_offset": 0.0}
        noon = {"frame": 1, "date": "2026-01-01", "time": "12:00"}
        budget = unshown({"place": equator, "keys": [noon, {"frame": 9999, "date": "2039-09-08", "time": "12:00"}]})
        self.assertEqual([(a, b, why) for a, b, _deg, why in budget], [(1, 9999, "samples")])
        uneven = unshown({"place": equator, "keys": [noon, {"frame": 12001, "date": "2032-07-28", "time": "12:00"}]})
        self.assertEqual([(a, b) for a, b, _deg, _why in uneven], [(1, 12001)])
        frames = unshown({"place": equator, "keys": [noon, {"frame": 3, "date": "2026-01-03", "time": "12:00"}]})
        self.assertEqual([why for *_x, why in frames], ["frames"])
        # Exactly half a turn a frame, every frame sampled: shown as well as frames can (review of 48dc622a515;
        # held out: three and five days over six and ten frames).
        for days, last in ((3, 7), (5, 11)):
            self.assertEqual(unshown({"place": equator, "keys": [
                noon, {"frame": last, "date": "2026-01-%02d" % (1 + days), "time": "12:00"}]}), [], days)
        self.assertEqual(unshown({"place": {"city": "Rome"}, "keys": [
            {"frame": 1, "date": "2026-01-01", "time": "06:00"}, {"frame": 401, "date": "2026-01-02",
                                                                   "time": "06:00"}]}), [])
        # An exact half turn stated in decimals stays silent; just past it is reported (review of e00d22477a4:
        # 100.1 to 280.1 subtracts to 180.00000000000003).
        for north, said in ((280.1, 0), (280.3, 1), (190.7, 0)):
            self.assertEqual(len(unshown({"place": equator, "date": "2026-01-01", "time": "12:00", "keys": [
                {"frame": 1, "north": 100.1}, {"frame": 2, "north": north}]})), said, north)
        # A span the capped samples still show stays silent (held out: a year over a million frames, 26 degrees a
        # sample).
        self.assertEqual(unshown({"place": {"city": "Rome"}, "keys": [
            {"frame": 1, "date": "2026-01-01", "time": "12:00"},
            {"frame": 1000000, "date": "2026-12-31", "time": "12:00"}]}), [])

    def test_a_clock_and_its_date_are_the_same_minute(self):
        # Review of 9caa0ca7d14 (MUST-7): MIDNIGHT at 45 N, 0.95 E, UTC+0 on 2026-01-01 falls in the last seconds of
        # 31 December; its clock rounds to 00:00 and its date is then 1 January. Held out: every moment at longitudes
        # across a degree, and a run's sample labels: each date and clock one minute's.
        for longitude in (0.95, 0.9, 1.0, -179.5, 179.5):
            for moment in spec.MOMENT_ORDER:
                try:
                    sky = spec.resolve({"place": {"latitude": 45.0, "longitude": longitude, "utc_offset": 0.0},
                                        "date": "2026-01-01", "moment": moment})
                except spec.SkyError:
                    continue
                utc = dt.datetime.fromisoformat(sky["utc"]) + dt.timedelta(hours=sky["utc_offset"], seconds=30)
                self.assertEqual((sky["local_date"], sky["time"]), (utc.date().isoformat(), utc.strftime("%H:%M")),
                                 (longitude, moment))
        midnight = spec.resolve({"place": {"latitude": 45.0, "longitude": 0.95, "utc_offset": 0.0},
                                 "date": "2026-01-01", "moment": "MIDNIGHT"})
        self.assertEqual((midnight["local_date"], midnight["time"]), ("2026-01-01", "00:00"))

    def test_haze_heights_keep_a_neighbours_layer(self):
        fog, clear = {"height": 40.0}, None
        heights = sky_keys.haze_heights([{"haze": clear}, {"haze": fog}, {"haze": clear}, {"haze": {"height": 900.0}}])
        self.assertEqual(heights, [40.0, 40.0, 40.0, 900.0])


class DeclarationTests(unittest.TestCase):
    """The agent's ``sky`` checks for the star, a look and a key (light_sky_ops)."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from angelo_agent import light_sky_ops
        from test_native_light_sky_ops import sky_snapshot
        self.ops, self.snapshot = light_sky_ops, sky_snapshot

    def checks(self, params, after):
        return {c["name"]: c["passed"] for c in self.ops.sky_checks(params, {"sky": {"world": "World"}}, after)}

    def test_star_and_look(self):
        params = {"city": "Lima", "date": "2026-02-02", "time": "09:00", "star": "RED_DWARF", "look": "FOG"}
        expected = self.ops._expected_sky(params)
        good = self.snapshot(round(expected["apparent_elevation"], 3), {"object": "Angelo Haze",
                                                                       "visibility_km": 0.3}, star=3200.0,
                             rotation=round(expected["rotation"], 5))
        self.assertTrue(all(self.checks(params, good).values()), self.checks(params, good))
        wrong = self.snapshot(round(expected["apparent_elevation"], 3), {"object": "Angelo Haze",
                                                                        "visibility_km": 0.3}, star=5772.0)
        self.assertFalse(self.checks(params, wrong)["star_as_asked"])

    def test_a_key_is_read_at_its_frame_against_the_key_as_asked(self):
        # The expected key is the call's, added to the keys the scene had before it (never the after snapshot: a call
        # that left an old key there must fail), read where the World draws it at that frame.
        params = {"city": "Lima", "date": "2026-02-02", "time": "09:00", "key": True, "key_frame": 120,
                  "star": "ORANGE_DWARF", "haze": "MIST"}
        prior = {"place": {"city": "Lima"}, "date": "2026-02-02", "sun_irradiance": 2722.0,
                 "keys": [{"frame": 1, "time": "07:00"}]}
        expected = spec.resolve(dict(sky_keys.expand(sky_keys.merge(prior, dict(self.ops._flat_request(
            params, key=True), key=120))))[120])
        elevation = round(expected["apparent_elevation"], 3)
        keys = [{"frame": 1, "sun_elevation": 3.0, "sun_rotation": 0.0, "star_temperature": 5772.0,
                 "haze_visibility_km": None},
                {"frame": 120, "sun_elevation": elevation, "sun_rotation": round(expected["rotation"], 5),
                 "star_temperature": 4500.0, "haze_visibility_km": 1.5}]
        after = self.snapshot(10.0, None, keys=keys, frame=1, star=5772.0)   # The current frame shows another sky.
        before = {"sky": {"world": "World", "keyed_request": prior}}
        checks = {c["name"]: c["passed"] for c in self.ops.sky_checks(params, before, after)}
        self.assertTrue(all(checks.values()), checks)
        keys[1]["star_temperature"] = 5772.0   # An old key left at the frame: caught.
        self.assertFalse({c["name"]: c["passed"] for c in self.ops.sky_checks(params, before, after)}["star_as_asked"])
        keys[1]["star_temperature"], keys[1]["sun_elevation"] = 4500.0, elevation + 0.5
        self.assertFalse(self.checks(params, after)["sun_where_asked"])
        keys[1]["sun_elevation"], keys[1]["sun_rotation"] = elevation, round(expected["rotation"] + 1.5708, 5)
        self.assertFalse({c["name"]: c["passed"] for c in self.ops.sky_checks(params, before, after)}
                         ["sun_where_asked"])   # Right height, compass turned a quarter: caught.
        polar = dict(params, city="Reykjavik", date="2026-06-21", time="", moment="BLUE_HOUR_MORNING")
        result = self.ops.sky_checks(polar, before, after)   # Unresolvable: a failed check, never an exception.
        self.assertFalse(any(c["passed"] for c in result))

    def test_schema_matches_the_operator_fields(self):
        sky = self.ops.SKY_PARAMETERS["properties"]
        self.assertEqual(sky["look"]["enum"], ["NONE"] + list(sky_looks.LOOK_ORDER))
        self.assertEqual(sky["star"]["enum"], list(sky_star.STAR_ORDER))
        self.assertEqual(sky["moment"]["enum"], list(spec.MOMENT_ORDER))


if __name__ == "__main__":
    unittest.main()
