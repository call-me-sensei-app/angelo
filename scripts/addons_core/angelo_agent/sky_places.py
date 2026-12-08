# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Places Sky and Sun offers by name (doc/angelo/sky_atmosphere.rst): large cities on every inhabited continent and
both hemispheres, with their coordinates (city centre, degrees, north and east positive), their IANA time zone and
that zone's standard offset from UTC in hours. The offset is the fallback where the platform has no time-zone
database (daylight saving is then left out, and the result says so). Any other place is given by its latitude and
longitude. Pure data; no Blender. Names are English exonyms: the place a person picks is shown in their language by
the card only as this name, and the agent states coordinates for anywhere else.
"""

# name, latitude, longitude, time zone, standard offset (hours)
CITIES = (
    ("Reykjavik", 64.15, -21.94, "Atlantic/Reykjavik", 0.0),
    ("Lisbon", 38.72, -9.14, "Europe/Lisbon", 0.0),
    ("London", 51.51, -0.13, "Europe/London", 0.0),
    ("Madrid", 40.42, -3.70, "Europe/Madrid", 1.0),
    ("Paris", 48.86, 2.35, "Europe/Paris", 1.0),
    ("Rome", 41.90, 12.50, "Europe/Rome", 1.0),
    ("Berlin", 52.52, 13.40, "Europe/Berlin", 1.0),
    ("Stockholm", 59.33, 18.07, "Europe/Stockholm", 1.0),
    ("Athens", 37.98, 23.73, "Europe/Athens", 2.0),
    ("Istanbul", 41.01, 28.98, "Europe/Istanbul", 3.0),
    ("Moscow", 55.76, 37.62, "Europe/Moscow", 3.0),
    ("Cairo", 30.04, 31.24, "Africa/Cairo", 2.0),
    ("Lagos", 6.52, 3.38, "Africa/Lagos", 1.0),
    ("Nairobi", -1.29, 36.82, "Africa/Nairobi", 3.0),
    ("Cape Town", -33.92, 18.42, "Africa/Johannesburg", 2.0),
    ("Marrakesh", 31.63, -7.99, "Africa/Casablanca", 1.0),
    ("Dubai", 25.20, 55.27, "Asia/Dubai", 4.0),
    ("Mumbai", 19.08, 72.88, "Asia/Kolkata", 5.5),
    ("Delhi", 28.61, 77.21, "Asia/Kolkata", 5.5),
    ("Kathmandu", 27.72, 85.32, "Asia/Kathmandu", 5.75),
    ("Bangkok", 13.76, 100.50, "Asia/Bangkok", 7.0),
    ("Singapore", 1.35, 103.82, "Asia/Singapore", 8.0),
    ("Jakarta", -6.21, 106.85, "Asia/Jakarta", 7.0),
    ("Hong Kong", 22.32, 114.17, "Asia/Hong_Kong", 8.0),
    ("Shanghai", 31.23, 121.47, "Asia/Shanghai", 8.0),
    ("Beijing", 39.90, 116.41, "Asia/Shanghai", 8.0),
    ("Seoul", 37.57, 126.98, "Asia/Seoul", 9.0),
    ("Tokyo", 35.68, 139.69, "Asia/Tokyo", 9.0),
    ("Manila", 14.60, 120.98, "Asia/Manila", 8.0),
    ("Sydney", -33.87, 151.21, "Australia/Sydney", 10.0),
    ("Melbourne", -37.81, 144.96, "Australia/Melbourne", 10.0),
    ("Perth", -31.95, 115.86, "Australia/Perth", 8.0),
    ("Auckland", -36.85, 174.76, "Pacific/Auckland", 12.0),
    ("Honolulu", 21.31, -157.86, "Pacific/Honolulu", -10.0),
    ("Anchorage", 61.22, -149.90, "America/Anchorage", -9.0),
    ("Vancouver", 49.28, -123.12, "America/Vancouver", -8.0),
    ("San Francisco", 37.77, -122.42, "America/Los_Angeles", -8.0),
    ("Los Angeles", 34.05, -118.24, "America/Los_Angeles", -8.0),
    ("Phoenix", 33.45, -112.07, "America/Phoenix", -7.0),
    ("Denver", 39.74, -104.99, "America/Denver", -7.0),
    ("Mexico City", 19.43, -99.13, "America/Mexico_City", -6.0),
    ("Chicago", 41.88, -87.63, "America/Chicago", -6.0),
    ("Toronto", 43.65, -79.38, "America/Toronto", -5.0),
    ("New York", 40.71, -74.01, "America/New_York", -5.0),
    ("Havana", 23.11, -82.37, "America/Havana", -5.0),
    ("Bogota", 4.71, -74.07, "America/Bogota", -5.0),
    ("Lima", -12.05, -77.04, "America/Lima", -5.0),
    ("Santiago", -33.45, -70.67, "America/Santiago", -4.0),
    ("Buenos Aires", -34.60, -58.38, "America/Argentina/Buenos_Aires", -3.0),
    ("Rio de Janeiro", -22.91, -43.17, "America/Sao_Paulo", -3.0),
    ("Sao Paulo", -23.55, -46.63, "America/Sao_Paulo", -3.0),
)


# Latitudes by name, on the prime meridian with no time zone (sky_spec: UTC, the local solar time within the equation
# of time's quarter hour): the circles where the sun's year changes character. 23.44 degrees is the Earth's axial
# tilt (IAU 2006 obliquity, rounded); the polar circles are 90 minus it.
LATITUDES = (
    ("North Pole", 90.0), ("Arctic Circle", 66.56), ("Mid-Latitude North", 45.0), ("Tropic of Cancer", 23.44),
    ("Equator", 0.0), ("Tropic of Capricorn", -23.44), ("Mid-Latitude South", -45.0), ("Antarctic Circle", -66.56),
    ("South Pole", -90.0))


def _key(name):
    return " ".join(str(name).replace("-", " ").replace("_", " ").casefold().split())


_BY_NAME = {_key(row[0]): row for row in CITIES + tuple((name, latitude, 0.0, None, 0.0)
                                                        for name, latitude in LATITUDES)}
_STANDARD = {}
for _row in CITIES:   # Named latitudes have no zone.
    _STANDARD.setdefault(_row[3], _row[4])


def find(name):
    """``{"name", "latitude", "longitude", "timezone"}`` for a listed city or named latitude (case, spaces and hyphens
    ignored), or None."""
    row = _BY_NAME.get(_key(name))
    if row is None:
        return None
    return {"name": row[0], "latitude": row[1], "longitude": row[2], "timezone": row[3]}


def standard_offset(zone):
    """A listed zone's standard offset in hours, or None."""
    return _STANDARD.get(zone)


def names():
    return tuple(row[0] for row in CITIES)


def latitude_names():
    return tuple(name for name, _latitude in LATITUDES)
