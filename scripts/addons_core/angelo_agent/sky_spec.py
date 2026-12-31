# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's models (doc/angelo/sky_atmosphere.rst), pure Python: no Blender.

* **The sun's place in the sky** from a place, a date and a time: the solar-position algorithm published by NOAA's
  Global Monitoring Laboratory (after Meeus, *Astronomical Algorithms*), good to about 0.01 degrees between 1901 and
  2099, with the standard atmospheric refraction correction for the apparent elevation (``sun_position``).
* **Named moments** (sunrise, golden hour, noon, blue hour...) are the times the sun's centre reaches a stated
  geometric elevation, found on the day by bisection (``moment_time``): photographers' bands, stated in degrees.
* **Haze** from meteorological visibility: Koschmieder's relation, extinction = 3.912 / visibility (the distance at
  which a black object's contrast falls to 2 %), as a homogeneous layer of a stated height (``haze``).
* **Clouds** by cover in eighths of the sky (oktas, as weather reports give it): few, scattered, broken, overcast.

Blender's Sky Texture places the sun by ``sun_rotation`` around the zenith: both engines hand their kernel
``2 pi - sun_rotation`` (Cycles ``scene/shader_nodes.cpp``, EEVEE ``node_shader_tex_sky.cc``), whose direction is
``spherical_to_direction(elevation - pi/2, rotation - pi/2)`` (Cycles ``svm/sky.h``), so the node's rotation turns the
sun clockwise from +Y seen from above: a compass bearing. Angelo takes +Y as north and +X as east unless the scene's
``north`` says otherwise, so a compass azimuth A is the rotation ``A + north`` (``sky_rotation``); the rendered shadow
direction proves it for four azimuths (test_blender_sky_light). Everything here is plain numbers; ``sky_system``
applies them.
"""

import datetime as _dt
import math

from . import read_only, sky_looks, sky_night, sky_places, sky_star

GOLDEN_ELEVATION = 3.0     # Degrees: the middle of the golden-hour band's part above the horizon (-4..6 degrees).
BLUE_ELEVATION = -5.0      # The middle of the blue-hour band (-4..-6, inside civil twilight).
TWILIGHT_ELEVATION = -9.0  # Dawn and dusk: the middle of nautical twilight (-6..-12): deep blue, the first stars.
HORIZON_ELEVATION = -0.833  # Sunrise and sunset: the upper limb on the horizon with standard refraction.
MIDWAY = "midway"          # Morning and afternoon: halfway in time between sunrise and noon, or noon and sunset. A
                           # fixed height would not exist on a winter day (at 45 degrees north in late November the
                           # sun never reaches 25 degrees).
# moment: (geometric elevation in degrees, MIDWAY, or None for the sun's highest or lowest; which half of the day).
# MIDNIGHT is the sun's lowest that starts the date (the clock's midnight, near enough), so a night scene and a run
# from the night into the day share the date.
MOMENTS = {
    "MIDNIGHT": (None, "midnight"), "DAWN": (TWILIGHT_ELEVATION, "morning"), "DUSK": (TWILIGHT_ELEVATION, "evening"),
    "SUNRISE": (HORIZON_ELEVATION, "morning"), "GOLDEN_HOUR_MORNING": (GOLDEN_ELEVATION, "morning"),
    "BLUE_HOUR_MORNING": (BLUE_ELEVATION, "morning"), "MORNING": (MIDWAY, "morning"), "NOON": (None, "noon"),
    "AFTERNOON": (MIDWAY, "evening"), "GOLDEN_HOUR": (GOLDEN_ELEVATION, "evening"),
    "SUNSET": (HORIZON_ELEVATION, "evening"), "BLUE_HOUR": (BLUE_ELEVATION, "evening")}
MOMENT_ORDER = ("MIDNIGHT", "DAWN", "BLUE_HOUR_MORNING", "SUNRISE", "GOLDEN_HOUR_MORNING", "MORNING", "NOON",
                "AFTERNOON", "GOLDEN_HOUR", "SUNSET", "BLUE_HOUR", "DUSK")
# Cloud cover by oktas (eighths of the sky): the middle of each reporting band.
CLOUDS = {"CLEAR": 0.0, "FEW": 1.5 / 8, "SCATTERED": 3.5 / 8, "BROKEN": 6.0 / 8, "OVERCAST": 1.0}
CLOUD_ORDER = ("CLEAR", "FEW", "SCATTERED", "BROKEN", "OVERCAST")
# Haze by visibility in kilometres (World Meteorological Organization's terms; fog is under 1 km). None: no layer.
HAZE = {"CLEAR": None, "LIGHT": 20.0, "HAZY": 5.0, "MIST": 1.5, "FOG": 0.3}
HAZE_ORDER = ("CLEAR", "LIGHT", "HAZY", "MIST", "FOG")
# Layer heights in metres: haze fills the lower atmosphere's mixing layer, mist and fog sit on the ground.
HAZE_HEIGHT = {"LIGHT": 1000.0, "HAZY": 800.0, "MIST": 120.0, "FOG": 40.0}
KOSCHMIEDER = 3.912        # -ln(0.02): contrast threshold 2 %.
CLOUD_ALTITUDE = 2000.0    # Metres: the base of fair-weather cumulus.
CLOUD_SCALE = 1200.0       # Metres: the size of one cloud's features.
# The World's strength by default: Blender's multiple-scattering sky at strength 1 gives a surface facing a high sun
# about 158 W/m^2 (measured: 90 at 10 degrees, 142 at 30, 158 at 60), which renders a grey ground at linear 12. At
# 0.02 a sunlit surface gets about 3.2 W/m^2: the scale of Light Rig's key (3) and of moonlight (sky_night), so the
# sky, the person's lights and the night share one exposure.
DAYLIGHT_STRENGTH = 0.02

RANGES = {"latitude": (-90.0, 90.0), "longitude": (-180.0, 180.0), "utc_offset": (-14.0, 14.0),
          "north": (-360.0, 360.0), "clouds": (0.0, 1.0), "visibility": (0.02, 300.0), "haze_height": (1.0, 20000.0),
          "cloud_altitude": (100.0, 15000.0), "cloud_scale": (10.0, 20000.0), "wind": (0.0, 100.0),
          "sun_intensity": (0.0, 100.0), "strength": (0.0, 100.0), "moonlight": (-10.0, 10.0),
          "aerosols": (0.0, 10.0), "ice_halo": (0.0, 1.0)}


class SkyError(ValueError):
    """A refusal in the request's own words; ``code`` is the agent's refusal family."""

    def __init__(self, message, code="VALIDATION"):
        self.code = code
        super().__init__(message)


def check_range(name, value):
    low, high = RANGES[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise SkyError("%s is a number from %g to %g" % (name, low, high))
    return float(value)


# -- the sun's position ---------------------------------------------------------------------------------------------
def _julian_day(utc):
    """Julian day of a naive UTC datetime (Meeus, chapter 7)."""
    year, month = utc.year, utc.month
    day = utc.day + (utc.hour + (utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0) / 60.0) / 24.0
    if month <= 2:
        year, month = year - 1, month + 12
    a = year // 100
    b = 2 - a + a // 4
    return int(365.25 * (year + 4716)) + int(30.6001 * (month + 1)) + day + b - 1524.5


def _solar(utc):
    """(declination, equation of time in minutes) for a UTC moment (NOAA's spreadsheet equations)."""
    t = (_julian_day(utc) - 2451545.0) / 36525.0
    mean_long = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    anomaly = math.radians(357.52911 + t * (35999.05029 - 0.0001537 * t))
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    centre = (math.sin(anomaly) * (1.914602 - t * (0.004817 + 0.000014 * t))
              + math.sin(2 * anomaly) * (0.019993 - 0.000101 * t) + math.sin(3 * anomaly) * 0.000289)
    omega = math.radians(125.04 - 1934.136 * t)
    apparent = math.radians(mean_long + centre - 0.00569 - 0.00478 * math.sin(omega))
    obliquity = 23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
    obliquity = math.radians(obliquity + 0.00256 * math.cos(omega))
    declination = math.asin(math.sin(obliquity) * math.sin(apparent))
    y = math.tan(obliquity / 2.0) ** 2
    l0 = math.radians(mean_long)
    eot = 4.0 * math.degrees(y * math.sin(2 * l0) - 2 * eccentricity * math.sin(anomaly)
                             + 4 * eccentricity * y * math.sin(anomaly) * math.cos(2 * l0)
                             - 0.5 * y * y * math.sin(4 * l0) - 1.25 * eccentricity ** 2 * math.sin(2 * anomaly))
    return declination, eot


def refraction(elevation):
    """Atmospheric refraction in degrees for a geometric elevation in degrees (NOAA's piecewise fit)."""
    if elevation > 85.0:
        return 0.0
    tangent = math.tan(math.radians(elevation))
    if elevation > 5.0:
        arcsec = 58.1 / tangent - 0.07 / tangent ** 3 + 0.000086 / tangent ** 5
    elif elevation > -0.575:
        arcsec = 1735.0 + elevation * (-518.2 + elevation * (103.4 + elevation * (-12.79 + elevation * 0.711)))
    else:
        arcsec = -20.772 / tangent
    return arcsec / 3600.0


def sun_position(latitude, longitude, utc):
    """``{"elevation", "apparent_elevation", "azimuth"}`` in degrees for a naive UTC datetime: azimuth clockwise from
    north, elevation from the horizon (geometric; apparent adds refraction)."""
    declination, eot = _solar(utc)
    minutes = utc.hour * 60.0 + utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0
    hour_angle = math.radians(((minutes + eot + 4.0 * longitude) % 1440.0) / 4.0 - 180.0)
    lat = math.radians(latitude)
    cos_zenith = math.sin(lat) * math.sin(declination) + math.cos(lat) * math.cos(declination) * math.cos(hour_angle)
    zenith = math.acos(max(-1.0, min(1.0, cos_zenith)))
    azimuth = math.degrees(math.atan2(math.sin(hour_angle), math.cos(hour_angle) * math.sin(lat)
                                      - math.tan(declination) * math.cos(lat))) + 180.0
    elevation = 90.0 - math.degrees(zenith)
    return {"elevation": elevation, "apparent_elevation": elevation + refraction(elevation),
            "azimuth": azimuth % 360.0}


# -- places, dates and local time ----------------------------------------------------------------------------------
def parse_date(text):
    try:
        return _dt.date.fromisoformat(text)
    except (TypeError, ValueError):
        raise SkyError("date is YYYY-MM-DD") from None


def parse_time(text):
    """Minutes after local midnight from "HH:MM" (24-hour)."""
    try:
        hours, minutes = text.split(":")
        hours, minutes = int(hours), int(minutes)
    except (AttributeError, ValueError):
        raise SkyError('time is "HH:MM" on a 24-hour clock') from None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise SkyError('time is "HH:MM" on a 24-hour clock')
    return hours * 60 + minutes


def utc_offset(place, date, minutes):
    """(offset in hours, how it was found) for local clock time on ``date`` at ``place``: the place's stated
    ``utc_offset``, else its time zone through the platform's tz database (daylight saving included), else the
    zone's standard offset (``sky_places``) with daylight saving left out, said so in the second value."""
    if place.get("utc_offset") is not None:
        return check_range("utc_offset", place["utc_offset"]), "stated"
    zone = place.get("timezone")
    if not zone:
        return round(place["longitude"] / 15.0), "longitude"   # Nautical time: the nearest whole hour.
    try:
        from zoneinfo import ZoneInfo
        local = _dt.datetime.combine(date, _dt.time(minutes // 60, minutes % 60), tzinfo=ZoneInfo(zone))
        return local.utcoffset().total_seconds() / 3600.0, "timezone"
    except Exception:   # No tz database on this platform (Windows without tzdata), or an unknown zone.
        standard = sky_places.standard_offset(zone)
        if standard is None:
            raise SkyError("unknown time zone %r; give utc_offset" % zone) from None
        return standard, "standard_time"


def resolve_place(place):
    """``{"latitude", "longitude", "timezone", "utc_offset", "name"}`` from a city name (``sky_places``) or stated
    coordinates (with an optional timezone or utc_offset)."""
    if not isinstance(place, dict):
        raise SkyError("place is an object: a city, or latitude and longitude")
    if place.get("city"):
        city = sky_places.find(place["city"])
        if city is None:
            raise SkyError("no city %r in Angelo's list; give latitude and longitude (and timezone)" % place["city"],
                           code="NOT_FOUND")
        resolved = dict(city)
    elif "latitude" in place and "longitude" in place:
        resolved = {"name": place.get("name", ""), "latitude": check_range("latitude", place["latitude"]),
                    "longitude": check_range("longitude", place["longitude"]), "timezone": place.get("timezone")}
    else:
        raise SkyError("place names a city, or gives latitude and longitude")
    resolved["utc_offset"] = place.get("utc_offset")
    return resolved


def _utc(date, minutes, offset):
    return _dt.datetime.combine(date, _dt.time()) + _dt.timedelta(minutes=minutes - offset * 60.0)


def zone_offset(zone, utc, fallback):
    """Hours ``zone`` is ahead of UTC at the instant ``utc`` (naive, UTC), else ``fallback`` (no tz database)."""
    try:
        from zoneinfo import ZoneInfo
        local = utc.replace(tzinfo=_dt.timezone.utc).astimezone(ZoneInfo(zone))
        return local.utcoffset().total_seconds() / 3600.0
    except Exception:
        return fallback


def _elevation_at(place, date, offset, minutes):
    return sun_position(place["latitude"], place["longitude"], _utc(date, minutes, offset))["elevation"]


def moment_time(place, date, moment, offset):
    """Local minutes after midnight at which ``moment`` happens on ``date`` (``MOMENTS``); SkyError when the sun never
    reaches that height there that day (polar day or night)."""
    if moment not in MOMENTS:
        raise SkyError("moment is one of %s" % ", ".join(MOMENT_ORDER))
    target, half = MOMENTS[moment]
    noon = _solar_noon(place, date, offset)
    if half == "noon":
        return noon
    if half == "midnight":
        return noon - 720.0
    if target == MIDWAY:
        try:
            edge = moment_time(place, date, "SUNRISE" if half == "morning" else "SUNSET", offset)
        except SkyError:
            if _elevation_at(place, date, offset, noon) < HORIZON_ELEVATION:
                raise SkyError("at this place on this date the sun does not rise; pick another date or give a time",
                               code="UNSUPPORTED") from None
            edge = noon - 360.0 if half == "morning" else noon + 360.0   # Midnight sun: a quarter-day from noon.
        return (edge + noon) / 2.0
    # Bisection between the sun's highest and lowest: elevation falls monotonically from noon to midnight.
    low, high = (noon - 720.0, noon) if half == "morning" else (noon, noon + 720.0)
    at_low, at_high = (_elevation_at(place, date, offset, m) for m in (low, high))
    rising = half == "morning"
    if not min(at_low, at_high) <= target <= max(at_low, at_high):
        raise SkyError("at this place on this date the sun never reaches %g degrees (%s); pick another moment or "
                       "give a time" % (target, moment.lower().replace("_", " ")), code="UNSUPPORTED")
    for _ in range(40):
        middle = (low + high) / 2.0
        above = _elevation_at(place, date, offset, middle) > target
        if above == rising:
            high = middle
        else:
            low = middle
    return (low + high) / 2.0


def _solar_noon(place, date, offset):
    """Local minutes of the sun's highest: when the hour angle is zero (iterated once for the equation of time)."""
    minutes = 720.0 - 4.0 * place["longitude"] + offset * 60.0
    for _ in range(2):
        _, eot = _solar(_utc(date, minutes, offset))
        minutes = 720.0 - 4.0 * place["longitude"] - eot + offset * 60.0
    return minutes


def sky_rotation(azimuth, north=0.0):
    """Blender's Sky Texture ``sun_rotation`` (radians) for a compass azimuth in degrees; ``north``: the scene's
    north, degrees clockwise from +Y."""
    return math.radians(azimuth + north) % (2 * math.pi)


def sun_direction(elevation, azimuth, north=0.0):
    """Unit vector towards the sun in scene axes (+Z up), degrees in."""
    e, a = math.radians(elevation), math.radians(azimuth + north)
    return (math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e))


# -- haze and clouds -----------------------------------------------------------------------------------------------
def extinction(visibility_km):
    """Extinction per metre for a meteorological visibility in kilometres (Koschmieder)."""
    return KOSCHMIEDER / (check_range("visibility", visibility_km) * 1000.0)


def haze(name=None, visibility=None, height=None):
    """``{"visibility", "density", "height"}`` (km, per metre, metres) or None for no haze layer."""
    if name is not None and name not in HAZE:
        raise SkyError("haze is one of %s" % ", ".join(HAZE_ORDER))
    if visibility is None and (name is None or HAZE[name] is None):
        return None
    visibility = check_range("visibility", visibility if visibility is not None else HAZE[name])
    if height is None:   # A stated visibility with no preset: the nearest preset's layer.
        nearest = min((k for k in HAZE if HAZE[k]), key=lambda k: abs(math.log(HAZE[k] / visibility)))
        height = HAZE_HEIGHT[name if name and HAZE.get(name) else nearest]
    return {"visibility": visibility, "density": extinction(visibility), "height": check_range("haze_height", height)}


def clouds(value):
    """Cover from 0 to 1 from a preset name or a number."""
    if isinstance(value, str):
        if value not in CLOUDS:
            raise SkyError("clouds is one of %s or a cover from 0 to 1" % ", ".join(CLOUD_ORDER))
        return CLOUDS[value]
    return check_range("clouds", value)


def weather_fields(values):
    """The request fields the flat operator and agent parameters state for the weather and the star (``look``,
    ``clouds``, ``haze``, ``visibility``, ``aerosols``, ``star``, ``sun_temperature``, ``sun_irradiance``,
    ``limb_darkening``; their unset values: look NONE, aerosols -1, star SUN, 0 and -1). With a look, Clouds or Haze
    other than CLEAR replace its part."""
    request = {}
    look = values.get("look", "NONE")
    if look != "NONE":
        request["look"] = look
    if look == "NONE" or values.get("clouds", "CLEAR") != "CLEAR":
        request["clouds"] = values.get("clouds", "CLEAR")
    if look == "NONE" or values.get("haze", "CLEAR") != "CLEAR":
        request["haze"] = values.get("haze", "CLEAR")
    if values.get("haze", "CLEAR") != "CLEAR" and values.get("visibility"):
        request["visibility"] = values["visibility"]
    if values.get("aerosols", -1.0) != -1.0:   # -1 exactly: the look's, else Blender's 1 (others are checked).
        request["aerosols"] = values["aerosols"]
    if values.get("star", "SUN") != "SUN":
        request["star"] = values["star"]
    for name in ("sun_temperature", "sun_irradiance"):
        if values.get(name, 0.0) > 0:
            request[name] = values[name]
    if values.get("limb_darkening", -1.0) >= 0:
        request["limb_darkening"] = values["limb_darkening"]
    if values.get("ice_halo", 0.0) > 0:
        request["ice_halo"] = values["ice_halo"]
    return request


def shown(sky, frame=None):
    """What one resolved sky shows, every value from that one sky (a receipt's ``shown``: the result card and the
    operator's report read their place, date, clock and sun together): place, date, local_date, time and moment where
    the sky has a place and a time, the sun's elevation (apparent) and azimuth, and the frame it is at when keyed."""
    result = {key: sky[key] for key in ("place", "date", "local_date", "time", "moment") if key in sky}
    result.update(sun_elevation=round(sky["apparent_elevation"], 3), azimuth=round(sky["azimuth"], 3))
    if frame is not None:
        result["frame"] = frame
    return result


def resolve(request, today=None):
    """Every value the sky needs from a request (the operator's and the agent's fields), checked. Keys of
    ``request``: place (see ``resolve_place``; default a mid-latitude place on the prime meridian at local solar
    time), date ("YYYY-MM-DD", default today), time ("HH:MM") or moment (``MOMENTS``; default GOLDEN_HOUR), or
    sun ({"elevation", "azimuth"} in degrees, stated directly), north, clouds, haze, visibility, haze_height,
    cloud_altitude, cloud_scale, wind, sun_intensity, strength, night ("AUTO": stars and the moon as night falls;
    "OFF"), moonlight (stops over sky_night.MOON_IRRADIANCE), look (a weather, ``sky_looks``), aerosols (the air's
    aerosol density, 1 Blender's default), star, sun_temperature, sun_irradiance, limb_darkening (the star,
    ``sky_star``). The moon needs a place and a time: a directly stated sun has none."""
    if not isinstance(request, dict):
        raise SkyError("the sky request is an object")
    request = sky_looks.expand(request, SkyError)
    unknown = set(request) - {"place", "date", "time", "moment", "sun", "north", "clouds", "haze", "visibility",
                              "haze_height", "cloud_altitude", "cloud_scale", "wind", "sun_intensity", "strength",
                              "night", "moonlight", "animate", "aerosols", "star", "sun_temperature",
                              "sun_irradiance", "limb_darkening", "ice_halo"}
    if unknown:
        raise SkyError("unknown fields: %s" % ", ".join(sorted(unknown)))
    if "time" in request and "moment" in request:
        raise SkyError("give a time or a moment, not both")
    north = check_range("north", request.get("north", 0.0))
    result = {"north": north}
    if "sun" in request:
        if any(key in request for key in ("place", "date", "time", "moment")):
            raise SkyError("sun states the position directly: leave out place, date, time and moment")
        sun = request["sun"]
        if not isinstance(sun, dict) or set(sun) - {"elevation", "azimuth"} or "elevation" not in sun:
            raise SkyError("sun is {elevation, azimuth} in degrees")
        elevation, azimuth = sun["elevation"], sun.get("azimuth", 180.0)
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (elevation, azimuth)) \
                or not -90 <= elevation <= 90:
            raise SkyError("sun elevation is -90 to 90 degrees and azimuth a number of degrees")
        result.update(elevation=float(elevation), apparent_elevation=float(elevation), azimuth=float(azimuth) % 360)
    else:
        place = resolve_place(request.get("place", {"latitude": 45.0, "longitude": 0.0, "utc_offset": 0.0}))
        date = parse_date(request["date"]) if "date" in request else (today or _dt.date.today())
        moment = request.get("moment", None if "time" in request else "GOLDEN_HOUR")
        if moment is None:
            minutes = parse_time(request["time"])
            offset, how = utc_offset(place, date, minutes)
        else:
            offset, how = utc_offset(place, date, 12 * 60)
            minutes = moment_time(place, date, moment, offset)
            # The moment is an instant; its clock is the zone's at that instant (a daylight-saving change between the
            # date's noon and the moment moves it, the evening before included): the same instant, in the offset then.
            if how == "timezone":
                actual = zone_offset(place["timezone"], _utc(date, minutes, offset), offset)
                minutes += (actual - offset) * 60.0
                offset = actual
        utc = _utc(date, minutes, offset)
        position = sun_position(place["latitude"], place["longitude"], utc)
        result["moon"] = sky_night.moon_position(place["latitude"], place["longitude"], utc)
        result.update(position, place=place["name"] or "%.4f, %.4f" % (place["latitude"], place["longitude"]),
                      latitude=place["latitude"], longitude=place["longitude"], date=date.isoformat(),
                      time="%02d:%02d" % divmod(int(round(minutes)) % 1440, 60), moment=moment, utc_offset=offset,
                      offset_from=how, utc=utc.isoformat(), timezone=place.get("timezone"),
                      # The clock's own date (MIDNIGHT east of its zone's meridian is the evening before ``date``),
                      # from the same rounded minute as ``time``: 23:59:40 shows as 00:00 of the next day.
                      local_date=(_dt.datetime.combine(date, _dt.time()) + _dt.timedelta(minutes=int(round(minutes))))
                      .date().isoformat())
    result["rotation"] = sky_rotation(result["azimuth"], north)
    result["direction"] = sun_direction(result["apparent_elevation"], result["azimuth"], north)
    result["clouds"] = clouds(request.get("clouds", "CLEAR"))
    result["haze"] = haze(request.get("haze"), request.get("visibility"), request.get("haze_height"))
    for name, default in (("cloud_altitude", CLOUD_ALTITUDE), ("cloud_scale", CLOUD_SCALE), ("wind", 0.0),
                          ("sun_intensity", 1.0), ("strength", DAYLIGHT_STRENGTH), ("moonlight", 0.0),
                          ("aerosols", 1.0), ("ice_halo", 0.0)):
        result[name] = check_range(name, request.get(name, default))
    result["star"] = sky_star.resolve(dict(request, sun_intensity=result["sun_intensity"]), SkyError)
    if request.get("night", "AUTO") not in ("AUTO", "OFF"):
        raise SkyError("night is AUTO or OFF")
    result["night"] = sky_night.night(result["apparent_elevation"]) if request.get("night", "AUTO") == "AUTO" else 0.0
    moon = result.get("moon")
    if moon is not None:
        moon["direction"] = sun_direction(moon["elevation"], moon["azimuth"], north)
        moon["irradiance"] = sky_night.moonlight(moon, result["apparent_elevation"], result["moonlight"]) \
            if result["night"] > 0 else 0.0
    return result


# The functions above read these as registered, read only (read_only.seal).
read_only.seal(globals(), "MOMENTS", "CLOUDS", "HAZE", "HAZE_HEIGHT", "RANGES")
