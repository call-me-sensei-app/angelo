# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The night half of Sky and Sun (doc/angelo/sky_atmosphere.rst, "Night"), pure Python: no Blender.

* **The moon's place** for a UTC moment and a place: the low-precision lunar theory published by Paul Schlyter
  ("How to compute planetary positions", after Meeus and van Flandern & Pulkkinen): the moon's mean orbital elements,
  its twelve largest longitude and five largest latitude perturbations, geocentric parallax, then right ascension and
  declination and the observer's elevation and azimuth. Good to a few tenths of a degree, ample for a disc 0.52 degrees
  wide.
* **Its phase**: the illuminated fraction ``(1 - cos(elongation)) / 2`` from the sun-moon elongation, and the
  direction of the sun that lights it (for the terminator the World draws).
* **Night**: how far into the night it is, from the sun's elevation: 0 at sunset (-0.833 degrees) to 1 at the end of
  nautical twilight (-12 degrees), smoothstepped. Moonlight and the stars fade in with it.

Moonlight is a stated, artistic level, not the physical one: a full moon is about 400,000 times dimmer than the sun,
which renders black at any exposure that shows a day scene. ``MOON_IRRADIANCE`` makes a full moon light like a sun of
strength 0.3 W/m^2 (a little over three stops under Light Rig's key), cool and soft, so a night scene reads at the
exposure the person already has; ``moonlight`` in stops moves it.
"""

import math

MOON_IRRADIANCE = 0.3        # W/m^2 of a full moon overhead, at night (see above).
MOON_TEMPERATURE = 4100.0    # Kelvin: moonlight is sunlight reflected by grey-brown regolith, slightly warmer.
MOON_ANGLE = 0.518           # Degrees: the moon's mean apparent diameter.
NIGHT_START, NIGHT_FULL = -0.833, -12.0   # Sun elevations (degrees): sunset, the end of nautical twilight.


def _rev(angle):
    return angle % 360.0


def _sin(d):
    return math.sin(math.radians(d))


def _cos(d):
    return math.cos(math.radians(d))


def _day_number(utc):
    """Days since 2000-01-00 00:00 UT (Schlyter's d)."""
    return (367 * utc.year - 7 * (utc.year + (utc.month + 9) // 12) // 4 + 275 * utc.month // 9 + utc.day - 730530
            + (utc.hour + utc.minute / 60.0 + utc.second / 3600.0) / 24.0)


def _sun_elements(d):
    w = 282.9404 + 4.70935e-5 * d
    e = 0.016709 - 1.151e-9 * d
    m = _rev(356.0470 + 0.9856002585 * d)
    big_e = m + math.degrees(e * _sin(m) * (1.0 + e * _cos(m)))
    xv, yv = _cos(big_e) - e, math.sqrt(1.0 - e * e) * _sin(big_e)
    v = math.degrees(math.atan2(yv, xv))
    return _rev(v + w), m, _rev(m + w)   # True longitude, mean anomaly, mean longitude.


def moon_ecliptic(utc):
    """(geocentric ecliptic longitude, latitude in degrees, distance in Earth radii)."""
    d = _day_number(utc)
    n = _rev(125.1228 - 0.0529538083 * d)
    i, w = 5.1454, _rev(318.0634 + 0.1643573223 * d)
    a, e = 60.2666, 0.054900
    m = _rev(115.3654 + 13.0649929509 * d)
    big_e = m + math.degrees(e * _sin(m) * (1.0 + e * _cos(m)))
    for _ in range(5):
        big_e -= (big_e - math.degrees(e * _sin(big_e)) - m) / (1.0 - e * _cos(big_e))
    xv, yv = a * (_cos(big_e) - e), a * math.sqrt(1.0 - e * e) * _sin(big_e)
    v, r = math.degrees(math.atan2(yv, xv)), math.hypot(xv, yv)
    xh = r * (_cos(n) * _cos(v + w) - _sin(n) * _sin(v + w) * _cos(i))
    yh = r * (_sin(n) * _cos(v + w) + _cos(n) * _sin(v + w) * _cos(i))
    zh = r * _sin(v + w) * _sin(i)
    lon, lat = _rev(math.degrees(math.atan2(yh, xh))), math.degrees(math.atan2(zh, math.hypot(xh, yh)))
    _sun_lon, ms, ls = _sun_elements(d)
    lm = _rev(n + w + m)
    dd, f = lm - ls, lm - n
    lon += (-1.274 * _sin(m - 2 * dd) + 0.658 * _sin(2 * dd) - 0.186 * _sin(ms) - 0.059 * _sin(2 * m - 2 * dd)
            - 0.057 * _sin(m - 2 * dd + ms) + 0.053 * _sin(m + 2 * dd) + 0.046 * _sin(2 * dd - ms)
            + 0.041 * _sin(m - ms) - 0.035 * _sin(dd) - 0.031 * _sin(m + ms) - 0.015 * _sin(2 * f - 2 * dd)
            + 0.011 * _sin(m - 4 * dd))
    lat += (-0.173 * _sin(f - 2 * dd) - 0.055 * _sin(m - f - 2 * dd) - 0.046 * _sin(m + f - 2 * dd)
            + 0.033 * _sin(f + 2 * dd) + 0.017 * _sin(2 * m + f))
    r += -0.58 * _cos(m - 2 * dd) - 0.46 * _cos(2 * dd)
    return _rev(lon), lat, r


def _equatorial(lon, lat, d):
    ecl = 23.4393 - 3.563e-7 * d
    x = _cos(lon) * _cos(lat)
    y = _sin(lon) * _cos(lat)
    z = _sin(lat)
    ye, ze = y * _cos(ecl) - z * _sin(ecl), y * _sin(ecl) + z * _cos(ecl)
    return _rev(math.degrees(math.atan2(ye, x))), math.degrees(math.atan2(ze, math.hypot(x, ye)))


def moon_position(latitude, longitude, utc):
    """``{"elevation", "azimuth", "fraction", "elongation"}``: the moon's topocentric elevation and compass azimuth
    (degrees), its illuminated fraction (0 new, 1 full) and the sun-moon elongation."""
    d = _day_number(utc)
    lon, lat, r = moon_ecliptic(utc)
    ra, dec = _equatorial(lon, lat, d)
    sun_lon, _ms, ls = _sun_elements(d)
    gmst0 = _rev(ls + 180.0) / 15.0
    hours = utc.hour + utc.minute / 60.0 + utc.second / 3600.0
    lst = gmst0 + hours + longitude / 15.0
    ha = _rev((lst * 15.0) - ra)
    x, y, z = _cos(ha) * _cos(dec), _sin(ha) * _cos(dec), _sin(dec)
    xh = x * _sin(latitude) - z * _cos(latitude)
    zh = x * _cos(latitude) + z * _sin(latitude)
    azimuth = _rev(math.degrees(math.atan2(y, xh)) + 180.0)
    elevation = math.degrees(math.asin(max(-1.0, min(1.0, zh))))
    elevation -= math.degrees(math.asin(1.0 / r)) * _cos(elevation)   # Topocentric parallax (about one degree).
    elongation = math.degrees(math.acos(max(-1.0, min(1.0, _cos(sun_lon - lon) * _cos(lat)))))
    return {"elevation": elevation, "azimuth": azimuth, "elongation": elongation,
            "fraction": math.sin(math.radians(elongation) / 2.0) ** 2}   # (1 - cos e) / 2 without its cancellation.


def night(sun_elevation):
    """0 by day to 1 in full night, from the sun's elevation in degrees (smoothstep from sunset to nautical dusk)."""
    t = (NIGHT_START - sun_elevation) / (NIGHT_START - NIGHT_FULL)
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def moonlight(moon, sun_elevation, stops=0.0):
    """The moon light's irradiance (W/m^2): the stated full-moon level times its phase, the night's depth and its
    height (none below the horizon), moved by ``stops``."""
    if moon["elevation"] <= 0.0:
        return 0.0
    return MOON_IRRADIANCE * moon["fraction"] * night(sun_elevation) * 2.0 ** stops
